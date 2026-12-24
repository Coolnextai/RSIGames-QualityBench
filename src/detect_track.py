"""v3.4 Deterministic Source-Readability Detector & Source Downloader (Track A vs Track B).

Single objective routing criterion:
- Readable source code available (unminified JS / native ES modules / public GitHub source repo)
  -> Track B (whitebox_rsi: Codex auto-generated RSIGames-Play control layer)
- No readable source code (minified/bundled JS, WASM, self-extracting compressed payload)
  -> Track A (blackbox: sandboxed no-network pure black-box play)
"""
import json
import re
import ssl
import subprocess
import urllib.parse
import urllib.request
from pathlib import Path

CTX = ssl.create_default_context()
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36"
SKIP_HOST_KEYWORDS = (
    "gtag", "analytics", "plausible", "cloudflareinsights", "three.min", "pixi.min",
    "cdn.jsdelivr", "unpkg.com", "cdnjs", "fonts.googleapis", "three.js", "three.module",
)


def _fetch(url: str, timeout: int = 15) -> tuple[int, str, bytes]:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout, context=CTX) as resp:
        return resp.status, resp.geturl(), resp.read(3_500_000)


def _is_readable_js(text: str) -> tuple[bool, dict]:
    lines = text.splitlines()
    n = len(lines)
    avg = len(text) / max(1, n)
    # Detect self-extracting compressed payloads (e.g. js13k LOWLIGHT)
    if "String.fromCharCode" in text and "Uint16Array" in text and n < 50:
        return False, {"bytes": len(text), "lines": n, "avg_line": round(avg, 1), "reason": "self_extracting_compressed"}
    # Ignore huge 1-line vendor chunks embedded inside readable multi-line files by checking median/short-line count
    short_lines = sum(1 for l in lines if 4 <= len(l.strip()) <= 160)
    long_lines = sum(1 for l in lines if len(l) > 800)
    # Truly readable source has many human-length lines and reasonable average line length
    readable = (n >= 30 and avg <= 185 and short_lines >= 25 and (long_lines / max(1, n) < 0.08))
    return readable, {
        "bytes": len(text),
        "lines": n,
        "avg_line": round(avg, 1),
        "short_lines": short_lines,
        "long_lines": long_lines,
    }


def _extract_es_imports(js_text: str) -> list[str]:
    found = set()
    for pat in (
        r'''import\s+(?:[^'"]+\s+from\s+)?['"](\.[^'"]+\.m?js(?:\?[^'"]*)?)['"]''',
        r'''import\(\s*['"](\.[^'"]+\.m?js(?:\?[^'"]*)?)['"]\s*\)''',
    ):
        for m in re.finditer(pat, js_text):
            found.add(m.group(1))
    return sorted(found)


def detect_and_prepare_source(url: str, source_dir: Path, github_repo: str | None = None, non_web: bool = False) -> dict:
    source_dir.mkdir(parents=True, exist_ok=True)
    if non_web:
        return {"track": "non_web", "reason": "Catalog marked non-web native download page", "files": []}

    saved_files = []
    readable_hits = []

    # 1. If public GitHub source repo is supplied, shallow-clone into source_dir/repo
    if github_repo:
        repo_dst = source_dir / "repo"
        if not repo_dst.exists():
            try:
                subprocess.run(
                    ["git", "clone", "--depth", "1", github_repo, str(repo_dst)],
                    check=True, capture_output=True, text=True, timeout=60,
                )
            except Exception as exc:
                print(f"[detect_track] git clone warn for {github_repo}: {exc}", flush=True)
        if repo_dst.exists():
            src_files = [
                p for p in repo_dst.rglob("*")
                if p.is_file() and p.suffix.lower() in (".js", ".ts", ".mjs", ".tsx", ".html")
                and ".git" not in p.parts and "node_modules" not in p.parts
            ]
            for sf in src_files[:60]:
                t = sf.read_text(encoding="utf-8", errors="replace")
                ok, st = _is_readable_js(t)
                if ok:
                    readable_hits.append({"file": str(sf.relative_to(source_dir)), **st})
                saved_files.append(str(sf.relative_to(source_dir)))

    # 2. Fetch live HTML & inspect inline / external scripts (+ 1-hop ES module imports)
    try:
        status, final_url, raw_html = _fetch(url)
        html_text = raw_html.decode("utf-8", errors="replace")
        (source_dir / "index.html").write_text(html_text, encoding="utf-8")
        saved_files.append("index.html")
    except Exception as exc:
        return {"track": "blackbox", "reason": f"HTTP fetch error: {str(exc)[:120]}", "files": saved_files}

    # Check inline scripts
    inline_scripts = [
        m.group(1)
        for m in re.finditer(
            r'<script(?![^>]*\bsrc=)(?![^>]*type=["\']application/ld\+json)[^>]*>(.*?)</script>',
            html_text,
            re.S | re.I,
        )
        if len(m.group(1).strip()) > 300
    ]
    to_fetch = []
    for idx, sc in enumerate(inline_scripts):
        ok, st = _is_readable_js(sc)
        if ok:
            readable_hits.append({"file": f"index.html#inline_{idx}", **st})
        for imp in _extract_es_imports(sc):
            to_fetch.append((imp, urllib.parse.urljoin(final_url, imp)))

    # Check external scripts
    for s in re.findall(r'<script[^>]+src=["\']([^"\']+)["\']', html_text, re.I):
        full = urllib.parse.urljoin(final_url, s)
        if any(k in full.lower() for k in SKIP_HOST_KEYWORDS):
            continue
        to_fetch.append((s, full))

    seen_urls = set()
    queue = list(to_fetch)
    fetched_count = 0
    while queue and fetched_count < 18:
        rel_s, full_u = queue.pop(0)
        if full_u in seen_urls:
            continue
        seen_urls.add(full_u)
        fetched_count += 1
        try:
            _, _, js_bytes = _fetch(full_u, timeout=12)
            js_text = js_bytes.decode("utf-8", errors="replace")
            safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", urllib.parse.urlparse(full_u).path.lstrip("/")) or f"script_{fetched_count}.js"
            dst = source_dir / safe_name
            dst.write_text(js_text, encoding="utf-8")
            saved_files.append(safe_name)
            ok, st = _is_readable_js(js_text)
            if ok:
                readable_hits.append({"file": safe_name, **st})
                # Follow 1-hop ES module imports for modular unminified games
                for imp in _extract_es_imports(js_text):
                    imp_full = urllib.parse.urljoin(full_u, imp)
                    if imp_full not in seen_urls and not any(k in imp_full.lower() for k in SKIP_HOST_KEYWORDS):
                        queue.append((imp, imp_full))
        except Exception:
            continue

    track = "whitebox_rsi" if len(readable_hits) > 0 else "blackbox"
    result = {
        "track": track,
        "http_status": status,
        "final_url": final_url,
        "readable_source_count": len(readable_hits),
        "readable_sources": readable_hits[:15],
        "total_saved_files": len(saved_files),
        "reason": (
            f"检测到 {len(readable_hits)} 个完整可读源码模块 -> 走 Track B 白盒 RSIGames-Play 控制层"
            if track == "whitebox_rsi"
            else "仅检测到压缩/混淆打包产物，无可直读明文源码 -> 走 Track A 纯黑盒模式"
        ),
    }
    (source_dir / "track_detect.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


if __name__ == "__main__":
    import sys
    u = sys.argv[1]
    d = Path(sys.argv[2])
    gh = sys.argv[3] if len(sys.argv) > 3 else None
    print(json.dumps(detect_and_prepare_source(u, d, gh), ensure_ascii=False, indent=2))
