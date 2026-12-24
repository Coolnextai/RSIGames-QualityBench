"""Unified GameBenchmark v3.2 Orchestrator: Track A (Black-Box) & Track B (White-Box RSIGames-Play).

Handles:
- Auto-detecting macOS system proxy (scutil --proxy) for reliable Codex CLI connectivity
- Launching single-session Playwright supervisor (gb_session.py or rsi_web_host.py)
- Running sandboxed Codex CLI black-box gameplay (Track A) or RSIGames-Play control layer (Track B)
- Invoking independent blind read-only GPT-6.3 Astra Dynamic 9-Genre Reviewer (ZERO official score leakage)
- Running deterministic scorer.py + fail-closed audit_v3.py + board refresh render_board.py
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from audit_v3 import verify_run
from render_board import build_board
from scorer import RUBRIC, compute_score, render_html, render_markdown

SRC_DIR = Path(__file__).resolve().parent
REPO_ROOT = SRC_DIR.parent
VENV_PY = Path(os.environ.get("QUALITYBENCH_PYTHON", sys.executable))
CODEX_BIN = (
    "/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex"
    if Path("/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex").exists()
    else (shutil.which("codex") or "codex")
)


def build_codex_env() -> dict:
    env = os.environ.copy()
    if not env.get("HTTPS_PROXY") and not env.get("https_proxy"):
        try:
            out = subprocess.check_output(["scutil", "--proxy"], text=True, timeout=3)
            m_en = re.search(r"HTTPSEnable\s*:\s*1", out)
            m_h = re.search(r"HTTPSProxy\s*:\s*(\S+)", out)
            m_p = re.search(r"HTTPSPort\s*:\s*(\d+)", out)
            if m_en and m_h and m_p:
                proxy = f"http://{m_h.group(1)}:{m_p.group(1)}"
                env["HTTPS_PROXY"] = proxy
                env["HTTP_PROXY"] = proxy
        except Exception:
            pass
    return env


def select_review_frames(manifest: dict, shots_dir: Path, limit: int = 14) -> list[Path]:
    ordered = sorted(manifest.keys())
    picked = []

    def add(fn):
        if fn in manifest and fn not in picked and (shots_dir / fn).is_file():
            picked.append(fn)

    # Always include cold, title, multi-viewport
    for fixed in ("00_cold.png", "01_title.png", "98_wide_1920x1080.png", "99_narrow_390x844.png"):
        add(fixed)

    # Include start / reload / settlement / end frames
    for fn in ordered:
        if any(k in fn for k in ("_start", "_reload", "_victory", "_defeat", "_timeout", "_completed")):
            add(fn)
            if len(picked) >= limit - 4:
                break

    # Include up to 3 burst slow-mo frames
    bursts = [f for f in ordered if f.startswith("burst_")]
    if bursts:
        add(bursts[0])
        if len(bursts) > 2:
            add(bursts[len(bursts) // 2])
        if len(bursts) > 1:
            add(bursts[-1])

    # Fill remaining slots evenly across gameplay steps
    steps = [f for f in ordered if ("step_" in f) and f not in picked]
    rem = limit - len(picked)
    if rem > 0 and steps:
        if len(steps) <= rem:
            for s in steps:
                add(s)
        else:
            stride = len(steps) / rem
            for i in range(rem):
                idx = min(len(steps) - 1, int(i * stride))
                add(steps[idx])

    picked.sort()
    return [shots_dir / f for f in picked[:limit]]


def call_codex_blind_reviewer(run_dir: Path, probe_data: dict, playlog_text: str, track: str, tier: int, model: str = "gpt-6.3-astra") -> dict:
    shots_dir = run_dir / "shots"
    empty_cwd = run_dir / "sandbox_review_empty"
    empty_cwd.mkdir(parents=True, exist_ok=True)
    schema_path = REPO_ROOT / "schemas" / ("review_schema_t2.json" if tier >= 2 else "review_schema.json")
    out_path = run_dir / "review_raw.json"

    review_imgs = select_review_frames(probe_data["screenshots"], shots_dir, limit=14)
    img_list_desc = "\n".join(f"- {p.name}: {probe_data['screenshots'][p.name]['label']}" for p in review_imgs)
    compact_rubric = {
        "engineering": RUBRIC["engineering"],
        "experience": RUBRIC["experience"],
        "genres": {
            gid: {
                "name": g["name"],
                "desc": g["desc"],
                "items": [{"id": i["id"], "name": i["name"], "tier": i["tier"], "desc": i["desc"]} for i in g["items"]],
            }
            for gid, g in RUBRIC["genres"].items()
        },
    }

    grade_rule = (
        "五级标尺（Tier 2 深度复验，允许评 1~5 级，或 null 表示确实 N/A）："
        "1 级(20%)严重失效；2 级(45%)明显硬伤；3 级(70%)行业可用基线；4 级(88%)优秀扎实；"
        "5 级(100%)标杆级，**仅限**在跨局复验/对照策略/边界压测中有充分客观实证时才可授予。"
        if tier >= 2
        else "五级标尺（Tier 1 黑盒单局快评，仅评 1~4 级，或 null 表示确实 N/A）："
        "1 级(20%)严重失效；2 级(45%)明显硬伤；3 级(70%)行业可用基线；4 级(88%)优秀扎实有亮点。"
    )
    track_note = (
        "本局采用 **Track B · 白盒 RSIGames-Play 控制层** 执行（先采 30s 黑盒首屏初印象 `00_cold.png`/`01_title.png`，再挂接合法键鼠控制层跑多局跨局学习）。"
        "重要铁律：评测 `X1 30秒上手` 必须严格以 01_title.png 与前置黑盒初印象为准，若某玩法只有读源码才懂而画面未提示，必须重扣 X1；严禁因读过源码就给未实玩验证的项脑补高分。"
        if track == "whitebox_rsi"
        else "本局采用 **Track A · 纯黑盒物理无网隔离模式** 执行（全程零源码接触，仅凭截图与真实键鼠试玩）。"
    )
    extra_bb_brief = ""
    bb_file = run_dir / "bb_first_impression.json"
    if bb_file.is_file():
        extra_bb_brief = f"\n### 前置 30s 黑盒首屏可见信息（用于客观评测 X1 上手度）\n{bb_file.read_text(encoding='utf-8')[:1500]}\n"
    extra_learn = ""
    if probe_data.get("learning_feedback"):
        extra_learn = f"\n### RSIGames-Play 跨局学习与对照回执（Episode 1 vs Episode 2）\n{json.dumps(probe_data['learning_feedback'], ensure_ascii=False, indent=2)[:4000]}\n"

    prompt = (
        "你是 GameBenchmark v3.2 首席多模态游戏评审官（Dynamic 9-Genre Reviewer）。\n"
        "严禁运行任何 shell 命令、脚本或访问网络，直接基于下方【Layer 0 同会话浏览器只读探针实测数据】、【实玩实录】与附带的【SHA-256 实拍关键帧与连拍截图】，输出严格符合 Schema 的结构化 JSON 盲评结果。\n\n"
        f"### 执行轨道说明\n{track_note}\n\n"
        "### 核心评审规则\n"
        "1. **动态品类路由与跨界加权**：根据实玩核心循环判断属于 9 大类中的单品类（share=1.0），或跨界 2~3 类（每个 share >= 0.20，总和 1.0），在 genre_rationale 写明依据；仅完全超出 9 大类用 general_fallback。\n"
        "2. **分品类独立专家打分**：在 genre_reviews 中为 genre_mix 里的每个 genre_id 分别化身该品类资深评审，按其 8 项 ID 逐项打分。\n"
        f"3. **{grade_rule}**\n"
        "4. **严格剥离 AI 局限**：不要把 AI 自身操控或未触达后期的局限算成游戏设计缺陷，如实写在 ai_limitations；但对于实玩和探针已暴露的真问题，客观给分并提可落地改法。\n"
        "5. **强制绑定证据 refs**：每项打分与每条 P0/P1/P2 问题必须引用下方真实存在的截图文件名或探针字段（如 `probe:fcp_ms`、`probe:avg_fps`、`probe:raf_p95_ms`、`probe:audio_starts`、`probe:input_latency_p95_ms`、`probe:console_errors`、`probe:viewport_checks`），绝不编造不存在的文件名。\n"
        "6. **工程底座 E1~E5 严守探针数据**：E1 看真实 fcp_ms/dcl_ms；E2 看 input_latency_p95_ms 与响应稳定性；E3 看 avg_fps/raf_p95_ms/spikes；E4 看 console/page/http 报错与 1920/390 实拍适配；E5 看容错与重开洁净度。\n\n"
        f"### 游戏链接\n{probe_data['url']}\n\n"
        f"### 附带实拍关键帧（请仅引用以下准确文件名）\n{img_list_desc}\n\n"
        f"### Layer 0 同会话浏览器探针实测数据\n{json.dumps(probe_data['summary'], ensure_ascii=False, indent=2)}\n"
        f"{extra_bb_brief}"
        f"{extra_learn}\n"
        f"### 实玩实录与观察记录\n{playlog_text[:8000]}\n\n"
        f"### v3.2 评测标准（9 大类 + 工程 E1~E5 + 体验 X1~X8）\n{json.dumps(compact_rubric, ensure_ascii=False)}\n"
    )

    cmd = [
        CODEX_BIN,
        "exec",
        "-C", str(empty_cwd),
        "-m", model,
        "-c", 'model_reasoning_effort="medium"',
        "-c", "mcp_servers.pencil.enabled=false",
        "-c", "mcp_servers.node_repl.enabled=false",
        "-s", "read-only",
        "--ephemeral",
        "--skip-git-repo-check",
        "--output-schema", str(schema_path),
        "-o", str(out_path),
    ]
    for img in review_imgs:
        cmd.extend(["-i", str(img)])
    cmd.append("-")

    print(f"[v3.2] Invoking blind Astra Reviewer ({len(review_imgs)} shots, tier={tier})...", flush=True)
    proc = subprocess.run(cmd, input=prompt, text=True, capture_output=True, timeout=300, env=build_codex_env())
    if proc.returncode != 0 or not out_path.is_file():
        raise RuntimeError(f"Blind reviewer failed rc={proc.returncode}: {proc.stderr[-600:] or proc.stdout[-600:]}")
    return json.loads(out_path.read_text(encoding="utf-8"))


def run_track_a_blackbox(
    url: str,
    slug: str,
    tier: int = 1,
    play_timeout_sec: int = 780,
    official_score: int | None = None,
    model: str = "gpt-6.3-astra",
) -> tuple[Path, dict]:
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    run_dir = REPO_ROOT / "runs" / f"{ts}_{slug}_blackbox"
    run_dir.mkdir(parents=True, exist_ok=True)
    log_out = run_dir / "session_daemon.log"

    # 1. Start host Playwright supervisor daemon (single session + Layer 0 probe + audit chain)
    daemon_cmd = [
        str(VENV_PY),
        str(SRC_DIR / "gb_session.py"),
        url,
        "--run-dir", str(run_dir),
        "--slug", slug,
        "--track", "blackbox",
        "--tier", str(tier),
        "--max-idle", str(play_timeout_sec + 120),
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

    ready_info = json.loads(ready_file.read_text(encoding="utf-8"))
    print(f"[v3.2] Track A daemon ready: {slug} http={ready_info.get('main_http_status')} title={ready_info.get('title')}", flush=True)

    # 2. Launch sandboxed no-network Codex CLI Black-Box player inside run_dir
    playlog_path = run_dir / "playlog.md"
    tier_extra = (
        "并在通关/结算或推进至少 2 轮后，额外测试至少 1 次反向对照策略（如保守 vs 激进，或故意触发 1 次非法/受限操作检查容错提示）以及 1 次 `python3 gb_ctl.py reload` 验证重开状态是否干净归零。"
        if tier >= 2
        else "并在完成至少 1 个完整核心循环（多波次/多回合推进 → 结算或明显阶段里程碑）后，执行 1 次 `python3 gb_ctl.py reload` 验证重开洁净度。"
    )
    play_prompt = (
        "你是 GameBenchmark v3.2（Track A · 纯黑盒物理无网隔离）零先验游戏实测玩家。\n"
        "【硬性安全规则】\n"
        "- 当前目录是隔离沙箱（无外网权限）。严禁尝试访问网络、严禁查找或读取外部源码，你只能像真实人类玩家一样，通过 `python3 gb_ctl.py ...` 与运行中的浏览器交互，并通过 view_image 查看 `ipc/latest.png`。\n\n"
        "【可用命令】\n"
        "- `python3 gb_ctl.py observe [备注]`：截当前 1280x720 画面到 `ipc/latest.png`，返回可见按钮坐标、可见文本与实时探针（FPS/Audio/Errors）。\n"
        "- `python3 gb_ctl.py click X Y [等待ms]` / `dblclick X Y` / `move X Y` / `drag X1 Y1 X2 Y2 [ms]`\n"
        "- `python3 gb_ctl.py key KeyName [按住ms]` / `keys_hold KeyW,KeyD [ms]` / `type \"文本\"` / `wheel DY`\n"
        "- `python3 gb_ctl.py burst_click X Y` 或 `burst_key KeyName`：对关键结算/技能/碰撞瞬间执行 120ms 5帧连拍！\n"
        "- `python3 gb_ctl.py wait MS` / `reload` / `finish`（收尾并触发 1920/390 多分辨率抓拍）。\n\n"
        "【实测任务目标（建议 18~35 次有效操作，充分利用 12 分钟预算，不要点两下就草草收尾！）】\n"
        "1. 先执行 `python3 gb_ctl.py observe 初始观察` 并用 view_image 看 `ipc/latest.png`，如实记录 30 秒上手体验（界面是否直观、核心规则有没有讲清）。\n"
        "2. 自主进门、过教程，像认真想赢的玩家一样深度玩通核心玩法循环（例如策略塔防至少打通 2~4 波并尝试不同建筑/升级/策略取舍；模拟经营至少完成 2~3 个生产/交易/建设周期；解谜/卡牌至少完成完整 1~2 局）。\n"
        "3. 在最关键的战斗/建设/结算瞬间至少使用 1~2 次 `burst_click` 或 `burst_key` 留下连拍证据。\n"
        f"4. {tier_extra}\n"
        "5. 如发现任何 Bug、UI 遮挡、卡死、数值失衡、音效缺失或反直觉设计，务必记下对应的截图文件名（如 `step_012.png`）。\n"
        "6. 结束游玩前，必须执行 `python3 gb_ctl.py finish` 让监考进程抓拍宽窄屏并封口。\n"
        "7. 最后把一份详实、客观、带具体截图编号的中文游玩实录写入 `playlog.md`（包含：上手感受、完整玩法推进记录、策略/难度/数值体验、发现的缺陷与截图编号、以及本轮 `AI 自身局限`）。\n"
    )
    codex_out = run_dir / "codex_play_lastmsg.txt"
    codex_cmd = [
        CODEX_BIN,
        "exec",
        "-C", str(run_dir),
        "-m", model,
        "-c", 'model_reasoning_effort="low"',
        "-c", "mcp_servers.pencil.enabled=false",
        "-c", "mcp_servers.node_repl.enabled=false",
        "-s", "workspace-write",
        "--ephemeral",
        "--skip-git-repo-check",
        "-o", str(codex_out),
        "-",
    ]
    print(f"[v3.2] Starting sandboxed Codex Black-Box player (timeout={play_timeout_sec}s)...", flush=True)
    t_play = time.time()
    try:
        proc = subprocess.run(codex_cmd, input=play_prompt, text=True, capture_output=True, timeout=play_timeout_sec, env=build_codex_env())
        print(f"[v3.2] Codex play finished in {time.time()-t_play:.1f}s rc={proc.returncode}", flush=True)
        (run_dir / "codex_play_stderr.log").write_text(proc.stderr[-8000:], encoding="utf-8")
    except subprocess.TimeoutExpired as exc:
        print(f"[v3.2] Codex play hit wall-clock cap ({play_timeout_sec}s), sealing gracefully.", flush=True)
        if exc.stderr:
            (run_dir / "codex_play_stderr.log").write_text(str(exc.stderr)[-8000:], encoding="utf-8")

    # Ensure daemon finished cleanly (send finish_capture if Codex didn't)
    if daemon.poll() is None:
        try:
            subprocess.run([sys.executable, str(run_dir / "gb_ctl.py"), "finish"], cwd=str(run_dir), timeout=25, capture_output=True)
        except Exception:
            pass
        try:
            daemon.wait(timeout=25)
        except subprocess.TimeoutExpired:
            daemon.terminate()
            daemon.wait(timeout=10)
    daemon_f.close()

    if not playlog_path.is_file():
        fallback_txt = codex_out.read_text(encoding="utf-8") if codex_out.is_file() else "（玩家未生成 playlog.md，请依据 trace.jsonl 与截图评审）"
        playlog_path.write_text(fallback_txt, encoding="utf-8")

    return finalize_run(run_dir, track="blackbox", tier=tier, official_score=official_score, model=model)


def finalize_run(run_dir: Path, track: str, tier: int, official_score: int | None = None, model: str = "gpt-6.3-astra") -> tuple[Path, dict]:
    probe_data = json.loads((run_dir / "probe_metrics.json").read_text(encoding="utf-8"))
    playlog_text = (run_dir / "playlog.md").read_text(encoding="utf-8") if (run_dir / "playlog.md").is_file() else ""

    review_raw = call_codex_blind_reviewer(run_dir, probe_data, playlog_text, track=track, tier=tier, model=model)
    result = compute_score(
        review_raw,
        probe_data,
        run_dir,
        track=track,
        tier=tier,
        official_score=official_score,
        learning_summary=probe_data.get("learning_feedback"),
    )
    (run_dir / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    (run_dir / "report.html").write_text(render_html(result, run_dir), encoding="utf-8")
    (run_dir / "report.md").write_text(render_markdown(result), encoding="utf-8")

    audit = verify_run(run_dir)
    build_board()
    print(
        f"[v3.2] FINAL {probe_data['slug']} [{track}/T{tier}] | {result['genre_label']} | "
        f"Score={result['total_score']} ({result['raw_total']}) vs Official={official_score} | "
        f"Cov={result['coverage_weight']}% | Audit={'PASS' if audit['passed'] else 'FAIL'} | "
        f"Report={run_dir / 'report.html'}",
        flush=True,
    )
    return run_dir, result


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("url")
    ap.add_argument("--slug", required=True)
    ap.add_argument("--track", choices=["blackbox", "finalize"], default="blackbox")
    ap.add_argument("--tier", type=int, default=1)
    ap.add_argument("--timeout", type=int, default=780)
    ap.add_argument("--official", type=int, default=None)
    ap.add_argument("--run-dir", type=Path, default=None)
    ap.add_argument("--finalize-track", choices=["blackbox", "whitebox_rsi"], default="whitebox_rsi")
    ap.add_argument("--model", default="gpt-6.3-astra")
    a = ap.parse_args()
    if a.track == "finalize":
        assert a.run_dir is not None
        finalize_run(a.run_dir, track=a.finalize_track, tier=a.tier, official_score=a.official, model=a.model)
    else:
        run_track_a_blackbox(a.url, a.slug, tier=a.tier, play_timeout_sec=a.timeout, official_score=a.official, model=a.model)
