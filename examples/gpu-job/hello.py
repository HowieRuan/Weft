#!/usr/bin/env python3
"""hello.py — minimal GPU-job example for the file-bus queue.

The job runner invokes:  python hello.py --n 3
It writes a small artifact and exits 0. Copy the pattern for real workloads:
read arguments, do work, write files under the working directory, exit non-zero
on failure. The runner captures stdout/stderr into logs/<id>.log.
"""
import argparse
import json
import os
import platform
import socket
import time


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=3)
    args = ap.parse_args()

    t0 = time.time()
    if args.n <= 0:
        print("--n must be positive", flush=True)
        return 2

    print("host      :", socket.gethostname())
    print("platform  :", platform.platform())
    print("cwd       :", os.getcwd())
    print("n         :", args.n)
    for i in range(args.n):
        print("step", i + 1, "/", args.n, flush=True)
        time.sleep(0.2)

    result = {
        "ok": True,
        "host": socket.gethostname(),
        "n": args.n,
        "seconds": round(time.time() - t0, 3),
    }
    with open("result.json", "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2)
    print("wrote result.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
