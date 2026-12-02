# ChainTrace AI — Architecture

Team CIPHER NOVA · SIH26182

## 1. Design principles

1. **Provider-agnostic.** Swapping a data source is a `.env` change, never a code change.
2. **Normalize early.** Provider JSON is converted to internal dataclasses at the boundary; engines
   never see vendor-specific shapes.
3. **Deterministic and explainable.** Same input → same output. Every score decomposes into named
   features with weights. No ML, no LLM in the decision path.
4. **Honest about gaps.** Missing capability → explicit state (`NOT_SUPPORTED`, `NOT_CONFIGURED`,
   `NO_DATA`). Missing risk signal → `UNAVAILABLE`, excluded from the denominator. Nothing invented.
5. **Association ≠ ownership.** Enforced in vocabulary, response fields (`ownership_claim: false`,
   `result_type: INVESTIGATIVE_LEAD`) and tests.
6. **Demo must never fail.** MockProvider works with zero keys; a failing live provider degrades to
   a clearly labelled fallback instead of erroring.
7. **Zero install friction.** Runs on the Python standard library alone. FastAPI is optional.

## 2. Layered view

```
┌─────────────────────────────────────────────────────────────────┐
│ PRESENTATION   frontend/ (vanilla JS dashboard)  ·  HTML report │
├─────────────────────────────────────────────────────────────────┤
│ API            app/api/router.py  (framework-independent)       │
│                ├── backend/main.py          stdlib http.server  │
│                └── app/api/fastapi_app.py   FastAPI (optional)  │
├─────────────────────────────────────────────────────────────────┤
│ SCHEMAS        app/schemas/requests.py · responses.py           │
├─────────────────────────────────────────────────────────────────┤
│ SERVICES       transaction · attribution · evidence · wallet ·  │
│                report                                            │
├─────────────────────────────────────────────────────────────────┤
│ ENGINES        graph · fund_flow · vasp · scoring · risk        │
├─────────────────────────────────────────────────────────────────┤
│ MODELS         Wallet Transaction Entity Vasp GraphNode         │
│                GraphEdge FundFlowPath Evidence AttributionResult│
│                RiskResult InvestigationCase                     │
├─────────────────────────────────────────────────────────────────┤
│ PROVIDERS      base (interface) · mock · alchemy · bitquery ·   │
│                trm/arkham/elliptic/chainalysis/goldrush (skel.) │
├─────────────────────────────────────────────────────────────────┤
│ PERSISTENCE    app/db/  SQLite: investigations · cache · audit  │
└─────────────────────────────────────────────────────────────────┘
```

Dependencies point strictly downward. Engines import models and config only — never services,
never providers, never the API.

## 3. Request pipeline

`POST /api/v1/investigations/analyze` executes, in order:

| # | Step | Component |
|---|---|---|
| 1 | Parse and validate body (`case_id`, `wallet`, `chain`, `max_hops`, unknown fields rejected) | `schemas/requests.py` + `utils/validators.py` |
| 2 | Audit `ANALYZE_REQUEST` | `db/repositories.py` |
| 3 | Cache lookup (`provider:chain:wallet:querytype`) → logs `CACHE HIT` / `CACHE MISS` | `services/transaction_service.py` |
| 4 | Provider fetch; on any non-OK state from a live provider, fall back to mock and record a warning | `providers/registry.py` |
| 5 | Normalize to `Transaction[]`, sort by timestamp, cap at `MAX_TRANSACTIONS` | `utils/normalization.py` |
| 6 | If empty → return an honest `NO_DATA` result and stop | `services/attribution_service.py` |
| 7 | Resolve every address to an `Entity` (local registry first, optional intelligence enrichment capped at 25 lookups) | `engines/vasp_engine.py` |
| 8 | Build the graph: nodes + aggregated edges, annotate entities, BFS hop assignment | `engines/graph_engine.py` |
| 9 | Trace shortest fund-flow path to each labelled destination within `max_hops` | `engines/fund_flow_engine.py` |
| 10 | Group paths by `vasp_id`, score each candidate, rank | `engines/scoring_engine.py` |
| 11 | Build evidence + provenance per candidate | `services/evidence_service.py` |
| 12 | Assess risk over transactions, graph, entities and flows | `engines/risk_engine.py` |
| 13 | Compose narrative (deterministic template) | `services/attribution_service.py` |
| 14 | Serialize the SAHYOG response, persist it, audit `ANALYZE_COMPLETE` | `router.py` |

Typical latency in demo mode: **60–150 ms** end to end.

## 4. Graph model

**Nodes** (`GraphNode`): `subject_wallet`, `wallet`, `vasp`, `vasp_deposit_address`, `mixer`,
`sanctioned`, `high_risk_service`. Each carries `hop`, `volume_usd`, `tx_count` and an optional
`Entity`.

**Edges** (`GraphEdge`): one aggregated edge per ordered `(source, target)` pair, accumulating
`tx_count`, `total_amount_usd`, `tokens`, `tx_hashes` (evidence links) and first/last timestamps.

Hops are assigned by BFS over the **undirected** neighbourhood (proximity), while fund-flow tracing
prefers **directed** outgoing edges (actual value movement). If only an undirected path exists, the
association is suffixed `_bidirectional` so an inbound-only relationship — e.g. an exchange paying
the wallet — is never presented as the wallet depositing to the exchange.

Path metrics use the **weakest leg**: `volume = min(edge volumes)`, `tx_count = min(edge counts)`.
A chain cannot carry more value than its narrowest link.

For the UI the graph is trimmed to 60 nodes, prioritising the subject, then labelled nodes, then
closer/higher-volume nodes, and flagged `truncated: true`.

## 5. Data-flow guarantee

```
Bitquery ─┐
Alchemy  ─┼─► normalize_transactions() ─► Transaction[] ─► same engines ─► same response
Mock     ─┤
TRM      ─┘   normalize_entity()       ─► Entity[]
```

Enforced by: providers return `ProviderResult`; only `transaction_service` and `vasp_engine` call
normalization; engines accept dataclasses exclusively.

## 6. Persistence

SQLite via stdlib `sqlite3` (WAL mode), one connection per operation for thread safety.

| Table | Purpose |
|---|---|
| `investigations` | Full response JSON + indexed summary columns, keyed by `analysis_id` |
| `provider_cache` | Cached provider payloads with TTL, keyed by `provider:chain:wallet:type` |
| `audit_log` | Timestamped actions (`ANALYZE_REQUEST`, `ANALYZE_COMPLETE`, `REPORT_GENERATED`, …) |

Schema is plain SQL, portable to PostgreSQL by swapping the connection factory and `AUTOINCREMENT`.
SQLAlchemy was deliberately skipped to keep the prototype dependency-free.

## 7. Dual-server design

`app/api/router.py` exposes handlers returning `(status, payload)`. Two servers wrap it:

- `backend/main.py --stdlib` — `ThreadingHTTPServer`, zero dependencies, serves the dashboard too.
- `app/api/fastapi_app.py` — FastAPI routers + exception handlers + OpenAPI docs.

Identical contract, tested through both paths (`tests/test_api.py` internal, `tests/test_http.py`
over real sockets).

## 8. Error handling

`ChainTraceError` subclasses carry `status_code` and a stable machine-readable `code`, serialized
uniformly. Provider exceptions are caught inside `transaction_service._safe_call` and converted to
`ProviderResult.error`, so a third-party failure can never produce a 500.

Handled explicitly: invalid wallet · unsupported chain · malformed request · provider unavailable /
timeout / rate limit / not configured · empty wallet history · no VASP match · unavailable risk data
· persistence failure (degrades to a warning, response still returned).

## 9. What we deliberately did not build

Microservices · Kafka · Kubernetes · our own node or indexer · ML training · LLM-based VASP
prediction · full cross-chain implementation · production-scale intelligence database · dedicated
PDF engine · a Node build pipeline for the frontend.

Each was excluded because it would consume prototype time without improving the demonstrated
capability. The specification explicitly classes these as out of MVP scope.
