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

-include .env

# Install backend dependencies using uv
install:
	@command -v uv >/dev/null 2>&1 || { echo "uv is not installed. Installing uv..."; curl -LsSf https://astral.sh/uv/install.sh | sh; }
	uv sync

# Run local development backend server
local-backend:
	uv run uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload

# Install frontend dependencies
frontend-install:
	cd frontend && npm install

# Run frontend development server (Vite)
frontend-dev:
	cd frontend && npx vite

# Build frontend for production distribution (served by backend main.py)
frontend-build:
	cd frontend && npm install && npx vite build

.PHONY: install local-backend frontend-install frontend-dev frontend-build
