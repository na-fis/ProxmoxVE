#!/usr/bin/env python3
"""Resumable Gmail IMAP -> Maildir archiver (parallel).

Reads password from /root/.gmail-apppass. Syncs "[Gmail]/All Mail" readonly,
one copy per message, preserves flags in Maildir filenames, and writes
per-message metadata (Gmail labels, INTERNALDATE, size) to meta.jsonl.

Resumable: re-run any time; already-archived UIDs are skipped.
"""
import imaplib
import json
import os
import re
import socket
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

# Defaults; overridden by --root / --passfile (see main())
ROOT = "/mnt/bigrust/gmail-archive"
MAILDIR = os.path.join(ROOT, "maildir")
META = os.path.join(ROOT, "meta.jsonl")
STATE = os.path.join(ROOT, "state.json")
LOG = os.path.join(ROOT, "archive.log")
LOCK = os.path.join(ROOT, ".lock")
PASSFILE = "/root/.gmail-apppass"
USER = "nafubd@gmail.com"
FOLDER = '"[Gmail]/All Mail"'
HOST = "pve"
META_BATCH = 500
BODY_BATCH = 50
WORKERS = int(os.environ.get("WORKERS", "6"))

FLAGMAP = {b"\\Seen": "S", b"\\Flagged": "F", b"\\Answered": "R",
           b"\\Draft": "D", b"\\Deleted": "T", b"\\Recent": ""}
NAME_RE = re.compile(r"[,.][Uu]=(\d+):")

_counter = 0
_clock = threading.Lock()
UID_EPOCH = {}  # uid -> true INTERNALDATE epoch, loaded from meta.jsonl


def log(msg):
    line = time.strftime("%Y-%m-%d %H:%M:%S ") + msg
    print(line, flush=True)


def connect():
    h = imaplib.IMAP4_SSL("imap.gmail.com", 993, timeout=300)
    h.login(USER, open(PASSFILE).read().strip())
    typ, _ = h.select(FOLDER, readonly=True)
    if typ != "OK":
        raise RuntimeError("select failed")
    return h


def ensure_dirs():
    for d in ("cur", "new", "tmp"):
        os.makedirs(os.path.join(MAILDIR, d), exist_ok=True)


def existing_uids():
    seen = set()
    for d in ("cur", "new"):
        with os.scandir(os.path.join(MAILDIR, d)) as it:
            for e in it:
                m = NAME_RE.search(e.name)
                if m:
                    seen.add(int(m.group(1)))
    return seen


def unique_name(uid, flags, ts=None):
    global _counter
    with _clock:
        _counter += 1
        seq = _counter
    fstr = "".join(sorted({FLAGMAP.get(x, "") for x in flags}))
    return (f"{ts or int(time.time())}.M{uid}P{os.getpid()}.S{seq}.{HOST},"
            f"U={uid}:2,{fstr}")


def write_msg(uid, raw, flags):
    ts = UID_EPOCH.get(uid)
    name = unique_name(uid, flags, ts)
    tmp = os.path.join(MAILDIR, "tmp", name)
    dest = os.path.join(MAILDIR, "cur", name)
    with open(tmp, "wb") as fh:
        fh.write(raw)
    os.rename(tmp, dest)
    if ts:
        # Dovecot derives INTERNALDATE from mtime for Maildir
        os.utime(dest, (ts, ts))


def parse_flags(blob):
    m = re.search(rb"FLAGS \(([^)]*)\)", blob)
    return m.group(1).split() if m else []


def parse_labels(blob):
    m = re.search(rb"X-GM-LABELS \(([^)]*)\)", blob)
    if not m:
        return []
    out = []
    for tok in re.findall(rb'"((?:[^"\\]|\\.)*)"|(\S+)', m.group(1)):
        v = tok[0] if tok[0] else tok[1]
        s = v.decode("utf-8", "replace")
        if "&" in s:
            try:
                import base64
                s = s.encode().decode("utf-7") if False else s
            except Exception:
                pass
        out.append(s)
    return out


def parse_date(blob):
    m = re.search(rb'INTERNALDATE "([^"]+)"', blob)
    return m.group(1).decode() if m else None


def parse_size(blob):
    m = re.search(rb"RFC822\.SIZE (\d+)", blob)
    return int(m.group(1)) if m else None


def meta_pass(uids):
    have = set()
    if os.path.exists(META):
        with open(META) as fh:
            for line in fh:
                try:
                    have.add(json.loads(line)["uid"])
                except Exception:
                    pass
    todo = [u for u in uids if u not in have]
    log(f"meta: {len(have)} known, {len(todo)} to fetch")
    if not todo:
        return
    h = connect()
    with open(META, "a", buffering=1) as fh:
        for i in range(0, len(todo), META_BATCH):
            chunk = todo[i:i + META_BATCH]
            set_ = ",".join(str(u) for u in chunk)
            try:
                typ, data = h.uid("FETCH", set_,
                                  "(UID FLAGS INTERNALDATE RFC822.SIZE X-GM-LABELS)")
            except (imaplib.IMAP4.abort, socket.error) as e:
                log(f"meta retry: {e}")
                h = connect()
                typ, data = h.uid("FETCH", set_,
                                  "(UID FLAGS INTERNALDATE RFC822.SIZE X-GM-LABELS)")
            for item in data:
                blob = item[0] if isinstance(item, tuple) else item
                if not isinstance(blob, bytes) or b"RFC822.SIZE" not in blob:
                    continue
                mu = re.search(rb"UID (\d+)", blob)
                if not mu:
                    continue
                rec = {"uid": int(mu.group(1)),
                       "flags": [f.decode(errors="replace") for f in parse_flags(blob)],
                       "date": parse_date(blob),
                       "labels": parse_labels(blob),
                       "size": parse_size(blob)}
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            if (i // META_BATCH) % 20 == 0:
                log(f"meta {i+len(chunk)}/{len(todo)}")
    h.logout()


_stats = {"ok": 0, "fail": 0, "bytes": 0}
_stats_lock = threading.Lock()
_t0 = time.time()


def worker(batches):
    h = connect()
    for chunk in batches:
        set_ = ",".join(str(u) for u in chunk)
        try:
            typ, data = h.uid("FETCH", set_, "(UID FLAGS BODY.PEEK[])")
        except (imaplib.IMAP4.abort, socket.error) as e:
            log(f"worker reconnect: {e}")
            try:
                h.logout()
            except Exception:
                pass
            h = connect()
            try:
                typ, data = h.uid("FETCH", set_, "(UID FLAGS BODY.PEEK[])")
            except Exception as e2:
                log(f"batch FAILED {chunk[0]}..{chunk[-1]}: {e2}")
                with _stats_lock:
                    _stats["fail"] += len(chunk)
                continue
        got = {}
        for item in data:
            if isinstance(item, tuple) and len(item) == 2:
                blob, raw = item
                mu = re.search(rb"UID (\d+)", blob)
                if mu:
                    got[int(mu.group(1))] = (parse_flags(blob), raw)
        nbytes = 0
        for u in chunk:
            if u in got:
                flags, raw = got[u]
                write_msg(u, raw, flags)
                nbytes += len(raw)
            else:
                with _stats_lock:
                    _stats["fail"] += 1
        with _stats_lock:
            _stats["ok"] += len(got)
            _stats["bytes"] += nbytes
            if _stats["ok"] % 1000 < BODY_BATCH:
                el = time.time() - _t0
                rate = _stats["ok"] / el if el else 0
                log(f"progress ok={_stats['ok']} fail={_stats['fail']} "
                    f"{_stats['bytes']/1024**3:.2f} GiB {rate:.1f} msg/s "
                    f"eta={(len(batches)*BODY_BATCH)/rate/60 if rate else 0:.0f} min")
    try:
        h.logout()
    except Exception:
        pass


def load_uid_epochs():
    import email.utils
    out = {}
    if not os.path.exists(META):
        return out
    with open(META) as fh:
        for line in fh:
            try:
                r = json.loads(line)
            except Exception:
                continue
            d, uid = r.get("date"), r.get("uid")
            if d and uid:
                try:
                    out[uid] = int(email.utils.parsedate_to_datetime(d).timestamp())
                except Exception:
                    pass
    return out


def main():
    global ROOT, MAILDIR, META, STATE, LOG, LOCK, PASSFILE, UID_EPOCH
    limit = None
    if "--limit" in sys.argv:
        limit = int(sys.argv[sys.argv.index("--limit") + 1])
    if "--root" in sys.argv:
        ROOT = sys.argv[sys.argv.index("--root") + 1].rstrip("/")
    if "--passfile" in sys.argv:
        PASSFILE = sys.argv[sys.argv.index("--passfile") + 1]
    MAILDIR = os.path.join(ROOT, "maildir")
    META = os.path.join(ROOT, "meta.jsonl")
    STATE = os.path.join(ROOT, "state.json")
    LOG = os.path.join(ROOT, "archive.log")
    LOCK = os.path.join(ROOT, ".lock")
    ensure_dirs()
    if os.path.exists(LOCK):
        pid = open(LOCK).read().strip()
        if pid.isdigit() and os.path.exists(f"/proc/{pid}"):
            print(f"already running pid {pid}", file=sys.stderr)
            sys.exit(3)
    open(LOCK, "w").write(str(os.getpid()))

    h = connect()
    typ, data = h.uid("SEARCH", "ALL")
    uids = [int(x) for x in data[0].split()]
    h.logout()
    log(f"server: {len(uids)} uids")

    meta_pass(uids)
    UID_EPOCH = load_uid_epochs()
    log(f"dates known for {len(UID_EPOCH)} uids")

    have = existing_uids()
    todo = [u for u in uids if u not in have]
    if limit:
        todo = todo[:limit]
    log(f"local: {len(have)} archived, {len(todo)} to fetch, workers={WORKERS}")

    batches = [todo[i:i + BODY_BATCH] for i in range(0, len(todo), BODY_BATCH)]
    stripes = [batches[i::WORKERS] for i in range(WORKERS)]
    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        for f in [ex.submit(worker, s) for s in stripes]:
            f.result()

    after = existing_uids()
    missing = [u for u in uids if u not in after]
    log(f"summary: server={len(uids)} archived={len(after)} missing={len(missing)}")
    with open(STATE, "w") as fh:
        json.dump({"server_uids": len(uids), "archived": len(after),
                   "missing": len(missing), "finished": time.strftime("%FT%T%z"),
                   "folder": FOLDER, "user": USER}, fh, indent=1)
    if not missing:
        os.remove(LOCK)


if __name__ == "__main__":
    main()
