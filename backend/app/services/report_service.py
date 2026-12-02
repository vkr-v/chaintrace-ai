"""Report Service - JSON and self-contained HTML investigation reports.

HTML is generated with escaped values only (no template engine dependency).
PDF is intentionally out of scope; the HTML report is print-to-PDF friendly.
"""

from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..core.config import REPORTS_DIR, settings
from ..utils.formatting import format_usd, short_address, utc_now_iso
from ..utils.pdf import FONT_MONO, PDFBuilder


class ReportService:
    def __init__(self, output_dir: Optional[Path] = None) -> None:
        self.output_dir = output_dir or REPORTS_DIR
        self.output_dir.mkdir(parents=True, exist_ok=True)

    # ---------------------------------------------------------------- JSON ---
    def build_json(self, response: Dict[str, Any]) -> Dict[str, Any]:
        attribution_detail = response.get("attribution_detail") or {}
        return {
            "report_type": "CHAINTRACE_INVESTIGATION_REPORT",
            "report_version": "1.0",
            "generated_at": utc_now_iso(),
            "platform": {
                "name": settings.APP_NAME,
                "team": settings.TEAM_NAME,
                "problem_statement": settings.PROBLEM_STATEMENT,
                "version": settings.VERSION,
            },
            "case": {
                "case_id": response.get("case_id"),
                "wallet": response.get("wallet"),
                "chain": response.get("chain"),
                "analysis_id": response.get("analysis_id"),
                "requested_at": response.get("requested_at"),
                "completed_at": response.get("completed_at"),
            },
            "data_source": response.get("provider"),
            "findings": {
                "nearest_vasp": response.get("nearest_vasp"),
                "attribution_score": response.get("attribution_score"),
                "attribution_strength": response.get("attribution_strength"),
                "attribution_found": response.get("attribution_found"),
                "attribution_reason": response.get("attribution_reason"),
                "association_type": response.get("association_type"),
                "path_distance": response.get("path_distance"),
                "risk_score": response.get("risk_score"),
                "risk_level": response.get("risk_level"),
            },
            "vasp_ranking": response.get("vasp_ranking", []),
            "alternatives": response.get("alternatives", []),
            "fund_flow": (attribution_detail.get("nearest_vasp") or {}).get("best_path"),
            "wallet_summary": response.get("wallet_summary", {}),
            "transaction_timeline": response.get("timeline", []),
            "evidence": response.get("evidence", []),
            "source_provenance": response.get("source_provenance", []),
            "risk_detail": response.get("risk_detail"),
            "scoring_model": response.get("scoring_model"),
            "risk_model": response.get("risk_model"),
            "narrative": response.get("narrative"),
            "warnings": response.get("warnings", []),
            "result_type": "INVESTIGATIVE_LEAD",
            "ownership_claim": False,
            "disclaimer": settings.DISCLAIMER,
            "legal_note": (
                "This report supports lawful investigative workflows (e.g. VASP information "
                "requests via SAHYOG). It does not constitute proof of ownership or criminal "
                "conduct and must be corroborated through lawful VASP disclosure."
            ),
        }

    def write_json(self, response: Dict[str, Any]) -> Path:
        report = self.build_json(response)
        filename = f"{response.get('case_id', 'CASE')}_{response.get('analysis_id', 'ANL')}.json"
        path = self.output_dir / filename
        path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        return path

    # ---------------------------------------------------------------- HTML ---
    def build_html(self, response: Dict[str, Any]) -> str:
        e = html.escape

        def esc(value: Any) -> str:
            return e(str(value if value is not None else "-"))

        provider = response.get("provider") or {}
        synthetic = bool(provider.get("is_synthetic"))
        risk_detail = response.get("risk_detail") or {}

        ranking_rows = "".join(
            f"<tr><td>{item.get('rank')}</td><td>{esc(item.get('vasp'))}</td>"
            f"<td class='num'>{esc(item.get('score'))}</td>"
            f"<td>{esc(item.get('strength'))}</td>"
            f"<td>{esc(item.get('association'))}</td>"
            f"<td class='num'>{esc(item.get('path_distance'))}</td>"
            f"<td class='num'>{esc(item.get('relevant_tx_count'))}</td>"
            f"<td class='num'>{e(format_usd(item.get('relevant_volume_usd') or 0))}</td></tr>"
            for item in response.get("vasp_ranking", [])
        ) or "<tr><td colspan='8'>No VASP candidates were identified.</td></tr>"

        evidence_rows = "".join(
            "<li><strong>[{strength}] {kind}</strong>: {description}{hashes}</li>".format(
                strength=esc(item.get("strength")),
                kind=esc(item.get("kind")),
                description=esc(item.get("description")),
                hashes=(
                    "<div class='mono small'>"
                    + ", ".join(esc(short_address(h, 12, 8)) for h in (item.get("tx_hashes") or [])[:4])
                    + "</div>"
                    if item.get("tx_hashes")
                    else ""
                ),
            )
            for item in response.get("evidence", [])
        ) or "<li>No evidence items were generated.</li>"

        provenance_rows = "".join(
            f"<tr><td>{esc(p.get('provider'))}</td><td>{esc(p.get('source'))}</td>"
            f"<td class='mono'>{esc(short_address(p.get('address') or '-', 10, 6))}</td>"
            f"<td class='mono'>{esc(short_address(p.get('tx_hash') or '-', 10, 6))}</td>"
            f"<td>{esc(p.get('observed_at'))}</td><td>{esc(p.get('retrieved_at'))}</td>"
            f"<td>{esc(p.get('reason'))}</td><td>{esc(p.get('data_origin'))}</td></tr>"
            for p in response.get("source_provenance", [])[:40]
        ) or "<tr><td colspan='8'>No provenance records.</td></tr>"

        timeline_rows = "".join(
            f"<tr><td>{esc(item.get('timestamp'))}</td>"
            f"<td class='mono'>{esc(short_address(item.get('from_address') or '', 10, 6))}</td>"
            f"<td class='mono'>{esc(short_address(item.get('to_address') or '', 10, 6))}</td>"
            f"<td>{esc(item.get('token'))}</td>"
            f"<td class='num'>{e(format_usd(item.get('amount_usd') or 0))}</td>"
            f"<td class='mono'>{esc(short_address(item.get('tx_hash') or '', 10, 6))}</td></tr>"
            for item in (response.get("timeline") or [])[:40]
        ) or "<tr><td colspan='6'>No transactions.</td></tr>"

        signal_rows = "".join(
            f"<tr><td>{esc(s.get('name'))}</td><td>{esc(s.get('status'))}</td>"
            f"<td class='num'>{esc(s.get('value'))}</td>"
            f"<td class='num'>{esc(s.get('weight'))}</td>"
            f"<td>{esc(s.get('description'))}</td></tr>"
            for s in (risk_detail.get("signals") or [])
        ) or "<tr><td colspan='5'>No risk signals evaluated.</td></tr>"

        warnings_html = (
            "<div class='warn'><strong>Warnings</strong><ul>"
            + "".join(f"<li>{esc(w)}</li>" for w in response.get("warnings", []))
            + "</ul></div>"
            if response.get("warnings")
            else ""
        )

        best_path = (
            ((response.get("attribution_detail") or {}).get("nearest_vasp") or {}).get(
                "best_path"
            )
            or {}
        )
        path_labels = best_path.get("path_labels") or []
        flow_text = " &rarr; ".join(esc(p) for p in path_labels) or "No traced fund-flow path."

        return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<title>ChainTrace AI Report - {esc(response.get('case_id'))}</title>
<style>
 :root {{ --bg:#0b0f14; --panel:#121a24; --line:#1e2a38; --txt:#e6edf3; --muted:#8b9bb0;
          --accent:#3ddc97; --warn:#ffb454; --danger:#ff5c5c; }}
 * {{ box-sizing:border-box; }}
 body {{ margin:0; padding:32px; background:var(--bg); color:var(--txt);
         font-family:"Segoe UI",Roboto,Helvetica,Arial,sans-serif; font-size:14px; }}
 h1 {{ font-size:22px; margin:0 0 4px; letter-spacing:.5px; }}
 h2 {{ font-size:15px; text-transform:uppercase; letter-spacing:1.2px;
       color:var(--accent); border-bottom:1px solid var(--line); padding-bottom:6px; margin:28px 0 12px; }}
 .sub {{ color:var(--muted); font-size:12px; }}
 .banner {{ background:#2a1e0b; border:1px solid var(--warn); color:var(--warn);
            padding:10px 14px; border-radius:6px; margin:16px 0; font-weight:600; }}
 .grid {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(190px,1fr)); gap:12px; margin:16px 0; }}
 .card {{ background:var(--panel); border:1px solid var(--line); border-radius:8px; padding:14px; }}
 .card .k {{ color:var(--muted); font-size:11px; text-transform:uppercase; letter-spacing:1px; }}
 .card .v {{ font-size:20px; font-weight:700; margin-top:6px; }}
 table {{ width:100%; border-collapse:collapse; background:var(--panel);
          border:1px solid var(--line); border-radius:6px; overflow:hidden; }}
 th,td {{ padding:8px 10px; border-bottom:1px solid var(--line); text-align:left; vertical-align:top; }}
 th {{ background:#0f1620; color:var(--muted); font-size:11px; text-transform:uppercase; letter-spacing:1px; }}
 td.num {{ text-align:right; }}
 .mono {{ font-family:"JetBrains Mono",Consolas,monospace; font-size:12px; }}
 .small {{ font-size:11px; color:var(--muted); }}
 ul {{ padding-left:20px; }}
 li {{ margin-bottom:8px; }}
 .flow {{ background:var(--panel); border:1px solid var(--line); padding:14px;
          border-radius:6px; font-family:Consolas,monospace; }}
 .warn {{ background:#2a1e0b; border:1px solid var(--warn); padding:12px; border-radius:6px; margin:12px 0; }}
 .footer {{ margin-top:32px; padding-top:14px; border-top:1px solid var(--line);
            color:var(--muted); font-size:11px; }}
 .disc {{ background:#1a1020; border:1px solid #6f3d8f; padding:12px; border-radius:6px; margin:16px 0; }}
 @media print {{ body {{ background:#fff; color:#000; }} .card,table,.flow {{ background:#fff; }} }}
</style>
</head>
<body>
<h1>ChainTrace AI &mdash; Investigation Report</h1>
<div class="sub">Team {esc(settings.TEAM_NAME)} &middot; {esc(settings.PROBLEM_STATEMENT)}
 &middot; Platform v{esc(settings.VERSION)} &middot; Generated {esc(utc_now_iso())}</div>

{"<div class='banner'>DEMO / SYNTHETIC DATA &mdash; generated by MockProvider. This report does NOT describe real blockchain activity.</div>" if synthetic else "<div class='banner'>LIVE PROVIDER DATA &mdash; retrieved from " + esc(provider.get('name')) + ".</div>"}

<h2>Case Information</h2>
<div class="grid">
  <div class="card"><div class="k">Case ID</div><div class="v">{esc(response.get('case_id'))}</div></div>
  <div class="card"><div class="k">Network</div><div class="v">{esc(response.get('chain'))}</div></div>
  <div class="card"><div class="k">Analysis ID</div><div class="v mono" style="font-size:13px">{esc(response.get('analysis_id'))}</div></div>
  <div class="card"><div class="k">Data Provider</div><div class="v" style="font-size:15px">{esc(provider.get('name'))}<div class="small">{esc(provider.get('data_origin'))}</div></div></div>
</div>
<div class="card"><div class="k">Suspect Wallet</div><div class="v mono" style="font-size:15px">{esc(response.get('wallet'))}</div></div>

<h2>Findings</h2>
<div class="grid">
  <div class="card"><div class="k">Strongest VASP Association</div><div class="v">{esc(response.get('nearest_vasp') or 'NONE')}</div></div>
  <div class="card"><div class="k">Attribution Score</div><div class="v">{esc(response.get('attribution_score'))} / 100<div class="small">{esc(response.get('attribution_strength'))}</div></div></div>
  <div class="card"><div class="k">Risk Score</div><div class="v">{esc(response.get('risk_score'))} / 100<div class="small">{esc(response.get('risk_level'))}</div></div></div>
  <div class="card"><div class="k">Path Distance</div><div class="v">{esc(response.get('path_distance'))}<div class="small">{esc(response.get('association_type'))}</div></div></div>
</div>
<p class="small">{esc(response.get('attribution_reason'))}</p>

<h2>Fund Flow</h2>
<div class="flow">{flow_text}</div>

<h2>VASP Ranking</h2>
<table>
<tr><th>#</th><th>VASP</th><th>Score</th><th>Strength</th><th>Association</th><th>Hops</th><th>Interactions</th><th>Relevant Volume</th></tr>
{ranking_rows}
</table>

<h2>Risk Signals</h2>
<table>
<tr><th>Signal</th><th>Status</th><th>Value</th><th>Weight</th><th>Description</th></tr>
{signal_rows}
</table>
<p class="small">{esc(risk_detail.get('note'))}</p>

<h2>Evidence</h2>
<ul>{evidence_rows}</ul>

<h2>Source Provenance</h2>
<table>
<tr><th>Provider</th><th>Source</th><th>Address</th><th>Transaction</th><th>Observed</th><th>Retrieved</th><th>Reason</th><th>Origin</th></tr>
{provenance_rows}
</table>

<h2>Transaction Timeline (first 40)</h2>
<table>
<tr><th>Timestamp</th><th>From</th><th>To</th><th>Token</th><th>Value</th><th>Tx Hash</th></tr>
{timeline_rows}
</table>

<h2>Investigator Summary</h2>
<p>{esc(response.get('narrative'))}</p>
{warnings_html}

<div class="disc"><strong>Association &ne; Ownership.</strong> {esc(settings.DISCLAIMER)}</div>

<div class="footer">
ChainTrace AI is a provider-agnostic blockchain investigation and VASP attribution platform.
Results are investigative leads intended to support lawful information requests to VASPs.
Attribution and risk scores are deterministic prototype scores, not calibrated probabilities.
</div>
</body>
</html>
"""

    # ----------------------------------------------------------------- PDF ---
    def build_pdf(self, response: Dict[str, Any]) -> bytes:
        """Render the investigation report as a PDF (stdlib only, no deps).

        Same verified analysis data as the JSON/HTML reports. Factual
        machine-derived findings only; data-origin labelling is preserved so a
        synthetic demo can never be mistaken for live evidence.
        """
        provider = response.get("provider") or {}
        synthetic = bool(provider.get("is_synthetic"))
        risk_detail = response.get("risk_detail") or {}
        case_id = str(response.get("case_id") or "CASE")

        pdf = PDFBuilder(
            title=f"ChainTrace AI Investigation Report - {case_id}",
            author=f"{settings.APP_NAME} ({settings.TEAM_NAME})",
            subject=f"VASP attribution report for {response.get('wallet')}",
        )
        pdf.set_footer(
            f"{settings.APP_NAME} v{settings.VERSION} | Team {settings.TEAM_NAME} | "
            f"{settings.PROBLEM_STATEMENT} | Association != Ownership"
        )

        pdf.title_block(
            "ChainTrace AI - Investigation Report",
            f"Team {settings.TEAM_NAME} | {settings.PROBLEM_STATEMENT} | "
            f"Platform v{settings.VERSION} | Generated {utc_now_iso()}",
        )

        if synthetic:
            pdf.banner(
                "DEMO / SYNTHETIC DATA - generated by MockProvider. This report "
                "does NOT describe real blockchain activity.",
                "warn",
            )
        else:
            pdf.banner(
                f"LIVE PROVIDER DATA - retrieved from {provider.get('name')} "
                f"({provider.get('data_origin')}).",
                "info",
            )

        # ----- case -----
        pdf.heading("Case Information")
        pdf.key_values([
            ("Case ID", response.get("case_id")),
            ("Suspect wallet", response.get("wallet")),
            ("Network", response.get("chain")),
            ("Analysis ID", response.get("analysis_id")),
            ("Requested at", response.get("requested_at")),
            ("Completed at", response.get("completed_at")),
            ("Data provider", f"{provider.get('name')} ({provider.get('data_origin')})"),
        ])

        # ----- findings -----
        pdf.heading("Findings")
        pdf.key_values([
            ("Strongest VASP association", response.get("nearest_vasp") or "NONE FOUND"),
            ("Attribution score",
             f"{response.get('attribution_score')} / 100  ({response.get('attribution_strength')})"),
            ("Risk score",
             f"{response.get('risk_score')} / 100  ({response.get('risk_level')})"),
            ("Path distance", response.get("path_distance")),
            ("Association type", response.get("association_type")),
            ("Result type", response.get("result_type")),
            ("Ownership claimed", "No"),
        ])
        if response.get("attribution_reason"):
            pdf.text(str(response["attribution_reason"]), size=8.5,
                     colour=(0.35, 0.35, 0.35))

        # ----- tracing depth (Phase 1) -----
        depth = response.get("tracing_depth") or {}
        if depth:
            pdf.heading("Tracing Depth")
            pdf.key_values([
                ("Requested max hops", depth.get("requested_max_hops")),
                ("Hops reached", depth.get("reached_hop")),
                ("Addresses fetched", depth.get("addresses_fetched")),
                ("Truncated", "Yes" if depth.get("truncated") else "No"),
                ("Truncation reasons",
                 ", ".join(depth.get("truncation_reasons") or []) or "none"),
            ])

        # ----- valuation coverage (Phase 3) -----
        coverage = response.get("valuation_coverage") or {}
        if coverage:
            pdf.heading("USD Valuation Coverage")
            pdf.key_values([
                ("Status", coverage.get("status")),
                ("Priced transfers",
                 f"{coverage.get('priced')} of {coverage.get('records')}"),
                ("Unpriced transfers", coverage.get("unpriced")),
                ("Valued via current-spot proxy", coverage.get("proxy_priced")),
            ])
            if coverage.get("status") in ("PARTIAL", "UNAVAILABLE"):
                pdf.text(
                    "Transfers without a USD price contribute no USD value to volume "
                    "features. Their token amounts are preserved. USD totals below "
                    "are therefore partial.",
                    size=8.0, colour=(0.45, 0.35, 0.05),
                )

        # ----- fund flow -----
        pdf.heading("Fund Flow")
        best = (
            ((response.get("attribution_detail") or {}).get("nearest_vasp") or {}).get("best_path")
            or {}
        )
        labels = best.get("path_labels") or []
        if labels:
            pdf.text(" -> ".join(str(x) for x in labels), size=9.0, font=FONT_MONO)
            pdf.key_values([
                ("Hops", best.get("hops")),
                ("Interactions", best.get("tx_count")),
                ("Relevant volume", format_usd(best.get("total_amount_usd") or 0)),
                ("First observed", best.get("first_timestamp")),
                ("Last observed", best.get("last_timestamp")),
            ])
        else:
            pdf.text("No traced fund-flow path to a labelled VASP destination.",
                     size=9.0, colour=(0.4, 0.4, 0.4))

        # ----- ranking -----
        pdf.heading("VASP Ranking")
        ranking = response.get("vasp_ranking") or []
        if ranking:
            pdf.table(
                ["#", "VASP", "Score", "Strength", "Assoc.", "Hops", "Tx", "Volume"],
                [
                    [
                        item.get("rank"), item.get("vasp"), item.get("score"),
                        item.get("strength"), item.get("association"),
                        item.get("path_distance"), item.get("relevant_tx_count"),
                        format_usd(item.get("relevant_volume_usd") or 0),
                    ]
                    for item in ranking
                ],
                widths=[18, 96, 40, 62, 54, 30, 30, 60],
                highlight_first_row=True,
            )
        else:
            pdf.text("No VASP candidates were identified within the hop limit.",
                     size=9.0, colour=(0.4, 0.4, 0.4))

        # ----- risk signals -----
        pdf.heading("Risk Signals")
        signals = risk_detail.get("signals") or []
        if signals:
            pdf.table(
                ["Signal", "Status", "Value", "Weight"],
                [
                    [s.get("name"), s.get("status"),
                     "-" if s.get("value") is None else s.get("value"), s.get("weight")]
                    for s in signals
                ],
                widths=[190, 90, 50, 50],
            )
            if risk_detail.get("note"):
                pdf.text(str(risk_detail["note"]), size=8.0, colour=(0.4, 0.4, 0.4))

        # ----- evidence -----
        pdf.page_break()
        pdf.heading("Evidence")
        evidence = response.get("evidence") or []
        if evidence:
            for item in evidence:
                pdf.text(
                    f"[{item.get('strength')}] {item.get('kind')}",
                    size=8.5, font="F2", colour=(0.05, 0.35, 0.28),
                )
                pdf.text(str(item.get("description") or ""), size=8.5, indent=10)
                hashes = (item.get("tx_hashes") or [])[:3]
                if hashes:
                    pdf.text(", ".join(hashes), size=7.0, font=FONT_MONO,
                             colour=(0.45, 0.45, 0.45), indent=10)
                pdf.space(3)
        else:
            pdf.text("No evidence items were generated.", size=9.0,
                     colour=(0.4, 0.4, 0.4))

        # ----- provenance -----
        pdf.heading("Source Provenance")
        provenance = (response.get("source_provenance") or [])[:25]
        if provenance:
            pdf.table(
                ["Provider", "Source", "Address / Tx", "Reason", "Origin"],
                [
                    [
                        p.get("provider"), p.get("source"),
                        short_address(p.get("address") or p.get("tx_hash") or "-", 10, 6),
                        p.get("reason"), p.get("data_origin"),
                    ]
                    for p in provenance
                ],
                widths=[58, 96, 84, 150, 74],
                size=7.4,
            )
            if len(response.get("source_provenance") or []) > 25:
                pdf.text(
                    f"Showing 25 of {len(response['source_provenance'])} provenance "
                    "records; the JSON report contains the full set.",
                    size=7.5, colour=(0.45, 0.45, 0.45),
                )

        # ----- timeline -----
        timeline = (response.get("timeline") or [])[:30]
        if timeline:
            pdf.heading("Transaction Timeline (first 30)")
            pdf.table(
                ["Timestamp", "From", "To", "Token", "Value"],
                [
                    [
                        item.get("timestamp"),
                        short_address(item.get("from_address") or "", 8, 5),
                        short_address(item.get("to_address") or "", 8, 5),
                        item.get("token"),
                        "unpriced" if item.get("amount_usd") is None
                        else format_usd(item.get("amount_usd")),
                    ]
                    for item in timeline
                ],
                widths=[112, 88, 88, 52, 66],
                size=7.4,
            )

        # ----- summary + warnings -----
        pdf.heading("Investigator Summary")
        pdf.text(str(response.get("narrative") or ""), size=8.8)

        warnings = response.get("warnings") or []
        if warnings:
            pdf.heading("Warnings")
            pdf.bullets([str(w) for w in warnings])

        pdf.space(4)
        pdf.banner(
            "Association != Ownership. " + settings.DISCLAIMER,
            "note",
        )
        pdf.text(
            "This report supports lawful investigative workflows (e.g. VASP "
            "information requests via SAHYOG). It does not constitute proof of "
            "ownership or criminal conduct and must be corroborated through lawful "
            "VASP disclosure. Attribution and risk values are deterministic "
            "prototype scores, not calibrated probabilities.",
            size=7.5, colour=(0.4, 0.4, 0.4),
        )
        return pdf.build()

    def write_pdf(self, response: Dict[str, Any]) -> Path:
        filename = f"{response.get('case_id', 'CASE')}_{response.get('analysis_id', 'ANL')}.pdf"
        path = self.output_dir / filename
        path.write_bytes(self.build_pdf(response))
        return path

    def write_html(self, response: Dict[str, Any]) -> Path:
        filename = f"{response.get('case_id', 'CASE')}_{response.get('analysis_id', 'ANL')}.html"
        path = self.output_dir / filename
        path.write_text(self.build_html(response), encoding="utf-8")
        return path

    # ---------------------------------------------------------------- text ---
    def build_text(self, response: Dict[str, Any]) -> str:
        lines: List[str] = []
        add = lines.append
        add("=" * 72)
        add("CHAINTRACE AI - INVESTIGATION REPORT")
        add(f"Team {settings.TEAM_NAME} | {settings.PROBLEM_STATEMENT}")
        add("=" * 72)
        add(f"Case ID          : {response.get('case_id')}")
        add(f"Wallet           : {response.get('wallet')}")
        add(f"Chain            : {response.get('chain')}")
        add(f"Analysis ID      : {response.get('analysis_id')}")
        provider = response.get("provider") or {}
        add(f"Provider         : {provider.get('name')} ({provider.get('data_origin')})")
        add("-" * 72)
        add(f"Strongest VASP   : {response.get('nearest_vasp') or 'NONE'}")
        add(
            f"Attribution      : {response.get('attribution_score')}/100 "
            f"({response.get('attribution_strength')})"
        )
        add(f"Risk             : {response.get('risk_score')}/100 ({response.get('risk_level')})")
        add(f"Path distance    : {response.get('path_distance')} ({response.get('association_type')})")
        add("-" * 72)
        add("VASP RANKING")
        for item in response.get("vasp_ranking", []):
            add(f"  {item.get('rank')}. {item.get('vasp'):<24} {item.get('score'):>6}  {item.get('strength')}")
        add("-" * 72)
        add("EVIDENCE")
        for item in response.get("evidence", []):
            add(f"  [{item.get('strength')}] {item.get('description')}")
        add("-" * 72)
        add("DISCLAIMER: " + settings.DISCLAIMER)
        add("=" * 72)
        return "\n".join(lines)
