#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""worker.py — task bus executor (cross-platform, stdlib only).

What it does:
  1. polls taskd for queued tasks whose target matches this worker
  2. runs handlers/<kind>.py as a subprocess (with a timeout)
  3. renews the lease while the handler runs
  4. collects artifacts and reports the result back to taskd

Env:
  TASKD_URL       required, e.g. https://hub.example.invalid or http://127.0.0.1:8090
  TASKD_TOKEN     required (taskd currently has one shared token; per-node tokens need code changes)
  WORKER_NAME     unique worker name (default: hostname)
  ARTIFACTS_DIR   artifact root (default: <script_dir>/artifacts)
  LOG_DIR         log root (default: <script_dir>/logs)
  HANDLERS_DIR    handler directory (default: <script_dir>/handlers)

Usage:
  python worker.py --target gpu
  python worker.py --target gpu --once
"""
import argparse
import json
import os
import platform
import re
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

try:  # Windows 控制台默认 GBK：统一 UTF-8
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
URL = os.environ.get("TASKD_URL", "http://127.0.0.1:8090").rstrip("/")
NTFY_TOPIC = os.environ.get("NTFY_TOPIC", "").strip()
TOKEN = os.environ.get("TASKD_TOKEN", "")
ARTIFACTS = os.environ.get("ARTIFACTS_DIR", os.path.join(HERE, "artifacts"))
LOGDIR = os.environ.get("LOG_DIR", os.path.join(HERE, "logs"))
HANDLERS = os.environ.get("HANDLERS_DIR", os.path.join(HERE, "handlers"))
NAME = os.environ.get("WORKER_NAME", platform.node() or "worker")

STOP = threading.Event()


def log(msg):
    line = "[worker:%s] %s %s" % (NAME, time.strftime("%Y-%m-%d %H:%M:%S"), msg)
    sys.stderr.write(line + "\n")
    sys.stderr.flush()
    try:
        os.makedirs(LOGDIR, exist_ok=True)
        with open(os.path.join(LOGDIR, "worker-%s.log" % NAME), "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def api(method, path, body=None, timeout=20):
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(URL + path, data=data, method=method)
    req.add_header("X-Task-Token", TOKEN)
    if data:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode("utf-8")
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, {"raw": raw}
    except urllib.error.URLError as e:
        return 0, {"error": str(e)}


class Heartbeat(threading.Thread):
    def __init__(self, task_id, lease_s):
        super().__init__(daemon=True)
        self.task_id = task_id
        self.lease_s = lease_s
        self._stop = threading.Event()

    def run(self):
        interval = max(5.0, self.lease_s / 3.0)
        while not self._stop.wait(interval):
            code, obj = api("POST", "/api/tasks/%s/heartbeat" % self.task_id,
                            {"worker": NAME, "lease_s": self.lease_s})
            if code != 200:
                log("心跳失败 %s: %s" % (code, obj))

    def stop(self):
        self._stop.set()


def find_task(target):
    # Ask the server for this target (it includes "any" tasks and orders by priority),
    # instead of fetching a global page that other targets can starve.
    code, obj = api("GET", "/api/tasks?status=queued&limit=200&target=" + urllib.parse.quote(target))
    if code != 200:
        log("取任务列表失败 %s: %s" % (code, obj))
        return None
    for t in obj.get("tasks", []):
        if t.get("target") in (target, "any"):
            return t
    return None


def claim(task_id, lease_s):
    code, obj = api("POST", "/api/tasks/%s/claim" % task_id,
                    {"worker": NAME, "target": TARGET, "lease_s": lease_s})
    if code == 200:
        return obj.get("task")
    return None


def list_artifacts(task_dir):
    out = []
    if not os.path.isdir(task_dir):
        return out
    for root, _dirs, files in os.walk(task_dir):
        for fn in files:
            p = os.path.join(root, fn)
            rel = os.path.relpath(p, task_dir)
            try:
                out.append({"path": rel, "size": os.path.getsize(p)})
            except OSError:
                pass
    return out[:200]


def run_handler(task):
    kind = task.get("kind") or ""
    task_id = str(task.get("id") or "")
    if not re.match(r"^(?!\.{1,2}$)[A-Za-z0-9._-]{1,120}$", task_id) or task_id != task_id.rstrip(". "):
        return {"exit_code": 127, "error": "invalid task id",
                "stdout_tail": "", "stderr_tail": "", "duration_s": 0}, []
    if not re.match(r"^(?!\.{1,2}$)[A-Za-z0-9._-]{1,64}$", kind):
        return {"exit_code": 127, "error": "invalid handler kind",
                "stdout_tail": "", "stderr_tail": "", "duration_s": 0}, []
    timeout_s = max(1, min(604800, int(task.get("timeout_s") or 3600)))
    task_dir = os.path.join(ARTIFACTS, task_id)
    os.makedirs(task_dir, exist_ok=True)
    handlers_root = os.path.realpath(HANDLERS)
    handler = os.path.realpath(os.path.join(handlers_root, kind + ".py"))
    if os.path.commonpath([handlers_root, handler]) != handlers_root or not handler.startswith(handlers_root + os.sep):
        return {"exit_code": 127, "error": "handler path escapes handlers directory",
                "stdout_tail": "", "stderr_tail": "", "duration_s": 0}, []
    if not os.path.isfile(handler):
        return {"exit_code": 127, "error": "handler not found: %s" % handler,
                "stdout_tail": "", "stderr_tail": "", "duration_s": 0}, []

    payload = task.get("payload") or {}
    payload_json = json.dumps(payload, ensure_ascii=False)
    payload_path = os.path.join(task_dir, "_payload.json")
    with open(payload_path, "w", encoding="utf-8") as f:
        f.write(payload_json)

    # Minimal environment: do not hand unrelated parent secrets to handlers.
    env = {}
    for key in ("PATH", "PATHEXT", "SystemRoot", "windir", "COMSPEC", "TEMP", "TMP",
                "USERPROFILE", "HOME", "LANG", "LC_ALL"):
        if key in os.environ:
            env[key] = os.environ[key]
    env.update({
        "TASK_ID": task_id,
        "TASK_KIND": kind,
        "TASK_PAYLOAD_FILE": payload_path,
        "TASK_ARTIFACTS": task_dir,
        "TASKD_URL": URL,
        "PYTHONIOENCODING": "utf-8",
        "PYTHONUTF8": "1",
    })
    if len(payload_json) <= 8192:
        env["TASK_PAYLOAD"] = payload_json  # backward-compatible small payloads
    for k, v in (payload.get("env") or {}).items():
        if re.match(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$", str(k)):
            env[str(k)] = str(v)
    cmd = [sys.executable, handler]
    t0 = time.time()
    popen_kw = dict(cwd=HANDLERS, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    text=True, encoding="utf-8", errors="replace")
    if os.name == "posix":
        popen_kw["start_new_session"] = True
    proc = subprocess.Popen(cmd, **popen_kw)
    try:
        out, err = proc.communicate(timeout=timeout_s)
        rc = proc.returncode
    except subprocess.TimeoutExpired:
        log("任务 %s 超时（%ss），终止" % (task["id"], timeout_s))
        try:
            if os.name == "posix":
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            else:
                # taskkill /T can block in scheduled-task contexts; kill the direct
                # child and document the surviving-grandchild limitation.
                proc.kill()
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        try:
            out, err = proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            try:
                proc.kill()
            except Exception:
                pass
            out, err = "", ""
        rc = -9
    dur = round(time.time() - t0, 2)
    result = {
        "exit_code": rc,
        "duration_s": dur,
        "stdout_tail": (out or "")[-4000:],
        "stderr_tail": (err or "")[-4000:],
    }
    # 把输出也落盘一份
    try:
        with open(os.path.join(task_dir, "_stdout.log"), "w", encoding="utf-8", errors="replace") as f:
            f.write(out or "")
        with open(os.path.join(task_dir, "_stderr.log"), "w", encoding="utf-8", errors="replace") as f:
            f.write(err or "")
    except Exception:
        pass
    return result, list_artifacts(task_dir)


def notify(message, title="taskd"):
    if not NTFY_TOPIC or NTFY_TOPIC == "REPLACE_ME":
        return
    try:
        req = urllib.request.Request(
            "https://ntfy.sh/" + urllib.parse.quote(NTFY_TOPIC),
            data=message.encode("utf-8"),
            headers={"Title": title, "Tags": "robot"},
            method="POST",
        )
        urllib.request.urlopen(req, timeout=10).read()
    except Exception as e:
        log("ntfy 发送失败：%r" % (e,))


def handle(task, lease_s):
    task_id, kind = task["id"], task.get("kind")
    log("领取任务 %s kind=%s target=%s" % (task_id, kind, task.get("target")))
    hb = Heartbeat(task_id, lease_s)
    hb.start()
    try:
        result, artifacts = run_handler(task)
    except Exception as e:
        result = {"exit_code": 127, "error": "handler crashed: %r" % (e,),
                  "stdout_tail": "", "stderr_tail": "", "duration_s": 0}
        artifacts = []
    finally:
        hb.stop()
    ok = result.get("exit_code") == 0
    status = "done" if ok else "failed"
    body = {"worker": NAME, "status": status, "exit_code": result.get("exit_code"),
            "result": result, "artifacts": artifacts,
            "error": "" if ok else (result.get("stderr_tail") or result.get("error") or "")[:2000],
            "retry": 1 if not NO_RETRY else 0}
    code, obj = api("POST", "/api/tasks/%s/complete" % task_id, body)
    log("任务 %s 结束：%s（exit=%s, %ss, 产物 %d）-> %s %s" % (
        task_id, status, result.get("exit_code"), result.get("duration_s"),
        len(artifacts), code, json.dumps(obj, ensure_ascii=False)[:200]))
    wants_push = bool((task.get("payload") or {}).get("notify"))
    if not ok or wants_push or float(result.get("duration_s") or 0) >= 30:
        notify("%s %s: %s" % (status, kind, task_id),
               title=("taskd %s" % status))


def loop(poll_s, lease_s, once):
    while not STOP.is_set():
        task = find_task(TARGET)
        if not task:
            if once:
                log("没有任务，退出（--once）")
                return
            STOP.wait(poll_s)
            continue
        claimed = claim(task["id"], lease_s)
        if not claimed:
            STOP.wait(1.0)
            continue
        handle(claimed, lease_s)
        if once:
            return


def main():
    global TARGET, NO_RETRY
    ap = argparse.ArgumentParser(description="taskd worker")
    ap.add_argument("--target", required=True, help="hub / gpu / pi / lab")
    ap.add_argument("--once", action="store_true", help="只处理一个任务就退出（测试用）")
    ap.add_argument("--poll", type=float, default=5.0)
    ap.add_argument("--lease", type=float, default=300.0)
    ap.add_argument("--no-retry", action="store_true", help="失败不重试（默认重试）")
    args = ap.parse_args()
    TARGET = args.target
    NO_RETRY = args.no_retry
    if not TOKEN:
        log("缺少 TASKD_TOKEN")
        return 1
    if not os.path.isdir(HANDLERS):
        log("handler 目录不存在：%s" % HANDLERS)
    log("启动：url=%s target=%s handlers=%s artifacts=%s" % (URL, TARGET, HANDLERS, ARTIFACTS))

    def _stop(signum, frame):
        log("收到信号 %s，准备退出" % signum)
        STOP.set()

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    loop(args.poll, args.lease, args.once)
    return 0


if __name__ == "__main__":
    sys.exit(main())
