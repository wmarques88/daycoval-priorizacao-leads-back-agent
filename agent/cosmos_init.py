"""
Cosmos DB initialisation — creates database and containers if they do not exist.

Called automatically at application startup (main.py).
Can also be run standalone for troubleshooting:
    cd agent/
    python cosmos_init.py
"""

from __future__ import annotations

from azure.cosmos import CosmosClient, PartitionKey, exceptions

from config import settings

# TTL = 90 days in seconds
_TTL_90_DAYS = 90 * 24 * 60 * 60


def get_cosmos_client() -> CosmosClient:
    # 1. Connection string do Key Vault (prioridade — funciona sem RBAC data-plane)
    if getattr(settings, "COSMOS_DB_CONNECTION_STRING", ""):
        return CosmosClient.from_connection_string(
            settings.COSMOS_DB_CONNECTION_STRING,
            enable_endpoint_discovery=False,
        )
    # 2. Chave de acesso direta (local/dev)
    if settings.COSMOS_DB_KEY:
        return CosmosClient(
            url=settings.COSMOS_DB_ENDPOINT,
            credential=settings.COSMOS_DB_KEY,
            enable_endpoint_discovery=False,
        )
    # 3. Fallback: Azure AD / RBAC data-plane (managed identity em produção)
    from azure.identity import AzureCliCredential, DefaultAzureCredential
    credential = AzureCliCredential() if settings.AZURE_AUTH_METHOD == "cli" else DefaultAzureCredential()
    return CosmosClient(
        url=settings.COSMOS_DB_ENDPOINT,
        credential=credential,
        enable_endpoint_discovery=False,
    )


def init_cosmos(verbose: bool = False) -> None:
    client = get_cosmos_client()

    def log(msg: str) -> None:
        if verbose:
            print(msg)

    # -----------------------------------------------------------------------
    # Database
    # -----------------------------------------------------------------------
    log(f"Ensuring database '{settings.COSMOS_DB_DATABASE}'...")
    db = client.create_database_if_not_exists(id=settings.COSMOS_DB_DATABASE)
    log(f"  ✓ Database: {db.id}")

    # -----------------------------------------------------------------------
    # Container: sessions
    # One document per session — stores metadata only.
    # Partition key: /session_id
    # TTL: 90 days
    # -----------------------------------------------------------------------
    log(f"Ensuring container '{settings.COSMOS_DB_SESSIONS_CONTAINER}'...")
    try:
        sessions = db.create_container(
            id=settings.COSMOS_DB_SESSIONS_CONTAINER,
            partition_key=PartitionKey(path="/session_id"),
            default_ttl=_TTL_90_DAYS,
        )
        log(f"  ✓ Created: {sessions.id}")
    except exceptions.CosmosResourceExistsError:
        log(f"  ✓ Already exists: {settings.COSMOS_DB_SESSIONS_CONTAINER}")

    # -----------------------------------------------------------------------
    # Container: messages
    # One document per message — unlimited messages per session.
    # Partition key: /session_id  (co-locates all messages of a session)
    # TTL: 90 days
    # -----------------------------------------------------------------------
    log(f"Ensuring container '{settings.COSMOS_DB_MESSAGES_CONTAINER}'...")
    try:
        messages = db.create_container(
            id=settings.COSMOS_DB_MESSAGES_CONTAINER,
            partition_key=PartitionKey(path="/session_id"),
            default_ttl=_TTL_90_DAYS,
        )
        log(f"  ✓ Created: {messages.id}")
    except exceptions.CosmosResourceExistsError:
        log(f"  ✓ Already exists: {settings.COSMOS_DB_MESSAGES_CONTAINER}")

    log("\nDone. Cosmos DB is ready.")
    log(f"  Endpoint:  {settings.COSMOS_DB_ENDPOINT}")
    log(f"  Database:  {settings.COSMOS_DB_DATABASE}")
    log(f"  sessions:  /{settings.COSMOS_DB_SESSIONS_CONTAINER}  (partition: /session_id, TTL: 90d)")
    log(f"  messages:  /{settings.COSMOS_DB_MESSAGES_CONTAINER}  (partition: /session_id, TTL: 90d)")


if __name__ == "__main__":
    init_cosmos(verbose=True)
