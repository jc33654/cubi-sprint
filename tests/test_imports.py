"""Every module imports on its own, first thing in a fresh process: no import cycle that only resolves
when something else happened to be imported first (S5: panel → autopush → tickets → panel did not)."""
import pathlib
import subprocess
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent


class ImportTests(unittest.TestCase):
    def test_every_module_imports_first(self):
        modules = sorted(p.stem for p in ROOT.glob("*.py"))
        self.assertIn("panel", modules)
        for name in modules:
            with self.subTest(module=name):
                run = subprocess.run([sys.executable, "-I", "-c", f"import sys; sys.path.insert(0, {str(ROOT)!r}); import {name}"],
                                     cwd=ROOT, capture_output=True, text=True, timeout=30)
                self.assertEqual(run.returncode, 0, run.stderr[-500:])


if __name__ == "__main__":
    unittest.main()
