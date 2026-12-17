#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""fetch_node.py -- read-only "fetch mailbox" broker for one node (protocol v2).

Watches <dropbox>/fetch/requests-v2/<node>/*.json, searches allow-listed roots,
optionally copies matching files, and publishes an immutable result directory
<dropbox>/fetch/results-v2/<node>/<id>/ with status.json, manifest.json, README.md
and files/<root>/...

Safety:
  * Read-only; source files are never modified or deleted.
  * Idempotent: an existing result directory means "already done".
  * Requests are never deleted (deletions propagate through Syncthing).
  * Symlinks, sensitive names/substrings, credential stores, databases, archives
    and executables are denied.
  * No configured roots = fail closed (the broker exits instead of serving nothing
    or accidentally widening scope).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import time
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.environ.get("FETCH_ROOT") or os.path.abspath(os.path.join(HERE, "..", "..", "dropbox", "fetch"))
LOG = os.environ.get("FETCH_LOG", "")
MAX_FILE_MB = int(os.environ.get("FETCH_MAX_FILE_MB", "500"))
MAX_TOTAL_MB = int(os.environ.get("FETCH_MAX_TOTAL_MB", "1000"))
MAX_FILES = int(os.environ.get("FETCH_MAX_FILES", "200"))
MAX_REQUEST_BYTES = 64 * 1024
ID_RE = re.compile(r"^(?!\.{1,2}$)[A-Za-z0-9._-]{1,120}$")
SKIP_DIRS = {".stversions", ".stfolder", ".git", "node_modules", "__pycache__", ".obsidian"}
DENY_SUBSTRINGS = (
    "\\secrets", "/secrets", "secret-", "secret_", "secrets.",
    "\\secret", "/secret", "\\password", "/password", "\\token", "/token",
    "\\apikey", "/apikey", "api_key",
    "\\.ssh", "/.ssh", "\\.gnupg", "/.gnupg", "credential",
    "\\bitlocker", "\\dpapi", "\\.aws", "/.aws", "\\.azure", "/.azure",
    "\\.kube", "/.kube", "\\.docker", "/.docker",
    "\\.git-credentials", "/.git-credentials",
)
DENY_NAMES = {".env", ".npmrc", ".pypirc", ".netrc", "_netrc", "id_rsa", "id_ed25519",
              "id_ecdsa", "id_dsa", "ntds.dit", "sam", "secrets.json", "secrets.yaml",
              "credentials.json", "login data", "cookies", "web data", "key3.db",
              "key4.db", "logins.json", "wallet.dat", "passwords.txt", "tokens.json",
              "token.json", ".git-credentials"}
DENY_EXTS = {
    ".pem", ".pfx", ".p12", ".key", ".kdbx", ".kdb", ".1pif", ".ovpn",
    ".7z", ".zip", ".rar", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".cab", ".iso",
    ".exe", ".dll", ".msi", ".bat", ".cmd", ".ps1", ".vbs", ".js",
    ".db", ".sqlite", ".sqlite3",
}


def log(msg: str) -> None:
    line = "%s %s" % (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg)
    if LOG:
        try:
            os.makedirs(os.path.dirname(LOG), exist_ok=True)
            with open(LOG, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except Exception:
            pass
    try:
        print(line, flush=True)
    except Exception:
        pass


def load_roots(node: str, cli_roots: str = "") -> list[tuple[str, str]]:
    if cli_roots:
        out = []
        for item in cli_roots.split(","):
            if "=" in item:
                name, path = item.split("=", 1)
                if os.path.isdir(path):
                    out.append((name.strip(), os.path.realpath(path.strip())))
        if out:
            return out
    path = os.environ.get("FETCH_ROOTS_FILE", "")
    if path:
        try:
            with open(path, "r", encoding="utf-8-sig") as f:
                data = json.load(f)
            roots = data.get(node) or data.get("default")
            if roots:
                return [(r["name"], os.path.realpath(r["path"])) for r in roots if os.path.isdir(r["path"])]
        except Exception:
            pass
    return []


def inside(root_path: str, full: str) -> bool:
    real_root = os.path.realpath(root_path)
    real_full = os.path.realpath(full)
    return real_full == real_root or real_full.startswith(real_root + os.sep)


def is_sensitive(path: str) -> bool:
    low = os.path.realpath(path).lower().replace("/", "\\")
    if any(token.replace("/", "\\") in low for token in DENY_SUBSTRINGS):
        return True
    name = os.path.basename(low)
    return (name in DENY_NAMES or name.startswith(".env") or
            os.path.splitext(name)[1].lower() in DENY_EXTS)


def walk_files(root_path: str):
    for dirpath, dirnames, filenames in os.walk(root_path, followlinks=False):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and
                       not os.path.islink(os.path.join(dirpath, d)) and
                       not is_sensitive(os.path.join(dirpath, d))]
        for name in filenames:
            full = os.path.join(dirpath, name)
            try:
                if os.path.islink(full) or not inside(root_path, full) or is_sensitive(full):
                    continue
                st = os.stat(full)
            except Exception:
                continue
            rel = os.path.relpath(full, root_path).replace("\\", "/")
            yield full, rel, st


def search(roots, text: str, exts: list[str], top: int) -> tuple[list[dict], int]:
    needles = [x.lower() for x in text.split() if x.strip()]
    ext_set = set("." + e.lstrip(".").lower() for e in exts if e)
    hits = []
    scanned = 0
    for name, base in roots:
        for full, rel, st in walk_files(base):
            scanned += 1
            low = rel.lower()
            if ext_set and os.path.splitext(rel)[1].lower() not in ext_set:
                continue
            if needles and not all(n in low for n in needles):
                continue
            hits.append({
                "root": name, "rel": rel, "name": os.path.basename(rel),
                "size": st.st_size,
                "mtime": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d"),
                "ext": os.path.splitext(rel)[1].lower(),
                "score": sum(low.count(n) for n in needles) + (2 if needles and needles[0] in os.path.basename(low) else 0),
            })
    hits.sort(key=lambda h: (-h["score"], -h["size"]))
    return hits[:top], scanned


def sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def write_atomic(path: str, text: str) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def _human(n: int) -> str:
    v = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if v < 1024 or unit == "GB":
            return ("%.0f %s" % (v, unit)) if unit == "B" else ("%.1f %s" % (v, unit))
        v /= 1024.0
    return "-"


def readme_text(req: dict, hits: list[dict], state: str, message: str) -> str:
    q = req.get("query") or {}
    lines = [
        "# Fetch result · %s" % req.get("id", ""), "",
        "- target node: `%s`" % req.get("target", ""),
        "- action: `%s`" % req.get("action", ""),
        "- keywords: `%s`" % q.get("text", ""),
        "- extensions: `%s`" % (", ".join(q.get("extensions") or []) or "any"),
        "- state: `%s`" % state,
        "- note: %s" % message,
        "- generated: %s" % datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "", "## Hits", "",
    ]
    if not hits:
        lines.append("(none)")
    for h in hits:
        lines.append("- `%s/%s` · %s · %s" % (h["root"], h["rel"], _human(h["size"]), h.get("mtime", "")))
    return "\n".join(lines) + "\n"


def process(req_path: str, node: str, roots) -> None:
    if os.path.getsize(req_path) > MAX_REQUEST_BYTES:
        raise ValueError("request too large")
    with open(req_path, "r", encoding="utf-8-sig") as f:
        req = json.load(f)
    file_id = os.path.splitext(os.path.basename(req_path))[0]
    rid = str(req.get("id") or file_id)
    if not ID_RE.match(rid) or rid != file_id or rid != rid.rstrip(". "):
        raise ValueError("id must match the request filename and contain only [A-Za-z0-9._-]")
    if req.get("target") and req["target"] != node:
        raise ValueError("request target does not match this node")
    out_base = os.path.join(ROOT, "results-v2", node)
    out_dir = os.path.join(out_base, rid)
    if os.path.isdir(out_dir):
        return
    q = req.get("query") or {}
    text = str(q.get("text") or "").strip()
    exts = q.get("extensions") or []
    if isinstance(exts, str):
        exts = [exts]
    try:
        top = max(1, min(50, int(req.get("top") or 5)))
    except Exception:
        top = 5
    action = req.get("action") or "search"
    if action not in ("search", "fetch"):
        raise ValueError("action must be search or fetch")
    if not text:
        raise ValueError("query.text is required")
    started = time.time()
    hits, scanned = search(roots, text, exts, top)

    os.makedirs(out_base, exist_ok=True)
    tmpdir = out_dir + ".tmp"
    if os.path.isdir(tmpdir):
        shutil.rmtree(tmpdir, ignore_errors=True)
    os.makedirs(tmpdir, exist_ok=True)

    copied = []
    total = 0
    if action == "fetch":
        budget = MAX_TOTAL_MB * 1024 * 1024
        for h in hits[:MAX_FILES]:
            src = os.path.join(dict(roots)[h["root"]], h["rel"])
            try:
                if os.path.islink(src) or not inside(dict(roots)[h["root"]], src) or is_sensitive(src):
                    continue
                st = os.stat(src)
            except Exception:
                continue
            if st.st_size > MAX_FILE_MB * 1024 * 1024:
                continue
            if total + st.st_size > budget:
                continue
            dst = os.path.join(tmpdir, "files", h["root"], h["rel"])
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(src, dst)
            total += st.st_size
            item = dict(h)
            item["sha256"] = sha256(dst)
            copied.append(item)

    state = "done"
    message = ("done: %d candidates, %d files copied" % (len(hits), len(copied))) if action == "fetch" else \
              ("done: %d candidates (search only)" % len(hits))
    status = {
        "schema": 2, "id": rid, "node": node, "action": action, "state": state,
        "updated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "files": len(copied) if action == "fetch" else 0,
        "candidates": len(hits), "total_bytes": total,
        "scanned_entries": scanned, "seconds": round(time.time() - started, 3),
        "message": message,
    }
    manifest = {
        "schema": 2, "id": rid, "node": node, "action": action,
        "query": q, "generated_at": status["updated_at"],
        "files": copied, "candidates": hits,
    }
    write_atomic(os.path.join(tmpdir, "status.json"), json.dumps(status, ensure_ascii=False, indent=2))
    write_atomic(os.path.join(tmpdir, "manifest.json"), json.dumps(manifest, ensure_ascii=False, indent=2))
    write_atomic(os.path.join(tmpdir, "README.md"), readme_text(req, copied if action == "fetch" else hits, state, message))
    os.replace(tmpdir, out_dir)
    log("done %s action=%s hits=%d copied=%d" % (rid, action, len(hits), len(copied)))


def mark_rejected(path: str, node: str, error: str) -> None:
    """Publish a terminal rejected result so a malformed request is not retried forever."""
    file_id = os.path.splitext(os.path.basename(path))[0]
    rid = file_id if ID_RE.match(file_id) and file_id == file_id.rstrip(". ") else ""
    if not rid:
        return
    out_dir = os.path.join(ROOT, "results-v2", node, rid)
    if os.path.exists(out_dir):
        return
    tmpdir = out_dir + ".tmp"
    try:
        if os.path.isdir(tmpdir):
            return
        os.makedirs(tmpdir)
        now = datetime.now().astimezone().isoformat(timespec="seconds")
        status = {"schema": 2, "id": rid, "node": node, "action": "invalid", "state": "rejected",
                  "updated_at": now, "files": 0, "candidates": 0, "total_bytes": 0,
                  "message": "rejected: %s" % error}
        manifest = {"schema": 2, "id": rid, "node": node, "error": error, "generated_at": now}
        write_atomic(os.path.join(tmpdir, "status.json"), json.dumps(status, ensure_ascii=False, indent=2))
        write_atomic(os.path.join(tmpdir, "manifest.json"), json.dumps(manifest, ensure_ascii=False, indent=2))
        write_atomic(os.path.join(tmpdir, "README.md"), "Rejected request: %s\n" % error)
        os.replace(tmpdir, out_dir)
    except Exception as e:
        log("could not mark rejected %s: %r" % (rid, e))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--node", default="node")
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--fetch-root", default="")
    ap.add_argument("--roots", default="")
    ap.add_argument("--log", default="")
    ap.add_argument("--loop", type=int, default=0)
    args = ap.parse_args()
    global ROOT, LOG
    if args.fetch_root:
        ROOT = args.fetch_root
    if args.log:
        LOG = args.log
    node = args.node
    if not ID_RE.match(node) or node != node.rstrip(". "):
        log("invalid node name: %s" % node)
        return 2
    bin_dir = os.path.join(ROOT, "requests-v2", node)
    os.makedirs(bin_dir, exist_ok=True)
    roots = load_roots(node, args.roots)
    if not roots:
        log("FATAL: no roots configured for node=%s (use --roots name=path or FETCH_ROOTS_FILE)" % node)
        return 2
    log("start node=%s roots=%s bin=%s" % (node, [r[0] for r in roots], bin_dir))

    while True:
        try:
            for name in sorted(os.listdir(bin_dir)):
                if not name.endswith(".json") or name.endswith(".tmp"):
                    continue
                path = os.path.join(bin_dir, name)
                try:
                    process(path, node, roots)
                except ValueError as e:
                    log("rejected %s: %r" % (name, e))
                    mark_rejected(path, node, str(e))
                except Exception as e:
                    log("failed %s: %r" % (name, e))
        except Exception as e:
            log("scan error: %r" % (e,))
        if args.once or args.loop <= 0:
            break
        time.sleep(max(3, args.loop))
    return 0


if __name__ == "__main__":
    sys.exit(main())
