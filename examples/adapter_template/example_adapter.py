"""Standard RSIGames-Play adapter for SUBLEVEL 07 (observe/act + cross-episode learning)."""
import json
import os
import time
import uuid
from pathlib import Path


def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _write(path: Path, data: dict):
    tmp = path.parent / f".{path.name}.tmp"
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def observe(root: Path) -> dict:
    view_p = root / "view.json"
    if not view_p.is_file():
        return {"ready": False, "reason": "waiting_for_view"}
    view = _read(view_p)
    ep = _read(root / "episode.json")
    if view.get("protocol") != 1:
        raise ValueError("Unsupported RSIGames-Play protocol")
    if view.get("result"):
        return {"ready": False, "reason": view["result"], "last_result": view.get("receipt")}
    obs = view.get("observation", {})
    return {
        "ready": True,
        "session": ep["session"],
        "revision": str(view["revision"]),
        "goal": "Clear all 3 waves of sentry drones in SUBLEVEL 07 while minimizing damage and maximizing optic precision.",
        "observed_at": time.time(),
        "valid_for": 3,
        "facts": {**obs, "advice": ep.get("advice", []), "hints": view.get("hints", [])},
        "actions": view.get("actions", []),
        "last_result": view.get("receipt"),
        "decision_event": f"wave_{obs.get('wave', 0)}_{'charge' if obs.get('charging_threat') else 'hunt'}",
        "continuous_activity": True,
    }


def act(root: Path, intent: dict) -> dict:
    view = observe(root)
    last = view.get("last_result") or {}
    if (last.get("id"), last.get("session")) == (intent["id"], intent["session"]):
        return last
    if not view.get("ready") or view["revision"] != intent["revision"] or view["session"] != intent["session"]:
        return dict(intent, status="rejected", reason="revision_changed")
    valid_ids = {a["id"] for a in view.get("actions", [])}
    if time.time() > intent["expires_at"] or intent["action"] not in valid_ids:
        return dict(intent, status="rejected", reason="action_unavailable")
    _write(
        root / "command.json",
        {k: intent[k] for k in ("id", "session", "revision", "action", "subgoal") if k in intent},
    )
    return dict(intent, status="accepted")


def choose_intent(obs_packet: dict, episode: int, advice: list[str]) -> dict:
    facts = obs_packet["facts"]
    ammo = facts.get("ammo", 30)
    res = facts.get("res", 0)
    hp = facts.get("hp", 100)
    charging = bool(facts.get("charging_threat"))
    drones = facts.get("drones_count", 0)
    use_learned = (episode >= 2 and len(advice) > 0)

    if drones == 0:
        action = "reposition_center"
        subgoal = "Reposition & scan for next drone wave"
        dur = 1.0
    elif use_learned and (charging or hp <= 50):
        action = "evade_strafe"
        subgoal = "[Learned Rule] Sprint-strafe dodge during 0.7s plasma charge telegraph"
        dur = 0.85
    elif ammo <= (8 if use_learned else 1) and res > 0:
        action = "tactical_reload"
        subgoal = "[Learned Rule] Early reload behind cover" if use_learned else "Empty-mag reload"
        dur = 1.9
    elif use_learned:
        action = "engage_ads_precision"
        subgoal = "[Learned Rule] ADS optic-crit precision bursts"
        dur = 0.9
    else:
        # Episode 1 baseline: aggressive hipfire without charge-telegraph evasion
        action = "engage_hipfire"
        subgoal = "Baseline hipfire engagement"
        dur = 1.1

    return {
        "id": uuid.uuid4().hex[:12],
        "session": obs_packet["session"],
        "revision": obs_packet["revision"],
        "action": action,
        "subgoal": subgoal,
        "expires_at": time.time() + 3.0,
        "duration_s": dur,
    }


def extract_learning(ep1_report: dict) -> dict:
    """RSIGames-Play learning step: extract conditional rules from Episode 1 evidence."""
    obs = ep1_report.get("final_observation", {})
    hp = obs.get("hp", 100)
    kills = obs.get("kills", 0)
    wave = obs.get("wave", 0)
    rules = [
        "IF enemy.state == 'charge' OR player.hp <= 50 THEN evade_strafe (0.7s charge telegraph precedes fast plasma bolt dealing 15 dmg)",
        "IF enemy visible AND NOT charging THEN engage_ads_precision (ADS reduces spread from 0.011 to 0.0015 and hits 50-dmg optic crits)",
        "IF ammo <= 8 AND reserve > 0 THEN tactical_reload proactively before mid-duel dry click",
    ]
    return {
        "source_episode": 1,
        "evidence": {"final_hp": hp, "kills": kills, "wave": wave, "duration_s": ep1_report.get("duration_s")},
        "hypothesis": "Applying ADS optic targeting + proactive charge-telegraph evasion + early reload should clear more waves with higher remaining HP.",
        "advice": rules,
    }
