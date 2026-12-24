# System Architecture (GameBenchmark v3.4)

This document describes the core engineering architecture of **RSIGames-QualityBench** (`GameBenchmark v3.4`).

---

## 1. Design Principles

1. **Single Objective Track Split (Source-Code Readability)**
   - Every target URL or repository is classified deterministically by `src/detect_track.py`:
   - **Track B (White-Box `RSIGames-Play`)**: Selected when readable JS/TS source files or native ES modules are available (readable lines $\ge 30$ and average line length $\le 180$ characters, or a provided source repo).
   - **Track A (Pure Black-Box)**: Selected for minified single-line bundles, obfuscated JS, WASM-only apps, or inaccessible source code.
2. **Zero Cheating & Mandatory Black-Box First Impression**
   - Track B adapters (`bridge.js` + `adapter.py`) may only expose read-only observations and dispatch genuine Playwright keyboard/mouse events. Static checks in `src/adapter_factory.py` reject state-mutation or direct-win calls.
   - Before any Track B bridge is injected, the runtime captures cold-start and title-screen frames (`00_cold`, `01_title`) so `X1` (30-second onboarding clarity) always reflects a genuine first-time player impression.
3. **Hardware-Accelerated Single-Session Telemetry (Layer 0)**
   - Gameplay and telemetry probes run inside the **same** Playwright browser session (`src/gb_session.py`).
   - Hardware GPU rendering is enforced (e.g., ANGLE/Metal on macOS) and `gpu_renderer` is logged to prevent silent fallback to software rendering (`SwiftShader`).
   - Dual-channel audio hooks intercept both `WebAudio` (`AudioContext`) and `HTMLMediaElement.play()`.
4. **Lightweight Practical Auditing (`trace.jsonl` + `ref_audit`)**
   - Every session emits a human-readable `trace.jsonl` action log and a screenshot manifest.
   - `src/audit_v3.py` enforces **anti-hallucination reference auditing**: every screenshot filename and `probe:*` metric cited in the reviewer's JSON output must physically exist in the run directory.
5. **Separation of AI Control Limitations**
   - Failures caused by AI motor precision, perception limits, or unreached late-game stages are logged under `ai_limitations` rather than misattributed as game design bugs.

---

## 2. Pipeline Stages

### Stage 1: Static Detection (`src/detect_track.py`)
- Fetches entry HTML and primary script resources.
- Distinguishes non-web native download pages (`non_web`), readable source projects (`whitebox_rsi`), and opaque bundles (`blackbox`).

### Stage 2A: Track A — Pure Black-Box (`src/gb_session.py` + `src/gb_ctl.py`)
- Runs the gameplay agent inside a network-isolated sandbox.
- Communicates with the live browser supervisor via file-based IPC (`gb_ctl.py`) using only screenshots and legal keyboard/mouse actions.
- Captures 100ms keyframe bursts during high-activity moments and tests restart cleanliness.

### Stage 2B: Track B — Automated White-Box Factory (`src/adapter_factory.py` + `src/rsi_web_host.py`)
1. **Synthesis**: Generates `bridge.js` (`window.__rsiBridge`) and `adapter.py` using `examples/adapter_template/` as reference templates.
2. **Legality Check**: Static regex scan blocks forbidden debug/cheat hooks.
3. **30-Second 4-Point Self-Test**:
   - `entered_gameplay`: Leaves the title screen into active gameplay.
   - `state_valid`: `view.json` populates and updates dynamically.
   - `inputs_effective`: Legal keyboard/mouse inputs produce observable frame/state changes.
   - `progression_ok`: Measurable core progression occurs within 30 seconds.
4. **Auto-Repair & Fallback**: Feeds self-test screenshots, `view.json`, and logs back for up to 2 repair rounds; if still failing, transparently falls back to Track A.

### Stage 3: Independent Blind Review & Deterministic Scoring
- A read-only blind reviewer inspects the collected screenshots, `probe.json`, and `trace.jsonl` and emits structured JSON conforming to `schemas/review_schema.json` (Tier 1) or `schemas/review_schema_t2.json` (Tier 2).
- `src/scorer.py` deterministically computes module scores, coverage percentage, and final integer scores, rendering `result.json`, `report.md`, and `report.html`.
- `src/export_report_cards.py` converts run results into the standardized frontend schema (`schemas/report_card_schema.json`).
