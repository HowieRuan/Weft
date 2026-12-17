#!/usr/bin/env python3
"""Regression tests for the fetch mailbox broker.

Focus: id/path confinement, target validation, and sensitive-file denial.
Run: python -m unittest discover -s tests -v
"""
import importlib.util
import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FETCH = os.path.join(ROOT, "tools", "fetch", "fetch_node.py")


def load_fetch():
    spec = importlib.util.spec_from_file_location("fetch_node", FETCH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class FetchSecurityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = self.tmp.name
        self.root = os.path.join(self.base, "root")
        self.fetch = os.path.join(self.base, "fetch")
        os.makedirs(self.root)
        os.makedirs(os.path.join(self.fetch, "requests-v2", "node-a"))
        self.mod = load_fetch()
        self.mod.ROOT = self.fetch
        self.roots = [("root", os.path.realpath(self.root))]
        for name, data in {
            "note.md": "# note",
            "other.txt": "text",
            ".env": "SECRET=1",
            "secret.txt": "secret",
            "archive.zip": "zip",
        }.items():
            with open(os.path.join(self.root, name), "w", encoding="utf-8") as f:
                f.write(data)

    def tearDown(self):
        self.tmp.cleanup()

    def write_request(self, rid, **overrides):
        req = {
            "schema": 2, "id": rid, "target": "node-a", "action": "search",
            "top": 5, "query": {"text": "note", "extensions": ["md"]},
        }
        req.update(overrides)
        path = os.path.join(self.fetch, "requests-v2", "node-a", rid + ".json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(req, f)
        return path

    def test_search_excludes_sensitive_files(self):
        path = self.write_request("fetch-1", action="fetch", top=20)
        self.mod.process(path, "node-a", self.roots)
        out = os.path.join(self.fetch, "results-v2", "node-a", "fetch-1")
        self.assertTrue(os.path.isdir(out))
        files = []
        for dirpath, _dirs, names in os.walk(out):
            for n in names:
                files.append(os.path.relpath(os.path.join(dirpath, n), out))
        self.assertIn(os.path.join("files", "root", "note.md"), files)
        self.assertNotIn(os.path.join("files", "root", ".env"), files)
        self.assertNotIn(os.path.join("files", "root", "secret.txt"), files)
        self.assertNotIn(os.path.join("files", "root", "archive.zip"), files)

    def test_id_traversal_is_rejected(self):
        path = self.write_request("..\\escape", action="fetch")
        with self.assertRaises(ValueError):
            self.mod.process(path, "node-a", self.roots)
        self.assertFalse(os.path.exists(os.path.join(self.base, "escape")))

    def test_id_must_match_filename(self):
        path = self.write_request("fetch-ok")
        with open(path, "r", encoding="utf-8") as f:
            req = json.load(f)
        req["id"] = "different"
        with open(path, "w", encoding="utf-8") as f:
            json.dump(req, f)
        with self.assertRaises(ValueError):
            self.mod.process(path, "node-a", self.roots)

    def test_target_mismatch_is_rejected(self):
        path = self.write_request("fetch-target", target="node-b")
        with self.assertRaises(ValueError):
            self.mod.process(path, "node-a", self.roots)

    def test_bad_action_is_rejected(self):
        path = self.write_request("fetch-action", action="delete")
        with self.assertRaises(ValueError):
            self.mod.process(path, "node-a", self.roots)

    def test_rejected_request_gets_terminal_marker(self):
        path = self.write_request("fetch-rejected", action="delete")
        self.mod.mark_rejected(path, "node-a", "action not allowed")
        out = os.path.join(self.fetch, "results-v2", "node-a", "fetch-rejected")
        with open(os.path.join(out, "status.json"), "r", encoding="utf-8") as f:
            status = json.load(f)
        self.assertEqual(status["state"], "rejected")


if __name__ == "__main__":
    unittest.main()
