# QRNE-X — Quantum-Resonance Non-Reciprocal Exchange

<div align="center">

![QRNE-X Banner](assets/screenshots/banner.png)

**Production-grade AI-driven signal routing engine**
with real-time visualization, enforced non-reciprocal state evolution, and sub-10ms decision latency.

[![Python](https://img.shields.io/badge/Python-3.12-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://python.org)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.111-009688?style=for-the-badge&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com)
[![React](https://img.shields.io/badge/React-18-61DAFB?style=for-the-badge&logo=react&logoColor=black)](https://react.dev)
[![TypeScript](https://img.shields.io/badge/TypeScript-5.0-3178C6?style=for-the-badge&logo=typescript&logoColor=white)](https://typescriptlang.org)
[![Redis](https://img.shields.io/badge/Redis-7.0-DC382D?style=for-the-badge&logo=redis&logoColor=white)](https://redis.io)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL+TimescaleDB-16-336791?style=for-the-badge&logo=postgresql&logoColor=white)](https://postgresql.org)
[![Docker](https://img.shields.io/badge/Docker-Compose-2496ED?style=for-the-badge&logo=docker&logoColor=white)](https://docker.com)
[![License](https://img.shields.io/badge/License-MIT-green?style=for-the-badge)](LICENSE)

[Live Demo](#demo-flow) · [Quick Start](#quick-start) · [API Reference](#api-reference) · [Architecture](#architecture) · [Contributing](#contributing)

</div>

---

## Overview

**QRNE-X** is a real-time adaptive signal routing engine that enforces **non-reciprocal behavior** through asymmetric state dynamics and adapts in real time using AI — with production-grade reliability.

### Key Features

| Capability | Detail |
|------------|--------|
| **Non-Reciprocal Routing** | Mathematically guaranteed via asymmetric matrix A ≠ Aᵀ — not just learned behavior |
| **AI-Augmented Decisions** | ONNX-served inference with lightweight mock fallback and timeout protection |
| **Sub-10ms SLA** | Complete routing decision in < 10ms including state evolution, model inference, and response serialization |
| **Real-Time Visualization** | Premium React dashboard with confidence, isolation, and live event log |
| **Graceful Degradation** | Rule-based fallback activates instantly when AI confidence drops or inference times out |
| **State Persistence** | PostgreSQL + TimescaleDB for time-series events and Redis for high-speed state caching |

---

## Architecture

### High-Level System Diagram

```
┌─────────────────────────────────────────────────────────┐
│                    CLIENT LAYER                         │
│   React Dashboard (Vite)  │   Signal Injector (cURL)    │
└──────────────┬──────────────────────────┬───────────────┘
               │                          │ HTTPS / WSS
┌──────────────▼──────────────────────────▼───────────────┐
│              EDGE GATEWAY (Node.js :3000)               │
│      JWT Validation · Rate Limiting · WS Broadcasting   │
└──────────────┬──────────────────────────────────────────┘
               │ HTTP Proxy
┌──────────────▼──────────────────────────────────────────┐
│              CORE ENGINE (FastAPI :8000)                │
│                                                         │
│  Input → State Engine (σ Evolution) → ONNX Inference    │
│            (A ≠ Aᵀ enforced)             (8ms timeout)  │
└──────────────┬──────────────────────────┬───────────────┘
               │                          │
┌──────────────▼──────────┐    ┌──────────▼──────────────┐
│      PostgreSQL         │    │        Redis 7          │
│      TimescaleDB        │    │    State · Streams      │
└─────────────────────────┘    └─────────────────────────┘
```

---

## Core Concepts

### 1. Non-Reciprocal State Evolution

The heart of QRNE-X is a discrete-time state evolution rule:
**σ(t+1) = A · σ(t) + B · u(t)**

Where matrix **A** is enforced to be asymmetric (**A ≠ Aᵀ**). This ensures the system's response is inherently non-reciprocal, a critical requirement for high-isolation signal routing.

### 2. AI Routing Pipeline (< 10ms SLA)

1. **Validation**: Pydantic models enforce strict physical bounds on input signals.
2. **Evolution**: State engine computes the next quantum-inspired vector σ.
3. **Inference**: ONNX runtime performs port selection with an 8ms hard timeout.
4. **Fallback**: If confidence < 0.75, the system reverts to a rule-based table.
5. **Durability**: Decisions are streamed to Redis and persisted to TimescaleDB.

---

## Project Structure

```
QRNE-X/
├── docker-compose.yml          # Orchestration for all services
├── .env.example                # Environment configuration template
├── db/
│   └── init.sql                # Full schema + A-matrix triggers + seeds
├── core-engine/                # FastAPI Python backend
│   ├── app/
│   │   ├── main.py             # API routes & startup logic
│   │   ├── state_engine.py     # σ evolution logic
│   │   ├── onnx_service.py     # ONNX inference + mock fallback
│   │   ├── redis_service.py    # State caching & streams
│   │   ├── database.py         # SQLAlchemy ORM models
│   │   ├── auth.py             # JWT issuance & verification
│   │   └── models.py           # Pydantic schemas
│   └── requirements.txt
├── gateway/                    # Node.js edge gateway
│   ├── src/
│   │   └── server.js           # JWT + rate limit + WS broadcasting
│   └── package.json
└── dashboard/                  # React 18 frontend
    ├── src/
    │   ├── components/
    │   │   └── Dashboard.tsx   # Real-time visualization
    │   ├── hooks/
    │   │   └── useWebSocket.ts # WS with exponential backoff
    │   └── index.css           # Glassmorphism design system
    └── package.json
```

---

## API Reference (Core Engine)

| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/auth/login` | Authenticate and receive JWT |
| POST | `/sessions` | Create a new routing session |
| POST | `/routing/signal` | Route a signal (Critical Path) |
| GET | `/metrics/summary` | Real-time system performance summary |
| GET | `/health/ready` | Detailed service readiness check |

---

## Quick Start

### 1. Clone & Configure
```bash
git clone https://github.com/jaiprakash-k/QRNE-X.git
cd QRNE-X
cp .env.example .env
```

### 2. Generate Keys
```bash
mkdir -p keys
openssl genrsa -out keys/private.pem 2048
openssl rsa -in keys/private.pem -pubout -out keys/public.pem
```

### 3. Launch
```bash
docker compose up --build
```
Access the dashboard at **http://localhost:5173**.  
Default credentials: `admin@qrne-x.io` / `admin123`

---

## License
MIT — Engineered for non-reciprocal correctness. Built for production.
