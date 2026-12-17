#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""handlers/shell.py — generic shell-command handler.

Submit with taskd:
  kind=shell, target=<node>, payload={"cmd":"dir", "timeout":120}

Contract:
  - payload comes from the TASK_PAYLOAD env var (JSON), never from argv
  - artifacts go to TASK_ARTIFACTS/
  - exit code 0 = success
  - WARNING: this handler runs arbitrary commands, so anyone who can create
    tasks can execute code on this machine. Treat TASKD_TOKEN as a shell.
"""
import json
import os
import subprocess
import sys
import time

try:  # Windows 控制台默认 GBK：统一 UTF-8
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

payload_file = os.environ.get("TASK_PAYLOAD_FILE", "")
if payload_file and os.path.isfile(payload_file):
    with open(payload_file, "r", encoding="utf-8-sig") as f:
        payload = json.load(f)
else:
    payload = json.loads(os.environ.get("TASK_PAYLOAD") or "{}")
cmd = payload.get("cmd") or ""
timeout = max(1, min(604800, int(payload.get("timeout") or 3600)))
cwd = payload.get("cwd") or os.getcwd()

if not cmd:
    print("payload 缺少 cmd", file=sys.stderr)
    sys.exit(2)

print("[$] %s" % cmd)
t0 = time.time()
proc = subprocess.Popen(cmd, shell=True, cwd=cwd,
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        text=True, encoding="utf-8", errors="replace")
try:
    stdout, stderr = proc.communicate(timeout=timeout)
    rc = proc.returncode
except subprocess.TimeoutExpired:
    print("命令超时（%ss），终止进程树" % timeout, file=sys.stderr)
    try:
        if os.name == "nt":
            proc.kill()
        else:
            import signal
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except Exception:
        proc.kill()
    try:
        stdout, stderr = proc.communicate(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
        stdout, stderr = "", ""
    rc = 124

sys.stdout.write(stdout or "")
sys.stderr.write(stderr or "")
print("\n[exit=%s dur=%.2fs]" % (rc, time.time() - t0))

out_name = payload.get("out")
if out_name:
    d = os.environ.get("TASK_ARTIFACTS", ".")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, os.path.basename(out_name)), "w", encoding="utf-8") as f:
        f.write(stdout or "")

sys.exit(rc)
