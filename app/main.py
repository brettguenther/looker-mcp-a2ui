# Copyright 2026 Google LLC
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

"""Main entry point for the Looker MCP A2UI agent."""

import os
from pathlib import Path

import uvicorn
from a2a.server import tasks
from a2a.server.apps import A2AStarletteApplication
from starlette.middleware.cors import CORSMiddleware
from starlette.responses import JSONResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from app.agent import LookerMcpAgent
from app.agent_executor import ProgressAwareRequestHandler, LookerMcpExecutor
from app.config import AGENT_URL

# 1. Instantiate the Agent, Executor, and Request Handler
agent = LookerMcpAgent(base_url=AGENT_URL)
agent_card = agent.agent_card

executor = LookerMcpExecutor(base_url=AGENT_URL, agent=agent)

# Progress handler supports the poll-driven thinking tab updates in Gemini Enterprise
request_handler = ProgressAwareRequestHandler(
    agent_executor=executor,
    task_store=tasks.InMemoryTaskStore(),
    native_progress=executor.native_progress,
)

# 2. Build the A2A Starlette Application
app = A2AStarletteApplication(
    agent_card=agent_card,
    http_handler=request_handler,
).build()


async def feedback_handler(request):
    """Placeholder feedback handler."""
    return JSONResponse({"status": "ok"})

app.routes.append(Route("/feedback", feedback_handler, methods=["POST"]))

# 3. Configure CORS to allow local Vite frontend connection
_cors_origins = [
    "http://localhost:5173",  # Vite frontend dev server
    "http://localhost:8000",
    "http://localhost:8080",
    "http://127.0.0.1:5173",
    "http://127.0.0.1:8000",
    "http://127.0.0.1:8080",
]
if AGENT_URL and AGENT_URL not in _cors_origins:
    _cors_origins.append(AGENT_URL)

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 4. Serve the built frontend if it exists
frontend_dist = Path(__file__).parent.parent / "frontend" / "dist"
if frontend_dist.is_dir():
    app.routes.append(
        Mount("/", app=StaticFiles(directory=str(frontend_dist), html=True))
    )

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", 8000)))
