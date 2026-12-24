"""Compile all completed GameBenchmark v3.x runs into a unified dual-track comparison board."""
import html
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def build_board():
    runs_dir = ROOT / "runs"
    rows = []
    if runs_dir.exists():
        for res_path in sorted(runs_dir.glob("*/result.json")):
            data = json.loads(res_path.read_text(encoding="utf-8"))
            data["_rel_report"] = f"runs/{res_path.parent.name}/report.html"
            audit_p = res_path.parent / "audited.json"
            if audit_p.is_file():
                data["_audit"] = json.loads(audit_p.read_text(encoding="utf-8"))
            rows.append(data)
    rows.sort(key=lambda r: (r["total_score"] is not None, r["raw_total"]), reverse=True)

    trs = []
    for idx, r in enumerate(rows, 1):
        eng = r["modules"]["engineering"]["points"]
        gs = r["modules"]["genre_special"]["points"]
        exp = r["modules"]["experience"]["points"]
        ps = r.get("probe_summary", {})
        top_iss = r["issues"][0]["title"] if r.get("issues") else "无明显缺陷"
        score_s = str(r["total_score"]) if r["total_score"] is not None else "待补证"
        track = r.get("track", "blackbox")
        tier = r.get("tier", 1)
        track_badge = (
            f"<span class='pill wb'>白盒 RSIGames-Play · T{tier}</span>"
            if track == "whitebox_rsi"
            else f"<span class='pill bb'>纯黑盒 · T{tier}</span>"
        )
        off = r.get("official_score")
        if off is not None and r["total_score"] is not None:
            diff = r["total_score"] - off
            sign = "+" if diff > 0 else ""
            off_s = f"{off} <span class='diff'>({sign}{diff})</span>"
        elif off is not None:
            off_s = str(off)
        else:
            off_s = "<span class='muted'>待评</span>"
        aud = r.get("_audit")
        if aud is None:
            aud_s = "<span class='muted'>MVP</span>"
        elif aud.get("passed"):
            aud_s = f"<span class='ok'>PASS ({aud.get('trace_rows',0)}步)</span>"
        else:
            aud_s = "<span class='fail'>FAIL</span>"
        trs.append(
            f"<tr><td>#{idx}</td>"
            f"<td><b>{html.escape(r['game_title'])}</b><br/><a href='{html.escape(r['url'])}' target='_blank' class='u'>{html.escape(r['url'])}</a></td>"
            f"<td>{track_badge}</td>"
            f"<td><span class='pill'>{html.escape(r['genre_label'])}</span></td>"
            f"<td class='sc'>{score_s}</td>"
            f"<td>{off_s}</td>"
            f"<td>{eng}/20</td><td>{gs}/40</td><td>{exp}/40</td>"
            f"<td>{r['coverage_weight']}%</td>"
            f"<td>FCP {ps.get('fcp_ms')}ms · FPS {ps.get('avg_fps')} · P95 {ps.get('raf_p95_ms')}ms · Audio {ps.get('audio_starts',0)} · Err {ps.get('console_errors',0)+ps.get('page_errors',0)}</td>"
            f"<td>{aud_s}</td>"
            f"<td>{html.escape(top_iss)}</td>"
            f"<td><a class='btn' href='{html.escape(r['_rel_report'])}'>查看报告</a></td></tr>"
        )

    doc = f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"/>
<title>GameBenchmark v3.2 · 实时分流双轨实测总榜</title>
<style>
  body{{margin:0;padding:28px;background:#0f172a;color:#e2e8f0;font:13px/1.6 -apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif}}
  .wrap{{max-width:1520px;margin:0 auto}}
  table{{width:100%;border-collapse:collapse;background:#1e293b;border:1px solid #334155;border-radius:12px;overflow:hidden}}
  th,td{{padding:10px 8px;border-top:1px solid #334155;text-align:left;vertical-align:top}}
  th{{background:#0b1220;color:#94a3b8;font-size:12px;border-top:none}}
  .sc{{font-size:22px;font-weight:800;color:#38bdf8}}
  .pill{{display:inline-block;padding:2px 8px;border-radius:999px;background:#0ea5e922;color:#7dd3fc;border:1px solid #0ea5e955;font-size:11px;white-space:nowrap}}
  .pill.bb{{background:#065f4633;color:#6ee7b7;border-color:#10b98166}}
  .pill.wb{{background:#581c8744;color:#d8b4fe;border-color:#a855f766}}
  .ok{{color:#34d399;font-weight:700}} .fail{{color:#f87171;font-weight:700}} .muted{{color:#64748b}}
  .diff{{color:#fbbf24;font-size:11px}}
  .u{{font-size:11px;color:#94a3b8;text-decoration:none}}
  .btn{{display:inline-block;padding:4px 9px;border-radius:6px;background:#38bdf8;color:#0f172a;font-weight:700;text-decoration:none;font-size:12px;white-space:nowrap}}
</style></head><body><div class="wrap">
<h1>GameBenchmark v3.2 · 实时分流双轨实测总榜（共 {len(rows)} 款）</h1>
<p style="color:#94a3b8">低实时品类走 <b>Track A 纯黑盒（物理无网隔离）</b> ｜ 高实时品类走 <b>Track B 白盒 RSIGames-Play 控制层（前置 30s 黑盒初检 + observe/act 适配器 + 跨局学习）</b> ｜ 统一 Layer 0 单会话探针 + GPT-6.3 Astra 9 大类动态盲评 + SHA-256 离线验真</p>
<table><thead><tr>
  <th>排名</th><th>游戏</th><th>执行轨道</th><th>动态品类路由</th><th>盲评总分</th><th>官网原分</th><th>工程</th><th>专项</th><th>体验</th><th>覆盖率</th><th>探针摘要</th><th>审计</th><th>首要缺陷</th><th>详情</th>
</tr></thead><tbody>{''.join(trs)}</tbody></table>
</div></body></html>"""
    out = ROOT / "board.html"
    out.write_text(doc, encoding="utf-8")
    print("Board updated:", out)


if __name__ == "__main__":
    build_board()
