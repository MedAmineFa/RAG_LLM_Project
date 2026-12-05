# 🤖 RAG & LLM Project: Smart Assistant and Financial KPI Analysis

An AI solution for a financial web application, made of two modules:

1. **A RAG chatbot** that answers questions from a reference document (hybrid search + reranking), understands the conversation, and can navigate the user to the right page of the application.
2. **An automated financial KPI analysis module** that generates structured analyses with an LLM, supports per-KPI drill-down and targeted edits, and exports to Word or PDF.

---

## 📑 Table of Contents

- [Features](#-features)
- [Architecture](#-architecture)
- [Tech Stack](#-tech-stack)
- [Project Structure](#-project-structure)
- [Getting Started](#-getting-started)
  - [Option A — Docker](#option-a--docker-recommended)
  - [Option B — Manual setup](#option-b--manual-setup-without-docker)
- [API Reference](#-api-reference)
- [Customization](#-customization)
- [Retrieval Evaluation](#-retrieval-evaluation)
- [Author](#-author)

---

## ✨ Features

### 1. 💬 Smart Chatbot (RAG)

| Feature | Description |
|---|---|
| **Document-grounded answers** | Answers come only from the indexed PDF (RAG). The model is instructed never to use its own knowledge. |
| **Hybrid retrieval** | Each question is searched in two ways in parallel: by meaning (pgvector embeddings) and by exact words (PostgreSQL full-text search). The two ranked lists are merged with Reciprocal Rank Fusion (RRF). |
| **Cross-encoder reranking** | The 20 best candidates are re-scored by a multilingual cross-encoder (`BAAI/bge-reranker-v2-m3`) and the best 6 are sent to the LLM. If the model cannot be loaded, the chatbot falls back to the hybrid order. |
| **Measured retrieval quality** | An evaluation script compares vector, keyword, hybrid and hybrid + rerank with Hit@K, Recall@K, MRR and latency (see [Retrieval Evaluation](#-retrieval-evaluation)). |
| **No hallucination** | If the information is not in the document, the chatbot says so and suggests contacting support instead of inventing an answer. |
| **Multilingual** | Always replies in the language of the user. Navigation confirmations are available in French, English, Arabic, Spanish, German and Italian. |
| **Conversation memory** | The last 5 exchanges are passed to the agent, so follow-up and incomplete questions are understood in context. |
| **Smart navigation** | Requests like *"open the KPIs"* or *"emmène-moi vers les indicateurs"* are matched to application features (defined in JSON files) and the user is redirected to the right page. |
| **Role-based access** | Each feature declares which roles can access it; features the user is not allowed to see are never suggested. |
| **Tool-using agent** | A LangGraph ReAct agent chooses between a navigation tool and a document-search tool for each request. |
| **Input validation** | Empty questions and questions over 2,000 characters are rejected. |

### 2. 📊 Financial KPI Analysis

A consolidated dashboard shows **12 KPIs** with N / N-1 values and variations: revenue, export revenue, gross margin, EBITDA, net income, group equity, net debt, net financial debt, cash, investments (CAPEX), interest expenses, and headcount.

Each KPI is broken down into accounting detail lines with their **ANC/PCG code** and **IFRS/IAS reference**.

**Filters**

- 🗓️ Period: `Q1`, `Q2`, `Q3`, `Q4`
- 🏢 Scope: `Global`, `Region`, `Business Unit`, `Country`

**Two analysis modes (streamed in real time)**

| Mode | Generated sections |
|---|---|
| **Global analysis** | Executive summary, Operational performance, Profitability, Cash & liquidity, Financial structure, Points of attention, Strategic recommendations |
| **Single-KPI analysis (drill-down)** | Summary, Component analysis (growth drivers, identified brakes, neutral/stable items), Positive points, Warning signals, Perspective, Recommendations |

**Targeted edits ("Solution Wording")**

The user can ask for a focused change (e.g. *"detail the revenue"*, *"rewrite in English"*, *"make it more concise"*). Only the targeted KPI or section is modified; the rest of the analysis keeps the exact same structure. Predefined prompt templates are available for both global and KPI analyses.

**Smart safeguards**

Before any edit, the instruction is classified by the LLM and blocked if it is:

- **Off-topic** (greetings, jokes, weather, politics, sport, etc.)
- A **structure violation** (adding, removing, renaming, merging or reordering sections)
- **Too broad** (several unrelated changes in a single instruction)

Valid instructions are typed as `enrichment`, `wording`, or `correction`.

**Reliability and privacy**

- **Consistency checks:** the prompt runs mandatory coherence checks first and flags mathematical impossibilities (for example gross margin above revenue, or export revenue above total revenue) instead of interpreting them.
- **Value tokenization:** monetary amounts are replaced by opaque tokens (`TOK_0001`, ...) before being sent to the LLM, and are restored in the streamed response on the backend. Percentage variations and structural ratios (e.g. net debt / EBITDA) are computed locally.
- **Per-KPI thresholds** define what counts as a significant variation.
- **Retry with exponential backoff** on rate limits and temporary API errors (429, 5xx).

**Result management**

- 🔄 Re-run the analysis
- ✏️ Edit it in a rich-text editor (bold, italic, underline, lists, alignment, colors, highlight, undo/redo)
- 📄 Export to **Word (.docx)** or **PDF**

---

## 🏗️ Architecture

```
┌────────────────────────────────────────────┐
│  React + Vite frontend (ia_assistant)      │
│  • Chat page            • KPI dashboard    │
│  • Rich-text editor     • Word / PDF export│
└──────────────────────┬─────────────────────┘
                       │ REST / SSE (port 8000)
┌──────────────────────▼─────────────────────┐
│  FastAPI backend (ia_backend)              │
├──────────────────────┬─────────────────────┤
│ POST /api/ai-assistant│ POST /api/analyze-kpis
│                      │                     │
│  LangGraph ReAct     │  Tokenize amounts   │
│  agent               │        ↓            │
│   ├─ navigate_tool   │  Classify request   │
│   └─ rag_tool        │        ↓            │
│                      │  Build prompt       │
│                      │        ↓            │
│                      │  Stream + de-tokenize
└───────┬──────────────┴──────────┬──────────┘
        │                         │
┌───────▼───────────┐     ┌───────▼───────┐
│ PostgreSQL        │     │   Groq API    │
│ + pgvector        │     │ gpt-oss-120b  │
│  • documents      │     └───────────────┘
│  • features       │
└───────▲───────────┘
        │ embeddings
┌───────┴───────────┐
│ Ollama            │
│ nomic-embed-text- │
│ v2-moe            │
└───────────────────┘
```

**Chatbot flow**

1. The agent receives the question and the last 5 exchanges.
2. For navigation intent, `navigate_tool` searches the features collection (cosine similarity, threshold `0.55`) and checks the user's roles.
3. Otherwise, `rag_tool` runs the retrieval pipeline below, and the LLM answers using only the 6 chunks it returns.

**Retrieval pipeline (`rag_tool`)**

```
question
   ├─► vector search  (pgvector, top 20) ───────┐
   │                                            ├─► RRF fusion ─► top 20 ─► cross-encoder ─► top 6 ─► LLM
   └─► keyword search (PostgreSQL FTS, top 20) ─┘                           rerank
```

- **Wide first, narrow last:** both searches fetch 20 chunks (`HYBRID_FETCH_K`), the fused list keeps 20 (`RERANK_CANDIDATES`), and the reranker keeps the best 6.
- **RRF** scores each chunk as `weight / (60 + rank)` in each list and adds the scores, so no score normalisation is needed.
- **Resilience:** if one search fails, the other still answers. If the reranker cannot load, the hybrid order is used.

**Indexing**

- The PDF is split into chunks of 800 characters with 150 overlap, embedded with `nomic-embed-text-v2-moe`, and stored in pgvector (`documents_collection`).
- Feature JSON files are embedded from their label, description, keywords and actions (`features_collection`).
- Keyword search reads the same chunks from the `langchain_pg_embedding` table, so no re-indexing is needed. An optional GIN full-text index (`python -m services.chatbot.chat.hybrid_search`) speeds it up on larger corpora.

---

## 🛠️ Tech Stack

| Layer | Technology |
|---|---|
| Backend | Python 3.11+, FastAPI, Uvicorn |
| LLM | `openai/gpt-oss-120b` via Groq API |
| RAG / agents | LangChain, LangGraph |
| Embeddings | Ollama (`nomic-embed-text-v2-moe`) |
| Vector store | PostgreSQL + pgvector (`langchain-postgres`) |
| Keyword search | PostgreSQL full-text search (SQLAlchemy), fused with vector results by RRF |
| Reranking | `sentence-transformers` cross-encoder (`BAAI/bge-reranker-v2-m3`), CPU or GPU |
| Evaluation | Custom harness: Hit@K, Recall@K, MRR, latency |
| PDF loading | PyPDF |
| Frontend | React 19, TypeScript, Vite, Chakra UI |
| Rich-text editor | TipTap |
| Markdown rendering | react-markdown, KaTeX |
| Export | `docx` (Word), `jsPDF` (PDF) |
| Containerization | Docker, Docker Compose (`pgvector/pgvector:pg16`, `ollama/ollama`) |

---

## 📁 Project Structure

```
.
├── docker-compose.yml                  # Full stack: postgres, ollama, backend, frontend
├── ia_backend/
│   ├── Dockerfile
│   ├── .dockerignore
│   ├── .env.example                    # Copy to .env and set API_KEY
│   ├── app.py                          # FastAPI entry point (CORS, routers)
│   ├── requirements.txt
│   ├── routers/
│   │   ├── chat.py                     # POST /api/ai-assistant
│   │   └── kpi.py                      # POST /api/analyze-kpis (SSE)
│   └── services/
│       ├── chatbot/
│       │   ├── agent.py                # LangGraph ReAct agent
│       │   ├── tools.py                # navigate_tool and rag_tool
│       │   ├── vectorstore.py          # pgvector + Ollama embeddings
│       │   ├── chat/
│       │   │   ├── document/           # Reference PDF(s) to index (finance.pdf)
│       │   │   ├── Indexation_CHAT.py  # PDF indexing
│       │   │   ├── Retrieval_CHAT.py   # Retrieval entry point: hybrid search + rerank
│       │   │   ├── hybrid_search.py    # Vector + keyword search, RRF fusion, FTS index
│       │   │   ├── reranker.py         # Cross-encoder reranker (lazy-loaded)
│       │   │   └── Generation_CHAT.py  # Answer generation (Groq)
│       │   ├── evaluation/
│       │   │   ├── eval_retrieval.py   # Compares vector / keyword / hybrid / hybrid + rerank
│       │   │   ├── eval_questions.example.json  # Sample test set (30 questions)
│       │   │   └── metrics/            # hit_at_k.py, recall_at_k.py, mrr.py, latency.py
│       │   └── feature_registry/
│       │       ├── features/           # Feature JSON files (assistant, kpis)
│       │       ├── features_indexer.py
│       │       └── features_vectorstore.py
│       └── kpis/
│           ├── Generation_KPIs.py      # Prompts, classification, streaming
│           ├── chiffrement.py          # Value tokenization
│           └── dechiffrement.py        # Streaming de-tokenization
└── ia_assistant/                       # React frontend
    ├── Dockerfile
    ├── .dockerignore
    └── src/
        ├── pages/assisant/             # Chat page
        ├── pages/kpis/KpisPage.tsx     # KPI dashboard, editor, export
        ├── services/IAserviceApi.ts    # API client
        └── router.tsx
```

---

## 🚀 Getting Started

### Option A — Docker (recommended)

Runs the whole stack (PostgreSQL + pgvector, Ollama, backend, frontend) with a few commands. No local Python, Node.js, PostgreSQL or Ollama installation is needed.

#### Prerequisites

- [Docker](https://docs.docker.com/get-docker/) with Docker Compose v2 (`docker compose`)
- A [Groq API key](https://console.groq.com/)
- Roughly 6 GB of free disk space (images, PyTorch, the embedding model and the ≈2.2 GB reranker model)

#### 1. Clone and configure

```bash
git clone https://github.com/MedAmineFa/RAG_LLM_Project.git
cd RAG_LLM_Project

cp ia_backend/.env.example ia_backend/.env
# then edit ia_backend/.env and set API_KEY=your_groq_api_key
```

> In Docker, only `API_KEY` is required in `.env`. The database URL and the Ollama host are injected by `docker-compose.yml` and override any value in the file.

#### 2. Start the stack

```bash
docker compose up -d --build
```

#### 3. Download the embedding model (first run only)

The Ollama container starts empty, so the model must be pulled once. It is stored in the `ollama_data` volume and survives restarts.

```bash
docker compose exec ollama ollama pull nomic-embed-text-v2-moe
```

#### 4. Index the data (first run only)

The database also starts empty. Index the reference PDF and the application features:

```bash
# Reference PDF (finance.pdf by default)
docker compose exec backend python services/chatbot/chat/Indexation_CHAT.py

# Application features (JSON files)
docker compose exec backend python services/chatbot/feature_registry/features_indexer.py

# Optional: full-text index for keyword search (useful on larger documents)
docker compose exec backend python -m services.chatbot.chat.hybrid_search
```

The `pgvector` extension is created automatically, and the embeddings are stored in the `postgres_data` volume.

> ⏳ **The first question is slow.** The reranker model (≈2.2 GB) is downloaded from Hugging Face on the first question, then cached in the `hf_cache` volume, so this happens only once. Wait for `[Reranker] Model ready.` in `docker compose logs -f backend`, then ask again. To skip the reranker, set `RERANK_ENABLED=false` in `ia_backend/.env`.

#### 5. Open the app

| Service | URL | Notes |
|---|---|---|
| Frontend | http://localhost:5173 | `/` chatbot, `/kpis` KPI dashboard |
| Backend API | http://localhost:8000/docs | Interactive Swagger docs |
| PostgreSQL | `127.0.0.1:5433` | user `postgres`, db `DOCUMENT` (development credentials, see `docker-compose.yml`) |
| Ollama | `127.0.0.1:11435` | Only exposed on the local machine |

#### Useful commands

```bash
docker compose ps                       # service status
docker compose logs -f backend          # follow backend logs
docker compose up -d --build backend    # rebuild after changing backend code or the PDF
docker compose down                     # stop (data is kept)
docker compose down -v                  # stop AND delete the database, the Ollama model and the reranker cache
```

#### Troubleshooting

| Problem | Cause / fix |
|---|---|
| `env file ia_backend/.env not found` | Run `cp ia_backend/.env.example ia_backend/.env` and set `API_KEY`. |
| Chatbot returns an error / Ollama `model not found` (404) | The embedding model was not pulled. Run step 3. |
| The chatbot says it has no information | The data was not indexed, or the database volume was deleted. Run step 4. |
| Browser shows a CORS error | Open `http://localhost:5173`, not `http://127.0.0.1:5173`. |
| `port is already allocated` | Another service uses 5173, 8000, 5433 or 11435. Stop it, or change the left side of the port mapping in `docker-compose.yml`. |
| You changed `finance.pdf` or the code | Files are copied into the image at build time. Rebuild with `docker compose up -d --build backend`, then re-run the indexing. |
| The first answer takes several minutes | The reranker model is downloading (≈2.2 GB, once). Follow `docker compose logs -f backend`. |
| Log says `Could not load model, reranking disabled` | The container could not download or load the model. The chatbot still answers with the hybrid order. Check network access, or set `RERANK_ENABLED=false`. |
| Each answer takes about 10 seconds | Reranking on CPU is slow. Set `RERANK_ENABLED=false`, lower `RERANK_CANDIDATES`, or use a GPU. |

> ⚠️ **Development setup.** The frontend runs the Vite dev server, and the PostgreSQL password is a development value written in `docker-compose.yml`. Change it, and serve a static frontend build (e.g. with Nginx), before any production deployment.

---

### Option B — Manual setup (without Docker)

#### Prerequisites

- Python 3.11+
- Node.js 18+
- PostgreSQL with the [pgvector](https://github.com/pgvector/pgvector) extension
- [Ollama](https://ollama.com/)
- A [Groq API key](https://console.groq.com/)

#### 1. Clone the repository

```bash
git clone https://github.com/MedAmineFa/RAG_LLM_Project.git
cd RAG_LLM_Project
```

#### 2. Prepare the database and embedding model

```sql
CREATE DATABASE "DOCUMENT";
-- then, connected to that database:
CREATE EXTENSION IF NOT EXISTS vector;
```

```bash
ollama pull nomic-embed-text-v2-moe
```

#### 3. Configure the backend

```bash
cd ia_backend
python -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt
```

Create `ia_backend/.env`:

```env
# Groq API key
API_KEY=your_groq_api_key

# PostgreSQL connection (same value for both variables)
CONNECTION=postgresql+psycopg2://postgres:password@localhost:5432/DOCUMENT
PGVECTOR_CONNECTION_STRING=postgresql+psycopg2://postgres:password@localhost:5432/DOCUMENT

# Optional (defaults shown)
EMBEDDING_MODEL=nomic-embed-text-v2-moe
DOCUMENTS_COLLECTION_NAME=documents_collection
FEATURES_COLLECTION_NAME=features_collection
SIMILARITY_THRESHOLD=0.55

# Retrieval tuning (defaults shown, see "Tune the retrieval" below)
HYBRID_FTS_CONFIG=simple
HYBRID_FETCH_K=20
HYBRID_RRF_K=60
HYBRID_VECTOR_WEIGHT=1.0
HYBRID_KEYWORD_WEIGHT=1.0
RERANK_ENABLED=true
RERANK_MODEL=BAAI/bge-reranker-v2-m3
RERANK_CANDIDATES=20
```

> `CONNECTION` is used by the indexing scripts and `PGVECTOR_CONNECTION_STRING` by the running API.

#### 4. Index the data

From the root of the repository:

```bash
# Index the reference PDF (ia_backend/services/chatbot/chat/document/finance.pdf by default).
# The path is resolved from the script location, so it works locally and in Docker.
python ia_backend/services/chatbot/chat/Indexation_CHAT.py

# Index the application features (JSON files)
python ia_backend/services/chatbot/feature_registry/features_indexer.py

# Optional: full-text index for keyword search (run from ia_backend/)
cd ia_backend && python -m services.chatbot.chat.hybrid_search && cd ..
```

#### 5. Run the backend

```bash
cd ia_backend
uvicorn app:app --reload --port 8000
```

The API runs on `http://127.0.0.1:8000`, with interactive docs at `/docs`.

#### 6. Run the frontend

```bash
cd ia_assistant
npm install
npm run dev
```

Open `http://localhost:5173`:

- `/` → AI assistant (chatbot)
- `/kpis` → KPI dashboard and analysis

> The backend CORS policy allows `http://localhost:5173`, and the frontend calls `http://127.0.0.1:8000`.
> Open the app with `localhost`, not `127.0.0.1`, otherwise the browser blocks the API calls (CORS).

---

## 📡 API Reference

### `POST /api/ai-assistant`

```json
// Request
{
  "question": "What is EBITDA?",
  "history": [{ "user": "Hello", "bot": "Hi! How can I help?" }]
}

// Response
{
  "answer": "…",
  "model_used": "openai/gpt-oss-120b",
  "navigation": null,
  "success": true
}
```

When the request is a navigation intent, `navigation` contains `featureId`, `route`, `label`, `actionId`, `actionLabel` and `score`, and `answer` is a short confirmation in the user's language.

### `POST /api/analyze-kpis`

Returns a **Server-Sent Events** stream (`text/event-stream`) ending with `[DONE]`.

```json
{
  "period": "Q2",
  "perimetre": "Global",
  "kpis": [
    { "name": "Chiffre d'Affaires", "unit": "K€", "currentAmount": 1000, "previousAmount": 900, "variation": 11.11 }
  ],
  "selectedKpi": null,
  "mentionedKpisDetails": null,
  "refinementPrompt": null,
  "previousAnalysis": null
}
```

- Set `selectedKpi` (with its `details`) for a single-KPI drill-down.
- Set `refinementPrompt` and `previousAnalysis` for a targeted edit.

---

## 🔧 Customization

### Add your own documents

1. Put your PDF in `ia_backend/services/chatbot/chat/document/`.
2. Update the file name at the bottom of `Indexation_CHAT.py` (`pdf_path = ... / "document" / "finance.pdf"`).
3. Re-run the indexing script (it replaces the previous collection).
4. Re-run the [retrieval evaluation](#-retrieval-evaluation) with questions about your new document.

> **With Docker:** the PDF is copied into the image at build time. Rebuild first with `docker compose up -d --build backend`, then run `docker compose exec backend python services/chatbot/chat/Indexation_CHAT.py`.

### Tune the retrieval

All settings are optional environment variables in `ia_backend/.env`.

| Variable | Default | Effect |
|---|---|---|
| `HYBRID_FETCH_K` | `20` | Chunks fetched by each search (vector and keyword) |
| `HYBRID_RRF_K` | `60` | RRF constant (the standard value, rarely needs tuning) |
| `HYBRID_VECTOR_WEIGHT` / `HYBRID_KEYWORD_WEIGHT` | `1.0` / `1.0` | Influence of each search in the fusion. See the evaluation results below |
| `HYBRID_FTS_CONFIG` | `simple` | PostgreSQL text-search configuration. `simple` works for any language; `english` or `french` add stemming |
| `RERANK_ENABLED` | `true` | Set to `false` to skip the reranker (about 10 s faster per question on CPU) |
| `RERANK_MODEL` | `BAAI/bge-reranker-v2-m3` | Any `sentence-transformers` cross-encoder. `cross-encoder/mmarco-mMiniLMv2-L12-H384-v1` is smaller and faster |
| `RERANK_CANDIDATES` | `20` | Fused candidates given to the reranker. Fewer candidates means lower latency |

Re-run the evaluation after each change, one change at a time.

### Add a navigable feature

Create a JSON file in `ia_backend/services/chatbot/feature_registry/features/`, then re-run `features_indexer.py` (with Docker: rebuild the backend first, then run `docker compose exec backend python services/chatbot/feature_registry/features_indexer.py`):

```json
{
  "id": "kpis",
  "label": "KPI Consolidation",
  "route": "/kpis",
  "enabled": true,
  "roles": ["*"],
  "description": "Consolidated financial dashboard…",
  "keywords": ["kpi", "dashboard", "ebitda"],
  "actions": [
    { "id": "kpis.analyse-globale", "label": "Analyze with AI", "description": "Generates a full analysis" }
  ]
}
```

### Connect real financial data

The dashboard currently runs on built-in sample data (`FAKE_DATA` in `ia_assistant/src/pages/kpis/KpisPage.tsx`) that follows the same structure expected by `/api/analyze-kpis`. To use real data, replace it with a call to your own API returning the same fields (`name`, `unit`, `currentAmount`, `previousAmount`, `variation`, and `details` with `codeANC`, `codeIFRS`, `description`, `fluxN`, `fluxNMinus1`).

---

## 🧪 Retrieval Evaluation

The retrieval step decides which chunks reach the LLM: if the right chunk is not among the 6 sent to it, the chatbot cannot answer correctly. The evaluation script measures this step on its own. It does **not** grade the LLM's final answer.

### Metrics

| Metric | Question it answers |
|---|---|
| **Hit@K** | Is at least one correct chunk in the top K? (K = 6 matches what the LLM receives) |
| **Recall@K** | What share of the expected pieces of information is in the top K? Useful for answers spread over several chunks |
| **MRR** | How high does the first correct chunk rank? (rank 1 = 1.0, rank 2 = 0.5, rank 4 = 0.25, not found = 0) |
| **Latency** | Average and p95 time per query, in ms |

### Strategies compared

| Strategy | Role |
|---|---|
| `vector` | The original retrieval, used as the baseline |
| `keyword` | PostgreSQL full-text search alone, to judge that half of hybrid |
| `hybrid` | Vector + keyword with RRF, to measure the effect of fusion |
| `hybrid_rerank` | Hybrid + cross-encoder: the current pipeline |

Comparing them one step at a time shows which component helps or hurts: `vector → hybrid` is the effect of keyword search, and `hybrid → hybrid_rerank` is the effect of the reranker.

### Run it

The test set is a JSON list. Each question has `gold_snippets`, short exact phrases from the PDF that a correct chunk must contain (matching ignores case, accents and whitespace). `eval_questions.example.json` is a ready-made 30-question set for `finance.pdf`, with exact names, paraphrases, French questions, typos and multi-part answers. You can also bootstrap a set from your own chunks with `--generate N` and review it by hand.

```bash
# Files are copied into the image at build time: rebuild first if you changed them
docker compose up -d --build backend

docker compose exec backend python -m services.chatbot.evaluation.eval_retrieval \
  --questions services/chatbot/evaluation/eval_questions.example.json --k 6

# Optional: --modes vector hybrid   --candidates 10   --report report.json
# Generate a starting test set from the indexed chunks (review it afterwards)
docker compose exec backend python -m services.chatbot.evaluation.eval_retrieval \
  --generate 30 --out services/chatbot/evaluation/eval_questions.json
```

The script prints the comparison table, the questions each upgrade rescued or broke, and the questions still missed.

### Results on the sample document

30 questions on `finance.pdf` (34 chunks), default settings, reranker on CPU:

| Strategy | Hit@1 | Hit@3 | Hit@6 | MRR | Avg latency |
|---|---|---|---|---|---|
| `vector` | 0.867 | 0.933 | 1.000 | 0.906 | 57 ms |
| `keyword` | 0.467 | 0.767 | 0.900 | 0.632 | 6 ms |
| `hybrid` | 0.767 | 0.967 | 1.000 | 0.851 | 61 ms |
| `hybrid_rerank` | 0.900 | 1.000 | 1.000 | 0.950 | 9,891 ms |

- **Vector search is already a strong baseline** on this small, clean document: the right chunk is in the top 6 for every question.
- **The reranker gives the best ranking** (MRR 0.906 → 0.950, every answer in the top 3), but costs about 10 seconds per query on CPU.
- **Hybrid with equal weights hurt the ranking**, because the keyword search is the weaker of the two. With `HYBRID_KEYWORD_WEIGHT=0.3`, hybrid reached MRR 0.898, on par with vector (0.906) but not above it.
- **Limits of this test:** 30 questions and a 34-chunk document, so differences of one or two questions are noise. Hybrid search and reranking are expected to matter more on larger or messier corpora and on exact-term queries. Re-run the evaluation when the knowledge base grows.

---

## 👤 Author

**Med Amine Fassatoui**
GitHub: [@MedAmineFa](https://github.com/MedAmineFa)
