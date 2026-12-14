"""scripts/build.sh and scripts/install.sh together, as a user gets them: the zip build.sh packs from
this working tree (--try), installed into a temporary HOME (SPRINT_LOCAL_ZIP: nothing downloaded).
The broken zips are that zip, unpacked and changed. Nothing outside the temporary HOME is touched
but install.sh's own folder in the per-user temp folder, removed after each test."""
import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.test_app import none_run

REPO = Path(__file__).resolve().parent.parent
FILES = re.search(r"^FILES='(.*?)'$", (REPO / "scripts" / "install.sh").read_text(encoding="utf-8"), re.S | re.M).group(1).split("\n")
WORK = re.compile(r"在 (/\S+/sprint-install\.[A-Za-z0-9]+)（")
REFUSED_WORK = re.compile(r"^這次的暫存檔在 (/\S+/sprint-install\.[A-Za-z0-9]+)（", re.MULTILINE)


def plist(app, key):
    return subprocess.run(["/usr/libexec/PlistBuddy", "-c", f"Print :{key}", str(app / "Contents" / "Info.plist")],
                          capture_output=True, text=True, check=True).stdout.strip()


def zip_folder(folder, zip_path):
    """`folder` (a sprint/ tree) packed as build.sh packs it, with its .sha256."""
    subprocess.run(["/usr/bin/ditto", "-c", "-k", "--norsrc", "--noextattr", "--keepParent", str(folder), str(zip_path)], check=True)
    digest = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    Path(f"{zip_path}.sha256").write_text(f"{digest}  {zip_path.name}\n")


class InstallTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dist = tempfile.TemporaryDirectory()
        built = subprocess.run(["/bin/sh", str(REPO / "scripts" / "build.sh"), "--try", cls.dist.name],
                               capture_output=True, text=True, timeout=60)
        assert built.returncode == 0, built.stderr
        cls.zip = Path(cls.dist.name) / "sprint.zip"

    @classmethod
    def tearDownClass(cls):
        cls.dist.cleanup()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "home"
        self.home.mkdir()
        self.plugin = self.home / "Library/Application Support/cubi/plugins/sprint"
        self.handback = self.home / ".config/cubi-sprint/bin/sprint-handback"
        self.app = self.home / "Applications/Sprint.app"
        self.works = []

    def tearDown(self):
        for work in self.works:
            shutil.rmtree(work)
        self.tmp.cleanup()

    def install(self, zip_path=None):
        env = dict(os.environ, HOME=str(self.home), SPRINT_LOCAL_ZIP=str(zip_path or self.zip))
        p = subprocess.run(["/bin/bash", str(REPO / "scripts" / "install.sh")], env=env, capture_output=True, text=True, timeout=120)
        self.works += WORK.findall(p.stdout)
        # A refusal leaves its folder too and says which (install.sh's EXIT trap): only that one is
        # removed, never another run's (two sessions testing at once share the per-user temp folder).
        if p.returncode != 0:
            said = REFUSED_WORK.findall(p.stderr)
            self.assertEqual(len(said), 1, p.stderr)
            self.works += said
        return p

    def unpacked(self):
        folder = Path(self.tmp.name) / "unpacked"
        subprocess.run(["/usr/bin/ditto", "-x", "-k", str(self.zip), str(folder)], check=True)
        return folder / "sprint"

    def test_the_zip_holds_exactly_the_listed_files(self):
        names = subprocess.run(["/usr/bin/zipinfo", "-1", str(self.zip)], capture_output=True, text=True, check=True).stdout.split("\n")
        self.assertEqual(sorted(n for n in names if n and not n.endswith("/")), sorted(FILES))

    def test_a_fresh_install_puts_the_three_pieces_in_place_and_leaves_the_data_alone(self):
        p = self.install()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stderr, "")
        for name in FILES:
            relative = name.removeprefix("sprint/")
            self.assertEqual((self.plugin / relative).read_bytes(), (REPO / relative).read_bytes(), relative)
        self.assertEqual(self.handback.read_bytes(), (REPO / "bin" / "sprint-handback").read_bytes())
        self.assertEqual(self.handback.stat().st_mode & 0o777, 0o755)
        self.assertEqual(plist(self.app, "CFBundleIdentifier"), "cc.dotdot.cubi-sprint")
        self.assertEqual(plist(self.app, "OSAAppletStayOpen"), "true")
        self.assertEqual(plist(self.app, "CFBundleIconFile"), "applet")
        resources = self.app / "Contents" / "Resources"
        self.assertEqual((resources / "applet.icns").read_bytes(), (REPO / "app" / "Sprint.icns").read_bytes())
        self.assertFalse((resources / "Assets.car").exists())
        info = subprocess.run(["/usr/libexec/PlistBuddy", "-c", "Print :CFBundleIconName", str(self.app / "Contents" / "Info.plist")],
                              capture_output=True, text=True)
        self.assertIn("Does Not Exist", info.stderr)
        subprocess.run(["/usr/bin/codesign", "--verify", "--strict", str(self.app)], check=True)
        self.assertFalse((self.home / "Library/Application Support/cubi/sprint").exists())
        self.assertEqual(len(self.works), 1)

    def test_an_update_replaces_the_plugin_whole_and_keeps_the_old_one_aside(self):
        self.assertEqual(self.install().returncode, 0)
        (self.plugin / "mine.txt").write_text("a file the user put there")
        p = self.install()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("更新 sprint 套件", p.stdout)
        self.assertNotIn("跟這一版不同", p.stdout)
        self.assertFalse((self.plugin / "mine.txt").exists())
        self.assertEqual((Path(self.works[-1]) / "previous" / "mine.txt").read_text(), "a file the user put there")

    def test_a_different_handback_is_moved_aside_and_said(self):
        self.handback.parent.mkdir(parents=True)
        self.handback.write_text("#!/bin/sh\necho edited\n")
        p = self.install()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn(f"{self.handback} 跟這一版不同，換成這一版", p.stdout)
        self.assertEqual((Path(self.works[-1]) / "sprint-handback.previous").read_text(), "#!/bin/sh\necho edited\n")
        self.assertEqual(self.handback.read_bytes(), (REPO / "bin" / "sprint-handback").read_bytes())

    def test_a_sprint_app_not_ours_stops_the_install_before_anything_changes(self):
        (self.app / "Contents").mkdir(parents=True)
        subprocess.run(["/usr/libexec/PlistBuddy", "-c", "Add :CFBundleIdentifier string com.example.other",
                        str(self.app / "Contents" / "Info.plist")], check=True, capture_output=True)
        p = self.install()
        self.assertEqual(p.returncode, 1)
        self.assertIn("不是 sprint 的 app（com.example.other）", p.stderr)
        self.assertFalse(self.plugin.exists())
        self.assertFalse(self.handback.exists())
        self.assertEqual(plist(self.app, "CFBundleIdentifier"), "com.example.other")

    def test_a_running_browser_version_stops_the_install_before_anything_changes(self):
        self.assertEqual(self.install().returncode, 0)
        (self.plugin / "mine.txt").write_text("still here")
        owner = subprocess.Popen(["/bin/sleep", "60"])
        env = dict(os.environ, HOME=str(self.home))   # the default data folder, inside this HOME
        try:
            started = subprocess.run(["/usr/bin/python3", "-I", str(self.plugin / "bin" / "sprint-app"), str(owner.pid)],
                                     env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(started.returncode, 0, started.stderr)
            p = self.install()
        finally:
            owner.kill()   # the server goes with it (tests/test_app.py)
            owner.wait()
            # The server does not end at once and its tick outlives it (tests/test_app.py none_run);
            # both have this plugin's path in their arguments, so wait until nothing matching it runs.
            none_run(re.escape(str(self.plugin)))
        self.assertEqual(p.returncode, 1)
        self.assertIn("瀏覽器版的 sprint 正在跑", p.stderr)
        self.assertEqual((self.plugin / "mine.txt").read_text(), "still here")

    def refused(self, zip_path, why):
        p = self.install(zip_path)
        self.assertEqual(p.returncode, 1)
        self.assertIn(why, p.stderr)
        self.assertFalse(self.plugin.exists())
        self.assertFalse(self.app.exists())

    def test_a_damaged_zip_is_refused(self):
        damaged = Path(self.tmp.name) / "sprint.zip"
        data = self.zip.read_bytes()
        damaged.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))   # one bit off
        shutil.copy(f"{self.zip}.sha256", f"{damaged}.sha256")
        self.refused(damaged, "完整性校驗失敗")

    def test_a_zip_without_its_checksum_is_refused(self):
        alone = Path(self.tmp.name) / "sprint.zip"
        shutil.copy(self.zip, alone)
        self.refused(alone, "找不到")

    def test_a_zip_with_another_file_is_refused(self):
        folder = self.unpacked()
        (folder / "extra.py").write_text("print('not part of sprint')\n")
        zip_folder(folder, Path(self.tmp.name) / "sprint.zip")
        self.refused(Path(self.tmp.name) / "sprint.zip", "zip 的內容不是 sprint 該有的檔案")

    def test_a_zip_with_a_symlink_is_refused(self):
        folder = self.unpacked()
        (folder / "sprint.py").unlink()
        (folder / "sprint.py").symlink_to("/etc/hosts")
        zip_folder(folder, Path(self.tmp.name) / "sprint.zip")
        self.refused(Path(self.tmp.name) / "sprint.zip", "symlink")


if __name__ == "__main__":
    unittest.main()
