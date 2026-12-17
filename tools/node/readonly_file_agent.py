#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""readonly_file_agent.py -- read-only remote file agent for a tailnet node.

Exposes three GET endpoints to a trusted hub (or to yourself over the tailnet):
  GET /api/health            -> minimal liveness (details require auth)
  GET /api/list?path=...     -> directory listing (JSON)
  GET /api/raw?path=...      -> file bytes (supports Range)

Hard rules:
  * GET only. There is no write/delete/rename endpoint at all.
  * Auth: X-Node-Token must equal the token file (constant-time compare).
  * Deny by default: configure --roots, or explicitly opt into --allow-whole-disk.
  * Resolved paths outside the allowed roots, symlinks/reparse points, sensitive
    names/substrings and risky extensions are denied.
  * Bind to 127.0.0.1 or a specific tailnet IP. 0.0.0.0 is refused.

Keep the token OUT of synced folders. A token replicated to every peer protects
nothing (see docs/security.md).
"""
from __future__ import annotations

import argparse
import hmac
import json
import mimetypes
import os
import re
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlparse

VERSION = "2.1"
MAX_LIST = 2000

DENY_SUBSTRINGS = (
    "\\secrets", "/secrets", "secret-", "secret_", "secrets.",
    "\\secret", "/secret", "\\password", "/password", "\\token", "/token",
    "\\apikey", "/apikey", "api_key",
    "\\.ssh", "/.ssh", "\\.gnupg", "/.gnupg",
    "\\credentials", "/credentials", "credential",
    "\\windows\\system32\\config", "\\windows\\system32\\sam",
    "appdata\\roaming\\microsoft\\credentials",
    "appdata\\local\\microsoft\\credentials",
    "\\bitlocker", "\\dpapi", "\\microsoft\\protect",
    "\\.aws", "/.aws", "\\.azure", "/.azure", "\\.kube", "/.kube",
    "\\.docker", "/.docker", "\\.git-credentials", "/.git-credentials",
)
DENY_NAMES = {
    ".env", ".npmrc", ".pypirc", ".netrc", "_netrc", ".git-credentials",
    "id_rsa", "id_ed25519", "id_ecdsa", "id_dsa", "ntds.dit", "sam", "security",
    "secrets.json", "secrets.yaml", "secrets.yml", "credentials.json",
    "login data", "cookies", "web data", "key3.db", "key4.db", "logins.json",
    "wallet.dat", "passwords.txt", "tokens.json", "token.json",
}
DENY_EXTS = {
    ".pem", ".pfx", ".p12", ".key", ".kdbx", ".kdb", ".1pif", ".ovpn",
    ".jks", ".keystore", ".p8", ".ppk",
    ".7z", ".zip", ".rar", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".cab", ".iso",
    ".exe", ".dll", ".msi", ".bat", ".cmd", ".ps1", ".vbs", ".js",
    ".db", ".sqlite", ".sqlite3",
}

ALLOWED_ROOTS: list[tuple[str, str]] = []
ALLOW_WHOLE_DISK = False


def log(msg: str) -> None:
    line = "%s %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg)
    try:
        sys.stderr.write(line + "\n")
        sys.stderr.flush()
    except Exception:
        pass


def load_token(path: str) -> str:
    with open(path, "r", encoding="utf-8-sig") as f:
        return f.read().strip()


def _resolve(path: str) -> str:
    return os.path.normcase(os.path.realpath(os.path.abspath(path)))


def inside_roots(path: str) -> bool:
    if ALLOW_WHOLE_DISK:
        return True
    if not ALLOWED_ROOTS:
        return False
    real = _resolve(path)
    return any(real == _resolve(root) or real.startswith(_resolve(root) + os.sep) for _name, root in ALLOWED_ROOTS)


def is_denied(path: str) -> bool:
    raw = os.path.abspath(path)
    for candidate in {raw, os.path.realpath(raw)}:
        low = candidate.lower().replace("/", "\\")
        for token in DENY_SUBSTRINGS:
            if token.replace("/", "\\") in low:
                return True
        name = os.path.basename(low)
        if name in DENY_NAMES or name.startswith(".env"):
            return True
        if os.path.splitext(name)[1].lower() in DENY_EXTS:
            return True
    return False


def is_allowed(path: str) -> bool:
    if os.path.islink(path):
        return False
    try:
        if os.name == "nt":
            st = os.stat(path, follow_symlinks=False)
            if getattr(st, "st_file_attributes", 0) & 0x400:  # FILE_ATTRIBUTE_REPARSE_POINT
                return False
    except OSError:
        return False
    return (not is_denied(path)) and inside_roots(path)


def guess_type(path: str) -> str:
    ctype, _ = mimetypes.guess_type(path)
    if not ctype:
        ext = os.path.splitext(path)[1].lower()
        ctype = {
            ".md": "text/markdown; charset=utf-8",
            ".txt": "text/plain; charset=utf-8",
            ".log": "text/plain; charset=utf-8",
            ".py": "text/plain; charset=utf-8",
            ".json": "application/json; charset=utf-8",
        }.get(ext, "application/octet-stream")
    return ctype


def entry_of(path: str):
    st = os.stat(path)
    return {
        "name": os.path.basename(path),
        "path": path,
        "dir": os.path.isdir(path),
        "size": st.st_size,
        "mtime": time.strftime("%Y-%m-%d %H:%M", time.localtime(st.st_mtime)),
    }


def drive_roots():
    return [letter + ":\\" for letter in "CDEFGH" if os.path.exists(letter + ":\\")]


class Handler(BaseHTTPRequestHandler):
    server_version = "readonly-file-agent/" + VERSION
    token = ""

    def log_message(self, fmt, *args):
        pass

    def _json(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def _auth(self) -> bool:
        got = self.headers.get("X-Node-Token", "")
        if not self.token:
            return False
        try:
            return hmac.compare_digest(got.encode("utf-8", "surrogateescape"),
                                       self.token.encode("utf-8", "surrogateescape"))
        except Exception:
            return False

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)

        if path == "/api/health":
            # Unauthenticated liveness must not leak hostnames, paths or roots.
            obj = {"ok": True, "version": VERSION}
            if self._auth():
                obj["node"] = os.environ.get("COMPUTERNAME", "?")
                obj["roots"] = [name for name, _ in ALLOWED_ROOTS] or (drive_roots() if ALLOW_WHOLE_DISK else [])
            return self._json(200, obj)

        if not self._auth():
            return self._json(401, {"error": "unauthorized"})

        if path == "/api/list":
            target = (qs.get("path") or [""])[0]
            if not target:
                roots = [name for name, _ in ALLOWED_ROOTS] or (drive_roots() if ALLOW_WHOLE_DISK else [])
                return self._json(200, {"path": "", "roots": roots, "entries": []})
            target = os.path.abspath(target)
            if not is_allowed(target):
                return self._json(403, {"error": "denied"})
            if not os.path.isdir(target):
                return self._json(404, {"error": "not a directory"})
            try:
                names = os.listdir(target)
            except Exception as e:
                return self._json(500, {"error": str(e)})
            entries = []
            for name in names[:MAX_LIST]:
                p = os.path.join(target, name)
                try:
                    if not is_allowed(p):
                        continue
                    entries.append(entry_of(p))
                except Exception:
                    continue
            entries.sort(key=lambda e: (not e["dir"], e["name"].lower()))
            parent = os.path.dirname(target.rstrip("\\/")) or ""
            return self._json(200, {"path": target, "parent": parent, "entries": entries})

        if path == "/api/raw":
            target = (qs.get("path") or [""])[0]
            if not target:
                return self._json(400, {"error": "path required"})
            target = os.path.abspath(target)
            if not is_allowed(target):
                return self._json(403, {"error": "denied"})
            if not os.path.isfile(target):
                return self._json(404, {"error": "not a file"})
            try:
                self._stream_file(target)
            except Exception as e:
                log("stream error: %r" % (e,))
            return

        return self._json(404, {"error": "not found"})

    def _stream_file(self, path):
        size = os.path.getsize(path)
        start, end = 0, size - 1
        rng = self.headers.get("Range", "")
        m = re.match(r"bytes=(\d*)-(\d*)", rng or "")
        partial = False
        if m and size > 0:
            partial = True
            if m.group(1):
                start = int(m.group(1))
            if m.group(2):
                end = int(m.group(2))
            end = min(end, size - 1)
            if start > end:
                start, end = 0, size - 1
                partial = False
        length = end - start + 1 if size > 0 else 0
        self.send_response(206 if partial else 200)
        self.send_header("Content-Type", guess_type(path))
        self.send_header("Content-Length", str(length))
        self.send_header("Accept-Ranges", "bytes")
        if partial:
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
        self.send_header("Content-Disposition", 'inline; filename="%s"' % quote(os.path.basename(path)))
        self.end_headers()
        if size == 0:
            return
        with open(path, "rb") as f:
            f.seek(start)
            remaining = length
            while remaining > 0:
                chunk = f.read(min(256 * 1024, remaining))
                if not chunk:
                    break
                self.wfile.write(chunk)
                remaining -= len(chunk)


def parse_roots(spec: str) -> list[tuple[str, str]]:
    out = []
    for item in (spec or "").split(","):
        item = item.strip()
        if not item or "=" not in item:
            continue
        name, path = item.split("=", 1)
        if not os.path.isdir(path):
            log("root does not exist, skipping: %s=%s" % (name, path))
            continue
        out.append((name.strip(), _resolve(path.strip())))
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bind", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8791)
    ap.add_argument("--token-file", required=True)
    ap.add_argument("--roots", default="", help="name=path[,name=path...] read-only roots")
    ap.add_argument("--allow-whole-disk", action="store_true", help="explicitly allow all drives (still subject to deny rules)")
    args = ap.parse_args()

    global ALLOWED_ROOTS, ALLOW_WHOLE_DISK
    ALLOWED_ROOTS = parse_roots(args.roots)
    ALLOW_WHOLE_DISK = bool(args.allow_whole_disk)
    if not ALLOWED_ROOTS and not ALLOW_WHOLE_DISK:
        log("refusing to start: configure --roots or explicitly pass --allow-whole-disk")
        return 2
    Handler.token = load_token(args.token_file)
    if not Handler.token:
        log("empty token")
        return 2
    if len(Handler.token) < 16:
        log("refusing weak token (<16 chars)")
        return 2
    if not args.bind or args.bind.strip() in ("0.0.0.0", "::", "*"):
        log("refusing to bind an unspecified address; use 127.0.0.1 or a specific tailnet IP")
        return 2
    httpd = ThreadingHTTPServer((args.bind, args.port), Handler)
    httpd.daemon_threads = True
    log("listening on %s:%d mode=%s" % (args.bind, args.port, "whole-disk" if ALLOW_WHOLE_DISK else "allowlist"))
    httpd.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
