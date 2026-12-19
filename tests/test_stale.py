"""Stale files: what an upgrade's install leaves of the version before
(runner.stale_report, files/<pkg>.stale), and `sol-pkg stale` (installed_db.py)."""
import io
import json
import os
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))

import installed_db as idb  # noqa: E402
import runner  # noqa: E402
import settings  # noqa: E402
from tests import test_elf  # noqa: E402

LATER = (datetime.now() + timedelta(hours=1)).isoformat(timespec="seconds")  # nothing changed since


class Stale(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "files").mkdir()
        self.fs = self.root / "fs"
        for d in ("usr/bin", "usr/lib", "usr/include", "usr/share/doc", "etc"):
            (self.fs / d).mkdir(parents=True)
        self.enterContext(settings.override(state_dir=self.root, logs_dir=self.root / "logs"))
        self.enterContext(mock.patch.object(idb, "ETC", str(self.fs / "etc") + "/"))
        self.write_db({})

    def write_db(self, pkgs: dict) -> None:
        (self.root / "installed.json").write_text(json.dumps({"installed_groups": [], "installed_packages": pkgs}))

    def touch(self, rel: str) -> str:
        path = self.fs / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(rel)
        return str(path)

    def link(self, rel: str, target: str) -> str:
        path = self.fs / rel
        path.symlink_to(target)
        return str(path)

    def old_install(self, name: str, version: str, files: list[str], modified=(), options=None, date=LATER):
        idb.write_list(name, sorted(files))
        idb.write_modified(name, sorted(modified))
        idb.write_sonames(name, runner.elf.sonames(files))
        self.write_db({name: {"version": version, "installed": {
            "date": date, "options": options or {}, "files": f"files/{name}.list"}}})

    def install(self, name: str, version: str, new: list[str], existing: set[str], start: int, options=None,
                only=None) -> str:
        """finish_install for name-version, which wrote new (created after start)."""
        data = {"meta": {"version": version, "dependencies": {}}, "installation": ["root: make install"]}
        opts = {"values": {o: (v, "") for o, v in (options or {}).items()}, "skip_tests": False,
                "reason": "requested", "only": only}
        real = runner.installed_db.scan_changed_during
        with mock.patch.object(runner.installed_db, "scan_changed_during",
                               lambda w, ex, dirs=None: real(w, ex, top=str(self.fs), dirs=dirs)), \
                mock.patch("sys.stdout", io.StringIO()) as out:
            runner.finish_install(name, data, [[start, None]], opts, [], [], 60, existing, None, None)
        return out.getvalue()

    def test_upgrade(self):
        gawk_old, info = self.touch("usr/bin/gawk-5.4.1"), self.touch("usr/share/info/dir2")
        header = self.touch("usr/include/foo.h")  # CMake: "Up-to-date", not touched
        conf = self.touch("etc/foo.conf")
        lib_old = test_elf.make_elf(self.fs / "usr/lib/libold.so.1.0", "libold.so.1")
        lib_link = self.link("usr/lib/libold.so.1", "libold.so.1.0")
        same_old = test_elf.make_elf(self.fs / "usr/lib/libsame.so.1.0", "libsame.so.1")
        old = [gawk_old, info, header, conf, lib_old, lib_link, same_old]
        self.old_install("foo", "1.0", old, modified=[info])
        idb.write_sonames("other", {"provides": {}, "needs": ["libold.so.1", "libsame.so.1"]})
        (self.root / "logs/foo-2.0").mkdir(parents=True)
        (self.root / "logs/foo-2.0/05-root.log").write_text(f"-- Installing: /x\n-- Up-to-date: {header}\n")
        start = time.time_ns()
        time.sleep(0.05)
        gawk = self.touch("usr/bin/gawk")
        same_new = test_elf.make_elf(self.fs / "usr/lib/libsame.so.1.1", "libsame.so.1")  # the same soname
        out = self.install("foo", "2.0", [gawk, same_new], set(old), start)

        report = idb.read_stale("foo")
        # the old libsame can go: the new version provides libsame.so.1 too
        self.assertEqual(report["files"], sorted([gawk_old, same_old]))
        self.assertEqual(report["held"], {
            conf: "in /etc", lib_old: "libold.so.1 is still needed by other",
            lib_link: f"a link to {lib_old}, which is left alone"})
        self.assertEqual((report["from"], report["to"]), ("1.0", "2.0"))
        self.assertIn("note: 6 files from the previous install were not reinstalled", out)  # not foo.h
        self.assertIn("2 of them look stale: 1.0 created them and 2.0 didn't install them", out)
        self.assertIn("3 are left alone (1: in /etc;", out)
        # they stay in the list until removed
        self.assertIn(gawk_old, idb.read_list(idb.list_path("foo")))

    def test_changed_since_the_install(self):
        a = self.touch("usr/bin/a")
        time.sleep(0.05)
        since = time.time_ns()
        time.sleep(0.05)
        b = self.touch("usr/bin/b")
        gone = str(self.fs / "usr/bin/gone")
        remove, held = idb.sort_stale([a, b, gone], since, "1.0", {}, set(), {})
        self.assertEqual((remove, held), ([a], {b: "changed since 1.0 was installed"}))

    def test_other_options_hold_everything(self):
        doc = self.touch("usr/share/doc/foo-1.0/index.html")
        self.old_install("foo", "1.0", [doc], options={"docs": True})
        start = time.time_ns()
        time.sleep(0.05)
        self.install("foo", "2.0", [], {doc}, start, options={"docs": False})
        self.assertEqual(idb.read_stale("foo")["held"], {doc: "built with other options than 1.0 (docs off)"})
        self.assertEqual(idb.read_stale("foo")["files"], [])

    def test_no_report(self):
        old = self.touch("usr/bin/old")
        # a component's build: the others' files aren't stale, the report stays as it is
        self.old_install("foo", "1.0", [old])
        idb.write_stale("foo", {"kept": "as it is"})
        start = time.time_ns()
        time.sleep(0.05)
        self.install("foo", "1.0", [], {old}, start, only=["bar"])
        self.assertEqual(idb.read_stale("foo"), {"kept": "as it is"})
        # a list that doesn't tell created files from modified ones: no report
        self.old_install("foo", "1.0", [old])
        idb.write_modified("foo", None)
        self.install("foo", "2.0", [], {old}, start)
        self.assertIsNone(idb.read_stale("foo"))

    def test_remove(self):
        doc_dir = self.fs / "usr/share/doc/foo-1.0/html"
        doc_dir.mkdir(parents=True)
        doc = self.touch("usr/share/doc/foo-1.0/html/index.html")
        gawk_old, gawk = self.touch("usr/bin/gawk-5.4.1"), self.touch("usr/bin/gawk")
        lib = test_elf.make_elf(self.fs / "usr/lib/libold.so.1.0", "libold.so.1")
        files = [doc, gawk_old, gawk, lib]
        self.old_install("foo", "2.0", files)
        dirs = [str(doc_dir.parent), str(doc_dir)]
        idb.write_dirs("foo", dirs)
        idb.write_sonames("other", {"provides": {}, "needs": ["libold.so.1"]})
        idb.write_stale("foo", {"from": "1.0", "to": "2.0", "date": LATER, "since": LATER, "held_all": None,
                                "files": [doc, gawk_old], "held": {lib: "libold.so.1 is still needed by other"}})
        with mock.patch("sys.stdout", io.StringIO()) as out:
            self.assertEqual(idb.cmd_stale(["foo"]), 0)
        self.assertIn(f"    {gawk_old}\n", out.getvalue())
        self.assertIn(f"    {lib}  (libold.so.1 is still needed by other)", out.getvalue())

        with mock.patch("sys.stdout", io.StringIO()) as out:
            self.assertEqual(idb.cmd_stale(["foo", "--remove"]), 0)
        self.assertIn("foo: 2 files and 2 directories removed", out.getvalue())
        self.assertFalse(os.path.lexists(gawk_old))
        self.assertFalse(doc_dir.parent.exists())  # foo's directories, left empty
        self.assertTrue((self.fs / "usr/share/doc").is_dir())  # not foo's
        self.assertEqual(idb.read_list(idb.list_path("foo")), sorted([gawk, lib]))
        self.assertEqual(idb.read_dirs("foo"), [])
        rec = json.loads((self.root / "installed.json").read_text())["installed_packages"]["foo"]["installed"]
        self.assertEqual((rec["file_count"], rec["dir_count"]), (2, 0))
        self.assertEqual(idb.read_stale("foo")["files"], [])  # the library stays in the report

        # once nothing needs it, the library can go
        idb.write_sonames("other", {"provides": {}, "needs": []})
        self.assertEqual(idb.stale_now("foo")[1:], ([lib], {}))
        with mock.patch("sys.stdout", io.StringIO()):
            self.assertEqual(idb.cmd_stale(["foo", "--remove"]), 0)
        self.assertFalse(os.path.lexists(lib))
        self.assertIsNone(idb.read_stale("foo"))
        self.assertEqual(idb.read_sonames("foo")["provides"], {})

    def test_summary(self):
        old = self.touch("usr/bin/gawk-5.4.1")
        self.old_install("gawk", "5.4.2", [old])
        with mock.patch("sys.stdout", io.StringIO()) as out:
            self.assertEqual(idb.cmd_stale([]), 1)
        self.assertIn("no stale files", out.getvalue())
        idb.write_stale("gawk", {"from": "5.4.1", "to": "5.4.2", "date": LATER, "since": LATER,
                                 "held_all": None, "files": [old], "held": {}})
        with mock.patch("sys.stdout", io.StringIO()) as out:
            self.assertEqual(idb.cmd_stale([]), 0)
        self.assertRegex(out.getvalue(), r"gawk\s+5\.4\.1 -> 5\.4\.2\s+1\s+0")
        with mock.patch("sys.stderr", io.StringIO()):
            self.assertEqual(idb.cmd_stale(["--remove"]), 2)  # which packages?


if __name__ == "__main__":
    unittest.main()
