# FrameXTV → Sonarr grab (streaming-only episodes, no torrents)

`tools/media/framextv_grab.py` — resolves a FrameXTV stream source, downloads it with
`yt-dlp`, and hands the file to Sonarr's `ManualImport` API so Sonarr renames and files
it into the series folder for Plex.

Use it when a show **is** streaming somewhere but **is not** on any indexer, i.e. when
Sonarr's automatic search keeps returning nothing.

---

## 1. When to use this

Typical trigger: Sonarr says `hasFile=False` for weeks, an interactive search returns
`count 0` across every indexer, but the episode is available to stream.

Real case that motivated the tool — *Koffee With Karan* S09E08 / S09E09 (Dec 2026):

* Usenet last had `Koffee.With.Karan.S09E07...1080p.JHS.WEB-DL.DDP5.1.x264-DTR`
  (posted 2026-11-29). Nothing for E08+, so it is **not** a Sonarr/indexer config bug —
  the release simply does not exist.
* Cross-check: `data.vidsrc.sh/api.php?type=tv&tmdb=14544&season=9&episode=8` returned
  `{"status_code":404}` for the entire season, while popular titles return `200` with
  scene filenames. Their catalogue is scene-release-indexed, so it also has no E08/E09.
* FrameXTV (and its mirrors) scrape the streaming sites directly, so it had both
  episodes within days.

## 2. How FrameXTV works (as built)

* Frontend `https://framextv.fun` (Cloudflare SPA). Backend mirrors:
  `api.framextv.{tech,xyz,cc,pro,fun}` — a Go service (`/health` for status).
* `GET /api/search?q=<title>` → TMDB ids.
* `GET /api/stream?type=tv&id=<tmdbId>&season=<s>&episode=<e>[&provider=<p>]`
  → `sources[]` with direct CDN URLs, e.g.
  `https://img1.fcxmb.com/hls_mps/<hash>/720/index_266.m3u8?Expires=…&Signature=…`
* Direct CDN URLs play from a plain HTTP client when you send the right
  `Referer` / `Origin` (`https://www.rivestream.app/`, `https://vidrock.to/`,
  `https://thugtv.online`, …). The `famashi.hybrows.workers.dev` /
  `crap.hybrows.workers.dev` / `api/framextv.tech/api/proxy` wrappers are only needed
  when the CDN blocks you; the script unwraps them to the raw CDN URL and reuses their
  referer.
* Providers that returned real sources: `giant`, `musketeer`, `bowler`, `executioner`,
  `royal_champion`. Providers `headhunter`, `druid`, `balloon`, `vidly`, `monk`,
  `electro_dragon`, `miner`/`movy` were circuit-open. `royal_champion` and friends
  return the *same* CDN hash as `giant` — quality does not improve by looping providers.
* Quality ceiling is set by the CDN, not by the downloader. For the Koffee S09 case only
  `/720/` and `/480/` variants exist; requesting `/1080/` returns `403` because the
  signature is path-bound.

## 3. What is *not* worth trying (probed, 2026-12)

| Family | Result |
|---|---|
| `vidsrc.*` → `vidsrc.sh` → `stellarconductornexus` | no S09 at all (404), scene-indexed |
| `vidfast.pro` / `vidlink.pro` / `vixsrc.to` | obfuscated transport, WASM-encrypted ids, gate tokens |
| `2embed.cc` → `2embed.skin` | iframe chain, no direct sources |
| `embed.su`, `vidking.net`, `vidbinge.dev`, `vidsrc.xyz/.vip`, `smashystream.com` | dead (000/522) |
| `nabby.pro` | TMDB guide that simply iframes `framextv.tech/embed/...` — same sources, same 720p |

## 4. Deploy

Run it where `yt-dlp`, `ffmpeg` and the media mount live — the arr-stack LXC (VMID 102)
already has all three, plus a direct `/mnt/bigdrv` mount:

```bash
scp tools/media/framextv_grab.py pve:/tmp/framextv_grab.py
ssh pve "pct push 102 /tmp/framextv_grab.py /usr/local/bin/framextv-grab"
ssh pve "pct exec 102 -- chmod +x /usr/local/bin/framextv-grab"
```

It reads the Sonarr API key/port from `/var/lib/sonarr/config.xml` by default; override
the base URL with `SONARR_URL` if Sonarr is not on `127.0.0.1`.

## 5. Usage

```bash
# 1. find the TMDB id
framextv-grab --search "koffee with karan"
#    14544  tv    2004  Koffee with Karan

# 2. dry run — resolve a source, show what would happen, download nothing
framextv-grab --tmdb 14544 --season 9 --episode 8 --series-id 207 --dry-run

# 3. grab + import
framextv-grab --tmdb 14544 --season 9 --episode 8 --series-id 207

# without --series-id the file is just left in the download folder
framextv-grab --tmdb 14544 --season 9 --episode 10
```

`--series-id` is Sonarr's internal id (`GET /api/v3/series` → `id`). The script looks up
the episode id itself from `season` + `episode`, then POSTs:

```json
{"name":"ManualImport","importMode":"move",
 "files":[{"path":"…","seriesId":207,"episodeIds":[12376],
           "quality":{"quality":{"id":5,"name":"WEBDL-720p","source":"web","resolution":720},
                      "revision":{"version":1,"real":0}}}]}
```

Plex picks the episode up on the next library scan.

## 6. Cron / retry example

Unaired or not-yet-ripped episodes simply return `not_found`; re-run later:

```cron
# every 6h, try to fill a gap until Sonarr has the file
0 */6 * * * /usr/local/bin/framextv-grab --tmdb 14544 --season 9 --episode 10 --series-id 207 >> /var/log/framextv-grab.log 2>&1
```

Stop the job once Sonarr shows `hasFile=true` — the script always downloads, it does not
skip episodes that are already present.

## 7. Gotchas

* **Shell quoting.** Signed CDN URLs contain `&`. Passing them through
  `ssh pve "pct exec 102 -- …"` silently truncates the URL and the CDN answers
  `403 Forbidden`. Use the script, or base64 the remote command:
  ```bash
  B=$(base64 -w0 <<<"$CMD"); ssh pve "pct exec 102 -- bash -lc 'echo $B | base64 -d | bash'"
  ```
* **Signature TTL ≈ 2 h.** Always re-resolve; never reuse a stored URL.
* **Quality profile.** Profile `8` (1080p/UHD WEB) does not allow 720p. Manual import
  still succeeds, but the file is out-of-profile — Sonarr keeps monitoring, so a later
  1080p usenet release upgrades automatically. That is the intended behaviour: grab the
  720p now to stop the gap, let Sonarr replace it when a proper release appears.
* **No DRM in this path.** If a source is Widevine-protected, `yt-dlp` fails with
  `DRM protected` — that is out of scope (official JioHotstar/Hulu apps).
* `yt-dlp` needs both headers; without `Origin` the CDN also returns 403.

## 8. Verified result (2026-12-12)

| Episode | Sonarr episodeId | Source | Result |
|---|---|---|---|
| S09E08 — Sharvari, Lakshya, Vedang Raina | 12376 | `img1.fcxmb.com/.../720/index_266.m3u8` | 1280x720 h264 + AAC 2.0, 55 min, 226 MB, `WEBDL-720p` |
| S09E09 — Sara Ali Khan, Ibrahim Ali Khan | 12377 | same CDN, other hash | 1280x720 h264 + AAC 2.0, 57 min, 226 MB, `WEBDL-720p` |

Both imported into `/mnt/bigdrv/NAS/Series/Koffee With Karan/Season 9`, Plex series leaf
count went 7 → 9.
