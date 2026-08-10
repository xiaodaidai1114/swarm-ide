# Swarm-IDE: 自组织的Agent蜂群

[English README](./README_EN.md)

## 环境要求

- [Bun](https://bun.sh) >= 1.0（前端运行时）
- [Python](https://python.org) >= 3.10（世界模拟引擎，可选）
- [Docker](https://docker.com) + Docker Compose（数据库依赖）

## 快速开始

### 1. 启动数据库

```bash
cd backend
docker compose up -d
```

启动 PostgreSQL（端口 5432）和 Redis（端口 16379）。

### 2. 配置环境变量

```bash
cd backend
cp .env.example .env.local
```

编辑 `.env.local`，填写 LLM 密钥和模型：

```bash
# 选填一组即可
GLM_API_KEY=your_key
GLM_MODEL=glm-4.7

# 或使用 OpenRouter
OPENROUTER_API_KEY=your_key
OPENROUTER_MODEL=kimi/kimi-k2.5
```

### 3. 安装依赖并启动

```bash
cd backend
bun install
bun dev
```

打开 http://localhost:3017

### 4. 初始化数据库

首次运行需要建表：

```bash
curl -X POST http://127.0.0.1:3017/api/admin/init-db
```

### 5. 开始使用

在页面中创建一个 Workspace，然后用自然语言对话即可：

> 创建 3 个子 Agent，给他们分别发消息，让他们再各自创建 3 个孙 Agent

## 世界模拟引擎（可选）

`swarm-core-python/` 提供独立的 Python 世界模拟后端。前端已配置代理，`/api/world/*` 请求会自动转发到该服务（端口 3018）。

```bash
cd swarm-core-python
python -m venv .venv

# Windows
.venv\Scripts\activate
# Linux / macOS
source .venv/bin/activate

pip install -r requirements.txt
uvicorn main:app --reload --port 3018
```

在 `swarm-core-python/.env` 中配置：

```bash
DATABASE_URL=postgresql://postgres:postgres@localhost:5432/swarm
OPENAI_API_KEY=your_key
OPENAI_BASE_URL=https://api.deepseek.com/v1
OPENAI_MODEL=deepseek-chat
```

## MCP 配置

后端自动加载 MCP 配置文件，按优先级查找：

1. `MCP_CONFIG_PATH` 环境变量指定的路径
2. 项目根目录 `mcp.json` / `.mcp.json`
3. `backend/mcp.json` / `backend/.mcp.json`

示例：

```json
{
  "mcpServers": {
    "my-server": {
      "type": "stdio",
      "command": "python",
      "args": ["-m", "your_mcp_server_module"],
      "env": { "TOKEN": "xxx" },
      "timeoutMs": 30000
    }
  }
}
```

## Skill 支持

将技能文件放入 `skills/` 或 `backend/skills/` 目录，后端会自动扫描并注入到新 Agent 的系统提示中。在 `SKILL.md` 的 frontmatter 中设置 `auto-load: true` 可让技能自动注入。