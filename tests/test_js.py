# -*- coding: utf-8 -*-
"""Checks for the embedded renderer JS (skipped when Node is not installed)."""
import os
import shutil
import subprocess
import tempfile
import unittest

from vcovhtml.report_js import JS

NODE = shutil.which("node")


@unittest.skipUnless(NODE, "node is not installed")
class TestRendererJs(unittest.TestCase):
    def _source(self):
        fh = tempfile.NamedTemporaryFile("w", suffix=".js", delete=False)
        fh.write(JS)
        fh.close()
        return fh.name

    def _node(self, *args):
        return subprocess.run([NODE] + list(args), capture_output=True, text=True)

    def test_syntax(self):
        path = self._source()
        try:
            proc = self._node("--check", path)
            self.assertEqual(proc.returncode, 0, proc.stderr)
        finally:
            os.unlink(path)

    def test_pure_functions(self):
        path = self._source()
        try:
            here = os.path.dirname(os.path.abspath(__file__))
            proc = self._node(os.path.join(here, "js_harness.js"), path)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("js harness ok", proc.stdout)
        finally:
            os.unlink(path)


if __name__ == "__main__":
    unittest.main()
