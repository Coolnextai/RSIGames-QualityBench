"""Deterministic scorer, evidence verifier, and HTML/Markdown report renderer for GameBenchmark v3.0."""
import html
import json
import math
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parent
REPO_ROOT = SRC_DIR.parent
RUBRIC = json.loads((REPO_ROOT / "rubrics" / "rubric_v3.json").read_text(encoding="utf-8"))
CURVE = {int(k): float(v) for k, v in RUBRIC["grade_curve"].items()}


def _score_list(items_spec, graded_rows, max_points):
    by_id = {r["id"]: r for r in graded_rows}
    out = []
    used_w = 0.0
    earned_w = 0.0
    total_w = sum(it.get("weight", 1.0) for it in items_spec)
    for it in items_spec:
        w = float(it.get("weight", 1.0))
        row = by_id.get(it["id"], {"id": it["id"], "grade": None, "evidence": "未评", "refs": [], "suggestion": ""})
        g = row.get("grade")
        if g is not None:
            g = max(1, min(5, int(g)))
            pct = CURVE[g]
            used_w += w
            earned_w += w * pct
        else:
            pct = None
        out.append({
            "id": it["id"],
            "name": it["name"],
            "tier": it.get("tier", ""),
            "desc": it["desc"],
            "weight": w,
            "grade": g,
            "pct": round(pct * 100, 1) if pct is not None else None,
            "evidence": row.get("evidence", ""),
            "refs": row.get("refs", []),
            "suggestion": row.get("suggestion", ""),
        })
    if used_w > 0:
        norm_pct = earned_w / used_w
        pts = max_points * norm_pct
    else:
        norm_pct = 0.0
        pts = 0.0
    cov = used_w / total_w if total_w > 0 else 0.0
    return {
        "max_points": max_points,
        "points": round(pts, 2),
        "pct": round(norm_pct * 100, 1),
        "coverage": round(cov * 100, 1),
        "measured_weight": round(max_points * cov, 2),
        "items": out,
    }


def compute_score(
    review: dict,
    probe: dict,
    run_dir: Path,
    track: str = "blackbox",
    tier: int = 1,
    official_score: int | None = None,
    learning_summary: dict | None = None,
) -> dict:
    # 1. Verify evidence files exist & attach sha256 manifest
    manifest = probe.get("screenshots", {})
    valid_shots = set(manifest.keys())
    max_grade = 5 if tier >= 2 else 4

    def _cap_grades(rows):
        out = []
        for r in rows:
            rr = dict(r)
            if rr.get("grade") is not None:
                rr["grade"] = max(1, min(max_grade, int(rr["grade"])))
            out.append(rr)
        return out

    # 2. Engineering (20 pts)
    eng = _score_list(RUBRIC["engineering"], _cap_grades(review["engineering_grades"]), RUBRIC["module_weights"]["engineering"])

    # 3. Genre Mix & Dynamic Special Reviews (40 pts)
    raw_mix = [m for m in review["genre_mix"] if m["genre_id"] in RUBRIC["genres"] and m["share"] >= 0.199]
    raw_mix = raw_mix[:3]
    if not raw_mix:
        raw_mix = [{"genre_id": "general_fallback", "share": 1.0}]
    share_sum = sum(m["share"] for m in raw_mix)
    norm_mix = [{"genre_id": m["genre_id"], "share": round(m["share"] / share_sum, 4)} for m in raw_mix]
    # Ensure exact 1.0 sum on display
    if len(norm_mix) > 1:
        norm_mix[-1]["share"] = round(1.0 - sum(m["share"] for m in norm_mix[:-1]), 4)
    else:
        norm_mix[0]["share"] = 1.0

    reviews_by_genre = {r["genre_id"]: r for r in review["genre_reviews"]}
    genre_blocks = []
    b_weighted_pct = 0.0
    b_weighted_cov = 0.0
    for m in norm_mix:
        gid = m["genre_id"]
        share = m["share"]
        gspec = RUBRIC["genres"][gid]
        rev = reviews_by_genre.get(gid, {"genre_id": gid, "reviewer_note": "", "items": []})
        # Each of the 8 items has equal weight 1.0 inside its genre 0-100 scale
        g_score = _score_list(gspec["items"], _cap_grades(rev.get("items", [])), 100.0)
        contrib_pts = RUBRIC["module_weights"]["genre_special"] * share * (g_score["pct"] / 100.0)
        b_weighted_pct += share * g_score["pct"]
        b_weighted_cov += share * g_score["coverage"]
        genre_blocks.append({
            "genre_id": gid,
            "genre_name": gspec["name"],
            "share": share,
            "share_pct": round(share * 100, 1),
            "reviewer_note": rev.get("reviewer_note", ""),
            "genre_pct": g_score["pct"],
            "coverage": g_score["coverage"],
            "weighted_points": round(contrib_pts, 2),
            "items": g_score["items"],
        })

    genre_total_pts = round(RUBRIC["module_weights"]["genre_special"] * (b_weighted_pct / 100.0), 2)
    genre_measured_w = round(RUBRIC["module_weights"]["genre_special"] * (b_weighted_cov / 100.0), 2)

    # 4. Experience (40 pts)
    exp = _score_list(RUBRIC["experience"], _cap_grades(review["experience_grades"]), RUBRIC["module_weights"]["experience"])

    # 5. Grand Total & Coverage Gate
    total_measured_w = round(eng["measured_weight"] + genre_measured_w + exp["measured_weight"], 1)
    raw_total = eng["points"] + genre_total_pts + exp["points"]
    publishable = total_measured_w >= RUBRIC["min_coverage_weight"]
    final_total = int(round(raw_total)) if publishable else None

    # Validate screenshot refs
    ref_audit = {"valid": 0, "missing": []}
    def _audit_refs(refs):
        for r in refs:
            if r.startswith("probe:"):
                ref_audit["valid"] += 1
            elif r in valid_shots or (run_dir / "shots" / r).exists():
                ref_audit["valid"] += 1
            else:
                ref_audit["missing"].append(r)

    for row in eng["items"] + exp["items"]:
        _audit_refs(row["refs"])
    for gb in genre_blocks:
        for row in gb["items"]:
            _audit_refs(row["refs"])
    for iss in review.get("issues", []):
        _audit_refs(iss.get("refs", []))

    return {
        "benchmark_version": "3.2",
        "track": track,
        "tier": tier,
        "official_score": official_score,
        "learning_summary": learning_summary,
        "url": probe["url"],
        "game_title": review["game_title"],
        "evaluated_at": probe["started_at"],
        "duration_sec": probe.get("total_duration_sec", 0),
        "play_steps": probe.get("play_steps", 0),
        "is_hybrid": len(genre_blocks) > 1,
        "genre_label": " + ".join(f"{g['genre_name']} {int(round(g['share_pct']))}%" for g in genre_blocks),
        "genre_rationale": review["genre_rationale"],
        "summary": review["summary"],
        "player_verdict": review["player_verdict"],
        "ai_limitations": review["ai_limitations"],
        "status": "已评分" if publishable else "待补证",
        "total_score": final_total,
        "raw_total": round(raw_total, 2),
        "coverage_weight": total_measured_w,
        "modules": {
            "engineering": eng,
            "genre_special": {
                "max_points": RUBRIC["module_weights"]["genre_special"],
                "points": genre_total_pts,
                "pct": round(b_weighted_pct, 1),
                "coverage": round(b_weighted_cov, 1),
                "measured_weight": genre_measured_w,
                "blocks": genre_blocks,
            },
            "experience": exp,
        },
        "issues": review.get("issues", []),
        "probe_summary": probe.get("summary", {}),
        "evidence_manifest": manifest,
        "ref_audit": ref_audit,
    }


def _esc(s):
    return html.escape(str(s or ""))


def _grade_badge(g):
    if g is None:
        return '<span class="badge na">N/A</span>'
    cls = {1: "g1", 2: "g2", 3: "g3", 4: "g4", 5: "g5"}.get(g, "na")
    return f'<span class="badge {cls}">{g} 级 ({int(CURVE[g]*100)}%)</span>'


def render_html(result: dict, run_dir: Path) -> str:
    eng = result["modules"]["engineering"]
    gs = result["modules"]["genre_special"]
    exp = result["modules"]["experience"]
    ps = result["probe_summary"]

    def render_rows(items):
        trs = []
        for it in items:
            refs_html = " ".join(
                f'<a class="ref" href="shots/{_esc(r)}">{_esc(r)}</a>' if not r.startswith("probe:") and (run_dir / "shots" / r).exists()
                else f'<span class="ref probe">{_esc(r)}</span>'
                for r in it["refs"]
            )
            trs.append(
                f"<tr><td><b>{_esc(it['id'])}</b> {_esc(it['name'])}"
                f"{(' <span class=\"tier\">'+_esc(it['tier'])+'</span>') if it.get('tier') else ''}"
                f"<div class='desc'>{_esc(it['desc'])}</div></td>"
                f"<td>{_grade_badge(it['grade'])}</td>"
                f"<td>{_esc(it['evidence'])}<div class='refs'>{refs_html}</div></td>"
                f"<td>{_esc(it['suggestion'])}</td></tr>"
            )
        return "\n".join(trs)

    genre_sections = []
    for gb in gs["blocks"]:
        genre_sections.append(f"""
        <div class="card">
          <div class="card-head">
            <h3>品类专项 Reviewer：{ _esc(gb['genre_name']) }（占比 {gb['share_pct']}% · 专项得分 {gb['genre_pct']}/100 · 折算 {gb['weighted_points']} / {round(40*gb['share'],1)} 分）</h3>
          </div>
          <p class="note">{_esc(gb['reviewer_note'])}</p>
          <table>
            <thead><tr><th style="width:24%">指标</th><th style="width:13%">等级</th><th style="width:38%">实测证据</th><th style="width:25%">优化建议</th></tr></thead>
            <tbody>{render_rows(gb['items'])}</tbody>
          </table>
        </div>""")

    issues_html = []
    for iss in result["issues"]:
        sev = iss["severity"]
        refs = " ".join(
            f'<a class="ref" href="shots/{_esc(r)}">{_esc(r)}</a>' if not r.startswith("probe:") and (run_dir / "shots" / r).exists()
            else f'<span class="ref probe">{_esc(r)}</span>'
            for r in iss.get("refs", [])
        )
        issues_html.append(f"""
        <div class="issue {sev.lower()}">
          <div class="issue-title"><span class="sev {sev.lower()}">{sev}</span> <b>{_esc(iss['title'])}</b></div>
          <p>{_esc(iss['detail'])}</p>
          <p class="fix"><b>建议改法：</b>{_esc(iss['fix'])}</p>
          <div class="refs">{refs}</div>
        </div>""")

    video_card = ""
    if (run_dir / "recording.mp4").is_file():
        video_card = """
  <div class="card">
    <h3>AI 实测全程录屏（含实时悬浮窗）</h3>
    <video controls preload="metadata" style="width:100%;border-radius:10px;background:#000" src="recording.mp4"></video>
  </div>"""

    shots_gallery = []
    for fname, meta in sorted(result["evidence_manifest"].items()):
        shots_gallery.append(
            f'<figure><a href="shots/{_esc(fname)}" target="_blank"><img src="shots/{_esc(fname)}" loading="lazy"/></a>'
            f'<figcaption><b>{_esc(fname)}</b><br/>{_esc(meta.get("label",""))}<br/><code>{meta.get("sha256","")[:10]}</code></figcaption></figure>'
        )

    score_disp = f"{result['total_score']}" if result["total_score"] is not None else "待补证"
    track_val = result.get("track", "blackbox")
    tier_val = result.get("tier", 1)
    track_label = (
        f"Track B · 白盒 RSIGames-Play (Tier {tier_val})"
        if track_val == "whitebox_rsi"
        else f"Track A · 纯黑盒 (Tier {tier_val})"
    )
    off = result.get("official_score")
    off_badge = ""
    if off is not None and result["total_score"] is not None:
        diff = result["total_score"] - off
        sign = "+" if diff > 0 else ""
        off_badge = f'<div style="color:#fbbf24;font-size:12px;margin-top:4px">官网原分 {off}（差值 {sign}{diff}）</div>'
    elif off is not None:
        off_badge = f'<div style="color:#fbbf24;font-size:12px;margin-top:4px">官网原分 {off}</div>'
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"/>
<title>{_esc(result['game_title'])} · GameBenchmark v3.4 评测报告</title>
<style>
  :root {{ --bg:#0f172a; --card:#1e293b; --line:#334155; --txt:#e2e8f0; --muted:#94a3b8; --acc:#38bdf8; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; padding:28px; background:var(--bg); color:var(--txt); font:14px/1.6 -apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif; }}
  .wrap {{ max-width:1200px; margin:0 auto; }}
  .hero {{ display:flex; gap:24px; align-items:center; justify-content:space-between; background:linear-gradient(135deg,#1e293b,#0f172a); border:1px solid var(--line); border-radius:16px; padding:24px; margin-bottom:20px; }}
  .score-box {{ text-align:center; min-width:150px; background:#0b1220; border:2px solid var(--acc); border-radius:14px; padding:16px 20px; }}
  .score-num {{ font-size:48px; font-weight:800; color:var(--acc); line-height:1.1; }}
  .pill {{ display:inline-block; padding:3px 10px; border-radius:999px; background:#0ea5e922; color:#7dd3fc; border:1px solid #0ea5e955; font-size:12px; margin-right:6px; }}
  .grid3 {{ display:grid; grid-template-columns:repeat(3,1fr); gap:14px; margin-bottom:20px; }}
  .stat {{ background:var(--card); border:1px solid var(--line); border-radius:12px; padding:14px 16px; }}
  .stat h4 {{ margin:0 0 6px; color:var(--muted); font-size:12px; text-transform:uppercase; }}
  .stat .v {{ font-size:24px; font-weight:700; }}
  .card {{ background:var(--card); border:1px solid var(--line); border-radius:14px; padding:18px 20px; margin-bottom:18px; }}
  .card h3 {{ margin:0 0 10px; font-size:16px; }}
  table {{ width:100%; border-collapse:collapse; margin-top:8px; }}
  th,td {{ border-top:1px solid var(--line); padding:10px 8px; text-align:left; vertical-align:top; }}
  th {{ color:var(--muted); font-size:12px; border-top:none; }}
  .desc {{ color:var(--muted); font-size:12px; margin-top:2px; }}
  .badge {{ display:inline-block; padding:2px 8px; border-radius:6px; font-size:12px; font-weight:600; white-space:nowrap; }}
  .g1 {{ background:#7f1d1d; color:#fecaca; }} .g2 {{ background:#78350f; color:#fde68a; }}
  .g3 {{ background:#1e3a8a; color:#bfdbfe; }} .g4 {{ background:#065f46; color:#a7f3d0; }}
  .g5 {{ background:#4c1d95; color:#ddd6fe; }} .na {{ background:#334155; color:#cbd5e1; }}
  .tier {{ font-size:11px; color:#93c5fd; background:#1d4ed833; padding:1px 6px; border-radius:4px; }}
  .refs {{ margin-top:6px; display:flex; flex-wrap:wrap; gap:4px; }}
  .ref {{ font-size:11px; color:#7dd3fc; background:#0c4a6e55; padding:1px 6px; border-radius:4px; text-decoration:none; }}
  .ref.probe {{ color:#fde68a; background:#78350f55; }}
  .issue {{ border-left:4px solid #64748b; background:#0f172a88; padding:12px 14px; border-radius:8px; margin-bottom:10px; }}
  .issue.p0 {{ border-color:#ef4444; }} .issue.p1 {{ border-color:#f59e0b; }} .issue.p2 {{ border-color:#38bdf8; }}
  .sev {{ display:inline-block; padding:1px 6px; border-radius:4px; font-size:11px; font-weight:700; margin-right:6px; }}
  .sev.p0 {{ background:#ef4444; color:#fff; }} .sev.p1 {{ background:#f59e0b; color:#111; }} .sev.p2 {{ background:#38bdf8; color:#111; }}
  .gallery {{ display:grid; grid-template-columns:repeat(auto-fill,minmax(220px,1fr)); gap:12px; }}
  figure {{ margin:0; background:#0b1220; border:1px solid var(--line); border-radius:10px; overflow:hidden; }}
  figure img {{ width:100%; height:135px; object-fit:cover; display:block; }}
  figcaption {{ padding:8px; font-size:11px; color:var(--muted); }}
  .note {{ color:#cbd5e1; margin:4px 0 10px; }}
</style></head>
<body><div class="wrap">
  <div class="hero">
    <div>
      <div>
        <span class="pill">GameBenchmark v3.4 · {_esc(track_label)}</span>
        <span class="pill">{_esc(result['genre_label'])}</span>
        <span class="pill">覆盖率 {result['coverage_weight']}%</span>
      </div>
      <h1 style="margin:10px 0 6px">{_esc(result['game_title'])}</h1>
      <div style="color:var(--muted);margin-bottom:10px"><a href="{_esc(result['url'])}" style="color:#7dd3fc" target="_blank">{_esc(result['url'])}</a></div>
      <p style="margin:0">{_esc(result['summary'])}</p>
      <p class="desc" style="margin-top:8px"><b>品类划分依据：</b>{_esc(result['genre_rationale'])}</p>
    </div>
    <div class="score-box">
      <div class="score-num">{score_disp}</div>
      <div style="color:var(--muted);font-size:12px">{_esc(result['status'])} · 满分 100</div>
      <div style="color:var(--muted);font-size:11px;margin-top:4px">精确 {result['raw_total']} 分</div>
      {off_badge}
    </div>
  </div>

  <div class="grid3">
    <div class="stat"><h4>模块 A · 工程底座</h4><div class="v">{eng['points']} / 20</div><div class="desc">折合 {eng['pct']}% · 加载 FCP {ps.get('fcp_ms')}ms · P95 {ps.get('raf_p95_ms')}ms · 报错 {ps.get('console_errors',0)}+{ps.get('page_errors',0)}</div></div>
    <div class="stat"><h4>模块 B · 动态品类专项</h4><div class="v">{gs['points']} / 40</div><div class="desc">加权 {gs['pct']}% · {_esc(result['genre_label'])}</div></div>
    <div class="stat"><h4>模块 C · 视听与体验</h4><div class="v">{exp['points']} / 40</div><div class="desc">折合 {exp['pct']}% · 音频触发 {ps.get('audio_starts',0)} 次（WebAudio+HTMLAudio）· 峰值 {ps.get('audio_peak',0)}</div></div>
  </div>

  {video_card}
  <div class="card">
    <h3>玩家总评 & AI 局限说明</h3>
    <p>{_esc(result['player_verdict'])}</p>
    <p class="desc"><b>本轮黑盒实测局限（不甩锅给游戏）：</b>{_esc(result['ai_limitations'])}</p>
  </div>

  <div class="card">
    <h3>Top 缺陷与改进建议（共 {len(result['issues'])} 条）</h3>
    {''.join(issues_html) or '<p class="desc">本轮未检出明显缺陷。</p>'}
  </div>

  <div class="card">
    <h3>模块 A · 共通工程与技术底座（{eng['points']} / 20 分 · Layer 0 W3C 探针）</h3>
    <table><thead><tr><th style="width:24%">指标</th><th style="width:13%">等级</th><th style="width:38%">实测证据</th><th style="width:25%">建议</th></tr></thead>
    <tbody>{render_rows(eng['items'])}</tbody></table>
  </div>

  {''.join(genre_sections)}

  <div class="card">
    <h3>模块 C · 通用视听与体验价值（{exp['points']} / 40 分）</h3>
    <table><thead><tr><th style="width:24%">指标</th><th style="width:13%">等级</th><th style="width:38%">实测证据</th><th style="width:25%">建议</th></tr></thead>
    <tbody>{render_rows(exp['items'])}</tbody></table>
  </div>

  <div class="card">
    <h3>实拍关键帧证据墙（共 {len(result['evidence_manifest'])} 张）</h3>
    <div class="gallery">{''.join(shots_gallery)}</div>
  </div>
</div></body></html>"""


def render_markdown(result: dict) -> str:
    eng = result["modules"]["engineering"]
    gs = result["modules"]["genre_special"]
    exp = result["modules"]["experience"]
    lines = [
        f"# {result['game_title']} · GameBenchmark v3.0 实测报告",
        "",
        f"- **链接**：{result['url']}",
        f"- **品类路由**：{result['genre_label']}（{'跨界加权' if result['is_hybrid'] else '单品类'}）",
        f"- **最终总分**：**{result['total_score']} / 100**（精确 `{result['raw_total']}`，状态：{result['status']}，有效权重覆盖 `{result['coverage_weight']}%`）",
        f"- **分块得分**：工程底座 `{eng['points']}/20` ｜ 品类专项 `{gs['points']}/40` ｜ 视听体验 `{exp['points']}/40`",
        f"- **一句话总评**：{result['summary']}",
        f"- **品类依据**：{result['genre_rationale']}",
        "",
        "## 品类专项拆分",
    ]
    for gb in gs["blocks"]:
        lines.append(f"- **{gb['genre_name']}**（占比 `{gb['share_pct']}%`）：专项得分 `{gb['genre_pct']}/100` → 折算 `{gb['weighted_points']}` 分。{gb['reviewer_note']}")
    lines += ["", "## Top 缺陷与建议"]
    for iss in result["issues"]:
        lines.append(f"- **[{iss['severity']}] {iss['title']}**：{iss['detail']} → 改法：{iss['fix']}（证据：`{', '.join(iss.get('refs', []))}`）")
    lines += ["", f"## 玩家视角结论\n{result['player_verdict']}", "", f"## 本轮 AI 黑盒局限\n{result['ai_limitations']}"]
    return "\n".join(lines)
