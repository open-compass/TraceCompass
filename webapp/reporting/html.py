#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
gen_report.py — project showcase page / interactive diagnosis report (HTML)

Page structure (one-to-one with the PDF report):
  Top right  Download evaluation report PDF
  01 Project overview + LLM overall conclusion / key features
  02 Metric cards + error distribution (type × attribution side × phase)
  03 Error analysis by model     (data + LLM analysis)
  04 Error analysis by harness   (data + LLM analysis)
  05 Error analysis by scenario  (data + LLM analysis, related benchmarks aggregated)
  06 Case traceback
  07 Overall conclusion and recommendations

Every number and every word comes from analysis_core (computed / generated once); this file
only renders and lays out.
"""

from __future__ import annotations

import argparse
import html
import json
import math
import os
import sys
from datetime import date
from pathlib import Path
from string import Template

from webapp.reporting import analysis_core as core
from webapp.reporting.analysis_core import DIM_ORDER, side_color, phase_color

HERE = Path(__file__).resolve().parent

# Directory naming convention: <benchmark>+<harness>+<model>/analysis_results.json
DATA_FILES = []

PAGE_META = {
    "title": "Multi-Dimensional Error Analysis of Long-Horizon Task Trajectories",
    "subtitle": "Unified error diagnosis · Multiple models / harnesses / task scenarios",
    "version": "v1.0",
    "updated": date.today().isoformat(),
    "owner": "Agent Evaluation & Diagnosis",
}

INTRO = [
    "This project builds a unified error diagnosis framework on top of agent task execution trajectories. "
    "It covers multiple models, multiple harnesses and several kinds of task scenarios, and provides diagnosis "
    "across the key stages of agent task execution. Through a unified error taxonomy and evidence-driven "
    "attribution, the framework locates the critical mistakes and the stages in which they occur, separates "
    "model, harness, environment and evaluation factors, and combines high-value sample annotation, human "
    "review and consistency checks. The result is an analysis capability that is explainable, traceable and "
    "auditable.",
    "The framework provides per-dimension diagnosis reports and visual analysis for models, harnesses and task "
    "scenarios, linking the error distribution, per-dimension weakness profiles, representative cases and "
    "step-level traceback. The page and the exported PDF report share the same statistical definitions and the "
    "same narrative draft, so that the conclusions seen online and those delivered formally are identical.",
]

DIM_SEC = {
    "model": ("03 / BY MODEL", "Error Analysis by Model",
              "Comparing capability gaps across models under the same harness and scenario"),
    "harness": ("04 / BY HARNESS", "Error Analysis by Harness",
                "Pinpointing fixable issues in the execution framework and tool chain, and their impact"),
    "scenario": ("05 / BY SCENARIO", "Error Analysis by Task Scenario",
                 "Related benchmarks are grouped into scenarios (scientific reasoning / coding & engineering / deep search …)"),
}
DIM_TOP_TYPES = core.DIM_TOP_TYPES
ED_TOP = 12

PRIORITY_CLASS = {"high": "high", "medium": "medium", "low": "low"}


# =============================================================================
# Small helpers
# =============================================================================

def e(x) -> str:
    return html.escape(str(x), quote=True)


def fmt_num(v) -> str:
    if isinstance(v, float):
        return f"{v:.2f}".rstrip("0").rstrip(".")
    if isinstance(v, int):
        return f"{v:,}"
    return str(v)


def _hex2rgb(h: str):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def mix(c1: str, c2: str, t: float) -> str:
    t = max(0.0, min(1.0, t))
    a, b = _hex2rgb(c1), _hex2rgb(c2)
    return "#%02x%02x%02x" % tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))


# =============================================================================
# Section rendering
# =============================================================================

def render_metrics(metrics) -> str:
    out = []
    for m in metrics:
        unit = f'<span class="mc-unit">{e(m.get("unit", ""))}</span>' if m.get("unit") else ""
        delta = f'<span class="mc-delta" title="{e(m.get("delta", ""))}">{e(m["delta"])}</span>' if m.get("delta") else ""
        out.append(f'<div class="metric-card"><div class="mc-label">{e(m["label"])}</div>'
                   f'<div class="mc-value">{fmt_num(m["value"])}{unit}</div>{delta}</div>')
    return "\n".join(out)


def render_export_actions(meta) -> str:
    """Top right of the page: download PDF / print."""
    pdf = meta.get("pdf_path") or ""
    cmd = meta.get("pdf_cmd") or "python gen_report.py -o report.html"
    main_btn = (f'<a class="btn btn-solid" href="{e(pdf)}" download>⬇ Download evaluation report PDF</a>' if pdf else
                '<button class="btn btn-solid" id="btn-gen">⬇ Download evaluation report PDF</button>')
    return (f'<div class="hero-actions no-print"><div class="ha-btns">{main_btn}'
            f'<button class="btn btn-ghost" id="btn-print">🖨 Print this page</button></div>'
            f'<div class="ha-cmd" id="eb-cmd"><code>{e(cmd)}</code>'
            f'<button class="btn btn-mini" id="btn-copy" data-cmd="{e(cmd)}">⧉ Copy command</button>'
            f'<span>PDF not generated yet: run the command above (add <code>--no-llm</code> for offline use) '
            f'and regenerate the page; this button will then download the PDF directly. '
            f'The PDF and this page share the same statistics and narrative.</span></div></div>')


def render_narrative(text: str, *, title="Analysis", cls="narr") -> str:
    if not text:
        return ""
    return (f'<div class="{cls}"><span class="narr-tag">AI Analysis · {e(title)}</span>'
            f'<p>{e(text)}</p></div>')


def render_highlights(items) -> str:
    return "".join(
        f'<div class="hl"><div class="hl-t">{i + 1}. {e(h.get("title", ""))}</div>'
        f'<p>{e(h.get("text", ""))}</p></div>' for i, h in enumerate(items or []))


def render_donut(items, total, cx=110, cy=110, r=76, width=26) -> str:
    circ = 2 * math.pi * r
    segs, offset = [], 0.0
    for name, val in items:
        frac = (val / total) if total else 0
        seg = circ * frac
        c = side_color(name)
        segs.append(f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="none" stroke="{c}" '
                    f'stroke-width="{width}" stroke-dasharray="{seg:.3f} {circ - seg:.3f}" '
                    f'stroke-dashoffset="{-offset:.3f}" transform="rotate(-90 {cx} {cy})">'
                    f'<title>{e(name)}: {fmt_num(val)} ({frac * 100:.1f}%)</title></circle>')
        offset += seg
    legend = "".join(f'<li><i style="background:{side_color(n)}"></i>'
                     f'<span class="lg-name">{e(n)}</span>'
                     f'<span class="lg-val">{fmt_num(v)} · {(v / total * 100 if total else 0):.1f}%</span></li>'
                     for n, v in items)
    return ('<div class="donut-wrap">'
            f'<svg viewBox="0 0 {cx * 2} {cy * 2}" class="donut" role="img" aria-label="Share by attribution side">'
            f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="none" stroke="#eef1f6" stroke-width="{width}"/>'
            f'{"".join(segs)}<text x="{cx}" y="{cy - 4}" class="donut-num">{fmt_num(total)}</text>'
            f'<text x="{cx}" y="{cy + 18}" class="donut-cap">error records</text></svg>'
            f'<ul class="donut-legend">{legend}</ul></div>')


def render_phase_bar(phases) -> str:
    total = sum(p["hit"] for p in phases) or 1
    seg = "".join(f'<span class="sb-seg" style="width:{p["hit"] / total * 100:.3f}%;'
                  f'background:{phase_color(p["name"])}" title="{e(p["name"])}: '
                  f'{fmt_num(p["hit"])} ({p["share"]}%)"></span>' for p in phases)
    legend = "".join(f'<li><i style="background:{phase_color(p["name"])}"></i>'
                     f'<span class="lg-name">{e(p["name"])}</span>'
                     f'<span class="lg-val">{p["share"]}%</span></li>' for p in phases)
    return (f'<div class="phase-block"><h4>Phase distribution — where errors occur</h4>'
            f'<div class="stack-bar">{seg}</div><ul class="phase-legend">{legend}</ul></div>')


def render_error_distribution(stats) -> str:
    types = stats["types"]
    total = sum(t["hit"] for t in types) or 1
    top = types[0]["hit"] if types else 1
    ordered = [(x["name"], x["hit"]) for x in stats["sides"]]

    chips = "".join(f'<button class="chip{" is-on" if c == "All" else ""}" data-cat="{e(c)}">{e(c)}</button>'
                    for c in ["All"] + [n for n, _ in ordered])
    bars = []
    for i, t in enumerate(types):
        c = side_color(t["side"])
        extra = " is-extra" if i >= ED_TOP else ""
        bars.append(
            f'<li class="bar-row{extra}" data-cat="{e(t["side"])}">'
            f'<div class="bar-head"><span class="bar-name">{e(t["name"])}</span>'
            f'<span class="bar-meta"><em class="tag-sm" style="--c:{c}">{e(t["side"])}</em>'
            f'<em class="phase">{e(t["phase"])}</em><b>{fmt_num(t["hit"])}</b>'
            f'<span class="pct">{t["share"]}%</span>'
            f'<span class="pct">Hit rate {t["hit_rate"]}% · Conf. {t["avg_conf"]:.2f}</span></span></div>'
            f'<div class="bar-track"><span class="bar-fill" style="width:{t["hit"] / top * 100:.2f}%;'
            f'background:{c}"></span></div></li>')
    if not bars:
        bars = ['<li class="bar-row"><p class="dim-empty">No error types were triggered in this sample</p></li>']

    hidden = max(0, len(types) - ED_TOP)
    more = (f'<button class="ed-more no-print" id="ed-more" data-n="{hidden}">'
            f'Show {hidden} more types ▾</button>') if hidden else ''

    return (f'<div class="ed-grid"><div class="ed-left">'
            f'<div class="chips" id="cat-chips">{chips}</div>'
            f'<ul class="bars{" collapsed" if hidden else ""}" id="err-bars">{"".join(bars)}</ul>'
            f'{more}'
            f'<p class="note">{e(stats["notes"]["counting"])}</p></div>'
            f'<div class="ed-right">{render_donut(ordered, total)}'
            f'{render_phase_bar(stats["phases"])}</div></div>')


# ---------------- Three-dimension section (data + LLM analysis) ----------------

def _mini_bars(rows, color_fn, top=DIM_TOP_TYPES) -> str:
    rows = rows[:top]
    if not rows:
        return '<p class="dim-empty">No errors triggered in this group</p>'
    mx = rows[0]["count"] or 1
    lis = "".join(f'<li><span class="mb-name" title="{e(r["name"])}">{e(r["name"])}</span>'
                  f'<span class="mb-track"><i style="width:{r["count"] / mx * 100:.1f}%;'
                  f'background:{color_fn(r)}"></i></span><b>{fmt_num(r["count"])}</b></li>' for r in rows)
    return f'<ul class="mini-bars">{lis}</ul>'


def _stack(rows, color_fn) -> str:
    total = sum(r["count"] for r in rows)
    if not total:
        return '<p class="dim-empty">No errors triggered in this group</p>'
    segs = "".join(f'<span class="sb-seg" style="width:{r["count"] / total * 100:.3f}%;'
                   f'background:{color_fn(r)}" title="{e(r["name"])}: {fmt_num(r["count"])} '
                   f'({r["share"]}%)"></span>' for r in rows)
    legend = "".join(f'<li><i style="background:{color_fn(r)}"></i>'
                     f'<span class="lg-name">{e(r["name"])}</span>'
                     f'<span class="lg-val">{r["share"]}%</span></li>' for r in rows)
    return f'<div class="stack-bar">{segs}</div><ul class="phase-legend">{legend}</ul>'


def _dim_table(dim) -> str:
    groups = dim.get("all_groups") or dim["groups"]
    p0, p1 = dim["peer_labels"]
    mx = max([g["rate"] for g in groups] or [1]) or 1
    rows = []
    for g in groups:
        bg = mix("#eaf1fe", "#e5484d", 0.12 + 0.68 * (g["rate"] / mx))
        fg = "#ffffff" if g["rate"] / mx > 0.55 else "#12305e"
        ts = next((t["side"] for t in g["types"] if t["name"] == g["top_type"]), "")
        rows.append(
            f'<tr><th class="rowhead">{e(g["name"])}</th><td>{fmt_num(g["traj"])}</td>'
            f'<td>{fmt_num(g["bad_traj"])}</td>'
            f'<td class="heat" style="background:{bg};color:{fg}">{g["rate"]}%</td>'
            f'<td>{fmt_num(g["hits"])}</td><td>{g["per_traj"]}</td><td>{g["avg_conf"]}</td>'
            f'<td class="tl"><em class="tag-sm" style="--c:{side_color(ts)}">{e(g["top_type"])}</em></td>'
            f'<td class="tl"><em class="tag-sm" style="--c:{side_color(g["top_side"])}">{e(g["top_side"])}</em></td>'
            f'<td class="tl"><em class="phase">{e(g["top_phase"])}</em></td>'
            f'<td class="tl small">{e(g["peer0_txt"])} / {e(g["peer1_txt"])}</td></tr>')
    label = dim["label"]
    return (f'<div class="table-scroll"><table class="dim-tbl"><thead><tr>'
            f'<th>{e(label)}</th><th>Trajectories</th><th>Failed traj.</th><th>Badcase rate</th><th>Hit records</th>'
            f'<th>Avg./traj.</th><th>Avg. confidence</th><th class="tl">Top error type</th><th class="tl">Primary attribution</th>'
            f'<th class="tl">Top phase</th><th class="tl">Coverage: {e(p0)} / {e(p1)}</th></tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table></div>')


def _share_matrix(dim) -> str:
    m = dim["matrix"]
    if not m["cols"]:
        return '<p class="dim-empty">No errors identified for this dimension</p>'
    mx = max([c["share"] for r in m["rows"] for c in r["cells"]] or [1]) or 1
    head = "".join(f'<th class="mx-col" title="{e(c)}">{e(c)}</th>' for c in m["cols"])
    rows = []
    for r in m["rows"]:
        tds = ""
        for c in r["cells"]:
            if not c["count"]:
                tds += '<td class="mx-empty">—</td>'
                continue
            t = c["share"] / mx
            bg, fg = mix("#eef3ff", "#2b5fe3", 0.08 + 0.85 * t), ("#fff" if t > 0.55 else "#12305e")
            mk = "▲" if c["lift"] >= 1.5 else ("▼" if c["lift"] <= 0.67 else "")
            tds += (f'<td class="heat" style="background:{bg};color:{fg}" '
                    f'title="{c["count"]} hits · lift vs. overall {c["lift"]}">{c["share"]}%'
                    f'<small class="lift">{mk}</small></td>')
        rows.append(f'<tr><th class="rowhead">{e(r["name"])}</th><td>{fmt_num(r["hits"])}</td>{tds}'
                    f'<td>{r["other"]["share"]}%</td>'
                    f'<td>{"—" if r.get("tvd") is None else str(r["tvd"]) + "%"}</td></tr>')
    overall = "".join(f'<td>{v}%</td>' for v in m["overall"])
    label = dim["label"]
    return (f'<div class="table-scroll"><table class="dim-tbl mx-tbl"><thead><tr>'
            f'<th>{e(label)}</th><th>Identified errors</th>{head}<th>Other</th><th>Deviation</th></tr></thead>'
            f'<tbody>{"".join(rows)}</tbody><tfoot><tr><th class="rowhead">Overall</th>'
            f'<td>{fmt_num(m["total_hits"])}</td>{overall}<td>{round(100 - sum(m["overall"]), 1)}%</td>'
            f'<td>0%</td></tr></tfoot></table></div>'
            f'<p class="note">Cell = hits of that error type / all identified errors for the object '
            f'(each row sums to 100%); ▲/▼ marks a share ≥1.5× / ≤0.67× the "Overall" row (lift); '
            f'Deviation = ½·Σ|object share − overall share| across all error types '
            f'(0% means the same composition as the overall sample). '
            f'Sample size (trajectories) is not part of the comparison.</p>')


def _card_kpi(dim, g) -> str:
    if dim.get("mode") == "share":
        return (f'<span class="dim-kpi">Identified errors <b>{fmt_num(g["hits"])}</b>'
                f' · Top type <b>{e(g["top_type"])}</b> · Avg. confidence <b>{g["avg_conf"]}</b>'
                f' · <span class="muted">sample: {fmt_num(g["traj"])} trajectories</span></span></div>')
    return (f'<span class="dim-kpi">Trajectories <b>{fmt_num(g["traj"])}</b> · Failed <b>{fmt_num(g["bad_traj"])}</b>'
            f' · Badcase rate <b>{g["rate"]}%</b> · Hit records <b>{fmt_num(g["hits"])}</b>'
            f' · Avg. confidence <b>{g["avg_conf"]}</b></span></div>'
            f'<div class="rate-track"><i style="width:{min(100, g["rate"]):.1f}%"></i></div>')


def render_dimension(dim, narrative) -> str:
    groups = dim["groups"]
    if not groups:
        return '<p class="dim-empty">No data</p>'
    nmap = {g.get("name"): g for g in (narrative.get("groups") or [])}
    cards = []
    for g in groups:
        nd = nmap.get(g["name"], {})
        cards.append(
            f'<div class="dim-card">'
            f'<div class="dim-head"><h4>{e(g["name"])}</h4>'
            f'{_card_kpi(dim, g)}'
            f'<div class="dim-sub">Benchmarks: {e(g["bench_txt"])}　|　'
            f'{e(dim["peer_labels"][0])}: {e(g["peer0_txt"])}　|　{e(dim["peer_labels"][1])}: {e(g["peer1_txt"])}</div>'
            f'<div class="dim-cols">'
            f'<div class="dim-col"><h5>Top error types</h5>'
            f'{_mini_bars(g["types"], lambda r: side_color(r.get("side", "")))}</div>'
            f'<div class="dim-col"><h5>Attribution sides</h5>{_stack(g["sides"], lambda r: side_color(r["name"]))}</div>'
            f'<div class="dim-col"><h5>Phases</h5>{_stack(g["phases"], lambda r: phase_color(r["name"]))}</div>'
            f'</div>'
            + (f'<div class="narr narr-in"><span class="narr-tag">AI Analysis</span>'
               f'<p>{e(nd.get("text", ""))}</p></div>' if nd.get("text") else "")
            + (f'<div class="sug"><div class="t">Recommendations</div><p>{e(nd["suggestion"])}</p></div>'
               if nd.get("suggestion") else "")
            + '</div>')
    head = render_narrative(narrative.get("overview", ""), title="Dimension overview")
    sel, oth = dim.get("selection") or {}, (dim.get("selection") or {}).get("others")
    if oth:
        how = ("from the specified list" if sel["mode"] == "whitelist"
               else f"by sample size (≥{core.MIN_TRAJ} trajectories)")
        head += (f'<p class="note">{sel["total"]} {e(dim["plural"])} in total; showing {sel["shown"]} '
                 f'representatives {how}; the other {oth["objects"]} ({fmt_num(oth["traj"])} trajectories / '
                 f'{fmt_num(oth["hits"])} identified errors) are not listed individually but are still counted '
                 f'in the global statistics and the composition baseline.</p>')
    tail = render_narrative(narrative.get("insight", ""), title="Key cross-object differences", cls="narr narr-insight")
    return f'{head}{_share_matrix(dim) if dim.get("mode") == "share" else _dim_table(dim)}<div class="dim-cards">{"".join(cards)}</div>{tail}'


# ---------------- Case traceback ----------------

def render_cases(cases) -> str:
    if not cases:
        return '<p class="dim-empty">No trajectories to display for this sample</p>'
    tabs, panels = [], []
    for k, c in enumerate(cases):
        on = " is-on" if k == 0 else ""
        color = side_color(c.get("primary", ""))
        tabs.append(f'<button class="case-tab{on}" data-case="{k}">'
                    f'<span class="ct-id">{e(c["id"])}</span>'
                    f'<span class="ct-title">{e(c["title"])}</span>'
                    f'<span class="ct-src">{e(c.get("source", ""))}</span>'
                    f'<span class="ct-meta"><em style="--c:{color}">{e(c.get("primary", ""))}</em>'
                    f'{e(c.get("model", ""))} · {e(c.get("harness", ""))}</span></button>')

        # ① One box per analyzer
        blocks = ""
        for b in c.get("findings", []):
            label, scolor = core.STATUS_META.get(b["status"], ("Error", "#e5484d"))
            miss = (f'<div class="fd-miss">Missing evidence: {e("; ".join(b["missing"]))}</div>'
                    if b["missing"] else "")
            blocks += (
                f'<div class="fd fd-{e(b["status"])}"><div class="fd-head">'
                f'<b>{e(b["name"])}</b>'
                f'<em class="tag-sm" style="--c:{side_color(b["side"])}">{e(b["side"])}</em>'
                f'<em class="phase">{e(b["phase"])}</em>'
                f'<em class="phase">{e(b["step_txt"])}</em>'
                f'<em class="fd-conf" style="--c:{scolor}">{e(label)} · Conf. {b["conf"]:.2f}</em></div>'
                f'<pre class="fd-evi">{e(b["evidence"])}</pre>'
                f'<div class="fd-reason"><span>Attribution</span>{e(b["reason"])}</div>{miss}</div>')
        if not blocks:
            blocks = '<p class="dim-empty">No error types were triggered for this trajectory</p>'

        # ② Raw trajectory: task prompt + model step responses
        if c.get("prompt") or c.get("answers"):
            ans = "".join(f'<li class="tr-step"><span class="step-idx">#{e(a["i"])}</span>'
                          f'<pre class="tr-txt">{e(a["text"])}</pre></li>'
                          for a in c.get("answers", []))
            traj = (f'<details class="traj"><summary>Raw trajectory · task prompt and model responses'
                    f' ({len(c.get("answers", []))} steps{" · " + e(c["traj_file"]) if c.get("traj_file") else ""})'
                    f'</summary>'
                    + (f'<div class="tr-q"><span>Task prompt (step 1 user prompt)</span>'
                       f'<pre class="tr-txt">{e(c["prompt"])}</pre></div>' if c.get("prompt") else "")
                    + (f'<ol class="tr-list">{ans}</ol>' if ans else "")
                    + '</details>')
        else:
            traj = ('<p class="dim-empty">Trajectory file not found (check whether a JSON named after task_id '
                    'exists under <code>&lt;benchmark&gt;--&lt;harness&gt;--&lt;model&gt;/details/</code>)</p>')

        facts = [("Model", c["model"]), ("Harness", c["harness"]), ("Scenario", c["scenario_txt"]),
                 ("Verdict", c["verdict"]), ("Primary attribution", c["primary"]), ("Error type", c["error_type"]),
                 ("Phase", c["phase"]), ("Trajectory steps", c["steps_total"])]
        facts_html = "".join(f'<div class="fact"><span>{e(a)}</span><b>{e(b)}</b></div>' for a, b in facts)
        actions = "".join(f"<li>{e(a)}</li>" for a in c.get("actions", []))
        panels.append(
            f'<section class="case-panel{on}" data-case="{k}">'
            f'<div class="case-facts">{facts_html}</div>'
            f'<div class="case-cause"><h5>Root cause summary (highest-confidence finding)</h5><p>{e(c.get("root_cause", ""))}</p>'
            f'<div class="case-review">{e(c.get("reviewed", ""))}</div></div>'
            f'<h5 class="steps-title">Analyzer findings and raw evidence</h5>{blocks}'
            f'<h5 class="steps-title">Trajectory traceback</h5>{traj}'
            + (f'<div class="case-actions"><h5>Recommended actions</h5><ul>{actions}</ul></div>' if actions else "")
            + '</section>')
    return (f'<div class="case-grid"><aside class="case-list">{"".join(tabs)}</aside>'
            f'<div class="case-view">{"".join(panels)}</div></div>')


# ---------------- Overall conclusion ----------------

def render_conclusion(draft) -> str:
    c = draft.get("conclusion") or {}
    acts = "".join(
        f'<tr><td>{i + 1}</td><td class="tl">{e(a.get("item", "-"))}</td>'
        f'<td class="tl">{e(a.get("focus", "-"))}</td><td>{e(a.get("owner", "-"))}</td>'
        f'<td><span class="prio p-{PRIORITY_CLASS.get(str(a.get("priority", "")).strip().lower(), "medium")}">'
        f'{e(a.get("priority", "-"))}</span></td></tr>'
        for i, a in enumerate(c.get("actions", [])))
    comp = "".join(f'<div class="hl"><div class="hl-t">{e(x.get("title", ""))}</div>'
                   f'<p>{e(x.get("text", ""))}</p></div>' for x in draft.get("comparison", []))
    lims = "".join(f"<li>{e(x)}</li>" for x in draft.get("limitations", []))
    return (f'<h4 class="sub-h">Cross-dimensional comparison</h4>{comp}'
            f'<h4 class="sub-h">Overall conclusion</h4>{render_narrative(c.get("text", ""), title="Overall conclusion")}'
            f'<h4 class="sub-h">Recommended next steps</h4>'
            f'<div class="table-scroll"><table class="dim-tbl"><thead><tr><th>#</th>'
            f'<th class="tl">Action</th><th class="tl">Focus</th><th>Owner</th><th>Priority</th>'
            f'</tr></thead><tbody>{acts}</tbody></table></div>'
            f'<h4 class="sub-h">Methodology and data limitations</h4><ul class="lim">{lims}</ul>')


# =============================================================================
# Styles / scripts / template
# =============================================================================

CSS = """
*{box-sizing:border-box}
:root{--bg:#f5f7fb;--card:#fff;--ink:#12203a;--ink2:#5a6a85;--line:#e6eaf2;
  --brand:#2b5fe3;--brand-d:#12305e;--radius:16px;
  --shadow:0 1px 2px rgba(18,32,58,.04),0 8px 28px rgba(18,32,58,.06)}
body{margin:0;background:var(--bg);color:var(--ink);
  font:15px/1.7 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif}
.wrap{max-width:1200px;margin:0 auto;padding:0 24px 72px}
h1,h2,h3,h4,h5{margin:0;line-height:1.35}p{margin:0}

.hero{background:linear-gradient(135deg,#12305e 0%,#2b5fe3 55%,#12a594 130%);color:#fff;
  padding:48px 0 108px;margin-bottom:-72px}
.hero .wrap{padding-bottom:0}
.hero-inner{display:flex;justify-content:space-between;align-items:flex-start;gap:28px;flex-wrap:wrap}
.hero-main{flex:1;min-width:320px}
.eyebrow{display:inline-flex;gap:8px;font-size:12.5px;letter-spacing:.14em;text-transform:uppercase;
  background:rgba(255,255,255,.14);border:1px solid rgba(255,255,255,.24);padding:5px 12px;border-radius:999px}
.hero h1{font-size:36px;font-weight:800;letter-spacing:-.5px;margin:18px 0 10px}
.hero .sub{font-size:16px;opacity:.9}
.hero-meta{display:flex;flex-wrap:wrap;gap:10px 22px;margin-top:20px;font-size:13px;opacity:.85}
.hero-actions{flex:none;max-width:430px;text-align:right;padding-top:6px}
.ha-btns{display:flex;flex-wrap:wrap;gap:8px;justify-content:flex-end}
.btn{border:1px solid var(--line);background:#fff;color:var(--ink);border-radius:9px;padding:8px 16px;
  font-size:13px;cursor:pointer;transition:.18s;text-decoration:none;display:inline-block;
  white-space:nowrap;font-weight:600}
.btn:hover{box-shadow:0 6px 18px rgba(0,0,0,.14);transform:translateY(-1px)}
.btn-solid{background:#fff;border-color:#fff;color:var(--brand-d)}
.btn-ghost{background:rgba(255,255,255,.12);border-color:rgba(255,255,255,.4);color:#fff}
.btn-mini{padding:3px 10px;font-size:12px;margin-left:8px}
.ha-cmd{display:none;margin-top:10px;text-align:left;font-size:12px;background:rgba(8,20,40,.35);
  border:1px solid rgba(255,255,255,.22);border-radius:10px;padding:10px 12px}
.ha-cmd.show{display:block}
.ha-cmd code{background:rgba(0,0,0,.35);border-radius:6px;padding:2px 8px;
  font-family:ui-monospace,Menlo,Consolas,monospace;word-break:break-all}
.ha-cmd span{display:block;margin-top:8px;opacity:.85;line-height:1.6}
@media print{.no-print{display:none!important}}

section.block{background:var(--card);border:1px solid var(--line);border-radius:var(--radius);
  box-shadow:var(--shadow);padding:26px 26px 28px;margin-top:22px}
.sec-head{display:flex;align-items:flex-end;justify-content:space-between;gap:16px;flex-wrap:wrap;margin-bottom:18px}
.sec-head h2{font-size:20px}
.sec-head h2 .no{color:var(--brand);font-size:13px;font-weight:700;letter-spacing:.1em;display:block;margin-bottom:6px}
.sec-head .cap{color:var(--ink2);font-size:13.5px}
.intro p{color:#33445f;margin-bottom:12px;text-align:justify}
.note{color:#8592a8;font-size:12.5px;margin-top:14px}
.dim-empty{color:#98a4b8;font-size:12.5px;padding:8px 0}
.sub-h{font-size:14px;color:var(--brand-d);margin:18px 0 8px}
ul.lim{margin:4px 0 0;padding-left:20px;font-size:13px;color:#3d4c66}

/* LLM narrative */
.narr{background:#f6f9ff;border:1px solid #dbe6fb;border-left:3px solid var(--brand);
  border-radius:0 12px 12px 0;padding:12px 15px;margin:12px 0 16px}
.narr-tag{display:inline-block;font-size:11px;font-weight:700;color:var(--brand);
  background:#e7eeff;border-radius:5px;padding:1px 8px;margin-bottom:6px}
.narr p{font-size:13.5px;color:#33445f;text-align:justify}
.narr-in{background:#fafbfe;border-color:#e6eaf2;margin:14px 0 10px}
.narr-insight{background:#f4fbf9;border-color:#cfeae4;border-left-color:#12a594}
.narr-insight .narr-tag{color:#0e8878;background:#dff4f0}
.hl{margin:8px 0 10px;padding-left:12px;border-left:2.5px solid var(--brand)}
.hl-t{font-weight:700;font-size:14px;margin-bottom:2px}
.hl p{font-size:13px;color:#3d4c66;text-align:justify}
.sug{background:#fffaf2;border:1px solid #f6e3c4;border-left:3px solid #f0a132;border-radius:0 10px 10px 0;
  padding:10px 14px;margin-top:10px}
.sug .t{font-size:12px;font-weight:700;color:#c67c12;margin-bottom:3px}
.sug p{font-size:13px;color:#4a4030;text-align:justify}

/* Metrics */
.metrics{display:grid;grid-template-columns:repeat(4,1fr);gap:14px}
.metric-card{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:16px 18px;
  box-shadow:var(--shadow);position:relative;overflow:hidden}
.metric-card:before{content:"";position:absolute;left:0;top:0;bottom:0;width:3px;background:var(--brand)}
.mc-label{color:var(--ink2);font-size:12.5px}
.mc-value{font-size:26px;font-weight:800;margin-top:4px;font-variant-numeric:tabular-nums}
.mc-unit{font-size:13px;font-weight:600;color:var(--ink2);margin-left:4px}
.mc-delta{font-size:12px;color:#12a594;font-weight:600;display:block;overflow:hidden;
  text-overflow:ellipsis;white-space:nowrap}

/* Error distribution */
.ed-grid{display:grid;grid-template-columns:1.55fr 1fr;gap:28px}
.chips{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:16px}
.chip{border:1px solid var(--line);background:#fff;color:var(--ink2);border-radius:999px;padding:5px 14px;
  font-size:12.5px;cursor:pointer;transition:.18s}
.chip:hover{border-color:#b9c8e6;color:var(--ink)}
.chip.is-on{background:var(--brand-d);border-color:var(--brand-d);color:#fff}
.bars{list-style:none;margin:0;padding:0}
.bar-row{margin-bottom:13px}.bar-row.hide{display:none}
.bars.collapsed .bar-row.is-extra{display:none}
.ed-more{margin:2px 0 6px;border:1px dashed #c3d2ee;background:#f8fbff;color:var(--brand);
  border-radius:8px;padding:5px 14px;font-size:12.5px;cursor:pointer;transition:.18s}
.ed-more:hover{border-style:solid;box-shadow:var(--shadow)}
@media print{.bars.collapsed .bar-row.is-extra{display:block}}
.bar-head{display:flex;justify-content:space-between;align-items:baseline;gap:6px 12px;flex-wrap:wrap;margin-bottom:5px}
.bar-name{font-size:13.5px;font-weight:600}
.bar-meta{display:flex;align-items:center;justify-content:flex-end;flex-wrap:wrap;gap:4px 8px;
  font-size:12px;color:var(--ink2);margin-left:auto}
.bar-meta b{font-variant-numeric:tabular-nums;color:var(--ink);font-size:13px}
.bar-meta .pct{color:#93a0b5}
.tag-sm{font-style:normal;color:var(--c);background:color-mix(in srgb,var(--c) 12%,#fff);
  border:1px solid color-mix(in srgb,var(--c) 26%,#fff);border-radius:5px;padding:1px 7px;font-size:11.5px}
.phase{font-style:normal;background:#f1f4f9;border-radius:5px;padding:1px 7px;font-size:11.5px}
.bar-track{height:9px;background:#f0f3f8;border-radius:999px;overflow:hidden}
.bar-fill{display:block;height:100%;border-radius:999px}
.donut-wrap{border:1px solid var(--line);border-radius:14px;padding:16px}
.donut{width:100%;max-width:230px;display:block;margin:0 auto}
.donut-num{text-anchor:middle;font-size:26px;font-weight:800;fill:var(--ink)}
.donut-cap{text-anchor:middle;font-size:11.5px;fill:#8592a8}
.donut-legend,.phase-legend{list-style:none;margin:14px 0 0;padding:0}
.donut-legend li,.phase-legend li{display:flex;align-items:center;gap:8px;font-size:12.5px;padding:5px 0;
  border-top:1px dashed #eef1f6}
.donut-legend i,.phase-legend i{width:9px;height:9px;border-radius:3px;flex:none}
.lg-name{flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.lg-val{color:var(--ink2);font-variant-numeric:tabular-nums}
.phase-block{border:1px solid var(--line);border-radius:14px;padding:16px;margin-top:16px}
.phase-block h4{font-size:13.5px;margin-bottom:12px}
.stack-bar{display:flex;height:14px;border-radius:999px;overflow:hidden;background:#f0f3f8}
.sb-seg{display:block;height:100%}

/* Dimension tables / cards */
.table-scroll{overflow-x:auto}
table.dim-tbl{border-collapse:separate;border-spacing:0;width:100%;min-width:900px;font-size:12.5px}
table.dim-tbl th,table.dim-tbl td{padding:9px 10px;text-align:center;border-bottom:1px solid var(--line);
  font-variant-numeric:tabular-nums;white-space:nowrap}
table.dim-tbl thead th{background:#f7f9fc;color:var(--ink2);font-weight:600;font-size:12px;
  border-bottom:1px solid #dde4f0}
table.dim-tbl th.rowhead,table.dim-tbl .tl{text-align:left}
table.dim-tbl th.rowhead{font-weight:700;color:var(--ink)}
table.dim-tbl tbody tr:hover td{background:#f8fbff}
table.dim-tbl td.heat{font-weight:700;border-radius:6px}
table.dim-tbl .small{color:var(--ink2);max-width:260px;overflow:hidden;text-overflow:ellipsis}
.prio{padding:1px 8px;border-radius:5px;font-size:11.5px;font-weight:700}
.prio.p-high{background:#fdeceb;color:#e5484d}.prio.p-medium{background:#fff6e6;color:#c67c12}
.prio.p-low{background:#eef3ff;color:#2b5fe3}
.dim-cards{display:grid;grid-template-columns:1fr;gap:14px;margin-top:18px}
.dim-card{border:1px solid var(--line);border-radius:14px;padding:16px 18px;background:#fff}
.dim-head{display:flex;justify-content:space-between;align-items:baseline;gap:14px;flex-wrap:wrap}
.dim-head h4{font-size:15px}
.dim-kpi{font-size:12.5px;color:var(--ink2)}
.dim-kpi b{color:var(--brand-d);font-variant-numeric:tabular-nums}
.rate-track{height:6px;background:#f0f3f8;border-radius:999px;overflow:hidden;margin:10px 0 8px}
.rate-track i{display:block;height:100%;background:linear-gradient(90deg,#f0a132,#e5484d)}
.dim-sub{font-size:11.5px;color:#8592a8;margin-bottom:12px}
.dim-cols{display:grid;grid-template-columns:1.2fr 1fr 1fr;gap:20px}
.dim-col h5{font-size:12.5px;color:var(--brand-d);margin-bottom:10px}
.mini-bars{list-style:none;margin:0;padding:0}
.mini-bars li{display:flex;align-items:center;gap:9px;font-size:12px;margin-bottom:7px}
.mb-name{width:190px;flex:none;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:#3d4c66}
.mb-track{flex:1;height:8px;background:#f0f3f8;border-radius:999px;overflow:hidden}
.mb-track i{display:block;height:100%;border-radius:999px}
.mini-bars b{width:34px;text-align:right;font-variant-numeric:tabular-nums}
.mx-tbl{min-width:760px}
.mx-tbl th.mx-col{max-width:120px;white-space:normal;line-height:1.3;font-size:11.5px}
.mx-tbl td.mx-empty{color:#c2cad8}
.mx-tbl .lift{margin-left:2px;font-size:10px}
.mx-tbl tfoot th,.mx-tbl tfoot td{background:#f7f9fc;font-weight:700;color:var(--ink2)}
.muted{color:#98a4b8}

/* Cases */
.case-grid{display:grid;grid-template-columns:300px 1fr;gap:20px}
.case-list{display:flex;flex-direction:column;gap:10px}
.case-tab{text-align:left;background:#fff;border:1px solid var(--line);border-radius:12px;padding:12px 14px;
  cursor:pointer;transition:.18s;display:flex;flex-direction:column;gap:5px}
.case-tab:hover{border-color:#b9c8e6}
.case-tab.is-on{border-color:var(--brand);background:#f6f9ff;box-shadow:0 0 0 3px rgba(43,95,227,.08)}
.ct-id{font-size:11.5px;color:var(--brand);font-weight:700}
.ct-title{font-size:13.5px;font-weight:600}
.ct-meta{font-size:11.5px;color:var(--ink2);display:flex;align-items:center;gap:6px}
.ct-meta em{font-style:normal;color:var(--c);border:1px solid color-mix(in srgb,var(--c) 30%,#fff);
  background:color-mix(in srgb,var(--c) 10%,#fff);border-radius:5px;padding:0 6px}
.case-view{border:1px solid var(--line);border-radius:14px;padding:18px}
.case-panel{display:none}.case-panel.is-on{display:block}
.case-facts{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin-bottom:16px}
.fact{background:#f7f9fc;border-radius:10px;padding:9px 12px}
.fact span{display:block;font-size:11.5px;color:var(--ink2)}.fact b{font-size:13px}
.case-cause{border-left:3px solid var(--brand);background:#f6f9ff;border-radius:0 10px 10px 0;
  padding:12px 14px;margin-bottom:18px}
.case-cause h5,.case-actions h5,.steps-title{font-size:13px;margin-bottom:6px;color:var(--brand-d)}
.case-cause p{font-size:13px;color:#33445f;text-align:justify}
.case-review{margin-top:8px;font-size:11.5px;color:#12a594;font-weight:600}
.steps{list-style:none;margin:10px 0 0;padding:0;position:relative}
.steps:before{content:"";position:absolute;left:26px;top:6px;bottom:6px;width:2px;background:#e9eef7}
.step{display:flex;gap:14px;padding-bottom:14px}
.step-idx{flex:none;width:54px;height:24px;border-radius:999px;background:#fff;border:1px solid var(--line);
  font-size:11.5px;color:var(--ink2);display:flex;align-items:center;justify-content:center;z-index:1}
.step.s-error .step-idx{border-color:#f3b6b8;color:#e5484d;background:#fff5f5}
.step.s-warn .step-idx{border-color:#f6dcae;color:#c67c12;background:#fffaf0}
.step-body{flex:1;min-width:0;border:1px solid var(--line);border-radius:12px;padding:11px 13px}
.step.s-error .step-body{border-color:#f6cdcf;background:#fffafa}
.step-top{display:flex;flex-wrap:wrap;gap:7px;margin-bottom:6px;font-size:11.5px}
.step-top em{font-style:normal;background:#f1f4f9;color:var(--ink2);border-radius:5px;padding:1px 7px}
.step-status{color:var(--c)!important;background:color-mix(in srgb,var(--c) 12%,#fff)!important;
  border:1px solid color-mix(in srgb,var(--c) 28%,#fff)}
.step-action{font-size:13.5px;font-weight:600;margin-bottom:7px}
.step-evi{margin:0;background:#0f1a2d;color:#d7e3f7;border-radius:8px;padding:9px 11px;font-size:11.5px;
  line-height:1.6;white-space:pre-wrap;word-break:break-word;overflow-x:auto;
  font-family:ui-monospace,Menlo,Consolas,monospace}
.case-actions{margin-top:16px;border-top:1px dashed var(--line);padding-top:14px}
.case-actions ul{margin:0;padding-left:20px;font-size:13px;color:#33445f}
.ct-src{font-size:10.5px;color:#8592a8;font-family:ui-monospace,Menlo,Consolas,monospace;
  overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.fd{border:1px solid var(--line);border-left:3px solid #e5484d;border-radius:0 12px 12px 0;
  padding:11px 14px;margin-bottom:12px;background:#fffafa}
.fd-warn{border-left-color:#f0a132;background:#fffdf7}
.fd-head{display:flex;flex-wrap:wrap;align-items:center;gap:7px;margin-bottom:8px;font-size:11.5px}
.fd-head b{font-size:13.5px;margin-right:2px}
.fd-conf{font-style:normal;color:var(--c);background:color-mix(in srgb,var(--c) 12%,#fff);
  border:1px solid color-mix(in srgb,var(--c) 28%,#fff);border-radius:5px;padding:1px 7px}
.fd-evi{margin:0;background:#0f1a2d;color:#d7e3f7;border-radius:8px;padding:10px 12px;font-size:11.5px;
  line-height:1.65;white-space:pre-wrap;word-break:break-word;max-height:320px;overflow:auto;
  font-family:ui-monospace,Menlo,Consolas,monospace}
.fd-reason{margin-top:8px;font-size:12.5px;color:#3d4c66;text-align:justify}
.fd-reason span{display:inline-block;font-size:11px;font-weight:700;color:var(--brand);
  background:#eef3ff;border-radius:5px;padding:1px 7px;margin-right:6px}
.fd-miss{margin-top:6px;font-size:11.5px;color:#c67c12}
.traj{border:1px solid var(--line);border-radius:12px;padding:10px 14px;background:#fbfcfe}
.traj>summary{cursor:pointer;font-size:13px;font-weight:600;color:var(--brand-d)}
.tr-q{margin:10px 0}
.tr-q>span{display:block;font-size:11.5px;color:var(--ink2);margin-bottom:5px}
.tr-list{list-style:none;margin:8px 0 0;padding:0}
.tr-step{display:flex;gap:12px;margin-bottom:9px}
.tr-txt{margin:0;flex:1;min-width:0;background:#f6f8fc;border:1px solid var(--line);border-radius:8px;
  padding:9px 11px;font-size:11.5px;line-height:1.65;white-space:pre-wrap;word-break:break-word;
  max-height:260px;overflow:auto;font-family:ui-monospace,Menlo,Consolas,monospace}
@media print{.traj>summary{display:none}.fd-evi,.tr-txt{max-height:none}}
footer{color:#8592a8;font-size:12.5px;text-align:center;margin-top:28px}

@media (max-width:1000px){
  .metrics{grid-template-columns:repeat(2,1fr)}
  .ed-grid,.case-grid,.dim-cols{grid-template-columns:1fr}
  .case-facts{grid-template-columns:repeat(2,1fr)}
  .hero h1{font-size:28px}
  .hero-actions{max-width:none;text-align:left;width:100%}.ha-btns{justify-content:flex-start}
}
@media print{
  body{background:#fff}.hero{padding-bottom:40px;margin-bottom:16px}
  section.block{break-inside:avoid;box-shadow:none}.case-panel{display:block!important}
  .dim-card{break-inside:avoid}
}
"""

JS = """
(function(){
  var chips=document.querySelectorAll('#cat-chips .chip');
  var rows=document.querySelectorAll('#err-bars .bar-row');
  chips.forEach(function(ch){ch.addEventListener('click',function(){
    chips.forEach(function(c){c.classList.remove('is-on');});ch.classList.add('is-on');
    var cat=ch.getAttribute('data-cat');
    rows.forEach(function(r){r.classList.toggle('hide',!(cat==='All'||r.getAttribute('data-cat')===cat));});
  });});
  var em=document.getElementById('ed-more'),eb=document.getElementById('err-bars');
  if(em&&eb){em.addEventListener('click',function(){
    var c=eb.classList.toggle('collapsed');
    em.textContent=c?('Show '+em.getAttribute('data-n')+' more types ▾'):'Show less ▴';
  });}
  var tabs=document.querySelectorAll('.case-tab'),panels=document.querySelectorAll('.case-panel');
  tabs.forEach(function(t){t.addEventListener('click',function(){
    var id=t.getAttribute('data-case');
    tabs.forEach(function(x){x.classList.remove('is-on');});
    panels.forEach(function(p){p.classList.toggle('is-on',p.getAttribute('data-case')===id);});
    t.classList.add('is-on');
  });});
  var box=document.getElementById('eb-cmd');
  var bp=document.getElementById('btn-print');if(bp){bp.addEventListener('click',function(){window.print();});}
  var bg=document.getElementById('btn-gen');
  if(bg&&box){bg.addEventListener('click',function(){box.classList.toggle('show');});}
  var bc=document.getElementById('btn-copy');
  if(bc){bc.addEventListener('click',function(ev){ev.stopPropagation();
    var cmd=bc.getAttribute('data-cmd'),old=bc.textContent;
    var done=function(){bc.textContent='✓ Copied';setTimeout(function(){bc.textContent=old;},1600);};
    if(navigator.clipboard&&window.isSecureContext){navigator.clipboard.writeText(cmd).then(done);}
    else{var ta=document.createElement('textarea');ta.value=cmd;document.body.appendChild(ta);ta.select();
      document.execCommand('copy');document.body.removeChild(ta);done();}
  });}
})();
"""

PAGE = Template("""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>$title</title><meta name="description" content="$subtitle"><style>$css</style></head>
<body>
<header class="hero"><div class="wrap"><div class="hero-inner">
  <div class="hero-main">
    <span class="eyebrow">Agent Trajectory · Multi-dimensional Error Analysis</span>
    <h1>$title</h1><p class="sub">$subtitle</p>
    <div class="hero-meta"><span>Version <b>$version</b></span><span>Updated <b>$updated</b></span>
      <span>Owner <b>$owner</b></span><span>Narrative source <b>$draft_src</b></span></div>
  </div>
  $export_actions
</div></div></header>

<main class="wrap">
  <section class="block intro">
    <div class="sec-head"><h2><span class="no">01 / OVERVIEW</span>Project overview and overall conclusion</h2></div>
    $intro
    $overall_summary
    $highlights
  </section>

  <div class="metrics" style="margin-top:22px">$metrics</div>

  <section class="block">
    <div class="sec-head"><h2><span class="no">02 / DISTRIBUTION</span>Error distribution</h2>
      <p class="cap">High-frequency errors and main weak spots</p></div>
    $error_distribution
    $scope_note
  </section>

  <section class="block">
    <div class="sec-head"><h2><span class="no">$m_no</span>$m_title</h2><p class="cap">$m_cap</p></div>
    $dim_model
  </section>

  <section class="block">
    <div class="sec-head"><h2><span class="no">$h_no</span>$h_title</h2><p class="cap">$h_cap</p></div>
    $dim_harness
  </section>

  <section class="block">
    <div class="sec-head"><h2><span class="no">$s_no</span>$s_title</h2><p class="cap">$s_cap</p></div>
    $dim_scenario
  </section>

  <section class="block">
    <div class="sec-head"><h2><span class="no">06 / TRACEBACK</span>Case traceback</h2>
      <p class="cap">Linking trajectory steps with raw evidence</p></div>
    $cases
  </section>

  <section class="block">
    <div class="sec-head"><h2><span class="no">07 / CONCLUSION</span>Overall conclusion and recommendations</h2>
      <p class="cap">Same source as Parts 4 and 5 of the PDF report</p></div>
    $conclusion
  </section>

  <footer>$title · $version · generated $updated · Figures are computed automatically by the trajectory
  analysis pipeline; the narrative is generated by an LLM from the same statistics; the web page and the
  PDF share one draft</footer>
</main>
<script>$js</script></body></html>
""")


def build_html(stats: dict, draft: dict, meta: dict) -> str:
    dims = stats["dimensions"]
    da = draft["dimension_analysis"]
    return PAGE.substitute(
        css=CSS, js=JS,
        title=e(meta.get("title", "")), subtitle=e(meta.get("subtitle", "")),
        version=e(meta.get("version", "v1.0")), updated=e(meta.get("updated", "")),
        owner=e(meta.get("owner", "-")),
        draft_src=e((draft.get("_meta") or {}).get("source", "-")),
        export_actions=render_export_actions(meta),
        intro="".join(f"<p>{e(p)}</p>" for p in INTRO),
        overall_summary=render_narrative(draft["overall"].get("summary", ""), title="Overall conclusion"),
        highlights=render_highlights(draft["overall"].get("highlights")),
        metrics=render_metrics(stats["metrics"]),
        error_distribution=render_error_distribution(stats),
        scope_note=render_narrative(draft.get("scope_note", ""), title="Data definitions and methodology"),
        m_no=DIM_SEC["model"][0], m_title=DIM_SEC["model"][1], m_cap=DIM_SEC["model"][2],
        h_no=DIM_SEC["harness"][0], h_title=DIM_SEC["harness"][1], h_cap=DIM_SEC["harness"][2],
        s_no=DIM_SEC["scenario"][0], s_title=DIM_SEC["scenario"][1], s_cap=DIM_SEC["scenario"][2],
        dim_model=render_dimension(dims["model"], da["model"]),
        dim_harness=render_dimension(dims["harness"], da["harness"]),
        dim_scenario=render_dimension(dims["scenario"], da["scenario"]),
        cases=render_cases(stats["cases"]),
        conclusion=render_conclusion(draft),
    )


# =============================================================================
# CLI — orchestration: stats once → narrative once → PDF → web page
# =============================================================================

def main() -> None:
    ap = argparse.ArgumentParser(description="Generate the multi-dimensional agent trajectory error analysis web page (and export the PDF along the way)")
    ap.add_argument("-o", "--out", default="analysis_output/", help="output path")
    ap.add_argument("-d", "--data", nargs="+", help="analysis result directories or JSON files (default: DATA_FILES in this script)")
    ap.add_argument("--count-mode", choices=["badcase", "issue"], default=core.COUNT_MODE)
    ap.add_argument("--dump-stats", help="export the statistics JSON (for cross-checking numbers)")

    g = ap.add_argument_group("Narrative (the web page and the PDF share one draft)")
    g.add_argument("--no-llm", action="store_true", help="do not call the API; use offline template text")
    g.add_argument("--draft", help="draft cache path (default: <output dir>/report_draft.json)")
    g.add_argument("--from-draft", help="render from an existing draft; do not call the API")
    g.add_argument("--refresh-llm", action="store_true", help="ignore the cache and call the LLM again")
    g.add_argument("--model", default=core.DEFAULT_LLM["model"])
    g.add_argument("--base-url", default=core.DEFAULT_LLM["base_url"])
    g.add_argument("--api-key", default=core.DEFAULT_LLM["api_key"])
    g.add_argument("--no-json-mode", action="store_true")

    p = ap.add_argument_group("PDF export")
    p.add_argument("--pdf-out", help="PDF output path (default: report_eval.pdf next to the HTML)")
    p.add_argument("--pdf-title", help="override the PDF report title")
    p.add_argument("--keep-pdf-html", action="store_true", help="keep the intermediate PDF HTML")
    p.add_argument("--engine", default="auto",
                   choices=["auto", "playwright", "weasyprint", "chrome", "wkhtmltopdf", "none"])
    p.add_argument("--no-pdf", action="store_true", help="only produce the web page, no PDF")

    args = ap.parse_args()
    core.COUNT_MODE = args.count_mode

    out_dir = os.path.abspath(args.out) or "."
    os.makedirs(out_dir, exist_ok=True)
    cache = args.draft or os.path.join(out_dir, core.DEFAULT_DRAFT_NAME)

    # ---- Stats + narrative: each done once ----
    _, stats, draft = core.load_all(
        args.data or DATA_FILES, use_llm=not args.no_llm, from_draft=args.from_draft,
        cache_path=cache, force_llm=args.refresh_llm, base=HERE,
        llm_cfg={"model": args.model, "base_url": args.base_url, "api_key": args.api_key,
                 "json_mode": not args.no_json_mode})

    if args.dump_stats:
        with open(args.dump_stats, "w", encoding="utf-8") as f:
            json.dump(stats, f, ensure_ascii=False, indent=2)
        print(f"[ok] stats exported: {args.dump_stats}")

    meta = dict(PAGE_META)

    # ---- PDF: reuse the same stats + draft ----
    if not args.no_pdf and args.engine != "none":
        try:
            import webapp.reporting.gen_pdf as G
            pdf_out = args.pdf_out or os.path.join(out_dir, "report_eval.pdf")
            pdf_abs = G.export(stats, draft, pdf_out, engine=args.engine,
                               title=args.pdf_title, org=PAGE_META["owner"],
                               keep_html=args.keep_pdf_html)
            if pdf_abs:
                try:
                    meta["pdf_path"] = os.path.relpath(pdf_abs, out_dir).replace(os.sep, "/")
                except ValueError:
                    meta["pdf_path"] = "file:///" + pdf_abs.replace(os.sep, "/")
        except Exception as ex:
            print(f"[warn] PDF generation failed; the web button falls back to showing the command: {ex}")

    # html_text = build_html(stats, draft, meta)
    # with open(args.out, "w", encoding="utf-8") as f:
    #     f.write(html_text)
    # print(f"[ok] generated {args.out} ({len(html_text) / 1024:.1f} KB)  ->  file://{os.path.abspath(args.out)}")
    # if meta.get("pdf_path"):
    #     print(f'[ok] the download button at the top right now points to: {meta["pdf_path"]}')


if __name__ == "__main__":
    main()