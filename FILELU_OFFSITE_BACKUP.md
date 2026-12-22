# FileLu offsite encrypted backups (service + design)

Source of truth for everything backed up to **FileLu S5 (S3-compatible)** from this
Proxmox host. Covers: Immich (scheduled) and Gmail archive (on-demand).
Historical planning doc: `immich-filelu-backup-plan.md` (kept for rationale only — this
file is the current state).

---

## 1. Layout

| Item | Value |
|---|---|
| Provider | FileLu, plan 2 TB |
| Endpoint | `https://us.s5lu.com` (US/Pacific), region string `us-east-1` |
| Buckets | `immich-backup` (Immich) and `nafis-gmail-archive` (mail) — FileLu bucket names are **globally unique**, so a bare `gmail-archive` name was already taken by another customer |
| Immich repo | `s3:https://us.s5lu.com/immich-backup/immich` |
| Gmail repo | `s3:https://us.s5lu.com/nafis-gmail-archive` (whole bucket = repo root, no prefix) |
| Tool | `restic` (client-side encryption: AES-256 + Poly1305, content-addressed dedupe) |
| Transport | native S3 (multipart, retries/resume). No FileLu Vault/SSC trust needed |
| Fallback | `restic -r rclone:s5:immich-backup/<repo>` if S3 ever misbehaves |

Separate buckets/repos so retention/prune of one dataset can never touch the other, while
sharing the same FileLu key (key scope: whole account, `bucket: /`) and restic password.

**Encryption**: restic encrypts before upload. FileLu never sees plaintext. Compromise of
FileLu keys does not expose data. **Losing the restic password = unrecoverable backup.**

## 1b. FileLu S3 quirk: non-idempotent CreateBucket

Files upload fine, but `HeadBucket` on buckets created from the FileLu **dashboard** can fail
rclone's existence probe; rclone then calls `CreateBucket`, FileLu returns
`409 BucketAlreadyExists`, and rclone treats 409 as fatal.

- rclone against such a bucket: pass `--s3-no-check-bucket` (or `no_check_bucket = true` in the
  remote config). Not related to API key scope — ListObjects/Get/Put/Delete work with the key.
- restic is unaffected (different check path); repo init, backup, prune all work with no flags.
- Bucket names are **globally unique** across FileLu, so a bare `gmail-archive` may be taken by
  another account (409 while invisible in your bucket list).

## 2. Credentials & secrets (paths only, never commit values)

| Secret | Immich (LXC 108) | Gmail (PVE host) |
|---|---|---|
| S3 keys + repo env | `/etc/immich-backup/env` (`root:immich`, 0640) | `/root/.config/gmail-backup/env` (0600) |
| restic password | `/etc/immich-backup/pass` (`root:immich`, 0640) | `/root/.config/gmail-backup/pass` (0600) |
| rclone config (fallback) | `/etc/immich-backup/rclone.conf` (`root:immich`, 0640) | same file on host (has `gdrive:` only today) |
| restic cache | `/var/cache/restic-immich` (`immich:immich`, 0700, NVMe) | `/var/cache/restic` on host |
| Human copy | Bitwarden + one offline copy of restic password | same |

`env` file keys: `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_DEFAULT_REGION`,
`RESTIC_REPOSITORY`, `RESTIC_PASSWORD_FILE`, `RESTIC_CACHE_DIR`, `RCLONE_CONFIG`.

## 3. HDD spindown constraints (applies to anything reading bigrust)

From `HDD_SPINDOWN.md`: `/mnt/bigrust` (`/dev/sdc`) spins down after 45 min idle
(`hd-idle -i 2700`), and any block access resets that timer.

- Immich backup runs **04:30 every 2 days**, inside the existing `vzdump` wake window
  (04:00–04:08) so `sdc` is already awake. No extra wakeups.
- Do **not** poll bigrust from monitoring / PVE storage checks (storage `big-rust` is
  deliberately disabled in PVE).
- Gmail archive seed is a **one-off**; it keeps `sdc` awake for its duration (accepted).
  Regular on-demand runs touch bigrust only while the job runs.

## 4. Immich backup — AS BUILT (LXC 108)

| Item | Value |
|---|---|
| Container | VMID 108, `192.168.50.247`, Debian 13, 4 vCPU / 10 GB |
| Immich | 4.0.0, native `/opt/immich` (vchord `1.1.1`) |
| Payload | `upload/library`, `upload/upload`, `upload/profile`, `.env`, latest DB dump |
| Excluded | `thumbs/`, `encoded-video/` (regenerated on restore) |
| DB dump | `pg_dumpall | zstd -3` → `/var/backups/immich/immich-db-*.sql.zst` (`root:immich`, 0640), keep last 3 local |
| Script | `/root/immich-backup/backup.sh` (flock, dump+verify, `restic --no-lock cat config` check [init only on exit 10], `restic unlock`, `backup --tag immich --host immich` run as `immich`, `forget --keep-last 7 --prune`) |
| Service | `/etc/systemd/system/immich-backup.service` (oneshot, `Nice=10`, idle IO, `TimeoutStartSec=infinity`) |
| Timer | `/etc/systemd/system/immich-backup.timer`, `OnCalendar=*-*-1/2 04:30:00`, `Persistent=true`, enabled |
| Retention | `--keep-last 7` → current + 6 previous, ≈14 days undo at 2-day cadence, only deltas cost space |
| RPO / RTO | ≤48 h; restore ≈181 GB download (~4 h at 100 Mbps) + Immich startup |

> **Note (2026-12-21 fixes):**
> 1. **`restic` runs as `immich` (not container `root`):** `/mnt/immich-pool` is a host `fuse.mergerfs` mount (`default_permissions`) whose `library`/`upload`/`encoded-video` directories are `2700` owned by host `100999:100991` (`immich:immich`). Inside unprivileged LXC 108, container `root` maps to `100000` and receives `Permission denied` on FUSE. Running `restic` as `immich` keeps `mergerfs` and `2700` permissions untouched. Credentials live in `/etc/immich-backup/{env,pass,rclone.conf}` (`root:immich`, `0640`) and cache in `/var/cache/restic-immich` (`immich:immich`, `0700`).
> 2. **Repo existence check & stale locks:** `backup.sh` previously ran `if ! restic snapshots >/dev/null 2>&1; then restic init; fi`, which swallowed an unreadable stale lock error on FileLu S5 and misreported the repo as uninitialized. It now checks `restic --no-lock cat config` (only calling `init` on exit code `10`), fails loudly on other errors, and runs `restic unlock` before `backup`.

Manual run / logs:

```bash
pve pct exec 108 -- systemctl start immich-backup.service
pve pct exec 108 -- journalctl -u immich-backup -f
pve pct exec 108 -- runuser -u immich -- bash -c 'set -a; . /etc/immich-backup/env; set +a; export RESTIC_CACHE_DIR=/var/cache/restic-immich; restic snapshots; restic stats --mode raw-data'
```

Restore (short):

```bash
restic snapshots
restic restore latest --target /restore --include '/opt/immich/upload/library'
restic dump latest /var/backups/immich/<dump>.sql.zst > dump.sql.zst
```

Full recovery: rebuild same Immich version, stop it, restore upload dirs + DB + `.env`,
start; thumbs/encoded regenerate.

## 5. Gmail archive backup — ON DEMAND (as built)

Purpose: third copy of the 12.5 GiB / 136k-message IMAP archive. Local copies: bigrust
(cold seed) + 106 rootfs `/srv/mail/archive` (live, served by Dovecot). One-time seed, then
manual/incremental runs when wanted. **Not scheduled** — no timer, no spindown impact.

| Item | Value |
|---|---|
| Runner | **LXC 106** (owns the live Maildir; restic installed there) |
| Source | `/srv/mail/archive` (`maildir/`, `meta.jsonl`, `state.json`) + scripts + Dovecot config |
| Repo | `s3:https://us.s5lu.com/nafis-gmail-archive` (separate repo, same restic password as Immich) |
| Key | one FileLu key with whole-account access (`~/.config/filelu_s5_key.yaml`, `bucket: /`); repo is the whole `nafis-gmail-archive` bucket (no prefix) |
| Creds on 106 | `/root/.config/gmail-backup/{env,pass}` (0600), cache `/var/cache/restic` |
| Script | `/root/gmail-backup/backup.sh` (flock, init-if-missing, backup, forget) |
| Unit | `gmail-archive-backup.service` (oneshot, **no timer**; `systemctl start gmail-archive-backup`) |
| Retention | `restic forget --tag gmail-archive --keep-last 3 --prune` (tag-scoped so it can never prune Immich) |
| Delta | automatic: restic content-addressed → repeat runs upload only changed chunks (new mail + metadata) |
| Backed-up paths | `/srv/mail/archive`, `/root/gmail_archive.py`, `/root/make_label_folders.py`, `/etc/dovecot/local.conf`, `/etc/dovecot/users` (all inside the encrypted repo) |
| Size | 12.5 GiB raw → **4.25 GiB** on FileLu (2.95× compression, restic zstd) |
| Verified (2026-12-08) | repo init + smoke test; **full seed done**: snapshot `74a0cf06`, 136,534 msgs, 12.486 GiB uncompressed → **4.239 GiB stored (2.95× compression)**, bucket usage 4.25 GiB; `restic check` no errors; random message restored and sha256-matched |

Run / restore (from 106):

```bash
pve pct exec 106 -- systemctl start gmail-archive-backup
pve pct exec 106 -- journalctl -u gmail-archive-backup -f
pve pct exec 106 -- bash -c 'set -a; . /root/.config/gmail-backup/env; set +a; restic snapshots'
pve pct exec 106 -- bash -c 'set -a; . /root/.config/gmail-backup/env; set +a; restic restore latest --target /tmp/restore'
```

## 6. Failure handling

- systemd journal is the log; nonzero exit = failure, repo stays consistent (atomic pack writes).
- Repeat runs are cheap: restic reads the local files, dedupes, and uploads only new chunks —
  no need for a scheduler or for tracking state manually.
- Next run retries; resumable uploads via S3 multipart.
- Watch repo growth with `restic stats --mode raw-data` against the 2 TB plan.
- `restic check --read-data-subset=2%` monthly-ish for Immich (downloads ~4 GB, no bigrust access).

## 7. Guardrails

- Never delete Google/old copies until a restore test has passed.
- Prune is destructive by design; retention lives in one script, not ad-hoc commands.
- Don't back up `thumbs/`, `encoded-video/`, restic cache, or anything on bigrust that is
  itself a backup target (avoid backup loops).
- FileLu is the offsite copy; bigrust/rootfs are the same physical box. 3-2-1 still applies.
- 2FA on the FileLu account; keys are per-purpose where possible.
