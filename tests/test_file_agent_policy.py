#!/usr/bin/env python3
"""Regression tests for the read-only file agent policy.

Focus: roots are mandatory by default, sensitive names/extensions denied,
symlinks/reparse points rejected, and health is minimal.
Run: python -m unittest discover -s tests -v
"""
import importlib.util
import os
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AGENT = os.path.join(ROOT, "tools", "node", "readonly_file_agent.py")


def load_agent():
    spec = importlib.util.spec_from_file_location("readonly_file_agent", AGENT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class FileAgentPolicyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = self.tmp.name
        self.root = os.path.join(self.base, "root")
        self.outside = os.path.join(self.base, "outside")
        os.makedirs(self.root)
        os.makedirs(self.outside)
        self.mod = load_agent()
        self.mod.ALLOWED_ROOTS = [("root", os.path.realpath(self.root))]
        self.mod.ALLOW_WHOLE_DISK = False
        for name in ("note.md", ".env", "secret.txt", "archive.zip", "id_rsa"):
            with open(os.path.join(self.root, name), "w", encoding="utf-8") as f:
                f.write("x")
        with open(os.path.join(self.outside, "outside.md"), "w", encoding="utf-8") as f:
            f.write("x")

    def tearDown(self):
        self.tmp.cleanup()

    def test_allows_normal_file(self):
        self.assertTrue(self.mod.is_allowed(os.path.join(self.root, "note.md")))

    def test_rejects_outside_root(self):
        self.assertFalse(self.mod.is_allowed(os.path.join(self.outside, "outside.md")))

    def test_rejects_sensitive_names_and_extensions(self):
        for name in (".env", "secret.txt", "archive.zip", "id_rsa"):
            self.assertFalse(self.mod.is_allowed(os.path.join(self.root, name)), name)

    def test_no_roots_means_nothing_allowed(self):
        self.mod.ALLOWED_ROOTS = []
        self.assertFalse(self.mod.is_allowed(os.path.join(self.root, "note.md")))

    def test_symlink_is_rejected(self):
        link = os.path.join(self.root, "link.md")
        try:
            os.symlink(os.path.join(self.outside, "outside.md"), link)
        except (OSError, NotImplementedError):
            self.skipTest("symlink not available")
        self.assertFalse(self.mod.is_allowed(link))


if __name__ == "__main__":
    unittest.main()
