#!/usr/bin/env bash
# Gmail archive -> FileLu S5 (restic, encrypted). Incremental by design:
# restic stores only new/changed chunks, so repeated runs upload the delta only.
set -euo pipefail
umask 077

exec 9>/run/gmail-backup.lock
flock -n 9 || { echo "another gmail-backup run is active"; exit 0; }

set -a
. /root/.config/gmail-backup/env
set +a

echo "[$(date -Is)] start"
restic snapshots >/dev/null 2>&1 || restic init
restic backup --tag gmail-archive --host nextcloudpi \
  --exclude 'maildir/xapian-indexes' \
  --exclude 'maildir/dovecot.index*' \
  --exclude 'maildir/**/dovecot.index*' \
  --exclude 'dovecot-uidlist' \
  --exclude 'maildir/**/dovecot-uidlist' \
  /srv/mail/archive \
  /root/gmail_archive.py \
  /root/make_label_folders.py \
  /etc/dovecot/local.conf \
  /etc/dovecot/users
restic forget --tag gmail-archive --keep-last 3 --prune
echo "[$(date -Is)] done"
