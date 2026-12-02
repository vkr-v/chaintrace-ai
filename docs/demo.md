# ChainTrace AI — Demo Guide

Team CIPHER NOVA · SIH26182

Everything here runs in **demo mode** with **no API keys**, so the demonstration cannot fail because
of a third-party outage or rate limit.

---

## 1. Start (30 seconds)

```bash
cd chaintrace-ai
python3 backend/main.py --stdlib
```

Open **<http://127.0.0.1:8000/>**

The top bar should show:

```
API ok   |   Provider mock · DEMO / SYNTHETIC   |   Chain Ethereum
VASP registry 6 (not comprehensive)   |   Analyses stored N   |   v0.9.0-prototype
```

Requirements: Python 3.9+. Nothing to install.

---

## 2. The five demo cases

Click a chip under the intake form to load a case, then press **Trace & Attribute**.

| Case | Scenario | What to point at |
|---|---|---|
| **CASE-001** | Strong direct Binance deposits | Binance **91.6 STRONG**, path distance **1**, `direct`. Alternatives (Coinbase 25.0, Kraken 23.9) are shown, not hidden. Risk LOW — attribution and risk are independent. |
| **CASE-002** | Multiple VASP exposure | Coinbase **82.0** wins on a *direct* deposit even though Binance moved **more money** at 2 hops (50.5). This is "nearest", not "biggest". |
| **CASE-003** | Ambiguous | Binance 42.4 · Coinbase 42.1 · Kraken 41.0 — reason line says **AMBIGUOUS**. The platform refuses to pretend one answer is clear. |
| **CASE-004** | High-risk layering | Risk **83.6 CRITICAL**. Mixer, sanctions, high-risk service and rapid-movement signals all fire. The strongest association is an *unlicensed P2P desk* (direct), with Binance second at greater distance. |
| **CASE-005** | No useful attribution | `attribution_found: false`, no VASP named, ranking table empty, reason `NO_VASP_MATCH`. **The system does not invent an answer.** |

Any other valid Ethereum address also works: the MockProvider generates a deterministic scenario
from the address itself (~12% of addresses deliberately have no history, demonstrating the
empty-history path).

---

## 3. Suggested 4-minute script

**0:00 — Framing (20 s)**
> "An investigator has one wallet address and no identity. Funds usually end up at a VASP that
> performs KYC. ChainTrace AI determines which VASP the wallet is most closely connected to, and
> proves it with evidence, so a lawful SAHYOG request can be sent to the right VASP."

Point at the purple bar: **Association ≠ Ownership.**

**0:20 — CASE-001 (70 s)**
Click CASE-001 → **Trace & Attribute**.
> "Binance, 91.6 out of 100, STRONG, path distance 1 — a direct deposit relationship."

Scroll to the fund-flow graph: the traced path is highlighted in green, edges are labelled with
interaction counts and value.
Scroll to Evidence:
> "Five evidence items: the path, the address label with its source confidence, the aggregated
> activity, the actual supporting transaction hashes, and the score breakdown. Nothing is a black box."

Point at the ranking table:
> "Alternatives are always shown. One wallet can touch several VASPs."

**1:30 — CASE-002 (40 s)**
> "Binance moved more value here, but Coinbase wins because the relationship is *direct*. 'Nearest'
> means relationship proximity, not volume and not geography."

**2:10 — CASE-004 (50 s)**
> "Risk is scored separately from attribution. Here: 83.6 CRITICAL, driven by mixer exposure,
> sanctions exposure and rapid movement."

Point at the Risk Signals table:
> "Every signal shows its value, its weight and whether it was even measurable. Unmeasurable
> signals are marked UNAVAILABLE and excluded — we never fabricate a signal to inflate a score."

**3:00 — CASE-005 (30 s)**
> "No VASP-associated address is reachable, so we report exactly that. A system that always produces
> an answer is worse than useless to an investigator."

**3:30 — Report + architecture (30 s)**
Click **Open HTML Report**.
> "One click produces a court-workflow-ready report: case, wallet, findings, fund flow, ranking,
> risk signals, evidence, full source provenance with timestamps, and the disclaimer. Print to PDF."

Close the report, then:
> "The whole platform is provider-agnostic. `PROVIDER=mock` today, `PROVIDER=alchemy` for live
> Ethereum data — one line in `.env`, zero code changes, same engine, same response. Everything you
> saw is synthetic and labelled as such."

---

## 4. API demo (terminal)

```bash
# health
curl -s localhost:8000/health | python3 -m json.tool | head -20

# main SAHYOG endpoint
curl -s -X POST localhost:8000/api/v1/investigations/analyze \
  -H 'Content-Type: application/json' \
  -d '{"case_id":"CASE-001","wallet":"0xa1000000000000000000000000000000000000c1","chain":"ethereum"}' \
  | python3 -c "import json,sys; d=json.load(sys.stdin); print({k:d[k] for k in ('nearest_vasp','attribution_score','attribution_strength','risk_score','risk_level','path_distance','ownership_claim','result_type')})"

# the "no attribution" case
curl -s -X POST localhost:8000/api/v1/investigations/analyze \
  -H 'Content-Type: application/json' \
  -d '{"case_id":"CASE-005","wallet":"0xa5000000000000000000000000000000000000c5"}' \
  | python3 -c "import json,sys; d=json.load(sys.stdin); print(d['attribution_found'], d['nearest_vasp'], '|', d['attribution_reason'])"

# honest provider status
curl -s localhost:8000/api/v1/providers | python3 -m json.tool | head -30

# scoring model actually in force
curl -s localhost:8000/api/v1/scoring | python3 -m json.tool | head -25

# error handling
curl -s -X POST localhost:8000/api/v1/investigations/analyze \
  -H 'Content-Type: application/json' -d '{"case_id":"CASE-X","wallet":"0x123"}'
curl -s -X POST localhost:8000/api/v1/investigations/analyze \
  -H 'Content-Type: application/json' \
  -d '{"case_id":"CASE-X","wallet":"0xa1000000000000000000000000000000000000c1","chain":"bitcoin"}'

# HTML report in the browser
xdg-open http://localhost:8000/api/v1/reports/CASE-001/html
```

---

## 5. Tests

```bash
python3 run_tests.py
```

Expected tail:

```
Ran 145 tests in ~3s
OK
  RESULT: PASS
```

Suites: `validation` (20) · `engines` (32) · `scoring` (35) · `api` (48) · `http` (10).
The `http` suite boots the real server on an ephemeral port and exercises it over sockets.

---

## 6. Live-provider demo (only if you have a key)

```bash
cp .env.example .env
# edit .env:
#   PROVIDER=alchemy
#   ALCHEMY_API_KEY=your_key
python3 backend/main.py --stdlib
```

The provider pill turns green (**LIVE**), and `provider.data_origin` becomes `LIVE_PROVIDER` in every
response. Note honestly during the demo:

- Real wallets will usually score low, because our **synthetic** registry contains no real VASP
  addresses. That is a registry limitation, not an engine limitation.
- Alchemy supplies no USD pricing, so a warning appears explaining that volume features use
  native/token magnitudes.

If the key is missing or the call fails, the platform falls back to MockProvider and says so in
`warnings[]` — the demo keeps working.

---

## 7. Anticipated judge questions

**"Are you claiming to identify the owner?"**
No. Every response carries `ownership_claim: false` and `result_type: INVESTIGATIVE_LEAD`. The output
justifies a lawful VASP information request; the VASP performs the identification.

**"Is 91 a probability?"**
No. It is a score from a transparent weighted sum whose features and contributions are returned in
the API. We deliberately avoid probability language because the model is not calibrated.

**"Is this data real?"**
No — demo mode is synthetic and labelled `DEMO_SYNTHETIC` everywhere. Switching to a live provider is
one `.env` line.

**"What if the API vendor changes or dies?"**
Adapters are interchangeable behind one interface. `GET /api/v1/providers` shows exactly what is
implemented, unverified or skeleton. Adding a vendor touches one file.

**"Why 3 hops?"**
MVP performance and precision: evidence value decays quickly with distance. `MAX_HOPS` is
configuration, and `max_hops` can be set per request.

**"What is your actual contribution versus the vendors?"**
Vendors give raw transactions and (when licensed) labels. We built the normalization layer, graph
construction, fund-flow tracing, VASP candidate discovery, explainable attribution scoring, risk
scoring, evidence and provenance generation, reporting and the SAHYOG-compatible API.

---

## 8. Reset between runs

```bash
rm -f data/chaintrace.db data/chaintrace.db-wal data/chaintrace.db-shm
rm -f reports/generated/*.json reports/generated/*.html
```

Or clear only the provider cache while running:

```bash
curl -s -X POST localhost:8000/api/v1/cache/clear
```
