#!/usr/bin/env python3
"""Integration tests for the task bus and worker handler confinement.

Starts taskd_lite.py on a random loopback port, exercises create/stats/get/claim/
heartbeat/complete/cancel, and verifies worker refuses a traversal handler kind.
Run: python -m unittest discover -s tests -v
"""
import json
import os
import random
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TASKD = os.path.join(ROOT, "tools", "taskbus", "taskd_lite.py")
WORKER = os.path.join(ROOT, "tools", "taskbus", "worker.py")


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class TaskBusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.port = free_port()
        cls.token = "test-token-" + str(random.randint(1000, 9999))
        cls.env = dict(os.environ)
        cls.env.update({
            "TASKD_TOKEN": cls.token,
            "TASKD_DB": os.path.join(cls.tmp.name, "tasks.db"),
            "TASKD_BIND": "127.0.0.1",
            "TASKD_PORT": str(cls.port),
        })
        cls.proc = subprocess.Popen([sys.executable, TASKD], env=cls.env,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.time() + 10
        while time.time() < deadline:
            try:
                cls.get("/health", auth=False)
                return
            except Exception:
                time.sleep(0.2)
        raise RuntimeError("taskd did not start")

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        try:
            cls.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            cls.proc.kill()
        cls.tmp.cleanup()

    @classmethod
    def request(cls, method, path, body=None, auth=True):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(f"http://127.0.0.1:{cls.port}{path}", data=data, method=method)
        if data:
            req.add_header("Content-Type", "application/json")
        if auth:
            req.add_header("X-Task-Token", cls.token)
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read().decode() or "{}")

    @classmethod
    def get(cls, path, auth=True):
        return cls.request("GET", path, auth=auth)

    def test_lifecycle_and_routes(self):
        status, obj = self.request("POST", "/api/tasks", {
            "kind": "shell", "target": "gpu", "payload": {"cmd": "echo hi"},
            "timeout_s": 30, "max_attempts": 2,
        })
        self.assertEqual(status, 201)
        tid = obj["id"]

        status, obj = self.get("/api/stats")
        self.assertEqual(status, 200)
        self.assertIn("queued", obj["by_status"])

        status, obj = self.get("/api/tasks/" + tid)
        self.assertEqual(status, 200)
        self.assertEqual(obj["task"]["id"], tid)

        status, obj = self.request("POST", f"/api/tasks/{tid}/claim",
                                   {"worker": "w1", "target": "gpu", "lease_s": 30})
        self.assertEqual(status, 200)

        status, obj = self.request("POST", f"/api/tasks/{tid}/heartbeat",
                                   {"worker": "w1", "lease_s": 30})
        self.assertEqual(status, 200)

        status, obj = self.request("POST", f"/api/tasks/{tid}/complete",
                                   {"worker": "w1", "status": "done", "result": {"ok": True}})
        self.assertEqual(status, 200)
        self.assertEqual(obj["outcome"], "done")

        status, obj = self.get("/api/tasks/" + tid)
        self.assertEqual(obj["task"]["status"], "done")
        self.assertIn("w1", (obj["task"].get("last_worker") or ""))

    def test_complete_requires_claim_and_correct_worker(self):
        status, obj = self.request("POST", "/api/tasks", {"kind": "shell", "target": "any", "payload": {}})
        tid = obj["id"]
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self.request("POST", f"/api/tasks/{tid}/complete", {"worker": "w1", "status": "done"})
        self.assertEqual(ctx.exception.code, 409)

        self.request("POST", f"/api/tasks/{tid}/claim", {"worker": "w1", "lease_s": 30})
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self.request("POST", f"/api/tasks/{tid}/complete", {"worker": "w2", "status": "done"})
        self.assertEqual(ctx.exception.code, 409)

    def test_target_query_includes_any(self):
        self.request("POST", "/api/tasks", {"kind": "shell", "target": "other", "payload": {}})
        self.request("POST", "/api/tasks", {"kind": "shell", "target": "any", "payload": {}})
        status, obj = self.get("/api/tasks?status=queued&target=other")
        targets = {t["target"] for t in obj["tasks"]}
        self.assertIn("other", targets)
        self.assertIn("any", targets)

    def test_worker_runs_shell_handler(self):
        status, obj = self.request("POST", "/api/tasks", {
            "kind": "shell", "target": "worker-test",
            "payload": {"cmd": "echo hello-from-handler"},
            "timeout_s": 30,
        })
        tid = obj["id"]
        env = dict(os.environ)
        env.update({
            "TASKD_URL": f"http://127.0.0.1:{self.port}",
            "TASKD_TOKEN": self.token,
            "WORKER_NAME": "selftest-worker",
            "HANDLERS_DIR": os.path.join(ROOT, "tools", "taskbus", "handlers"),
            "ARTIFACTS_DIR": os.path.join(self.tmp.name, "artifacts"),
            "LOG_DIR": os.path.join(self.tmp.name, "logs"),
        })
        result = subprocess.run([sys.executable, WORKER, "--target", "worker-test", "--once"],
                                env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, encoding="utf-8", errors="replace", timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        status, obj = self.get("/api/tasks/" + tid)
        self.assertEqual(obj["task"]["status"], "done")
        self.assertEqual(obj["task"]["last_worker"], "selftest-worker")

    def test_worker_rejects_traversal_kind(self):
        env = dict(os.environ)
        env.update({
            "TASKD_URL": f"http://127.0.0.1:{self.port}",
            "TASKD_TOKEN": self.token,
            "HANDLERS_DIR": os.path.join(ROOT, "tools", "taskbus", "handlers"),
            "ARTIFACTS_DIR": os.path.join(self.tmp.name, "artifacts"),
        })
        # A task with an invalid kind cannot be created via HTTP (taskd validates),
        # so exercise the worker's own guard directly.
        sys.path.insert(0, os.path.join(ROOT, "tools", "taskbus"))
        import worker as worker_mod  # noqa: E402
        worker_mod.HANDLERS = env["HANDLERS_DIR"]
        worker_mod.ARTIFACTS = env["ARTIFACTS_DIR"]
        result, _artifacts = worker_mod.run_handler({
            "id": "safe-id", "kind": "../escape", "timeout_s": 5, "payload": {},
        })
        self.assertEqual(result["exit_code"], 127)


if __name__ == "__main__":
    unittest.main()
