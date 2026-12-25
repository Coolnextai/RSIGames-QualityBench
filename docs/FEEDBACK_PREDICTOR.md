# Companion Module: Gameplay Feedback Predictor

> **Status**: Hugging Face dataset is live at [maggieliu696/gameplay-feedback-training](https://huggingface.co/datasets/maggieliu696/gameplay-feedback-training) (actively iterating); GitHub evaluation module integration is in progress. This document defines the scope, taxonomy, and GitHub ↔ Hugging Face collaboration protocol for the **Gameplay Feedback Predictor** sub-project within **RSIGames-QualityBench**.

---

## 1. Role in the RSI Game Evaluation Loop

**RSIGames-QualityBench** evaluates **playable builds** via automated browser execution and runtime probes. In contrast, the **Gameplay Feedback Predictor** acts **upstream at the design-comparison stage** before committing engineering effort to full playable builds or live playtests:

```text
Candidate Gameplay Designs (Design Cards)
  -> Gameplay Feedback Predictor (10-dim experience trade-off forecast)
  -> Focused Human Playtest / Playable Build
  -> RSIGames-QualityBench (Automated runtime & gameplay verification)
```

---

## 2. Problem Formulation & 10-Dimension Experience Taxonomy

Given two neutral **Design Cards** (`A` and `B`) for the same game — describing the player's situation, goal, available actions, and constraints without evaluative wording — the predictor estimates per-dimension mention rates and pairwise direction (`A higher`, `B higher`, or `tie`) across **10 fixed experience dimensions**:

| Category | Dimensions |
|---|---|
| **Fun Drivers (5)** | Strategic Choice · Immersion & Presence · Sustained Engagement · Variety & Novelty · Challenge & Achievement |
| **Experience Friction (5)** | Frustration & Loss of Control · Cognitive & Control Burden · Imbalance & Unfairness · Repetition & Tedium · Pacing & Waiting Burden |

Dimensions are **intentionally not collapsed into a single scalar "fun score"**, so designers can inspect trade-offs (e.g., higher strategic depth paired with higher onboarding burden).

---

## 3. Model Architecture Overview

- **Rule-Level Historical Statistics (75% weight)**: Matches structured rule statements against historical gameplay feedback distributions with sample-size shrinkage toward the global prior.
- **Contextual Text Neural Network (25% weight)**: Encodes full Design Cards with a frozen **E5** text encoder (768-d) followed by a compact MLP (~50K parameters) to capture situational differences even when rule statements match.

---

## 4. GitHub ↔ Hugging Face Collaboration Protocol

| Artifact | Hosting Platform | Distribution Policy |
|---|---|---|
| Method docs, 10-dim taxonomy, JSON schemas, evaluation scripts, curated examples | **GitHub** (`feedback_predictor/`) | Open-source (`Apache-2.0`) |
| Curated Design Cards, aggregated 10-dim mention rates, evaluation pairs | **Hugging Face Dataset**: [maggieliu696/gameplay-feedback-training](https://huggingface.co/datasets/maggieliu696/gameplay-feedback-training) | Structured dataset only (no raw player review texts); actively updated |
| Model weights (`v5_3k_hybrid`) & rule statistics table | **Hugging Face Model** *(Optional / Gated)* | Not bundled in GitHub; distributed separately if requested |
