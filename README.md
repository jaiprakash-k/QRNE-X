# QRNE-X — Quantum-Resonance Non-Reciprocal Exchange

**Production-grade AI-driven signal routing engine** with real-time visualization, non-reciprocal state evolution, and sub-10ms decision latency.

---

## Architecture

```
Client Dashboard (React/Vite)          ← WebSocket ← Redis Streams
        │
        ▼ HTTPS
Edge Gateway (Node.js :3000)           JWT · Rate Limit · Proxy
        │
        ▼ HTTP
Core Engine (FastAPI :8000)            State Engine · ONNX · Routing
        │
    ┌───┴───┐
    ▼       ▼
PostgreSQL  Redis
TimescaleDB (State + Streams)
```

### Key Components

| Layer | Tech | Purpose |
|-------|------|---------|
| **Core Engine** | FastAPI, NumPy, ONNX Runtime | State evolution σ(t+1)=Aσ(t)+B·u, AI inference, routing |
| **Gateway** | Node.js, Express, WS | JWT RS256 auth, rate limiting, WebSocket streaming |
| **Dashboard** | React 18, TypeScript, Recharts | Real-time confidence/latency/isolation charts |
| **Data** | PostgreSQL + TimescaleDB | Time-series hypertables, session tracking |
| **Cache** | Redis 7 | σ state, optimistic locking, Streams, blacklist |

---

## Quick Start

### Prerequisites
- Docker & Docker Compose
- Node.js 20+
- Python 3.12+

### 1. Clone & Configure

```bash
cd QRNE-X
cp .env.example .env
```

### 2. Start Infrastructure

```bash
docker compose up postgres redis -d
```

### 3. Start Core Engine

```bash
cd core-engine
python -m venv venv && source venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

### 4. Start Gateway

```bash
cd gateway
npm install
npm run dev
```

### 5. Start Dashboard

```bash
cd dashboard
npm install
npm run dev
```

### Or: Start Everything with Docker Compose

```bash
docker compose up --build
```

Access:
- **Dashboard**: http://localhost:5173
- **API Docs**: http://localhost:8000/docs
- **Gateway**: http://localhost:3000/health

Default credentials: `admin@qrne-x.io` / `admin123`

---

## Core Concepts

### Non-Reciprocal State Evolution

The system enforces **A ≠ Aᵀ** (non-symmetric transition matrix) at three independent layers:
1. **Database trigger** — prevents symmetric configs from being persisted
2. **Session initialization** — re-validates before any routing begins
3. **Runtime check** — every 100 evolution ticks

### AI Routing Pipeline (< 10ms SLA)

```
Input Validation → State Retrieval → Optimistic Lock → σ Evolution
                                                          ↓
API Response ← Confidence Gate ← ONNX Inference (8ms timeout)
                    ↓                      ↓ (if timeout or low confidence)
              Hybrid Mode            Fallback Mode (rule-based)
```

### Optimistic Locking

Concurrent σ mutations use Redis version counters with Lua-scripted atomic compare-and-set. Prevents race conditions without blocking.

---

## API Reference

| Method | Endpoint | Auth | Description |
|--------|----------|------|-------------|
| POST | `/auth/login` | — | Authenticate, receive JWT |
| POST | `/sessions` | operator+ | Create routing session |
| POST | `/routing/signal` | operator+ | Route a signal (critical path) |
| GET | `/routing/history/:id` | owner/admin | Session event history |
| GET | `/config/current` | any | Active system configuration |
| POST | `/config` | admin | Create new config |
| GET | `/metrics/summary` | any | Real-time metrics |
| GET | `/health/ready` | — | Readiness probe |
| WS | `/ws/stream?token=` | JWT | Live decision stream |

---

## Project Structure

```
QRNE-X/
├── docker-compose.yml          # All services orchestration
├── db/
│   └── init.sql                # Full schema + triggers + seeds
├── core-engine/                # FastAPI Python backend
│   ├── app/
│   │   ├── main.py             # FastAPI routes & handlers
│   │   ├── state_engine.py     # σ(t+1) = A·σ(t) + B·u
│   │   ├── onnx_service.py     # ONNX inference + mock + adapter
│   │   ├── quantum_provider.py # QuantumProvider interface
│   │   ├── redis_service.py    # State, locking, streams
│   │   ├── database.py         # Async SQLAlchemy ORM
│   │   ├── auth.py             # JWT RS256 tokens
│   │   ├── models.py           # Pydantic validation schemas
│   │   └── config.py           # Environment settings
│   ├── requirements.txt
│   └── Dockerfile
├── gateway/                    # Node.js edge gateway
│   ├── src/
│   │   └── server.js           # JWT + rate limit + proxy + WS
│   ├── package.json
│   └── Dockerfile
├── dashboard/                  # React 18 frontend
│   ├── src/
│   │   ├── App.tsx             # Auth flow + root
│   │   ├── components/
│   │   │   └── Dashboard.tsx   # Real-time visualization
│   │   ├── hooks/
│   │   │   └── useWebSocket.ts # WS with exponential backoff
│   │   ├── types.ts            # TypeScript contracts
│   │   └── index.css           # Glassmorphism design system
│   ├── package.json
│   └── Dockerfile
└── keys/                       # RS256 JWT keys (git-ignored)
    ├── private.pem
    └── public.pem
```

---

## License

MIT
