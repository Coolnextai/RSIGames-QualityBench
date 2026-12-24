#!/usr/bin/env python3
"""
将 GameBenchmark v3.4 的 runs_v34/*/result.json 批量导出为前端标准卡片格式 (coolnext.report_card.v1)
产物：
  1. work/gamebench-v3/report_cards_v34/<slug>.report_card.json  (单款独立 JSON)
  2. work/gamebench-v3/report_cards_v34/all_report_cards.json    (全量汇总数组，按总分降序)
  3. runs_v34/<run_dir>/report_card.json                         (同步回写至各游戏运行目录)
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

SRC_DIR = Path(__file__).resolve().parent
ROOT = SRC_DIR.parent
RUNS_DIR = ROOT / "runs_v34"
OUT_DIR = ROOT / "report_cards_v34"

TRACK_LABELS = {
    "blackbox": ("track_a_blackbox", "Track A · 纯黑盒"),
    "whitebox_rsi": ("track_b_whitebox", "Track B · 白盒实测"),
    "non_web": ("non_web", "非网页客户端"),
}

STATUS_MAP = {
    "已评分": "SCORED",
    "SCORED": "SCORED",
    "待补证": "INSUFFICIENT",
    "INSUFFICIENT": "INSUFFICIENT",
    "跳过": "SKIPPED",
    "SKIPPED": "SKIPPED",
}

LAYER_MAP = {
    "基础": "basic",
    "深度": "depth",
    "basic": "basic",
    "depth": "depth",
}


def extract_slug(run_dir_name: str) -> str:
    # e.g. 20261221_155100_kuzushi_blackbox -> kuzushi
    s = re.sub(r"^\d{8}_\d{6}_", "", run_dir_name)
    s = re.sub(r"_(whitebox_rsi|blackbox|non_web)$", "", s)
    return s


def shorten_gpu(gpu: Optional[str]) -> str:
    if not gpu:
        return "Unknown GPU"
    m = re.search(r"Apple M\d+\s*\w*", gpu)
    if m:
        return f"{m.group(0).strip()} (Metal)"
    return gpu[:48]


def build_pills(probe: Dict[str, Any]) -> List[Dict[str, Any]]:
    pills: List[Dict[str, Any]] = []
    fps = probe.get("avg_fps")
    if fps is not None:
        st = "ok" if fps >= 50 else ("warn" if fps >= 25 else "error")
        pills.append({"key": "fps", "label": "FPS", "value": f"{fps:.1f}", "status": st})

    p95 = probe.get("raf_p95_ms")
    if p95 is not None:
        st = "ok" if p95 <= 25 else ("warn" if p95 <= 60 else "error")
        pills.append({"key": "raf_p95", "label": "P95 帧间隔", "value": f"{p95:.1f}ms", "status": st})

    inp = probe.get("input_latency_p95_ms")
    if inp is not None:
        st = "ok" if inp <= 30 else ("warn" if inp <= 75 else "error")
        pills.append({"key": "input", "label": "输入延迟", "value": f"{inp:.1f}ms", "status": st})

    aud = probe.get("audio_starts")
    if aud is not None:
        if aud > 0:
            pills.append({"key": "audio", "label": "音频探针", "value": f"{aud} 触发", "status": "ok"})
        else:
            pills.append({"key": "audio", "label": "音频探针", "value": "0 触发（无声）", "status": "error"})

    errs = (probe.get("console_errors") or 0) + (probe.get("page_errors") or 0)
    pills.append({
        "key": "errors",
        "label": "报错",
        "value": str(errs),
        "status": "ok" if errs == 0 else ("warn" if errs <= 2 else "error"),
    })
    return pills


def infer_issue_module(issue: Dict[str, Any]) -> str:
    text = f"{issue.get('title', '')} {issue.get('detail', '')} {' '.join(issue.get('refs', []))}".lower()
    if any(k in text for k in ["fps", "raf_", "fcp", "dcl", "延迟", "加载", "竖屏", "窄屏", "viewport", "报错", "403", "黑屏", "pointerlock", "鼠标", "重开"]):
        return "engineering"
    if any(k in text for k in ["音频", "audio", "美术", "画面", "暗部", "hud", "红边", "上手", "教程", "键位", "ui", "视觉"]):
        return "experience"
    return "gameplay"


def summarize_module(mod_name: str, mod_data: Dict[str, Any], probe: Dict[str, Any], issues: List[Dict[str, Any]]) -> str:
    items = mod_data.get("items") or []
    if mod_name == "engineering":
        fps = probe.get("avg_fps")
        errs = (probe.get("console_errors") or 0) + (probe.get("page_errors") or 0)
        parts = []
        if fps is not None:
            parts.append(f"平均 {fps:.1f} FPS（P95 {probe.get('raf_p95_ms', 0):.1f}ms）")
        parts.append(f"控制台报错 {errs} 次")
        eng_issues = [i.get("title") for i in issues if infer_issue_module(i) == "engineering"]
        if eng_issues:
            parts.append(f"主要短板：{eng_issues[0]}")
        else:
            parts.append("加载、响应与多端适配整体稳定")
        return "；".join(parts) + "。"

    if mod_name == "experience":
        exp_issues = [i.get("title") for i in issues if infer_issue_module(i) == "experience"]
        highs = [it["name"] for it in items if (it.get("grade") or 0) >= 4][:2]
        lows = [it["name"] for it in items if it.get("grade") is not None and it["grade"] <= 2][:2]
        parts = []
        if highs:
            parts.append(f"{'、'.join(highs)}表现突出")
        if exp_issues:
            parts.append(f"待改进：{exp_issues[0]}")
        elif lows:
            parts.append(f"短板集中在{'、'.join(lows)}")
        return "；".join(parts) + "。" if parts else "视听与体验整体达到可用基线。"

    return ""


def pick_keyframes(run_dir: Path, slug: str) -> List[str]:
    candidates = []
    for name in ["01_title.png", "98_wide_1920x1080.png", "99_narrow_390x844.png"]:
        if (run_dir / name).exists():
            candidates.append(f"/reports/{slug}/{name}")
    # Also try a mid-gameplay screenshot
    pngs = sorted(p.name for p in run_dir.glob("*.png") if re.match(r"^(step_|ep1_step_|burst_)", p.name))
    if pngs:
        mid = pngs[len(pngs) // 2]
        candidates.insert(1, f"/reports/{slug}/{mid}")
    return candidates[:3]


def convert_one(run_dir: Path) -> Dict[str, Any]:
    raw = json.loads((run_dir / "result.json").read_text(encoding="utf-8"))
    slug = extract_slug(run_dir.name)
    raw_track = raw.get("track") or ("non_web" if run_dir.name.endswith("non_web") else "blackbox")
    track_code, track_label = TRACK_LABELS.get(raw_track, (raw_track, raw_track))

    raw_status = raw.get("status") or ("SKIPPED" if raw_track == "non_web" else "SCORED")
    status = STATUS_MAP.get(raw_status, "SCORED")
    if raw_track == "non_web":
        status = "SKIPPED"

    probe = raw.get("probe_summary") or {}
    issues = raw.get("issues") or []
    modules = raw.get("modules") or {}

    eng_raw = modules.get("engineering") or {}
    gen_raw = modules.get("genre_special") or {}
    exp_raw = modules.get("experience") or {}

    # Engineering items
    eng_items = []
    for it in eng_raw.get("items") or []:
        w = it.get("weight", 4.0)
        pct = it.get("pct")
        sc = round(w * pct / 100.0, 2) if pct is not None else None
        eng_items.append({
            "id": it.get("id"),
            "name": it.get("name"),
            "grade": it.get("grade"),
            "score": sc,
            "max": w,
            "evidence": it.get("evidence"),
            "refs": it.get("refs") or [],
            "suggestion": it.get("suggestion"),
        })

    # Gameplay genres[]
    genres_list = []
    for blk in gen_raw.get("blocks") or []:
        g_items = []
        for it in blk.get("items") or []:
            g_items.append({
                "id": it.get("id"),
                "name": it.get("name"),
                "layer": LAYER_MAP.get(it.get("tier", ""), "basic"),
                "grade": it.get("grade"),
                "evidence": it.get("evidence"),
                "refs": it.get("refs") or [],
                "suggestion": it.get("suggestion"),
            })
        genres_list.append({
            "id": blk.get("genre_id"),
            "name": blk.get("genre_name"),
            "weight_pct": round(blk.get("share_pct", (blk.get("share") or 0) * 100), 1),
            "genre_score_100": round(blk.get("genre_pct", 0.0), 1) if blk.get("genre_pct") is not None else None,
            "weighted_contribution": round(blk.get("weighted_points", 0.0), 2) if blk.get("weighted_points") is not None else None,
            "summary": blk.get("reviewer_note") or "",
            "items": g_items,
        })

    # Experience items
    exp_items = []
    for it in exp_raw.get("items") or []:
        exp_items.append({
            "id": it.get("id"),
            "name": it.get("name"),
            "grade": it.get("grade"),
            "evidence": it.get("evidence"),
            "refs": it.get("refs") or [],
            "suggestion": it.get("suggestion"),
        })

    # Gameplay summary
    if genres_list:
        gp_summary = " ".join(g["summary"] for g in genres_list if g["summary"])[:180]
    else:
        gp_summary = raw.get("genre_rationale") or raw.get("summary") or ""

    # Deductions
    deductions = []
    for iss in issues:
        deductions.append({
            "severity": iss.get("severity", "P2"),
            "module": infer_issue_module(iss),
            "title": iss.get("title", ""),
            "detail": iss.get("detail", ""),
            "fix": iss.get("fix", ""),
            "evidence_refs": iss.get("refs") or [],
        })

    has_mp4 = (run_dir / "recording.mp4").exists()
    has_html = (run_dir / "report.html").exists()

    card = {
        "schema_version": "coolnext.report_card.v1",
        "benchmark_version": raw.get("benchmark_version") or "v3.4",
        "game": {
            "slug": slug,
            "title": raw.get("game_title") or raw.get("title") or slug,
            "url": raw.get("url") or "",
            "track": track_code,
            "track_label": track_label,
            "tier": f"tier_{raw.get('tier', 1)}" if str(raw.get("tier", 1)).isdigit() else str(raw.get("tier", "tier_1")),
            "evaluated_at": raw.get("evaluated_at") or "",
        },
        "overall": {
            "status": status,
            "total_score": raw.get("total_score") if status == "SCORED" else None,
            "raw_total": round(raw["raw_total"], 2) if raw.get("raw_total") is not None else None,
            "coverage_pct": round(raw.get("coverage_weight", 0.0), 1) if raw.get("coverage_weight") is not None else 0.0,
            "one_line_summary": raw.get("summary") or raw.get("reason") or "",
            "player_verdict": raw.get("player_verdict") or "",
        },
        "telemetry": {
            "gpu_renderer": shorten_gpu(probe.get("gpu_renderer")),
            "fcp_ms": probe.get("fcp_ms"),
            "avg_fps": probe.get("avg_fps"),
            "raf_p95_ms": probe.get("raf_p95_ms"),
            "input_latency_p95_ms": probe.get("input_latency_p95_ms"),
            "audio_starts": probe.get("audio_starts"),
            "console_errors": (probe.get("console_errors") or 0) + (probe.get("page_errors") or 0),
            "pills": build_pills(probe) if probe else [],
        },
        "dimensions": {
            "engineering": {
                "label": "工程与性能",
                "score": round(eng_raw.get("points", 0.0), 2) if eng_raw.get("points") is not None else None,
                "max_score": eng_raw.get("max_points", 20),
                "summary": summarize_module("engineering", eng_raw, probe, issues) if eng_raw else "",
                "meta": f"{shorten_gpu(probe.get('gpu_renderer'))} · {probe.get('raf_samples', 0)} 帧采样" if probe else "",
                "items": eng_items,
            },
            "gameplay": {
                "label": "核心玩法",
                "score": round(gen_raw.get("points", 0.0), 2) if gen_raw.get("points") is not None else None,
                "max_score": gen_raw.get("max_points", 40),
                "is_hybrid": len(genres_list) > 1,
                "genre_summary_label": raw.get("genre_label") or (" + ".join(f"{g['name']} {int(g['weight_pct'])}%" for g in genres_list) if genres_list else "未分类"),
                "summary": gp_summary,
                "genres": genres_list,
            },
            "experience": {
                "label": "视听与体验",
                "score": round(exp_raw.get("points", 0.0), 2) if exp_raw.get("points") is not None else None,
                "max_score": exp_raw.get("max_points", 40),
                "summary": summarize_module("experience", exp_raw, probe, issues) if exp_raw else "",
                "meta": f"已核验 {len(raw.get('evidence_manifest') or [])} 项实测证据",
                "items": exp_items,
            },
        },
        "deductions": deductions,
        "ai_limitations": raw.get("ai_limitations") or "",
        "assets": {
            "replay_video_url": f"/reports/{slug}/recording.mp4" if has_mp4 else None,
            "full_report_url": f"/reports/{slug}/report.html" if has_html else None,
            "keyframe_thumbnails": pick_keyframes(run_dir, slug),
        },
    }
    return card


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    all_cards: List[Dict[str, Any]] = []

    for run_dir in sorted(RUNS_DIR.iterdir()):
        if not run_dir.is_dir() or not (run_dir / "result.json").exists():
            continue
        card = convert_one(run_dir)
        slug = card["game"]["slug"]
        out_path = OUT_DIR / f"{slug}.report_card.json"
        out_path.write_text(json.dumps(card, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        (run_dir / "report_card.json").write_text(json.dumps(card, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        all_cards.append(card)

    # Sort: SCORED by raw_total desc, then INSUFFICIENT, then SKIPPED
    order = {"SCORED": 0, "INSUFFICIENT": 1, "SKIPPED": 2}
    all_cards.sort(key=lambda c: (order.get(c["overall"]["status"], 9), -(c["overall"]["raw_total"] or -1)))

    (OUT_DIR / "all_21_report_cards.json").write_text(
        json.dumps(
            {
                "schema_version": "coolnext.report_card.v1",
                "count": len(all_cards),
                "games": all_cards,
            },
            ensure_ascii=False,
            indent=2,
        ) + "\n",
        encoding="utf-8",
    )

    print(f"Exported {len(all_cards)} games to {OUT_DIR}")
    for i, c in enumerate(all_cards, 1):
        g = c["game"]
        o = c["overall"]
        gp = c["dimensions"]["gameplay"]
        print(f"{i:2d}. [{o['status']:12s}] {str(o['total_score']):>4s} | {g['slug']:28s} | hybrid={str(gp['is_hybrid']):5s} | {gp['genre_summary_label']}")


if __name__ == "__main__":
    main()
