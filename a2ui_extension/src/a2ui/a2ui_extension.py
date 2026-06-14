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

import logging
from typing import Any, Optional

from a2a.server.agent_execution import RequestContext
from a2a.types import AgentExtension, Part, DataPart

logger = logging.getLogger(__name__)

A2UI_EXTENSION_URI = "https://a2ui.org/a2a-extension/a2ui/v0.8"

MIME_TYPE_KEY = "mimeType"
A2UI_MIME_TYPE = "application/json+a2ui"

A2UI_CLIENT_CAPABILITIES_KEY = "a2uiClientCapabilities"
SUPPORTED_CATALOG_IDS_KEY = "supportedCatalogIds"
INLINE_CATALOGS_KEY = "inlineCatalogs"

STANDARD_CATALOG_ID = "https://raw.githubusercontent.com/google/A2UI/refs/heads/main/specification/0.8/json/standard_catalog_definition.json"

def create_a2ui_part(a2ui_data: dict[str, Any]) -> Part:
    """创建包含 A2UI 数据的 A2A Part。

    参数:
        a2ui_data: A2UI 数据字典。

    返回:
        一个 A2A Part，其中 DataPart 包含 A2UI 数据。
    """
    return Part(
        root=DataPart(
            data=a2ui_data,
            metadata={
                MIME_TYPE_KEY: A2UI_MIME_TYPE,
            },
        )
    )


def is_a2ui_part(part: Part) -> bool:
    """检查 A2A Part 是否包含 A2UI 数据。

    参数:
        part: 要检查的 A2A Part。

    返回:
        如果 part 包含 A2UI 数据则返回 True，否则返回 False。
    """
    return (
        isinstance(part.root, DataPart)
        and part.root.metadata
        and part.root.metadata.get(MIME_TYPE_KEY) == A2UI_MIME_TYPE
    )


def get_a2ui_datapart(part: Part) -> Optional[DataPart]:
    """从 A2A Part 中提取包含 A2UI 数据的 DataPart（如果存在）。

    参数:
        part: 要从中提取 A2UI 数据的 A2A Part。

    返回:
        如果存在则返回包含 A2UI 数据的 DataPart，否则返回 None。
    """
    if is_a2ui_part(part):
        return part.root
    return None


def get_a2ui_agent_extension(
    accepts_inline_custom_catalog: bool = False,
) -> AgentExtension:
    """创建 A2UI AgentExtension 配置。

    参数:
        accepts_inline_custom_catalog: agent 是否接受内联自定义 catalog。

    返回:
        配置好的 A2UI AgentExtension。
    """
    params = {}
    if accepts_inline_custom_catalog:
        params["acceptsInlineCustomCatalog"] = True  # 仅在不是默认值 False 时设置

    return AgentExtension(
        uri=A2UI_EXTENSION_URI,
        description="Provides agent driven UI using the A2UI JSON format.",
        params=params if params else None,
    )


def try_activate_a2ui_extension(context: RequestContext) -> bool:
    """在请求包含 A2UI 扩展时激活它。

    参数:
        context: 要检查的请求上下文。

    返回:
        如果已激活则返回 True，否则返回 False。
    """
    if A2UI_EXTENSION_URI in context.requested_extensions:
        context.add_activated_extension(A2UI_EXTENSION_URI)
        return True
    return False
