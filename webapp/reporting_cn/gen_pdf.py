#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
gen_pdf_report.py —— 评测报告 PDF 渲染器（紧凑版，目标 ≤10 页）

结构（与网页端一一对应，已删覆盖矩阵 / 结构化报告 / 循环优化）:
  报告头（不再独占整页）
  一　总体结论          LLM 结论 + 关键特征 + KPI 条
  二　错误分布          错误类型 TOP 表 + 归因域/环节并排双表
  三　数据口径与可靠性  口径说明 + 一行质量指标条
  四　分维度错误分析    4.1 模型层面 / 4.2 Harness 层面 / 4.3 任务场景层面
  五　横向对比          LLM 对比论述 + 三维对照表
  六　综合结论与建议    结论 + 建议表 + 局限
  附录                  典型失败案例摘要（紧凑表）

控页机制:
  DENSITY 4 档（字号 + 内容条数 + 文字截断长度）逐档降级，每档渲染后实测 PDF 页数，
  ≤ max_pages 即停；全部档位仍超则保留最紧一档并告警。

数字与文字全部来自 analysis_core（与网页端同一份 stats / draft），本文件只负责排版。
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

import webapp.reporting_cn.analysis_core as core
from webapp.reporting_cn.analysis_core import DIM_ORDER, side_color

HERE = Path(__file__).resolve().parent

REPORT_META = {
    "title": "长程任务轨迹多维错误分析评测报告",
    "subtitle": "基于统一错误诊断体系的失败归因与能力短板分析",
    "org": "Agent Evaluation & Diagnosis",
    # "confidential": "内部资料 · 请勿外传",
}

MAX_PAGES = 10          # 页数上限
CN = "一二三四五六七八九十"
CMP_MIN_HITS = 10

FONT_HEAD = '"Source Han Sans SC","Noto Sans CJK SC","Microsoft YaHei","PingFang SC",sans-serif'
FONT_BODY = '"Source Han Serif SC","Noto Serif CJK SC","SimSun","Songti SC",serif'

# ---------------------------------------------------------------------------
# 密度档位: 从宽松到紧凑; 逐档降级直到页数达标
#   base/tb/lh  : 正文 pt / 表格 pt / 行高
#   top_types   : 错误类型表行数
#   dim_groups  : 每个维度展示的对象数(其余折叠为一行汇总)
#   cases       : 附录案例条数
#   sum/grp/sug/ins/hl/cmp : 各类叙述文字的截断长度(字符)
#   keep_hl/keep_ins/keep_cases : 是否保留关键特征 / 跨对象差异 / 附录
# ---------------------------------------------------------------------------
DENSITY = [
    {"name": "L0 标准", "base": 9.6, "tb": 8.0, "lh": 1.58, "m_top": "15mm",
     "top_types": 14, "dim_groups": 8, "cases": 6,
     "sum": 460, "grp": 260, "sug": 150, "ins": 200, "hl": 190, "cmp": 300,
     "keep_hl": True, "keep_ins": True, "keep_cases": True, "case_reason": 190},
    {"name": "L1 紧凑", "base": 9.2, "tb": 7.6, "lh": 1.50, "m_top": "14mm",
     "top_types": 12, "dim_groups": 6, "cases": 5,
     "sum": 390, "grp": 210, "sug": 120, "ins": 160, "hl": 160, "cmp": 250,
     "keep_hl": True, "keep_ins": True, "keep_cases": True, "case_reason": 150},
    {"name": "L2 高密", "base": 8.8, "tb": 7.2, "lh": 1.44, "m_top": "13mm",
     "top_types": 10, "dim_groups": 5, "cases": 4,
     "sum": 330, "grp": 175, "sug": 100, "ins": 0, "hl": 130, "cmp": 210,
     "keep_hl": True, "keep_ins": False, "keep_cases": True, "case_reason": 120},
    {"name": "L3 极限", "base": 8.4, "tb": 6.9, "lh": 1.38, "m_top": "12mm",
     "top_types": 8, "dim_groups": 4, "cases": 3,
     "sum": 280, "grp": 145, "sug": 0, "ins": 0, "hl": 0, "cmp": 170,
     "keep_hl": False, "keep_ins": False, "keep_cases": True, "case_reason": 95},
]


# =============================================================================
# 小工具
# =============================================================================

def e(x) -> str:
    return html.escape(str(x), quote=True)


def num(v) -> str:
    return f"{v:,}" if isinstance(v, int) else (f"{v:g}" if isinstance(v, float) else str(v))


def clip(s, n: int) -> str:
    """按字符数截断, 尽量落在句读边界; n<=0 表示整段丢弃。"""
    s = (s or "").strip()
    if n <= 0:
        return ""
    if len(s) <= n:
        return s
    cut = s[:n]
    for ch in ("。", "；", "!", "?", "；", ";", ","):
        p = cut.rfind(ch)
        if p >= n * 0.6:
            return re.sub(r"[；;，,、：:]+$", "", cut[:p + 1]) + ("" if cut[p] in "。!?！？" else "。")
            return cut[:p + 1]
    return cut.rstrip("，、 ") + "…"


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
# 样式(Template, 避免 .format 花括号转义地狱)
# =============================================================================

PDF_CSS = Template("""
@page{size:A4;margin:$m_top 14mm 12mm 14mm;
  @bottom-center{content:counter(page);font-family:$fbody;font-size:7.5pt;color:#8a8a8a}}
*{box-sizing:border-box}
body{font-family:$fbody;font-size:${base}pt;line-height:$lh;color:#1a1a1a;margin:0}
h1,h2,h3,.hd,.tb th,.hl-t,.kpi b,.grp b{font-family:$fhead}
p{margin:0 0 4pt;text-align:justify;text-justify:inter-ideograph}
.ind{text-indent:2em}

/* 报告头 */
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

/* 表格 */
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

/* KPI 条 */
.kpis{display:flex;flex-wrap:wrap;gap:2.2mm;margin:4pt 0 6pt}
.kpi{flex:1 1 17%;border:.5pt solid #d5dde9;border-left:2pt solid #2b5fe3;border-radius:2pt;
  padding:2.5pt 5pt;page-break-inside:avoid}
.kpi span{display:block;font-size:${xs}pt;color:#6b7280}
.kpi b{font-size:${kpi}pt}
.kpi b small{font-size:${xs}pt;font-weight:400;color:#6b7280;margin-left:1pt}
.strip{background:#f6f8fc;border:.5pt solid #dde4f0;border-radius:2pt;padding:4pt 7pt;
  font-size:${sm}pt;color:#33445f;margin:3pt 0 6pt;page-break-inside:avoid}
.strip b{color:#12305e}

/* 叙述 */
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
# 渲染
# =============================================================================

def _kpi_strip(stats) -> str:
    ov, q = stats["overview"], stats["quality"]
    items = [("分析轨迹", ov["records"], "条"), ("失败轨迹", ov["bad_records"], "条"),
             ("失败率", ov["bad_rate"], "%"), ("命中记录", ov["total_hits"], "条"),
             ("命中类型", ov["error_types"], "类"), ("单条失败命中", ov["hits_per_bad_rec"], "类"),
             ("平均置信度", q["avg_conf"], ""), ("证据完备率", q["evidence_rate"], "%")]
    return '<div class="kpis">' + "".join(
        f'<div class="kpi"><span>{e(k)}</span><b>{num(v)}<small>{e(u)}</small></b></div>'
        for k, v, u in items) + '</div>'


def _dim_table(dim, D, caption) -> str:
    # gs = dim["groups"]
    # shown, rest = gs[:D["dim_groups"]], gs[D["dim_groups"]:]
    src = dim.get("all_groups") or dim["groups"]
    lim = len(src) if (dim.get("selection") or {}).get("full_table") else D["dim_groups"]
    shown, rest = src[:lim], src[lim:]
    rows = [[g["name"], num(g["traj"]), num(g["bad_traj"]), bar(g["rate"]), num(g["hits"]),
             g["per_traj"], f'{g["avg_conf"]:.2f}', clip(g["top_type"], 18),
             tag(g["top_side"], side_color(g["top_side"])), clip(g["top_phase"], 16)]
            for g in shown]
    if rest:
        rows.append([f'其余 {len(rest)} 个（合计）', num(sum(g["traj"] for g in rest)),
                     num(sum(g["bad_traj"] for g in rest)), "—",
                     num(sum(g["hits"] for g in rest)), "—", "—", "—", "—", "—"])
    return table([dim["title"].replace("层面", ""), "轨迹", "失败", "失败率", "命中",
                  "均值", "置信", "高频错误类型", "主因", "高发环节"], rows,
                 aligns=["left", "right", "right", "left", "right", "right",
                         "right", "left", "center", "left"], caption=caption)
def _share_table(dim, D, caption) -> str:
    src = dim.get("all_groups") or dim["groups"]
    lim = len(src) if (dim.get("selection") or {}).get("full_table") else D["dim_groups"]
    m = dim["matrix"]
    if not m["cols"]:
        return '<p class="note">本维度暂无识别错误</p>'
    key = dim["key"]
    has_self = bool(core.SELF_SIDE.get(key))
    label = dim["title"].replace("层面", "").strip()
    k = max(3, min(len(m["cols"]), D["top_types"] // 2))        # A4 宽度有限，列数随密度档位收缩
    gmap = {g["name"]: g for g in src}

    rows = []
    for r in m["rows"][:lim]:
        cells = r["cells"][:k]
        sname, sshare = core.self_side_share(key, gmap[r["name"]])
        other = max(0.0, round(100 - sum(c["share"] for c in cells), 1)) if r["hits"] else 0
        rows.append([r["name"], num(r["hits"])]
                    + [(f'{c["share"]}%' + ("▲" if c["lift"] >= 1.5 else "▼" if c["lift"] <= 0.67 else ""))
                       if c["count"] else "—" for c in cells]
                    + [f"{other}%", f"{sshare}%" if has_self else f"{sname} {sshare}%"])
    rest = len(m["rows"]) - len(rows)
    if rest > 0:
        rows.append([f"其余 {rest} 个", num(sum(r["hits"] for r in m["rows"][D["dim_groups"]:]))]
                    + ["…"] * (k + 2))
    rows.append(["全体", num(m["total_hits"])] + [f"{v}%" for v in m["overall"][:k]]
                + [f'{max(0.0, round(100 - sum(m["overall"][:k]), 1))}%', "—"])

    headers = [label, "识别错误"] + [clip(c, 10) for c in m["cols"][:k]] + ["其他", core.self_side_label(key)]
    aligns = ["left", "right"] + ["center"] * (k + 2)
    # if key in {"harness"}:                      # 去掉第 2 列「识别错误」和末列「自身侧归因」
    #     cut = lambda xs: [xs[0]] + list(xs[2:-1])
    #     headers, aligns, rows = cut(headers), cut(aligns), [cut(r) for r in rows]
    cut = lambda xs: [xs[0]] + list(xs[2:-1])
    headers, aligns, rows = cut(headers), cut(aligns), [cut(r) for r in rows]
    legend = ('<p class="note">单元格 = 该错误类型命中数 / 该对象全部识别错误（行内合计 100%）；'
              '▲ / ▼ 表示相对“全体”行偏高 / 偏低（lift ≥ 1.5 / ≤ 0.67），定义见第三部分。</p>')
    return table(headers, rows, aligns=aligns, caption=caption) + legend
    return table([label, "识别错误"] + [clip(c, 10) for c in m["cols"][:k]]
                 + ["其他", core.self_side_label(key)],
                 rows, aligns=["left", "right"] + ["center"] * (k + 2), caption=caption)

def _dim_section(stats, draft, key, idx, tb_no, D) -> str:
    dim = stats["dimensions"][key]
    na = draft["dimension_analysis"][key]
    nmap = {g.get("name"): g for g in na.get("groups", [])}
    share = dim.get("mode") == "share"

    blocks = []
    for g in dim["groups"][:D["dim_groups"]]:
        meta = (f'<span class="gm">识别错误 {num(g["hits"])} 条 · 最高占比 {e(clip(g["top_type"], 16))}'
                f'（{g["types"][0]["share"] if g["types"] else 0}%） · 置信 {g["avg_conf"]:.2f}</span>'
                if share else
                f'<span class="gm">轨迹 {num(g["traj"])} · 失败 {num(g["bad_traj"])}（{g["rate"]}%）'
                f' · 命中 {num(g["hits"])} 条 · 置信 {g["avg_conf"]:.2f}</span>')
        nd = nmap.get(g["name"], {})
        txt = clip(nd.get("text", ""), D["grp"])
        sug = clip(nd.get("suggestion", ""), D["sug"])
        blocks.append(
            f'<div class="grp"><b>{e(g["name"])}</b>'
            # f'<span class="gm">轨迹 {num(g["traj"])} · 失败 {num(g["bad_traj"])}（{g["rate"]}%）'
            # f' · 命中 {num(g["hits"])} 条 · 置信 {g["avg_conf"]:.2f}</span>'
            f'{meta}'
            + (f'<p>{e(txt)}</p>' if txt else "")
            + (f'<p class="sg"><b>建议：</b>{e(sug)}</p>' if sug else "")
            + '</div>')
    ins = clip(na.get("insight", ""), D["ins"]) if D["keep_ins"] else ""
    oth = (dim.get("selection") or {}).get("others")
    sel_note = (f'<p class="note">共 {dim["selection"]["total"]} 个对象，展示 {len(dim["groups"])} 个代表；'
                f'其余 {oth["objects"]} 个（{num(oth["traj"])} 条轨迹）已计入全局统计，未单列。</p>') if oth else ""
    return (f'<h3>4.{idx + 1}　{e(dim["title"])}</h3>'
            f'<p class="ind">{e(clip(na.get("overview", ""), D["grp"] + 80))}</p>{sel_note}'
            # f'{_dim_table(dim, D, f"表 {tb_no}　{dim["title"]}分组统计")}'
            f'{_share_table(dim, D, f"表 {tb_no}　{dim['title']}错误构成（占本对象全部识别错误的比例）") if share else _dim_table(dim, D, f"表 {tb_no}　{dim['title']}分组统计")}'
            f'{"".join(blocks)}'
            + (f'<div class="ins"><b>关键差异：</b>{e(ins)}</div>' if ins else ""))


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

    # ---------------- 报告头 ----------------
    head = (f'<div class="hd"><div class="cf">{e(meta.get("confidential", ""))}</div>'
            f'<div class="bd">EVALUATION REPORT</div>'
            f'<h1>{e(meta["title"])}</h1><div class="sb">{e(meta["subtitle"])}</div>'
            f'<div class="mt">报告日期 <b>{e(stats["generated_at"])}</b>　·　'
            f'分析轨迹 <b>{num(ov["records"])} 条 / {num(ov["tasks"])} 个任务</b>　·　'
            f'覆盖 <b>模型 {len(ov["models"])} 个 · Harness {len(ov["harnesses"])} 类 · '
            f'场景 {len(ov["scenarios"])} 类 · benchmark {len(ov["benchmarks"])} 个</b>　·　'
            f'错误类型 <b>命中 {num(ov["error_types"])} / 受检 {num(ov["checked_types"])} 类</b>　·　'
            f'编制 <b>{e(meta["org"])}</b></div></div>')

    # ---------------- 一 总体结论 ----------------
    hl = ""
    if D["keep_hl"]:
        hl = "".join(f'<div class="hl"><div class="hl-t">{i + 1}. {e(h.get("title", ""))}</div>'
                     f'<p>{e(clip(h.get("text", ""), D["hl"]))}</p></div>'
                     for i, h in enumerate(draft["overall"].get("highlights", [])[:3]))
    part1 = (f'<section><h2>一　总体结论</h2>'
             f'<p class="ind">{e(clip(draft["overall"].get("summary", ""), D["sum"]))}</p>'
             f'{hl}{_kpi_strip(stats)}</section>')

    # ---------------- 二 错误分布 ----------------
    t_rows = [[i + 1, clip(r["name"], 22), tag(r["side"], side_color(r["side"])),
               clip(r["phase"], 20), num(r["hit"]), bar(r["share"]), f'{r["avg_conf"]:.2f}']
              for i, r in enumerate(stats["types"][:D["top_types"]])]
    more = len(stats["types"]) - len(t_rows)
    type_tb = table(["#", "错误类型", "归因域", "所属环节", "命中", "占比", "置信"], t_rows,
                    aligns=["center", "left", "center", "left", "right", "left", "right"],
                    caption=f'表 1　错误类型分布（按命中数降序，TOP {len(t_rows)}'
                            + (f'，另有 {more} 类未列示' if more > 0 else "") + '）')
    side_tb = table(["归因域", "命中", "占比", "类型数"],
                    [[r["name"], num(r["hit"]), bar(r["share"], side_color(r["name"])), r["types"]]
                     for r in stats["sides"]],
                    aligns=["left", "right", "left", "center"], caption="表 2　归因域分布")
    phase_tb = table(["执行环节", "命中", "占比", "类型数"],
                     [[clip(r["name"], 22), num(r["hit"]), bar(r["share"]), r["types"]]
                      for r in stats["phases"]],
                     aligns=["left", "right", "left", "center"], caption="表 3　关键执行环节分布")
    part2 = (f'<section><h2>二　错误分布</h2>{type_tb}'
             f'<p class="note">占比 = 该类型命中数 / 全部命中记录；同一轨迹可命中多类错误，'
             f'故占比合计为 100%，与失败率口径不同。</p>'
             f'<div class="duo"><div>{side_tb}</div><div>{phase_tb}</div></div></section>')

    # ---------------- 三 口径与可靠性 ----------------
    scope = clip(draft.get("scope_note", ""), D["sum"] - 60)
    # cover_line = (f'样本覆盖模型 {e("、".join(ov["models"]) or "-")}；'
    #               f'Harness {e("、".join(ov["harnesses"]) or "-")}；'
    #               f'任务场景 {e("、".join(ov["scenarios"]) or "-")}（由同类 benchmark 聚合）。')
    rep = lambda k: "、".join(g["name"] for g in stats["dimensions"][k]["groups"]) or "-"
    cover_line = (f'样本共含模型 {len(ov["models"])} 个、Harness {len(ov["harnesses"])} 类、'
                  f'场景 {len(ov["scenarios"])} 类、benchmark {len(ov["benchmarks"])} 个；'
                  f'分维度分析的代表模型为 {e(rep("model"))}，代表 Harness 为 {e(rep("harness"))}。')
    share_dims = [stats["dimensions"][k]["title"] for k in DIM_ORDER
                  if stats["dimensions"][k].get("mode") == "share"]
    lift_line = (f'<p class="note"><b>错误构成与 lift：</b>{e("、".join(share_dims))}'
                 f'各对象采样的 benchmark 与轨迹数不同，失败率不具可比性，因此只比较错误构成。'
                 f'构成占比 = 该对象中某类错误的命中数 / 该对象全部识别错误；'
                 f'lift = 该对象中该类错误的占比 / 全体样本中该类错误的占比。'
                 f'lift > 1 表示这类错误在该对象上相对偏多，≥ 1.5 标 ▲，≤ 0.67 标 ▼。'
                 f'样本较少的对象 lift 波动较大，仅供参考。</p>') if share_dims else ""
    part3 = (f'<section><h2>三　数据口径与结果可靠性</h2>'
            #  f'<p class="ind">{e(scope)}</p><p class="note">{cover_line}</p>'
             f'<p class="ind">{e(scope)}</p><p class="note">{cover_line}</p>{lift_line}'
             f'<div class="strip">受检判定 <b>{num(q["checks_total"])}</b> 次　·　'
             f'命中 <b>{num(q["hit_total"])}</b> 条　·　'
             f'附带步骤证据 <b>{num(q["with_step_evidence"])}（{q["evidence_rate"]}%）</b>　·　'
             f'证据缺失 <b>{num(q["missing_evidence"])}</b> 条　·　'
             f'高置信（≥0.8）<b>{num(q["high_conf"])}（{q["high_conf_rate"]}%）</b>　·　'
             f'平均置信度 <b>{q["avg_conf"]:.2f}</b>　·　'
             f'分析器异常 <b>{num(q["analyzer_errors"])}</b> 条（未纳入统计）</div></section>')

    # ---------------- 四 分维度 ----------------
    dims = "".join(_dim_section(stats, draft, k, i, 4 + i, D) for i, k in enumerate(DIM_ORDER))
    part4 = f'<section><h2>四　分维度错误分析</h2>{dims}</section>'

    # ---------------- 五 横向对比 ----------------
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
            g = next((x for x in gs if hi and x["name"] == hi["name"]), None)
            cmp_rows.append([
                d["title"], num(len(gs)),
                (f'{hi["name"]}（偏离度 {hi["tvd"]}%；{clip(hi["over"]["name"], 12)} '
                 f'+{hi["over"]["pp"]}pp）') if hi else "-",
                (f'{lo["name"]}（偏离度 {lo["tvd"]}%）') if lo else "-（仅 1 个对象）",
                clip(hi["over"]["name"], 20) if hi and hi["over"]["name"] else "-",
                clip(type_phase.get(hi["over"]["name"], "-"), 18) if hi else "-"])
            continue
        hi = max(gs, key=lambda g: (g["rate"], g["hits"])) if gs else None
        lo = min(gs, key=lambda g: (g["rate"], g["hits"])) if gs else None
        cmp_rows.append([d["title"], num(len(gs)),
                         f'{hi["name"]}（{hi["rate"]}%）' if hi else "-",
                         f'{lo["name"]}（{lo["rate"]}%）' if lo else "-",
                         clip(hi["top_type"], 20) if hi else "-",
                         clip(hi["top_phase"], 18) if hi else "-"])
    cmp_tb = table(["维度", "对象", "偏离整体构成最大", "最接近整体构成", "最偏高错误类型", "该类型所属环节"],
                   cmp_rows, aligns=["left", "center", "left", "left", "left", "left"],
                   caption="表 7　三维度对照汇总") + (
        '<p class="note">偏离度 = ½·Σ|该对象各错误类型占比 − 全体占比|（0% 完全一致，100% 完全不重叠）；'
        f'pp 为该类型占比高出全体的百分点；识别错误 &lt;{CMP_MIN_HITS} 条的对象不参与排名。'
        '该口径反映错误构成的差异，不代表表现优劣。</p>')
    comp = "".join(f'<h3>5.{i + 1}　{e(c.get("title", ""))}</h3>'
                   f'<p class="ind">{e(clip(c.get("text", ""), D["cmp"]))}</p>'
                   for i, c in enumerate(draft.get("comparison", [])[:3]))
    part5 = f'<section><h2>五　横向对比</h2>{comp}{cmp_tb}</section>'

    # ---------------- 六 结论与建议 ----------------
    acts = table(["#", "建议事项", "重点内容", "责任方", "优先级"],
                 [[i + 1, a.get("item", "-"), clip(a.get("focus", "-"), 60),
                   a.get("owner", "-"), a.get("priority", "-")]
                  for i, a in enumerate(draft["conclusion"].get("actions", [])[:5])],
                 aligns=["center", "left", "left", "center", "center"], caption="表 8　后续优化建议")
    lims = "".join(f"<li>{e(clip(x, 90))}</li>" for x in draft.get("limitations", [])[:3])
    part6 = (f'<section><h2>六　综合结论与建议</h2>'
             f'<p class="ind">{e(clip(draft["conclusion"].get("text", ""), D["sum"]))}</p>'
             f'{acts}<h3>方法与数据局限</h3><ul class="lim">{lims}</ul></section>')

    # ---------------- 附录 ----------------
    appx = ""
    if D["keep_cases"] and stats["cases"]:
        rows = [[clip(c["id"], 26), clip(c["error_type"], 18),
                 f'{tag(c["primary"], side_color(c["primary"]))} / {e(clip(c["phase"], 16))}',
                 f'{c["conf"]:.2f}', len(c["hit_types"]),
                 clip(c["reason"] or "(未提供归因说明)", D["case_reason"])]
                for c in stats["cases"][:D["cases"]]]
        appx = (f'<section><h2>附录　典型失败案例摘要</h2>'
                + table(["案例", "主要错误类型", "归因域 / 环节", "置信", "命中", "证据驱动归因（摘录）"],
                        rows, aligns=["left", "left", "left", "right", "center", "left"],
                        caption=f'表 9　典型失败案例（按命中类数与置信度排序，共 {len(stats["cases"])} 条，'
                                f'列示 {len(rows)} 条）')
                + '</section>')

    src = (draft.get("_meta") or {}).get("source", "-")
    foot = (f'<div class="fn">本报告数值由轨迹分析流水线自动统计（与交互式诊断页同源同口径）；'
            f'叙述部分来源：{e(src)}，经人工复核，自动归因结论不替代人工判定。'
            f'完整错误类型清单、逐步证据与全部案例回溯见交互式诊断页。'
            f'生成时间：{e(stats["generated_at"])}　·　排版密度：{e(D["name"])}。</div>')

    return (f'<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">'
            f'<title>{e(meta["title"])}</title><style>{css}</style></head><body>'
            f'{head}{part1}{part2}{part3}{part4}{part5}{part6}{appx}{foot}</body></html>')


# =============================================================================
# HTML → PDF + 页数实测
# =============================================================================

def pdf_page_count(path: str) -> int | None:
    """优先用 pypdf, 退化为字节级正则; 都失败返回 None(跳过控页)。"""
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
                        raise FileNotFoundError("未找到 chrome/chromium/edge")
                    subprocess.run([exe, "--headless=new", "--disable-gpu", "--no-sandbox",
                                    "--no-pdf-header-footer",
                                    f"--print-to-pdf={os.path.abspath(pdf_path)}", f"file://{tmp}"],
                                   check=True, capture_output=True, timeout=180)
                else:
                    if not shutil.which("wkhtmltopdf"):
                        raise FileNotFoundError("未找到 wkhtmltopdf")
                    subprocess.run(["wkhtmltopdf", "--encoding", "utf-8", "--page-size", "A4",
                                    "--margin-top", "14mm", "--margin-bottom", "12mm",
                                    tmp, pdf_path], check=True, capture_output=True, timeout=180)
                os.unlink(tmp)
            else:
                continue
            print(f"[ok] PDF 引擎: {eng}")
            return eng
        except Exception as ex:
            print(f"[warn] 引擎 {eng} 不可用: {str(ex)[:160]}")
    return None


def export(stats: dict, draft: dict, pdf_out: str, *, engine="auto", title=None, org=None,
           keep_html=False, max_pages: int = MAX_PAGES, density: int | None = None) -> str | None:
    """用同一份 stats+draft 出 PDF; 自动降级密度直到页数 ≤ max_pages。"""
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
            print(f'[ok] 报告 HTML（{D["name"]}）: {html_path}')
            print("[ok] 已跳过 PDF 转换 (--engine none)，无法实测页数")
            return None

        if not html_to_pdf(html_text, pdf_out, engine):
            with open(html_path, "w", encoding="utf-8") as f:
                f.write(html_text)
            print("[err] 未找到可用 PDF 引擎, 已保留报告 HTML。安装其一即可:\n"
                  "      pip install playwright && playwright install chromium   (推荐, 中文最稳)\n"
                  "      pip install weasyprint\n"
                  f"      或浏览器打开 {html_path} 后 Ctrl+P 另存为 PDF")
            return None

        pages = pdf_page_count(pdf_out)
        last_pages = pages
        if pages is None:
            print(f'[warn] 无法读取页数（建议 pip install pypdf），已按 {D["name"]} 输出')
            break
        print(f'[ok] 排版密度 {D["name"]} → {pages} 页（上限 {max_pages}）')
        if pages <= max_pages:
            break
        if i == len(levels) - 1:
            print(f"[warn] 已用最紧密度仍为 {pages} 页；"
                  f"可减少 --data 输入、或调小 analysis_core.MAX_CASES / TOP_TYPES")
        else:
            print("[info] 超出上限, 自动降级到更紧密度重排…")

    if keep_html:
        with open(html_path, "w", encoding="utf-8") as f:
            f.write(html_text)
        print(f"[ok] 报告 HTML: {html_path}")
    print(f'[ok] PDF 已生成: {os.path.abspath(pdf_out)}'
          + (f'（{last_pages} 页）' if last_pages else ""))
    return os.path.abspath(pdf_out)


# =============================================================================
# CLI
# =============================================================================

def main() -> None:
    ap = argparse.ArgumentParser(description="生成智能体错误分析评测报告 PDF（紧凑版，默认 ≤10 页）")
    ap.add_argument("-d", "--data", nargs="+", required=True, help="分析结果目录或 JSON 文件(可多个)")
    ap.add_argument("-o", "--out", default="report_eval.pdf", help="输出 PDF 路径")
    ap.add_argument("--keep-html", action="store_true")
    ap.add_argument("--engine", default="auto",
                    choices=["auto", "playwright", "weasyprint", "chrome", "wkhtmltopdf", "none"])
    ap.add_argument("--title", help="覆盖报告标题")
    ap.add_argument("--max-pages", type=int, default=MAX_PAGES, help="页数上限(默认 10)")
    ap.add_argument("--density", type=int, choices=range(len(DENSITY)),
                    help="锁定排版密度档位(0 最宽松 / 3 最紧), 不自动降级")
    ap.add_argument("--count-mode", choices=["badcase", "issue"], default=core.COUNT_MODE)
    ap.add_argument("--dump-stats", help="导出统计 JSON")
    ap.add_argument("--dump-prompt", help="导出提示词后退出")
    ap.add_argument("--no-llm", action="store_true", help="不调用 API, 使用模板文字")
    ap.add_argument("--draft", help="文稿缓存路径(默认 输出目录/report_draft.json)")
    ap.add_argument("--from-draft", help="读取已有文稿渲染, 不调用 API")
    ap.add_argument("--refresh-llm", action="store_true", help="忽略缓存强制重新生成")
    ap.add_argument("--base-url", default=core.DEFAULT_LLM["base_url"])
    ap.add_argument("--api-key", default=core.DEFAULT_LLM["api_key"])
    ap.add_argument("--model", default=core.DEFAULT_LLM["model"])
    ap.add_argument("--no-json-mode", action="store_true")
    args = ap.parse_args()

    core.COUNT_MODE = args.count_mode
    out_dir = os.path.dirname(os.path.abspath(args.out)) or "."
    cache = args.draft or os.path.join(out_dir, core.DEFAULT_DRAFT_NAME)

    stats = core.build_stats(core.read_records(args.data, base=HERE))
    print(f'[ok] 统计完成: {stats["overview"]["records"]} 条轨迹 / '
          f'{stats["overview"]["total_hits"]} 条命中 / {stats["overview"]["error_types"]} 类错误')

    if args.dump_stats:
        with open(args.dump_stats, "w", encoding="utf-8") as f:
            json.dump(stats, f, ensure_ascii=False, indent=2)
        print(f"[ok] 统计已导出: {args.dump_stats}")
    if args.dump_prompt:
        with open(args.dump_prompt, "w", encoding="utf-8") as f:
            f.write("\n\n===== 分隔 =====\n\n".join(m["content"] for m in core.build_messages(stats)))
        print(f"[ok] 提示词已导出: {args.dump_prompt}")
        return

    draft = core.build_draft(stats, use_llm=not args.no_llm, from_draft=args.from_draft,
                             cache_path=cache, force=args.refresh_llm,
                             llm_cfg={"model": args.model, "base_url": args.base_url,
                                      "api_key": args.api_key, "json_mode": not args.no_json_mode})
    export(stats, draft, args.out, engine=args.engine, title=args.title,
           keep_html=args.keep_html, max_pages=args.max_pages, density=args.density)


if __name__ == "__main__":
    main()