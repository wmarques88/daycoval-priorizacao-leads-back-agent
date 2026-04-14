"""
Daycoval Agent interactive CLI.

Usage:
    cd agent/
    python main.py                   # new session
    python main.py --session <id>    # resume an existing session
    python main.py --list            # list saved sessions
"""

from __future__ import annotations

import argparse
import asyncio
import sys

from agent import build_agent
from cosmos_init import init_cosmos
from session_manager import (
    create_session,
    delete_session,
    list_sessions,
    load_session,
    save_session,
)

# ---------------------------------------------------------------------------
# Banner
# ---------------------------------------------------------------------------

BANNER = """
╔══════════════════════════════════════════════════════════╗
║        Daycoval – Lead Prioritisation Agent           ║
║        Powered by Microsoft Agent Framework              ║
╚══════════════════════════════════════════════════════════╝
Type 'exit' to quit  |  '/sessions' to list  |  '/new' for a new session
"""

HELP = """
Special commands:
  /new           Start a new session (current session is saved)
  /sessions      List saved sessions
  /info          Show current session ID and name
  /delete        Delete the current session
  exit / quit    Exit the agent
"""


# ---------------------------------------------------------------------------
# Chat loop
# ---------------------------------------------------------------------------

async def chat_loop(session_id: str, agent, session) -> tuple[str, object]:
    """Main conversation loop. Returns (session_id, session) on exit."""
    print(f"\n[Session: {session_id[:8]}...]\n")

    while True:
        try:
            user_input = input("You: ").strip()
        except (KeyboardInterrupt, EOFError):
            print("\nExiting...")
            break

        if not user_input:
            continue

        low = user_input.lower()

        if low in ("exit", "quit", "sair"):
            print("Goodbye!")
            break

        if low == "/new":
            save_session(session_id, session)
            return "__new__", None

        if low == "/sessions":
            _print_sessions()
            continue

        if low == "/info":
            print(f"  Session ID: {session_id}")
            continue

        if low == "/delete":
            confirm = input("  Are you sure? (y/N): ").strip().lower()
            if confirm == "y":
                delete_session(session_id)
                print("  Session deleted.")
                return "__new__", None
            continue

        if low.startswith("/"):
            print(HELP)
            continue

        # Send message to the agent
        try:
            response = await agent.run(user_input, session=session)
            print(f"\nAgent: {response.text}\n")
        except Exception as e:
            print(f"\n[Error calling the agent: {e}]\n")
            continue

        # Persist session after every turn
        save_session(session_id, session)

    return session_id, session


def _print_sessions():
    sessions = list_sessions()
    if not sessions:
        print("  No saved sessions.")
        return
    print("\n  Saved sessions:")
    for s in sessions:
        print(f"    [{s['session_id'][:8]}...]  {s['name']}  —  {s['updated_at'][:16]}  ({s.get('turn_count', 0)} turns)")


def _pick_session(agent) -> tuple[str, object]:
    """Interactively ask the user which session to use."""
    sessions = list_sessions()
    if not sessions:
        return create_session(agent)

    print("\nRecent sessions:")
    for i, s in enumerate(sessions[:5], 1):
        print(f"  {i}. {s['name']}  [{s['session_id'][:8]}...]  ({s.get('turn_count', 0)} turns)")
    print("  0. New session")

    choice = input("\nChoose (number) or press Enter for a new session: ").strip()

    if choice == "0" or choice == "":
        name = input("Session name (Enter for default): ").strip() or None
        return create_session(agent, name)

    try:
        idx = int(choice) - 1
        if 0 <= idx < len(sessions[:5]):
            session_id = sessions[idx]["session_id"]
            session = load_session(agent, session_id)
            if session is None:
                print("  Invalid session — creating a new one.")
                return create_session(agent)
            print(f"  Session '{sessions[idx]['name']}' loaded.")
            return session_id, session
    except (ValueError, IndexError):
        pass

    return create_session(agent)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

async def main():
    parser = argparse.ArgumentParser(description="Daycoval Lead Prioritisation Agent")
    parser.add_argument("--session", metavar="SESSION_ID", help="Resume an existing session by ID")
    parser.add_argument("--list", action="store_true", help="List saved sessions and exit")
    args = parser.parse_args()

    if args.list:
        _print_sessions()
        return

    print(BANNER)

    # Ensure Cosmos DB database and containers exist before anything else
    init_cosmos()

    agent = build_agent()

    # Load or create session
    if args.session:
        session = load_session(agent, args.session)
        if session is None:
            print(f"Session '{args.session}' not found. Creating a new one.")
            session_id, session = create_session(agent)
        else:
            session_id = args.session
            print(f"Session '{args.session[:8]}...' resumed.")
    else:
        session_id, session = _pick_session(agent)

    # Main loop (supports /new to switch session without restarting)
    while True:
        session_id, session = await chat_loop(session_id, agent, session)
        if session_id == "__new__":
            name = input("New session name (Enter for default): ").strip() or None
            session_id, session = create_session(agent, name)
        else:
            break


if __name__ == "__main__":
    asyncio.run(main())
