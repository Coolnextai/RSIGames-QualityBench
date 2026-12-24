"""v3.4 Automated RSIGames-Play Adapter Factory (Generate -> 30s Selftest -> Auto-Fix up to 2x -> Fallback)."""
import json
import re
import shutil
import subprocess
import time
from pathlib import Path
from playwright.sync_api import sync_playwright

from run_v32 import CODEX_BIN, VENV_PY, build_codex_env

SRC_DIR = Path(__file__).resolve().parent
REPO_ROOT = SRC_DIR.parent

CHEAT_PATTERNS = [
    r"\.\s*(?:hp|health|lives|score|gold|money|sugar|ammo|kills|wave)\s*(?:=|\+=|-=)\s*(?!\s*\w+\s*$)",
    r"\bendScreen\s*\(\s*true\s*\)",
    r"\b__dbg\.kill\s*\(",
    r"\b__dbg\.hurt\s*\(",
    r"\b__dbg\.set\s*\([^)]*(?:hp|wave|pos)",
]


def check_bridge_legality(bridge_path: Path) -> list[str]:
    txt = bridge_path.read_text(encoding="utf-8", errors="replace")
    # Strip comments before scanning
    clean = re.sub(r"//.*", "", txt)
    clean = re.sub(r"/\*.*?\*/", "", clean, flags=re.S)
    violations = []
    # Only flag obvious cheating calls (game state mutation helpers)
    if re.search(r"\b__dbg\.(?:kill|end|spawn)\s*\(", clean):
        violations.append("forbidden __dbg cheat call (kill/end/spawn)")
    if re.search(r"\bendScreen\s*\(\s*true\s*\)", clean):
        violations.append("forbidden direct win call endScreen(true)")
    if re.search(r"window\.__rsiBridge", clean) is None:
        violations.append("bridge.js must define window.__rsiBridge")
    return violations


def capture_title_preview(url: str, dst_png: Path, settle_ms: int = 2500) -> dict:
    with sync_playwright() as pw:
        b = pw.chromium.launch(
            headless=True,
            args=["--use-gl=angle", "--use-angle=metal", "--enable-unsafe-webgpu", "--ignore-gpu-blocklist"],
        )
        p = b.new_page(viewport={"width": 1280, "height": 720})
        try:
            p.goto(url, wait_until="domcontentloaded", timeout=35000)
            p.wait_for_timeout(settle_ms)
        except Exception:
            pass
        p.screenshot(path=str(dst_png), type="png")
        brief = p.evaluate("""() => ({
          title: document.title,
          text: (document.body?.innerText || '').trim().slice(0, 800),
          buttons: Array.from(document.querySelectorAll('button, [role="button"], a')).slice(0, 20).map(el => {
            const r = el.getBoundingClientRect();
            return {t: (el.innerText||el.getAttribute('aria-label')||'').trim().slice(0,40), x: Math.round(r.left+r.width/2), y: Math.round(r.top+r.height/2), w: Math.round(r.width)};
          }).filter(x => x.w > 10)
        })""")
        b.close()
    return brief


def build_and_verify_adapter(
    url: str,
    slug: str,
    source_dir: Path,
    factory_dir: Path,
    max_fix_rounds: int = 2,
    model: str = "gpt-6.3-astra",
) -> dict:
    factory_dir.mkdir(parents=True, exist_ok=True)
    # Prepare compact source context copy & reference template inside factory_dir
    src_copy = factory_dir / "source_ro"
    if not src_copy.exists():
        shutil.copytree(source_dir, src_copy)
    ref_dir = factory_dir / "reference_template"
    ref_dir.mkdir(exist_ok=True)
    shutil.copy2(REPO_ROOT / "examples" / "adapter_template" / "example_bridge.js", ref_dir / "example_bridge.js")
    shutil.copy2(REPO_ROOT / "examples" / "adapter_template" / "example_adapter.py", ref_dir / "example_adapter.py")

    title_png = factory_dir / "01_title_preview.png"
    title_brief = capture_title_preview(url, title_png)
    (factory_dir / "title_brief.json").write_text(json.dumps(title_brief, ensure_ascii=False, indent=2), encoding="utf-8")

    bridge_path = factory_dir / "bridge.js"
    adapter_path = factory_dir / "adapter.py"
    patch_path = factory_dir / "route_patch.json"
    history = []

    for attempt in range(0, max_fix_rounds + 1):
        effort = "medium" if attempt == 0 else "high"
        if attempt == 0:
            prompt = (
                f"你是 GameBenchmark v3.4 的 RSIGames-Play 白盒控制层自动构建工程师。\n"
                f"目标游戏：`{slug}`（URL: {url}）。\n"
                "当前目录里已有：\n"
                "- `source_ro/`：该游戏完整可读源码（HTML/JS/TS/GitHub 源码仓）；\n"
                "- `01_title_preview.png` 与 `title_brief.json`：首屏截图和可见按钮；\n"
                "- `reference_template/example_bridge.js` 与 `example_adapter.py`：标准 RSIGames-Play 协议 v1 参考模板。\n\n"
                "【任务】阅读 `source_ro/` 中该游戏的真实状态变量、胜利/失败条件和键鼠操作绑定，在当前目录生成：\n"
                "1. `bridge.js`：定义 `window.__rsiBridge`，必须包含：\n"
                "   - `startSequence()`：返回合法点击/按键数组（`{type:'click',x,y,ms}` 或 `{type:'key',key,ms}`）用于跨过标题页进入游玩；\n"
                "   - `observe()`：只读读取游戏当前状态，返回 `{observation: {state/flow, ...关键动态数值}, actions: [{id, description}...], counts: {...}, decision_trigger: bool, impact_event: string|null, result: null|'victory'|'defeat', hints: [...]}`；\n"
                "   - `computeInputs(cmd)`：根据 `cmd.action` 返回合法人类输入 `{hold_keys:[], tap_keys:[], mouse_x, mouse_y, click:[x,y], mouse_down:[]}`（如果是 FPS 指针锁游戏可派发限速 MouseEvent mousemove/mousedown）。\n"
                "   - **严禁作弊**：绝不能修改血量/分数/金钱/弹药/敌人数/瞬移或直接调用通关函数！如果核心状态在模块闭包里（window 上访问不到），可以额外写一个 `route_patch.json`（格式 `{\"url_glob\":\"...\",\"find\":\"...\",\"replace\":\"...\"}`）只暴露一个只读 getter（绝不改逻辑）。如果状态在 DOM/全局对象上可直接读取，则不要写 `route_patch.json`。\n"
                "2. `adapter.py`：实现标准 RSIGames-Play 接口 `observe(root)`、`act(root, intent)`、`choose_intent(obs_packet, episode, advice)`、`extract_learning(ep1_report)`。\n"
                "   - Episode 1 走基础策略，Episode 2 结合 `advice` 走优化/进阶策略，真正推进核心玩法（多波/多关/多回合/过弯/交易/战斗）。\n"
                "请仔细检查 JS 与 Python 语法确保零报错，最后用 3 行概括你读到的控制机制与状态字段。\n"
            )
            imgs = [title_png]
        else:
            prev = history[-1]
            selftest_rep = prev["selftest"]
            fail_shots = [
                Path(prev["selftest_dir"]) / "shots" / fn
                for fn in selftest_rep.get("shots", [])[-3:]
                if (Path(prev["selftest_dir"]) / "shots" / fn).is_file()
            ]
            prompt = (
                f"上一版 `bridge.js` / `adapter.py`（第 {attempt} 轮修复）在 30 秒试跑自检中未通过！\n"
                f"自检结果：\n{json.dumps(selftest_rep, ensure_ascii=False, indent=2)[:3500]}\n"
                f"合规告警：{prev.get('violations', [])}\n\n"
                "请结合附带的试跑截图、自检报告里的 `first_obs` / `final_obs` / `events` / `console_errors`，"
                "重新核对 `source_ro/` 源码，直接修复 `bridge.js`、`adapter.py`（以及必要的 `route_patch.json`），确保：\n"
                "1. 能真正离开标题/菜单页进入游玩（`entered_gameplay=true`）；\n"
                "2. `observe()` 返回的 `observation` 非空且随游玩真实动态变化（`state_valid=true`）；\n"
                "3. 合法键鼠操作能引发画面与核心游戏进度推进（`inputs_effective=true`, `progression_ok=true`）；\n"
                "4. 零作弊、零 JS/Python 语法报错。\n"
                "修复后简短汇报根因与改法。"
            )
            imgs = [title_png] + fail_shots

        out_msg = factory_dir / f"codex_attempt_{attempt}.txt"
        cmd = [
            CODEX_BIN,
            "exec",
            "-C", str(factory_dir),
            "-m", model,
            "-c", f'model_reasoning_effort="{effort}"',
            "-c", "mcp_servers.pencil.enabled=false",
            "-c", "mcp_servers.node_repl.enabled=false",
            "-s", "workspace-write",
            "--ephemeral",
            "--skip-git-repo-check",
            "-o", str(out_msg),
        ]
        for im in imgs[:4]:
            cmd.extend(["-i", str(im)])
        cmd.append("-")

        print(f"[adapter_factory] {slug} attempt {attempt}/{max_fix_rounds} (effort={effort})...", flush=True)
        t0 = time.time()
        proc = subprocess.run(cmd, input=prompt, text=True, capture_output=True, timeout=360, env=build_codex_env())
        print(f"[adapter_factory] {slug} attempt {attempt} codex done in {time.time()-t0:.1f}s rc={proc.returncode}", flush=True)

        if not bridge_path.is_file() or not adapter_path.is_file():
            history.append({"attempt": attempt, "error": "missing bridge.js or adapter.py", "selftest": {"passed": False, "checks": {}}})
            continue

        # Syntax check adapter.py and legality check bridge.js
        violations = check_bridge_legality(bridge_path)
        py_chk = subprocess.run([str(VENV_PY), "-m", "py_compile", str(adapter_path)], capture_output=True, text=True)
        if py_chk.returncode != 0:
            violations.append(f"adapter.py syntax error: {py_chk.stderr[:200]}")

        if violations:
            print(f"[adapter_factory] {slug} legality/syntax fail: {violations}", flush=True)
            history.append({"attempt": attempt, "violations": violations, "selftest": {"passed": False, "checks": {}, "events": violations}, "selftest_dir": str(factory_dir)})
            continue

        # Run 30s deterministic 4-item selftest
        st_dir = factory_dir / f"selftest_attempt_{attempt}"
        st_dir.mkdir(parents=True, exist_ok=True)
        st_cmd = [
            str(VENV_PY),
            str(SRC_DIR / "rsi_web_host.py"),
            url,
            "--run-dir", str(st_dir),
            "--slug", slug,
            "--bridge", str(bridge_path),
            "--adapter", str(adapter_path),
            "--selftest", "28",
            "--tick-ms", "65",
            "--settle-ms", "2000",
        ]
        if patch_path.is_file():
            st_cmd.extend(["--route-patch", str(patch_path)])
        st_proc = subprocess.run(st_cmd, capture_output=True, text=True, timeout=110)
        st_rep_path = st_dir / "selftest_report.json"
        if st_rep_path.is_file():
            st_rep = json.loads(st_rep_path.read_text(encoding="utf-8"))
        else:
            st_rep = {"passed": False, "checks": {}, "events": [f"selftest crash rc={st_proc.returncode}: {st_proc.stderr[-300:]}"], "shots": []}

        history.append({"attempt": attempt, "violations": [], "selftest": st_rep, "selftest_dir": str(st_dir)})
        if st_rep.get("passed"):
            print(f"[adapter_factory] {slug} SELFTEST PASSED on attempt {attempt}!", flush=True)
            summary = {
                "ok": True,
                "attempts": attempt + 1,
                "bridge": str(bridge_path),
                "adapter": str(adapter_path),
                "route_patch": str(patch_path) if patch_path.is_file() else None,
                "selftest": st_rep,
                "history": history,
            }
            (factory_dir / "factory_result.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
            return summary

    # All attempts failed -> fallback gracefully to Track A Black-Box
    fail_summary = {
        "ok": False,
        "fallback_to_blackbox": True,
        "attempts": len(history),
        "reason": "Adapter factory failed 30s selftest after auto-fix rounds; falling back cleanly to Track A Black-Box.",
        "history": history,
    }
    (factory_dir / "factory_result.json").write_text(json.dumps(fail_summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[adapter_factory] {slug} FALLBACK to Track A Black-Box after {len(history)} attempts.", flush=True)
    return fail_summary
