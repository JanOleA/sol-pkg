"""installed_db.py add/forget/list, run as commands against a temporary state
directory (SOL_PKG_STATE), so the real /var/lib/sol-pkg is never touched."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))

import installed_db  # noqa: E402
import system_config  # noqa: E402
from tests.test_deps import pkg  # noqa: E402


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

    def test_created_and_modified(self):
        (self.state / "files" / "zsh.list").write_text("/etc/shells\n/usr/bin/zsh\n")
        (self.state / "files" / "zsh.modified").write_text("/etc/shells\n")
        self.write({"zsh": {"version": "5", "installed": {"date": "2026-12-01T10:00:00", "files": "files/zsh.list",
                                                         "file_count": 2, "modified_count": 1}}})
        self.assertEqual(self.run_db("files", "zsh", "--created").stdout, "/usr/bin/zsh\n")
        self.assertEqual(self.run_db("files", "zsh", "--modified").stdout, "/etc/shells\n")
        self.assertEqual(self.run_db("files", "zsh").stdout, "/etc/shells\n/usr/bin/zsh\n")
        self.assertIn("/etc/shells: zsh (modified)", self.run_db("owner", "/etc/shells").stdout)
        self.assertIn("1 of them modified", self.run_db("info", "zsh").stdout)
        self.assertEqual(self.run_db("forget", "zsh", "--force").returncode, 0)
        self.assertFalse((self.state / "files" / "zsh.modified").exists())

    def test_created_unknown_for_older_lists(self):
        (self.state / "files" / "zsh.list").write_text("/usr/bin/zsh\n")
        r = self.run_db("files", "zsh", "--created")
        self.assertEqual(r.returncode, 1)
        self.assertIn("doesn't tell", r.stderr)


class OptionsChanged(unittest.TestCase):
    """list --options-changed: the recorded options against what a build would
    choose today, in a small temporary database."""
    def test_options_changed(self):
        db = {"canberra": pkg(optional=["gtk3"]), "gtk3": pkg(), "old": pkg(optional=["gtk3"]),
              "same": pkg(optional=["gtk3"]), "acct": pkg(), "notify": pkg(required=["acct"]),
              "fetch": pkg()}
        auto = {"description": "d", "needs": ["gtk3"], "off": "--disable-gtk3"}
        for n in ("canberra", "old", "same"):
            db[n]["options"] = {"gtk3": dict(auto)}
        db["acct"]["options"] = {"docbook": {"description": "d", "on": "-x", "default": False}}
        db["notify"]["meta"]["dependency_options"] = {"acct": ["docbook"]}
        db["fetch"]["options"] = {"config": {"description": "d", "default": True}}
        rec = lambda opts, date="2026-01-01": {"version": "1.0", "installed": {"date": date, **(
            {"options": opts} if opts is not None else {})}}
        installed = {"canberra": rec({"gtk3": False}),     # gtk3 installed since: on today
                     "gtk3": rec({}, "2026-02-01"),
                     "old": rec(None),                     # no options recorded: left out
                     "same": rec({"gtk3": True}),          # as today
                     "acct": rec({"docbook": True}),       # off by default, but notify needs it on
                     "notify": rec({}),
                     "fetch": rec({})}                     # config added to the package since
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "cat").mkdir()
            for n, data in db.items():
                (root / "cat" / f"{n}.json").write_text(json.dumps(data))
            index = {n: f"cat/{n}.json" for n in db}
            with mock.patch.object(installed_db, "DB_ROOT", root):
                changed = installed_db.options_changed(installed, index, system_config.SystemConfig())
        self.assertEqual(changed, {"canberra": [("gtk3", False, True, "gtk3 installed")],
                                   "fetch": [("config", None, True, "default")]})


if __name__ == "__main__":
    unittest.main()
