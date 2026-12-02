# ChainTrace AI — Scoring

Live model description: `GET /api/v1/scoring`

Two independent scores:

| Question | Score |
|---|---|
| *Which VASP is this wallet most strongly associated with?* | **Attribution score** |
| *How risky is the observed activity?* | **Risk score** |

Both are **deterministic weighted sums of normalized features**. No ML, no LLM, no randomness.
Same input ⇒ identical output, every time.

> These are **prototype weights**, not official SIH weights, and they are **not statistically
> calibrated**. Report `91/100`, never `91% probability`.

---

## 1. Attribution score

```
attribution_score = 0.35·directness
                  + 0.25·path_proximity
                  + 0.20·entity_strength
                  + 0.10·frequency
                  + 0.10·volume
```

Weights come from `.env` (`W_DIRECTNESS`, `W_PATH_PROXIMITY`, `W_ENTITY_STRENGTH`, `W_FREQUENCY`,
`W_VOLUME`) and are normalized internally to sum to 1.0, so the output is always 0–100 even if the
configured values do not sum to one.

### Features (each 0–100)

**`directness`** — direct deposit evidence, the single strongest signal.

| Path distance | Value |
|---|---|
| 1 hop (wallet → VASP address) | 100 |
| 2 hops | 45 |
| 3 hops | 20 |
| 4+ hops | 8 |

**`path_proximity`** — `100 / hops`, clamped to `[5, 100]`.

| hops | 1 | 2 | 3 | 4 |
|---|---|---|---|---|
| value | 100.0 | 50.0 | 33.3 | 25.0 |

**`entity_strength`** — how reliable the label on the reached address is:

```
value = min(100, source_confidence·100 + (10 if deposit_address else 0)) · proximity_decay(hops)
```
The best value across all paths to that VASP is used.

**`frequency`** — `100 · min(1, effective_tx / FREQUENCY_CAP_TX)` where
`effective_tx = Σ path.tx_count · proximity_decay(path.hops)`; cap defaults to 50.

**`volume`** — `100 · min(1, effective_volume / VOLUME_CAP_USD)` where
`effective_volume = Σ path.volume · proximity_decay(path.hops)`; cap defaults to $250,000.

### Proximity decay

```
proximity_decay(hops) = 1 / (1 + 0.5·(hops − 1))
```

| hops | 1 | 2 | 3 | 4 | 5 |
|---|---|---|---|---|---|
| factor | 1.00 | 0.67 | 0.50 | 0.40 | 0.33 |

Rationale: a Binance label five hops away is equally *reliable* as one hop away, but it is much
weaker *evidence about the subject wallet*. Applying decay to label strength, frequency and volume
stops a distant, high-volume exchange from out-scoring a direct depositing relationship — which is
precisely the "nearest VASP" requirement.

### Path metrics — weakest leg

For a traced path, `volume = min(edge volumes)` and `tx_count = min(edge tx counts)` along the path.
A chain cannot carry more value than its narrowest link.

### Strength bands and refusal

| Score | Strength |
|---|---|
| ≥ 70 | **STRONG** |
| ≥ 45 | **MODERATE** |
| ≥ 25 | **WEAK** |
| < 25 | **INSUFFICIENT** |

If the top candidate scores below `MIN_ATTRIBUTION_SCORE` (default 25), the platform reports
`attribution_found: false`, `nearest_vasp: null`, and reason `NO_STRONG_ASSOCIATION: …`.
If no labelled destination is reachable at all: `NO_VASP_MATCH: …`.
**The system never invents a VASP.**

### Ambiguity flag

If rank 1 and rank 2 are within **8 points**, `attribution_reason` appends:

> `AMBIGUOUS: the top candidates are separated by less than 8 points; treat the ranking as inconclusive.`

### Worked example — CASE-001

Wallet deposits directly to a Binance deposit address (46 interactions, $84,000) and reaches
Coinbase/Kraken only at 3 hops with small volume.

| Feature | Value | Weight | Contribution |
|---|---|---|---|
| directness | 100.0 | 0.35 | 35.00 |
| path_proximity | 100.0 | 0.25 | 25.00 |
| entity_strength | 95.0 | 0.20 | 19.00 |
| frequency | 92.0 | 0.10 | 9.20 |
| volume | 33.6 | 0.10 | 3.36 |
| **Total** | | | **≈ 91.6 → STRONG** |

Actual platform output:

```
Binance   91.6  STRONG    direct,   1 hop
Coinbase  25.0  WEAK      indirect, 3 hops
Kraken    23.9  INSUFFICIENT indirect, 3 hops
```

Every candidate response carries `features` and `weighted_contributions`, so the arithmetic above is
reproducible from the API alone. A `score_breakdown` evidence item states the same thing in prose.

---

## 2. Risk score

```
risk_score = Σ(value_i · weight_i) / Σ(weight_i)      over AVAILABLE signals only
```

| Signal | Weight | Measured from |
|---|---|---|
| `high_risk_entity` | 0.30 | Count of distinct high-risk labelled addresses in the traced neighbourhood (35 pts each, capped) |
| `sanctions_exposure` | 0.25 | Path to a `sanctioned` address: `100 − 20·(hops−1)` |
| `mixer_exposure` | 0.15 | Path to a `mixer` address: `95 − 20·(hops−1)` |
| `suspicious_pattern` | 0.15 | Fan-out (+30) · layering ≥3 hops (+25) · structuring (+30) · pass-through (+15) |
| `high_risk_service` | 0.10 | Path to an unlicensed/high-risk service: `85 − 20·(hops−1)` |
| `rapid_movement` | 0.05 | Share of inbound value forwarded within `RAPID_MOVEMENT_MINUTES` (60) |

Configurable via `R_HIGH_RISK_ENTITY`, `R_SANCTIONS`, `R_MIXER`, `R_PATTERN`,
`R_HIGH_RISK_SERVICE`, `R_RAPID_MOVEMENT`.

### Suspicious-pattern heuristics

| Heuristic | Trigger | Points |
|---|---|---|
| Fan-out | ≥ 5 distinct outbound counterparties | 30 |
| Layering | ≥ 1 labelled destination reachable only via 3+ hops | 25 |
| Structuring | ≥ 8 outbound transfers and ≥ 60% cluster within ±10% of the median | 30 |
| Pass-through | outbound ÷ inbound ≥ 0.9 | 15 |

Each triggered heuristic is listed verbatim in the evidence description.

### Bands

| Score | Level |
|---|---|
| ≥ 75 | **CRITICAL** |
| ≥ 55 | **HIGH** |
| ≥ 30 | **MEDIUM** |
| ≥ 10 | **LOW** |
| < 10 | **MINIMAL** |

### Unavailable-signal policy

A signal that cannot be measured is reported with `status: "UNAVAILABLE"`, `value: null`, and is
**excluded from the weight denominator** — never treated as zero, never fabricated.
`signal_coverage` reports the fraction of total weight that was measurable, so a 60/100 built from
40% coverage is visibly different from one built from full coverage.

Because no commercial intelligence provider is configured by default, `risk_detail.note` states:

> *"No commercial intelligence provider is configured, so sanctions and mixer detection rely on the
> local synthetic registry only."*

### Worked example — CASE-004

| Signal | Value | Weight | Contribution |
|---|---|---|---|
| high_risk_entity | 100.0 | 0.30 | 30.00 |
| sanctions_exposure | 80.0 | 0.25 | 20.00 |
| mixer_exposure | 95.0 | 0.15 | 14.25 |
| suspicious_pattern | 70.0 | 0.15 | 10.50 |
| high_risk_service | 85.0 | 0.10 | 8.50 |
| rapid_movement | 7.2 | 0.05 | 0.36 |
| **Total** | | 1.00 | **≈ 83.6 → CRITICAL** |

---

## 3. What the scores are not

- **Not probabilities.** No calibration against labelled ground truth was performed.
- **Not ownership.** A high attribution score means strong *association* with VASP-associated
  infrastructure, nothing more.
- **Not court evidence.** They are investigative leads requiring lawful VASP corroboration.
- **Not LLM output.** No language model participates in scoring. The narrative text is a
  deterministic template; an LLM may only rewrite prose, never alter a number.

## 4. Tuning

All weights, caps, bands and thresholds are configuration:

```ini
W_DIRECTNESS=0.45          # emphasise direct deposits harder
W_PATH_PROXIMITY=0.25
W_ENTITY_STRENGTH=0.20
W_FREQUENCY=0.05
W_VOLUME=0.05
FREQUENCY_CAP_TX=100
VOLUME_CAP_USD=1000000
MIN_ATTRIBUTION_SCORE=35   # be more conservative about naming a VASP
```

Restart and re-run — no code change needed. `GET /api/v1/scoring` always reflects what is actually
in force, and 35 tests in `tests/test_scoring.py` assert the invariants (direct beats indirect,
shorter beats longer, scores bounded 0–100, weights normalize, low scores refuse attribution).
