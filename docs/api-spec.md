# ChainTrace AI — API Specification

Base URL: `http://127.0.0.1:8000` · Content type: `application/json` · All timestamps ISO-8601 UTC (`…Z`)

Authentication is a **documented placeholder and is NOT enforced** in the prototype
(`GET /api/v1/contract` reports `authentication.enforced: false`).

---

## POST /api/v1/investigations/analyze

The main SAHYOG endpoint.

### Request

| Field | Type | Required | Default | Notes |
|---|---|---|---|---|
| `case_id` | string | ✅ | — | 3–64 chars, `[A-Za-z0-9._-]`, must start alphanumeric |
| `wallet` | string | ✅ | — | Ethereum address `0x` + 40 hex; lowercased internally |
| `chain` | string | — | `ethereum` | Aliases accepted (`eth`, `mainnet`, `erc20`) |
| `max_hops` | int | — | `MAX_HOPS` (3) | ≥ 1, capped at `MAX_HOPS` |
| `use_cache` | bool | — | `true` | Set `false` to force a provider fetch |
| `include_graph` | bool | — | `true` | Set `false` to omit the graph payload |
| `requested_by` | string | — | `null` | Free-form investigator reference (≤ 120 chars) |

Unknown fields are rejected with `INVALID_REQUEST`.

```bash
curl -s -X POST http://127.0.0.1:8000/api/v1/investigations/analyze \
  -H 'Content-Type: application/json' \
  -d '{"case_id":"CASE-001","wallet":"0xa1000000000000000000000000000000000000c1","chain":"ethereum"}'
```

### Response — SAHYOG contract fields

| Field | Type | Notes |
|---|---|---|
| `case_id` · `wallet` · `chain` | string | Echoed, normalized |
| `nearest_vasp` | string \| null | `null` when no strong association exists |
| `attribution_score` | float | 0–100. **A score, not a probability** |
| `attribution_strength` | string | `STRONG` \| `MODERATE` \| `WEAK` \| `INSUFFICIENT` \| `NONE` |
| `risk_score` | float | 0–100, independent of attribution |
| `risk_level` | string | `CRITICAL` \| `HIGH` \| `MEDIUM` \| `LOW` \| `MINIMAL` |
| `path_distance` | int \| null | Hops to the strongest VASP-associated address |
| `association_type` | string \| null | `direct` \| `indirect` (\| `…_bidirectional`) |
| `attribution_found` | bool | `false` ⇒ no VASP is named |
| `attribution_reason` | string | Human-readable reason; may contain `AMBIGUOUS`, `NO_VASP_MATCH`, `NO_STRONG_ASSOCIATION`, `NO_DATA` |
| `alternatives[]` | array | All candidates except rank 1 |
| `evidence[]` | array | Explainable evidence items |
| `source_provenance[]` | array | Where each fact came from |

### Response — ChainTrace extensions

| Field | Notes |
|---|---|
| `vasp_ranking[]` | Full ranking with `features`, `relevant_tx_count`, `relevant_volume_usd`, `best_path` |
| `attribution_detail` | Weights used, candidate list, nearest candidate detail |
| `risk_detail` | `signals[]` (value/weight/status), `signal_coverage`, `note`, evidence |
| `graph` | `nodes[]`, `edges[]`, `node_count`, `edge_count`, `truncated` |
| `timeline[]` | Chronological transactions (max 60) with `direction` `in`/`out` |
| `wallet_summary` | `tx_count`, `total_in_usd`, `total_out_usd`, `first_seen`, `last_seen` |
| `narrative` | Deterministic template summary (no LLM) |
| `scoring_model` / `risk_model` | Live model description, `is_probability: false` |
| `provider` | `{ name, data_origin, is_synthetic }` |
| `warnings[]` | Fallbacks, unavailable pricing, unverified integrations, empty history |
| `analysis_id` · `requested_at` · `completed_at` · `duration_ms` | Audit fields |
| `result_type` | Always `INVESTIGATIVE_LEAD` |
| `ownership_claim` | Always `false` |
| `disclaimer` | Association ≠ ownership text |

### Object shapes

**Evidence**
```json
{
  "evidence_id": "binance-path",
  "kind": "fund_flow_path",
  "description": "Direct fund-flow relationship to Binance-associated infrastructure at path distance 1: …",
  "strength": "STRONG",
  "related_vasp": "Binance",
  "tx_hashes": ["0x…"],
  "addresses": ["0x…", "0x…"],
  "values": { "path_distance": 1, "association": "direct" },
  "provenance": [ { "…": "…" } ]
}
```
`kind` ∈ `fund_flow_path` · `entity_label` · `interaction_activity` · `supporting_transactions` ·
`score_breakdown` · `no_attribution` · `risk_sanctions` · `risk_mixer` · `risk_entity_exposure` ·
`risk_service_exposure` · `risk_rapid_movement` · `risk_pattern`

**SourceProvenance**
```json
{
  "provider": "mock",
  "source": "mock_dataset:CASE-001",
  "address": "0xb1de…00d1",
  "tx_hash": "0x…",
  "observed_at": "2026-06-02T00:00:00Z",
  "retrieved_at": "2026-06-27T09:14:02Z",
  "reason": "shortest traced fund-flow path to a labelled destination",
  "data_origin": "DEMO_SYNTHETIC"
}
```

**Graph node / edge**
```json
{ "id": "0x…", "type": "vasp_deposit_address", "label": "Binance deposit address",
  "is_subject": false, "hop": 1, "volume_usd": 84000.0, "tx_count": 46, "entity": { } }

{ "id": "0xa…->0xb…", "source": "0xa…", "target": "0xb…", "type": "transfer",
  "tx_count": 46, "total_amount_usd": 84000.0, "tokens": ["USDT"],
  "tx_hashes": ["0x…"], "first_timestamp": "…", "last_timestamp": "…" }
```

---

## GET /api/v1/investigations/{case_id}

Latest stored analysis plus a short history.

```json
{ "case_id": "CASE-001", "result": { "…full analyze response…" },
  "history": [ { "analysis_id": "ANL-…", "attribution_score": 91.6, "completed_at": "…" } ] }
```
`404 CASE_NOT_FOUND` if the case was never analysed.

## GET /api/v1/investigations?limit=25

Recent analyses across all cases: `{ "count": 12, "recent": [ … ] }`

## GET /api/v1/wallet/{wallet}?chain=ethereum

Validation + activity summary without a full attribution run.

Returns `wallet`, `valid`, `summary`, `provider`, `transaction_count`,
`distinct_counterparties`, `top_counterparties[]` (with labels where known), `tokens[]`,
`labelled_counterparties[]`, `warnings[]`, `disclaimer`.

## POST /api/v1/reports/{case_id}

| Field | Type | Default | Notes |
|---|---|---|---|
| `format` | string | `json` | `json` \| `html` \| `text` |
| `persist` | bool | `true` | Write to `reports/generated/` (json/html) |
| `wallet` | string | — | If the case is not stored yet, analyse on demand |
| `chain` | string | `ethereum` | Used with `wallet` |

`json` → `{ case_id, format, report, saved_to }` ·
`html`/`text` → `{ case_id, format, content_type, content, saved_to }`

`404 CASE_NOT_FOUND` when the case is unknown and no `wallet` is supplied.
`400 INVALID_REQUEST` for unsupported formats (e.g. `pdf`).

## GET /api/v1/reports/{case_id}/html

Raw `text/html` for direct browser viewing and print-to-PDF.

## GET /health

`status`, `platform`, `team`, `problem_statement`, `version`, `environment`, `database`,
`active_provider` (with `is_synthetic`), `configured_chains`, `stored_investigations`,
`vasp_registry` (with `comprehensive: false`), `disclaimer`.

## GET /api/v1/providers

Per-adapter `configured`, `data_origin`, `supported_chains`, `capabilities`, `documentation`,
`implementation` (`implemented` | `implemented_not_verified` | `adapter_skeleton`) and `active`.

## GET /api/v1/demo/cases · /api/v1/vasps · /api/v1/scoring · /api/v1/contract · /api/v1/audit

Demo catalogue (all `DEMO_SYNTHETIC`) · registry summary (`comprehensive: false`) · live scoring and
risk model description · documented SAHYOG contract · audit entries.

## POST /api/v1/cache/clear

`{ "cleared_entries": 7 }`

---

## Errors

```json
{ "success": false,
  "error": { "code": "INVALID_WALLET", "message": "Invalid Ethereum address…", "details": {} },
  "timestamp": "2026-06-27T09:14:02Z",
  "platform": "ChainTrace AI" }
```

| HTTP | Code | Cause |
|---|---|---|
| 400 | `INVALID_WALLET` | Malformed address for the chain |
| 400 | `UNSUPPORTED_CHAIN` | Known-but-unimplemented or unknown chain |
| 400 | `INVALID_REQUEST` | Missing/invalid `case_id`, bad `max_hops`, unknown field, non-object body, bad format |
| 404 | `CASE_NOT_FOUND` | No stored analysis for the case |
| 404 | `NOT_FOUND` | Unknown route |
| 429 | `PROVIDER_RATE_LIMIT` | Upstream rate limit |
| 502 | `PROVIDER_UNAVAILABLE` | Upstream failure |
| 503 | `PROVIDER_NOT_CONFIGURED` | Provider selected without credentials |
| 504 | `PROVIDER_TIMEOUT` | Upstream timeout |
| 500 | `INTERNAL_ERROR` | Unexpected server error |

**Empty wallet history is not an error.** It returns `200` with `attribution_found: false`,
`attribution_reason` starting `NO_DATA`, and an `EMPTY_WALLET_HISTORY` warning.

## Guarantees

- No response ever asserts ownership (`ownership_claim: false`, `result_type: INVESTIGATIVE_LEAD`).
- Every result carries evidence and provenance.
- Synthetic data is always labelled via `provider.data_origin` and per-provenance `data_origin`.
- Attribution and risk values are scores, never probabilities.
- The same wallet always yields the same result (deterministic).
