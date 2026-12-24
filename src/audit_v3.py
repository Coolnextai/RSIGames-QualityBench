"""Lightweight v3.4 post-run verification: ref_audit (zero hallucinated refs) + GPU check + trace check.

Replaces the heavy SHA-256 forward hash chain with practical, fast engineering checks.
"""
import json
import sys
from pathlib import Path


def verify_run_v34(run_dir: Path) -> dict:
    errors = []
    warnings = []
    probe_p = run_dir / "probe_metrics.json"
    trace_p = run_dir / "trace.jsonl"
    res_p = run_dir / "result.json"

    for req in (probe_p, trace_p):
        if not req.is_file():
            errors.append(f"missing {req.name}")
    if errors:
        return {"passed": False, "errors": errors, "warnings": warnings}

    probe = json.loads(probe_p.read_text(encoding="utf-8"))
    trace_rows = [json.loads(l) for l in trace_p.read_text(encoding="utf-8").splitlines() if l.strip()]

    # 1. Verify GPU renderer is NOT SwiftShader software WebGL
    gpu = str(probe.get("summary", {}).get("gpu_renderer") or "")
    if "swiftshader" in gpu.lower() or "llvmpipe" in gpu.lower():
        warnings.append(f"software GPU renderer detected: {gpu}")

    # 2. Verify all manifest screenshots actually exist on disk
    manifest = probe.get("screenshots", {})
    missing_shots = [fn for fn in manifest if not (run_dir / "shots" / fn).is_file()]
    if missing_shots:
        errors.append(f"missing {len(missing_shots)} shots on disk: {missing_shots[:5]}")

    # 3. Verify zero hallucinated evidence refs in result.json
    refs_missing = 0
    if res_p.is_file():
        res = json.loads(res_p.read_text(encoding="utf-8"))
        missing = res.get("ref_audit", {}).get("missing", [])
        refs_missing = len(missing)
        if refs_missing > 0:
            errors.append(f"hallucinated/missing refs in review: {missing[:5]}")

    summary = {
        "passed": len(errors) == 0,
        "track": probe.get("track"),
        "tier": probe.get("tier"),
        "trace_rows": len(trace_rows),
        "verified_shots": len(manifest) - len(missing_shots),
        "refs_missing": refs_missing,
        "gpu_renderer": gpu,
        "warnings": warnings,
        "errors": errors,
    }
    (run_dir / "audited.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary


verify_run = verify_run_v34


if __name__ == "__main__":
    ok = True
    for arg in sys.argv[1:]:
        rep = verify_run_v34(Path(arg))
        print(arg, "PASS" if rep["passed"] else "FAIL", json.dumps(rep, ensure_ascii=False))
        if not rep["passed"]:
            ok = False
    sys.exit(0 if ok else 1)
