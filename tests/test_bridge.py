"""bridge.js, the real file, run by the jsc that ships with macOS (JavaScriptCore), with the browser
stubbed out by bridge_harness.js: fetch, timers, BroadcastChannel, window.close. No browser, nothing
to install. Each scenario prints one PASS or FAIL line per check; every check must pass, and the
number of them is fixed, so a harness that stops early or skips a check fails too."""
import subprocess
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
JSC = Path("/System/Library/Frameworks/JavaScriptCore.framework/Versions/A/Helpers/jsc")
HARNESS = Path(__file__).resolve().parent / "bridge_harness.js"
SCENARIOS = {
    "blocked-from-start": 1,
    "three-misses": 5,
    "reset": 1,
    "http-error-alive": 3,
    "no-overlap": 2,
    "newer-tab": 3,
    "older-tab": 1,
}


class BridgeTests(unittest.TestCase):
    def test_jsc_is_there(self):
        self.assertTrue(JSC.is_file(), f"找不到 {JSC}：這些測試要用 macOS 內建的 jsc")

    def test_each_scenario_passes_every_check(self):
        for scenario, checks in SCENARIOS.items():
            with self.subTest(scenario=scenario):
                p = subprocess.run([str(JSC), str(HARNESS), "--", str(REPO / "bridge.js"), scenario],
                                   capture_output=True, text=True, timeout=30)
                self.assertEqual(p.returncode, 0, p.stderr)
                lines = [line for line in p.stdout.splitlines() if line.startswith(("PASS ", "FAIL "))]
                self.assertEqual([line for line in lines if line.startswith("FAIL ")], [], p.stdout)
                self.assertEqual(len(lines), checks, p.stdout)
                if scenario == "three-misses":
                    self.assertIn("postMessage after end -> ok=false err=Sprint 已結束，可以關掉這一頁", p.stdout.splitlines())


if __name__ == "__main__":
    unittest.main()
