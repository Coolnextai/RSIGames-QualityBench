"""Track B: White-Box RSIGames-Play Control Layer Host for High-Realtime Web Games (v3.2).

Architecture:
1. Opens ONE Playwright Chromium session with Layer 0 W3C read-only probe + AuditLogger.
2. Captures mandatory 30s Black-Box First-Impression frames BEFORE injecting bridge.js.
3. Injects read-only sensor + legal human-input translator bridge.js into the SAME session.
4. Runs RSIGames-Play protocol v1 mailbox (rsi/view.json <-> rsi/command.json) driven by a
   standard adapters/<slug>.py implementing observe(root) and act(root, intent), applying ONLY
   genuine Playwright keyboard/mouse events at 15-20Hz (zero HP/score/collision tampering).
5. Supports multi-episode execution with RSIGames-Play learning advice (Episode 1 raw vs
   Episode 2 with learned rules) + automatic 100ms burst capture on combat/impact events.
"""
import argparse
import importlib.util
import json
import os
import sys
import time
import urllib.parse
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path
from playwright.sync_api import sync_playwright

from gb_session import (
    open_session,
    AuditLogger,
    atomic_write_json,
    collect_probe_stats,
    get_page_brief,
)

ROOT = Path(__file__).resolve().parent


def load_module(path: Path, mod_name: str):
    spec = importlib.util.spec_from_file_location(mod_name, str(path))
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


def apply_human_inputs(page, inp: dict, held_keys: set, mouse_buttons: set, hud=None):
    """Only show inputs that Playwright successfully dispatched. Count decisions separately."""
    if not inp:
        return

    def send(fn, *args, **kwargs):
        try:
            fn(*args, **kwargs)
            return True
        except Exception:
            return False

    want_keys = set(inp.get("hold_keys") or [])
    previous = held_keys.copy()
    for key in held_keys - want_keys:
        if send(page.keyboard.up, key):
            held_keys.discard(key)
    for key in want_keys - held_keys:
        if send(page.keyboard.down, key):
            held_keys.add(key)
    if hud and previous != held_keys:
        hud.push("hold_keys", inputOnly=True, keys=sorted(held_keys))

    taps = [k for k in inp.get("tap_keys") or [] if send(page.keyboard.press, k)]
    if hud and taps:
        hud.push("tap_keys", inputOnly=True, keys=taps)

    point = None
    if inp.get("mouse_x") is not None and inp.get("mouse_y") is not None:
        point = float(inp["mouse_x"]), float(inp["mouse_y"])
    elif inp.get("mouse_dx") or inp.get("mouse_dy"):
        dx = float(inp.get("mouse_dx", 0))
        dy = float(inp.get("mouse_dy", 0))
        point = 640 + max(-300, min(300, dx)), 360 + max(-200, min(200, dy))
    if point and send(page.mouse.move, *point) and hud:
        hud.push("move", inputOnly=True, x=point[0], y=point[1])

    if inp.get("click"):
        x, y = map(float, inp["click"][:2])
        if send(page.mouse.click, x, y) and hud:
            hud.push("click", inputOnly=True, x=x, y=y)

    want_mouse = set(inp.get("mouse_down") or [])
    for button in mouse_buttons - want_mouse:
        if send(page.mouse.up, button=button):
            mouse_buttons.discard(button)
            if hud:
                hud.push("mouse_up", inputOnly=True, detail=button)
    for button in want_mouse - mouse_buttons:
        if send(page.mouse.down, button=button):
            mouse_buttons.add(button)
            if hud:
                hud.push("mouse_down", inputOnly=True, detail=button)


def release_all_inputs(page, held_keys: set, mouse_buttons: set, hud=None):
    apply_human_inputs(page, {"hold_keys": [], "mouse_down": []}, held_keys, mouse_buttons, hud)


def run_rsi_whitebox(
    url: str,
    run_dir: Path,
    slug: str,
    bridge_path: Path,
    adapter_path: Path,
    episodes: int = 2,
    episode_sec: int = 65,
    tick_ms: int = 60,
    tier: int = 2,
    route_patch_path: Path | None = None,
    settle_ms: int = 1200,
    selftest_sec: int = 0,
    model: str = "gpt-6.3-astra",
):
    t_start = time.time()
    session_id = f"{slug}-rsi-{int(t_start)}"
    rsi_dir = run_dir / "rsi"
    learn_dir = run_dir / "learning"
    shots_dir = run_dir / "shots"
    for d in (rsi_dir, learn_dir, shots_dir):
        d.mkdir(parents=True, exist_ok=True)

    bridge_js = bridge_path.read_text(encoding="utf-8")
    adapter_mod = load_module(adapter_path, f"rsi_adapter_{slug}")

    logger = AuditLogger(run_dir, session_id, url, slug, "whitebox_rsi", tier)
    console_errs, page_errs, http_errs, req_fails = [], [], [], []
    external_hosts = set()
    viewport_checks = {}
    base_host = urllib.parse.urlparse(url).netloc
    episode_reports = []
    learned_advice: list[str] = []
    step_counter = 0
    burst_counter = 0

    is_selftest = selftest_sec > 0
    with sync_playwright() as pw, ExitStack() as stack:
        browser = pw.chromium.launch(
            headless=True,
            args=[
                "--use-gl=angle",
                "--use-angle=metal",
                "--enable-unsafe-webgpu",
                "--ignore-gpu-blocklist",
                "--autoplay-policy=no-user-gesture-required",
                "--disable-background-timer-throttling",
            ],
        )
        context, page, hud = open_session(
            stack, browser, run_dir, slug, "whitebox_rsi", model,
            (console_errs, page_errs, http_errs), record=not is_selftest,
        )
        logger.hud = hud

        # Optional read-only sensor hook for closure-scoped Vite bundles (Track B only; zero game logic alteration)
        if route_patch_path and route_patch_path.is_file():
            rp = json.loads(route_patch_path.read_text(encoding="utf-8"))
            pat = rp["url_glob"]
            find_s = rp["find"]
            repl_s = rp["replace"]

            def _handle_route(route):
                resp = route.fetch()
                body = resp.text()
                if find_s in body:
                    body = body.replace(find_s, repl_s, 1)
                route.fulfill(status=resp.status, headers=dict(resp.headers), body=body)

            page.route(pat, _handle_route)

        def _on_resp(r):
            h = urllib.parse.urlparse(r.url).netloc
            if h and h != base_host:
                external_hosts.add(h)

        page.on("response", _on_resp)
        page.on(
            "requestfailed",
            lambda req: req_fails.append(f"{req.failure} {req.url[:140]}")
            if not any(s in req.url for s in ("google-analytics", "gtag", "cloudflareinsights"))
            else None,
        )

        # === PHASE 0: Mandatory 30s Black-Box First Impression (ZERO bridge loaded yet) ===
        t0 = time.time()
        resp_nav = page.goto(url, wait_until="domcontentloaded", timeout=45000)
        main_status = resp_nav.status if resp_nav else None
        page.wait_for_timeout(900)
        _, cold_sha = logger.save_shot(page, "00_cold.png", "冷启动 0.9s 首帧（黑盒未注入）", update_latest=False)
        logger.record("bb_cold", "goto", {"url": url, "http_status": main_status}, t0, time.time(), "completed", True, "00_cold.png", cold_sha)

        try:
            page.wait_for_load_state("networkidle", timeout=10000)
        except Exception:
            pass
        page.wait_for_timeout(settle_ms)
        t1 = time.time()
        _, title_sha = logger.save_shot(page, "01_title.png", "前置 30s 黑盒首屏画面（测 X1 上手度）", update_latest=False)
        brief0 = get_page_brief(page)
        viewport_checks["1280x720"] = {"overflowX": brief0["overflowX"], "overflowY": brief0["overflowY"]}
        logger.record("bb_title", "bb_first_impression", {"buttons": len(brief0["buttons"])}, t1, time.time(), "completed", title_sha != cold_sha, "01_title.png", title_sha)

        # Save brief for reviewer X1 onboarding audit
        atomic_write_json(run_dir / "bb_first_impression.json", brief0)

        # === PHASE 1: Mount Read-Only Sensor + Legal Human Input Bridge (SAME Playwright session) ===
        context.add_init_script(bridge_js)
        page.evaluate(bridge_js)
        last_shot_sha = title_sha

        run_episodes = 1 if is_selftest else episodes
        run_ep_sec = selftest_sec if is_selftest else episode_sec
        selftest_obs_series = []
        selftest_frame_changes = 0
        selftest_frame_checks = 0

        for ep in range(1, run_episodes + 1):
            if ep > 1:
                t_rel = time.time()
                page.reload(wait_until="domcontentloaded", timeout=30000)
                page.wait_for_timeout(max(1500, settle_ms))
                fn_rel = f"ep{ep}_00_reload.png"
                _, rel_sha = logger.save_shot(page, fn_rel, f"第 {ep} 局重开洁净度校验帧（携带学习规则）", update_latest=False)
                logger.record(f"ep{ep}_reload", "reload", {"episode": ep}, t_rel, time.time(), "completed", rel_sha != last_shot_sha, fn_rel, rel_sha)
                last_shot_sha = rel_sha

            ep_session = f"{session_id}-ep{ep}"
            atomic_write_json(rsi_dir / "episode.json", {
                "session": ep_session,
                "episode": ep,
                "advice": learned_advice,
                "started_at": time.time(),
            })
            cmd_path = rsi_dir / "command.json"
            cmd_path.unlink(missing_ok=True)

            held_keys, mouse_buttons = set(), set()
            rev = 0
            active_cmd = None
            active_until = 0.0
            last_receipt = None
            ep_start = time.time()
            last_shot_t = 0.0
            ep_events = []
            ep_decisions = 0
            ep_bursts = 0
            last_impact_t = 0.0
            final_obs = {}

            # Allow adapter to specify optional start handshake (via legal clicks/keys)
            try:
                start_acts = page.evaluate("() => window.__rsiBridge.startSequence ? window.__rsiBridge.startSequence() : []")
                for sa in start_acts or []:
                    if sa.get("type") == "click":
                        x, y = float(sa["x"]), float(sa["y"])
                        page.mouse.click(x, y)
                        if hud:
                            hud.push("click", inputOnly=True, x=x, y=y)
                    elif sa.get("type") == "key":
                        page.keyboard.press(str(sa["key"]))
                        if hud:
                            hud.push("key", inputOnly=True, keys=[str(sa["key"])])
                    page.wait_for_timeout(int(sa.get("ms", 350)))
            except Exception as exc:
                ep_events.append(f"startSequence warn: {str(exc)[:100]}")

            step_counter += 1
            fn_s = f"ep{ep}_01_start.png"
            _, s_sha = logger.save_shot(page, fn_s, f"第 {ep} 局开战首帧（RSIGames-Play 控制层）", update_latest=False)
            logger.record(f"ep{ep}_start", "rsi_episode_start", {"episode": ep, "advice_count": len(learned_advice)}, ep_start, time.time(), "completed", s_sha != last_shot_sha, fn_s, s_sha)
            last_shot_sha = s_sha

            print(f"[rsi_web_host] Episode {ep}/{episodes} started (advice={len(learned_advice)})", flush=True)

            while time.time() - ep_start < run_ep_sec:
                now = time.time()
                try:
                    raw_view = page.evaluate("() => window.__rsiBridge.observe()")
                except Exception as exc:
                    ep_events.append(f"observe err: {str(exc)[:100]}")
                    page.wait_for_timeout(200)
                    continue

                rev += 1
                obs = raw_view.get("observation", {})
                final_obs = obs
                if is_selftest and (rev == 1 or rev % 18 == 0):
                    selftest_obs_series.append({"t": round(now - ep_start, 1), "obs": obs, "result": raw_view.get("result")})
                actions = raw_view.get("actions", [])
                result_flag = raw_view.get("result")  # None | "victory" | "defeat" | "completed"
                impact = raw_view.get("impact_event")  # e.g. "hit" | "damage" | "parry" | "kill" | "crash"

                view_doc = {
                    "protocol": 1,
                    "revision": rev,
                    "observation": obs,
                    "actions": actions,
                    "active_action": active_cmd["action"] if active_cmd else None,
                    "active_until": round(active_until, 3),
                    "counts": raw_view.get("counts", {}),
                    "receipt": last_receipt,
                    "result": result_flag,
                    "hints": raw_view.get("hints", []),
                }
                atomic_write_json(rsi_dir / "view.json", view_doc)

                # Decide next semantic RSIGames-Play action when idle, expired, or event-triggered
                need_decision = (
                    active_cmd is None
                    or now >= active_until
                    or bool(raw_view.get("decision_trigger"))
                )
                if need_decision and not result_flag:
                    obs_packet = adapter_mod.observe(rsi_dir)
                    if obs_packet.get("ready"):
                        intent = adapter_mod.choose_intent(obs_packet, ep, learned_advice)
                        if intent:
                            t_act = time.time()
                            rcpt = adapter_mod.act(rsi_dir, intent)
                            last_receipt = rcpt
                            if rcpt.get("status") == "accepted" and cmd_path.exists():
                                active_cmd = json.loads(cmd_path.read_text(encoding="utf-8"))
                                dur_s = float(intent.get("duration_s", 1.2))
                                active_until = time.time() + dur_s
                                ep_decisions += 1
                                if hud:
                                    hud.push(f"rsi:{active_cmd['action']}", subgoal=active_cmd.get("subgoal"))
                                # Only mark frame changes when an actual screenshot pair exists.
                                changed = None
                                shot_fn, shot_sha = None, None
                                if now - last_shot_t >= (5.5 if is_selftest else 7.5):
                                    step_counter += 1
                                    shot_fn = f"ep{ep}_step_{step_counter:03d}.png"
                                    _, shot_sha = logger.save_shot(page, shot_fn, f"第 {ep} 局 {active_cmd['action']} ({active_cmd.get('subgoal','')[:40]})", update_latest=False)
                                    changed = shot_sha != last_shot_sha
                                    if hud:
                                        hud.frame(changed)
                                    if is_selftest:
                                        selftest_frame_checks += 1
                                        if shot_sha != last_shot_sha:
                                            selftest_frame_changes += 1
                                    last_shot_t = now
                                    last_shot_sha = shot_sha
                                logger.record(
                                    active_cmd["id"],
                                    f"rsi:{active_cmd['action']}",
                                    {"episode": ep, "subgoal": active_cmd.get("subgoal", ""), "rev": active_cmd.get("revision")},
                                    t_act,
                                    time.time(),
                                    "completed",
                                    changed,
                                    shot_fn,
                                    shot_sha,
                                )

                # Compute & dispatch genuine Playwright human inputs at 15-20Hz
                if active_cmd and not result_flag:
                    try:
                        inp = page.evaluate("(cmd) => window.__rsiBridge.computeInputs(cmd)", active_cmd)
                        apply_human_inputs(page, inp, held_keys, mouse_buttons, hud)
                    except Exception as exc:
                        ep_events.append(f"input err: {str(exc)[:100]}")

                if hud and hud.step >= 3:
                    logger.preview(page)

                # Automatic 100ms 4-frame burst capture on critical impact/parry/damage events (cap 2 bursts/episode)
                if impact and ep_bursts < 2 and (now - last_impact_t > 6.0):
                    ep_bursts += 1
                    burst_counter += 1
                    last_impact_t = now
                    t_b = time.time()
                    b_fn = None
                    b_sha = None
                    for fi in range(4):
                        b_fn = f"burst_ep{ep}_{ep_bursts:02d}_{impact}_f{fi}.png"
                        _, b_sha = logger.save_shot(page, b_fn, f"第 {ep} 局 100ms 连拍({impact}) 帧 {fi+1}/4", update_latest=False)
                        if fi < 3:
                            page.wait_for_timeout(110)
                    logger.record(f"burst_{ep}_{ep_bursts}", f"burst:{impact}", {"episode": ep, "impact": impact}, t_b, time.time(), "completed", True, b_fn, b_sha)
                    ep_events.append(f"burst captured on {impact} at +{round(now-ep_start,1)}s")

                if result_flag:
                    release_all_inputs(page, held_keys, mouse_buttons, hud)
                    step_counter += 1
                    fn_end = f"ep{ep}_99_{result_flag}.png"
                    _, e_sha = logger.save_shot(page, fn_end, f"第 {ep} 局终局结算帧 ({result_flag})", update_latest=False)
                    logger.record(f"ep{ep}_end", f"rsi_end:{result_flag}", {"episode": ep, "obs": obs}, time.time(), time.time(), "completed", True, fn_end, e_sha)
                    last_shot_sha = e_sha
                    ep_events.append(f"episode ended with {result_flag} at +{round(now-ep_start,1)}s")
                    break

                page.wait_for_timeout(tick_ms)

            release_all_inputs(page, held_keys, mouse_buttons, hud)
            if not any("episode ended" in e for e in ep_events):
                step_counter += 1
                fn_end = f"ep{ep}_99_timeout.png"
                _, e_sha = logger.save_shot(page, fn_end, f"第 {ep} 局达到时长窗口收尾帧", update_latest=False)
                logger.record(f"ep{ep}_end", "rsi_end:window_complete", {"episode": ep}, time.time(), time.time(), "completed", True, fn_end, e_sha)
                last_shot_sha = e_sha

            ep_rep = {
                "episode": ep,
                "duration_s": round(time.time() - ep_start, 1),
                "decisions": ep_decisions,
                "bursts": ep_bursts,
                "advice_used": list(learned_advice),
                "final_observation": final_obs,
                "events": ep_events,
            }
            episode_reports.append(ep_rep)
            atomic_write_json(learn_dir / f"ep{ep}_summary.json", ep_rep)
            print(f"[rsi_web_host] Episode {ep} done: decisions={ep_decisions} bursts={ep_bursts} final_obs={json.dumps(final_obs, ensure_ascii=False)[:180]}", flush=True)

            # Extract conditional learning rules after Episode 1 via adapter_mod.extract_learning
            if not is_selftest and ep < run_episodes and hasattr(adapter_mod, "extract_learning"):
                proposal = adapter_mod.extract_learning(ep_rep)
                learned_advice = proposal.get("advice", [])
                atomic_write_json(learn_dir / "proposal.json", proposal)
                print(f"[rsi_web_host] Learning extracted {len(learned_advice)} advice rules for Episode {ep+1}", flush=True)

        if is_selftest:
            # Deterministic 4-item Adapter Health Check
            first_obs = selftest_obs_series[0]["obs"] if selftest_obs_series else {}
            last_obs = final_obs or {}
            obs_str_set = {json.dumps(x["obs"], sort_keys=True, ensure_ascii=False) for x in selftest_obs_series}
            state_valid = bool(last_obs) and (len(obs_str_set) >= 2)
            # Check entered_gameplay: not stuck in menu/title/ready=False
            flow_val = str(last_obs.get("state") or last_obs.get("flow") or last_obs.get("phase") or "").lower()
            entered_gameplay = bool(last_obs) and (last_obs.get("ready") is not False) and (flow_val not in ("title", "menu", "loading", "none"))
            if not flow_val and len(obs_str_set) >= 2:
                entered_gameplay = True
            frame_ratio = (selftest_frame_changes / selftest_frame_checks) if selftest_frame_checks > 0 else (1.0 if last_shot_sha != title_sha else 0.0)
            inputs_effective = (ep_decisions >= 3) and (frame_ratio >= 0.3 or last_shot_sha != title_sha)
            # Check progression_ok: state evolved beyond initial values AND player actually moved/acted (not standing still dying)
            same_pos = (first_obs.get("pos") is not None and first_obs.get("pos") == last_obs.get("pos"))
            zero_kills_dead = (str(last_obs.get("state") or "").lower() in ("dead", "over", "gameover") and last_obs.get("kills", 0) == 0 and last_obs.get("score", 0) == 0)
            not_locked_fps = (last_obs.get("locked") is False and last_obs.get("ammo") == first_obs.get("ammo") and last_obs.get("ammo") is not None)
            progression_ok = (
                state_valid
                and entered_gameplay
                and (json.dumps(first_obs, sort_keys=True) != json.dumps(last_obs, sort_keys=True))
                and not (same_pos and zero_kills_dead)
                and not not_locked_fps
            )
            report = {
                "passed": bool(entered_gameplay and state_valid and inputs_effective and progression_ok),
                "checks": {
                    "entered_gameplay": entered_gameplay,
                    "state_valid": state_valid,
                    "inputs_effective": inputs_effective,
                    "progression_ok": progression_ok,
                },
                "decisions": ep_decisions,
                "frame_changed_ratio": round(frame_ratio, 2),
                "unique_obs_states": len(obs_str_set),
                "first_obs": first_obs,
                "final_obs": last_obs,
                "events": episode_reports[0]["events"] if episode_reports else [],
                "console_errors": console_errs[:5],
                "page_errors": page_errs[:5],
                "shots": sorted(logger.manifest.keys()),
            }
            atomic_write_json(run_dir / "selftest_report.json", report)
            print("[rsi_web_host] SELFTEST", "PASS" if report["passed"] else "FAIL", json.dumps(report["checks"]), flush=True)
            return report

        logger.preview(page)

        # Save comparative learning feedback
        learning_feedback = {
            "episodes": episode_reports,
            "learned_advice": learned_advice,
        }
        atomic_write_json(learn_dir / "feedback.json", learning_feedback)

        # === PHASE 2: Multi-Viewport Checks in SAME session ===
        try:
            page.set_viewport_size({"width": 1920, "height": 1080})
            page.wait_for_timeout(700)
            b1920 = get_page_brief(page)
            viewport_checks["1920x1080"] = {"overflowX": b1920["overflowX"], "overflowY": b1920["overflowY"]}
            _, wsha = logger.save_shot(page, "98_wide_1920x1080.png", "1920x1080 宽屏适配实拍", update_latest=False)
            logger.record("vp_wide", "viewport_1920", {}, time.time(), time.time(), "completed", True, "98_wide_1920x1080.png", wsha)

            page.set_viewport_size({"width": 390, "height": 844})
            page.wait_for_timeout(700)
            b390 = get_page_brief(page)
            viewport_checks["390x844"] = {"overflowX": b390["overflowX"], "overflowY": b390["overflowY"]}
            _, nsha = logger.save_shot(page, "99_narrow_390x844.png", "390x844 窄屏/移动端适配实拍", update_latest=False)
            logger.record("vp_narrow", "viewport_390", {}, time.time(), time.time(), "completed", True, "99_narrow_390x844.png", nsha)
        except Exception as exc:
            viewport_checks["error"] = str(exc)[:160]

        probe_summary = collect_probe_stats(page, console_errs, page_errs, http_errs, req_fails, viewport_checks, external_hosts, main_status)
        duration = round(time.time() - t_start, 1)

    probe_data = {
        **hud.video,
        "url": url,
        "slug": slug,
        "track": "whitebox_rsi",
        "tier": tier,
        "started_at": datetime.fromtimestamp(t_start).strftime("%Y%m%d_%H%M%S"),
        "total_duration_sec": duration,
        "play_steps": step_counter,
        "burst_sets": burst_counter,
        "summary": probe_summary,
        "screenshots": logger.manifest,
        "learning_feedback": learning_feedback,
    }
    atomic_write_json(run_dir / "probe_metrics.json", probe_data)
    # Build structured playlog.md for blind Astra Dynamic Reviewer
    pl_lines = [
        f"# {slug} · Track B 白盒 RSIGames-Play 控制层实玩实录",
        "",
        "## 一、前置 30s 黑盒首屏初印象（零控制层注入前采集）",
        f"- 页面标题：`{brief0.get('title','')}`",
        f"- 可见文本：`{brief0.get('text','')[:450]}`",
        f"- 可见按钮数：`{len(brief0.get('buttons',[]))}`（详情见 `00_cold.png` / `01_title.png`）",
        "",
        "## 二、RSIGames-Play 多局控制层实测与跨局学习对比",
    ]
    for er in episode_reports:
        pl_lines.append(
            f"- **第 {er['episode']} 局**（用时 `{er['duration_s']}s`，语义决策 `{er['decisions']}` 次，100ms 连拍 `{er['bursts']}` 组，加载学习规则 `{len(er['advice_used'])}` 条）："
            f"终局状态 `{json.dumps(er['final_observation'], ensure_ascii=False)[:320]}`；事件：`{'; '.join(er['events'])}`"
        )
    if learned_advice:
        pl_lines.append("")
        pl_lines.append("## 三、学习层提取的条件规则（第 1 局 → 第 2 局对照复验）")
        for r_txt in learned_advice:
            pl_lines.append(f"- {r_txt}")
    pl_lines += [
        "",
        "## 四、本轮白盒控制层说明与 AI 局限",
        "- 控制层严格遵守只读感知 + 合法键鼠操控，未修改任何血量、弹药、冷却或敌人数值。",
        "- 高频瞄准/闪避/格挡由 RSIGames-Play 控制层驱动以消除视觉推理帧延迟；微手感与听觉主观韵味仍需结合人类试玩最终校准。",
    ]
    (run_dir / "playlog.md").write_text("\n".join(pl_lines), encoding="utf-8")
    logger.seal(0)
    print(
        f"[rsi_web_host] SEALED {slug} | eps={len(episode_reports)} FPS={probe_summary.get('avg_fps')} "
        f"P95={probe_summary.get('raf_p95_ms')}ms Audio={probe_summary.get('audio_starts')} Err={probe_summary.get('console_errors',0)}+{probe_summary.get('page_errors',0)}",
        flush=True,
    )
    return probe_data


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("url")
    ap.add_argument("--run-dir", type=Path, required=True)
    ap.add_argument("--model", default="gpt-6.3-astra")
    ap.add_argument("--slug", required=True)
    ap.add_argument("--bridge", type=Path, required=True)
    ap.add_argument("--adapter", type=Path, required=True)
    ap.add_argument("--episodes", type=int, default=2)
    ap.add_argument("--episode-sec", type=int, default=65)
    ap.add_argument("--tick-ms", type=int, default=60)
    ap.add_argument("--tier", type=int, default=2)
    ap.add_argument("--route-patch", type=Path, default=None)
    ap.add_argument("--settle-ms", type=int, default=1200)
    ap.add_argument("--selftest", type=int, default=0)
    a = ap.parse_args()
    run_rsi_whitebox(a.url, a.run_dir, a.slug, a.bridge, a.adapter, a.episodes, a.episode_sec, a.tick_ms, a.tier, a.route_patch, a.settle_ms, a.selftest, a.model)
