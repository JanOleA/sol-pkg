"""installed_db.py add/forget/list, run as commands against a temporary state
directory (SOL_PKG_STATE), so the real /var/lib/sol-pkg is never touched."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class InstalledDB(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = Path(self.tmp.name)
        (self.state / "files").mkdir()
        self.write({})

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, pkgs: dict) -> None:
        (self.state / "installed.json").write_text(
            json.dumps({"installed_groups": [], "installed_packages": pkgs}))

    def read(self) -> dict:
        return json.loads((self.state / "installed.json").read_text())["installed_packages"]

    def run_db(self, *args: str) -> subprocess.CompletedProcess:
        env = {**os.environ, "SOL_PKG_STATE": str(self.state)}
        return subprocess.run([sys.executable, str(ROOT / "lib" / "installed_db.py"), *args],
                              capture_output=True, text=True, env=env)

    def test_add_needs_version_outside_install_db(self):
        self.assertNotEqual(self.run_db("add", "not-a-package").returncode, 0)
        r = self.run_db("add", "not-a-package=1.0")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.read()["not-a-package"]["version"], "1.0")

    def test_add_takes_meta_from_install_db(self):
        r = self.run_db("add", "zsh")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("dependencies", self.read()["zsh"])

    def test_forget_manual_record(self):
        self.run_db("add", "pyyaml=6.0", "PyYAML=6.0")
        r = self.run_db("forget", "pyyaml")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(set(self.read()), {"PyYAML"})

    def test_forget_unknown_suggests_spelling(self):
        self.run_db("add", "PyYAML=6.0")
        r = self.run_db("forget", "pyyaml")
        self.assertEqual(r.returncode, 1)
        self.assertIn("PyYAML", r.stderr)
        self.assertIn("PyYAML", self.read())

    def test_forget_runner_install_needs_force(self):
        lst = self.state / "files" / "foo.list"
        lst.write_text("/usr/bin/foo\n")
        self.write({"foo": {"version": "1", "dependencies": {"required": []},
                            "installed": {"files": str(lst), "file_count": 1}}})
        r = self.run_db("forget", "foo")
        self.assertEqual(r.returncode, 1)
        self.assertIn("foo", self.read())
        r = self.run_db("forget", "foo", "--force")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("foo", self.read())
        self.assertFalse(lst.exists())

    def test_old_full_list_path_after_a_move(self):
        # recorded as /var/lib/lfs-installer/files/foo.list; the state directory moved since
        lst = self.state / "files" / "foo.list"
        lst.write_text("/usr/bin/foo\n")
        self.write({"foo": {"version": "1", "dependencies": {"required": []},
                            "installed": {"date": "2026-11-01T10:00:00", "files": "/var/lib/lfs-installer/files/foo.list",
                                          "file_count": 1}}})
        r = self.run_db("info", "foo")
        self.assertIn(f"in {lst}", r.stdout)
        r = self.run_db("forget", "foo", "--force")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(lst.exists())

    def test_forget_is_all_or_nothing(self):
        self.run_db("add", "a=1")
        r = self.run_db("forget", "a", "missing")
        self.assertEqual(r.returncode, 1)
        self.assertIn("a", self.read())

    def test_forget_mentions_dependents(self):
        self.write({"lib": {"version": "1", "dependencies": {"required": []}},
                    "app": {"version": "1", "dependencies": {"required": ["lib"]}}})
        r = self.run_db("forget", "lib")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("still required by installed app", r.stdout)

    def test_unmark_drops_the_mark_and_keeps_the_record(self):
        self.write({"gdk-pixbuf": {"version": "2", "needs_rebuild": ["glycin"]},
                    "glycin": {"version": "1"}})
        r = self.run_db("unmark", "gdk-pixbuf")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("after glycin", r.stdout)
        self.assertEqual(self.read()["gdk-pixbuf"], {"version": "2"})
        self.assertEqual(self.run_db("list", "--needs-rebuild").returncode, 1)  # nothing marked

    def test_unmark_without_a_mark(self):
        self.write({"a": {"version": "1"}})
        r = self.run_db("unmark", "a")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("no rebuild mark", r.stdout)

    def test_unmark_is_all_or_nothing(self):
        self.write({"a": {"version": "1", "needs_rebuild": ["b"]}})
        r = self.run_db("unmark", "a", "missing")
        self.assertEqual(r.returncode, 1)
        self.assertEqual(self.read()["a"]["needs_rebuild"], ["b"])


if __name__ == "__main__":
    unittest.main()
