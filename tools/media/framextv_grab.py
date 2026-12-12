#!/usr/bin/env python3
"""Grab episodes from the FrameXTV API and manually import them into Sonarr.

No torrents, no indexers: FrameXTV is an aggregator that returns direct HLS/mp4
CDN URLs. We resolve the source, download it with yt-dlp (requires the CDN's
Referer/Origin headers) and hand the file to Sonarr's ManualImport command so
Sonarr renames + files it into the series folder for Plex.

Usage:
  framextv_grab.py --tmdb 14544 --season 9 --episode 8 --series-id 207 --dry-run
  framextv_grab.py --search "koffee with karan"
  framextv_grab.py --tmdb 14544 --season 9 --episode 10 --series-id 207

Requires: yt-dlp, requests-free stdlib only, reachable Sonarr (local or URL).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import urllib.parse
import urllib.request

API_BASES = [
    "https://api.framextv.tech",
    "https://api.framextv.xyz",
    "https://api.framextv.cc",
    "https://api.framextv.pro",
    "https://api.framextv.fun",
]
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36"
SONARR_CONFIG = "/var/lib/sonarr/config.xml"
# Providers known to return direct CDN links (no worker proxy needed).
GOOD_PROVIDERS = ["giant", "musketeer", "bowler", "executioner"]


def http_json(url: str, timeout: int = 60):
    req = urllib.request.Request(
        url,
        headers={"User-Agent": UA, "Origin": "https://framextv.fun", "Referer": "https://framextv.fun/"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def fx(path: str):
    """Call the FrameX API, failing over across mirrors."""
    last = None
    for base in API_BASES:
        try:
            return http_json(f"{base}{path}")
        except Exception as exc:  # noqa: BLE001
            last = exc
            print(f"[warn] {base} failed: {exc}", file=sys.stderr)
    raise SystemExit(f"all FrameX mirrors failed: {last}")


def search(title: str):
    d = fx(f"/api/search?q={urllib.parse.quote(title)}")
    for r in d.get("results", []):
        print(f'{r["id"]:>8}  {r["type"]:<5} {r["year"]}  {r["title"]}')


def quality_rank(label: str) -> int:
    s = label.lower()
    if "2160" in s or "4k" in s:
        return 4
    if "1080" in s:
        return 3
    if "720" in s or s.startswith("hd"):
        return 2
    if "480" in s:
        return 1
    return 0


def pick_source(sources: list[dict]) -> dict | None:
    """Prefer direct CDN URLs (img1.fcxmb.com) over worker/relay proxies."""
    def proxy_penalty(url: str) -> int:
        return 2 if ("workers.dev" in url or "/api/proxy" in url) else 0

    ranked = sorted(
        (s for s in sources if s.get("url", "").startswith("http")),
        key=lambda s: (quality_rank(s.get("quality", "")), -proxy_penalty(s["url"])),
        reverse=True,
    )
    return ranked[0] if ranked else None


def resolve(tmdb: str, season: int, episode: int) -> tuple[dict, str]:
    """Return (source, referer-origin) for a tv episode."""
    best = None
    for provider in GOOD_PROVIDERS:
        d = fx(f"/api/stream?type=tv&id={tmdb}&season={season}&episode={episode}&provider={provider}")
        src = pick_source(d.get("sources", []))
        if not src:
            print(f"[info] provider {provider}: no sources")
            continue
        print(f"[info] provider {provider}: {src['quality']} | {src['server']}")
        if best is None or quality_rank(src["quality"]) > quality_rank(best["quality"]):
            best = src
        if quality_rank(src["quality"]) >= 3:
            break
    if not best:
        raise SystemExit("no sources available (title may not be ripped yet)")

    # Unwrap the worker/relay wrapper to get the raw CDN URL + the referer it needs.
    url = best["url"]
    referer = "https://www.rivestream.app/"
    if "workers.dev" in url or "/api/proxy" in url:
        u = urllib.parse.urlparse(url)
        q = urllib.parse.parse_qs(u.query)
        url = q["url"][0]
        ref = (q.get("ref") or q.get("referer") or [""])[0]
        if ref:
            referer = ref
    return best, url, referer


def sonarr_creds():
    xml = open(SONARR_CONFIG, encoding="utf-8").read()
    key = re.search(r"<ApiKey>([^<]+)", xml).group(1)
    port = re.search(r"<Port>(\d+)", xml).group(1)
    base = os.environ.get("SONARR_URL", f"http://127.0.0.1:{port}")
    return base.rstrip("/"), key


def sonarr(base: str, key: str, path: str, data: dict | None = None):
    req = urllib.request.Request(
        f"{base}/api/v3{path}",
        data=json.dumps(data).encode() if data is not None else None,
        headers={"X-Api-Key": key, "Content-Type": "application/json"},
        method="POST" if data is not None else "GET",
    )
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


def episode_id(base: str, key: str, series_id: int, season: int, episode: int) -> int:
    for e in sonarr(base, key, f"/episode?seriesId={series_id}"):
        if e["seasonNumber"] == season and e["episodeNumber"] == episode:
            return e["id"]
    raise SystemExit("episode not found in Sonarr (refresh the series first)")


def download(url: str, referer: str, out_tmpl: str, out_dir: str, quality: str, dry: bool):
    os.makedirs(out_dir, exist_ok=True)
    cmd = [
        "yt-dlp", "--no-warnings", "--newline",
        "--referer", referer,
        "--add-header", f"Origin:{referer.rstrip('/')}",
        "-o", os.path.join(out_dir, out_tmpl),
        url,
    ]
    print("[cmd]", " ".join(cmd[:8]), "...")
    if dry:
        print("[dry-run] skipping download")
        return None
    subprocess.run(cmd, check=True)
    for f in os.listdir(out_dir):
        if f.startswith(os.path.splitext(out_tmpl)[0].split("%")[0]):
            return os.path.join(out_dir, f)
    raise SystemExit("download finished but file not found")


def import_into_sonarr(base, key, path, series_id, ep_id, release_group="FrameXTV", dry=False):
    payload = {
        "name": "ManualImport",
        "importMode": "move",
        "files": [{
            "path": path,
            "seriesId": series_id,
            "episodeIds": [ep_id],
            "releaseGroup": release_group,
            "quality": {
                "quality": {"id": 5, "name": "WEBDL-720p", "source": "web", "resolution": 720},
                "revision": {"version": 1, "real": 0},
            },
        }],
    }
    if dry:
        print("[dry-run] would POST ManualImport for", path)
        return
    cmd = sonarr(base, key, "/command", payload)
    print(f"[ok] ManualImport queued (command id {cmd.get('id')})")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--search")
    ap.add_argument("--tmdb")
    ap.add_argument("--season", type=int, default=1)
    ap.add_argument("--episode", type=int, default=1)
    ap.add_argument("--series-id", type=int, help="Sonarr seriesId, required to import")
    ap.add_argument("--out-dir", default="/mnt/bigdrv/NAS/Downloads/framextv")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    if a.search:
        search(a.search)
        return 0
    if not a.tmdb:
        ap.error("--tmdb or --search required")

    src, url, referer = resolve(a.tmdb, a.season, a.episode)
    print(f"[info] picked {src['quality']} from {src['server']}")
    print(f"[info] referer {referer}")

    tmpl = f"Koffee With Karan - S{a.season:02d}E{a.episode:02d}.%(ext)s"
    if a.series_id:
        base, key = sonarr_creds()
        detail = sonarr(base, key, f"/series/{a.series_id}")
        title = detail["title"]
        tmpl = f"{title} - S{a.season:02d}E{a.episode:02d}.%(ext)s"

    path = download(url, referer, tmpl, a.out_dir, src["quality"], a.dry_run)
    if a.series_id and path:
        ep_id = episode_id(base, key, a.series_id, a.season, a.episode)
        import_into_sonarr(base, key, path, a.series_id, ep_id, dry=a.dry_run)
    elif not a.series_id:
        print("[info] no --series-id: file left in", a.out_dir, "for manual import")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
