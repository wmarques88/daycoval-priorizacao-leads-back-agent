"""
conftest.py — configura sys.path para que os testes encontrem auth.py (raiz do projeto)
e config.py + tools/ (dentro de agent/).
"""
import sys
import os

# Raiz do projeto back-agent
ROOT = os.path.dirname(os.path.dirname(__file__))
# agent/ contém config.py, tools/, etc.
AGENT = os.path.join(ROOT, "agent")
# agent/tools/ contém leads_tools.py
AGENT_TOOLS = os.path.join(ROOT, "agent", "tools")

for path in (ROOT, AGENT, AGENT_TOOLS):
    if path not in sys.path:
        sys.path.insert(0, path)

# Define variáveis de ambiente mínimas para que config.py carregue sem Key Vault
os.environ.setdefault("ENVIRONMENT", "local")
os.environ.setdefault("JWT_SECRET_KEY", "test-secret-key-for-unit-tests")
os.environ.setdefault("AZURE_OPENAI_ENDPOINT", "https://fake.openai.azure.com/")
os.environ.setdefault("AZURE_OPENAI_RESPONSES_DEPLOYMENT_NAME", "gpt-4o")
os.environ.setdefault("COSMOS_DB_ENDPOINT", "https://fake.documents.azure.com:443/")
os.environ.setdefault("COSMOS_DB_DATABASE", "leads_db")
os.environ.setdefault("COSMOS_DB_KEY", "fakekey==")
