# RSIGames-QualityBench

[![License](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)
[![Benchmark](https://img.shields.io/badge/Spec-GameBenchmark_v3.4-0ea5e9.svg)](docs/RUBRIC_SPEC.md)
[![Python](https://img.shields.io/badge/Python-3.10%2B-3776ab.svg)](requirements.txt)
[![Hugging Face](https://img.shields.io/badge/Hugging_Face-Gameplay_Feedback_Dataset-ffd21e.svg)](https://huggingface.co/datasets/maggieliu696/gameplay-feedback-training)

**English** | [简体中文](README.zh-CN.md) | [Architecture](docs/ARCHITECTURE.md) | [Rubric Spec](docs/RUBRIC_SPEC.md) | [Feedback Predictor](docs/FEEDBACK_PREDICTOR.md)

**RSIGames-QualityBench** is an open quality evaluation framework built specifically for **AI-generated games**. It brings real game-industry production and design craft into live browser gameplay and runtime telemetry — answering a straightforward question with verifiable evidence: **is this AI-generated game actually well-built and fun to play?**

---

## News

- **[2026-12]** Released **RSIGames-QualityBench v3.4** (clean framework release, without experimental runs): dual-track play runner, dynamic multi-genre rubric, schemas, and evidence auditing tools.
- **[2026-12]** Published the companion **Gameplay Feedback Dataset** on Hugging Face: [maggieliu696/gameplay-feedback-training](https://huggingface.co/datasets/maggieliu696/gameplay-feedback-training) (actively iterating).
- **[Upcoming]** Companion evaluation scripts (`feedback_predictor/`) and audited benchmark evaluation reports.

---

## Why This Benchmark

Driven by rapid advances in multimodal and spatial reasoning, visually stunning AI-generated games are emerging in large numbers. Yet in stark contrast to their AAA-caliber visuals, most of these titles still fall short in gameplay design, game feel, level design, and underlying engineering stability.

Despite this growing gap, the industry lacks a comprehensive benchmark tailored to **AI-generated games**. Traditional game benchmarks focus mostly on whether an agent can clear a level, missing game feel and craft; unconstrained LLM judges, on the other hand, easily hallucinate scores without real runtime evidence.

**RSIGames-QualityBench** bridges that gap by turning game-industry design know-how into verifiable standards, backed by three core mechanisms:

1. **Dual-Track Play (Black-Box & White-Box)**
   Games with readable source code run through an auto-generated white-box control layer for deeper play, while minified or WASM-only builds are evaluated purely through screenshots and legal keyboard/mouse controls in a network-isolated sandbox. Routing is decided automatically by source readability, and the white-box layer strictly observes state without tampering with game rules.
2. **Dynamic Multi-Genre 100-Point Rubric**
   No single rigid checklist fits every game. Scoring is split across engineering (20 pts), genre-specific gameplay (40 pts), and audiovisual experience (40 pts). The gameplay module routes dynamically across 9 genres plus a general fallback—supporting hybrid games—without hard veto gates, producing reproducible scores once evidence coverage meets the threshold.
3. **Evidence-Grounded Auditing**
   Every grade must point to real screenshots or runtime probe records rather than unsupported model guesses. When late-game content goes unreached due to the AI agent's own motor or perception limits, those gaps are logged under `ai_limitations` instead of penalizing the game.

```mermaid
flowchart TD
    URL["Target Game URL / Source Repo"] --> DET["Source Readability Check + First-Impression Capture\n(src/detect_track.py)"]

    subgraph L1["Runtime Telemetry & Replay (src/gb_session.py)"]
        PROBE["Hardware GPU · Load Speed · FPS & Latency\nDual-Channel Audio · Errors & Responsive Layout"]
        LOG["trace.jsonl Action Log + Keyframe Bursts"]
    end

    DET -->|"Bundled / Minified / WASM"| TA["Track A · Black-Box Play\nIsolated sandbox + screenshots & keyboard/mouse only"]
    DET -->|"Readable Source"| TB_GEN["Track B · Auto Adapter Factory\n(src/adapter_factory.py)"]

    TB_GEN --> TB_CHK{"30s 4-Point Self-Test\nEnter / State / Input / Progress"}
    TB_CHK -->|"Pass"| TB_RUN["White-Box Control Host\n(src/rsi_web_host.py)"]
    TB_CHK -->|"Retry (up to 2x)"| TB_GEN
    TB_CHK -->|"Fallback"| TA

    TA <--> L1
    TB_RUN <--> L1

    L1 --> REV["Independent Blind Review\nCited Runtime Evidence + Dynamic Genre Routing"]
    REV --> SCORE["Deterministic Scorer (src/scorer.py)\n& Ref Auditor (src/audit_v3.py)"]
    SCORE --> OUT["Structured Outputs\nresult.json · report.html · report.md · report_card.json"]
```

---

## Why AI Can Evaluate "Fun" — and How We Do It

A natural first question is: *"Fun" is subjective—how can an AI evaluate it reliably?*

The key is that we never ask an AI to guess whether humans will subjectively fall in love with a game. Instead, we separate "fun" into two layers: **verifiable design craft** underneath, and **subjective player taste** on top.

Most of what makes a game feel good isn't magic—it rests on observable fundamentals: whether a player grasps the goal in 30 seconds, whether controls feel responsive, whether threats are telegraphed fairly, whether different strategies actually pay off, and whether pacing and audiovisual feedback land cleanly. A game missing these fundamentals rarely feels fun, and every one of them can be observed and verified. Subjective player reception, meanwhile, is complemented upstream by our **Gameplay Feedback Predictor**, trained on real player reviews.

In practice, we turn subjective game quality into a reproducible evaluation in three steps:

- **Break industry craft into concrete questions**: Instead of asking *"is this game fun?"*, we encode production and design know-how into concrete checks across 9 genres so every judgment has a clear anchor.
- **Have the AI actually play**: Rather than judging from static screenshots or source code alone, the agent plays inside a real browser—acting, failing, and restarting—while we record FPS, latency, audio, and errors underneath.
- **Anchor every score to runtime evidence**: Every grade must cite real screenshots or telemetry keys, verified automatically before deterministic scoring. Late-game content missed due to agent limits is recorded in `ai_limitations` instead of penalizing the game.

---

## How Scoring Works

Every game is evaluated on a 100-point scale across three dimensions:

| Dimension | Weight | What We Look At |
|---|---:|---|
| **Engineering (`E`)** | **20 pts** | Load speed, input responsiveness, frame-rate stability, console/HTTP cleanliness, multi-viewport layout, and clean restarts (`E1–E5`) |
| **Genre Gameplay (`B`)** | **40 pts** | Dynamically weighted across 1–3 matching genres (each ≥ 20%), with 4 foundational checks and 4 depth checks per genre |
| **Audiovisual & UX (`X`)** | **40 pts** | 30-second onboarding, visual readability, interaction feedback (juice), audio, fairness and telegraphing, pacing, progression, and replay appeal (`X1–X8`) |

Supported **`9 + 1` genres**:
`shooter` · `action_platformer` · `roguelike_survival` · `racing_sports` · `strategy_td` · `card_turn_based` · `simulation_builder` · `puzzle_logic` · `narrative_deduction` · `general_fallback`

See [rubrics/rubric_v3.json](rubrics/rubric_v3.json) and [docs/RUBRIC_SPEC.md](docs/RUBRIC_SPEC.md) for the full item definitions and formulas.

---

## Example Output

Each run produces a structured, auditable `result.json` (illustrative format):

```json
{
  "slug": "example-web-game",
  "track": "whitebox_rsi",
  "status": "SCORED",
  "total_score": 82,
  "coverage_pct": 96.0,
  "modules": { "engineering": 17.6, "genre_special": 31.3, "experience": 33.1 },
  "genre_routing": [
    { "genre": "action_platformer", "weight": 0.65 },
    { "genre": "racing_sports", "weight": 0.35 }
  ],
  "sample_item": {
    "id": "E3",
    "grade": 4,
    "refs": ["probe:raf_fps", "probe:frame_p95_ms", "04_gameplay_burst.png"],
    "evidence": "Hardware Metal GPU verified; median 60+ FPS with P95 frame interval < 16ms."
  },
  "ai_limitations": ["Late-game boss phase not reached within the 65s episode budget."],
  "audit": { "refs_missing": 0, "gpu_renderer_verified": true }
}
```

---

## Quick Start

### 1. Install

```bash
git clone https://github.com/Coolnextai/RSIGames-QualityBench.git
cd RSIGames-QualityBench

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium
```

### 2. Configure Model Backend

- Automated gameplay and blind review use a configurable CLI backend (defaults to `codex` on `PATH`; override Python with `QUALITYBENCH_PYTHON`).
- Switch models freely via `--model <model-id>`.
- Optional: install `ffmpeg` if you want MP4 video encoding.

### 3. Verify & Run

```bash
# Offline syntax & rubric check (no API key or browser needed)
python3 -m py_compile src/*.py
PYTHONPATH=src python3 -c "import scorer; print(len(scorer.RUBRIC['genres']), 'genres loaded')"

# Copy the catalog template and add your target game URL
cp examples/games_catalog.example.json games_catalog.json

# Run the unified v3.4 pipeline
python3 src/run_v34.py --slug example-web-game --model <your-model-id>
```

---

## Companion Module: Gameplay Feedback Predictor

While **QualityBench** evaluates playable builds, our companion sub-project **Gameplay Feedback Predictor** works one step earlier — helping teams compare candidate designs before building full prototypes or running live playtests.

Given two neutral **Design Cards** for the same game (situation, goal, actions, and constraints — no subjective wording), it predicts pairwise direction across **10 player-experience dimensions** (5 fun drivers and 5 friction points), keeping trade-offs visible instead of collapsing them into a single scalar score.

Method docs, schemas, evaluation scripts, and curated examples will be added under `feedback_predictor/`, while the curated structured dataset is hosted on Hugging Face at [maggieliu696/gameplay-feedback-training](https://huggingface.co/datasets/maggieliu696/gameplay-feedback-training). See [docs/FEEDBACK_PREDICTOR.md](docs/FEEDBACK_PREDICTOR.md) for details.

---

## Documentation

| Document | Summary |
|---|---|
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Dual-track routing, runtime probes, white-box adapter factory, and auditing |
| [docs/RUBRIC_SPEC.md](docs/RUBRIC_SPEC.md) | 100-point dynamic rubric, grade curve, hybrid weighting, and coverage gate |
| [docs/FEEDBACK_PREDICTOR.md](docs/FEEDBACK_PREDICTOR.md) | Gameplay Feedback Predictor overview & GitHub / Hugging Face collaboration |
| [schemas/](schemas/) | JSON Schemas for actions, blind reviews, and frontend report cards |
| [CONTRIBUTING.md](CONTRIBUTING.md) | Contribution guidelines and adapter legality rules |

---

## Roadmap

- [x] **v3.4 Clean Framework**: Dual-track runner, runtime telemetry, dynamic `9 + 1` rubric, deterministic scorer, and evidence auditing.
- [ ] **Gameplay Feedback Predictor**: Integrate `feedback_predictor/` evaluation code & continue iterating on the [Hugging Face dataset](https://huggingface.co/datasets/maggieliu696/gameplay-feedback-training).
- [ ] **Benchmark Results & Leaderboard**: Release audited multi-game reports and calibration analysis.
- [ ] **Packaging**: Add `pyproject.toml` and Docker runtime support.

---

## Scope & Limitations

- **Verifiable quality ≠ long-term human retention**: This benchmark evaluates engineering reliability, gameplay craft, and audiovisual feedback under standardized AI play; it does not replace live human playtesting.
- **Separating AI limits from game flaws**: Content missed due to the agent's own motor or perception limits is logged under `ai_limitations` rather than penalized as a game bug.
- **Hardware sensitivity**: Load speed (`E1`) and frame pacing (`E3`) depend on host GPU and network conditions; every run records `gpu_renderer` to prevent silent software-rendering distortion.

---

## Citation

If you use **RSIGames-QualityBench** in your work, please cite it as:

```bibtex
@software{coolnextai2026rsigames_qualitybench,
  title   = {RSIGames-QualityBench: Evidence-Grounded Web Game Quality Evaluation Framework},
  author  = {Coolnextai},
  year    = {2026},
  version = {3.4.0},
  url     = {https://github.com/Coolnextai/RSIGames-QualityBench},
  license = {Apache-2.0}
}
```

---

## License

Licensed under the **Apache License 2.0** — see [LICENSE](LICENSE) for details.
