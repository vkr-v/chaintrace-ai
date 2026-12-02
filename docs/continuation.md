# ChainTrace AI — Continuation Guide

This file exists because the specification requires `docs/continuation.md`.
**The authoritative handover document is [`../CONTINUE.md`](../CONTINUE.md)** — read that first.
This page adds practical guidance for extending the codebase without breaking it.

---

## Reading order for a new contributor

1. `README.md` — what the project is, how to run it, honest limitations
2. `CONTINUE.md` — current state, decisions, next step, continuation prompt
3. `docs/architecture.md` — layers, pipeline, graph model
4. `docs/providers.md` — provider abstraction and honest status
5. `docs/scoring.md` — the exact scoring maths
6. `PROGRESS.md` — checklist and known issues

Then: `python3 run_tests.py` (expect **145/145 PASS**) and
`python3 backend/main.py --stdlib` (dashboard on <http://127.0.0.1:8000/>).

## Golden rules

| Rule | Why |
|---|---|
| Run the tests before and after every change | 145 tests localise breakage to one layer |
| Never let provider JSON reach an engine | Normalize at the boundary; the whole abstraction depends on it |
| Never fabricate data | Use `NOT_SUPPORTED` / `NOT_CONFIGURED` / `NO_DATA` / `UNAVAILABLE` / `DEMO_SYNTHETIC` |
| Never claim ownership | `ownership_claim: false`, `result_type: INVESTIGATIVE_LEAD`, disclaimer on every response |
| Keep determinism | Same input ⇒ same output; tests assert exact demo numbers |
| Add no dependency without a concrete need | The stdlib run path is a hard requirement |
| Put endpoint logic in `app/api/router.py` only | Servers are thin wrappers; two of them must stay in sync |
| Weights and limits belong in config | Never hard-code a threshold in an engine |

## Where to make common changes

| Task | File(s) | Also update |
|---|---|---|
| Add a provider | `providers/<name>.py`, `providers/registry.py` | `.env.example`, `Settings.API_KEYS`, `docs/providers.md` |
| Add a chain | `utils/validators.py`, provider `supported_chains`, `core/constants.py` | README, tests |
| Change scoring | `.env` weights (preferred) or `engines/scoring_engine.py` | `docs/scoring.md`, `tests/test_scoring.py` |
| Add a risk signal | `engines/risk_engine.py` (+ weight in config) | `docs/scoring.md`, tests |
| Add a VASP | `backend/app/data/vasp_registry.json` | keep `comprehensive: false`; record honest `source` |
| Add a demo case | `backend/app/data/demo_cases.json` | `docs/demo.md`, `tests/context.py` DEMO_WALLETS |
| Add an endpoint | `app/api/router.py` (+ `dispatch`) | `api/routes/*.py` for FastAPI, `docs/api-spec.md`, tests |
| Change the report | `services/report_service.py` | tests in `test_api.py::TestReports` |
| Change the dashboard | `frontend/index.html`, `app.js`, `styles.css` | no build step; hard-refresh the browser |

## Adding a provider — worked checklist

```python
# backend/app/providers/example.py
from ..core.constants import DATA_LIVE
from .base import IntelligenceProvider, ProviderResult

class ExampleProvider(IntelligenceProvider):
    name = "example"
    kind = "blockchain_data"          # or "intelligence"
    data_origin = DATA_LIVE
    requires_api_key = True
    api_key_name = "EXAMPLE_API_KEY"
    supported_chains = ("ethereum",)
    documentation = "https://…"

    async def get_transactions(self, wallet, chain) -> ProviderResult:
        if not self.is_configured():
            return ProviderResult.not_configured(self.name, "Set EXAMPLE_API_KEY in .env.")
        if not self.supports_chain(chain):
            return ProviderResult.not_supported(self.name, f"chain:{chain}")
        # blocking HTTP must run off the event loop:
        #   raw = await asyncio.to_thread(self._fetch, wallet)
        # shape each record with the keys normalize_transaction() accepts:
        #   from_address/to_address (or from/to/sender/receiver), tx_hash/hash,
        #   token/asset/symbol, amount/value, amount_usd, timestamp/block_timestamp,
        #   block_number/blockNum
        shaped = []
        if not shaped:
            return ProviderResult.no_data(self.name, "example_api")
        return ProviderResult.ok_result(shaped, self.name, "example_api", DATA_LIVE,
                                        record_count=len(shaped))
```

Then:

1. `providers/registry.py` → add to `PROVIDER_CLASSES` **and** `IMPLEMENTATION_STATUS`
   (use `implemented_not_verified` until you have tested it against a real account).
2. `core/config.py` → add the key to `Settings.API_KEYS`.
3. `.env.example` → document the variable.
4. `docs/providers.md` → add a row with honest capability values.
5. Verify: `curl -s localhost:8000/api/v1/providers`.

No engine, service, schema or frontend change should be necessary. If one is, the abstraction has
been violated — fix that instead.

## Adding the optional authentication (next step in `CONTINUE.md` §16)

1. `core/config.py`: `API_AUTH_TOKEN = _env("API_AUTH_TOKEN", "")`.
2. `app/api/router.py`: in `dispatch`, if `settings.API_AUTH_TOKEN` is set and the path starts with
   `/api/v1/`, require a matching `Authorization: Bearer …` header; raise a new
   `UnauthorizedError(status_code=401, code="UNAUTHORIZED")`. Leave `/health` and static assets open.
3. Pass the request headers into `dispatch` from both `backend/main.py` and the FastAPI wrapper.
4. `schemas/responses.py`: set `SAHYOG_CONTRACT["authentication"]["enforced"]` from the config.
5. `.env.example` + README §12 + `docs/api-spec.md`: document it.
6. Tests: 401 without a token, 200 with the correct token, and 200 everywhere when the token is unset.

## Cost / time discipline

The build ran under a tight time and credit budget. If you continue under similar constraints:

- Read only the file you are changing plus its test file.
- Prefer editing over rewriting; never regenerate a whole file for a small change.
- Run one suite (`python3 run_tests.py scoring`) during iteration, all suites before finishing.
- Do not re-derive architecture from scratch — it is documented here and in `docs/architecture.md`.
- Update `PROGRESS.md` and `CONTINUE.md` **before** stopping work, even mid-task.

## If something is broken

| Symptom | Check |
|---|---|
| Server will not start | Python ≥ 3.9? Port already in use? Try `--port 8081` |
| `NOT_CONFIGURED` warnings | Expected without API keys; the app falls back to mock |
| Every score is 0 | Is the VASP registry loading? `curl localhost:8000/api/v1/vasps` |
| Frontend shows "API unreachable" | Backend not running, or a different origin/port |
| Tests fail after an edit | `python3 run_tests.py -v` and read the first failure only |
| Stale results | `curl -X POST localhost:8000/api/v1/cache/clear` or delete `data/chaintrace.db` |

## Definition of a good contribution

Runs with zero dependencies · adds or updates tests · keeps all 145 existing tests green · makes no
claim the data cannot support · marks unavailable capabilities explicitly · updates the relevant doc ·
updates `PROGRESS.md` and `CONTINUE.md`.
