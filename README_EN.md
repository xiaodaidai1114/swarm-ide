# Swarm-IDE: Self-Organizing Agent Swarm

[中文 README](./README.md)

## Prerequisites

- [Bun](https://bun.sh) >= 1.0
- [Python](https://python.org) >= 3.10 (optional, for world simulation)
- [Docker](https://docker.com) + Docker Compose

## Quick Start

### 1. Start the database

```bash
cd backend
docker compose up -d
```

This starts PostgreSQL (port 5432) and Redis (port 16379).

### 2. Configure environment

```bash
cd backend
cp .env.example .env.local
```

Edit `.env.local` with your LLM credentials:

```bash
# Pick one provider
GLM_API_KEY=your_key
GLM_MODEL=glm-4.7

# Or use OpenRouter
OPENROUTER_API_KEY=your_key
OPENROUTER_MODEL=kimi/kimi-k2.5
```

### 3. Install and run

```bash
cd backend
bun install
bun dev
```

Open http://localhost:3017

### 4. Initialize the database

Required on first run:

```bash
curl -X POST http://127.0.0.1:3017/api/admin/init-db
```

### 5. Start using

Create a Workspace in the UI, then chat in natural language:

> Create 3 sub-agents, send messages to each, then have each create 3 grandchildren

## World Simulation Engine (optional)

`swarm-core-python/` provides a standalone Python simulation backend. The frontend proxies `/api/world/*` to this service (port 3018) automatically.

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

Configure `swarm-core-python/.env`:

```bash
DATABASE_URL=postgresql://postgres:postgres@localhost:5432/swarm
OPENAI_API_KEY=your_key
OPENAI_BASE_URL=https://api.deepseek.com/v1
OPENAI_MODEL=deepseek-chat
```

## MCP Configuration

The backend auto-loads MCP config from these locations (in priority order):

1. Path specified by `MCP_CONFIG_PATH` env var
2. Project root: `mcp.json` / `.mcp.json`
3. `backend/mcp.json` / `backend/.mcp.json`

Example:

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

## Skill Support

Place skill files in `skills/` or `backend/skills/`. The backend scans and injects them into new agents' system prompts. Set `auto-load: true` in a `SKILL.md` frontmatter to enable auto-injection.