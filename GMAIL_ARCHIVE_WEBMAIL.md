# Gmail quota cleanup + self-hosted mail archive (design & as-built)

Covers: why the Google account was over quota, what was deleted/archived, the IMAP
archiver, and the Dovecot + Nextcloud Mail read UI on LXC 106 (`nextcloudpi`).
Companion doc for offsite copies: `FILELU_OFFSITE_BACKUP.md`.

---

## 1. Google account state (before → after)

Google One plan: **19 GiB (20.4 GB)**. Over-quota state was 22.5 GB used (−3.5 GB free).

| Dataset | Before | After |
|---|---|---|
| Google Drive `Pictures` | 740 objects, 5.23 GB | purged, archived locally |
| Google Drive `ebooks` | 75 objects, 1.51 GB | purged, archived locally |
| Google Photos | 6.92 GB | 7.58 MB (Takeout existed + Immich import, so deleted) |
| Gmail | 12.98 GB | 12.53 GiB / 136,533 msgs — **untouched, now the dominant consumer** |
| Drive total | 2.57 GB | 2.13–2.3 GB |
| Free space | −3.5 GB | **+4.58 GB** |

Notes / gotchas learned:

- `rclone about gdrive: --json`: `used` = Drive, `other` = **Gmail + Photos + device backup**
  (Drive API `storageQuota.usage` − `usageInDrive`). It is the only API-side way to see the
  non-Drive part; it lags minutes–hours after deletions.
- Photos deletions only free quota after **Bin → Empty bin**. Takeout is an export, the
  library keeps counting until deleted.
- Google's 2025 Photos Library API restriction means third-party tools (rclone `gphotos`,
  API scripts) cannot enumerate/delete an existing library — bulk delete must be done in the
  `photos.google.com` UI (search → year/Videos → "Select all" → delete → empty bin).
- Drive archive on **bigdrv (exfat, 13 TB)**: `/mnt/exfat_bigdrv_host/gdrive-archive/{Pictures,ebooks}`
  = 6.4 GB, visible inside 106 as `/mnt/bigdrv/gdrive-archive`.
- Nextcloud (`nafis`) rootfs had **20 GB in `files_trashbin`** (`One Piece`, deleted earlier)
  plus 2.2 GB journald. Cleaned: `occ trashbin:cleanup nafis` + `journalctl --vacuum-size=1G`
  and `SystemMaxUse=1G` drop-in → rootfs 26 GB → **5 GB used (42 GB free)**.

## 2. IMAP archiver (`/root/work/gmail_archive.py`)

**As built:** the archiver now runs **inside LXC 106** and writes directly into the live
Dovecot store (`--root /srv/mail/archive`). Earlier bootstrap run wrote to
`/mnt/bigrust/gmail-archive` on PVE; that copy was seeded once into 106 and kept as a cold
copy. Delta semantics: the script always rescans the server UID list and fetches **only**
UIDs missing locally, so repeated runs = incremental update incl. new mail, flags and labels.
Note: `--root` also relocates `meta.jsonl`/`state.json`/`.lock`, so never mix roots
in one run.

- Gmail address: `nafubd@gmail.com`; **app password** in `/root/work/.config/pi-gmail-scan-apppass`
  (copy on host: `/root/.gmail-apppass`, 0600). App passwords only exist with 2-Step Verification on.
- Syncs `"[Gmail]/All Mail"` **readonly** with `BODY.PEEK[]` (never marks read), one copy per
  message, 6 parallel connections, `BODY_BATCH=50`.
- Maildir layout: `/mnt/bigrust/gmail-archive/maildir/{cur,new,tmp}`; filename carries the
  IMAP UID + flags: `<ts>.M<uid>P<pid>.S<seq>.pve,U=<uid>:2,<flags>` (flags `S`=Seen, `F`=Flagged,
  `R`=Answered, `D`=Draft, `T`=Deleted). UID in the filename = resume key.
- `meta.jsonl`: one JSON line per UID with `flags`, `INTERNALDATE`, `RFC822.SIZE`, and
  **Gmail `X-GM-LABELS`** — labels are stored as metadata instead of duplicating messages into
  folders (Gmail's All Mail already has each message once).
- Resumable: re-run any time; existing UIDs are skipped. Lock file `/mnt/bigrust/gmail-archive/.lock`
  (stale-pid aware). Run as a transient unit:
  `systemd-run --unit=gmail-archive --setenv=WORKERS=6 /usr/bin/python3 /root/gmail_archive.py`.
- Reference measurements: 136,533 messages / 12.53 GiB; 98.9 % of messages <0.5 MB; only
  23 messages ≥10 MB (0.43 GiB) — so "delete big attachments" is not the lever; whole-year
  deletion is (`before:2023/01/01` ≈ 6.9 GiB).
- Year histogram (GiB): 2017 0.58, 2018 0.52, 2019 0.71, 2020 0.78, 2021 1.33, 2022 1.19,
  2023 1.61, 2024 1.55, 2025 1.70, 2026 1.40, ≤2016 1.12.

Run (inside 106, on demand; no timer by design):

```bash
pve pct exec 106 -- systemctl start gmail-archive-sync      # delta fetch -> /srv/mail/archive
pve pct exec 106 -- journalctl -u gmail-archive-sync -f
pve pct exec 106 -- systemctl start gmail-archive-backup    # delta upload -> FileLu (restic)
```

`gmail-archive-sync.service` (106) runs the script, `chown -R vmail:vmail /srv/mail/archive`,
then `make_label_folders.py`, so Dovecot sees new mail and label folders immediately.

Copy locations:

| Copy | Path | Role |
|---|---|---|
| Live store | `/srv/mail/archive/maildir` (LXC 106 rootfs, NVMe) | served by Dovecot + Nextcloud Mail |
| Cold copy | `/mnt/bigrust/gmail-archive` (PVE, btrfs zstd, HDD) | seed/backup of the original bootstrap run |
| Offsite | FileLu `nafis-gmail-archive` (restic, on-demand) | disaster recovery |

### Dates: INTERNALDATE comes from the file mtime (important)

Dovecot 2.4 `maildir_mail_get_received_date()` uses **`st_mtime`**, not the filename
timestamp. Archives fetched "now" therefore showed every message as "today" in Nextcloud
Mail. Both the filename prefix and the mtime must be set to the true IMAP date:

- `meta.jsonl` `date` field (IMAP `INTERNALDATE`) is the source of truth.
- `tools/mail/fix_maildir_dates.py` renames `<dl-epoch>.M<uid>...` → `<true-epoch>.M<uid>...`
  and `os.utime()`s every message (including label-folder hardlinks; one inode, so one touch).
- `gmail_archive.py` now writes future messages with the real epoch and sets mtime
  (`UID_EPOCH` map loaded from meta).
- After changing dates: stop dovecot, delete `maildir/dovecot*` (index + uidlist +
  uidvalidity), start dovecot, `doveadm force-resync -u archive '*'`, then rebuild FTS.
- Verify: `IMAP FETCH 1:3 (INTERNALDATE)` must show the original years (e.g. 2007/2008).
- Nextcloud Mail caches `internal_date` in its DB → after a date fix the account must be
  deleted and recreated (`occ mail:account:delete <id>` + `mail:account:create`) or its cache
  cleared (`mail:mailbox:clear-cache`), otherwise the UI keeps stale dates.

## 3. Dovecot (LXC 106) — as built

Dovecot **2.4.1** on Debian 13, installed with `dovecot-imapd dovecot-fts-xapian`.
Config is **`/etc/dovecot/local.conf`** (last include), `10-auth.conf` has
`auth-system.conf.ext` commented out to avoid PAM.

2.4 renames that broke the classic snippets (important for future edits):

| Old (2.3) | 2.4 equivalent used here |
|---|---|
| `mail_location = maildir:~/maildir` | `mail_driver = maildir` + `mail_home` + `mail_path` + `mail_inbox_path` |
| `disable_plaintext_auth = no` | `auth_allow_cleartext = yes` |
| `ssl_cert` / `ssl_key` | `ssl_server_cert_file` / `ssl_server_key_file` |
| `userdb static { uid/gid/home }` | **not accepted**; use `userdb passwd-file { passwd_file_path = ... }` (or `userdb_static_*` naming) |
| `passdb passwd-file` args line | `passdb passwd-file { passwd_file_path = ...; default_password_scheme = plain }` |

**Dovecot 2.4 FTS quirks (cost ~40 min to discover):**
- `mail_plugins` is a dict: `mail_plugins { fts = yes; fts_xapian = yes }` (a plain
  `mail_plugins = fts fts_xapian` string parses but the plugin stays disabled).
- The driver must be a **named settings block**, not a key: `fts_driver = xapian` **plus**
  `fts xapian { }`; `fts { }` alone is a fatal "missing section name".
- FTS refuses to start without a language: a **top-level** `language en { default = yes }`
  block (nesting it inside `fts xapian {}` gives "Filter language=en unexpectedly not found").
- `doveadm fts rescan -u archive` then `doveadm index -u archive '*'`; the Xapian index lands
  in `maildir/xapian-indexes` (~750 MB after partial run; full build is hours on 2 vCPU, run
  detached: `setsid nohup doveadm index -u archive "*" &`).
- Label folders are created as root by the linker script; `chown -R vmail:vmail` must run
  **after** the label step (the sync unit does labels → chown; earlier order broke Dovecot
  with "file_dotlock_create ... Permission denied").
- `parse_labels` receives IMAP-escaped names (`\\Inbox`); `make_label_folders.normalize()`
  collapses the doubling so system labels are skipped instead of becoming 225k hardlinks.

Effective settings: `mail_driver=maildir`, `mail_path=/srv/mail/%{user|username}/maildir`,
`mail_uid/mail_gid=vmail` (system user `vmail`, uid 5000), `ssl=yes` with the Debian
self-signed cert `/etc/dovecot/private/dovecot.pem` (clients must accept/trust; a Traefik
TCP/993 passthrough with the LE cert is the future fix if Spark complains), FTS via
`fts_driver = xapian` + `mail_plugins = $mail_plugins fts fts_xapian`.

Auth file `/etc/dovecot/users` (root:dovecot 0640), passwd-file format:
`archive:<password>:5000:5000::/srv/mail/archive`. Password rotated to a random 24-char
value stored at `/root/.config/gmail-backup/archive-pass` (0600, 106).

Verified: IMAPS 993 login as `archive`, `LIST`/`SELECT INBOX` OK on a seeded message.

Service: `systemctl restart dovecot`; logs `journalctl -u dovecot`.
FTS index build (after maildir copy): `doveadm index -u archive '*'` (background; Xapian index
lives on rootfs, `fts_xapian_partial=3`, `fts_message_max_size=50M`).

## 4. Webmail UI (LXC 106) — SnappyMail, NC Mail removed

**Decision (2026-12-08): Nextcloud Mail app was removed. SnappyMail is the webmail.**

Why: NC Mail keeps its own copy of every message in MySQL (`oc_mail_messages`, 136k rows) and
maintains a second index; that duplication caused multi-hour syncs and stale `sent_at` dates
after the Maildir mtime fix. SnappyMail is a pure IMAP client — no server-side mail DB, no
sync wait, and search goes straight to Dovecot's Xapian FTS.

As built on 106:
- `snappymail` app **3.2.1** installed and enabled (`occ app:install snappymail`).
- App data: `/var/www/nextcloud/data/appdata_snappymail/`; config
  `_data_/_default_/domains/default.json` (no entry in Nextcloud's normal appdata dir).
- Default domain set to IMAP `127.0.0.1:143`, `type: 0` (plain, loopback), `shortLogin: true`
  so users log in as **`archive`** (no `@domain`), `lowerLogin: true`, SSL verify off.
- SnappyMail **refuses logins lacking a domain config** ("<addr> has no domain configuration"):
  `domains/disabled` shipped with `gmail.com` listed. Fixed by removing `gmail.com` from
  `domains/disabled` and rewriting `domains/gmail.com.json` to the local Dovecot
  (`127.0.0.1:143`, type 0, SMTP disabled) — note this file ships with single-quoted JSON, so
  regenerate it from `default.json` instead of parsing it.
- Dovecot accepts both usernames for the same mailbox: `mail_home = /srv/mail/archive`,
  `mail_path = %{home}/maildir`, and `/etc/dovecot/users` has `archive` **and**
  `nafubd@gmail.com` entries (both uid/gid 5000). Verified both logins report 136,534 messages.
  Login password is the archive password, **not** the Gmail password.
- SMTP set to `127.0.0.1:25` with `"disabled": true` — sending is intentionally unavailable.
- Nextcloud Mail fully removed: `occ app:remove mail` **and** `DROP TABLE oc_mail_*` (22 tables)
  because `mail:clean-up` leaves orphan rows behind. MySQL `nextcloud` schema back to ~100 MB.
- URL: `https://cloud.lan/apps/snappymail/` (NC login, then IMAP login with `archive` +
  the password from `/root/.config/gmail-backup/archive-pass`).
- No ACL hardening on purpose: deleting mail from the archive is allowed; bigrust copy and the
  FileLu restic snapshots are the safety net.

Archive policy (important): this is an **archive, not a sync**. `gmail_archive.py` is run
explicitly when new mail must be pulled from Gmail before trimming it there; there is no
mbsync/continuous mirror. `gmail-archive-backup` is then run manually to push the delta to
FileLu.

### Label folders (Gmail-like) — implemented

`/root/make_label_folders.py` (106) reads `meta.jsonl` and hardlinks each archived message
into Maildir++ folders `maildir/.<Label>/{cur,new,tmp}` (nested `A/B` → `.A.B`). System
labels (`\Inbox`, `\Sent`, `\Draft`, `\Starred`, `\Important`, `\Spam`, `\Trash`) are skipped:
the root Maildir is "All Mail" and flags carry read/starred state. Hardlinks cost zero extra
space on the same filesystem. Idempotent; runs automatically after every `gmail-archive-sync`.
Manual: `python3 /root/make_label_folders.py --root /srv/mail/archive [--dry-run]`.

## 5. Tooling options evaluated (for future decisions)

| Need | Option | Notes |
|---|---|---|
| Web UI inside Nextcloud | **Nextcloud Mail** (chosen) | integrated, `cloud.lan/apps/mail`, heavier UI |
| Spark-like standalone webmail | SnappyMail | light, modern, no Nextcloud app install |
| Mature webmail | Roundcube | plugins, dated UI |
| Desktop/mobile clients | Spark / Thunderbird / K-9 | plain IMAPS 993 to Dovecot |
| CLI search | `notmuch` or `mu` over the same Maildir | instant queries, no server |
| One mail store, many clients | Dovecot Maildir | flags stay server-side |

## 6. Open items

1. Rotate `archive` IMAP password (`testpass` → random) and store it like other secrets.
2. Copy maildir → `/srv/mail/archive/maildir` on 106, `chown -R vmail:vmail`, build FTS index.
3. Create label hardlink folders from `meta.jsonl`.
4. Create Nextcloud Mail account via `occ mail:account:create` (or UI).
5. Optional: read-only enforcement (Dovecot ACL) so clients cannot delete from the archive;
   bigrust + FileLu copies are the current safety net instead.
6. Optional: Traefik TCP 993 passthrough with LE cert for trusted TLS on phones.
7. Gmail trim plan if more headroom needed: archive verified → delete `before:<year>` via IMAP
   (`X-GM-RAW` search + `\Deleted` + `EXPUNGE`), Takeout as raw safety copy.
