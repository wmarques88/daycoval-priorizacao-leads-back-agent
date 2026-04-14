# Daycoval Priorização de Leads - Backend Agent

API REST com **agente conversacional IA** (Azure OpenAI GPT-4o) para consultas em linguagem natural sobre leads priorizados, scores de ML, e segmentação de clientes.

## 📋 Visão Geral

Backend FastAPI que fornece:

1. **Chat conversacional**: Consultas em linguagem natural sobre leads
2. **Autenticação JWT**: Login/registro com tokens
3. **Gerenciamento de sessões**: Conversas isoladas por usuário
4. **Busca semântica**: Integração com Azure AI Search (RAG)
5. **Acesso a dados**: Cosmos DB (leads + scores) via ferramentas do agente

**Arquitetura:**
```
Frontend → Backend API (FastAPI + JWT)
              ↓
          Agent Framework
              ↓
    ┌─────────┼─────────┐
    ↓         ↓         ↓
Cosmos DB  AI Search  OpenAI
 (leads)   (RAG)    (GPT-4o)
```

## 🚀 Início Rápido

### Pré-requisitos

- Python 3.10+
- Azure OpenAI (GPT-4o deployment)
- Azure AI Search
- Azure Cosmos DB (API MongoDB)
- Azure Key Vault (opcional)

### Instalação Local

```bash
# Clonar repositório
git clone https://github.com/timetech-internal/daycoval-priorizacao-leads-back-agent.git
cd daycoval-priorizacao-leads-back-agent

# Criar ambiente virtual
python3 -m venv .venv
source .venv/bin/activate  # Linux/Mac
# .venv\Scripts\activate   # Windows

# Instalar dependências
pip install -r requirements.txt
```

### Configuração

Criar `.env` na raiz:

```env
# FastAPI
API_HOST=0.0.0.0
API_PORT=8000
DEBUG=false

# JWT Auth
JWT_SECRET_KEY=<random-256-bit-key>
JWT_ALGORITHM=HS256
JWT_ACCESS_TOKEN_EXPIRE_MINUTES=1440

# Azure OpenAI
AZURE_OPENAI_ENDPOINT=https://openai-daycoval.openai.azure.com
AZURE_OPENAI_API_KEY=<api-key>
AZURE_OPENAI_DEPLOYMENT=gpt-4o
AZURE_OPENAI_EMBEDDING_DEPLOYMENT=text-embedding-3-small

# Azure AI Search
AZURE_SEARCH_ENDPOINT=https://search-daycoval.search.windows.net
AZURE_SEARCH_API_KEY=<api-key>
AZURE_SEARCH_INDEX_NAME=leads-index

# Azure Cosmos DB (MongoDB API)
COSMOS_CONNECTION_STRING=mongodb://...
COSMOS_DATABASE_NAME=daycoval
COSMOS_COLLECTION_NAME=leads

# Azure Key Vault (opcional)
KEY_VAULT_URL=https://kv-daycoval-spoke1.vault.azure.net
```

### Execução Local

```bash
# Desenvolvimento (auto-reload)
uvicorn main:app --reload --port 8000

# Produção
uvicorn main:app --host 0.0.0.0 --port 8000 --workers 4
```

**API disponível em:** `http://localhost:8000`  
**Documentação:** `http://localhost:8000/docs` (Swagger UI)

## 📁 Estrutura do Código

```
daycoval-priorizacao-leads-back-agent/
├── main.py                  # Entrypoint FastAPI
├── auth.py                  # Autenticação JWT + endpoints /auth/*
├── requirements.txt         # Dependências Python
├── requirements-test.txt    # Dependências de testes
├── Dockerfile               # Build container
│
├── agent/
│   ├── __init__.py
│   ├── agent.py             # Configuração do agente LLM
│   ├── config.py            # Settings (env vars)
│   ├── session_manager.py   # Gerenciamento de sessões de chat
│   ├── cosmos_init.py       # Inicialização Cosmos DB
│   │
│   └── tools/               # Ferramentas do agente
│       ├── __init__.py
│       ├── search_leads.py  # Busca leads no AI Search (RAG)
│       ├── get_lead_details.py  # Busca lead específico no Cosmos
│       ├── aggregate_stats.py   # Estatísticas agregadas
│       └── filter_by_cluster.py # Filtrar por segmento
│
├── k8s/                     # Kubernetes Manifests
│   ├── deployment.yaml
│   ├── service.yaml
│   ├── configmap.yaml
│   ├── appconfig-provider.yaml
│   └── ...
│
├── sessions/                # Armazenamento local de sessões (dev)
│
└── tests/
    ├── test_agent.py
    ├── test_auth.py
    └── conftest.py
```

## 🔌 Endpoints da API

### Autenticação

#### `POST /auth/login`

Login de usuário e obtenção de token JWT.

**Request:**
```json
{
  "username": "analista@daycoval.com",
  "password": "senha123"
}
```

**Response:**
```json
{
  "access_token": "eyJhbGciOiJIUzI1NiIs...",
  "token_type": "bearer",
  "expires_in": 86400
}
```

#### `GET /auth/me`

Informações do usuário autenticado.

**Headers:**
```
Authorization: Bearer <token>
```

**Response:**
```json
{
  "username": "analista@daycoval.com",
  "email": "analista@daycoval.com",
  "roles": ["analyst"]
}
```

### Sessões de Chat

#### `POST /sessions`

Criar nova sessão de chat.

**Request:**
```json
{
  "title": "Consulta de leads - Abril 2026"
}
```

**Response:**
```json
{
  "session_id": "550e8400-e29b-41d4-a716-446655440000",
  "title": "Consulta de leads - Abril 2026",
  "created_at": "2026-04-14T10:30:00Z",
  "messages": []
}
```

#### `GET /sessions`

Listar sessões do usuário.

**Response:**
```json
[
  {
    "session_id": "550e8400-e29b-41d4-a716-446655440000",
    "title": "Consulta de leads - Abril 2026",
    "created_at": "2026-04-14T10:30:00Z",
    "message_count": 5
  }
]
```

#### `GET /sessions/{id}`

Obter detalhes de uma sessão (incluindo histórico de mensagens).

**Response:**
```json
{
  "session_id": "550e8400-...",
  "title": "Consulta de leads - Abril 2026",
  "created_at": "2026-04-14T10:30:00Z",
  "messages": [
    {
      "role": "user",
      "content": "Quais são os top 10 leads do cluster Alta?",
      "timestamp": "2026-04-14T10:31:00Z"
    },
    {
      "role": "assistant",
      "content": "Aqui estão os top 10 leads do cluster Alta...",
      "timestamp": "2026-04-14T10:31:02Z"
    }
  ]
}
```

#### `DELETE /sessions/{id}`

Deletar uma sessão.

**Response:** `204 No Content`

### Chat

#### `POST /sessions/{id}/chat`

Enviar mensagem e receber resposta do agente.

**Request:**
```json
{
  "message": "Quais leads do cluster Alta têm score acima de 0.9?"
}
```

**Response (streaming):**
```json
{
  "response": "Encontrei 47 leads no cluster Alta com score acima de 0.9. Aqui estão os top 10:\n\n1. Lead #12345 - Score: 0.95 - SP - Renda: R$ 8.500\n2. Lead #12346 - Score: 0.94 - RJ - Renda: R$ 9.200\n...",
  "sources": [
    {
      "type": "search",
      "query": "cluster:Alta score:>0.9",
      "results_count": 47
    }
  ],
  "timestamp": "2026-04-14T10:31:02Z"
}
```

## 🤖 Agente Conversacional

### Configuração

O agente é construído usando **Azure OpenAI GPT-4o** com acesso a:

1. **Azure AI Search** (RAG): Busca semântica sobre top 500 leads
2. **Cosmos DB**: Acesso direto a todos os leads e scores
3. **Ferramentas especializadas**: Agregações, filtros, estatísticas

### Ferramentas Disponíveis

| Ferramenta | Descrição | Exemplo de Uso |
|------------|-----------|----------------|
| `search_leads` | Busca semântica (RAG) | "Leads interessados em empréstimo pessoal" |
| `get_lead_details` | Buscar lead por ID | "Detalhes do lead 12345" |
| `aggregate_stats` | Estatísticas por cluster | "Quantos leads por cluster?" |
| `filter_by_cluster` | Filtrar por segmento | "Top 20 do cluster Alta" |
| `get_top_scores` | Leads com maior score | "Top 50 leads gerais" |

### Exemplos de Perguntas

```
✅ "Quais são os 10 melhores leads de São Paulo?"
✅ "Quantos leads temos em cada cluster?"
✅ "Me mostre leads do cluster Alta com renda acima de R$ 7.000"
✅ "Qual é o score médio do cluster Média-Alta?"
✅ "Detalhes completos do lead 12345"
✅ "Leads interessados em crédito imobiliário no Rio de Janeiro"
```

Ver [exemplos-perguntas-chat.md](../daycoval-priorizacao-leads/exemplos-perguntas-chat.md) para mais exemplos.

## 🐳 Deploy com Docker

### Build

```bash
docker build -t daycoval-backend:latest .
```

### Run Local

```bash
docker run -p 8000:8000 --env-file .env daycoval-backend:latest
```

### Push para ACR

```bash
# Login
az acr login --name acrdaycodev

# Tag
docker tag daycoval-backend:latest acrdaycodev.azurecr.io/daycoval-backend:v1.0.0

# Push
docker push acrdaycodev.azurecr.io/daycoval-backend:v1.0.0
```

## ☸️ Deploy no Kubernetes (AKS)

```bash
# Aplicar configurações
kubectl apply -f k8s/namespace.yaml
kubectl apply -f k8s/serviceaccount.yaml
kubectl apply -f k8s/appconfig-provider.yaml
kubectl apply -f k8s/configmap.yaml

# Deploy da aplicação
kubectl apply -f k8s/deployment.yaml
kubectl apply -f k8s/service.yaml

# Verificar status
kubectl get pods -n daycoval -l app=backend
kubectl logs -n daycoval -l app=backend --tail=100
```

**Manifesto de Deployment (resumo):**
```yaml
apiVersion: apps/v1
kind: Deployment
metadata:
  name: backend
  namespace: daycoval
spec:
  replicas: 3
  template:
    spec:
      containers:
      - name: backend
        image: acrdaycodev.azurecr.io/daycoval-backend:v1.0.0
        ports:
        - containerPort: 8000
        resources:
          requests:
            cpu: 500m
            memory: 1Gi
          limits:
            cpu: 2000m
            memory: 4Gi
```

**Service:**
```yaml
apiVersion: v1
kind: Service
metadata:
  name: backend
  namespace: daycoval
spec:
  type: ClusterIP
  ports:
  - port: 80
    targetPort: 8000
  selector:
    app: backend
```

## 🧪 Testes

```bash
# Instalar dependências de teste
pip install -r requirements-test.txt

# Executar testes
pytest tests/ -v

# Com cobertura
pytest tests/ --cov=agent --cov=. --cov-report=html

# Teste de integração (requer Azure)
pytest tests/ -v --integration
```

## 📊 Monitoramento

### Health Check

```bash
curl http://localhost:8000/health
```

**Response:**
```json
{
  "status": "healthy",
  "version": "1.0.0",
  "timestamp": "2026-04-14T10:30:00Z"
}
```

### Métricas

- **Latência de responses**: P50, P95, P99
- **Taxa de erro**: 4xx, 5xx
- **Uso de tokens OpenAI**: Input, output, total
- **Cache hit rate**: AI Search

**Application Insights** (se configurado):
```bash
# Métricas automáticas de performance, exceções, dependências
```

## 🔒 Segurança

- **JWT**: Tokens assinados com HS256
- **HTTPS**: TLS 1.2+ em produção
- **CORS**: Configurado apenas para frontend permitido
- **Managed Identity**: Acesso a recursos Azure sem credenciais hardcoded
- **Key Vault**: Segredos carregados via CSI Driver
- **Rate Limiting**: 100 req/min por usuário (configurável)

## 🚨 Troubleshooting

### Erro 401 Unauthorized

```bash
# Verificar validade do token
curl -H "Authorization: Bearer <token>" http://localhost:8000/auth/me
```

### Erro ao conectar Cosmos DB

```bash
# Testar conexão
mongosh "<cosmos-connection-string>"
```

### Latência alta em respostas

```bash
# Verificar logs do agente
kubectl logs -n daycoval <pod-name> | grep "agent.py"

# Verificar cache do AI Search
az search index show --service-name <search> --name leads-index
```

### Timeout do OpenAI

```bash
# Verificar quotas
az cognitiveservices account show --name <openai-resource> \
  --query "properties.quotas"
```

## 📚 Dependências

| Pacote | Versão | Uso |
|--------|--------|-----|
| `fastapi` | 0.115.0+ | Framework web |
| `uvicorn` | 0.30.0+ | Server ASGI |
| `python-jose` | 3.3.0+ | JWT tokens |
| `agent-framework` | 1.0.0rc6 | Agente conversacional |
| `azure-identity` | 1.19.0+ | Autenticação Azure |
| `azure-cosmos` | 4.7.0+ | Cliente Cosmos DB |
| `azure-search-documents` | (via agente) | AI Search |
| `pandas` | 2.2.0+ | Manipulação de dados |

## 📧 Contato

Time Tech Internal - Daycoval ML Team

---

**Versão**: 1.0.0  
**Última atualização**: Abril 2026
