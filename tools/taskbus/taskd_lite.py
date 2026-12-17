#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""taskd_lite.py — a small, dependency-free task bus for Weft.

Why: a file-bus (Syncthing) is durable and needs no ports, but it has no
leases, retries or attribution. This task bus adds exactly those semantics for
short/medium tasks, while compute jobs can keep using the file queue.

  POST /api/tasks                      create (kind, target, payload, priority,
                                       timeout_s, max_attempts, dedupe_key,
                                       context_id, reference_task_ids)
  GET  /api/tasks?status=&target=&limit=list
  POST /api/tasks/<id>/claim           worker claims with a lease (atomic)
  POST /api/tasks/<id>/heartbeat       renew lease (lease holder only)
  POST /api/tasks/<id>/complete        done/failed (+result/artifacts) or retry
  POST /api/tasks/<id>/cancel          cancel queued/claimed
  GET  /health                         liveness

Auth: X-Task-Token (or Authorization: Bearer) on every /api call.
State: SQLite (WAL) at $TASKD_DB. One local broker file; no cloud dependency.
Reaper: a background thread requeues tasks whose lease expired.

Status machine: queued -> claimed -> done | failed | cancelled
(failed tasks are retried up to max_attempts, then stay failed.)

Env:
  TASKD_TOKEN      required
  TASKD_DB         default ./taskd/tasks.db
  TASKD_BIND       default 127.0.0.1
  TASKD_PORT       default 8090
  TASKD_ARTIFACTS  default ./artifacts (informational; workers own artifacts)

Run:  python taskd_lite.py
"""
from __future__ import annotations

import hmac
import json
import os
import re
import sqlite3
import sys
import threading
import time
import urllib.parse
import uuid
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
TOKEN = os.environ.get("TASKD_TOKEN", "")
DB = os.environ.get("TASKD_DB", os.path.join(HERE, "taskd", "tasks.db"))
BIND = os.environ.get("TASKD_BIND", "127.0.0.1")
PORT = int(os.environ.get("TASKD_PORT", "8090"))
ARTIFACTS = os.environ.get("TASKD_ARTIFACTS", os.path.join(HERE, "artifacts"))
MAX_BODY = 1024 * 1024
ID_RE = re.compile(r"^(?!\.{1,2}$)[A-Za-z0-9._-]{1,120}$")
NAME_RE = re.compile(r"^(?!\.{1,2}$)[A-Za-z0-9._-]{1,64}$")
STATUSES = ("queued", "claimed", "done", "failed", "cancelled")

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
  id TEXT PRIMARY KEY,
  kind TEXT NOT NULL,
  target TEXT NOT NULL DEFAULT 'any',
  payload TEXT NOT NULL DEFAULT '{}',
  priority INTEGER NOT NULL DEFAULT 5,
  status TEXT NOT NULL DEFAULT 'queued',
  attempts INTEGER NOT NULL DEFAULT 0,
  max_attempts INTEGER NOT NULL DEFAULT 3,
  timeout_s INTEGER NOT NULL DEFAULT 3600,
  dedupe_key TEXT,
  context_id TEXT,
  reference_task_ids TEXT NOT NULL DEFAULT '[]',
  worker TEXT,
  last_worker TEXT,
  lease_until REAL,
  result TEXT,
  artifacts TEXT,
  error TEXT,
  created_at REAL NOT NULL,
  updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tasks_pick ON tasks(status, target, priority DESC, created_at);
CREATE UNIQUE INDEX IF NOT EXISTS idx_tasks_dedupe
  ON tasks(dedupe_key) WHERE dedupe_key IS NOT NULL AND status IN ('queued','claimed');
"""


def now() -> float:
    return time.time()


def new_id() -> str:
    return "%s-%s" % (datetime.now().strftime("%Y%m%d-%H%M%S"), uuid.uuid4().hex[:8])


def log(msg: str) -> None:
    sys.stderr.write("%s %s\n" % (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg))
    sys.stderr.flush()


def connect() -> sqlite3.Connection:
    os.makedirs(os.path.dirname(DB) or ".", exist_ok=True)
    con = sqlite3.connect(DB, timeout=30, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA synchronous=NORMAL")
    return con


def init_db() -> None:
    con = connect()
    con.executescript(SCHEMA)
    con.close()


def row_to_dict(row: sqlite3.Row) -> dict:
    d = dict(row)
    for k in ("payload", "result", "artifacts", "reference_task_ids"):
        v = d.get(k)
        if v:
            try:
                d[k] = json.loads(v)
            except Exception:
                pass
    return d


def requeue_or_fail(con: sqlite3.Connection, task_id: str, error: str, retry: bool,
                    expired_before: float | None = None) -> str:
    row = con.execute("SELECT attempts, max_attempts, status FROM tasks WHERE id=?", (task_id,)).fetchone()
    if not row or row["status"] != "claimed":
        return "missing"
    if retry and int(row["attempts"]) < int(row["max_attempts"]):
        sql = ("UPDATE tasks SET status='queued', last_worker=COALESCE(worker,last_worker),"
               " worker=NULL, lease_until=NULL, error=?, updated_at=? WHERE id=? AND status='claimed'")
        args = [error[:2000], now(), task_id]
        if expired_before is not None:
            sql += " AND lease_until < ?"
            args.append(expired_before)
        cur = con.execute(sql, args)
        return "requeued" if cur.rowcount else "not_expired"
    sql = ("UPDATE tasks SET status='failed', last_worker=COALESCE(worker,last_worker),"
           " worker=NULL, lease_until=NULL, error=?, updated_at=? WHERE id=? AND status='claimed'")
    args = [error[:2000], now(), task_id]
    if expired_before is not None:
        sql += " AND lease_until < ?"
        args.append(expired_before)
    cur = con.execute(sql, args)
    return "failed" if cur.rowcount else "not_expired"


class Handler(BaseHTTPRequestHandler):
    server_version = "taskd-lite/0.2"
    timeout = 30

    def log_message(self, fmt, *args):
        pass

    # ---------- helpers ----------
    def _send(self, code: int, obj) -> None:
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

    def _require(self) -> bool:
        got = self.headers.get("X-Task-Token", "")
        if not got:
            auth = self.headers.get("Authorization", "")
            if auth.lower().startswith("bearer "):
                got = auth[7:].strip()
        if not TOKEN:
            self._send(401, {"error": "unauthorized"})
            return False
        try:
            ok = hmac.compare_digest(got.encode("utf-8", "surrogateescape"),
                                     TOKEN.encode("utf-8", "surrogateescape"))
        except Exception:
            ok = False
        if not ok:
            self._send(401, {"error": "unauthorized"})
            return False
        return True

    def _read_json(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n < 0 or n > MAX_BODY:
            raise ValueError("body too large")
        raw = self.rfile.read(n) if n else b"{}"
        try:
            obj = json.loads(raw.decode("utf-8", "replace") or "{}")
        except Exception:
            raise ValueError("invalid json")
        if not isinstance(obj, dict):
            raise ValueError("body must be an object")
        return obj

    # ---------- GET ----------
    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path.rstrip("/") or "/"
        if path == "/health":
            try:
                con = connect()
                q = con.execute("SELECT COUNT(*) c FROM tasks WHERE status='queued'").fetchone()["c"]
                con.close()
                return self._send(200, {"ok": True, "ts": now(), "queued": q})
            except Exception as e:
                return self._send(500, {"ok": False, "error": str(e)})
        if path == "/":
            return self._send(200, {"service": "taskd-lite", "status": "ok",
                                    "hint": "use /api/tasks with X-Task-Token"})
        if path == "/api/tasks":
            if not self._require():
                return
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            status = (qs.get("status") or [""])[0]
            target = (qs.get("target") or [""])[0]
            try:
                limit = max(1, min(200, int((qs.get("limit") or ["50"])[0])))
            except Exception:
                limit = 50
            sql = "SELECT * FROM tasks WHERE 1=1"
            args = []
            if status in STATUSES:
                sql += " AND status=?"
                args.append(status)
            if target:
                sql += " AND (target=? OR target='any')"
                args.append(target)
                # Prefer exact-target work over broadcast "any" work.
                sql += " ORDER BY CASE WHEN target=? THEN 0 ELSE 1 END, priority DESC, created_at ASC LIMIT ?"
                args.extend([target, limit])
            else:
                sql += " ORDER BY priority DESC, created_at ASC LIMIT ?"
                args.append(limit)
            con = connect()
            rows = [row_to_dict(r) for r in con.execute(sql, args)]
            con.close()
            return self._send(200, {"tasks": rows})
        if path == "/api/stats":
            if not self._require():
                return
            con = connect()
            by_status = {r["status"]: r["c"] for r in con.execute("SELECT status, COUNT(*) c FROM tasks GROUP BY status")}
            by_target = {r["target"]: r["c"] for r in con.execute(
                "SELECT target, COUNT(*) c FROM tasks WHERE status IN ('queued','claimed') GROUP BY target")}
            con.close()
            return self._send(200, {"ok": True, "by_status": by_status, "active_by_target": by_target})
        parts = [p for p in path.split("/") if p]
        if len(parts) == 3 and parts[1] == "tasks" and ID_RE.match(parts[2]):
            if not self._require():
                return
            con = connect()
            row = con.execute("SELECT * FROM tasks WHERE id=?", (parts[2],)).fetchone()
            con.close()
            if not row:
                return self._send(404, {"error": "task_not_found"})
            return self._send(200, {"task": row_to_dict(row)})
        return self._send(404, {"error": "not_found"})

    # ---------- POST ----------
    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path.rstrip("/")
        if not path.startswith("/api/"):
            return self._send(404, {"error": "not_found"})
        if not self._require():
            return
        try:
            body = self._read_json()
            if path == "/api/tasks":
                return self._create_task(body)
            parts = [p for p in path.split("/") if p]
            if len(parts) == 4 and parts[1] == "tasks":
                task_id, action = parts[2], parts[3]
                if action == "claim":
                    return self._claim(task_id, body)
                if action == "heartbeat":
                    return self._heartbeat(task_id, body)
                if action == "complete":
                    return self._complete(task_id, body)
                if action == "cancel":
                    return self._cancel(task_id, body)
        except ValueError as e:
            return self._send(400, {"error": str(e)})
        except Exception as e:
            log("POST %s error: %r" % (path, e))
            return self._send(500, {"error": str(e)})
        return self._send(404, {"error": "not_found"})

    def _create_task(self, body: dict):
        kind = str(body.get("kind") or "").strip()
        target = str(body.get("target") or "any").strip() or "any"
        if not kind:
            return self._send(400, {"error": "kind_required"})
        if not NAME_RE.match(kind):
            return self._send(400, {"error": "invalid_kind"})
        if not NAME_RE.match(target):
            return self._send(400, {"error": "invalid_target"})
        payload = body.get("payload") or {}
        if not isinstance(payload, dict):
            return self._send(400, {"error": "payload_must_be_object"})
        priority = max(0, min(9, int(body.get("priority", 5))))
        timeout_s = max(1, min(604800, int(body.get("timeout_s", 3600))))
        max_attempts = max(1, min(100, int(body.get("max_attempts", 3))))
        dedupe = (str(body.get("dedupe_key")).strip()[:200] or None) if body.get("dedupe_key") else None
        context_id = (str(body.get("context_id") or "").strip()[:200] or None)
        refs = body.get("reference_task_ids") or []
        if not isinstance(refs, list):
            return self._send(400, {"error": "reference_task_ids_must_be_array"})
        refs = [str(x)[:120] for x in refs[:100] if ID_RE.match(str(x))]

        con = connect()
        con.execute("BEGIN IMMEDIATE")
        try:
            if dedupe:
                row = con.execute(
                    "SELECT id FROM tasks WHERE dedupe_key=? AND status IN ('queued','claimed')", (dedupe,)
                ).fetchone()
                if row:
                    con.execute("COMMIT")
                    return self._send(200, {"id": row["id"], "deduped": True})
            tid = new_id()
            con.execute(
                "INSERT INTO tasks(id,kind,target,payload,priority,status,attempts,max_attempts,"
                "timeout_s,dedupe_key,context_id,reference_task_ids,created_at,updated_at)"
                " VALUES(?,?,?,?,?,'queued',0,?,?,?,?,?,?,?)",
                (tid, kind, target, json.dumps(payload, ensure_ascii=False), priority,
                 max_attempts, timeout_s, dedupe, context_id,
                 json.dumps(refs, ensure_ascii=False), now(), now()),
            )
            con.execute("COMMIT")
        except Exception:
            con.execute("ROLLBACK")
            raise
        finally:
            con.close()
        log("created %s kind=%s target=%s" % (tid, kind, target))
        return self._send(201, {"id": tid})

    def _claim(self, task_id: str, body: dict):
        worker = str(body.get("worker") or "unknown")
        worker_target = str(body.get("target") or "")
        lease_s = max(5.0, min(3600.0, float(body.get("lease_s") or 300)))
        con = connect()
        con.execute("BEGIN IMMEDIATE")
        try:
            row = con.execute("SELECT * FROM tasks WHERE id=? AND status='queued'", (task_id,)).fetchone()
            if not row:
                con.execute("COMMIT")
                return self._send(409, {"error": "not_claimable"})
            if worker_target and row["target"] not in (worker_target, "any"):
                con.execute("COMMIT")
                return self._send(409, {"error": "target_mismatch", "task_target": row["target"]})
            con.execute(
                "UPDATE tasks SET status='claimed', worker=?, lease_until=?, attempts=attempts+1, updated_at=? WHERE id=?",
                (worker, now() + lease_s, now(), task_id),
            )
            claimed = con.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            con.execute("COMMIT")
        except Exception:
            con.execute("ROLLBACK")
            raise
        finally:
            con.close()
        log("claimed %s by %s" % (task_id, worker))
        return self._send(200, {"task": row_to_dict(claimed), "lease_s": lease_s})

    def _heartbeat(self, task_id: str, body: dict):
        worker = str(body.get("worker") or "")
        lease_s = max(5.0, min(3600.0, float(body.get("lease_s") or 300)))
        if not worker:
            return self._send(400, {"error": "worker_required"})
        con = connect()
        cur = con.execute(
            "UPDATE tasks SET lease_until=?, updated_at=? WHERE id=? AND worker=? AND status='claimed' AND lease_until>?",
            (now() + lease_s, now(), task_id, worker, now()),
        )
        con.close()
        if cur.rowcount == 0:
            return self._send(409, {"error": "not_lease_holder"})
        return self._send(200, {"ok": True})

    def _complete(self, task_id: str, body: dict):
        worker = str(body.get("worker") or "")
        status = str(body.get("status") or "done")
        if not worker:
            return self._send(400, {"error": "worker_required"})
        if status not in ("done", "failed"):
            return self._send(400, {"error": "bad_status"})
        result = body.get("result")
        artifacts = body.get("artifacts") or []
        if not isinstance(artifacts, list):
            return self._send(400, {"error": "artifacts_must_be_array"})
        error = str(body.get("error") or "")[:2000]
        con = connect()
        con.execute("BEGIN IMMEDIATE")
        try:
            row = con.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            if not row:
                con.execute("COMMIT")
                return self._send(404, {"error": "task_not_found"})
            if row["status"] != "claimed":
                con.execute("COMMIT")
                return self._send(409, {"error": "not_claimed"})
            if row["worker"] != worker:
                con.execute("COMMIT")
                return self._send(409, {"error": "not_lease_holder"})
            if status == "failed" and int(body.get("retry", 1)) == 1:
                outcome = requeue_or_fail(con, task_id, error or "worker_failed", retry=True)
                con.execute("COMMIT")
                return self._send(200, {"ok": True, "outcome": outcome})
            con.execute(
                "UPDATE tasks SET status=?, last_worker=COALESCE(worker,last_worker), worker=NULL,"
                " lease_until=NULL, result=?, artifacts=?, error=?, updated_at=? WHERE id=?",
                (status, json.dumps(result, ensure_ascii=False) if result is not None else None,
                 json.dumps(artifacts, ensure_ascii=False), error or None, now(), task_id),
            )
            con.execute("COMMIT")
        except Exception:
            con.execute("ROLLBACK")
            raise
        finally:
            con.close()
        log("completed %s status=%s" % (task_id, status))
        return self._send(200, {"ok": True, "outcome": status})

    def _cancel(self, task_id: str, body: dict):
        reason = str(body.get("reason") or "cancelled")[:500]
        con = connect()
        cur = con.execute(
            "UPDATE tasks SET status='cancelled', last_worker=COALESCE(worker,last_worker),"
            " error=?, worker=NULL, lease_until=NULL, updated_at=?"
            " WHERE id=? AND status IN ('queued','claimed')",
            (reason, now(), task_id),
        )
        con.close()
        if cur.rowcount == 0:
            return self._send(409, {"error": "not_cancellable"})
        return self._send(200, {"ok": True})


def reaper_loop() -> None:
    while True:
        try:
            con = connect()
            t = now()
            expired = con.execute(
                "SELECT id FROM tasks WHERE status='claimed' AND lease_until IS NOT NULL AND lease_until<?", (t,)
            ).fetchall()
            for row in expired:
                outcome = requeue_or_fail(con, row["id"], "lease_expired", retry=True, expired_before=t)
                log("reaper %s -> %s" % (row["id"], outcome))
            con.close()
        except Exception as e:
            log("reaper error: %r" % (e,))
        time.sleep(15)


def main() -> int:
    if not TOKEN:
        log("FATAL: TASKD_TOKEN is empty; refusing to start without auth")
        return 2
    if not BIND or BIND.strip() in ("0.0.0.0", "::", "*"):
        log("FATAL: refusing to bind an unspecified address; use 127.0.0.1 or a specific tailnet IP")
        return 2
    init_db()
    threading.Thread(target=reaper_loop, daemon=True).start()
    httpd = ThreadingHTTPServer((BIND, PORT), Handler)
    httpd.daemon_threads = True
    log("taskd-lite listening on %s:%d db=%s" % (BIND, PORT, DB))
    httpd.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
