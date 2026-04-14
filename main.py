"""
Daycoval Leads Agent — REST API Backend

Endpoints:
    POST   /auth/login                  → get JWT token
    GET    /auth/me                     → current user info

    POST   /sessions                    → create session
    GET    /sessions                    → list sessions
    GET    /sessions/{id}               → session metadata
    DELETE /sessions/{id}               → delete session

    POST   /sessions/{id}/chat          → send message, get reply

Usage:
    cd applications/backend/
    uvicorn main:app --reload --port 8000
"""

from __future__ import annotations

import logging
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

import asyncio
import random
from datetime import datetime, timedelta, timezone

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-8s %(name)s — %(message)s",
    datefmt="%H:%M:%S",
)
_log = logging.getLogger("daycoval.backend")


# # Add agent module to path
_AGENT_DIR = Path(__file__).parent / "agent"
sys.path.insert(0, str(_AGENT_DIR))

from agent import build_agent          # noqa: E402
from auth import get_current_user, router as auth_router  # noqa: E402
from config import settings            # noqa: E402
from cosmos_init import init_cosmos    # noqa: E402
from session_manager import (          # noqa: E402
    create_session,
    delete_session,
    list_sessions,
    load_session,
    save_session,
    append_message,
    get_messages,
    get_session_doc,
    get_session_owner,
)


# # Lifespan — init Cosmos DB + agent once at startup

_agent = None

# Limit concurrent LLM calls — each agent.run() triggers 3-5 internal API calls.
# Without this, N simultaneous users pile up and exhaust the Azure OpenAI RPM quota.
_LLM_SEMAPHORE = asyncio.Semaphore(2)


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _agent
    try:
        init_cosmos()
    except Exception as exc:  # noqa: BLE001
        import logging
        logging.getLogger("daycoval").error(
            "Cosmos DB init failed — sessions will not persist: %s", exc
        )
    _agent = build_agent()
    yield
    _agent = None


def _get_agent():
    if _agent is None:
        raise HTTPException(status_code=503, detail="Agent not initialised")
    return _agent



# # App

_CORS_ORIGINS = settings.CORS_ORIGINS.split(",")

app = FastAPI(
    title="Daycoval Leads Agent API",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in _CORS_ORIGINS],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth_router, prefix="/auth", tags=["auth"])



# # Schemas

class CreateSessionRequest(BaseModel):
    name: Optional[str] = None


class SessionResponse(BaseModel):
    session_id: str
    name: str
    created_at: str
    updated_at: str
    turn_count: int


class ChatRequest(BaseModel):
    message: str


class ChatResponse(BaseModel):
    reply: str
    session_id: str
    turn: int


class DataInfoResponse(BaseModel):
    latest_lead_date: str | None



# # Helpers

def _session_meta(session_id: str) -> dict:
    """Return metadata dict for a session, reading directly from Cosmos."""
    doc = get_session_doc(session_id)
    return doc or {}


def _assert_owner(session_id: str, user: str) -> None:
    """Raise 404 if session not found, 403 if it belongs to a different user."""
    owner = get_session_owner(session_id)
    if owner is None:
        raise HTTPException(status_code=404, detail="Session not found")
    if owner != user:
        raise HTTPException(status_code=403, detail="Access denied")


def _to_response(session_id: str) -> SessionResponse:
    meta = _session_meta(session_id)
    return SessionResponse(
        session_id=session_id,
        name=meta.get("name", ""),
        created_at=meta.get("created_at", ""),
        updated_at=meta.get("updated_at", ""),
        turn_count=meta.get("turn_count", 0),
    )



# # Session endpoints

@app.post("/sessions", response_model=SessionResponse, status_code=201, tags=["sessions"])
async def create_new_session(
    body: CreateSessionRequest = CreateSessionRequest(),
    agent=Depends(_get_agent),
    _user: str = Depends(get_current_user),
):
    """Create a new conversation session."""
    session_id, _session = create_session(agent, body.name, username=_user)
    return _to_response(session_id)


@app.get("/sessions", response_model=list[SessionResponse], tags=["sessions"])
async def get_sessions(_user: str = Depends(get_current_user)):
    """List sessions belonging to the authenticated user, most recent first."""
    sessions = list_sessions(username=_user)
    return [
        SessionResponse(
            session_id=s["session_id"],
            name=s.get("name", ""),
            created_at=s.get("created_at", ""),
            updated_at=s.get("updated_at", ""),
            turn_count=s.get("turn_count", 0),
        )
        for s in sessions
    ]


@app.get("/sessions/{session_id}", response_model=SessionResponse, tags=["sessions"])
async def get_session(
    session_id: str,
    agent=Depends(_get_agent),
    _user: str = Depends(get_current_user),
):
    """Get metadata for a specific session."""
    _assert_owner(session_id, _user)
    session = load_session(agent, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    return _to_response(session_id)


@app.delete("/sessions/{session_id}", status_code=204, tags=["sessions"])
async def remove_session(
    session_id: str,
    _user: str = Depends(get_current_user),
):
    """Delete a session permanently."""
    _assert_owner(session_id, _user)
    if not delete_session(session_id):
        raise HTTPException(status_code=404, detail="Session not found")


@app.get("/sessions/{session_id}/messages", tags=["sessions"])
async def session_messages(
    session_id: str,
    _user: str = Depends(get_current_user),
):
    """Return full message history for a session."""
    _assert_owner(session_id, _user)
    return get_messages(session_id)



# # Chat endpoint

@app.post("/sessions/{session_id}/chat", response_model=ChatResponse, tags=["chat"])
async def chat(
    session_id: str,
    body: ChatRequest,
    agent=Depends(_get_agent),
    _user: str = Depends(get_current_user),
):
    """Send a message to the agent and receive a reply."""
    _assert_owner(session_id, _user)
    session = load_session(agent, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")

    # Persist user message before calling the agent
    append_message(session_id, "user", body.message)

    # Exponential backoff: 10s, 20s, 40s, 60s (with ±2s jitter)
    _MAX_RETRIES = 4
    _BASE_WAIT   = 10  # seconds
    response = None
    # Inject current date/time so the agent always uses the real "today"
    # (AGENT_INSTRUCTIONS date is fixed at startup — this overrides it per request)
    _now_br = datetime.now(timezone.utc).astimezone()
    _date_ctx = _now_br.strftime("%d/%m/%Y %H:%M:%S")
    _enriched_message = f"[Contexto — data/hora atual: {_date_ctx}]\n{body.message}"

    async with _LLM_SEMAPHORE:
        for attempt in range(_MAX_RETRIES):
            try:
                response = await agent.run(_enriched_message, session=session)
                break
            except Exception as exc:
                exc_str = str(exc)
                is_rate_limit = (
                    "429" in exc_str
                    or "too_many_requests" in exc_str.lower()
                    or "rate" in exc_str.lower()
                )
                if is_rate_limit and attempt < _MAX_RETRIES - 1:
                    wait = _BASE_WAIT * (2 ** attempt) + random.uniform(-2, 2)
                    _log.warning(
                        "Azure OpenAI rate limit (429) — retrying in %.1fs "
                        "(attempt %d/%d) session=%s",
                        wait, attempt + 1, _MAX_RETRIES, session_id,
                    )
                    await asyncio.sleep(wait)
                    continue
                _log.exception("agent.run failed — session=%s", session_id)
                if is_rate_limit:
                    raise HTTPException(
                        status_code=429,
                        detail="Serviço temporariamente sobrecarregado. Tente novamente em alguns instantes.",
                    ) from exc
                raise HTTPException(status_code=500, detail="Erro interno do agente. Tente novamente.") from exc

    # Persist agent reply
    append_message(session_id, "agent", response.text)
    save_session(session_id, session)
    meta = _session_meta(session_id)

    return ChatResponse(
        reply=response.text,
        session_id=session_id,
        turn=meta.get("turn_count", 0),
    )



# # Data info endpoint

_data_info_cache: dict = {"value": None, "expires_at": None}


@app.get("/data-info", response_model=DataInfoResponse, tags=["infra"])
async def get_data_info(_user: str = Depends(get_current_user)):
    """Return metadata about the leads dataset (e.g. most recent lead date)."""
    now = datetime.now(tz=timezone.utc)
    if _data_info_cache["expires_at"] and now < _data_info_cache["expires_at"]:
        return DataInfoResponse(latest_lead_date=_data_info_cache["value"])

    try:
        from cosmos_init import get_cosmos_client
        cosmos_database  = os.environ.get("COSMOS_DB_DATABASE", "leads_db")
        container = (
            get_cosmos_client()
            .get_database_client(cosmos_database)
            .get_container_client("leads")
        )
        results = list(container.query_items(
            query="SELECT VALUE MAX(c.dataHoraCadastro) FROM c",
            enable_cross_partition_query=True,
        ))
        latest = results[0] if results else None
    except Exception:  # noqa: BLE001
        _log.exception("Failed to query latest lead date")
        latest = _data_info_cache["value"]  # serve stale value on error

    _data_info_cache["value"] = latest
    _data_info_cache["expires_at"] = now + timedelta(minutes=5)
    return DataInfoResponse(latest_lead_date=latest)



# # Health check

@app.get("/health", tags=["infra"])
async def health():
    return {"status": "ok", "agent_ready": _agent is not None}
