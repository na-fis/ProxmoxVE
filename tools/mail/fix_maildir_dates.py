#!/usr/bin/env python3
"""Rewrite Maildir filenames + mtimes so the message date = real INTERNALDATE.

Dovecot 2.4 derives Maildir INTERNALDATE from the file mtime (received_date) and
uses the filename prefix only as a timestamp hint, so both need fixing for archives
fetched "now" but written earlier. meta.jsonl holds the true IMAP date per UID.

Usage: fix_maildir_dates.py [--root /srv/mail/archive] [--apply]
"""
import email.utils
import json
import os
import re
import sys

ROOT = "/srv/mail/archive"
NAME_RE = re.compile(r"^(\d+)\.(.*)$")
UID_RE = re.compile(r"[,.][Uu]=(\d+):")


def load_dates(path):
    dates = {}
    with open(path) as fh:
        for line in fh:
            try:
                r = json.loads(line)
            except Exception:
                continue
            d, uid = r.get("date"), r.get("uid")
            if d and uid:
                try:
                    dates[uid] = int(email.utils.parsedate_to_datetime(d).timestamp())
                except Exception:
                    pass
    return dates


def target_dirs(root):
    base = os.path.join(root, "maildir")
    dirs = [os.path.join(base, "cur"), os.path.join(base, "new")]
    for e in os.scandir(base):
        if e.is_dir() and e.name.startswith("."):
            dirs += [os.path.join(e.path, "cur"), os.path.join(e.path, "new")]
    return [d for d in dirs if os.path.isdir(d)]


def main():
    root = ROOT
    if "--root" in sys.argv:
        root = sys.argv[sys.argv.index("--root") + 1].rstrip("/")
    apply = "--apply" in sys.argv
    dates = load_dates(os.path.join(root, "meta.jsonl"))
    print(f"meta dates: {len(dates)}")

    renamed = touched = already = missing = 0
    for d in target_dirs(root):
        for e in os.scandir(d):
            m, nm = UID_RE.search(e.name), NAME_RE.match(e.name)
            if not m or not nm:
                continue
            want = dates.get(int(m.group(1)))
            if not want:
                missing += 1
                continue
            path = e.path
            if int(nm.group(1)) != want:
                new = os.path.join(d, f"{want}.{nm.group(2)}")
                if os.path.lexists(new):
                    continue
                if apply:
                    os.rename(path, new)
                renamed += 1
                path = new if apply else path
            else:
                already += 1
            if apply:
                os.utime(path, (want, want))
                touched += 1
    print(f"{'APPLIED' if apply else 'DRY-RUN'}: renamed={renamed} mtime_set={touched} "
          f"name_ok={already} no_date={missing}")


if __name__ == "__main__":
    main()
