# Smart Financial Advisory System

**Multi-Tenant AI Analytics Platform**

![Python 3.13](https://img.shields.io/badge/Python-3.13-3776AB?style=for-the-badge&logo=python&logoColor=white)![FastAPI](https://img.shields.io/badge/FastAPI-0.129-009688?style=for-the-badge&logo=fastapi&logoColor=white)![LangChain](https://img.shields.io/badge/LangChain-1.2-333?style=for-the-badge&logo=langchain&logoColor=white)![License: MIT](https://img.shields.io/badge/License-MIT-A08A81?style=for-the-badge)

---

<p align="center">
  <img src="./README.assets/SFA_logo.webp" alt="SFA Logo" width="158">
</p>

Connect your databases. Ask questions in plain language. Get charts and answers in real time.

SFA lets companies plug in their own databases (MySQL, PostgreSQL, MongoDB, SQLite, CSV, or Excel) and query them through an AI agent using natural language. The agent generates SQL, executes it, verifies the numbers, and streams back answers with interactive charts.

## Features

- **Natural Language Database Querying**: Ask questions in plain English, get SQL executed against your real data
- **Multi-Stage Agentic Pipeline**: Intent classification, planner, table selection, SQL/MongoDB generation, safety validation, numeric verification, and formatting
- **RAG (Retrieval-Augmented Generation)**: Context-aware financial analysis using LangChain + ChromaDB
- **Real-Time Streaming**: Server-Sent Events deliver pipeline progress, step-by-step tool calls, and answers as they generate
- **12+ Chart Types**: Bar, line, pie, area, scatter, candlestick, heatmap, waterfall, histogram, box, bubble, doughnut with live-poll refresh
- **Multi-Tenant Architecture**: Per-company data isolation, connection pooling, and encryption-at-rest
- **6 Database Types**: MySQL, PostgreSQL, MongoDB, SQLite, CSV, and Excel uploads with automatic conversion
- **Role-Based Access Control**: Super admin, admin, and manager roles with CSRF protection and JWT authentication
- **Multi-LLM Support**: Groq, DeepSeek, and OpenAI with per-model pricing tracking and automatic failover
- **Admin Dashboard**: Real-time KPIs, company management, team management, usage analytics, and billing
- **Schema-Aware Queries**: Select specific databases, tables, and columns to narrow the agent's scope and save tokens
- **Pinned Live Graphs**: Configure auto-refreshing charts on the dashboard with configurable poll intervals

## Architecture

```mermaid
%%{init: {'theme': 'base', 'themeVariables': {
  'primaryColor': '#D9C9C2',
  'primaryTextColor': '#272B36',
  'primaryBorderColor': '#A08A81',
  'lineColor': '#A08A81',
  'secondaryColor': '#f5f5f5',
  'tertiaryColor': '#ffffff',
  'textColor': '#272B36',
  'mainBkg': '#D9C9C2',
  'nodeBorder': '#A08A81',
  'clusterBkg': '#f9f9f9',
  'clusterBorder': '#A08A81',
  'titleColor': '#272B36',
  'edgeLabelBackground': '#ffffff'
}}}%%
graph TB
    subgraph Frontend["Frontend (TypeScript + Jinja2)"]
        UI[Dashboard & Chat UI]
    end

    subgraph API["FastAPI Backend"]
        Auth[Auth & RBAC]
        Chat[Chat / SSE Streaming]
        Graphs[Graph Engine]
        Admin[Admin APIs]
        Tents[Tenant Management]
    end

    subgraph Agent["AI Agent Pipeline"]
        Intent[intent.py]
        Planner[planner.py]
        Tables[tables.py]
        SQL[SQL Generation]
        Safety[sql_safety/]
        Execute[Query Execution]
        Verify[verifier.py]
        Format[formatter.py]
    end

    subgraph Data["Data Layer"]
        Platform[(Platform DB<br/>SQLite)]
        TenantDB[(Tenant Databases<br/>MySQL / Postgres / MongoDB)]
        RAG[(RAG Vector DB<br/>ChromaDB)]
        Files[(Uploaded Files<br/>CSV / Excel / SQLite)]
    end

    subgraph LLM["LLM Providers"]
        Groq[Groq API]
        DeepSeek[DeepSeek API]
        OpenAI[OpenAI API]
    end

    UI -->|SSE| Chat
    Chat --> Intent --> Planner --> Tables --> SQL --> Safety --> Execute --> Verify --> Format
    Execute --> TenantDB
    Execute --> Files
    SQL -.->|schema context| RAG
    Intent --> LLM
    Planner --> LLM
    Tables --> LLM
    SQL --> LLM
    Verify --> LLM
    Format --> LLM
    Auth --> Platform
    Tents --> Platform
    Graphs --> TenantDB
```

## Tech Stack

| Layer | Technologies |
| --- | --- |
| **Backend** | Python 3.13, FastAPI, SQLAlchemy, Uvicorn |
| **AI / LLM** | LangChain, Groq, DeepSeek, OpenAI, ChromaDB (RAG) |
| **Databases** | SQLite (platform), MySQL, PostgreSQL, MongoDB (tenant) |
| **Frontend** | TypeScript, Chart.js, Jinja2 templates, CSS custom properties |
| **Auth** | JWT (python-jose), bcrypt, CSRF middleware |
| **Observability** | Sentry, OpenTelemetry, PostHog |
| **Data** | pandas, openpyxl, yfinance |

## Getting Started

### Prerequisites

- Python 3.13+
- (Optional) Docker Compose for tenant databases

### Installation

```bash
# Clone the repository
git clone https://github.com/Ayham-Ahmad/SFAv2.git
cd SFA_adv

# Create and activate virtual environment
python -m venv .venv
# Windows
.venv\Scripts\activate
# macOS/Linux
source .venv/bin/activate

# Install dependencies
pip install -r requirements.txt

# Compile TypeScript (optional, pre-compiled JS is included)
npx tsc
```

### Configuration

Create a `.env` file in the project root:

```bash
# Required
SECRET_KEY=your-secret-key-here
DB_ENCRYPTION_KEY=your-encryption-key-here

# LLM API Keys (at least one required)
GROQ_API_KEY=your-groq-key
DEEPSEEK_API_KEY=your-deepseek-key
OPENAI_API_KEY=your-openai-key

# Optional (defaults shown)
DATABASE_URL=sqlite:///./api/database/data/sfa_database.db
FRONTEND_URL=http://localhost:8888
ALLOWED_ORIGINS=http://127.0.0.1:8888,http://localhost:8888
SENTRY_DSN=
```

### Run

```bash
# Start the application
python -m api.main
```

The app runs at `http://127.0.0.1:8000` by default.

### Optional: Tenant Databases

For testing with MySQL, PostgreSQL, and MongoDB:

```bash
docker-compose up -d
```

This starts database instances on their default ports (3306, 5432, 27017).

## Environment Variables

| Variable | Required | Default | Description |
| --- | --- | --- | --- |
| `SECRET_KEY` | Yes | | JWT signing key |
| `DB_ENCRYPTION_KEY` | Yes | | Encrypts tenant database credentials |
| `GROQ_API_KEY` | No | | Groq LLM provider API key |
| `DEEPSEEK_API_KEY` | No | | DeepSeek LLM provider API key |
| `OPENAI_API_KEY` | No | | OpenAI API key |
| `DATABASE_URL` | No | `sqlite:///./api/database/data/sfa_database.db` | Platform database URL |
| `FRONTEND_URL` | No | `http://localhost:8888` | Frontend base URL |
| `ALLOWED_ORIGINS` | No | `http://127.0.0.1:8888,http://localhost:8888` | CORS allowed origins |
| `SENTRY_DSN` | No | | Sentry error tracking DSN |
| `ROW_LIMIT` | No | `100` | Max rows per query |
| `CHAT_MESSAGE_MAX_LENGTH` | No | `2000` | Max characters per chat message |
| `SFA_PIPELINE_TIMEOUT_SECONDS` | No | `600` | AI pipeline timeout (seconds) |

See `api/config.py` for the full list of configuration options.

## Supported Databases

| Database | Connection | Upload |
| --- | --- | --- |
| MySQL | Host, port, user, password | |
| PostgreSQL | Host, port, user, password | |
| MongoDB | Connection URI | |
| SQLite | | `.db`, `.sqlite`, `.sqlite3` |
| CSV | | `.csv`, `.txt` |
| Excel | | `.xlsx`, `.xls`, `.xlsm` |

## Project Structure

```
SFA_adv/
├── api/                        # FastAPI application
│   ├── routes/                 # API endpoints (auth, chat, graphs, admin, ...)
│   ├── database/               # SQLAlchemy models, schemas, CRUD events
│   ├── tasks/                  # Background tasks (CSV/Excel conversion)
│   ├── utils/                  # Helpers (CSRF, image upload, chart helpers, ...)
│   ├── config.py               # Pydantic settings (env vars)
│   ├── constants.py            # Enums and constants
│   ├── deps.py                 # Dependency injection
│   └── main.py                 # App entry point
├── backend/                    # Core AI engine
│   ├── sfa_agent/              # Multi-stage agent pipeline
│   │   ├── agents/             # Pipeline stages (intent, planner, tables, ...)
│   │   ├── tools/              # Agent tools (SQL, math, RAG, market data, ...)
│   │   ├── llm_client/         # LLM client with rate limiting & retry
│   │   ├── sql_safety/         # SQL validation via sqlglot
│   │   ├── contracts/          # Typed schemas for each pipeline stage
│   │   └── reasoning_loop/     # Agentic loop orchestration
│   ├── services/               # Tenant manager, Excel parser, email service
│   ├── core/                   # Event bus (SSE streaming)
│   ├── data_mining/            # Path safety, data access guards
│   └── providers/              # LLM provider integrations
├── frontend/                   # UI layer
│   ├── templates/              # Jinja2 HTML templates
│   └── static/
│       ├── ts/                 # TypeScript source (22 modules)
│       ├── js/                 # Compiled JavaScript
│       ├── css/                # Stylesheets (dark/light themes)
│       └── img/                # Assets
├── docs/gifs/                  # Demo GIFs for README
├── requirements.txt            # Python dependencies (pinned)
├── tsconfig.json               # TypeScript configuration
└── docker-compose.yml          # Tenant database containers
```

## Demo

### Chat: Ask Questions, Get Charts

![Chat demo](docs/gifs/chat.gif)

### Add a Database

![Add database demo](docs/gifs/tentAdding.gif)

### Dashboard: Live-Polling Graphs

![Dashboard demo](docs/gifs/dashboard.gif)

## License

This project is licensed under the MIT License. See the [LICENSE](LICENSE) file for details.