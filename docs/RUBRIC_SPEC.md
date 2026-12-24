# Rubric & Scoring Specification (v3.4)

The machine-readable rubric is stored in [rubrics/rubric_v3.json](../rubrics/rubric_v3.json).

---

## 1. Unified 100-Point Structure

| Module | Weight | Items | Description |
|---|---:|---|---|
| **Module A: Engineering Foundation** | **20 pts** | `E1–E5` (4 pts each) | Entry & load speed (`FCP`), input latency P95, frame-time P95 & stability, error cleanliness & responsive layout, fault tolerance & clean restart. |
| **Module B: Dynamic Genre-Specific Gameplay** | **40 pts** | 8 items per genre (4 Basic + 4 Depth) | Dynamically routed across 9 specialized genres + `general_fallback`. Supports pure-genre (`100%`) or hybrid multi-genre weighting (up to 3 genres, each $\ge 20\%$). |
| **Module C: Audiovisual & Player Experience** | **40 pts** | `X1–X8` (5 pts each) | 30-second UI onboarding, art readability, interaction feedback (juice), audio support, fairness & telegraphing, pacing, progression feedback, theme cohesion & replay appeal. |

---

## 2. Dynamic `9 + 1` Genre Catalog

| Key | Genre | Example Sub-Genres |
|---|---|---|
| `shooter` | Shooter | FPS, top-down shooter, bullet-hell / space shooter |
| `action_platformer` | Action Platformer & Arcade | Platformer, endless runner, beat-'em-up, classic arcade |
| `roguelike_survival` | Roguelike & Survival | Survivors-like, backpack/deck roguelike, dungeon crawler |
| `racing_sports` | Racing & Physics Sports | Racing, skiing, billiards, golf, physics ball sports |
| `strategy_td` | Strategy & Tower Defense | Tower defense, light RTS, base defense |
| `card_turn_based` | Card & Turn-Based Combat | Deckbuilders, turn-based RPG, artillery, tactics |
| `simulation_builder` | Simulation & Builder | Tycoon, resource management, crafting, city/base builder |
| `puzzle_logic` | Puzzle & Logic | Spatial/match puzzles, sokoban, logic & programming puzzles |
| `narrative_deduction` | Narrative & Deduction | Interactive fiction, visual novel, detective/mystery |
| `general_fallback` | General / Experimental | Experimental or unclassifiable mechanics |

---

## 3. Deterministic Scoring Rules (`src/scorer.py`)

### Grade Curve (1–5 Scale)
| Grade | Percentage | Meaning |
|---:|---:|---|
| **1** | `20%` | Broken, missing, or severely defective |
| **2** | `45%` | Limited / major usability or design friction |
| **3** | `70%` | Solid baseline / playable and coherent |
| **4** | `88%` | Strong execution verified across gameplay evidence |
| **5** | `100%` | Benchmark-grade; requires Tier 2 multi-episode or boundary/counterfactual verification |

### Hybrid Genre Formula
For a game routed across $k \in \{1, 2, 3\}$ genres with weights $w_i \ge 0.20$ ($\sum w_i = 1$) and normalized genre percentage scores $S_i \in [0, 100]$:

$$B_{\text{score}} = 40 \times \sum_{i=1}^{k} w_i \cdot \frac{S_i}{100}$$

### `N/A` Handling & Coverage Gate
- Items marked `null` (`N/A`) are excluded from the denominator and remaining observed weights are renormalized within their module.
- **Coverage Threshold**: A game receives a formal integer score (`SCORED`) only when observed evidence covers **$\ge 75\%$** of total rubric weight; otherwise it is flagged `INSUFFICIENT` (`待补证`) to prevent unreliable scoring from broken/blocked sessions.
- **No Hard Veto Gate**: Individual low scores do not zero out the entire evaluation; all weaknesses remain transparent in per-item evidence and module sub-scores.
