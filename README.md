# AI Camera Monitoring Agent

A conversational AI agent for querying a structured camera-monitoring dataset through natural language. Built with **Python, FastAPI, PydanticAI, SQLite, JavaScript, Nginx and Docker Compose**.

[![Python tests](https://github.com/zhasminamoldagali/AI-camera-monitoring-agent/actions/workflows/tests.yml/badge.svg)](https://github.com/zhasminamoldagali/AI-camera-monitoring-agent/actions/workflows/tests.yml)

## Highlights

- Natural-language questions about cameras, sites, areas, projects, monitoring history and incidents.
- Three configurable toolsets: generic, entity and basic.
- Typed agent tools for structured database lookups and aggregations.
- Multi-turn conversation history maintained by the browser.
- FastAPI health and chat endpoints, with interactive API docs.
- Docker Compose deployment with a lightweight JavaScript chat UI.
- Automated unit tests designed to run without live model API calls.

## Architecture

Browser chat (HTML / CSS / JavaScript) → Nginx frontend → FastAPI backend → PydanticAI agent → Structured database tools → SQLite dataset.

The included SQLite database is a synthetic demonstration dataset, not a connection to a live surveillance system. The application is intended for local evaluation and reads the database in read-only mode.

## Technology

| Area | Tools |
|---|---|
| Backend | Python, FastAPI, Uvicorn |
| Agent | PydanticAI, OpenAI-compatible model API |
| Data | SQLite, typed query tools |
| Frontend | HTML, CSS, JavaScript |
| Infrastructure | Docker, Docker Compose, Nginx |
| Quality | unittest, GitHub Actions |

## Run with Docker Compose

1. Install Docker Desktop or Docker Engine with the Compose plugin.
2. Copy .env.example to .env (PowerShell: Copy-Item .env.example .env).
3. Add your provider key to .env:

    OPENAI_API_KEY=your-api-key
    OPENAI_MODEL=openai:gpt-4.1-mini
    AGENT_TOOLSET=generic
    AGENT_TIMEOUT_SECONDS=90

4. Run: docker compose up --build
5. Open http://localhost:3000.

Stop with Ctrl+C, then run docker compose down.

## Run the backend locally

From the repository root:

    cd backend
    python -m pip install -r requirements.txt

Set OPENAI_API_KEY in your environment, then run:

    python -m uvicorn app.main:app --reload --port 8000

API documentation: http://localhost:8000/docs.

Run tests from the repository root:

    python -m unittest discover -s backend/tests -t backend -v

## API

- GET /api/health — service health and active toolset.
- POST /api/chat — agent response, conversation history and tool-call trace.

Example request:

    {"question": "Which cameras are currently unavailable?", "history": []}

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| OPENAI_API_KEY | — | Model provider API key |
| OPENAI_MODEL | openai:gpt-4.1-mini | Model identifier |
| AGENT_TOOLSET | generic | generic, entity or basic |
| AGENT_TIMEOUT_SECONDS | 90 | Agent request timeout |
| MAX_QUESTION_LENGTH | 2000 | Maximum question length |
| DATABASE_PATH | data/camera_monitoring.sqlite3 | SQLite database path |

## Security and scope

- Keep .env files, API keys and tokens out of version control.
- The bundled database is for demonstration only.
- Do not connect this example to production camera systems without a separate privacy and security review.

## Repository layout

- backend/ — FastAPI application, agent, tools and tests.
- frontend/ — browser chat client and Nginx configuration.
- data/ — compressed synthetic SQLite fixture.
- scripts/ — CLI chat and database restoration utility.
- docker-compose.yaml — local multi-container setup.
