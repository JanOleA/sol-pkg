"""installed_db.py add/forget/list, run as commands against a temporary state
directory (SOL_PKG_STATE), so the real /var/lib/sol-pkg is never touched."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))

import installed_db  # noqa: E402
import settings  # noqa: E402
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
        self.assertEqual(self.read()["zsh"]["installed"]["db"], "install_db")
        self.run_db("add", "not-a-package=1.0")  # not from a database
        self.assertNotIn("db", self.read()["not-a-package"]["installed"])

    def test_add_starts_the_records_of_a_new_system(self):
        (self.state / "installed.json").unlink()
        (self.state / "files").rmdir()
        r = self.run_db("add", "not-a-package=1.0")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Created", r.stdout)
        self.assertEqual(set(self.read()), {"not-a-package"})

    def test_looking_does_not_make_the_records(self):
        (self.state / "installed.json").unlink()
        for command in (["list"], ["info", "zsh"], ["forget", "zsh"], ["unmark", "zsh"]):
            r = self.run_db(*command)
            self.assertEqual(r.returncode, 1)
            self.assertIn("nothing is installed yet", r.stderr)
        self.assertEqual(self.run_db("add", "not-a-package").returncode, 1)  # nothing to record
        self.assertFalse((self.state / "installed.json").exists())

    def test_lost_records_are_not_replaced_by_empty_ones(self):
        """An empty installed.json would hide what is wrong: file lists of packages
        that were installed, a link to nowhere, records in their old place, a
        partition that isn't mounted."""
        path = self.state / "installed.json"
        path.unlink()
        def refused(why: str, state: Path = self.state) -> None:
            with settings.override(state_dir=state), self.assertRaisesRegex(installed_db.NoRecordsError, why):
                installed_db.create_if_missing()
            self.assertFalse((state / "installed.json").exists())
        (self.state / "files" / "zsh.list").write_text("/usr/bin/zsh\n")
        refused("has the file lists of installed packages")
        r = self.run_db("add", "not-a-package=1.0")
        self.assertEqual(r.returncode, 1)
        self.assertIn("has the file lists of installed packages", r.stderr)
        self.assertIn("has the file lists of installed packages", self.run_db("list").stderr)
        (self.state / "files" / "zsh.list").unlink()
        path.symlink_to(self.state / "elsewhere.json")
        refused("is a link to")
        path.unlink()
        refused("mounted", self.state / "mnt" / "lfs" / "sources" / ".sol-pkg-tools")
        old = self.state / "lfs-installer"
        old.mkdir()
        (old / "installed.json").write_text("{}")
        with settings.override(origin={"state_dir": "default"}), mock.patch.object(settings, "OLD_STATE_DIR", old):
            refused("from before sol-pkg had its name")

    def test_created_once(self):
        state = self.state / "new"  # its directory is made too
        with settings.override(state_dir=state), mock.patch("sys.stdout"):
            self.assertTrue(installed_db.create_if_missing())
            self.assertEqual(installed_db.load_db(), {"installed_groups": [], "installed_packages": {}})
            installed_db.record_install("zsh", {"version": "5.9"}, None)
            self.assertFalse(installed_db.create_if_missing())  # left as it is
            self.assertIn("zsh", installed_db.load_db()["installed_packages"])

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

    def test_info_shows_one_of_groups(self):
        # llvm: "one_of": [["texlive", "tl-installer"]], groups of names, not names
        self.write({"llvm": {"version": "22", "dependencies": {
            "required": ["cmake"], "optional": ["texlive", "tl-installer"],
            "one_of": [["texlive", "tl-installer"]]}}})
        r = self.run_db("info", "llvm")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("required:     cmake", r.stdout)
        self.assertIn("one of:       texlive / tl-installer", r.stdout)

    def test_forget_is_all_or_nothing(self):
        self.run_db("add", "a=1")
        r = self.run_db("forget", "a", "missing")
        self.assertEqual(r.returncode, 1)
        self.assertIn("a", self.read())

    def test_forget_one_named_twice(self):
        self.run_db("add", "a=1")
        r = self.run_db("forget", "a", "a")
        self.assertEqual((r.returncode, r.stdout), (0, "Forgot a\n"), r.stderr)

    def test_file_names_of_any_bytes(self):
        """A name that isn't UTF-8, or has a form feed in it, comes back as it was
        (a build stopped at the first such file on the system)."""
        root = self.state / "fs"
        root.mkdir()
        for name in (b"caf\xe9", b"a\x0cb", b"plain"):
            (root / os.fsdecode(name)).touch()
        with settings.override(state_dir=self.state):
            found = installed_db.scan_existing(top=str(root))
            installed_db.write_list("odd", found)
            self.assertEqual(installed_db.read_list(installed_db.list_path("odd")), found)
        env = {**os.environ, "SOL_PKG_STATE": str(self.state)}
        out = subprocess.run([sys.executable, str(ROOT / "lib/installed_db.py"), "files", "odd"],
                             capture_output=True, env=env)
        self.assertIn(b"/caf\xe9\n", out.stdout)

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

    def test_directories_and_sonames(self):
        files = self.state / "files"
        (files / "zsh.list").write_text("/usr/bin/zsh\n/usr/lib/libzsh.so.5\n")
        (files / "zsh.modified").write_text("")
        (files / "zsh.dirs").write_text("/usr/lib/zsh\n/usr/share/zsh\n")
        (files / "zsh.sonames").write_text(json.dumps(
            {"provides": {"/usr/lib/libzsh.so.5": "libzsh.so.5"}, "needs": ["libc.so.6", "libncursesw.so.6"]}))
        self.write({"zsh": {"version": "5", "installed": {
            "date": "2026-12-01T10:00:00", "sol_pkg": "1.0", "db": "install_db", "files": "files/zsh.list",
            "file_count": 2, "modified_count": 0, "dir_count": 2}}})
        self.assertEqual(self.run_db("files", "zsh", "--dirs").stdout, "/usr/lib/zsh\n/usr/share/zsh\n")
        info = self.run_db("info", "zsh").stdout
        self.assertIn("sol-pkg 1.0, from install_db", info)
        self.assertIn("directories:  2 created", info)
        self.assertIn("libraries:    provides 1, needs 2 from other packages", info)
        # add keeps the list from the runner's install, and what goes with it
        self.run_db("add", "zsh")
        self.assertEqual(self.read()["zsh"]["installed"]["dir_count"], 2)
        self.assertEqual(self.run_db("forget", "zsh", "--force").returncode, 0)
        self.assertEqual(sorted(p.name for p in files.iterdir()), [])
        # a list from before directories were recorded
        (files / "zsh.list").write_text("/usr/bin/zsh\n")
        r = self.run_db("files", "zsh", "--dirs")
        self.assertEqual(r.returncode, 1)
        self.assertIn("didn't record the directories", r.stderr)

    def test_created_unknown_for_older_lists(self):
        (self.state / "files" / "zsh.list").write_text("/usr/bin/zsh\n")
        r = self.run_db("files", "zsh", "--created")
        self.assertEqual(r.returncode, 1)
        self.assertIn("doesn't tell", r.stderr)


class Updates(unittest.TestCase):
    """installed.json is changed under a lock, from the read to the write, and only
    written when something changed; the file reaches the disk before it replaces
    the old one."""
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name)
        self.path = self.state / "installed.json"
        self.path.write_text(json.dumps({"installed_groups": [], "installed_packages": {
            "a": {"version": "1", "needs_rebuild": ["x"]}, "b": {"version": "1"}}}))
        self.enterContext(settings.override(state_dir=self.state))

    def read(self) -> dict:
        return json.loads(self.path.read_text())["installed_packages"]

    def test_another_change_waits(self):
        """`sol-pkg unmark` while the runner records an install: it waits for the
        runner's change, then makes its own; neither is lost."""
        env = {**os.environ, "SOL_PKG_STATE": str(self.state)}
        with installed_db.updating() as db:
            db["installed_packages"]["b"]["needs_rebuild"] = ["y"]
            unmark = subprocess.Popen([sys.executable, str(ROOT / "lib" / "installed_db.py"), "unmark", "a"],
                                      env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            self.addCleanup(lambda: unmark.poll() is None and unmark.kill())
            time.sleep(0.5)
            self.assertIsNone(unmark.poll(), "unmark didn't wait for the lock")
        out, err = unmark.communicate(timeout=10)
        self.assertEqual(unmark.returncode, 0, err)
        self.assertEqual(self.read(), {"a": {"version": "1"}, "b": {"version": "1", "needs_rebuild": ["y"]}})

    def test_written_only_when_changed(self):
        before = self.path.stat().st_ino
        with installed_db.updating():
            pass
        self.assertEqual(self.path.stat().st_ino, before)
        with self.assertRaises(RuntimeError), installed_db.updating() as db:
            db["installed_packages"].pop("a")
            raise RuntimeError("stopped halfway")
        self.assertIn("a", self.read())

    def test_nested_is_one_change(self):
        with mock.patch.object(installed_db, "save_db", wraps=installed_db.save_db) as save:
            with installed_db.updating() as db:
                db["installed_packages"]["a"].pop("needs_rebuild")
                installed_db.record_install("c", {"version": "2"}, None)
        self.assertEqual(save.call_count, 1)
        self.assertEqual(self.read(), {"a": {"version": "1"}, "b": {"version": "1"}, "c": {"version": "2"}})

    def test_synced_to_disk(self):
        synced = []
        real = os.fsync
        with mock.patch.object(installed_db.os, "fsync", side_effect=lambda fd: synced.append(fd) or real(fd)):
            installed_db.record_install("c", {"version": "2"}, None)
        self.assertEqual(len(synced), 2)  # the new file, then the directory with the rename
        self.assertEqual(sorted(p.name for p in self.state.iterdir()), ["installed.json", "installed.json.lock"])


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
            with settings.override(db_root=root):
                changed = installed_db.options_changed(installed, index, system_config.SystemConfig())
        self.assertEqual(changed, {"canberra": [("gtk3", False, True, "gtk3 installed")],
                                   "fetch": [("config", None, True, "default")]})


if __name__ == "__main__":
    unittest.main()
