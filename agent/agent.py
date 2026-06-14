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

"""
通用 A2UI 测试 Agent 核心模块。

这个 Agent 的目标不是完成某个垂直业务，而是帮助测试 A2A + A2UI 的通路：
1. 普通问题可以直接返回纯文本。
2. 当模型判断 UI 更合适，或用户明确要求 A2UI 时，返回 A2UI JSON。
3. 对 A2UI JSON 做 schema 校验和一次自动重试。
"""

import json
import logging
import os
from collections.abc import AsyncIterable
from typing import Any

import jsonschema
from google.adk.agents.llm_agent import LlmAgent
from google.adk.artifacts import InMemoryArtifactService
from google.adk.memory.in_memory_memory_service import InMemoryMemoryService
from google.adk.models.lite_llm import LiteLlm
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types
from prompt_builder import A2UI_SCHEMA, A2UI_TEST_EXAMPLES, get_text_prompt, get_ui_prompt

logger = logging.getLogger(__name__)

MODEL_QUOTA_ERROR_MESSAGE = (
    "抱歉，当前模型额度已经用完，暂时无法继续生成回复。"
    "请更换可用的 LITELLM_MODEL / API Key，或在 DashScope 控制台关闭\"仅免费额度\"模式后重试。"
)

# A2UI 响应分隔符：自然语言文本 + DELIMITER + A2UI JSON 数组。
DELIMITER = "---a2ui_JSON---"


def get_response_text(parts) -> str:
    """从 ADK response parts 中提取最终可见文本。"""
    return "\n".join(
        p.text
        for p in parts
        if p.text and not getattr(p, "thought", False)
    )


def clean_json_response(json_string: str) -> str:
    """移除 markdown fence，并提取第一个完整 JSON 对象或数组。"""
    json_string = json_string.strip()

    if json_string.startswith("```json"):
        json_string = json_string.removeprefix("```json")
    elif json_string.startswith("```"):
        json_string = json_string.removeprefix("```")

    if json_string.endswith("```"):
        json_string = json_string.removesuffix("```")

    json_string = json_string.strip()
    starts = [
        index
        for index in (json_string.find("["), json_string.find("{"))
        if index >= 0
    ]
    if not starts:
        return json_string

    candidate = json_string[min(starts):]
    _, end = json.JSONDecoder().raw_decode(candidate)
    return candidate[:end].strip()


AGENT_INSTRUCTION = """
你是一个通用 A2UI 测试助手，用来验证 A2A + A2UI 的端到端能力。

你需要自己判断输出形态：
- 如果用户只是普通提问、问候、解释概念，可以直接返回纯文本中文回答。
- 如果用户明确要求“用 A2UI / 生成界面 / 展示卡片 / 表单 / 列表 / 仪表盘 / 对比 / 流程”等，或你判断结构化 UI 能更好表达信息，就输出 A2UI。
- 不要依赖任何垂直业务设定，除非用户明确要求使用某个领域作为测试数据。

当你输出 A2UI 时：
1. 响应必须包含两部分：自然语言说明 + `---a2ui_JSON---` + 原始 JSON 数组。
2. JSON 数组里的每一项必须是一个 A2UI message，且只能包含 beginRendering、surfaceUpdate、dataModelUpdate 或 deleteSurface 中的一种。
3. JSON 字段名、组件名、action 名、path 名保持英文协议格式；用户可见文字优先中文。
4. 优先使用通用组件：Text、Card、Column、Row、List、Button、TextField、DateTimeInput、Divider、Image。
5. create/begin surface 不要重复刷屏：一个 surfaceId 一次 beginRendering，后续用 surfaceUpdate / dataModelUpdate。
"""


class A2UITestAgent:
    """通用 A2UI 测试 Agent。"""

    SUPPORTED_CONTENT_TYPES = ["text", "text/plain"]

    def __init__(self, base_url: str, use_ui: bool = False):
        self.base_url = base_url
        self.use_ui = use_ui
        self._agent = self._build_agent(use_ui)
        self._user_id = "remote_agent"
        self._runner = Runner(
            app_name=self._agent.name,
            agent=self._agent,
            artifact_service=InMemoryArtifactService(),
            session_service=InMemorySessionService(),
            memory_service=InMemoryMemoryService(),
        )

        try:
            single_message_schema = json.loads(A2UI_SCHEMA)
            self.a2ui_schema_object = {"type": "array", "items": single_message_schema}
            logger.info("A2UI_SCHEMA 成功加载并包装为数组校验器。")
        except json.JSONDecodeError as e:
            logger.error("严重错误：解析 A2UI_SCHEMA 失败: %s", e)
            self.a2ui_schema_object = None

    def get_processing_message(self) -> str:
        return "正在处理请求并判断是否需要生成 A2UI..."

    def _build_agent(self, use_ui: bool) -> LlmAgent:
        litellm_model = os.getenv("LITELLM_MODEL", "dashscope/qwen3.6-flash-2026-04-16")
        instruction = (
            AGENT_INSTRUCTION + get_ui_prompt(self.base_url, A2UI_TEST_EXAMPLES)
            if use_ui
            else get_text_prompt()
        )

        return LlmAgent(
            model=LiteLlm(model=litellm_model),
            name="a2ui_test_agent",
            description="用于测试 A2A + A2UI 渲染能力的通用助手。",
            instruction=instruction,
            tools=[],
        )

    async def stream(self, query, session_id) -> AsyncIterable[dict[str, Any]]:
        session_state = {"base_url": self.base_url}
        session = await self._runner.session_service.get_session(
            app_name=self._agent.name,
            user_id=self._user_id,
            session_id=session_id,
        )
        if session is None:
            session = await self._runner.session_service.create_session(
                app_name=self._agent.name,
                user_id=self._user_id,
                state=session_state,
                session_id=session_id,
            )
        elif "base_url" not in session.state:
            session.state["base_url"] = self.base_url

        max_retries = 1
        attempt = 0
        current_query_text = query

        if self.use_ui and self.a2ui_schema_object is None:
            yield {
                "is_task_complete": True,
                "content": "抱歉，我的 A2UI schema 配置出现了内部错误。",
            }
            return

        while attempt <= max_retries:
            attempt += 1
            logger.info(
                "--- A2UITestAgent.stream: attempt %s/%s session=%s ---",
                attempt,
                max_retries + 1,
                session_id,
            )

            current_message = types.Content(
                role="user", parts=[types.Part.from_text(text=current_query_text)]
            )
            final_response_content = None

            try:
                async for event in self._runner.run_async(
                    user_id=self._user_id,
                    session_id=session.id,
                    new_message=current_message,
                ):
                    logger.info("Runner event: %s", event)
                    if event.is_final_response():
                        if event.content and event.content.parts:
                            response_text = get_response_text(event.content.parts)
                            if response_text:
                                final_response_content = response_text
                        break

                    yield {
                        "is_task_complete": False,
                        "updates": self.get_processing_message(),
                    }

            except Exception as exc:
                error_text = str(exc)
                lower_error_text = error_text.lower()
                is_provider_account_error = (
                    "free tier" in lower_error_text
                    or "quota" in lower_error_text
                    or "overdue-payment" in lower_error_text
                    or "access denied" in lower_error_text
                    or "good standing" in lower_error_text
                    or "DashscopeException" in error_text
                )

                if is_provider_account_error:
                    logger.error("LLM provider account/quota error: %s", exc)
                    final_response_content = MODEL_QUOTA_ERROR_MESSAGE
                else:
                    logger.exception("LLM provider call failed")
                    final_response_content = (
                        "抱歉，模型服务暂时不可用，请稍后再试。"
                        f"错误信息：{type(exc).__name__}"
                    )

            if final_response_content is None:
                logger.warning("Runner returned no final response content.")
                if attempt <= max_retries:
                    current_query_text = (
                        "我没有收到有效响应，请再试一次。"
                        f"请重新处理原始请求：'{query}'"
                    )
                    continue
                final_response_content = "抱歉，我遇到了错误，无法处理你的请求。"

            # 不再用用户输入规则判断是否 A2UI；完全根据模型最终是否输出分隔符决定。
            should_validate_a2ui = self.use_ui and DELIMITER in final_response_content
            is_valid = False
            error_message = ""

            if should_validate_a2ui:
                try:
                    _, json_string = final_response_content.split(DELIMITER, 1)
                    if not json_string.strip():
                        raise ValueError("JSON 部分为空。")

                    json_string_cleaned = clean_json_response(json_string)
                    parsed_json_data = json.loads(json_string_cleaned)
                    jsonschema.validate(
                        instance=parsed_json_data, schema=self.a2ui_schema_object
                    )
                    is_valid = True
                    logger.info("A2UI JSON parsed and validated successfully.")
                except (
                    ValueError,
                    json.JSONDecodeError,
                    jsonschema.exceptions.ValidationError,
                ) as e:
                    logger.warning("A2UI validation failed: %s", e)
                    logger.warning("Invalid response preview: %s", final_response_content[:500])
                    error_message = f"校验失败: {e}。"
            else:
                is_valid = True

            if is_valid:
                yield {"is_task_complete": True, "content": final_response_content}
                return

            if attempt <= max_retries:
                current_query_text = (
                    f"你上一次的 A2UI 响应无效。{error_message} "
                    "如果你选择输出 A2UI，就必须输出严格符合 schema 的 JSON 数组；"
                    "如果不需要 UI，请直接返回纯文本，不要包含分隔符。"
                    f"请重新处理原始请求：'{query}'"
                )

        yield {
            "is_task_complete": True,
            "content": "抱歉，我现在生成这个界面时遇到了问题，请稍后再试。",
        }
