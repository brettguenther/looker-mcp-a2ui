# Looker MCP + A2UI Generative Visual Analytics Agent

This project showcases the ability to turn **Looker Model Context Protocol (MCP)** query tools into **native visual components** (charts, KPI cards, tables, and dashboards) inside agent-driven user interfaces. It is built using **Google Agent Development Kit (ADK) v2** and **A2UI v0.9.1**.

Instead of returning raw text or markdown tables, this agent queries Looker via MCP and then outputs a declarative A2UI JSON payload. The client-side renderer translates this payload into native interactive elements (e.g., bar/pie charts, summaries, and tables) safely, securely, and with rich aesthetics.

---

## Architecture Overview

```mermaid
flowchart TB
    User([👤 User]) --> Client["🖥️ Web Browser / Chat Shell\n(A2UI v0.9.1 Renderer)"]
    Client -- "A2A JSON-RPC\n(Passes Looker OAuth Token)" --> AgentServer["🐍 ADK Backend Agent\n(Starlette / Uvicorn)"]

    subgraph BackendAgent ["Backend Agent Service"]
        AgentServer --> Agent["🤖 Looker MCP Agent\n(Gemini Model)"]
        Agent --> Toolset["🛠️ MCPToolset\n(Header Forwarding)"]
        Agent --> A2UIToolset["💻 SendA2uiToClientToolset\n(Lenient A2UI Validator)"]
    end

    Toolset -- "HTTP/SSE + X-Looker-Token" --> MCPServer["☁️ Looker MCP Server\n(Toolbox for Databases)"]
    MCPServer -- "Looker API v4.0" --> LookerInstance["📊 Looker Instance"]

    A2UIToolset -- "A2UI payload (JSON)" --> Client
    Client -- "Renders visual elements" --> User
```

1. **Host Client (Vite Shell or Gemini Enterprise)**: Initiates the chat interface and includes the built-in A2UI v0.9.1 renderer (using Lit and Chart.js).
2. **ADK Agent Backend (`app/`)**: Handles the A2A HTTP handshake, detects the active A2UI version (supports both v0.8 and v0.9.1), injects A2UI schemas/examples into the session, and manages the Gemini conversation runner.
3. **MCP Toolset (`MCPToolset`)**: Connects to a remote Looker MCP server. It uses a **custom header provider** to extract the user's Looker OAuth token from the session state and injects it as `X-Looker-Token: token <token>` on all outgoing MCP requests.
4. **Looker MCP Server**: A database/Looker-enabled Model Context Protocol server that receives the token, authenticates with the Looker API, and executes the queries.

---

## Tech Stack & Features

- **ADK v2 (Agent Development Kit)**: High-level Python framework for building reliable agents.
- **A2UI v0.9.1 & v0.8**: Open, declarative protocol for streaming generative user interfaces.
- **MCP (Model Context Protocol)**: Seamless tool discovery and database querying.
- **Lit, Chart.js, Vite**: Fast, lightweight, and modern frontend stack for native rendering.
- **OAuth Token Forwarding**: Seamless user credential injection across trust boundaries.
- **Progress Tracking**: Real-time heartbeats and thinking snaphosts rendered in the Gemini Enterprise Thinking tab.

---

## Project Structure

```directory
looker-mcp-a2ui/
├── app/                        # Python ADK Backend
│   ├── catalog_schemas/        # Declarative UI component definitions
│   │   ├── 0.8/                # Legacy Gemini Enterprise UI catalog
│   │   └── 0.9/                # A2UI v0.9.1 (Vite chat shell) catalog
│   ├── examples/               # A2UI payload examples for LLM learning
│   ├── agent.py                # Agent core definition & MCP connection
│   ├── agent_executor.py       # A2UI extension session builder & progress tracker
│   ├── config.py               # Environment configuration
│   ├── main.py                 # Starlette app server exposing A2A endpoints
│   └── session_keys.py         # Shared session state keys
├── frontend/                   # Lit + Vite chat shell and A2UI renderer
│   ├── src/
│   │   ├── app.ts              # Chat window & A2UI message processor
│   │   ├── client.ts           # A2A client connector
│   │   └── chart-component.ts  # Native Chart.js component registry
│   └── dist/                   # Built production assets (served by backend)
├── Makefile                    # Task shortcuts
├── pyproject.toml              # Python dependencies
└── README.md                   # This document
```

---

## Developer Quickstart

### 1. Prerequisites

- **Python 3.12+** and **`uv`** package manager.
- **Node.js v20+** and **`npm`** for the frontend.
- A running **Looker MCP server** (e.g. Google Cloud GenAI Toolbox deployed on Cloud Run, or a local SQL/Looker toolbox).

### 2. Configure Environment

Create a `.env` file in the root of `looker-mcp-a2ui/`:

```bash
# General
GOOGLE_CLOUD_PROJECT=your-gcp-project-id
MODEL=gemini-2.5-flash

# Backend URL (matches frontend proxy)
AGENT_URL=http://localhost:8000

# Looker MCP Server URL
MCP_SERVER_URL=https://your-mcp-server-on-cloudrun.run.app/mcp

# OAuth / Token State Configuration
AUTH_ID=system:looker_token
```

### 3. Install Dependencies

Install both backend and frontend environments:

```bash
# Sync Python environment (creates .venv)
make install

# Install frontend Node modules
make frontend-install
```

### 4. Build and Run

You can run both backend and frontend concurrently for local testing:

#### Option A: Build and Run Unified (Recommended)

Compile the frontend and let the Starlette backend serve the web app directly:

```bash
# 1. Build the production frontend assets
make frontend-build

# 2. Launch the backend server
make local-backend
```

Open [http://localhost:8000](http://localhost:8000) in your browser. You will see the gorgeous, dark-themed **Looker MCP Analyst** chat shell.

#### Option B: Hot-Reloading Development (Parallel)

If you want to edit frontend code and see changes instantly:

```bash
# In Terminal 1: Run backend agent on port 8000
make local-backend

# In Terminal 2: Run Vite dev server on port 5173 (with hot-reload)
make frontend-dev
```

Open [http://localhost:5173](http://localhost:5173).

---

## OAuth Token Injection Flow

To authenticate requests to the Looker instance:

1. **User Authentication**: The client (Vite shell or Gemini Enterprise) performs an OAuth flow with Looker.
2. **Context Delivery**: The retrieved Looker token is passed to the agent inside the `RequestContext` under the key specified by `AUTH_ID` (defaulting to `system:looker_token`).
3. **Session Capture**: The `LookerMcpExecutor._prepare_session` method captures this token and stores it in the ADK session state.
4. **Header Ingress**: When the LLM decides to execute an MCP tool, `MCPToolset` calls `set_header_tokens(context)`. The custom header provider reads the token from the session state and formats the headers:
   ```http
   X-Looker-Token: token <looker_oauth_token>
   Authorization: Bearer <gcp_identity_token>
   ```
5. **Authorized Execution**: The MCP server receives the request, forwards the user's `X-Looker-Token` to the Looker API, and executes the query under the user's native Looker credentials and permissions (respecting their content access, row-level security, and role scoping).

---

## Demonstrating Generative UI Visualizations

Try sending these prompts in the chat box:

- 📊 **Category Breakdown**:

  > _"Show me sales by category"_

  _The agent will call `query` via MCP, fetch the JSON dataset, and render a beautiful, native **Chart.js Bar Chart**._

- 📈 **KPI Dashboard**:

  > _"Show me the active customer dashboard"_

  _The agent will compose a dashboard containing **KPI Cards** (Total Sales, Active Customers, AOV) alongside a **Performance Table** listing records._

- 🔗 **Embedded Live Dashboard**:

  > _"Embed the regional sales dashboard"_

  _The agent will generate a Signed SSO Embed URL or retrieve the dashboard embed path, and render a native **WebFrameUrl** (iframe) containing the live, interactive Looker Dashboard._
