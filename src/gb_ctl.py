"""Sandboxed thin CLI client for GameBenchmark v3.2 file-based IPC (Track A Black-Box / Track B)."""
import json
import os
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent
IPC_DIR = ROOT / "ipc"
CMD_FILE = IPC_DIR / "cmd.json"
RESP_FILE = IPC_DIR / "resp.json"


def send_cmd(cmd: str, args: dict, timeout: float = 90.0) -> dict:
    IPC_DIR.mkdir(parents=True, exist_ok=True)
    req_id = uuid.uuid4().hex[:12]
    payload = {"id": req_id, "cmd": cmd, "args": args, "ts": time.time()}
    tmp = IPC_DIR / f"cmd_{req_id}.tmp"
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, CMD_FILE)

    deadline = time.time() + timeout
    while time.time() < deadline:
        if RESP_FILE.exists():
            try:
                data = json.loads(RESP_FILE.read_text(encoding="utf-8"))
                if data.get("id") == req_id:
                    return data
            except Exception:
                pass
        time.sleep(0.08)
    raise RuntimeError(f"IPC timeout waiting for response to {cmd} (id={req_id})")


def main():
    if len(sys.argv) < 2:
        print(
            "Usage: gb_ctl.py <observe|click|dblclick|move|drag|key|keys_hold|type|wheel|wait|burst_click|burst_key|reload|finish> [args...]",
            file=sys.stderr,
        )
        sys.exit(2)

    cmd = sys.argv[1]
    av = sys.argv[2:]
    args = {}

    if cmd == "observe":
        if av:
            args["note"] = " ".join(av)
    elif cmd in ("click", "dblclick"):
        args = {"x": int(float(av[0])), "y": int(float(av[1])), "ms": int(av[2]) if len(av) > 2 else 350}
        if len(av) > 3:
            args["button"] = av[3]
    elif cmd == "move":
        args = {"x": int(float(av[0])), "y": int(float(av[1])), "ms": int(av[2]) if len(av) > 2 else 150}
    elif cmd == "drag":
        args = {
            "x1": int(float(av[0])),
            "y1": int(float(av[1])),
            "x2": int(float(av[2])),
            "y2": int(float(av[3])),
            "ms": int(av[4]) if len(av) > 4 else 400,
        }
    elif cmd == "key":
        args = {"key": av[0], "ms": int(av[1]) if len(av) > 1 else 160}
    elif cmd == "keys_hold":
        # e.g. keys_hold KeyW,KeyD 1200
        args = {"keys": [k.strip() for k in av[0].split(",") if k.strip()], "ms": int(av[1]) if len(av) > 1 else 800}
    elif cmd == "type":
        args = {"text": av[0], "ms": int(av[1]) if len(av) > 1 else 250}
    elif cmd == "wheel":
        args = {
            "dy": int(float(av[0])),
            "x": int(float(av[1])) if len(av) > 1 else 640,
            "y": int(float(av[2])) if len(av) > 2 else 360,
        }
    elif cmd == "wait":
        args = {"ms": int(av[0]) if av else 1000}
    elif cmd == "burst_click":
        args = {
            "x": int(float(av[0])),
            "y": int(float(av[1])),
            "frames": int(av[2]) if len(av) > 2 else 5,
            "interval_ms": int(av[3]) if len(av) > 3 else 120,
        }
    elif cmd == "burst_key":
        args = {
            "key": av[0],
            "hold_ms": int(av[1]) if len(av) > 1 else 200,
            "frames": int(av[2]) if len(av) > 2 else 5,
            "interval_ms": int(av[3]) if len(av) > 3 else 120,
        }
    elif cmd == "reload":
        args = {"wait_ms": int(av[0]) if av else 1500}
    elif cmd == "finish":
        cmd = "finish_capture"
        args = {}
    else:
        print(f"Unknown command: {cmd}", file=sys.stderr)
        sys.exit(2)

    resp = send_cmd(cmd, args)
    print(json.dumps(resp, ensure_ascii=False, indent=2))
    if not resp.get("ok", False):
        sys.exit(1)


if __name__ == "__main__":
    main()
