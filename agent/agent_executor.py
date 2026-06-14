# Copyright 2025 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#      https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""通用 A2UI 测试 AgentExecutor。"""

import json
import logging

from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.events import EventQueue
from a2a.server.tasks import TaskUpdater
from a2a.types import (
    DataPart,
    Part,
    Task,
    TaskState,
    TextPart,
    UnsupportedOperationError,
)
from a2a.utils import new_agent_parts_message, new_agent_text_message, new_task
from a2a.utils.errors import ServerError
from a2ui.a2ui_extension import create_a2ui_part, try_activate_a2ui_extension
from agent import DELIMITER, A2UITestAgent, clean_json_response

logger = logging.getLogger(__name__)


class A2UITestAgentExecutor(AgentExecutor):
    """把 A2A 协议消息桥接到通用 A2UI 测试 Agent。"""

    def __init__(self, base_url: str):
        self.ui_agent = A2UITestAgent(base_url=base_url, use_ui=True)
        self.text_agent = A2UITestAgent(base_url=base_url, use_ui=False)

    async def execute(
        self,
        context: RequestContext,
        event_queue: EventQueue,
    ) -> None:
        query = ""
        ui_event_part = None
        action = None

        logger.info("--- Client requested extensions: %s ---", context.requested_extensions)
        use_ui = try_activate_a2ui_extension(context)
        agent = self.ui_agent if use_ui else self.text_agent

        if context.message and context.message.parts:
            logger.info(
                "--- A2UI_EXECUTOR: Processing %s message parts ---",
                len(context.message.parts),
            )
            for index, part in enumerate(context.message.parts):
                if isinstance(part.root, DataPart):
                    if "userAction" in part.root.data:
                        logger.info("  Part %s: Found A2UI userAction payload.", index)
                        ui_event_part = part.root.data["userAction"]
                    else:
                        logger.info("  Part %s: DataPart %s", index, part.root.data)
                elif isinstance(part.root, TextPart):
                    logger.info("  Part %s: TextPart %s", index, part.root.text)
                else:
                    logger.info("  Part %s: Unknown part type %s", index, type(part.root))

        if ui_event_part:
            action = ui_event_part.get("actionName") or ui_event_part.get("name")
            ctx = ui_event_part.get("context", {})
            query = (
                "用户触发了一个 A2UI 交互事件。"
                f"action={action}; context={json.dumps(ctx, ensure_ascii=False)}。"
                "请根据这个事件继续响应；如果适合展示 UI，可以继续输出 A2UI。"
            )
        else:
            query = context.get_user_input()

        logger.info("--- A2UI_EXECUTOR: Final query for agent: %r ---", query)

        task = context.current_task
        if not task:
            task = new_task(context.message)
            await event_queue.enqueue_event(task)

        updater = TaskUpdater(event_queue, task.id, task.context_id)

        async for item in agent.stream(query, task.context_id):
            if not item["is_task_complete"]:
                await updater.update_status(
                    TaskState.working,
                    new_agent_text_message(item["updates"], task.context_id, task.id),
                )
                continue

            content = item["content"]
            final_parts: list[Part] = []

            if DELIMITER in content:
                logger.info("Splitting final response into text and A2UI parts.")
                text_content, json_string = content.split(DELIMITER, 1)
                if text_content.strip():
                    final_parts.append(Part(root=TextPart(text=text_content.strip())))

                if json_string.strip():
                    try:
                        json_data = json.loads(clean_json_response(json_string))
                        if isinstance(json_data, list):
                            for message in json_data:
                                final_parts.append(create_a2ui_part(message))
                        else:
                            final_parts.append(create_a2ui_part(json_data))
                    except json.JSONDecodeError as e:
                        logger.error("Failed to parse A2UI JSON: %s", e)
                        final_parts.append(Part(root=TextPart(text=json_string)))
            else:
                final_parts.append(Part(root=TextPart(text=content.strip())))

            logger.info("--- FINAL PARTS TO BE SENT ---")
            for index, part in enumerate(final_parts):
                logger.info("  - Part %s: %s", index, type(part.root))
                if isinstance(part.root, TextPart):
                    logger.info("    - Text: %s...", part.root.text[:200])
                elif isinstance(part.root, DataPart):
                    logger.info("    - Data: %s...", str(part.root.data)[:200])
            logger.info("-----------------------------")

            await updater.update_status(
                TaskState.input_required,
                new_agent_parts_message(final_parts, task.context_id, task.id),
                final=False,
            )
            break

    async def cancel(
        self, request: RequestContext, event_queue: EventQueue
    ) -> Task | None:
        raise ServerError(error=UnsupportedOperationError())
