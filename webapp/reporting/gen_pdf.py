#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
gen_pdf_report.py — evaluation report PDF renderer (compact, target ≤10 pages)

Structure (one-to-one with the web page; coverage matrix / structured report / loop
optimization removed):
  Report header (no longer a full page of its own)
  1  Overall conclusion         LLM conclusion + key features + KPI strip
  2  Error distribution         top error types table + side-by-side side / phase tables
  3  Definitions and reliability  definitions note + one-line quality strip
  4  Error analysis by dimension  4.1 Model / 4.2 Harness / 4.3 Task scenario
  5  Cross-dimensional comparison  LLM comparison text + three-dimension summary table
  6  Conclusion and recommendations  conclusion + action table + limitations
  Appendix                      representative failure cases (compact table)

Page control:
  Four DENSITY levels (font size + number of items + text truncation length), from loose
  to tight. Each level is rendered, the PDF page count is measured, and the ladder stops
  as soon as the count is ≤ max_pages. If even the tightest level is over the limit, it is
  kept and a warning is printed.

Every number and every word comes from analysis_core (the same stats / draft as the web
page); this file only lays out.
"""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from string import Template

import webapp.reporting.analysis_core as core
from webapp.reporting.analysis_core import DIM_ORDER, side_color

HERE = Path(__file__).resolve().parent

REPORT_META = {
    "title": "Evaluation Report: Multi-Dimensional Error Analysis of Long-Horizon Task Trajectories",
    "subtitle": "Failure attribution and capability-gap analysis based on a unified error diagnosis framework",
    "org": "Agent Evaluation & Diagnosis",
    # "confidential": "Internal · do not distribute",
}

MAX_PAGES = 10          # page limit
CMP_MIN_HITS = 10

FONT_HEAD = '"Inter","Helvetica Neue","Segoe UI",Arial,sans-serif'
FONT_BODY = '"Source Serif 4","Georgia","Times New Roman",serif'

# ---------------------------------------------------------------------------
# Density levels: from loose to tight; step down until the page count fits
#   base/tb/lh  : body pt / table pt / line height
#   top_types   : rows in the error type table
#   dim_groups  : objects shown per dimension (the rest fold into one summary row)
#   cases       : appendix case rows
#   sum/grp/sug/ins/hl/cmp : truncation length (characters) of each narrative kind
#   keep_hl/keep_ins/keep_cases : whether key features / cross-object differences / appendix are kept
# ---------------------------------------------------------------------------
DENSITY = [
    {"name": "L0 Standard", "base": 9.6, "tb": 8.0, "lh": 1.58, "m_top": "15mm",
     "top_types": 14, "dim_groups": 8, "cases": 6,
     "sum": 1100, "grp": 620, "sug": 360, "ins": 480, "hl": 450, "cmp": 700,
     "keep_hl": True, "keep_ins": True, "keep_cases": True, "case_reason": 450},
    {"name": "L1 Compact", "base": 9.2, "tb": 7.6, "lh": 1.50, "m_top": "14mm",
     "top_types": 12, "dim_groups": 6, "cases": 5,
     "sum": 900, "grp": 500, "sug": 290, "ins": 380, "hl": 380, "cmp": 580,
     "keep_hl": True, "keep_ins": True, "keep_cases": True, "case_reason": 360},
    {"name": "L2 Dense", "base": 8.8, "tb": 7.2, "lh": 1.44, "m_top": "13mm",
     "top_types": 10, "dim_groups": 5, "cases": 4,
     "sum": 750, "grp": 420, "sug": 240, "ins": 0, "hl": 310, "cmp": 480,
     "keep_hl": True, "keep_ins": False, "keep_cases": True, "case_reason": 290},
    {"name": "L3 Ultra", "base": 8.4, "tb": 6.9, "lh": 1.38, "m_top": "12mm",
     "top_types": 8, "dim_groups": 4, "cases": 3,
     "sum": 600, "grp": 340, "sug": 0, "ins": 0, "hl": 0, "cmp": 400,
     "keep_hl": False, "keep_ins": False, "keep_cases": True, "case_reason": 230},
]


# =============================================================================
# Small helpers
# =============================================================================

def e(x) -> str:
    return html.escape(str(x), quote=True)


def num(v) -> str:
    return f"{v:,}" if isinstance(v, int) else (f"{v:g}" if isinstance(v, float) else str(v))


def clip(s, n: int) -> str:
    """Truncate to n characters, preferring sentence / clause boundaries; n<=0 drops the text."""
    s = (s or "").strip()
    if n <= 0:
        return ""
    if len(s) <= n:
        return s
    cut = s[:n]
    for ch in (". ", "; ", "! ", "? "):
        p = cut.rfind(ch)
        if p >= n * 0.6:
            return cut[:p + 1].rstrip()
    p = cut.rfind(", ")
    if p >= n * 0.75:
        return cut[:p] + " …"
    return cut.rsplit(" ", 1)[0].rstrip(" ,;:-") + " …"


def table(headers, rows, aligns=None, caption=None, cls="tb") -> str:
    al = aligns or ["left"] + ["center"] * (len(headers) - 1)
    th = "".join(f'<th style="text-align:{al[i]}">{e(h)}</th>' for i, h in enumerate(headers))
    tr = ""
    for r in rows:
        tds = []
        for i, c in enumerate(r):
            a = al[i] if i < len(al) else "center"
            cell = c if isinstance(c, str) and c.startswith("<") else e(c)
            tds.append(f'<td style="text-align:{a}">{cell}</td>')
        tr += "<tr>" + "".join(tds) + "</tr>"
    cap = f'<p class="tb-cap">{e(caption)}</p>' if caption else ""
    return f'{cap}<table class="{cls}"><thead><tr>{th}</tr></thead><tbody>{tr}</tbody></table>'


def bar(pct, color="#2b5fe3") -> str:
    w = max(0.0, min(100.0, float(pct)))
    return (f'<span class="mb"><i style="width:{w:.1f}%;background:{color}"></i></span>'
            f'<span class="mbv">{w:.1f}%</span>')


def tag(text, color) -> str:
    return f'<span class="tag" style="background:{color}">{e(text)}</span>'


# =============================================================================
# Styles (Template, to avoid the .format brace-escaping nightmare)
# =============================================================================

PDF_CSS = Template("""
@page{size:A4;margin:$m_top 14mm 12mm 14mm;
  @bottom-center{content:counter(page);font-family:$fbody;font-size:7.5pt;color:#8a8a8a}}
*{box-sizing:border-box}
body{font-family:$fbody;font-size:${base}pt;line-height:$lh;color:#1a1a1a;margin:0}
h1,h2,h3,.hd,.tb th,.hl-t,.kpi b,.grp b{font-family:$fhead}
p{margin:0 0 4pt;text-align:justify}
.ind{text-indent:1.6em}

/* Report header */
.hd{border:.8pt solid #c9d4e8;border-top:2.4pt solid #2b5fe3;border-radius:2pt;
  padding:7pt 10pt 6pt;margin-bottom:8pt}
.hd .bd{font-size:${xs}pt;letter-spacing:.24em;color:#2b5fe3;margin-bottom:2pt}
.hd h1{font-size:${h1}pt;margin:0 0 2pt;letter-spacing:.5px}
.hd .sb{font-size:${sm}pt;color:#555;margin-bottom:4pt}
.hd .mt{font-size:${xs}pt;color:#666;border-top:.5pt dashed #d6ddea;padding-top:4pt}
.hd .mt b{color:#333;font-weight:400}
.hd .cf{float:right;color:#b08;font-size:${xs}pt}

h2{font-size:${h2}pt;margin:9pt 0 4pt;padding-bottom:2pt;border-bottom:1.1pt solid #2b5fe3;
  page-break-after:avoid}
h3{font-size:${h3}pt;margin:7pt 0 3pt;page-break-after:avoid;color:#12305e}
section{page-break-inside:auto}

/* Tables */
table.tb{width:100%;border-collapse:collapse;font-size:${tb}pt;margin:2pt 0 6pt}
.tb th{background:#eef2f9;border:.5pt solid #b9c4d6;padding:2.6pt 4pt;font-weight:700;font-size:${tbh}pt}
.tb td{border:.5pt solid #d2dae6;padding:2.4pt 4pt}
.tb tbody tr:nth-child(even) td{background:#fafbfd}
.tb tr{page-break-inside:avoid}
.tb-cap{font-family:$fhead;font-size:${tbh}pt;font-weight:700;text-align:left;color:#12305e;
  margin:5pt 0 1pt}
.note{font-size:${xs}pt;color:#7b7b7b;margin:-3pt 0 6pt}
.mb{display:inline-block;width:14mm;height:4.6px;background:#edf1f7;border-radius:2px;
  overflow:hidden;vertical-align:middle;margin-right:2pt}
.mb i{display:block;height:100%}
.mbv{font-size:${xs}pt}
.tag{display:inline-block;padding:0 3pt;border-radius:2pt;font-size:${xs}pt;color:#fff}
.duo{display:flex;gap:5mm}
.duo>div{flex:1;min-width:0}

/* KPI strip */
.kpis{display:flex;flex-wrap:wrap;gap:2.2mm;margin:4pt 0 6pt}
.kpi{flex:1 1 17%;border:.5pt solid #d5dde9;border-left:2pt solid #2b5fe3;border-radius:2pt;
  padding:2.5pt 5pt;page-break-inside:avoid}
.kpi span{display:block;font-size:${xs}pt;color:#6b7280}
.kpi b{font-size:${kpi}pt}
.kpi b small{font-size:${xs}pt;font-weight:400;color:#6b7280;margin-left:1pt}
.strip{background:#f6f8fc;border:.5pt solid #dde4f0;border-radius:2pt;padding:4pt 7pt;
  font-size:${sm}pt;color:#33445f;margin:3pt 0 6pt;page-break-inside:avoid}
.strip b{color:#12305e}

/* Narrative */
.hl{margin:3pt 0 4pt;padding-left:7pt;border-left:2pt solid #2b5fe3;page-break-inside:avoid}
.hl-t{font-weight:700;font-size:${sm}pt;margin-bottom:0}
.hl p{font-size:${sm}pt;margin:0}
.grp{border-bottom:.5pt dotted #d8dfea;padding:3.5pt 0;page-break-inside:avoid}
.grp:last-child{border-bottom:0}
.grp b{font-size:${sm}pt}
.grp .gm{font-size:${xs}pt;color:#6b7280;margin-left:3pt}
.grp p{margin:1.5pt 0 0;font-size:${sm}pt}
.grp .sg{color:#a66a00}
.grp .sg b{color:#a66a00;font-size:${sm}pt}
.ins{background:#f2faf8;border-left:2pt solid #12a594;padding:3.5pt 7pt;margin:3pt 0 6pt;
  font-size:${sm}pt;page-break-inside:avoid}
ul.lim{font-size:${sm}pt;color:#444;margin:2pt 0 0;padding-left:14pt}
ul.lim li{margin-bottom:1pt}
.fn{font-size:${xs}pt;color:#8a8a8a;border-top:.5pt solid #dcdcdc;margin-top:8pt;padding-top:3pt}
""")


# =============================================================================
# Rendering
# =============================================================================

def _kpi_strip(stats) -> str:
    ov, q = stats["overview"], stats["quality"]
    items = [("Trajectories", ov["records"], ""), ("Failed traj.", ov["bad_records"], ""),
             ("Failure rate", ov["bad_rate"], "%"), ("Hit records", ov["total_hits"], ""),
             ("Types hit", ov["error_types"], ""), ("Hits / failed traj.", ov["hits_per_bad_rec"], ""),
             ("Avg. confidence", q["avg_conf"], ""), ("Evidence coverage", q["evidence_rate"], "%")]
    return '<div class="kpis">' + "".join(
        f'<div class="kpi"><span>{e(k)}</span><b>{num(v)}<small>{e(u)}</small></b></div>'
        for k, v, u in items) + '</div>'


def _dim_table(dim, D, caption) -> str:
    src = dim.get("all_groups") or dim["groups"]
    lim = len(src) if (dim.get("selection") or {}).get("full_table") else D["dim_groups"]
    shown, rest = src[:lim], src[lim:]
    rows = [[g["name"], num(g["traj"]), num(g["bad_traj"]), bar(g["rate"]), num(g["hits"]),
             g["per_traj"], f'{g["avg_conf"]:.2f}', clip(g["top_type"], 40),
             tag(g["top_side"], side_color(g["top_side"])), clip(g["top_phase"], 36)]
            for g in shown]
    if rest:
        rows.append([f'Other {len(rest)} (total)', num(sum(g["traj"] for g in rest)),
                     num(sum(g["bad_traj"] for g in rest)), "—",
                     num(sum(g["hits"] for g in rest)), "—", "—", "—", "—", "—"])
    return table([dim["label"], "Traj.", "Failed", "Fail rate", "Hits",
                  "Avg.", "Conf.", "Top error type", "Primary", "Top phase"], rows,
                 aligns=["left", "right", "right", "left", "right", "right",
                         "right", "left", "center", "left"], caption=caption)


def _share_table(dim, D, caption) -> str:
    src = dim.get("all_groups") or dim["groups"]
    lim = len(src) if (dim.get("selection") or {}).get("full_table") else D["dim_groups"]
    m = dim["matrix"]
    if not m["cols"]:
        return '<p class="note">No errors identified for this dimension</p>'
    key = dim["key"]
    label = dim["label"]
    k = max(3, min(len(m["cols"]), D["top_types"] // 2))        # A4 width is limited; columns shrink with density
    gmap = {g["name"]: g for g in src}

    rows = []
    for r in m["rows"][:lim]:
        cells = r["cells"][:k]
        sname, sshare = core.self_side_share(key, gmap[r["name"]])
        other = max(0.0, round(100 - sum(c["share"] for c in cells), 1)) if r["hits"] else 0
        rows.append([r["name"], num(r["hits"])]
                    + [(f'{c["share"]}%' + ("▲" if c["lift"] >= 1.5 else "▼" if c["lift"] <= 0.67 else ""))
                       if c["count"] else "—" for c in cells]
                    + [f"{other}%", f"{sshare}%" if core.SELF_SIDE.get(key) else f"{sname} {sshare}%"])
    rest = len(m["rows"]) - len(rows)
    if rest > 0:
        rows.append([f"Other {rest}", num(sum(r["hits"] for r in m["rows"][D["dim_groups"]:]))]
                    + ["…"] * (k + 2))
    rows.append(["Overall", num(m["total_hits"])] + [f"{v}%" for v in m["overall"][:k]]
                + [f'{max(0.0, round(100 - sum(m["overall"][:k]), 1))}%', "—"])

    headers = [label, "Identified errors"] + [clip(c, 24) for c in m["cols"][:k]] + ["Other", core.self_side_label(key)]
    aligns = ["left", "right"] + ["center"] * (k + 2)
    # Drop the 2nd column ("Identified errors") and the last column (own-side attribution).
    cut = lambda xs: [xs[0]] + list(xs[2:-1])
    headers, aligns, rows = cut(headers), cut(aligns), [cut(r) for r in rows]
    legend = ('<p class="note">Cell = hits of that error type / all identified errors for the object '
              '(each row sums to 100%); ▲ / ▼ marks a share above / below the "Overall" row '
              '(lift ≥ 1.5 / ≤ 0.67); see Part 3 for definitions.</p>')
    return table(headers, rows, aligns=aligns, caption=caption) + legend


def _dim_section(stats, draft, key, idx, tb_no, D) -> str:
    dim = stats["dimensions"][key]
    na = draft["dimension_analysis"][key]
    nmap = {g.get("name"): g for g in na.get("groups", [])}
    share = dim.get("mode") == "share"

    blocks = []
    for g in dim["groups"][:D["dim_groups"]]:
        meta = (f'<span class="gm">Identified errors {num(g["hits"])} · Top type {e(clip(g["top_type"], 36))}'
                f' ({g["types"][0]["share"] if g["types"] else 0}%) · Conf. {g["avg_conf"]:.2f}</span>'
                if share else
                f'<span class="gm">Traj. {num(g["traj"])} · Failed {num(g["bad_traj"])} ({g["rate"]}%)'
                f' · Hits {num(g["hits"])} · Conf. {g["avg_conf"]:.2f}</span>')
        nd = nmap.get(g["name"], {})
        txt = clip(nd.get("text", ""), D["grp"])
        sug = clip(nd.get("suggestion", ""), D["sug"])
        blocks.append(
            f'<div class="grp"><b>{e(g["name"])}</b>'
            f'{meta}'
            + (f'<p>{e(txt)}</p>' if txt else "")
            + (f'<p class="sg"><b>Recommendation:</b> {e(sug)}</p>' if sug else "")
            + '</div>')
    ins = clip(na.get("insight", ""), D["ins"]) if D["keep_ins"] else ""
    oth = (dim.get("selection") or {}).get("others")
    sel_note = (f'<p class="note">{dim["selection"]["total"]} objects in total, {len(dim["groups"])} '
                f'representatives shown; the other {oth["objects"]} ({num(oth["traj"])} trajectories) are '
                f'included in the global statistics but not listed individually.</p>') if oth else ""
    if share:
        tbl = _share_table(dim, D, f"Table {tb_no}. {dim['title']} error composition (share of all identified errors for the object)")
    else:
        tbl = _dim_table(dim, D, f"Table {tb_no}. {dim['title']} group statistics")
    return (f'<h3>4.{idx + 1} {e(dim["title"])}</h3>'
            f'<p class="ind">{e(clip(na.get("overview", ""), D["grp"] + 200))}</p>{sel_note}'
            f'{tbl}'
            f'{"".join(blocks)}'
            + (f'<div class="ins"><b>Key differences:</b> {e(ins)}</div>' if ins else ""))


def render_html(stats: dict, draft: dict, meta: dict | None = None, D: dict | None = None) -> str:
    meta = {**REPORT_META, **(meta or {})}
    D = D or DENSITY[1]
    ov, q = stats["overview"], stats["quality"]
    base = D["base"]
    css = PDF_CSS.substitute(
        fhead=FONT_HEAD, fbody=FONT_BODY, m_top=D["m_top"],
        base=base, lh=D["lh"], tb=D["tb"], tbh=round(D["tb"] - 0.3, 1),
        sm=round(base - 0.6, 1), xs=round(base - 1.4, 1),
        h1=round(base + 7.5, 1), h2=round(base + 2.4, 1), h3=round(base + 0.8, 1),
        kpi=round(base + 2.6, 1))

    # ---------------- Report header ----------------
    head = (f'<div class="hd"><div class="cf">{e(meta.get("confidential", ""))}</div>'
            f'<div class="bd">EVALUATION REPORT</div>'
            f'<h1>{e(meta["title"])}</h1><div class="sb">{e(meta["subtitle"])}</div>'
            f'<div class="mt">Report date <b>{e(stats["generated_at"])}</b> · '
            f'Trajectories analyzed <b>{num(ov["records"])} / {num(ov["tasks"])} tasks</b> · '
            f'Coverage <b>{len(ov["models"])} models · {len(ov["harnesses"])} harnesses · '
            f'{len(ov["scenarios"])} scenarios · {len(ov["benchmarks"])} benchmarks</b> · '
            f'Error types <b>{num(ov["error_types"])} hit / {num(ov["checked_types"])} checked</b> · '
            f'Prepared by <b>{e(meta["org"])}</b></div></div>')

    # ---------------- 1 Overall conclusion ----------------
    hl = ""
    if D["keep_hl"]:
        hl = "".join(f'<div class="hl"><div class="hl-t">{i + 1}. {e(h.get("title", ""))}</div>'
                     f'<p>{e(clip(h.get("text", ""), D["hl"]))}</p></div>'
                     for i, h in enumerate(draft["overall"].get("highlights", [])[:3]))
    part1 = (f'<section><h2>1. Overall Conclusion</h2>'
             f'<p class="ind">{e(clip(draft["overall"].get("summary", ""), D["sum"]))}</p>'
             f'{hl}{_kpi_strip(stats)}</section>')

    # ---------------- 2 Error distribution ----------------
    t_rows = [[i + 1, clip(r["name"], 48), tag(r["side"], side_color(r["side"])),
               clip(r["phase"], 40), num(r["hit"]), bar(r["share"]), f'{r["avg_conf"]:.2f}']
              for i, r in enumerate(stats["types"][:D["top_types"]])]
    more = len(stats["types"]) - len(t_rows)
    type_tb = table(["#", "Error type", "Side", "Phase", "Hits", "Share", "Conf."], t_rows,
                    aligns=["center", "left", "center", "left", "right", "left", "right"],
                    caption=f'Table 1. Error types by hit count (descending, top {len(t_rows)}'
                            + (f', {more} more not listed' if more > 0 else "") + ')')
    side_tb = table(["Attribution side", "Hits", "Share", "Types"],
                    [[r["name"], num(r["hit"]), bar(r["share"], side_color(r["name"])), r["types"]]
                     for r in stats["sides"]],
                    aligns=["left", "right", "left", "center"], caption="Table 2. Attribution by side")
    phase_tb = table(["Execution phase", "Hits", "Share", "Types"],
                     [[clip(r["name"], 44), num(r["hit"]), bar(r["share"]), r["types"]]
                      for r in stats["phases"]],
                     aligns=["left", "right", "left", "center"], caption="Table 3. Distribution by execution phase")
    part2 = (f'<section><h2>2. Error Distribution</h2>{type_tb}'
             f'<p class="note">Share = hits of the type / all hit records; one trajectory can hit several '
             f'error types, so shares sum to 100% and are not the same as the failure rate.</p>'
             f'<div class="duo"><div>{side_tb}</div><div>{phase_tb}</div></div></section>')

    # ---------------- 3 Definitions and reliability ----------------
    scope = clip(draft.get("scope_note", ""), D["sum"] - 60)

    def rep(k):
        return ", ".join(g["name"] for g in stats["dimensions"][k]["groups"]) or "-"

    cover_line = (f'The sample covers {len(ov["models"])} models, {len(ov["harnesses"])} harnesses, '
                  f'{len(ov["scenarios"])} scenarios and {len(ov["benchmarks"])} benchmarks; '
                  f'the representative models are {e(rep("model"))}, and the representative harnesses '
                  f'are {e(rep("harness"))}.')
    share_dims = [stats["dimensions"][k]["title"] for k in DIM_ORDER
                  if stats["dimensions"][k].get("mode") == "share"]
    lift_line = (f'<p class="note"><b>Error composition and lift:</b> For {e(", ".join(share_dims))}, '
                 f'the sampled benchmarks and trajectory counts differ across objects, so failure rates are '
                 f'not comparable and only error composition is compared. Share = hits of an error type in '
                 f'the object / all identified errors of that object; lift = the object\'s share / the '
                 f'overall sample\'s share. lift > 1 means the error type is relatively more frequent in '
                 f'that object; ▲ marks ≥ 1.5, ▼ marks ≤ 0.67. Lift is volatile for objects with few '
                 f'samples and is indicative only.</p>') if share_dims else ""
    part3 = (f'<section><h2>3. Data Definitions and Result Reliability</h2>'
             f'<p class="ind">{e(scope)}</p><p class="note">{cover_line}</p>{lift_line}'
             f'<div class="strip">Checks <b>{num(q["checks_total"])}</b> · '
             f'Hits <b>{num(q["hit_total"])}</b> · '
             f'With step evidence <b>{num(q["with_step_evidence"])} ({q["evidence_rate"]}%)</b> · '
             f'Missing evidence <b>{num(q["missing_evidence"])}</b> · '
             f'High confidence (≥0.8) <b>{num(q["high_conf"])} ({q["high_conf_rate"]}%)</b> · '
             f'Avg. confidence <b>{q["avg_conf"]:.2f}</b> · '
             f'Analyzer errors <b>{num(q["analyzer_errors"])}</b> (excluded from statistics)</div></section>')

    # ---------------- 4 By dimension ----------------
    dims = "".join(_dim_section(stats, draft, k, i, 4 + i, D) for i, k in enumerate(DIM_ORDER))
    part4 = f'<section><h2>4. Error Analysis by Dimension</h2>{dims}</section>'

    # ---------------- 5 Cross-dimensional comparison ----------------
    type_phase = {t["name"]: t["phase"] for t in stats["types"]}
    cmp_rows = []
    for k in DIM_ORDER:
        d = stats["dimensions"][k]
        gs = d["groups"]
        if d.get("mode") == "share":
            rs = [r for r in d["matrix"]["rows"] if r.get("tvd") is not None]
            rs = [r for r in rs if r["hits"] >= CMP_MIN_HITS] or rs
            hi = max(rs, key=lambda r: r["tvd"]) if rs else None
            lo = min(rs, key=lambda r: r["tvd"]) if len(rs) > 1 else None
            cmp_rows.append([
                d["title"], num(len(gs)),
                (f'{hi["name"]} (deviation {hi["tvd"]}%; {clip(hi["over"]["name"], 30)} '
                 f'+{hi["over"]["pp"]}pp)') if hi else "-",
                (f'{lo["name"]} (deviation {lo["tvd"]}%)') if lo else "— (only 1 object)",
                clip(hi["over"]["name"], 44) if hi and hi["over"]["name"] else "-",
                clip(type_phase.get(hi["over"]["name"], "-"), 36) if hi else "-"])
            continue
        hi = max(gs, key=lambda g: (g["rate"], g["hits"])) if gs else None
        lo = min(gs, key=lambda g: (g["rate"], g["hits"])) if gs else None
        cmp_rows.append([d["title"], num(len(gs)),
                         f'{hi["name"]} ({hi["rate"]}%)' if hi else "-",
                         f'{lo["name"]} ({lo["rate"]}%)' if lo else "-",
                         clip(hi["top_type"], 44) if hi else "-",
                         clip(hi["top_phase"], 36) if hi else "-"])
    cmp_tb = table(["Dimension", "Objects", "Most different from overall", "Closest to overall",
                    "Most over-represented type", "Phase of that type"],
                   cmp_rows, aligns=["left", "center", "left", "left", "left", "left"],
                   caption="Table 7. Three-dimension summary") + (
        '<p class="note">Deviation = ½·Σ|object share − overall share| per error type (0% identical, '
        '100% no overlap); pp is the percentage-point excess over the overall share; objects with fewer than '
        f'{CMP_MIN_HITS} identified errors are not ranked. This measures differences in error composition, '
        'not performance.</p>')
    comp = "".join(f'<h3>5.{i + 1} {e(c.get("title", ""))}</h3>'
                   f'<p class="ind">{e(clip(c.get("text", ""), D["cmp"]))}</p>'
                   for i, c in enumerate(draft.get("comparison", [])[:3]))
    part5 = f'<section><h2>5. Cross-Dimensional Comparison</h2>{comp}{cmp_tb}</section>'

    # ---------------- 6 Conclusion and recommendations ----------------
    acts = table(["#", "Action", "Focus", "Owner", "Priority"],
                 [[i + 1, a.get("item", "-"), clip(a.get("focus", "-"), 140),
                   a.get("owner", "-"), a.get("priority", "-")]
                  for i, a in enumerate(draft["conclusion"].get("actions", [])[:5])],
                 aligns=["center", "left", "left", "center", "center"], caption="Table 8. Recommended next steps")
    lims = "".join(f"<li>{e(clip(x, 220))}</li>" for x in draft.get("limitations", [])[:3])
    part6 = (f'<section><h2>6. Conclusion and Recommendations</h2>'
             f'<p class="ind">{e(clip(draft["conclusion"].get("text", ""), D["sum"]))}</p>'
             f'{acts}<h3>Methodology and data limitations</h3><ul class="lim">{lims}</ul></section>')

    # ---------------- Appendix ----------------
    appx = ""
    if D["keep_cases"] and stats["cases"]:
        rows = [[clip(c["id"], 40), clip(c["error_type"], 40),
                 f'{tag(c["primary"], side_color(c["primary"]))} / {e(clip(c["phase"], 36))}',
                 f'{c["conf"]:.2f}', len(c["hit_types"]),
                 clip(c["reason"] or "(no attribution provided)", D["case_reason"])]
                for c in stats["cases"][:D["cases"]]]
        appx = (f'<section><h2>Appendix. Representative Failure Cases</h2>'
                + table(["Case", "Primary error type", "Side / phase", "Conf.", "Hits",
                         "Evidence-based attribution (excerpt)"],
                        rows, aligns=["left", "left", "left", "right", "center", "left"],
                        caption=f'Table 9. Representative failure cases (ranked by number of types hit and '
                                f'confidence; {len(stats["cases"])} in total, {len(rows)} listed)')
                + '</section>')

    src = (draft.get("_meta") or {}).get("source", "-")
    foot = (f'<div class="fn">Figures in this report are computed automatically by the trajectory analysis '
            f'pipeline (same source and definitions as the interactive diagnosis page); narrative source: '
            f'{e(src)}, human-reviewed; automatic attribution does not replace human judgment. The full list '
            f'of error types, step-level evidence and all case tracebacks are available on the interactive '
            f'diagnosis page. Generated: {e(stats["generated_at"])} · Layout density: {e(D["name"])}.</div>')

    return (f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
            f'<title>{e(meta["title"])}</title><style>{css}</style></head><body>'
            f'{head}{part1}{part2}{part3}{part4}{part5}{part6}{appx}{foot}</body></html>')


# =============================================================================
# HTML → PDF + measured page count
# =============================================================================

def pdf_page_count(path: str) -> int | None:
    """Prefer pypdf, fall back to a byte-level regex; return None if both fail (skip page control)."""
    try:
        try:
            from pypdf import PdfReader
        except ImportError:
            from PyPDF2 import PdfReader  # type: ignore
        return len(PdfReader(path).pages)
    except Exception:
        pass
    try:
        with open(path, "rb") as f:
            data = f.read()
        n = len(re.findall(rb"/Type\s*/Page(?![s/\w])", data))
        return n or None
    except Exception:
        return None


def html_to_pdf(html_text: str, pdf_path: str, engine: str = "auto") -> str | None:
    order = [engine] if engine != "auto" else ["playwright", "weasyprint", "chrome", "wkhtmltopdf"]
    for eng in order:
        try:
            if eng == "weasyprint":
                from weasyprint import HTML as WHTML
                WHTML(string=html_text, base_url=os.getcwd()).write_pdf(pdf_path)
            elif eng == "playwright":
                from playwright.sync_api import sync_playwright
                with sync_playwright() as p:
                    b = p.chromium.launch()
                    pg = b.new_page()
                    pg.set_content(html_text, wait_until="networkidle")
                    pg.pdf(path=pdf_path, format="A4", print_background=True,
                           margin={"top": "14mm", "bottom": "12mm", "left": "14mm", "right": "14mm"},
                           display_header_footer=True, header_template="<div></div>",
                           footer_template='<div style="width:100%;text-align:center;font-size:8px;'
                                           'color:#888;"><span class="pageNumber"></span></div>')
                    b.close()
            elif eng in ("chrome", "wkhtmltopdf"):
                with tempfile.NamedTemporaryFile("w", suffix=".html", delete=False, encoding="utf-8") as f:
                    f.write(html_text)
                    tmp = f.name
                if eng == "chrome":
                    exe = next((x for x in ("google-chrome", "chromium", "chromium-browser",
                                            "microsoft-edge", "msedge") if shutil.which(x)), None)
                    if not exe:
                        raise FileNotFoundError("chrome/chromium/edge not found")
                    subprocess.run([exe, "--headless=new", "--disable-gpu", "--no-sandbox",
                                    "--no-pdf-header-footer",
                                    f"--print-to-pdf={os.path.abspath(pdf_path)}", f"file://{tmp}"],
                                   check=True, capture_output=True, timeout=180)
                else:
                    if not shutil.which("wkhtmltopdf"):
                        raise FileNotFoundError("wkhtmltopdf not found")
                    subprocess.run(["wkhtmltopdf", "--encoding", "utf-8", "--page-size", "A4",
                                    "--margin-top", "14mm", "--margin-bottom", "12mm",
                                    tmp, pdf_path], check=True, capture_output=True, timeout=180)
                os.unlink(tmp)
            else:
                continue
            print(f"[ok] PDF engine: {eng}")
            return eng
        except Exception as ex:
            print(f"[warn] engine {eng} unavailable: {str(ex)[:160]}")
    return None


def export(stats: dict, draft: dict, pdf_out: str, *, engine="auto", title=None, org=None,
           keep_html=False, max_pages: int = MAX_PAGES, density: int | None = None) -> str | None:
    """Produce the PDF from the same stats+draft; step down density until the page count is ≤ max_pages."""
    meta = dict(REPORT_META)
    if title:
        meta["title"] = title
    if org:
        meta["org"] = org
    os.makedirs(os.path.dirname(os.path.abspath(pdf_out)) or ".", exist_ok=True)
    html_path = os.path.splitext(pdf_out)[0] + ".html"

    levels = [DENSITY[density]] if density is not None else DENSITY
    html_text, last_pages = "", None

    for i, D in enumerate(levels):
        html_text = render_html(stats, draft, meta, D)

        if engine == "none":
            with open(html_path, "w", encoding="utf-8") as f:
                f.write(html_text)
            print(f'[ok] report HTML ({D["name"]}): {html_path}')
            print("[ok] PDF conversion skipped (--engine none); page count cannot be measured")
            return None

        if not html_to_pdf(html_text, pdf_out, engine):
            with open(html_path, "w", encoding="utf-8") as f:
                f.write(html_text)
            print("[err] no usable PDF engine found; the report HTML has been kept. Install one of:\n"
                  "      pip install playwright && playwright install chromium   (recommended)\n"
                  "      pip install weasyprint\n"
                  f"      or open {html_path} in a browser and use Ctrl+P to save as PDF")
            return None

        pages = pdf_page_count(pdf_out)
        last_pages = pages
        if pages is None:
            print(f'[warn] cannot read the page count (pip install pypdf is recommended); output at {D["name"]}')
            break
        print(f'[ok] layout density {D["name"]} → {pages} pages (limit {max_pages})')
        if pages <= max_pages:
            break
        if i == len(levels) - 1:
            print(f"[warn] still {pages} pages at the tightest density; "
                  f"pass fewer --data inputs, or lower analysis_core.MAX_CASES / TOP_TYPES")
        else:
            print("[info] over the limit, stepping down to a tighter density…")

    if keep_html:
        with open(html_path, "w", encoding="utf-8") as f:
            f.write(html_text)
        print(f"[ok] report HTML: {html_path}")
    print(f'[ok] PDF generated: {os.path.abspath(pdf_out)}'
          + (f' ({last_pages} pages)' if last_pages else ""))
    return os.path.abspath(pdf_out)


# =============================================================================
# CLI
# =============================================================================

def main() -> None:
    ap = argparse.ArgumentParser(description="Generate the agent error analysis evaluation report PDF (compact, ≤10 pages by default)")
    ap.add_argument("-d", "--data", nargs="+", required=True, help="analysis result directories or JSON files (one or more)")
    ap.add_argument("-o", "--out", default="report_eval.pdf", help="output PDF path")
    ap.add_argument("--keep-html", action="store_true")
    ap.add_argument("--engine", default="auto",
                    choices=["auto", "playwright", "weasyprint", "chrome", "wkhtmltopdf", "none"])
    ap.add_argument("--title", help="override the report title")
    ap.add_argument("--max-pages", type=int, default=MAX_PAGES, help="page limit (default 10)")
    ap.add_argument("--density", type=int, choices=range(len(DENSITY)),
                    help="lock the layout density level (0 loosest / 3 tightest), no automatic step-down")
    ap.add_argument("--count-mode", choices=["badcase", "issue"], default=core.COUNT_MODE)
    ap.add_argument("--dump-stats", help="export the statistics JSON")
    ap.add_argument("--dump-prompt", help="export the prompt and exit")
    ap.add_argument("--no-llm", action="store_true", help="do not call the API; use template text")
    ap.add_argument("--draft", help="draft cache path (default: <output dir>/report_draft.json)")
    ap.add_argument("--from-draft", help="render from an existing draft; do not call the API")
    ap.add_argument("--refresh-llm", action="store_true", help="ignore the cache and regenerate")
    ap.add_argument("--base-url", default=core.DEFAULT_LLM["base_url"])
    ap.add_argument("--api-key", default=core.DEFAULT_LLM["api_key"])
    ap.add_argument("--model", default=core.DEFAULT_LLM["model"])
    ap.add_argument("--no-json-mode", action="store_true")
    args = ap.parse_args()

    core.COUNT_MODE = args.count_mode
    out_dir = os.path.dirname(os.path.abspath(args.out)) or "."
    cache = args.draft or os.path.join(out_dir, core.DEFAULT_DRAFT_NAME)

    stats = core.build_stats(core.read_records(args.data, base=HERE))
    print(f'[ok] stats done: {stats["overview"]["records"]} trajectories / '
          f'{stats["overview"]["total_hits"]} hits / {stats["overview"]["error_types"]} error types')

    if args.dump_stats:
        with open(args.dump_stats, "w", encoding="utf-8") as f:
            json.dump(stats, f, ensure_ascii=False, indent=2)
        print(f"[ok] stats exported: {args.dump_stats}")
    if args.dump_prompt:
        with open(args.dump_prompt, "w", encoding="utf-8") as f:
            f.write("\n\n===== SEPARATOR =====\n\n".join(m["content"] for m in core.build_messages(stats)))
        print(f"[ok] prompt exported: {args.dump_prompt}")
        return

    draft = core.build_draft(stats, use_llm=not args.no_llm, from_draft=args.from_draft,
                             cache_path=cache, force=args.refresh_llm,
                             llm_cfg={"model": args.model, "base_url": args.base_url,
                                      "api_key": args.api_key, "json_mode": not args.no_json_mode})
    export(stats, draft, args.out, engine=args.engine, title=args.title,
           keep_html=args.keep_html, max_pages=args.max_pages, density=args.density)


if __name__ == "__main__":
    main()