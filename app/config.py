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

"""Centralized configuration for the Looker MCP A2UI agent."""

import os
from dotenv import load_dotenv

load_dotenv()

# Google Cloud Settings
GOOGLE_CLOUD_PROJECT: str | None = os.getenv("GOOGLE_CLOUD_PROJECT")
GOOGLE_CLOUD_LOCATION: str = os.getenv("GOOGLE_CLOUD_LOCATION", "global")

A2UI_EXTENSION_URI_V0_8 = "https://a2ui.org/a2a-extension/a2ui/v0.8"
A2UI_EXTENSION_URI = "https://a2ui.org/a2a-extension/a2ui/v0.9"

# Model
DEFAULT_MODEL: str = os.getenv("MODEL", "gemini-3.5-flash")

# Agent Base URL
AGENT_URL: str = os.getenv("AGENT_URL", "http://127.0.0.1:8000")

# Looker MCP Server Settings
MCP_SERVER_URL: str = os.getenv("MCP_SERVER_URL", "http://127.0.0.1:8080/mcp")
LOOKER_AUTH_STATE_KEY: str = os.getenv("AUTH_ID", "system:looker_token")
DEFAULT_MCP_SERVER_MODEL: str = os.getenv("MCP_SERVER_MODEL", "gemini-3.5-flash")

def build_vertex_model_name(model: str | None = None) -> str:
    """Return a fully-qualified Vertex AI model resource name."""
    model = model or DEFAULT_MODEL
    if GOOGLE_CLOUD_PROJECT:
        return (
            f"projects/{GOOGLE_CLOUD_PROJECT}"
            f"/locations/{GOOGLE_CLOUD_LOCATION}"
            f"/publishers/google/models/{model}"
        )
    return model
