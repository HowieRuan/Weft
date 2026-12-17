#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""taskctl.py — taskd 命令行客户端（纯标准库，跨平台）

环境变量：
  TASKD_URL   例：https://hub.example.invalid  或 http://127.0.0.1:8090
  TASKD_TOKEN 与中枢本地密钥存储中的值一致

用法：
  taskctl.py stats
  taskctl.py list [--status queued] [--target gpu] [--limit 20]
  taskctl.py submit --kind shell --target gpu --payload-json '{"cmd":"nvidia-smi"}'
  taskctl.py submit --kind report.daily --target hub --payload-file payload.json
  taskctl.py get <id>
  taskctl.py wait <id> [--timeout 600]
  taskctl.py cancel <id> [--reason "手动取消"]

退出码：0 成功；1 参数/网络错误；2 任务失败；3 超时
"""
import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

try:  # Windows 控制台默认 GBK：统一 UTF-8
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

URL = os.environ.get("TASKD_URL", "http://127.0.0.1:8090").rstrip("/")
TOKEN = os.environ.get("TASKD_TOKEN", "")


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
            obj = json.loads(raw)
        except Exception:
            obj = {"raw": raw}
        return e.code, obj
    except urllib.error.URLError as e:
        print("网络错误：%s（URL=%s）" % (e, URL), file=sys.stderr)
        sys.exit(1)


def must_ok(status, obj, what):
    if status >= 400:
        print("失败(%s)：%s %s" % (status, what, json.dumps(obj, ensure_ascii=False)), file=sys.stderr)
        sys.exit(1)
    return obj


def cmd_stats(args):
    obj = must_ok(*api("GET", "/api/stats"), "stats")
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def cmd_list(args):
    q = {}
    if args.status:
        q["status"] = args.status
    if args.target:
        q["target"] = args.target
    q["limit"] = str(args.limit)
    status, obj = api("GET", "/api/tasks?" + urllib.parse.urlencode(q))
    must_ok(status, obj, "list")
    tasks = obj.get("tasks", [])
    if args.json:
        print(json.dumps(tasks, ensure_ascii=False, indent=2))
        return
    print("%-22s %-10s %-8s %-10s %-6s %s" % ("ID", "KIND", "STATUS", "TARGET", "TRY", "CREATED"))
    for t in tasks:
        print("%-22s %-10s %-8s %-10s %-6s %s" % (
            t["id"], t["kind"], t["status"], t["target"], t["attempts"],
            time.strftime("%m-%d %H:%M", time.localtime(t["created_at"] or 0))))


def load_payload(args):
    if args.payload_file:
        # utf-8-sig：兼容 Windows 记事本/PowerShell 写出的带 BOM 的 JSON
        with open(args.payload_file, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    if args.payload_json:
        try:
            return json.loads(args.payload_json)
        except json.JSONDecodeError as e:
            print("payload JSON 解析失败：%s\n"
                  "提示：Windows PowerShell 会吃掉双引号，建议改用 --payload-file，"
                  "或写成 '{\\\"cmd\\\":\\\"...\\\"}'。" % e, file=sys.stderr)
            sys.exit(1)
    return {}


def cmd_submit(args):
    payload = load_payload(args)
    body = {"kind": args.kind, "target": args.target, "payload": payload,
            "priority": args.priority, "timeout_s": args.timeout_s,
            "max_attempts": args.max_attempts}
    if args.dedupe_key:
        body["dedupe_key"] = args.dedupe_key
    status, obj = api("POST", "/api/tasks", body)
    must_ok(status, obj, "submit")
    print(obj.get("id", ""))
    if obj.get("deduped"):
        print("(已存在同类任务，返回原 ID)", file=sys.stderr)


def cmd_get(args):
    status, obj = api("GET", "/api/tasks/" + args.id)
    must_ok(status, obj, "get")
    print(json.dumps(obj.get("task", obj), ensure_ascii=False, indent=2))


def cmd_wait(args):
    deadline = time.time() + args.timeout
    last = None
    while time.time() < deadline:
        status, obj = api("GET", "/api/tasks/" + args.id)
        must_ok(status, obj, "wait")
        task = obj.get("task", {})
        st = task.get("status")
        if st != last:
            print("状态：%s" % st, file=sys.stderr)
            last = st
        if st in ("done", "failed", "cancelled"):
            print(json.dumps(task, ensure_ascii=False, indent=2))
            return 0 if st == "done" else 2
        time.sleep(args.interval)
    print("超时（%ss）" % args.timeout, file=sys.stderr)
    return 3


def cmd_cancel(args):
    status, obj = api("POST", "/api/tasks/%s/cancel" % args.id, {"reason": args.reason})
    must_ok(status, obj, "cancel")
    print("已取消", file=sys.stderr)


def main():
    p = argparse.ArgumentParser(description="taskd 客户端")
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("stats"); sp.set_defaults(func=cmd_stats)

    sp = sub.add_parser("list")
    sp.add_argument("--status"); sp.add_argument("--target")
    sp.add_argument("--limit", type=int, default=30); sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_list)

    sp = sub.add_parser("submit")
    sp.add_argument("--kind", required=True)
    sp.add_argument("--target", default="hub")
    g = sp.add_mutually_exclusive_group()
    g.add_argument("--payload-json"); g.add_argument("--payload-file")
    sp.add_argument("--priority", type=int, default=5)
    sp.add_argument("--timeout-s", type=int, default=3600)
    sp.add_argument("--max-attempts", type=int, default=3)
    sp.add_argument("--dedupe-key")
    sp.set_defaults(func=cmd_submit)

    sp = sub.add_parser("get"); sp.add_argument("id"); sp.set_defaults(func=cmd_get)

    sp = sub.add_parser("wait")
    sp.add_argument("id"); sp.add_argument("--timeout", type=int, default=600)
    sp.add_argument("--interval", type=float, default=3)
    sp.set_defaults(func=cmd_wait)

    sp = sub.add_parser("cancel")
    sp.add_argument("id"); sp.add_argument("--reason", default="手动取消")
    sp.set_defaults(func=cmd_cancel)

    args = p.parse_args()
    if not TOKEN:
        print("缺少 TASKD_TOKEN 环境变量", file=sys.stderr)
        return 1
    return args.func(args) or 0


if __name__ == "__main__":
    sys.exit(main())
