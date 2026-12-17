#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""handlers/agent_prompt.py — run one headless agent turn and return its answer.

Contract (taskd worker):
  kind=agent_prompt, target=<node>
  payload = {
    "command": ["node", "C:/agent/bin.js", "--profile", "headless", "--json"],
    "prompt": "summarize today's changes",
    "session_id": "session-...",            # optional: continue a session
    "cwd": "C:/work",                        # optional
    "timeout": 900,                          # optional seconds
    "env": {"AGENT_HOME": "..."},            # optional extra env
    "out": "answer.md",                      # optional artifact filename
  }

The handler reads newline-delimited JSON events from the agent's stdout and
uses the last `{"type":"final","text":...}` (or accumulated `{"type":"text"}`
chunks). If a requested session id is stale (deleted/compacted/locked), it
retries once with a fresh session, because agent CLIs differ in how they word
that error.

Exit codes: 0 ok, 2 bad payload, 124 timeout, other = child exit code.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

STALE_MARKERS = (
    "does not exist", "cannot be adopted", "was recorded in",
    "is live in this process", "runs under agent preset", "already owned",
)


def kill_tree(proc: subprocess.Popen) -> None:
    try:
        if os.name == "nt":
            # See docs/code-review.md: taskkill /T can block in scheduled tasks.
            proc.kill()
        else:
            import signal
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def run_once(cmd: list, cwd: str, env: dict, prompt: str, timeout: int):
    state = {"final": None, "partial": "", "error": "", "stderr": ""}
    lock = threading.Lock()
    argv = list(cmd) + [prompt]
    try:
        proc = subprocess.Popen(
            argv, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", bufsize=1,
        )
    except FileNotFoundError as e:
        return -2, False, "", {"error": str(e), "stderr": ""}

    def read_out(pipe):
        for line in pipe:
            line = line.strip()
            if not line:
                continue
            try:
                ev = json.loads(line)
            except Exception:
                continue
            typ = ev.get("type")
            if typ == "final":
                with lock:
                    state["final"] = str(ev.get("text") or "")
            elif typ == "text":
                with lock:
                    state["partial"] += str(ev.get("text") or "")
            elif typ == "error":
                with lock:
                    state["error"] = str(ev.get("message") or ev)

    def read_err(pipe):
        for line in pipe:
            with lock:
                state["stderr"] = (state["stderr"] + line)[-8000:]
            sys.stderr.write(line)
            sys.stderr.flush()

    threads = [threading.Thread(target=read_out, args=(proc.stdout,), daemon=True),
               threading.Thread(target=read_err, args=(proc.stderr,), daemon=True)]
    for t in threads:
        t.start()

    timed_out = False
    try:
        rc = proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        print("agent timeout (%ss), killing tree" % timeout, file=sys.stderr, flush=True)
        kill_tree(proc)
        try:
            rc = proc.wait(timeout=10)
        except Exception:
            rc = -9
    for t in threads:
        t.join(timeout=5)
    answer = state["final"] if state["final"] is not None else state["partial"]
    return rc, timed_out, answer, state


def main() -> int:
    payload_file = os.environ.get("TASK_PAYLOAD_FILE", "")
    if payload_file and os.path.isfile(payload_file):
        with open(payload_file, "r", encoding="utf-8-sig") as f:
            payload = json.load(f)
    else:
        payload = json.loads(os.environ.get("TASK_PAYLOAD") or "{}")
    prompt = str(payload.get("prompt") or "").strip()
    if not prompt:
        print("payload.prompt is required", file=sys.stderr)
        return 2

    base_cmd = payload.get("command") or []
    if not base_cmd:
        print('payload.command is required, e.g. ["node","agent.js","--headless","--json"]', file=sys.stderr)
        return 2
    cmd = list(base_cmd)
    cwd = payload.get("cwd") or os.getcwd()
    timeout = max(1, min(604800, int(payload.get("timeout") or 900)))
    env = dict(os.environ)
    env.update({str(k): str(v) for k, v in (payload.get("env") or {}).items()})

    requested_session = str(payload.get("session_id") or "").strip()
    if requested_session and "--session-id" not in cmd:
        cmd = cmd + ["--session-id", requested_session]

    t0 = time.time()
    rc, timed_out, answer, state = run_once(cmd, cwd, env, prompt, timeout)

    if (requested_session and not timed_out and rc != 0 and not answer
            and any(m in (state["stderr"] + state["error"]) for m in STALE_MARKERS)):
        print("session %s unavailable; retrying with a fresh session" % requested_session,
              file=sys.stderr, flush=True)
        rc, timed_out, answer, state = run_once(list(base_cmd), cwd, env, prompt, timeout)

    if answer:
        sys.stdout.write(answer.rstrip("\n") + "\n")
        sys.stdout.flush()

    out_name = payload.get("out")
    if out_name:
        art = os.environ.get("TASK_ARTIFACTS", ".")
        try:
            os.makedirs(art, exist_ok=True)
            with open(os.path.join(art, os.path.basename(out_name)), "w", encoding="utf-8") as f:
                f.write(answer or "")
        except Exception as e:
            print("artifact write failed: %r" % (e,), file=sys.stderr, flush=True)

    print("[exit=%s dur=%.2fs]" % (rc, time.time() - t0), file=sys.stderr, flush=True)
    if timed_out:
        return 124
    return int(rc) if isinstance(rc, int) else 1


if __name__ == "__main__":
    sys.exit(main())
