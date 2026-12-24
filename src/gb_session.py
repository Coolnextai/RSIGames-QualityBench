"""Unified single-session Playwright supervisor daemon for GameBenchmark v3.2.

Supports:
- Track A (blackbox): File-based IPC in <run_dir>/ipc/ so sandboxed no-network Codex CLI
  only receives screenshots, visible button hints, and Layer 0 probe metrics.
- Track B (whitebox_rsi): Captures 30s black-box first impression first, then mounts a
  game-specific read-only sensor + legal human input bridge.js and serves the RSIGames-Play
  revision-bound mailbox (rsi/view.json <-> rsi/command.json) inside the SAME Playwright session.
- Always records boot.json, adapter.jsonl, forward SHA-256 chained trace.jsonl, and final.json.
"""
import argparse
import hashlib
import json
import math
import os
import shutil
import signal
import subprocess
import sys
import time
import urllib.parse
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path
from PIL import Image, ImageChops, ImageDraw
from playwright.sync_api import Error as PlaywrightError, sync_playwright

ROOT = Path(__file__).resolve().parent

INIT_PROBE_JS = r"""
(() => {
  if (window.__gbv3) return;
  const st = window.__gbv3 = {
    rafDeltas: [],
    rafCount: 0,
    lastRaf: 0,
    audioStarts: 0,
    webAudioStarts: 0,
    htmlAudioStarts: 0,
    audioPeak: 0,
    audioLivePeak: 0,
    liveFps: null,
    audioClips: 0,
    fcpMs: null,
    inputLatencies: [],
    pendingInputAt: null,
  };
  try {
    const po = new PerformanceObserver((list) => {
      for (const e of list.getEntries()) {
        if (e.name === 'first-contentful-paint' && st.fcpMs === null) {
          st.fcpMs = Math.round(e.startTime * 10) / 10;
        }
      }
    });
    po.observe({ type: 'paint', buffered: true });
  } catch {}
  function tick(ts) {
    if (st.lastRaf > 0) {
      const dt = ts - st.lastRaf;
      if (dt > 0 && dt < 5000) {
        st.rafCount += 1;
        if (st.rafDeltas.length < 12000) {
          st.rafDeltas.push(Math.round(dt * 10) / 10);
        } else if (st.rafCount % 3 === 0) {
          st.rafDeltas[st.rafCount % 12000] = Math.round(dt * 10) / 10;
        }
      }
    }
    if (st.pendingInputAt !== null) {
      const lat = performance.now() - st.pendingInputAt;
      if (lat >= 0 && lat < 3000 && st.inputLatencies.length < 1500) {
        st.inputLatencies.push(Math.round(lat * 10) / 10);
      }
      st.pendingInputAt = null;
    }
    st.lastRaf = ts;
    requestAnimationFrame(tick);
  }
  requestAnimationFrame(tick);
  for (const ev of ['keydown', 'pointerdown', 'mousedown']) {
    window.addEventListener(ev, () => {
      if (st.pendingInputAt === null) st.pendingInputAt = performance.now();
    }, true);
  }
  const taps = new Map();
  let sampleAt = performance.now(), frames = 0;
  setInterval(() => {
    const now = performance.now();
    st.liveFps = Math.round((st.rafCount - frames) * 10000 / (now - sampleAt)) / 10;
    sampleAt = now;
    frames = st.rafCount;
    let peak = 0;
    for (const [ctx, {analyser, buf}] of taps) {
      if (ctx.state === 'closed') taps.delete(ctx);
      if (ctx.state !== 'running') continue;
      try {
        analyser.getFloatTimeDomainData(buf);
        for (const v of buf) peak = Math.max(peak, Math.abs(v));
      } catch {}
    }
    st.audioLivePeak = Math.round(peak * 1000) / 1000;
    st.audioPeak = Math.max(st.audioPeak, st.audioLivePeak);
    if (peak >= 0.99) st.audioClips += 1;
  }, 200);
  // 1) WebAudio tap + start counters
  try {
    const origConnect = AudioNode.prototype.connect;
    AudioNode.prototype.connect = function(dest, ...rest) {
      try {
        if (dest && typeof AudioDestinationNode !== 'undefined' && dest instanceof AudioDestinationNode && !this.context.__gbTap) {
          const ctx = this.context;
          const analyser = ctx.createAnalyser();
          analyser.fftSize = 1024;
          const buf = new Float32Array(analyser.fftSize);
          ctx.__gbTap = analyser;
          origConnect.call(this, analyser);
          origConnect.call(analyser, dest);
          taps.set(ctx, {analyser, buf});
          return dest;
        }
      } catch {}
      return origConnect.apply(this, [dest, ...rest]);
    };
    for (const Cls of [AudioBufferSourceNode, OscillatorNode]) {
      if (!Cls || !Cls.prototype || !Cls.prototype.start) continue;
      const origStart = Cls.prototype.start;
      Cls.prototype.start = function(...args) {
        st.audioStarts += 1;
        st.webAudioStarts += 1;
        return origStart.apply(this, args);
      };
    }
  } catch {}
  // 2) HTMLAudioElement / HTMLMediaElement play counter
  try {
    if (typeof HTMLMediaElement !== 'undefined' && HTMLMediaElement.prototype.play) {
      const origPlay = HTMLMediaElement.prototype.play;
      HTMLMediaElement.prototype.play = function(...args) {
        st.audioStarts += 1;
        st.htmlAudioStarts += 1;
        return origPlay.apply(this, args);
      };
    }
  } catch {}
})();
"""


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha256_file(p: Path) -> str:
    return sha256_bytes(p.read_bytes())


def atomic_write_json(path: Path, data: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.{os.getpid()}.tmp"
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def percentile(arr, p):
    if not arr:
        return None
    s = sorted(arr)
    idx = min(len(s) - 1, max(0, math.ceil(p * len(s)) - 1))
    return round(float(s[idx]), 1)


def get_page_brief(page) -> dict:
    try:
        return page.evaluate("""() => {
          const vw = innerWidth, vh = innerHeight;
          const text = (document.body?.innerText || '').trim().slice(0, 1400);
          const btns = [];
          for (const el of document.querySelectorAll('button, [role="button"], a, input[type="button"], input[type="submit"], select')) {
            const r = el.getBoundingClientRect();
            if (r.width < 8 || r.height < 8 || r.bottom < 0 || r.top > vh || r.right < 0 || r.left > vw) continue;
            const st = getComputedStyle(el);
            if (st.visibility === 'hidden' || st.display === 'none' || parseFloat(st.opacity) < 0.05) continue;
            const label = (el.innerText || el.getAttribute('aria-label') || el.value || el.title || '').trim().replace(/\\s+/g, ' ').slice(0, 50);
            btns.push({label, x: Math.round(r.left + r.width/2), y: Math.round(r.top + r.height/2), w: Math.round(r.width), h: Math.round(r.height)});
            if (btns.length >= 35) break;
          }
          const canvases = [];
          for (const c of document.querySelectorAll('canvas')) {
            const r = c.getBoundingClientRect();
            if (r.width >= 32 && r.height >= 32) {
              canvases.push({x: Math.round(r.left), y: Math.round(r.top), w: Math.round(r.width), h: Math.round(r.height)});
            }
          }
          const overflowX = document.documentElement.scrollWidth > vw + 2;
          const overflowY = document.documentElement.scrollHeight > vh + 2;
          return { vw, vh, url: location.href, title: document.title, text, buttons: btns, canvases, overflowX, overflowY };
        }""")
    except Exception as exc:
        return {"vw": 1280, "vh": 720, "url": page.url, "title": "", "text": "", "buttons": [], "canvases": [], "overflowX": False, "overflowY": False, "brief_error": str(exc)[:120]}


def collect_probe_stats(page, console_errs, page_errs, http_errs, req_fails, viewport_checks, external_hosts, main_status) -> dict:
    try:
        st = page.evaluate("""() => {
          const g = window.__gbv3 || {};
          const nav = performance.getEntriesByType('navigation')[0];
          const dcl = nav ? Math.round(nav.domContentLoadedEventEnd * 10) / 10 : null;
          const loadEnd = nav ? Math.round(nav.loadEventEnd * 10) / 10 : null;
          const paint = performance.getEntriesByType('paint').find(e => e.name === 'first-contentful-paint');
          const fcp = g.fcpMs ?? (paint ? Math.round(paint.startTime * 10) / 10 : null);
          let gpu = null;
          try {
            const c = document.createElement('canvas');
            const gl = c.getContext('webgl2') || c.getContext('webgl');
            if (gl) {
              const ext = gl.getExtension('WEBGL_debug_renderer_info');
              gpu = ext ? gl.getParameter(ext.UNMASKED_RENDERER_WEBGL) : gl.getParameter(gl.RENDERER);
            }
          } catch {}
          return {
            fcpMs: fcp,
            dclMs: dcl,
            loadEndMs: loadEnd,
            gpuRenderer: gpu,
            rafDeltas: g.rafDeltas || [],
            rafCount: g.rafCount || 0,
            inputLatencies: g.inputLatencies || [],
            audioStarts: g.audioStarts || 0,
            webAudioStarts: g.webAudioStarts || 0,
            htmlAudioStarts: g.htmlAudioStarts || 0,
            audioPeak: g.audioPeak || 0,
            audioClips: g.audioClips || 0,
          };
        }""")
    except Exception:
        st = {"fcpMs": None, "dclMs": None, "loadEndMs": None, "rafDeltas": [], "rafCount": 0, "inputLatencies": [], "audioStarts": 0, "webAudioStarts": 0, "htmlAudioStarts": 0, "audioPeak": 0, "audioClips": 0}
    deltas = st["rafDeltas"]
    avg_dt = sum(deltas) / len(deltas) if deltas else None
    fps = round(1000.0 / avg_dt, 1) if avg_dt and avg_dt > 0 else None
    spikes = sum(1 for d in deltas if d > 50.0)
    return {
        "main_http_status": main_status,
        "gpu_renderer": st.get("gpuRenderer"),
        "fcp_ms": st["fcpMs"],
        "dcl_ms": st["dclMs"],
        "load_end_ms": st["loadEndMs"],
        "raf_samples": len(deltas),
        "raf_total_frames": st.get("rafCount", len(deltas)),
        "avg_fps": fps,
        "raf_p95_ms": percentile(deltas, 0.95),
        "raf_max_ms": round(max(deltas), 1) if deltas else None,
        "raf_spikes_gt50ms": spikes,
        "input_samples": len(st["inputLatencies"]),
        "input_latency_p95_ms": percentile(st["inputLatencies"], 0.95),
        "audio_starts": st["audioStarts"],
        "web_audio_starts": st["webAudioStarts"],
        "html_audio_starts": st["htmlAudioStarts"],
        "audio_peak": st["audioPeak"],
        "audio_clips": st["audioClips"],
        "console_errors": len(console_errs),
        "page_errors": len(page_errs),
        "http_errors": len(http_errs),
        "request_failures": len(req_fails),
        "console_error_samples": console_errs[:8],
        "page_error_samples": page_errs[:8],
        "http_error_samples": http_errs[:8],
        "external_hosts": sorted(external_hosts)[:20],
        "viewport_checks": viewport_checks,
    }


def finalize_video(run_dir: Path) -> str:
    """Publish only a complete MP4. Keep the source for recovery on any encoder failure."""
    raw = run_dir / "video_raw"
    source = raw / "main.webm"
    if not source.is_file():
        files = list(raw.glob("*.webm"))
        if len(files) != 1:
            raise RuntimeError(f"Expected one main recording in {raw}, found {len(files)}")
        source = files[0]
    output = run_dir / "recording.mp4"
    temp = raw / "recording.mp4"
    proc = subprocess.run([
        "ffmpeg", "-y", "-i", str(source), "-c:v", "libx264", "-preset", "fast",
        "-crf", "23", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(temp),
    ], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    if proc.returncode or not temp.is_file() or not temp.stat().st_size:
        raise RuntimeError(f"Video conversion failed: {proc.stderr[-500:]}")
    temp.replace(output)
    shutil.rmtree(raw)
    return output.name


class LiveHud:
    """One controller per main page. Keep elapsed time and decision count across reloads."""
    def __init__(self, page, slug, track, model, errors):
        self.page = page
        self.errors = errors
        self.config = dict(slug=slug, track=track, model="GPT-6.3 Astra" if model == "gpt-6.3-astra" else model)
        self.start = time.monotonic()
        self.step = 0
        self.effects = []
        self.ready = False
        self.video = {}
        page.on("domcontentloaded", self.init)

    def init(self, *_):
        self.ready = False
        self.effects.clear()
        self.page.evaluate("""opts => {
            let gpu = null;
            try {
                const c = document.createElement('canvas');
                const gl = c.getContext('webgl2') || c.getContext('webgl');
                if (gl) {
                    const ext = gl.getExtension('WEBGL_debug_renderer_info');
                    gpu = gl.getParameter(ext ? ext.UNMASKED_RENDERER_WEBGL : gl.RENDERER);
                    gl.getExtension('WEBGL_lose_context')?.loseContext();
                }
            } catch {}
            window.__gbHud.init({...opts, gpu});
        }""", dict(self.config, elapsedMs=(time.monotonic()-self.start)*1000, step=self.step))
        self.ready = True
        self.sync_errors()

    def sync_errors(self):
        if self.ready:
            counts = dict(zip(("console", "page", "http"), map(len, self.errors)))
            try:
                self.page.evaluate("e => window.__gbHud?.setErrors(e)", counts)
            except PlaywrightError:
                # During navigation the next document receives the accumulated counts.
                self.ready = False

    def push(self, action, *, inputOnly=False, **fields):
        if not inputOnly:
            self.step += 1
        if action in ("click", "dblclick", "burst_click", "drag"):
            self.effects.append((time.monotonic() + 1, fields))
        self.page.evaluate("e => window.__gbHud.pushAction(e)",
                           dict(step=self.step, action=action, inputOnly=inputOnly, **fields))

    def frame(self, changed):
        self.page.evaluate("e => window.__gbHud.pushAction(e)",
                           dict(step=self.step, updateOnly=True, frameChanged=changed))

    def active_effects(self):
        now = time.monotonic()
        self.effects = [(end, fx) for end, fx in self.effects if end >= now]
        return [fx for _, fx in self.effects]

    def finish(self, run_dir):
        try:
            # Playwright also records popups. Only publish the controlled page.
            source = Path(self.page.video.path())
            source.replace(run_dir / "video_raw" / "main.webm")
            self.video["video"] = finalize_video(run_dir)
        except (OSError, RuntimeError, PlaywrightError) as exc:
            self.video["video_error"] = str(exc)
            print(f"[video] {exc}", file=sys.stderr, flush=True)


def open_session(stack, browser, run_dir, slug, track, model, errors, *, record=True):
    options = {}
    if record:
        options.update(record_video_dir=str(run_dir / "video_raw"),
                       record_video_size={"width": 1280, "height": 720})
    context = browser.new_context(viewport={"width": 1280, "height": 720}, device_scale_factor=1, **options)
    context.add_init_script(INIT_PROBE_JS)
    if record:
        context.add_init_script(path=ROOT / "ai_hud.js")
    page = context.new_page()
    hud = LiveHud(page, slug, track, model, errors) if record else None
    # ExitStack runs in reverse order, even on exceptions and early selftest returns.
    if hud:
        stack.callback(hud.finish, run_dir)
    stack.callback(browser.close)
    stack.callback(context.close)
    stack.callback(page.close)

    def report(index, message):
        errors[index].append(message)
        if hud:
            hud.sync_errors()

    page.on("console", lambda m: report(0, m.text[:220]) if m.type == "error" else None)
    page.on("pageerror", lambda e: report(1, str(e)[:220]))
    page.on("response", lambda r: report(2, f"{r.status} {r.url[:140]}") if r.status >= 400 else None)
    return context, page, hud


CLEAN_SHOTS = {"00_cold.png", "01_title.png", "98_wide_1920x1080.png", "99_narrow_390x844.png"}
HUD_PREVIEW = "50_hud_preview.png"


class AuditLogger:
    """v3.4 lightweight replay & manifest logger (no unnecessary SHA-256 hash chain)."""
    def __init__(self, run_dir: Path, session_id: str, url: str, slug: str, track: str, tier: int):
        self.run_dir = run_dir
        self.session_id = session_id
        self.trace_path = run_dir / "trace.jsonl"
        self.rev = 0
        self.manifest = {}
        self.hud = None
        self.previous = None
        self.previous_fx = []
        self.trace_path.write_text("", encoding="utf-8")

    def save_shot(self, page, fname: str, label: str, update_latest: bool = True) -> tuple[Path, str]:
        p = self.run_dir / "shots" / fname
        p.parent.mkdir(parents=True, exist_ok=True)
        hide = self.hud and fname in CLEAN_SHOTS
        effects = self.hud.active_effects() if self.hud and not hide else []
        try:
            if hide:
                page.evaluate("() => window.__gbHud.setVisible(false)")
                page.wait_for_timeout(5)
            raw = page.screenshot(path=str(p), type="png")
        finally:
            if hide:
                page.evaluate("() => window.__gbHud.setVisible(true)")
        digest = hashlib.md5(raw).hexdigest()[:12]
        if self.hud and fname != HUD_PREVIEW and (not fname.startswith("burst_") or update_latest) and not fname.startswith(("98_", "99_")):
            digest = self._game_fingerprint(p, digest, effects)
        self.manifest[fname] = {"label": label, "at": round(time.time(), 2), "bytes": len(raw)}
        if update_latest:
            latest = self.run_dir / "ipc" / "latest.png"
            latest.parent.mkdir(parents=True, exist_ok=True)
            tmp = latest.parent / f".latest_{os.getpid()}.png"
            shutil.copy2(p, tmp)
            os.replace(tmp, latest)
        return p, digest

    def _game_fingerprint(self, path, digest, effects):
        # Compare only visible game pixels. Mask transient marks in BOTH frames so their
        # appearance and disappearance cannot register as a game response.
        with Image.open(path) as image:
            current = image.crop((0, 0, image.width - 304, image.height)).convert("RGB")
        if self.previous:
            old, old_digest = self.previous
            diff = ImageChops.difference(current, old)
            draw = ImageDraw.Draw(diff)
            for fx in self.previous_fx + effects:
                x, y = fx["x"], fx["y"]
                if "x2" in fx:
                    draw.line((x, y, fx["x2"], fx["y2"]), fill=0, width=32)
                    x2, y2 = fx["x2"], fx["y2"]
                    draw.ellipse((x2-16, y2-16, x2+16, y2+16), fill=0)
                draw.ellipse((x-48, y-48, x+48, y+48), fill=0)
            if not diff.getbbox():
                digest = old_digest
        self.previous = current, digest
        self.previous_fx = effects
        return digest

    def preview(self, page):
        if self.hud and HUD_PREVIEW not in self.manifest:
            self.save_shot(page, HUD_PREVIEW, "AI 实测实时悬浮窗预览", update_latest=False)

    def record(self, req_id: str, action: str, args: dict, start_t: float, end_t: float, status: str,
               frame_changed: bool, shot: str | None = None, shot_sha: str | None = None, note: str = ""):
        self.rev += 1
        row = {
            "n": self.rev,
            "session": self.session_id,
            "id": req_id,
            "start": round(start_t, 3),
            "end": round(end_t, 3),
            "action": action,
            "args": args,
            "status": status,
            "frame_changed": frame_changed,
            "shot": shot,
            "note": note,
        }
        with self.trace_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

    def seal(self, exit_code: int = 0):
        atomic_write_json(
            self.run_dir / "final.json",
            {
                "exit": exit_code,
                "session": self.session_id,
                "n": self.rev,
                "verified_shots": len(self.manifest),
                "ended_at": datetime.now().isoformat(),
            },
        )


def run_daemon(url: str, run_dir: Path, slug: str, track: str, tier: int, max_idle_sec: int = 1200,
               model: str = "gpt-6.3-astra"):
    t_start = time.time()
    session_id = f"{slug}-{int(t_start)}"
    ipc_dir = run_dir / "ipc"
    shots_dir = run_dir / "shots"
    ipc_dir.mkdir(parents=True, exist_ok=True)
    shots_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(ROOT / "gb_ctl.py", run_dir / "gb_ctl.py")

    cmd_file = ipc_dir / "cmd.json"
    resp_file = ipc_dir / "resp.json"
    ready_file = ipc_dir / "ready.json"

    logger = AuditLogger(run_dir, session_id, url, slug, track, tier)
    console_errs, page_errs, http_errs, req_fails = [], [], [], []
    external_hosts = set()
    viewport_checks = {}
    base_host = urllib.parse.urlparse(url).netloc
    stop_flag = False

    def _sig_handler(signum, frame):
        nonlocal stop_flag
        stop_flag = True

    signal.signal(signal.SIGTERM, _sig_handler)
    signal.signal(signal.SIGINT, _sig_handler)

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
            stack, browser, run_dir, slug, track, model,
            (console_errs, page_errs, http_errs),
        )
        logger.hud = hud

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

        # Initial navigation & cold frames
        t0 = time.time()
        main_status = None
        nav_error = None
        try:
            resp_nav = page.goto(url, wait_until="domcontentloaded", timeout=45000)
            main_status = resp_nav.status if resp_nav else None
        except Exception as exc:
            nav_error = str(exc)[:220]

        page.wait_for_timeout(900)
        _, cold_sha = logger.save_shot(page, "00_cold.png", "冷启动 0.9s 首帧")
        logger.record("boot_cold", "goto", {"url": url, "http_status": main_status}, t0, time.time(),
                      "completed" if not nav_error else "failed", True, "00_cold.png", cold_sha, nav_error or "")

        try:
            page.wait_for_load_state("networkidle", timeout=10000)
        except Exception:
            pass
        page.wait_for_timeout(1200)
        t1 = time.time()
        _, title_sha = logger.save_shot(page, "01_title.png", "加载稳定后初始标题画面")
        brief0 = get_page_brief(page)
        viewport_checks["1280x720"] = {"overflowX": brief0["overflowX"], "overflowY": brief0["overflowY"]}
        logger.record("boot_title", "settle", {}, t1, time.time(), "completed", title_sha != cold_sha, "01_title.png", title_sha)

        last_shot_sha = title_sha
        step_counter = 0
        burst_counter = 0
        last_activity = time.time()
        finished = False

        atomic_write_json(ready_file, {
            "ready": True,
            "pid": os.getpid(),
            "session": session_id,
            "url": url,
            "main_http_status": main_status,
            "nav_error": nav_error,
            "title": brief0.get("title", ""),
            "latest_shot": "ipc/latest.png",
        })
        print(f"[gb_session] READY {slug} ({track}, http={main_status}) dir={run_dir}", flush=True)

        while not finished and not stop_flag:
            if time.time() - last_activity > max_idle_sec:
                print(f"[gb_session] Idle timeout ({max_idle_sec}s), auto-finishing.", flush=True)
                break
            if not cmd_file.exists():
                page.wait_for_timeout(50)
                continue
            try:
                raw_cmd = cmd_file.read_text(encoding="utf-8")
                cmd_file.unlink(missing_ok=True)
                req = json.loads(raw_cmd)
            except Exception:
                page.wait_for_timeout(50)
                continue

            last_activity = time.time()
            req_id = req.get("id", f"auto_{step_counter}")
            cmd = req.get("cmd", "")
            args = req.get("args", {}) or {}
            st_t = time.time()
            ok = True
            err_msg = ""
            extra = {}

            def show_action(**fields):
                hud.push(cmd, subgoal=args.get("subgoal") or req.get("subgoal") or args.get("note"), **fields)


            try:
                if cmd == "observe":
                    show_action()
                    step_counter += 1
                    fn = f"step_{step_counter:03d}.png"
                    _, new_sha = logger.save_shot(page, fn, f"观察帧 #{step_counter} {args.get('note','')}".strip())
                    changed = new_sha != last_shot_sha
                    last_shot_sha = new_sha
                    logger.record(req_id, cmd, args, st_t, time.time(), "completed", changed, fn, new_sha)
                    extra = {"shot": fn, "latest": "ipc/latest.png", "frame_changed": changed, "brief": get_page_brief(page)}

                elif cmd in ("click", "dblclick"):
                    x = max(1, min(1278, int(args.get("x", 640))))
                    y = max(1, min(718, int(args.get("y", 360))))
                    btn = args.get("button", "left")
                    wait_ms = max(100, min(3000, int(args.get("ms", 350))))
                    if cmd == "dblclick":
                        page.mouse.dblclick(x, y, button=btn)
                    else:
                        page.mouse.click(x, y, button=btn)
                    show_action(x=x, y=y, detail=f"({x}, {y}) {btn}" if btn != "left" else "")
                    page.wait_for_timeout(wait_ms)
                    step_counter += 1
                    fn = f"step_{step_counter:03d}.png"
                    _, new_sha = logger.save_shot(page, fn, f"步骤 #{step_counter} {cmd}({x},{y})")
                    changed = new_sha != last_shot_sha
                    last_shot_sha = new_sha
                    logger.record(req_id, cmd, args, st_t, time.time(), "completed", changed, fn, new_sha)
                    extra = {"shot": fn, "latest": "ipc/latest.png", "frame_changed": changed, "brief": get_page_brief(page)}

                elif cmd == "move":
                    x = max(1, min(1278, int(args.get("x", 640))))
                    y = max(1, min(718, int(args.get("y", 360))))
                    page.mouse.move(x, y)
                    show_action(x=x, y=y)
                    page.wait_for_timeout(max(50, min(1500, int(args.get("ms", 150)))))
                    step_counter += 1
                    fn = f"step_{step_counter:03d}.png"
                    _, new_sha = logger.save_shot(page, fn, f"步骤 #{step_counter} move({x},{y})")
                    changed = new_sha != last_shot_sha
                    last_shot_sha = new_sha
                    logger.record(req_id, cmd, args, st_t, time.time(), "completed", changed, fn, new_sha)
                    extra = {"shot": fn, "latest": "ipc/latest.png", "frame_changed": changed, "brief": get_page_brief(page)}

                elif cmd == "drag":
                    x1 = max(1, min(1278, int(args.get("x1", 640))))
                    y1 = max(1, min(718, int(args.get("y1", 360))))
                    x2 = max(1, min(1278, int(args.get("x2", 640))))
                    y2 = max(1, min(718, int(args.get("y2", 360))))
                    page.mouse.move(x1, y1)
                    page.mouse.down()
                    page.mouse.move(x2, y2, steps=12)
                    page.mouse.up()
                    show_action(x=x1, y=y1, x2=x2, y2=y2)
                    page.wait_for_timeout(max(120, min(2000, int(args.get("ms", 400)))))
                    step_counter += 1
                    fn = f"step_{step_counter:03d}.png"
                    _, new_sha = logger.save_shot(page, fn, f"步骤 #{step_counter} drag({x1},{y1}->{x2},{y2})")
                    changed = new_sha != last_shot_sha
                    last_shot_sha = new_sha
                    logger.record(req_id, cmd, args, st_t, time.time(), "completed", changed, fn, new_sha)
                    extra = {"shot": fn, "latest": "ipc/latest.png", "frame_changed": changed, "brief": get_page_brief(page)}

                elif cmd == "key":
                    k = str(args.get("key", "")).strip()
                    dur = max(30, min(4000, int(args.get("ms", 160))))
                    if not k:
                        raise ValueError("key is required")
                    if k:
                        page.keyboard.down(k)
                        show_action(keys=[k], durationMs=dur)
                        page.wait_for_timeout(dur)
                        page.keyboard.up(k)
                        page.wait_for_timeout(140)
                    step_counter += 1
                    fn = f"step_{step_counter:03d}.png"
                    _, new_sha = logger.save_shot(page, fn, f"步骤 #{step_counter} key({k},{dur}ms)")
                    changed = new_sha != last_shot_sha
                    last_shot_sha = new_sha
                    logger.record(req_id, cmd, args, st_t, time.time(), "completed", changed, fn, new_sha)
                    extra = {"shot": fn, "latest": "ipc/latest.png", "frame_changed": changed, "brief": get_page_brief(page)}

                elif cmd == "keys_hold":
                    keys = [str(k).strip() for k in args.get("keys", []) if str(k).strip()]
                    dur = max(50, min(5000, int(args.get("ms", 800))))
                    if not keys:
                        raise ValueError("keys are required")
                    for k in keys:
                        page.keyboard.down(k)
                    show_action(keys=keys, durationMs=dur)
                    page.wait_for_timeout(dur)
                    for k in reversed(keys):
                        page.keyboard.up(k)
                    page.wait_for_timeout(120)
                    step_counter += 1
                    fn = f"step_{step_counter:03d}.png"
                    _, new_sha = logger.save_shot(page, fn, f"步骤 #{step_counter} keys_hold({','.join(keys)},{dur}ms)")
                    changed = new_sha != last_shot_sha
                    last_shot_sha = new_sha
                    logger.record(req_id, cmd, args, st_t, time.time(), "completed", changed, fn, new_sha)
                    extra = {"shot": fn, "latest": "ipc/latest.png", "frame_changed": changed, "brief": get_page_brief(page)}

                elif cmd == "type":
                    txt = str(args.get("text", ""))
                    show_action(detail=f"{len(txt)} chars")
                    if txt:
                        page.keyboard.type(txt, delay=35)
                    page.wait_for_timeout(max(100, min(1500, int(args.get("ms", 250)))))
                    step_counter += 1
                    fn = f"step_{step_counter:03d}.png"
                    _, new_sha = logger.save_shot(page, fn, f"步骤 #{step_counter} type")
                    changed = new_sha != last_shot_sha
                    last_shot_sha = new_sha
                    logger.record(req_id, cmd, args, st_t, time.time(), "completed", changed, fn, new_sha)
                    extra = {"shot": fn, "latest": "ipc/latest.png", "frame_changed": changed, "brief": get_page_brief(page)}

                elif cmd == "wheel":
                    x = max(1, min(1278, int(args.get("x", 640))))
                    y = max(1, min(718, int(args.get("y", 360))))
                    dy = max(-1600, min(1600, int(args.get("dy", 240))))
                    page.mouse.move(x, y)
                    page.mouse.wheel(0, dy)
                    show_action(x=x, y=y, detail=f"({x}, {y}) Δ{dy}")
                    page.wait_for_timeout(250)
                    step_counter += 1
                    fn = f"step_{step_counter:03d}.png"
                    _, new_sha = logger.save_shot(page, fn, f"步骤 #{step_counter} wheel({dy})")
                    changed = new_sha != last_shot_sha
                    last_shot_sha = new_sha
                    logger.record(req_id, cmd, args, st_t, time.time(), "completed", changed, fn, new_sha)
                    extra = {"shot": fn, "latest": "ipc/latest.png", "frame_changed": changed, "brief": get_page_brief(page)}

                elif cmd == "wait":
                    dur = max(100, min(8000, int(args.get("ms", 1000))))
                    show_action(detail=f"{dur} ms")
                    page.wait_for_timeout(dur)
                    step_counter += 1
                    fn = f"step_{step_counter:03d}.png"
                    _, new_sha = logger.save_shot(page, fn, f"步骤 #{step_counter} wait({dur}ms)")
                    changed = new_sha != last_shot_sha
                    last_shot_sha = new_sha
                    logger.record(req_id, cmd, args, st_t, time.time(), "completed", changed, fn, new_sha)
                    extra = {"shot": fn, "latest": "ipc/latest.png", "frame_changed": changed, "brief": get_page_brief(page)}

                elif cmd in ("burst_click", "burst_key"):
                    burst_counter += 1
                    frames = max(2, min(6, int(args.get("frames", 5))))
                    interval = max(80, min(250, int(args.get("interval_ms", 120))))
                    b_shots = []
                    if cmd == "burst_click":
                        x = max(1, min(1278, int(args.get("x", 640))))
                        y = max(1, min(718, int(args.get("y", 360))))
                        page.mouse.click(x, y)
                        show_action(x=x, y=y)
                    else:
                        k = str(args.get("key", "Space")).strip()
                        hold = max(40, min(500, int(args.get("hold_ms", 180))))
                        page.keyboard.down(k)
                        show_action(keys=[k], durationMs=hold)
                        page.wait_for_timeout(hold)
                        page.keyboard.up(k)
                    for fi in range(frames):
                        bfn = f"burst_{burst_counter:02d}_f{fi}.png"
                        _, bsha = logger.save_shot(page, bfn, f"100ms 连拍 #{burst_counter} 帧 {fi+1}/{frames} ({cmd})", update_latest=(fi == frames - 1))
                        b_shots.append(bfn)
                        if fi < frames - 1:
                            page.wait_for_timeout(interval)
                    changed = bsha != last_shot_sha
                    last_shot_sha = bsha
                    logger.record(req_id, cmd, args, st_t, time.time(), "completed", changed, b_shots[-1], bsha)
                    extra = {"shots": b_shots, "latest": "ipc/latest.png", "frame_changed": changed, "brief": get_page_brief(page)}

                elif cmd == "reload":
                    page.reload(wait_until="domcontentloaded", timeout=30000)
                    show_action()
                    page.wait_for_timeout(max(500, min(5000, int(args.get("wait_ms", 1500)))))
                    step_counter += 1
                    fn = f"step_{step_counter:03d}_reload.png"
                    _, new_sha = logger.save_shot(page, fn, f"重开/刷新校验帧 #{step_counter}")
                    changed = new_sha != last_shot_sha
                    last_shot_sha = new_sha
                    logger.record(req_id, cmd, args, st_t, time.time(), "completed", changed, fn, new_sha)
                    extra = {"shot": fn, "latest": "ipc/latest.png", "frame_changed": changed, "brief": get_page_brief(page)}

                elif cmd == "finish_capture":
                    finished = True
                    extra = {"finishing": True}
                    logger.record(req_id, cmd, args, st_t, time.time(), "completed", False)

                else:
                    ok = False
                    err_msg = f"unsupported or disallowed cmd: {cmd}"
                    logger.record(req_id, cmd, args, st_t, time.time(), "failed", False, note=err_msg)
            except Exception as exc:
                ok = False
                err_msg = str(exc)[:220]
                logger.record(req_id, cmd, args, st_t, time.time(), "failed", False, note=err_msg)

            if "frame_changed" in extra:
                hud.frame(extra["frame_changed"])
                if hud.step >= 3:
                    logger.preview(page)
            ps = collect_probe_stats(page, console_errs, page_errs, http_errs, req_fails, viewport_checks, external_hosts, main_status)
            resp_payload = {
                "id": req_id,
                "ok": ok,
                "error": err_msg,
                "elapsed_s": round(time.time() - t_start, 1),
                "probe_live": {
                    "fps": ps["avg_fps"],
                    "raf_p95_ms": ps["raf_p95_ms"],
                    "audio_starts": ps["audio_starts"],
                    "input_samples": ps["input_samples"],
                    "console_errors": ps["console_errors"],
                    "page_errors": ps["page_errors"],
                    "http_errors": ps["http_errors"],
                },
                **extra,
            }
            atomic_write_json(resp_file, resp_payload)

        if hud.step:
            logger.preview(page)

        # Multi-viewport checks in the SAME live session before closing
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
        "track": track,
        "tier": tier,
        "started_at": datetime.fromtimestamp(t_start).strftime("%Y%m%d_%H%M%S"),
        "total_duration_sec": duration,
        "play_steps": step_counter,
        "burst_sets": burst_counter,
        "summary": probe_summary,
        "screenshots": logger.manifest,
    }
    atomic_write_json(run_dir / "probe_metrics.json", probe_data)
    logger.seal(0)
    print(
        f"[gb_session] SEALED {slug} | steps={step_counter} bursts={burst_counter} "
        f"FPS={probe_summary.get('avg_fps')} Audio={probe_summary.get('audio_starts')} "
        f"Err={probe_summary.get('console_errors',0)}+{probe_summary.get('page_errors',0)}",
        flush=True,
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("url")
    ap.add_argument("--run-dir", type=Path, required=True)
    ap.add_argument("--model", default="gpt-6.3-astra")
    ap.add_argument("--slug", required=True)
    ap.add_argument("--track", choices=["blackbox", "whitebox_rsi"], default="blackbox")
    ap.add_argument("--tier", type=int, default=1)
    ap.add_argument("--max-idle", type=int, default=1200)
    a = ap.parse_args()
    run_daemon(a.url, a.run_dir, a.slug, a.track, a.tier, a.max_idle, a.model)
