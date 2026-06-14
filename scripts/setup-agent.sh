#!/bin/bash

# 切换到 agent 目录
cd "$(dirname "$0")/../agent" || exit 1

# 使用 uv 安装依赖并创建虚拟环境
uv sync
