# POC Chat Application

A full-stack AI chat application built with Next.js 15, FastAPI, LangGraph, and CopilotKit. Supports persistent multi-turn conversations, thread management with a sidebar, auto-generated thread titles, and extensible tool calling via MCP.

---

## Architecture Overview

```
┌─────────────────────────────────────────────────────────────┐
│                        Frontend (Next.js 15)                │
│                                                             │
│  ┌─────────────┐   ┌───────────────────────────────────┐   │
│  │  Sidebar    │   │  CopilotKit Chat (CopilotChat UI) │   │
│  │  Thread     │   │  runtimeUrl → localhost:8000      │   │
│  │  History    │   │  agent="chat_agent"               │   │
│  │  + Refresh  │   │  threadId={threadId}              │   │
│  └─────────────┘   └───────────────────────────────────┘   │
│         │                        │                          │
│   GET /api/query_history   CopilotKit Protocol              │
└─────────┼────────────────────────┼────────────────────────-─┘
          │                        │
          ▼                        ▼
┌─────────────────────────────────────────────────────────────┐
│                    Backend (FastAPI + LangGraph)             │
│                                                             │
│   GET /api/threads          POST /copilotkit               │
│   (thread listing)          (AG-UI v2 protocol)            │
│          │                        │                         │
│   AsyncPostgresSaver    LangGraph StateGraph               │
│   (checkpoints table)   agent → tools → agent             │
│          │                        │                         │
│       PostgreSQL           OpenAI gpt-4o-mini              │
│          │                 + MCP Tools (optional)           │
└──────────┼─────────────────────────────────────────────────┘
           │
┌──────────┴────────────────────────┐
│  Docker                           │
│  ┌────────────┐  ┌─────────────┐  │
│  │ PostgreSQL │  │ Security    │  │
│  │ :5432      │  │ MCP Server  │  │
│  │            │  │ :8001       │  │
│  └────────────┘  └─────────────┘  │
└───────────────────────────────────┘
```

---

## Prerequisites

- **Python 3.10+**
- **Node.js 18+** and npm
- **Docker & Docker Compose**
- **OpenAI API Key**

---

## Project Structure

```
poc-chat-app/
├── backend/
│   ├── agent/
│   │   ├── agent_factory.py          # LangGraph agent (gpt-4o-mini + tools)
│   │   ├── tools.py                  # Basic tools + MCP tool loader
│   │   └── __init__.py
│   ├── server/
│   │   ├── app.py                    # FastAPI app, AG-UI v2 endpoint, startup
│   │   ├── context.py                # Server-level state (agent, checkpointer)
│   │   ├── title_generator.py        # LLM-based thread title generation
│   │   └── routes/
│   │       └── history.py            # GET /api/threads endpoint
│   ├── models/
│   │   └── agent_event.py            # Pydantic models
│   ├── main.py                       # Entrypoint (Uvicorn)
│   ├── requirements.txt
│   ├── .env                          # Environment variables (create this)
│   └── docker-compose-postgress.yml  # PostgreSQL + MCP server
│
└── frontend/
    ├── app/
    │   ├── page.tsx                  # Root page
    │   ├── layout.tsx                # Root layout with Redux provider
    │   ├── providers.tsx             # Redux store wrapper
    │   ├── hooks/
    │   │   └── useThreadManagement.ts # Thread ID state + sessionStorage
    │   └── api/
    │       ├── copilotkit/route.ts   # CopilotKit Next.js route (unused proxy)
    │       └── query_history/route.ts # Proxies GET /api/threads from backend
    ├── components/
    │   ├── chat-interface/
    │   │   ├── workspace.tsx         # Main layout: sidebar + CopilotKit chat
    │   │   └── chat-history.tsx      # Thread list sidebar with refresh button
    │   └── ui/
    │       ├── sidebar.tsx
    │       └── button.tsx
    ├── redux/
    │   ├── store.ts
    │   └── copilotkit/reducer.ts     # threadId, isNewThread state
    ├── package.json
    └── next.config.js
```

---

## Installation & Setup

### Step 1 — Start Docker Services (PostgreSQL + MCP Server)

```bash
cd poc-chat-app/backend
docker compose -f docker-compose-postgress.yml up -d
```

This starts:
- **PostgreSQL 16** on `localhost:5432` — stores LangGraph checkpoints (conversation history)
- **Security MCP Server** on `localhost:8001` — SecOps tools (WAF scan, port scan, etc.) — requires the `securitymcp:latest` Docker image

Verify they're running:
```bash
docker compose -f docker-compose-postgress.yml ps
```

> **Note:** The `securitymcp:latest` image must be built/pulled separately. If it's unavailable, the backend starts fine and falls back to 3 basic tools (echo, get_time, add_numbers).

---

### Step 2 — Backend Setup

#### 2a. Create virtual environment

```bash
cd poc-chat-app/backend
python -m venv .venv
source .venv/bin/activate   # On Windows: .venv\Scripts\activate
```

#### 2b. Install dependencies

```bash
pip install -r requirements.txt
```

#### 2c. Create `.env` file

Create `poc-chat-app/backend/.env`:

```env
OPENAI_API_KEY=sk-proj-your-openai-api-key-here
DATABASE_URL=postgresql://finops_user:finops_secure_password_123@localhost:5432/finops_checkpoints
```

- `OPENAI_API_KEY` — **Required.** Get from [platform.openai.com](https://platform.openai.com/api-keys)
- `DATABASE_URL` — **Optional.** If omitted, the backend uses in-memory storage (history lost on restart)

#### 2d. Start the backend

```bash
cd poc-chat-app/backend
source .venv/bin/activate
python main.py
```

Expected output:
```
[SECOPS] Attempting to load tools from MCP server...
[SECOPS] Successfully loaded 12 tools   ← if MCP server is up
  (or)
[SECOPS] Failed to load tools — falling back to basic tools
Agent binding 3 total tools: ['echo_tool', 'get_time_tool', 'add_numbers']
INFO: Uvicorn running on http://0.0.0.0:8000
```

Backend runs on **http://localhost:8000**.

---

### Step 3 — Frontend Setup

#### 3a. Install dependencies

```bash
cd poc-chat-app/frontend
npm install
```

#### 3b. Start the frontend

```bash
npm run dev
```

Frontend runs on **http://localhost:3000**.

---

## Running the App

1. Open **http://localhost:3000** in your browser
2. A new thread ID is generated automatically on first load
3. Type a message — responses stream in token by token
4. Click **"+ New Chat"** in the sidebar to start a new thread
5. Click **"Refresh"** in the sidebar to load all saved threads from the database
6. Click any thread in the sidebar to switch to it

---

## How It Works

### Thread Persistence

Every conversation is saved to PostgreSQL via LangGraph's `AsyncPostgresSaver`. Each message exchange creates a checkpoint. On reconnect, the agent resumes from the latest checkpoint for that `threadId`.

### Thread Titles

The first time a thread is viewed in the sidebar, the backend:
1. Reads the first user message from the checkpoint
2. Calls OpenAI to generate a short descriptive title
3. Caches the title in checkpoint metadata (never regenerated after that)

### Streaming

The backend uses `astream(stream_mode="messages")` which yields `(AIMessageChunk, metadata)` tuples. These are serialized as Server-Sent Events using the AG-UI v2 protocol and consumed by the CopilotKit client in the browser.

### MCP Tools

On startup, the backend attempts to load tools from the Security MCP server at `http://localhost:8001/mcp`. If the server is unreachable, it falls back gracefully to the 3 basic tools. Tools are loaded once at startup and bound to the LLM.

---

## Environment Variables Reference

### Backend (`backend/.env`)

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `OPENAI_API_KEY` | Yes | — | OpenAI API key |
| `DATABASE_URL` | No | — | PostgreSQL connection string. Falls back to in-memory if not set |

### Frontend

No `.env` needed. The backend URL is hardcoded to `http://localhost:8000` in `workspace.tsx` (`runtimeUrl`) and `app/api/query_history/route.ts`.

---

## Tech Stack

| Layer | Technology |
|-------|------------|
| Frontend framework | Next.js 15 + React 19 + TypeScript |
| Chat UI | CopilotKit v1.54 (`@copilotkit/react-core`, `@copilotkit/react-ui`) |
| State management | Redux Toolkit + React Redux |
| Styling | Tailwind CSS 3.4 |
| Backend framework | FastAPI + Uvicorn |
| Agent orchestration | LangGraph 1.0 |
| LLM | OpenAI `gpt-4o-mini` |
| Persistence | PostgreSQL 16 via `langgraph-checkpoint-postgres` |
| Agent protocol | AG-UI v2 (`ag-ui-langgraph[fastapi]`) |
| External tools | MCP via `langchain-mcp-adapters` |

---

## Troubleshooting

**Backend won't start — `OPENAI_API_KEY` error**
Make sure `backend/.env` exists with a valid key and that `load_dotenv()` is called at the top of `main.py` before any imports.

**No threads in sidebar after chatting**
Click the **Refresh** button. The sidebar does not auto-refresh — this is intentional. If threads still don't appear, check that `DATABASE_URL` is set and PostgreSQL is running (`docker compose ps`).

**Streaming stops / no response visible**
Ensure the backend is running on port 8000 and CORS is not blocked. Check the browser network tab for `POST http://localhost:8000/copilotkit` — it should return a streaming response.

**MCP tools not loading**
The `security-mcp` container must be running and the `securitymcp:latest` image must exist locally. Check with `docker ps`. The backend falls back to basic tools if this fails — this is logged at startup.

**Port already in use**
- Backend (8000): `lsof -ti:8000 | xargs kill`
- Frontend (3000): `lsof -ti:3000 | xargs kill`

---

---

## Known Issue — Streaming Interrupted on Thread Switch (CopilotKit)

**Reported to:** CopilotKit Team
**Severity:** High — breaks ongoing long-running agent tasks

### Description

When a long-running agent task (e.g., a WAF scan or detailed port scan via the SecOps MCP tools) is in progress and the user switches to a different thread, then switches back to the original thread, the streaming connection is permanently lost. The `agent/connect` call is made correctly, but the ongoing stream is not resumed — the response is dropped mid-execution.

### Replication Steps

1. Start the application (`npm run dev` + `python main.py`)
2. Create **two new chat threads** using the **"+ New Chat"** button
3. Click **"Refresh"** in the sidebar to confirm both threads appear
4. In **Thread 1**, send a message that triggers a long-running scan, e.g.:
   > *"Run a detailed port scan on axiomio.com"*
5. While the scan is actively streaming (tokens appearing in the UI), click **Thread 2** in the sidebar
6. Immediately click back to **Thread 1**
7. **Observe:** `agent/connect` is called (visible in browser network tab / backend logs), but the streaming output does not resume. The response is cut off at the point of switching.

### Expected Behavior

On returning to Thread 1, the CopilotKit client should either:
- Resume receiving the ongoing stream, or
- Display the partial response that was already generated before the switch

### Actual Behavior

The stream is permanently interrupted. No further tokens are delivered. The chat appears stuck at whatever was rendered before the thread switch, and the run is effectively lost.

### Environment

| Component | Version |
|-----------|---------|
| `@copilotkit/react-core` | 1.54.0 |
| `@copilotkit/react-ui` | 1.54.0 |
| `@copilotkit/runtime` | 1.54.0 |
| `ag-ui-langgraph[fastapi]` | ≥0.0.28 |
| `langgraph` | ≥1.0.0 |
| Backend | FastAPI + custom AG-UI v2 endpoint |
| Streaming mode | `astream(stream_mode="messages")` |

### Notes

- The backend agent **does continue executing** after the switch (the LangGraph graph keeps running). The issue is purely on the client-side stream reconnection.
- `agent/connect` is triggered correctly by the `key={threadId}` prop remount on `CopilotKitProvider`, but it does not pick up the in-progress run.
- This pattern (`key={threadId}` on `CopilotKitProvider` to force remount on thread switch) is used intentionally to load thread history — but it conflicts with live stream recovery.
- Reproducible consistently with any long-running tool call (WAF scan, port scan, etc.) via the MCP server.
