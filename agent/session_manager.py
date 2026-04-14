"""
Session Manager — Phase 2: Azure Cosmos DB storage.

Sessions are stored in two Cosmos DB containers (configured in config.py):
  - sessions  : one document per session (metadata + serialised AgentSession state)
  - messages  : one document per message (append-only chat history)

Both containers use partition key /session_id.

Public interface (backend-agnostic — unchanged from Phase 1):
    - create_session(agent, session_name)         → session_id, AgentSession
    - load_session(agent, session_id)             → AgentSession | None
    - save_session(session_id, session, metadata) → None
    - list_sessions()                             → list[dict]
    - delete_session(session_id)                  → bool
    - append_message(session_id, role, content)   → None
    - get_messages(session_id)                    → list[dict]
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import TYPE_CHECKING

from azure.cosmos import exceptions as cosmos_exceptions

from agent_framework import AgentSession
from config import settings
from cosmos_init import get_cosmos_client

if TYPE_CHECKING:
    from agent_framework import Agent



# # Internal helpers

def _db():
    client = get_cosmos_client()
    return client.get_database_client(settings.COSMOS_DB_DATABASE)


def _sessions_container():
    return _db().get_container_client(settings.COSMOS_DB_SESSIONS_CONTAINER)


def _messages_container():
    return _db().get_container_client(settings.COSMOS_DB_MESSAGES_CONTAINER)



# # Public API

def create_session(
    agent: "Agent",
    session_name: str | None = None,
    username: str = "",
) -> tuple[str, AgentSession]:
    """Create a new session and persist it in Cosmos DB. Returns (session_id, session)."""
    session_id = str(uuid.uuid4())
    session: AgentSession = agent.create_session()

    now = datetime.now(timezone.utc).isoformat()
    doc = {
        "id": session_id,
        "session_id": session_id,
        "name": session_name or f"Session {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M')}",
        "created_at": now,
        "updated_at": now,
        "turn_count": 0,
        "username": username,
        "session": session.to_dict(),
    }
    _sessions_container().upsert_item(doc)
    return session_id, session


def load_session(agent: "Agent", session_id: str) -> AgentSession | None:
    """Load and restore an existing session from Cosmos DB. Returns None if not found."""
    try:
        doc = _sessions_container().read_item(item=session_id, partition_key=session_id)
    except cosmos_exceptions.CosmosResourceNotFoundError:
        return None

    session_data = doc.get("session")
    if session_data is None:
        return None

    return AgentSession.from_dict(session_data)


def save_session(session_id: str, session: AgentSession, extra_metadata: dict | None = None) -> None:
    """Persist current session state and increment the turn counter in Cosmos DB."""
    try:
        doc = _sessions_container().read_item(item=session_id, partition_key=session_id)
    except cosmos_exceptions.CosmosResourceNotFoundError:
        doc = {
            "id": session_id,
            "session_id": session_id,
            "name": f"Session {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M')}",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "turn_count": 0,
        }

    doc["updated_at"] = datetime.now(timezone.utc).isoformat()
    doc["turn_count"] = doc.get("turn_count", 0) + 1
    doc["session"] = session.to_dict()

    if extra_metadata:
        doc.update(extra_metadata)

    _sessions_container().upsert_item(doc)


def append_message(session_id: str, role: str, content: str) -> None:
    """Append a single message to the session's message history in Cosmos DB."""
    msg_id = str(uuid.uuid4())
    doc = {
        "id": msg_id,
        "session_id": session_id,
        "role": role,
        "content": content,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    _messages_container().create_item(doc)


def get_messages(session_id: str) -> list[dict]:
    """Return all stored messages for a session, ordered by timestamp ascending."""
    query = (
        "SELECT c.id, c.session_id, c.role, c.content, c.timestamp "
        "FROM c WHERE c.session_id = @sid ORDER BY c.timestamp ASC"
    )
    params = [{"name": "@sid", "value": session_id}]
    items = list(
        _messages_container().query_items(
            query=query,
            parameters=params,
            partition_key=session_id,
        )
    )
    return items


def list_sessions(username: str = "") -> list[dict]:
    """Return sessions for the given user, sorted by most recently updated (descending)."""
    if username:
        query = (
            "SELECT c.session_id, c.name, c.created_at, c.updated_at, c.turn_count, c.username "
            "FROM c WHERE c.username = @username ORDER BY c.updated_at DESC"
        )
        items = list(
            _sessions_container().query_items(
                query=query,
                parameters=[{"name": "@username", "value": username}],
                enable_cross_partition_query=True,
            )
        )
    else:
        query = (
            "SELECT c.session_id, c.name, c.created_at, c.updated_at, c.turn_count, c.username "
            "FROM c ORDER BY c.updated_at DESC"
        )
        items = list(
            _sessions_container().query_items(
                query=query,
                enable_cross_partition_query=True,
            )
        )
    return items


def get_session_doc(session_id: str) -> dict | None:
    """Return the raw session document (metadata only, no session state) or None."""
    try:
        doc = _sessions_container().read_item(item=session_id, partition_key=session_id)
        return doc
    except cosmos_exceptions.CosmosResourceNotFoundError:
        return None


def get_session_owner(session_id: str) -> str | None:
    """Return the username that owns this session, or None if not found."""
    doc = get_session_doc(session_id)
    if doc is None:
        return None
    return doc.get("username", "")


def delete_session(session_id: str) -> bool:
    """Remove a session and all its messages from Cosmos DB. Returns True if it existed."""
    # Delete session document
    try:
        _sessions_container().delete_item(item=session_id, partition_key=session_id)
    except cosmos_exceptions.CosmosResourceNotFoundError:
        return False

    # Delete all messages for this session
    query = "SELECT c.id FROM c WHERE c.session_id = @sid"
    params = [{"name": "@sid", "value": session_id}]
    msgs = list(
        _messages_container().query_items(
            query=query,
            parameters=params,
            partition_key=session_id,
        )
    )
    for msg in msgs:
        try:
            _messages_container().delete_item(item=msg["id"], partition_key=session_id)
        except cosmos_exceptions.CosmosResourceNotFoundError:
            pass

    return True
