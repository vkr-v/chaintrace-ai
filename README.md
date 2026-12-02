# ChainTrace AI

**Automated Blockchain Intelligence & VASP Attribution Platform**

| | |
|---|---|
| **Project** | ChainTrace AI |
| **Team** | CIPHER NOVA |
| **Problem Statement** | **SIH26182** — Automated Attribution of Unknown Cryptocurrency Wallets to Nearest Virtual Asset Service Providers (VASPs) through Blockchain Intelligence APIs |
| **Status** | Working prototype (demo-ready, no API keys required) |
| **Stack** | Python 3.9+ standard library · optional FastAPI · SQLite · vanilla JS dashboard |

> **Association ≠ Ownership.**
> VASP association is an investigative lead based on available blockchain evidence and does not
> establish wallet ownership, beneficial ownership or customer identity.

---

## 1. The problem in simple language

When a cybercrime is reported, investigators often end up with just one thing: **a cryptocurrency
wallet address**. Nobody knows who controls it. Blockchains record transactions, not identities.

But funds rarely stay put. They eventually move towards a **VASP** — an exchange or crypto service
such as Binance, Coinbase or Kraken. VASPs perform KYC, so they *do* know their customers. If an
investigator can determine which VASP a suspect wallet is most closely connected to, they can send
a lawful information request (via India's **SAHYOG** portal) to that VASP and potentially identify
the account holder or freeze assets.

The hard part is deciding **which VASP is the "nearest"** one, and proving it with evidence.
That is exactly what ChainTrace AI automates.

## 2. What ChainTrace AI does

```
SAHYOG case  +  wallet address  +  blockchain
                     │
                     ▼
              ChainTrace AI
                     │
   ┌─────────────────┴─────────────────┐
   ▼                                   ▼
blockchain evidence            transaction graph
   ▼                                   ▼
fund-flow paths  ──►  VASP candidates  ──►  ranked attribution
                                             ▼
                              nearest / strongest VASP
                              explainable attribution score
                              risk score
                              evidence + provenance
                              investigation report
                                             ▼
                                  SAHYOG-compatible response
```

The output is an **investigative lead**, never a claim of ownership.

### "Nearest" means relationship proximity, not geography

```
Wallet ──► Binance deposit address              path distance 1  (direct, strong)
Wallet ──► A ──► B ──► C ──► Binance            path distance 4  (indirect, weak)
```

Shorter, more direct fund-flow paths score higher.

### Terminology we use (and avoid)

| We say | We never say |
|---|---|
| strongest VASP association | "Binance owns this wallet" |
| nearest relevant VASP | "the wallet definitely belongs to X" |
| VASP-associated address | "identified customer" |
| attribution score 91/100 | "91% probability" |
| investigative lead | "proof of ownership" |

---

## 3. Architecture

```
                            SAHYOG portal
                                  │  case_id + wallet + chain
                                  ▼
                       ┌──────────────────────┐
                       │   CHAINTRACE API     │   (FastAPI or stdlib server)
                       └──────────┬───────────┘
                                  ▼
                       ┌──────────────────────┐
                       │ PROVIDER ABSTRACTION │   IntelligenceProvider interface
                       └──────────┬───────────┘
             ┌──────────┬─────────┼─────────┬──────────┐
             ▼          ▼         ▼         ▼          ▼
           Mock     Alchemy   Bitquery    TRM       Arkham …
        (synthetic) (live)  (unverified) (skeleton) (skeleton)
             └──────────┴─────────┬─────────┴──────────┘
                                  ▼
                     ┌────────────────────────┐
                     │  NORMALIZED DATA LAYER │  Wallet / Transaction / Entity …
                     └────────────┬───────────┘
                                  ▼
                    ┌─────────────────────────────┐
                    │  CHAINTRACE CORE ENGINE     │
                    ├──────────┬────────┬─────────┤
                    │  Graph   │  Fund  │  VASP   │
                    │  Engine  │  Flow  │  Engine │
                    ├──────────┴────┬───┴─────────┤
                    │  Attribution  │    Risk     │
                    │    Scoring    │   Scoring   │
                    └───────┬───────┴──────┬──────┘
                            ▼              ▼
                        Evidence  +  Provenance
                                  ▼
                   Dashboard  ·  Report  ·  SAHYOG response
```

**Key rule:** the frontend never knows which provider returned the data, and the attribution engine
never sees provider-specific JSON.

### Core modules

| Module | File | Responsibility |
|---|---|---|
| Config | `backend/app/core/config.py` | All tunables + weights, read from `.env` |
| Validators | `backend/app/utils/validators.py` | Wallet / chain / case-id / hop validation |
| Normalization | `backend/app/utils/normalization.py` | Provider JSON → normalized dataclasses |
| Provider base | `backend/app/providers/base.py` | `IntelligenceProvider` interface + `ProviderResult` states |
| Provider registry | `backend/app/providers/registry.py` | Provider selection, mock fallback, honest status |
| Mock provider | `backend/app/providers/mock.py` | Deterministic synthetic data (demo mode) |
| Graph engine | `backend/app/engines/graph_engine.py` | Nodes/edges, entity annotation, BFS hop assignment |
| Fund-flow engine | `backend/app/engines/fund_flow_engine.py` | Shortest paths, path distance, direct/indirect |
| VASP engine | `backend/app/engines/vasp_engine.py` | Local registry, address→entity resolution |
| Scoring engine | `backend/app/engines/scoring_engine.py` | Deterministic attribution score + ranking |
| Risk engine | `backend/app/engines/risk_engine.py` | Risk signals, coverage-aware risk score |
| Transaction service | `backend/app/services/transaction_service.py` | Fetch + normalize + SQLite cache |
| Evidence service | `backend/app/services/evidence_service.py` | Evidence items + source provenance |
| Attribution service | `backend/app/services/attribution_service.py` | Orchestrates the whole pipeline |
| Report service | `backend/app/services/report_service.py` | JSON / HTML / text reports |
| Router | `backend/app/api/router.py` | Framework-independent endpoint handlers |

---

## 4. Provider architecture

Every data source implements one interface:

```python
class IntelligenceProvider:
    async def get_transactions(self, wallet, chain) -> ProviderResult: ...
    async def get_transfers(self, wallet, chain)    -> ProviderResult: ...
    async def get_entity(self, address, chain)      -> ProviderResult: ...
    async def trace_flow(self, wallet, chain, max_hops=3) -> ProviderResult: ...
    async def get_risk(self, address, chain)        -> ProviderResult: ...
```

Anything a provider cannot do returns an explicit state instead of fabricated data:

`OK` · `NO_DATA` · `NOT_SUPPORTED` · `NOT_CONFIGURED` · `ERROR`

### Supported providers — honest status

| Provider | Type | Implementation | Configured by default | Transactions | Entity intel | Risk intel |
|---|---|---|---|---|---|---|
| **Mock** | synthetic | ✅ implemented | ✅ yes (no key needed) | ✅ | ✗ deliberately not | ✗ |
| **Alchemy** | blockchain data | ✅ implemented | ✗ needs `ALCHEMY_API_KEY` | ✅ | ✗ | ✗ |
| **Bitquery** | blockchain data | ⚠️ implemented, **not verified** live | ✗ needs `BITQUERY_API_KEY` | ✅ | ✗ | ✗ |
| GoldRush / Covalent | blockchain data | 🔲 adapter skeleton | ✗ | ✗ | ✗ | ✗ |
| TRM Labs | intelligence | 🔲 adapter skeleton | ✗ (commercial contract) | ✗ | 🔲 | 🔲 |
| Arkham | intelligence | 🔲 adapter skeleton | ✗ | ✗ | 🔲 | ✗ |
| Elliptic | intelligence | 🔲 adapter skeleton | ✗ (commercial contract) | ✗ | 🔲 | ✗ |
| Chainalysis | intelligence | 🔲 adapter skeleton | ✗ (commercial contract) | ✗ | 🔲 | ✗ |

Live status is always available at `GET /api/v1/providers`. See `docs/providers.md` for the full table.

**We did not build a commercial-scale intelligence database.** External providers supply raw
blockchain data and (optionally) labels. ChainTrace AI's contribution is the normalization, graph,
fund-flow, attribution, risk, evidence and reporting layer.

---

## 5. Installation and running

Requirements: **Python 3.9 or newer.** Nothing else.

```bash
cd chaintrace-ai
cp .env.example .env          # optional; defaults already work

python3 backend/main.py --stdlib
```

Open **<http://127.0.0.1:8000/>**

That's it — demo mode needs no API keys, no `pip install`, no Node.js, no build step.

### Optional: FastAPI mode (adds interactive OpenAPI docs)

```bash
pip install -r backend/requirements.txt
python3 backend/main.py                 # auto-detects FastAPI
# docs at http://127.0.0.1:8000/docs
```

The API contract is identical in both modes — both delegate to `app/api/router.py`.

### Optional: Docker

```bash
docker compose up --build
# http://localhost:8000/
```

### Useful flags

```bash
python3 backend/main.py --stdlib --port 8080     # different port
python3 backend/main.py --host 0.0.0.0           # expose on LAN (see Security below)
python3 backend/main.py --reload                 # FastAPI autoreload
```

### Tests

```bash
python3 run_tests.py            # all suites
python3 run_tests.py -v         # verbose
python3 run_tests.py api        # one suite: validation|engines|scoring|api|http
```

**145 tests, all passing** (stdlib `unittest`; pytest not required).

---

## 6. Configuration

Everything lives in `.env` (see `.env.example`). Highlights:

```ini
PROVIDER=mock                  # mock | alchemy | bitquery
INTELLIGENCE_PROVIDER=none     # trm | arkham | elliptic | chainalysis | none
ALCHEMY_API_KEY=
DATABASE_URL=sqlite:///./data/chaintrace.db
MAX_HOPS=3

# attribution weights (prototype values, normalized internally)
W_DIRECTNESS=0.35
W_PATH_PROXIMITY=0.25
W_ENTITY_STRENGTH=0.20
W_FREQUENCY=0.10
W_VOLUME=0.10
MIN_ATTRIBUTION_SCORE=25
```

Weights are configuration, not code. Changing them never requires editing an engine.

**Never commit a real `.env`.** It is git-ignored.

---

## 7. API

Main endpoint:

```http
POST /api/v1/investigations/analyze
Content-Type: application/json

{
  "case_id": "CASE-001",
  "wallet": "0xa1000000000000000000000000000000000000c1",
  "chain": "ethereum",
  "max_hops": 3
}
```

Response (abridged):

```json
{
  "case_id": "CASE-001",
  "wallet": "0xa1000000000000000000000000000000000000c1",
  "chain": "ethereum",
  "nearest_vasp": "Binance",
  "attribution_score": 91.6,
  "attribution_strength": "STRONG",
  "risk_score": 10.5,
  "risk_level": "LOW",
  "path_distance": 1,
  "association_type": "direct",
  "attribution_found": true,
  "alternatives": [
    { "vasp": "Coinbase", "score": 25.0, "strength": "WEAK", "path_distance": 3 },
    { "vasp": "Kraken",   "score": 23.9, "strength": "WEAK", "path_distance": 3 }
  ],
  "vasp_ranking": [ "…full breakdown with features and best_path…" ],
  "evidence": [ "…explainable evidence items…" ],
  "source_provenance": [ "…provider, source, tx hash, timestamps, reason…" ],
  "risk_detail": { "signals": ["…per-signal value/weight/status…"] },
  "graph": { "nodes": [], "edges": [] },
  "timeline": [],
  "narrative": "Case CASE-001: wallet … The strongest VASP association is Binance …",
  "provider": { "name": "mock", "data_origin": "DEMO_SYNTHETIC", "is_synthetic": true },
  "result_type": "INVESTIGATIVE_LEAD",
  "ownership_claim": false,
  "disclaimer": "VASP association is an investigative lead …"
}
```

### All endpoints

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/` | Investigator dashboard |
| `GET` | `/health` | Service, database and active-provider health |
| `POST` | `/api/v1/investigations/analyze` | **Main SAHYOG endpoint** |
| `GET` | `/api/v1/investigations/{case_id}` | Latest stored analysis + history |
| `GET` | `/api/v1/investigations` | Recent analyses |
| `GET` | `/api/v1/wallet/{wallet}` | Wallet validation + activity summary |
| `POST` | `/api/v1/reports/{case_id}` | Generate report (`json` \| `html` \| `text`) |
| `GET` | `/api/v1/reports/{case_id}/html` | Raw HTML report (print → PDF) |
| `GET` | `/api/v1/demo/cases` | The five synthetic demo cases |
| `GET` | `/api/v1/providers` | Honest per-provider capability status |
| `GET` | `/api/v1/vasps` | Local VASP registry summary |
| `GET` | `/api/v1/scoring` | Live scoring/risk model description |
| `GET` | `/api/v1/contract` | Documented SAHYOG-compatible contract |
| `GET` | `/api/v1/audit` | Audit log entries |
| `POST` | `/api/v1/cache/clear` | Clear the provider cache |

Error contract:

```json
{ "success": false,
  "error": { "code": "INVALID_WALLET", "message": "…", "details": {} },
  "timestamp": "2026-06-01T10:00:00Z" }
```

Codes: `INVALID_WALLET` · `UNSUPPORTED_CHAIN` · `INVALID_REQUEST` · `CASE_NOT_FOUND` ·
`PROVIDER_NOT_CONFIGURED` · `PROVIDER_UNAVAILABLE` · `PROVIDER_TIMEOUT` · `PROVIDER_RATE_LIMIT`

Full details in `docs/api-spec.md`.

---

## 8. Scoring

### Attribution score (0–100, deterministic, explainable)

```
score = 0.35·directness
      + 0.25·path_proximity
      + 0.20·entity_strength
      + 0.10·frequency
      + 0.10·volume
```

Each feature is normalized to 0–100:

| Feature | Definition |
|---|---|
| `directness` | 100 for a direct wallet→VASP-address relationship; 45 at 2 hops; 20 at 3 hops |
| `path_proximity` | `100 / hops` |
| `entity_strength` | label source confidence (deposit-address labels +10), **discounted by distance** |
| `frequency` | proximity-discounted interactions ÷ cap (50) |
| `volume` | proximity-discounted relevant value ÷ cap ($250k) |

Proximity decay applied to label/frequency/volume: `1 / (1 + 0.5·(hops − 1))`.

Bands: **STRONG** ≥ 70 · **MODERATE** ≥ 45 · **WEAK** ≥ 25 · below `MIN_ATTRIBUTION_SCORE` (25)
→ *no VASP is named at all*.

If the top two candidates are within 8 points, the result is explicitly flagged **AMBIGUOUS**.

### Risk score (0–100, separate from attribution)

```
risk = Σ(signal_value · weight) / Σ(weight of AVAILABLE signals)
```

| Signal | Weight |
|---|---|
| high-risk entity exposure | 0.30 |
| sanctions exposure | 0.25 |
| mixer exposure | 0.15 |
| suspicious pattern (fan-out / layering / structuring / pass-through) | 0.15 |
| high-risk service | 0.10 |
| rapid movement (< 60 min) | 0.05 |

Bands: CRITICAL ≥ 75 · HIGH ≥ 55 · MEDIUM ≥ 30 · LOW ≥ 10 · MINIMAL below.

**Unavailable signals are marked `UNAVAILABLE` and excluded from the denominator** — never
silently treated as zero, never fabricated. `signal_coverage` reports how much of the model was
actually measurable.

These are prototype weights, **not official SIH weights** and not statistically calibrated.
See `docs/scoring.md`.

---

## 9. Demo mode

`PROVIDER=mock` (the default) makes the entire platform work with **no external API keys**, so the
SIH demonstration cannot fail because of a third-party outage or rate limit.

Five deterministic demo cases:

| Case | Scenario | Result |
|---|---|---|
| **CASE-001** | Strong direct Binance deposits | Binance **91.6** STRONG (direct, 1 hop) · Coinbase 25.0 · Kraken 23.9 · risk LOW |
| **CASE-002** | Multiple VASP exposure | Coinbase **82.0** STRONG (direct) · Binance 50.5 (higher volume, 2 hops) · Kraken 24.4 |
| **CASE-003** | Ambiguous | Binance **42.4** · Coinbase 42.1 · Kraken 41.0 → flagged **AMBIGUOUS** |
| **CASE-004** | High-risk layering | risk **83.6 CRITICAL** (mixer + sanctions + rapid movement) |
| **CASE-005** | No useful attribution | `attribution_found: false`, **no VASP invented** |

All synthetic data is labelled `DEMO_SYNTHETIC` in every response, every provenance record, the
dashboard banner and the report header. **Mock data is never presented as live blockchain data.**

`docs/demo.md` contains a suggested 4-minute demo script.

---

## 10. SAHYOG integration

The real internal SAHYOG API specification is **not public**. We therefore implement a documented
**SAHYOG-compatible contract** (`GET /api/v1/contract`) covering request shape, response shape, an
authentication placeholder, `case_id` handling and audit fields. It can be adapted to the official
spec without touching the engines.

Authentication is a **documented placeholder** and is **not enforced** in the prototype.

Audit fields on every analysis: `case_id`, `analysis_id`, `requested_at`, `completed_at`,
`duration_ms`, `provider.name`, `provider.data_origin`, and per-evidence `retrieved_at`.

---

## 11. Investigation report

One click from the dashboard, or `POST /api/v1/reports/{case_id}`:

- **JSON** — machine-readable, saved to `reports/generated/`
- **HTML** — self-contained (inline CSS), print-to-PDF friendly, saved to `reports/generated/`
- **Text** — console/email friendly

Every report contains: case ID, wallet, chain, nearest VASP, attribution score, risk score,
fund-flow path, supporting transactions with amounts and timestamps, VASP alternatives, evidence,
source provenance, warnings, and the disclaimer. Dedicated PDF generation was deliberately skipped
(browser print produces a clean PDF from the HTML report).

---

## 12. Security

Implemented for the prototype:

- secrets only via `.env` (git-ignored); no keys in code, logs, cache or error messages
- strict input validation on wallet, chain, case ID, hop count and unknown request fields
- SQL is fully parameterized; no string-built queries
- no shell execution and no dynamic code evaluation anywhere
- audit timestamps, `analysis_id` and source provenance on every result
- provider failures are contained: they degrade to a labelled fallback, never crash the API

Not implemented, and **must** be added before any real deployment:

- **the API is unauthenticated** — `authentication.enforced` is `false` in the contract. Do not
  expose this beyond localhost/demo without adding auth.
- CORS is `*` for demo convenience — restrict it in production.
- no rate limiting, no TLS termination, no RBAC, no PII handling controls.

## 13. Limitations (honest)

- Only **Ethereum** is implemented. Other chains are declared and return `NOT_SUPPORTED`.
- The VASP registry is **small and synthetic** (6 entries, placeholder addresses). It is **not
  comprehensive** and does not contain real VASP attribution data.
- No commercial intelligence provider is configured, so sanctions/mixer detection relies on the
  local registry only.
- Alchemy provides no USD pricing on the transfers endpoint; volume features then use native/token
  amounts as relative magnitudes, and the response carries a warning saying so.
- The Bitquery adapter is written but **not verified** against a live account.
- Scores are transparent heuristics, **not calibrated probabilities**; weights are unvalidated.
- No address clustering, no cross-chain tracing, no time-series modelling, no ML.
- Graph depth is capped at 3 hops and transactions at 400 per wallet for MVP performance.

## 14. Future scope

More chains (Bitcoin, Tron, BNB, Solana, Polygon) · real licensed intelligence providers ·
cross-chain and bridge tracing · address clustering and change heuristics · a genuine large-scale
VASP intelligence database · statistically calibrated scoring validated against known ground truth ·
authentication, RBAC and rate limiting · PostgreSQL, background workers and horizontal scaling ·
optional LLM narrative summarisation (report text only, never scoring).

---

## 15. Repository layout

```
chaintrace-ai/
├── README.md · PROGRESS.md · CONTINUE.md
├── .env.example · .gitignore · Dockerfile · docker-compose.yml · run_tests.py
├── backend/
│   ├── main.py                  # stdlib + FastAPI entry point
│   ├── requirements.txt         # OPTIONAL (FastAPI mode only)
│   └── app/
│       ├── api/                 # router.py, fastapi_app.py, routes/
│       ├── core/                # config, constants, exceptions, logging
│       ├── models/              # normalized dataclasses
│       ├── schemas/             # request parsing, response contract
│       ├── providers/           # base + mock + alchemy + bitquery + skeletons
│       ├── engines/             # graph, fund_flow, vasp, scoring, risk
│       ├── services/            # transaction, attribution, evidence, wallet, report
│       ├── data/                # vasp_registry.json, demo_cases.json
│       ├── db/                  # SQLite database + repositories
│       └── utils/               # validators, normalization, formatting
├── frontend/                    # index.html, app.js, styles.css (zero build)
├── tests/                       # 145 unittest tests
├── docs/                        # architecture, api-spec, providers, scoring, demo, continuation
├── data/                        # SQLite database (runtime)
└── reports/generated/           # generated reports (runtime)
```

---

## Disclaimer

ChainTrace AI produces **investigative leads**, not conclusions. A VASP association means that
blockchain evidence links a wallet to infrastructure associated with that VASP. It does **not**
establish ownership, beneficial ownership or customer identity. Attribution and risk values are
deterministic prototype **scores**, not probabilities. Any operational use must be corroborated
through lawful VASP disclosure and due process.

All demo data is synthetic and clearly labelled as such.
