#!/usr/bin/env python3
"""Materialize Gmail labels as Maildir++ folders via hardlinks (zero extra space).

Reads ROOT/meta.jsonl (uid + labels) and links each already-archived message into
maildir/.<Label>/{cur,new,tmp}. Idempotent: skips existing links.

Nested labels ("Work/Projects") -> ".Work.Projects" (Maildir++ separator '.').
System labels (\\Inbox, \\Sent, \\Draft, \\Starred, \\Important, \\Spam, \\Trash)
are skipped: All Mail is already the archive root, and flag state carries the rest.

Use --all-mail-folder NAME to also expose the full archive as a named folder
(symlink-free: Dovecot's INBOX already is the Maildir root, so usually not needed).

Usage: make_label_folders.py [--root DIR] [--dry-run]
"""
import json
import os
import re
import sys

DEFAULT_ROOT = "/srv/mail/archive"
SYSTEM = {"\\Inbox", "\\Sent", "\\Draft", "\\Starred", "\\Important",
          "\\Spam", "\\Trash", "\\All", "\\Flagged", "\\Scheduled"}


def normalize(label):
    """IMAP quoting leaves doubled backslashes: '\\\\Inbox' -> '\\Inbox'."""
    return label.replace("\\\\", "\\")
NAME_RE = re.compile(r"[,.][Uu]=(\d+):")


def maildir_cur(root):
    return os.path.join(root, "cur")


def existing_by_uid(root):
    out = {}
    for d in ("cur", "new"):
        p = os.path.join(root, d)
        if not os.path.isdir(p):
            continue
        for e in os.scandir(p):
            m = NAME_RE.search(e.name)
            if m:
                out[int(m.group(1))] = e.path
    return out


def label_dir(root, label):
    parts = [p for p in label.split("/") if p]
    if not parts:
        return None
    name = "." + ".".join(parts)
    return os.path.join(root, name)


def main():
    root = DEFAULT_ROOT
    dry = "--dry-run" in sys.argv
    if "--root" in sys.argv:
        root = sys.argv[sys.argv.index("--root") + 1].rstrip("/")
    maildir = os.path.join(root, "maildir")
    meta = os.path.join(root, "meta.jsonl")
    if not os.path.isdir(maildir) or not os.path.isfile(meta):
        sys.exit(f"missing {maildir} or {meta}")

    src = existing_by_uid(maildir)
    linked = made = skipped = 0
    labels_seen = set()

    with open(meta) as fh:
        for line in fh:
            try:
                rec = json.loads(line)
            except Exception:
                continue
            uid = rec.get("uid")
            path = src.get(uid)
            if not path:
                continue
            for raw in rec.get("labels") or []:
                label = normalize(raw)
                if not label or label in SYSTEM:
                    continue
                ld = label_dir(maildir, label)
                if not ld:
                    continue
                labels_seen.add(label)
                for sub in ("cur", "new", "tmp"):
                    os.makedirs(os.path.join(ld, sub), exist_ok=True)
                # unseen messages live in new/, seen in cur/
                sub = "new" if os.path.basename(os.path.dirname(path)) == "new" else "cur"
                base = os.path.basename(path)
                target = os.path.join(ld, sub, base)
                if os.path.lexists(target):
                    skipped += 1
                    continue
                if dry:
                    made += 1
                    continue
                try:
                    os.link(path, target)
                    linked += 1
                except OSError as e:
                    print(f"link failed {base} -> {ld}: {e}", file=sys.stderr)
    print(f"labels={len(labels_seen)} linked={linked} already={skipped} dry_run={made}")


if __name__ == "__main__":
    main()
