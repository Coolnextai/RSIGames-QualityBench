# Contributing to RSIGames-QualityBench

We welcome contributions to the evaluation framework, genre rubrics, telemetry probes, and Track B adapter templates.

## Guidelines

1. **Zero Cheating in Adapters**: Any Track B `bridge.js` or `adapter.py` contribution must remain strictly read-only for game state observation and dispatch only genuine Playwright keyboard/mouse inputs.
2. **Evidence Grounding**: Changes to review schemas or scoring logic must preserve deterministic reference auditing (`src/audit_v3.py`).
3. **Keep the Repository Lightweight**: Do not commit large gameplay recordings (`.mp4`), raw frame dumps, or multi-megabyte archive files directly into Git.
4. **License**: All contributions are licensed under the Apache License 2.0.
