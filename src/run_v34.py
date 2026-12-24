"""GameBenchmark v3.4 Unified Runner & Board Builder.

Single objective split criterion:
- Readable source code -> Track B (Codex auto-generated & self-tested RSIGames-Play control layer)
- No readable source code -> Track A (physical no-network Black-Box)
- Non-web native download page -> Archived as non_web

Outputs clean v3.4 runs into runs_v34/ and refreshes board_v34.html.
"""
import argparse
import html
import json
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from adapter_factory import build_and_verify_adapter
from audit_v3 import verify_run_v34
from detect_track import detect_and_prepare_source
from run_v32 import CODEX_BIN, VENV_PY, build_codex_env, call_codex_blind_reviewer
from scorer import compute_score, render_html, render_markdown

SRC_DIR = Path(__file__).resolve().parent
REPO_ROOT = SRC_DIR.parent
RUNS_V34 = REPO_ROOT / "runs_v34"
CATALOG_PATH = (
    REPO_ROOT / "games_catalog.json"
    if (REPO_ROOT / "games_catalog.json").exists()
    else REPO_ROOT / "examples" / "games_catalog.example.json"
)


def build_board_v34():
    RUNS_V34.mkdir(parents=True, exist_ok=True)
    rows = []
    skipped = []
    for res_path in sorted(RUNS_V34.glob("*/result.json")):
        data = json.loads(res_path.read_text(encoding="utf-8"))
        data["_rel_report"] = f"runs_v34/{res_path.parent.name}/report.html"
        aud_p = res_path.parent / "audited.json"
        if aud_p.is_file():
            data["_audit"] = json.loads(aud_p.read_text(encoding="utf-8"))
        if data.get("status") == "非网页跳过":
            skipped.append(data)
        else:
            rows.append(data)
    rows.sort(key=lambda r: (r.get("total_score") is not None, r.get("raw_total", 0)), reverse=True)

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
            f"<span class='pill wb'>Track B · 白盒 RSIGames-Play</span>"
            if track == "whitebox_rsi"
            else f"<span class='pill bb'>Track A · 纯黑盒</span>"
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
        aud = r.get("_audit") or {}
        aud_s = "<span class='ok'>PASS</span>" if aud.get("passed") else "<span class='fail'>FAIL</span>"
        gpu_short = "Metal" if "metal" in str(ps.get("gpu_renderer", "")).lower() else ("SW!" if "swiftshader" in str(ps.get("gpu_renderer", "")).lower() else "—")
        trs.append(
            f"<tr><td>#{idx}</td>"
            f"<td><b>{html.escape(r['game_title'])}</b><br/><a href='{html.escape(r['url'])}' target='_blank' class='u'>{html.escape(r['url'])}</a></td>"
            f"<td>{track_badge}</td>"
            f"<td><span class='pill'>{html.escape(r['genre_label'])}</span></td>"
            f"<td class='sc'>{score_s}</td>"
            f"<td>{off_s}</td>"
            f"<td>{eng}/20</td><td>{gs}/40</td><td>{exp}/40</td>"
            f"<td>{r['coverage_weight']}%</td>"
            f"<td>{gpu_short} · FCP {ps.get('fcp_ms')}ms · FPS {ps.get('avg_fps')} · P95 {ps.get('raf_p95_ms')}ms · Audio {ps.get('audio_starts',0)} · Err {ps.get('console_errors',0)+ps.get('page_errors',0)}</td>"
            f"<td>{aud_s}</td>"
            f"<td>{html.escape(top_iss)}</td>"
            f"<td><a class='btn' href='{html.escape(r['_rel_report'])}'>查看报告</a></td></tr>"
        )

    skip_html = ""
    if skipped:
        items = "".join(f"<li><b>{html.escape(s['game_title'])}</b> ({html.escape(s['url'])}) — {html.escape(s.get('summary',''))}</li>" for s in skipped)
        skip_html = f"<div style='margin-top:18px;padding:14px 18px;background:#1e293b;border:1px solid #334155;border-radius:10px'><b>非网页游戏归档（{len(skipped)} 款）：</b><ul>{items}</ul></div>"

    doc = f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"/>
<title>GameBenchmark v3.4 · Coolnext 官网全量实测总榜</title>
<style>
  body{{margin:0;padding:28px;background:#0f172a;color:#e2e8f0;font:13px/1.6 -apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif}}
  .wrap{{max-width:1540px;margin:0 auto}}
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
<h1>GameBenchmark v3.4 · Coolnext 官网全量盲测总榜（已完成 {len(rows)} 款）</h1>
<p style="color:#94a3b8">唯一分流标准：<b>能否获取可读源码</b>（有明文源码 → <b>Track B 白盒 RSIGames-Play 全自动工厂</b>；无可读源码 → <b>Track A 纯黑盒无网隔离</b>）｜ Apple Metal 硬件 GPU 单会话探针 ｜ GPT-6.3 Astra 动态 9 大类盲评</p>
<table><thead><tr>
  <th>排名</th><th>游戏</th><th>执行轨道</th><th>动态品类路由</th><th>v3.4 盲评分</th><th>官网原分</th><th>工程</th><th>专项</th><th>体验</th><th>覆盖率</th><th>探针摘要</th><th>校验</th><th>首要缺陷</th><th>详情</th>
</tr></thead><tbody>{''.join(trs)}</tbody></table>
{skip_html}
</div></body></html>"""
    out = REPO_ROOT / "board_v34.html"
    out.write_text(doc, encoding="utf-8")
    print("Board v3.4 updated:", out, flush=True)


def run_blackbox_core(url: str, slug: str, run_dir: Path, tier: int, timeout_sec: int, model: str, extra_note: str = ""):
    run_dir.mkdir(parents=True, exist_ok=True)
    log_out = run_dir / "session_daemon.log"
    daemon_cmd = [
        str(VENV_PY),
        str(SRC_DIR / "gb_session.py"),
        url,
        "--run-dir", str(run_dir),
        "--slug", slug,
        "--track", "blackbox",
        "--model", model,
        "--tier", str(tier),
        "--max-idle", str(timeout_sec + 120),
    ]
    daemon_f = log_out.open("w", encoding="utf-8")
    daemon = subprocess.Popen(daemon_cmd, stdout=daemon_f, stderr=subprocess.STDOUT)

    ready_file = run_dir / "ipc" / "ready.json"
    deadline = time.time() + 65
    while time.time() < deadline:
        if ready_file.is_file():
            break
        if daemon.poll() is not None:
            daemon_f.close()
            raise RuntimeError(f"gb_session exited early:\n{log_out.read_text(encoding='utf-8')[-600:]}")
        time.sleep(0.3)
    if not ready_file.is_file():
        daemon.terminate()
        daemon_f.close()
        raise RuntimeError("gb_session did not become ready within 65s")

    playlog_path = run_dir / "playlog.md"
    play_prompt = (
        "你是 GameBenchmark v3.4（Track A · 纯黑盒物理无网隔离）零先验游戏实测玩家。\n"
        "【硬性安全规则】\n"
        "- 当前目录无外网权限，严禁试图访问外网或查找源码，只能像真实人类玩家一样通过 `python3 gb_ctl.py ...` 与浏览器交互，并通过 view_image 查看 `ipc/latest.png`。\n\n"
        "【可用命令】\n"
        "- `python3 gb_ctl.py observe [备注]`：截当前 1280x720 画面到 `ipc/latest.png`，返回可见按钮坐标、可见文本与实时探针（FPS/Audio/Errors）。\n"
        "- `python3 gb_ctl.py click X Y [等待ms]` / `dblclick X Y` / `move X Y` / `drag X1 Y1 X2 Y2 [ms]`\n"
        "- `python3 gb_ctl.py key KeyName [按住ms]` / `keys_hold KeyW,KeyD [ms]` / `type \"文本\"` / `wheel DY`\n"
        "- `python3 gb_ctl.py burst_click X Y` 或 `burst_key KeyName`：对关键战斗/结算/碰撞瞬间执行 120ms 5帧连拍。\n"
        "- `python3 gb_ctl.py wait MS` / `reload` / `finish`（收尾并抓拍 1920/390 多分辨率布局）。\n\n"
        "【实测任务目标（请充分利用 10~12 分钟预算，不要点两下就草草收尾！）】\n"
        "1. 先 `python3 gb_ctl.py observe 初始观察` 并 view_image 看 `ipc/latest.png`，如实记录前 30 秒上手体验。\n"
        "2. 自主进门、过教程，认真玩通核心玩法循环（至少推进多回合/多波次/多关卡/完整一局或明确阶段里程碑）；如果遇到实时动作/射击/竞速，尽量用 `keys_hold` / `burst_key` / `click` 体验核心操作并客观区分「AI 操控受限」与「游戏本身问题」。\n"
        "3. 在最关键交互/战斗/结算瞬间使用 1~2 次 `burst_click` 或 `burst_key` 留下连拍证据。\n"
        "4. 额外测试至少 1 次反向/容错操作与 1 次 `python3 gb_ctl.py reload` 校验重开洁净度。\n"
        "5. 结束游玩前必须执行 `python3 gb_ctl.py finish`。\n"
        "6. 将详实、客观、带具体截图编号的中文实录写入 `playlog.md`（包含：30s上手、核心流程、策略与难度体验、缺陷与截图编号、以及 `AI 自身局限`）。\n"
    )
    codex_out = run_dir / "codex_play_lastmsg.txt"
    codex_cmd = [
        CODEX_BIN, "exec", "-C", str(run_dir), "-m", model,
        "-c", 'model_reasoning_effort="low"',
        "-c", "mcp_servers.pencil.enabled=false",
        "-c", "mcp_servers.node_repl.enabled=false",
        "-s", "workspace-write", "--ephemeral", "--skip-git-repo-check",
        "-o", str(codex_out), "-",
    ]
    print(f"[v3.4] Track A Black-Box playing {slug} (cap={timeout_sec}s)...", flush=True)
    t0 = time.time()
    try:
        proc = subprocess.run(codex_cmd, input=play_prompt, text=True, capture_output=True, timeout=timeout_sec, env=build_codex_env())
        print(f"[v3.4] Track A play done in {time.time()-t0:.1f}s rc={proc.returncode}", flush=True)
        (run_dir / "codex_play_stderr.log").write_text(proc.stderr[-6000:], encoding="utf-8")
    except subprocess.TimeoutExpired:
        print(f"[v3.4] Track A play hit wall-clock cap ({timeout_sec}s), sealing gracefully.", flush=True)

    if daemon.poll() is None:
        try:
            subprocess.run([sys.executable, str(run_dir / "gb_ctl.py"), "finish"], cwd=str(run_dir), timeout=25, capture_output=True)
        except Exception:
            pass
        try:
            # Allow a full-length recording to flush and encode after play ends.
            daemon.wait(timeout=max(180, timeout_sec))
        except subprocess.TimeoutExpired:
            daemon.terminate()
            daemon.wait(timeout=10)
    daemon_f.close()

    if not playlog_path.is_file():
        txt = codex_out.read_text(encoding="utf-8") if codex_out.is_file() else "（玩家未生成 playlog.md）"
        playlog_path.write_text(txt, encoding="utf-8")
    if extra_note:
        playlog_path.write_text(playlog_path.read_text(encoding="utf-8") + f"\n\n## 轨道回退说明\n{extra_note}\n", encoding="utf-8")


def run_game_v34(entry: dict, model: str = "gpt-6.3-astra", timeout_bb: int = 660, ep_sec: int = 65) -> tuple[Path, dict]:
    slug = entry["slug"]
    url = entry["url"]
    official = entry.get("official_score")
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")

    if entry.get("non_web"):
        run_dir = RUNS_V34 / f"{ts}_{slug}_non_web"
        run_dir.mkdir(parents=True, exist_ok=True)
        res = {
            "benchmark_version": "3.4",
            "track": "non_web",
            "tier": 0,
            "official_score": official,
            "url": url,
            "game_title": entry["title"],
            "status": "非网页跳过",
            "total_score": None,
            "raw_total": 0,
            "coverage_weight": 0,
            "genre_label": "非网页客户端",
            "summary": entry.get("note", "非网页客户端下载落地页，无浏览器试玩入口"),
            "issues": [],
        }
        (run_dir / "result.json").write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
        build_board_v34()
        return run_dir, res

    # Step 1: Deterministic source-readability routing
    src_dir = REPO_ROOT / "sources_v34" / slug
    det = detect_and_prepare_source(url, src_dir, github_repo=entry.get("github_repo"), non_web=False)
    track = det["track"]
    print(f"[v3.4] {slug} -> detect_track={track} ({det['reason']})", flush=True)

    actual_track = track
    fallback_note = ""
    run_dir = RUNS_V34 / f"{ts}_{slug}_{track}"
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "track_detect.json").write_text(json.dumps(det, ensure_ascii=False, indent=2), encoding="utf-8")

    if track == "whitebox_rsi":
        factory_dir = run_dir / "adapter_factory"
        fac = build_and_verify_adapter(url, slug, src_dir, factory_dir, max_fix_rounds=2, model=model)
        if fac.get("ok"):
            rsi_cmd = [
                str(VENV_PY), str(SRC_DIR / "rsi_web_host.py"), url,
                "--run-dir", str(run_dir),
                "--slug", slug,
                "--model", model,
                "--bridge", fac["bridge"],
                "--adapter", fac["adapter"],
                "--episodes", "2",
                "--episode-sec", str(ep_sec),
                "--tick-ms", "60",
                "--tier", "2",
                "--settle-ms", "2200",
            ]
            if fac.get("route_patch"):
                rsi_cmd.extend(["--route-patch", fac["route_patch"]])
            print(f"[v3.4] Running Track B RSIGames-Play 2 episodes for {slug}...", flush=True)
            subprocess.run(rsi_cmd, check=True, timeout=ep_sec * 2 + 160)
        else:
            actual_track = "blackbox"
            fallback_note = fac.get("reason", "Track B adapter selftest did not pass; fell back to Track A Black-Box.")
            run_blackbox_core(url, slug, run_dir, tier=2, timeout_sec=timeout_bb, model=model, extra_note=fallback_note)
    else:
        run_blackbox_core(url, slug, run_dir, tier=2, timeout_sec=timeout_bb, model=model)

    # Step 2: Independent Blind Astra 9-Genre Reviewer + Deterministic Scorer + Lightweight Verification
    probe_data = json.loads((run_dir / "probe_metrics.json").read_text(encoding="utf-8"))
    playlog_text = (run_dir / "playlog.md").read_text(encoding="utf-8") if (run_dir / "playlog.md").is_file() else ""

    review_raw = call_codex_blind_reviewer(run_dir, probe_data, playlog_text, track=actual_track, tier=2, model=model)
    result = compute_score(
        review_raw, probe_data, run_dir,
        track=actual_track, tier=2, official_score=official,
        learning_summary=probe_data.get("learning_feedback"),
    )
    result["benchmark_version"] = "3.4"
    result["track_detected"] = track
    result["fallback_note"] = fallback_note
    (run_dir / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    (run_dir / "report.html").write_text(render_html(result, run_dir), encoding="utf-8")
    (run_dir / "report.md").write_text(render_markdown(result), encoding="utf-8")

    audit = verify_run_v34(run_dir)
    build_board_v34()
    ps = result.get("probe_summary", {})
    print(
        f"[v3.4] DONE {slug} [{actual_track}] | {result['genre_label']} | "
        f"Score={result['total_score']} ({result['raw_total']}) vs Official={official} | "
        f"Cov={result['coverage_weight']}% | FPS={ps.get('avg_fps')} Audio={ps.get('audio_starts')} Err={ps.get('console_errors',0)}+{ps.get('page_errors',0)} | "
        f"Check={'PASS' if audit['passed'] else 'FAIL'} | Report={run_dir / 'report.html'}",
        flush=True,
    )
    return run_dir, result


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--slug", required=True, help="Slug from games_catalog.json")
    ap.add_argument("--timeout-bb", type=int, default=660)
    ap.add_argument("--ep-sec", type=int, default=65)
    ap.add_argument("--model", default="gpt-6.3-astra")
    a = ap.parse_args()
    cat = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    matches = [x for x in cat if x["slug"] == a.slug]
    if not matches:
        print(f"Slug not found in catalog: {a.slug}", file=sys.stderr)
        sys.exit(2)
    run_game_v34(matches[0], model=a.model, timeout_bb=a.timeout_bb, ep_sec=a.ep_sec)
