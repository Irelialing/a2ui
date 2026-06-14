"""
A2A Agent 服务入口模块
======================

本模块是餐厅助手 Agent 的启动入口，负责：
1. 加载环境变量和配置
2. 校验 LLM 模型 API Key
3. 构建 A2A AgentCard（Agent 名片）
4. 创建 A2A Starlette HTTP 服务
5. 启动 Uvicorn ASGI 服务器

启动命令：
    python -m agent --host localhost --port 10002

关键依赖：
    - a2a.server: A2A 协议服务端框架
    - a2ui.a2ui_extension: A2UI 协议扩展
    - agent.Agent: 业务 Agent 实现
    - agent_executor.AgentExecutor: A2A 协议执行器
    - click: 命令行参数解析
    - uvicorn: ASGI 服务器
"""

import logging
import os
import sys
from pathlib import Path

import click
from a2a.server.apps import A2AStarletteApplication
from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.tasks import InMemoryTaskStore
from a2a.types import AgentCapabilities, AgentCard, AgentSkill
from a2ui.a2ui_extension import get_a2ui_agent_extension
from agent import A2UITestAgent
from agent_executor import A2UITestAgentExecutor
from dotenv import load_dotenv
from starlette.middleware.cors import CORSMiddleware
from starlette.staticfiles import StaticFiles

# ==================== 环境初始化 ====================

# 加载 .env 文件中的环境变量（如 API Key、模型配置等）
# override=True 确保 .env 中的值覆盖系统已有的同名环境变量
load_dotenv(Path(__file__).resolve().parent / ".env", override=True)

# 强制将 stdout/stderr 编码设为 UTF-8，避免 Windows 下中文输出乱码
# errors="replace" 表示遇到无法解码的字节时用替换字符代替，而非抛出异常
for stream in (sys.stdout, sys.stderr):
    if hasattr(stream, "reconfigure"):
        stream.reconfigure(encoding="utf-8", errors="replace")

# 配置日志级别为 INFO，记录服务启动和运行过程中的关键信息
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


class MissingAPIKeyError(Exception):
    """当必需的 LLM API Key 未配置时抛出此异常。

    支持的模型提供商：
    - DashScope（通义千问）: 需要 DASHSCOPE_API_KEY
    - Gemini: 需要 GEMINI_API_KEY（或配置 Vertex AI）
    """


def validate_model_config():
    """校验 LLM 模型配置是否完整。

    根据 LITELLM_MODEL 环境变量判断使用的模型提供商，
    并检查对应的 API Key 是否已配置。

    Raises:
        MissingAPIKeyError: 当必需的 API Key 未设置时抛出

    支持的模型前缀：
    - "dashscope/": 阿里云 DashScope（通义千问系列）
    - "gemini/": Google Gemini 系列
    - 其他前缀: 不做额外校验（如 openai/ 等）
    """
    # 读取模型配置，默认使用 dashscope/qwen3.6-plus
    model = os.getenv("LITELLM_MODEL", "dashscope/qwen3.6-plus")

    # DashScope 模型校验：需要 DASHSCOPE_API_KEY
    if model.startswith("dashscope/") and not os.getenv("DASHSCOPE_API_KEY"):
        raise MissingAPIKeyError(
            "DASHSCOPE_API_KEY environment variable not set for DashScope/Qwen model."
        )

    # Gemini 模型校验：需要 GEMINI_API_KEY（除非使用 Vertex AI）
    if model.startswith("gemini/"):
        # 仅在未配置 Vertex AI 时检查 Gemini API Key
        if not os.getenv("GOOGLE_GENAI_USE_VERTEXAI") == "TRUE":
            if not os.getenv("GEMINI_API_KEY"):
                raise MissingAPIKeyError(
                    "GEMINI_API_KEY environment variable not set and GOOGLE_GENAI_USE_VERTEXAI is not TRUE."
                )


@click.command()
@click.option("--host", default="localhost", help="服务监听地址")
@click.option("--port", default=10002, help="服务监听端口")
def main(host, port):
    """A2A Agent 服务主入口。

    执行流程：
    1. 校验 LLM 模型 API Key 配置
    2. 构建 Agent 能力声明（streaming + A2UI 扩展）
    3. 定义 Agent 技能（skill）和示例
    4. 创建 AgentCard（Agent 名片，供 A2A 客户端发现）
    5. 初始化 AgentExecutor（协议适配层）
    6. 构建 A2A Starlette HTTP 服务
    7. 配置 CORS 中间件（允许前端跨域访问）
    8. 挂载静态文件目录（A2UI 图片资源）
    9. 启动 Uvicorn ASGI 服务器

    Args:
        host: 服务监听地址，默认 "localhost"
        port: 服务监听端口，默认 10002
    """
    try:
        # ========== 步骤 1: 校验模型配置 ==========
        validate_model_config()

        # ========== 步骤 2: 定义 Agent 能力 ==========
        # AgentCapabilities 声明 Agent 支持的功能：
        # - streaming=True: 支持流式响应（SSE）
        # - extensions: 支持 A2UI 协议扩展（动态 UI 生成）
        capabilities = AgentCapabilities(
            streaming=True,
            extensions=[get_a2ui_agent_extension()],
        )

        # ========== 步骤 3: 定义 Agent 技能 ==========
        # AgentSkill 描述 Agent 能做什么，供 A2A 客户端发现和匹配：
        # - id: 技能唯一标识
        # - name: 技能名称
        # - description: 技能描述（LLM 可能据此判断是否路由到此 Agent）
        # - tags: 标签，便于分类检索
        # - examples: 示例查询，帮助用户了解 Agent 能力
        skill = AgentSkill(
            id="test_a2ui",
            name="A2UI Test Assistant",
            description="Helps test plain text and A2UI surface rendering over A2A.",
            tags=["a2ui", "test", "ui"],
            examples=[
                "用 A2UI 展示一个项目状态面板",
                "生成一个包含输入框和按钮的测试表单",
                "解释 A2UI 和普通文本回复的区别",
            ],
        )

        # ========== 步骤 4: 创建 AgentCard ==========
        # AgentCard 是 A2A 协议中的"Agent 名片"，
        # 客户端通过 /.well-known/agent.json 获取此信息来发现和了解 Agent。
        base_url = f"http://{host}:{port}"

        agent_card = AgentCard(
            name="A2UI Test Agent",
            description="A general-purpose assistant for testing A2A + A2UI rendering.",
            url=base_url,  # Agent 服务地址，A2A 客户端通过此 URL 发送请求
            version="1.0.0",
            # 声明 Agent 支持的输入/输出内容类型
            default_input_modes=A2UITestAgent.SUPPORTED_CONTENT_TYPES,
            default_output_modes=A2UITestAgent.SUPPORTED_CONTENT_TYPES,
            capabilities=capabilities,
            skills=[skill],
        )

        # ========== 步骤 5: 初始化 AgentExecutor ==========
        # AgentExecutor 是 A2A 协议适配层，负责：
        # - 解析 A2A 请求消息
        # - 检测客户端 A2UI 扩展支持
        # - 选择 UI/文本模式 Agent
        # - 管理 Task 状态
        agent_executor = A2UITestAgentExecutor(base_url=base_url)

        # ========== 步骤 6: 构建 A2A HTTP 服务 ==========
        # DefaultRequestHandler: 处理 A2A 协议的标准请求（SendMessage/GetTask 等）
        # InMemoryTaskStore: 内存中的任务存储（重启后丢失，适合开发环境）
        request_handler = DefaultRequestHandler(
            agent_executor=agent_executor,
            task_store=InMemoryTaskStore(),
        )

        # A2AStarletteApplication: 基于 Starlette 的 A2A 协议 HTTP 服务
        # 自动注册 A2A 协议路由（如 /, /.well-known/agent.json 等）
        server = A2AStarletteApplication(
            agent_card=agent_card, http_handler=request_handler
        )

        import uvicorn

        # 构建 Starlette ASGI 应用实例
        app = server.build()

        # ========== 步骤 7: 配置 CORS 中间件 ==========
        # 允许前端（CopilotKit，通常运行在 localhost:5173 或 3000）跨域访问
        # 注意：生产环境应限制 allow_origins 为具体域名
        app.add_middleware(
            CORSMiddleware,
            allow_origins=["http://localhost:5173"],
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )

        # ========== 步骤 8: 挂载静态文件目录 ==========
        # 保留静态目录挂载，便于后续 A2UI 测试图片资源；如果目录不存在则跳过。
        # A2UI 中的 Image 组件可能引用本地图片，通过 /static 路径提供访问
        script_dir = os.path.dirname(os.path.abspath(__file__))
        static_dir = os.path.join(script_dir, "static")
        if os.path.isdir(static_dir):
            app.mount("/static", StaticFiles(directory=static_dir), name="static")

        # ========== 步骤 9: 启动 Uvicorn 服务器 ==========
        # Uvicorn 是 ASGI 服务器，负责接收 HTTP 请求并分发给 Starlette 应用
        uvicorn.run(app, host=host, port=port)

    except MissingAPIKeyError as e:
        logger.error(f"Error: {e}")
        exit(1)
    except Exception as e:
        logger.error(f"An error occurred during server startup: {e}")
        exit(1)


if __name__ == "__main__":
    main()
