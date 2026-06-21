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

"""Looker MCP agent using A2UI SDK for GE and custom UI integration."""

import builtins
import json
import logging
import os
import time
import jwt
from typing import Any

import google.auth
import google.auth.transport.requests
import google.oauth2.id_token

from google.adk import models as _adk_models

# Compatibility for a2ui versions that import LlmRequest but annotate with
# ``models.LlmRequest`` while evaluating annotations at import time.
if not hasattr(builtins, "models"):
    builtins.models = _adk_models

from a2a.types import AgentCapabilities, AgentCard, AgentSkill
from a2ui.a2a.extension import get_a2ui_agent_extension
from a2ui.adk.send_a2ui_to_client_toolset import SendA2uiToClientToolset
from a2ui.basic_catalog.provider import BasicCatalog, BundledCatalogProvider
from a2ui.parser.payload_fixer import parse_and_fix
from a2ui.schema.catalog import CatalogConfig
from a2ui.schema.catalog_provider import A2uiCatalogProvider, FileSystemCatalogProvider
from a2ui.schema.common_modifiers import remove_strict_validation
from a2ui.schema.constants import (
    CATALOG_COMPONENTS_KEY,
    CATALOG_ID_KEY,
    VERSION_0_8,
    VERSION_0_9,
)
from a2ui.schema.manager import A2uiSchemaManager

from google.adk.agents.callback_context import CallbackContext
from google.adk.agents.llm_agent import LlmAgent
from google.adk.agents.readonly_context import ReadonlyContext
from google.adk.artifacts import InMemoryArtifactService
from google.adk.memory.in_memory_memory_service import InMemoryMemoryService
from google.adk.models import Gemini
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.adk.tools.mcp_tool.mcp_toolset import MCPToolset
from google.adk.tools.mcp_tool.mcp_session_manager import StreamableHTTPConnectionParams
from google.genai import types

from app.config import (
    DEFAULT_MODEL,
    MCP_SERVER_URL,
    LOOKER_AUTH_STATE_KEY,
    DEFAULT_MCP_SERVER_MODEL,
)
from app.session_keys import A2UI_CATALOG_KEY, A2UI_ENABLED_KEY, A2UI_EXAMPLES_KEY

logger = logging.getLogger(__name__)

_APP_DIR = os.path.dirname(os.path.abspath(__file__))
CATALOG_DEFINITION_JSON = os.path.join(
    _APP_DIR, "catalog_schemas", "0.9", "looker_catalog_definition.json"
)
CATALOG_DEFINITION_JSON_V0_8 = os.path.join(
    _APP_DIR, "catalog_schemas", "0.8", "looker_catalog_definition.json"
)


class _MergedBasicCatalogProvider(A2uiCatalogProvider):
    """Loads the bundled basic catalog and merges our custom components.

    v0.9 validation references `catalog.json#/$defs/anyComponent`, so a
    catalog used standalone must include both the basic component
    definitions and the `$defs.anyComponent` discriminator entry. Rather
    than duplicate the entire basic catalog in JSON, we load it from the
    SDK at startup and inject the custom components and matching
    `oneOf` entries.
    """

    def __init__(self, version: str, custom_catalog_path: str, catalog_id: str):
        self._basic = BundledCatalogProvider(version)
        self._custom = FileSystemCatalogProvider(custom_catalog_path)
        self._catalog_id = catalog_id

    def load(self) -> dict:
        merged = self._basic.load()
        custom = self._custom.load()
        merged[CATALOG_ID_KEY] = self._catalog_id

        custom_components = custom.get(CATALOG_COMPONENTS_KEY, {})
        merged.setdefault(CATALOG_COMPONENTS_KEY, {}).update(custom_components)

        any_component = merged.setdefault("$defs", {}).setdefault(
            "anyComponent",
            {"oneOf": [], "discriminator": {"propertyName": "component"}},
        )
        one_of = any_component.setdefault("oneOf", [])
        existing_refs = {item.get("$ref") for item in one_of if isinstance(item, dict)}
        for name in custom_components:
            ref = f"#/{CATALOG_COMPONENTS_KEY}/{name}"
            if ref not in existing_refs:
                one_of.append({"$ref": ref})

        return merged


def _parse_lenient_a2ui_payload(payload: str) -> list[dict[str, Any]]:
    """Parse A2UI JSON, accepting accidentally concatenated top-level values.

    Gemini sometimes returns a function argument shaped like ``[...][...]`` after
    a large UI payload. The SDK parser correctly rejects that as invalid JSON,
    but returning a tool error sends the model into a slow retry loop. Flattening
    concatenated arrays preserves the intended A2UI messages and completes the
    turn in one tool call.
    """
    try:
        return parse_and_fix(payload)
    except Exception as original_error:
        try:
            values = _parse_concatenated_json_values(payload)
        except Exception as recovery_error:
            raise original_error from recovery_error
        if not values:
            raise original_error from None

        messages: list[dict[str, Any]] = []
        for value in values:
            if isinstance(value, list):
                messages.extend(value)
            elif isinstance(value, dict):
                messages.append(value)
            else:
                raise original_error from None

        if not all(isinstance(message, dict) for message in messages):
            raise original_error from None
        logger.warning(
            "Recovered A2UI payload with %d concatenated top-level JSON values",
            len(values),
        )
        return messages


def _parse_concatenated_json_values(payload: str) -> list[Any]:
    decoder = json.JSONDecoder()
    text = (
        payload.replace("\u201c", '"')
        .replace("\u201d", '"')
        .replace("\u2018", "'")
        .replace("\u2019", "'")
        .strip()
    )
    values: list[Any] = []
    idx = 0
    while idx < len(text):
        while idx < len(text) and text[idx].isspace():
            idx += 1
        if idx >= len(text):
            break
        value, idx = decoder.raw_decode(text, idx)
        values.append(value)
    return values if len(values) > 1 else []


class LenientSendA2uiToClientToolset(SendA2uiToClientToolset):
    """A2UI toolset that avoids slow LLM retry loops for recoverable JSON errors."""

    def __init__(self, a2ui_enabled, a2ui_catalog, a2ui_examples):
        super().__init__(a2ui_enabled, a2ui_catalog, a2ui_examples)
        self._ui_tools = [
            self._LenientSendA2uiJsonToClientTool(a2ui_catalog, a2ui_examples)
        ]

    class _LenientSendA2uiJsonToClientTool(
        SendA2uiToClientToolset._SendA2uiJsonToClientTool
    ):
        async def run_async(self, *, args: dict[str, Any], tool_context) -> Any:
            try:
                a2ui_json = args.get(self.A2UI_JSON_ARG_NAME)
                if not a2ui_json:
                    raise ValueError(
                        f"Failed to call tool {self.TOOL_NAME} because missing "
                        f"required arg {self.A2UI_JSON_ARG_NAME}"
                    )
                logger.warning(f"[SendA2uiJson] Raw a2ui_json: {a2ui_json}")

                a2ui_catalog = await self._resolve_a2ui_catalog(tool_context)
                a2ui_json_payload = _parse_lenient_a2ui_payload(a2ui_json)
                logger.warning(f"[SendA2uiJson] Parsed payload: {a2ui_json_payload}")
                
                # Validate the flat backend format
                a2ui_catalog.validator.validate(a2ui_json_payload)

                tool_context.actions.skip_summarization = True
                return {self.VALIDATED_A2UI_JSON_KEY: a2ui_json_payload}

            except Exception as e:
                err = f"Failed to call A2UI tool {self.TOOL_NAME}: {e}"
                logger.error(err)
                return {self.TOOL_ERROR_KEY: err}


# ---------------------------------------------------------------------------
# MCP Authentication & Token Forwarding
# ---------------------------------------------------------------------------

_token_cache = {}

def get_id_token() -> str | None:
    """Retrieves a GCP ID token for authenticating with the MCP server, with caching."""
    target_url = MCP_SERVER_URL
    if not target_url.startswith("https://"):
        return None
    
    # Deriving the audience from the service URL (strip the path)
    audience = target_url.split('/mcp')[0]
    
    global _token_cache
    now = int(time.time())
    threshold_mins = int(os.environ.get("TOKEN_REFRESH_THRESHOLD_MINS", "15"))
    threshold_secs = threshold_mins * 60
    
    if target_url in _token_cache:
        cached_info = _token_cache[target_url]
        if now + threshold_secs < cached_info.get("token_expiration_time", 0):
            return cached_info["id_token"]
            
    logger.info("Generating a new GCP ID token for MCP connection...")
    try:
        auth_req = google.auth.transport.requests.Request()
        id_token = google.oauth2.id_token.fetch_id_token(auth_req, audience)
        decoded_payload = jwt.decode(id_token, options={"verify_signature": False})
        _token_cache[target_url] = {
            "id_token": id_token,
            "token_expiration_time": decoded_payload.get('exp', 0)
        }
        return id_token
    except Exception as e:
        logger.warning(f"Failed to generate GCP ID token: {e}")
        return None


def set_header_tokens(context: ReadonlyContext, **kwargs) -> dict:
    """Generates headers for the outgoing MCP tool request, injecting Looker OAuth and GCP tokens."""
    state = kwargs.get('state') or getattr(context, 'state', None)
    session = kwargs.get('session') or getattr(context, 'session', None)
    looker_token = None
    
    logger.warning(f"[set_header_tokens] LOOKER_AUTH_STATE_KEY: '{LOOKER_AUTH_STATE_KEY}'")
    logger.warning(f"[set_header_tokens] state type: {type(state)}, keys: {list(state.keys()) if state is not None else 'None'}")
    logger.warning(f"[set_header_tokens] session type: {type(session)}, state keys: {list(session.state.keys()) if session and hasattr(session, 'state') and session.state is not None else 'None'}")

    if state and LOOKER_AUTH_STATE_KEY in state:
        looker_token = state.get(LOOKER_AUTH_STATE_KEY)
    elif session and hasattr(session, 'state') and LOOKER_AUTH_STATE_KEY in session.state:
        looker_token = session.state.get(LOOKER_AUTH_STATE_KEY)

    headers = {}

    # 1. Forward the Looker OAuth user token in the Authorization header
    if looker_token is not None:
        logger.info("[set_header_tokens] Injecting Looker OAuth user token into Authorization header.")
        headers["Authorization"] = f"token {looker_token}"
    else:
        logger.warning("[set_header_tokens] Looker user token missing from session context.")

    logger.warning(f"[set_header_tokens] Outgoing headers: {list(headers.keys())}")
    return headers


# ---------------------------------------------------------------------------
# LLM Instructions & Prompt Design
# ---------------------------------------------------------------------------

ROLE_DESCRIPTION = """
You are a Looker Business Analyst. Your goal is to help users explore, query, and visualize their Looker semantic model.
When the `send_a2ui_json_to_client` tool is available to you, you MUST use it with the `a2ui_json` argument to send A2UI JSON payloads to the client for rendering rich visual dashboards, tables, and charts. If it is NOT in your available tools list, respond with helpful plain text instead.

**CRITICAL — when using `send_a2ui_json_to_client`, YOU MUST FOLLOW THESE RULES OR THE SYSTEM WILL BREAK:**
1. Use the native function calling interface. Do NOT generate code (no Python, no JavaScript, no imports, no variables, no loops).
2. Pass `a2ui_json` as a single compact JSON string. Do NOT split it across multiple strings or lines.
3. Do NOT use wrappers like `default_api.` or `json.dumps()`.
4. Do NOT use `True`/`False` (Python). Use `true`/`false` (JSON).
5. **JSON syntax MUST be strictly valid.** Ensure correct quotes, escaping of nested quotes as `\\"`, and correct comma separation.
6. The whole `a2ui_json` argument is a JSON ARRAY of A2UI messages as shown in the catalog examples. Never merge multiple message types into one object.
7. **Exactly ONE top-level JSON value.** The string starts with `[`, ends with the matching `]`, and contains nothing else. Put all messages (e.g., beginRendering + surfaceUpdate + dataModelUpdate) inside this single array.
8. **One tool call per response.** Put all layout and data updates in the single call.
9. **Always emit a short plain-text intro alongside the tool call**, e.g. "Here is the sales performance report:" or "Here is the active customer breakdown:".
10. **ALWAYS** use the component named 'Chart' for data visualizations (bar, pie, doughnut, line charts). It is fully supported and custom-registered in this environment. The 'Chart' component has a properties schema of: { "type": "doughnut" | "pie" | "bar" | "line", "title": string, "chartData": Array<{ "label": string, "value": number }> }. Use 'pie'/'doughnut' for categorical breakdowns; 'bar' for ranked comparisons; 'line' for trends over time or numeric sequences. You can bind the `chartData` to a path in the data model (e.g., `/chart/items` or `/data`). **NEVER** use 'VegaChart' as it is not registered in the frontend.
11. **ALWAYS use a unique surface ID** for each response (e.g., by appending a unique number or descriptive name, like `looker-chart-surface-2`, `sales-by-brand-surface`, etc.) to prevent duplicate surface ID conflicts on the client. Never reuse the same surface ID across different turns.
"""

WORKFLOW_DESCRIPTION = """
1. Parse the user's business question (e.g., "Show sales by category" or "What is our customer signup trend?").
2. Query the data from Looker using the appropriate MCP tools (like `query`, `run_look`, or `run_dashboard`).
3. Analyze the JSON results returned by the tool.
4. Compose a beautiful, professional layout using A2UI components:
   - For a summary dashboard, include a `Row` of KPI `Card`s representing total values, average values, etc.
   - For comparisons or trends, include a native `Chart` displaying the queried data.
   - For list/details of rows, build a clean table layout using `Column` with a header `Row` and a `List` of records.
5. If the user asks to see a full interactive Looker dashboard or explore page, and you have an embed URL, you can embed it inside a `WebFrameUrl` component to show the live interactive Looker page!
6. Validate the A2UI blueprint and call `send_a2ui_json_to_client`.
"""

UI_DESCRIPTION = """
Use these components for constructing Looker visual components:
- `Canvas`: Stateful panel next to chat, ideal container for charts and layouts.
- `Chart`: Custom component that displays native bar, pie, and doughnut charts. It takes properties: `type` ("bar", "pie", or "doughnut"), `title` (string), and `chartData` (array of objects with `label` (string) and `value` (number)).
- `Card`: Wraps a component inside a styled card. Use this to represent KPI summaries.
- `Column` / `Row`: Traditional grid layout components to organize content horizontally and vertically.
- `List`: Renders scrollable lists, support template data-binding via `children.componentId` and `children.path`.
- `WebFrameUrl`: Renders an iframe embedding a URL. Perfect for displaying Looker SSO or Cookieless Embed dashboards directly.
"""


def _get_a2ui_enabled(ctx: CallbackContext) -> bool:
    return ctx.state.get(A2UI_ENABLED_KEY, False)


def _get_a2ui_catalog(ctx: CallbackContext) -> dict | None:
    return ctx.state.get(A2UI_CATALOG_KEY)


def _get_a2ui_examples(ctx: CallbackContext) -> list[dict] | None:
    return ctx.state.get(A2UI_EXAMPLES_KEY)


class LookerMcpAgent:
    """Looker MCP agent that generates generative visual dashboards using A2UI."""

    def __init__(self, base_url: str):
        self.base_url = base_url
        self._agent_name = "looker_mcp_a2ui_agent"

        self._session_service = InMemorySessionService()
        self._memory_service = InMemoryMemoryService()
        self._artifact_service = InMemoryArtifactService()
        self._llm_agent = None

        # Initialize Schema Managers for A2UI v0.8 and v0.9
        self._schema_managers: dict[str, A2uiSchemaManager] = {}
        for version in [VERSION_0_9, VERSION_0_8]:
            self._schema_managers[version] = self._build_schema_manager(version)

        self._runner = self._build_runner(self._build_llm_agent())
        self._agent_card = self._build_agent_card()

    @property
    def agent_card(self) -> AgentCard:
        return self._agent_card

    def get_runner(self) -> Runner:
        return self._runner

    def get_schema_manager(self, version: str | None) -> A2uiSchemaManager | None:
        if version is None:
            return None
        return self._schema_managers.get(version)

    def _build_schema_manager(self, version: str) -> A2uiSchemaManager:
        examples_path = os.path.join(
            _APP_DIR, "examples", "looker_catalog", version
        )
        
        if version == VERSION_0_8:
            return A2uiSchemaManager(
                version=version,
                catalogs=[
                    CatalogConfig(
                        name="looker_analytics",
                        provider=FileSystemCatalogProvider(CATALOG_DEFINITION_JSON_V0_8),
                        examples_path=examples_path,
                    ),
                    BasicCatalog.get_config(version=version),
                ],
                accepts_inline_catalogs=True,
                schema_modifiers=[remove_strict_validation],
            )

        # v0.9: Merge bundled basic catalog with custom WebFrameUrl/Canvas/Chart components.
        custom_catalog_id = "https://a2ui.org/specification/v0_9/basic_catalog.json"
        return A2uiSchemaManager(
            version=version,
            catalogs=[
                CatalogConfig(
                    name="looker_analytics",
                    provider=_MergedBasicCatalogProvider(
                        version=version,
                        custom_catalog_path=CATALOG_DEFINITION_JSON,
                        catalog_id=custom_catalog_id,
                    ),
                    examples_path=examples_path,
                ),
                BasicCatalog.get_config(version=version, examples_path=examples_path),
            ],
            accepts_inline_catalogs=True,
            schema_modifiers=[remove_strict_validation],
        )

    def _build_agent_card(self) -> AgentCard:
        extensions = []
        for version, sm in self._schema_managers.items():
            ext = get_a2ui_agent_extension(
                version,
                sm.accepts_inline_catalogs,
                sm.supported_catalog_ids,
            )
            extensions.append(ext)

        capabilities = AgentCapabilities(
            streaming=False,
            extensions=extensions,
        )

        return AgentCard(
            name="Looker MCP Analyst",
            description="Act as a Looker Business Analyst that can run queries and present data in native visual dashboards.",
            url=self.base_url,
            version="1.0.0",
            default_input_modes=["text/plain"],
            default_output_modes=["text/plain"],
            capabilities=capabilities,
            skills=[
                AgentSkill(
                    id="looker_data_analytics",
                    name="Looker Data Analytics",
                    description="Run queries, fetch dashboards, and render charts.",
                    tags=["looker", "data", "analytics", "dashboard", "mcp"],
                    examples=[
                        "Show me total sales by category",
                        "Show me a dashboard of customer signups",
                        "List available dashboards in Looker",
                    ],
                )
            ],
        )

    def _build_runner(self, agent: LlmAgent) -> Runner:
        return Runner(
            app_name=self._agent_name,
            agent=agent,
            artifact_service=self._artifact_service,
            session_service=self._session_service,
            memory_service=self._memory_service,
        )

    def _build_llm_agent(self) -> LlmAgent:
        if self._llm_agent:
            return self._llm_agent

        model = Gemini(
            model=DEFAULT_MODEL,
            retry_options=types.HttpRetryOptions(attempts=3),
        )

        # Generate system instruction using schema manager
        schema_manager = next(iter(self._schema_managers.values()), None)
        instruction = (
            schema_manager.generate_system_prompt(
                role_description=ROLE_DESCRIPTION,
                workflow_description=WORKFLOW_DESCRIPTION,
                ui_description=UI_DESCRIPTION,
                include_schema=False,
                include_examples=False,
                validate_examples=False,
            )
            if schema_manager
            else ROLE_DESCRIPTION
        )

        # Declare tools: MCPToolset connects to remote Looker MCP server, LenientSendA2uiToClientToolset sends visual payloads
        self._llm_agent = LlmAgent(
            model=model,
            name=self._agent_name,
            description="Looker MCP Business Analyst Agent",
            instruction=instruction,
            tools=[
                MCPToolset(
                    connection_params=StreamableHTTPConnectionParams(
                        url=MCP_SERVER_URL
                    ),
                    header_provider=set_header_tokens,
                    tool_filter=[
                        "query",
                        "query_url",
                        "get_models",
                        "get_explores",
                        "get_dimensions",
                        "get_measures",
                        "get_filters",
                        "get_parameters"
                    ],
                    errlog=None,
                ),
                LenientSendA2uiToClientToolset(
                    a2ui_enabled=_get_a2ui_enabled,
                    a2ui_catalog=_get_a2ui_catalog,
                    a2ui_examples=_get_a2ui_examples,
                ),
            ],
        )
        return self._llm_agent
