# ChainTrace AI — Providers

Live machine-readable status: `GET /api/v1/providers`

Legend for **Implementation**:

| Value | Meaning |
|---|---|
| `implemented` | Code is written and exercised by tests; works when configured |
| `implemented_not_verified` | Code is written but **never validated against a live account** |
| `adapter_skeleton` | Interface only; returns `NOT_SUPPORTED` / `NOT_CONFIGURED` |

Nothing below is invented. Where a capability or schema could not be verified, it is marked
**Not verified**; where credentials are absent, **Not configured**.

---

## Capability matrix

| Provider | Type | Implementation | Configured | Transactions | Entity intel | Risk intel | Fund flows | Chains | Auth | Docs |
|---|---|---|---|---|---|---|---|---|---|---|
| **Mock** | synthetic | `implemented` | ✅ always (no key) | ✅ | ✗ by design | ✗ | ✗ (ChainTrace traces) | ethereum | none | internal dataset |
| **Alchemy** | blockchain data | `implemented` | ✗ needs key | ✅ | ✗ | ✗ | ✗ | ethereum | API key in URL | [docs](https://docs.alchemy.com/reference/alchemy-getassettransfers) |
| **Bitquery** | blockchain data | `implemented_not_verified` | ✗ needs key | ✅ | ✗ | ✗ | ✗ | ethereum | `X-API-KEY` / Bearer | [docs](https://docs.bitquery.io/) |
| **GoldRush** (Covalent) | blockchain data | `adapter_skeleton` | ✗ | ✗ | ✗ | ✗ | ✗ | ethereum | API key | [docs](https://goldrush.dev/docs/) |
| **TRM Labs** | intelligence | `adapter_skeleton` | ✗ commercial contract | ✗ | Not verified | Not verified | ✗ | ethereum | API key | vendor (contract) |
| **Arkham** | intelligence | `adapter_skeleton` | ✗ | ✗ | Not verified | ✗ | ✗ | ethereum | API key | vendor |
| **Elliptic** | intelligence | `adapter_skeleton` | ✗ commercial contract | ✗ | Not verified | Not verified | ✗ | ethereum | API key | vendor (contract) |
| **Chainalysis** | intelligence | `adapter_skeleton` | ✗ commercial contract | ✗ | Not verified | Not verified | ✗ | ethereum | API key | vendor (contract) |

`trace_flow` is `NOT_SUPPORTED` on every adapter by design: ChainTrace AI performs its own BFS
fund-flow tracing over normalized transactions rather than depending on a vendor's path API.

---

## The interface

```python
class IntelligenceProvider:
    name: str
    kind: str                    # blockchain_data | intelligence
    data_origin: str             # LIVE_PROVIDER | DEMO_SYNTHETIC
    requires_api_key: bool
    supported_chains: tuple

    async def get_transactions(self, wallet, chain) -> ProviderResult
    async def get_transfers(self, wallet, chain)    -> ProviderResult
    async def get_entity(self, address, chain)      -> ProviderResult
    async def trace_flow(self, wallet, chain, max_hops=3) -> ProviderResult
    async def get_risk(self, address, chain)        -> ProviderResult
```

`ProviderResult.state` ∈ `OK` · `NO_DATA` · `NOT_SUPPORTED` · `NOT_CONFIGURED` · `ERROR`.
Capabilities are auto-detected by checking which methods a subclass actually overrides, so the
status endpoint cannot drift from reality.

## Selection and fallback

```ini
PROVIDER=mock                  # blockchain data source
INTELLIGENCE_PROVIDER=none     # optional entity/risk enrichment
```

1. `get_data_provider()` returns the configured provider, or **MockProvider** if its key is missing.
2. If a live provider returns any non-OK state at request time, `transaction_service` retries with
   MockProvider and appends a warning such as:
   `Provider 'alchemy' returned ERROR: … Falling back to MockProvider (SYNTHETIC data).`
3. The response always exposes `provider.name`, `provider.data_origin` and
   `provider.is_synthetic`, so a fallback is never hidden.

## Caching

Key: `provider:chain:wallet:querytype`. Stored in SQLite `provider_cache` with
`CACHE_TTL_SECONDS` (default 3600). Logs `CACHE HIT` / `CACHE MISS`. API keys are never part of a
cache key, never logged and never stored. Disable with `CACHE_ENABLED=false`.

---

## Provider notes

### Mock — `providers/mock.py`
Mandatory. Two modes: five curated demo cases matched by wallet address, and a deterministic
pseudo-random scenario derived from any other address (same address ⇒ same result). ~12% of
arbitrary addresses deliberately yield **no history**, so the empty-history path is demonstrable.
It deliberately does **not** implement `get_entity` — labels come from the local registry, so the
demo never pretends to own a commercial intelligence database. Every record is `DEMO_SYNTHETIC`.

### Alchemy — `providers/alchemy.py`
`POST https://eth-mainnet.g.alchemy.com/v2/<KEY>` with `alchemy_getAssetTransfers`, run twice
concurrently (`fromAddress`, `toAddress`), categories `external` + `erc20`, deduplicated and capped
at `MAX_TRANSACTIONS`.

**Limitation:** the endpoint returns no USD pricing. Rather than fabricate prices, `amount_usd` is
set to the native/token amount, `meta.usd_pricing = "UNAVAILABLE"`, and the response carries:
*"USD pricing is UNAVAILABLE from this provider; volume features use native/token amounts as
relative magnitudes only."* Also: no entity labels, no risk data, Ethereum mainnet only.

```ini
PROVIDER=alchemy
ALCHEMY_API_KEY=your_key_here
```

### Bitquery — `providers/bitquery.py`
GraphQL against `https://graphql.bitquery.io` requesting transfers where the address is sender or
receiver, with `amount(in: USD)`.

**Limitation — not verified.** Bitquery's schema (V1 vs Streaming/V2) and auth (`X-API-KEY` vs OAuth
Bearer) differ per account; both headers are sent so either credential type may work. If the query
fails the adapter returns `ERROR` with the upstream message and the app falls back to mock. Responses
include `meta.verified = "NOT_VERIFIED"` and a matching warning. Validate against your own account
before relying on it.

### GoldRush, TRM Labs, Arkham, Elliptic, Chainalysis
Skeletons. Each declares its key name, documentation pointer and `NOT_CONFIGURED` / `NOT_SUPPORTED`
behaviour. `TrmProvider.expected_normalized_shape` documents exactly the dict an implementation must
return so `normalize_entity()` can consume it. The commercial vendors' endpoints and schemas are only
available under contract, so none are guessed.

---

## Adding a provider

1. Create `backend/app/providers/<name>.py` subclassing `IntelligenceProvider`; override only what
   the vendor genuinely supports.
2. Shape the payload to the keys `normalize_transaction()` / `normalize_entity()` accept (aliases
   such as `from`/`sender`, `hash`, `asset`, `block_timestamp` are handled).
3. Register it in `providers/registry.py` (`PROVIDER_CLASSES` + `IMPLEMENTATION_STATUS`).
4. Add the key to `.env.example` and `Settings.API_KEYS`.
5. Set `PROVIDER=<name>` and verify `GET /api/v1/providers`.

No engine, service, schema or frontend change is required — that is the point of the abstraction.

## What we do not claim

We did not build a Chainalysis/TRM/Elliptic-scale intelligence database. External providers supply
raw blockchain data and, where licensed, labels. ChainTrace AI's contribution is the normalization,
graph construction, fund-flow tracing, VASP candidate discovery, explainable attribution scoring,
risk scoring, evidence generation, reporting and SAHYOG integration layer.
