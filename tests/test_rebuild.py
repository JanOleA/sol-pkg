"""rebuild.py: every package marked for a rebuild, database by database (lfs_db
first), each with one install --with-deps."""
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))

import rebuild  # noqa: E402
import settings  # noqa: E402


def package(version: str) -> dict:
    return {"download": [], "dl_size": 0, "inst_size": 0, "sbu": 1, "installation": ["user: true"],
            "meta": {"version": version, "dependencies": {"required": [], "recommended": [], "optional": []}}}


class Rebuild(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        dbs = {"lfs_db": {"meson": "1.12.1", "dbus": "1.16.2", "shadow": "4.18"},
               "install_db": {"newt": "0.52.25", "dbus": "1.16.4", "shadow": "4.18", "cython": "3.2.9"}}
        for db, pkgs in dbs.items():
            for name, version in pkgs.items():
                path = self.root / "db" / db / "cat" / f"{name}.json"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(package(version)))
        self.enterContext(settings.override(db_dir=self.root / "db", db_root=self.root / "db/install_db",
                                            state_dir=self.root))
        self.enterContext(mock.patch.object(rebuild, "databases", lambda: ["lfs_db", "install_db"]))
        self.write({
            "meson": ("1.12.1", "lfs_db", ["Python"]),
            "newt": ("0.52.25", None, ["Python"]),      # an old record: no database named
            "cython": ("3.2.9", "install_db", ["Python"]),
            "dbus": ("1.16.2", None, ["glibc"]),         # in both: lfs_db has its version
            "shadow": ("4.18", None, ["linux-pam"]),     # in both, with the same version
            "nano": ("8.7", "lfs_db", ["ncurses"]),      # lfs_db doesn't have it
            "zsh": ("5.9", "install_db", None),          # not marked
        })

    def write(self, pkgs: dict) -> None:
        def entry(version, db, marks):
            e = {"version": version, "installed": {"date": "2026-12-20T10:00:00", **({"db": db} if db else {})}}
            return {**e, **({"needs_rebuild": marks} if marks else {})}
        (self.root / "installed.json").write_text(json.dumps(
            {"installed_groups": [], "installed_packages": {n: entry(*v) for n, v in pkgs.items()}}))

    def test_marked_by_database(self):
        groups, unplaced = rebuild.marked(self.root / "installed.json", ["lfs_db", "install_db"])
        self.assertEqual(groups, {"lfs_db": ["dbus", "meson"], "install_db": ["cython", "newt"]})
        self.assertEqual(set(unplaced), {"shadow", "nano"})
        self.assertIn("lfs_db and install_db have it", unplaced["shadow"])
        self.assertEqual(unplaced["nano"], "lfs_db doesn't have it")

    def run_main(self, argv, results=None) -> tuple[int, list[list[str]], str]:
        """main(argv), each sol-pkg run returning the next of results (0); a run
        rebuilds what it was given (their marks go)."""
        calls, results = [], list(results or [])

        def fake(cmd):
            calls.append(cmd[cmd.index("--db") + 1:])
            status = results.pop(0) if results else 0
            if not status and "install" in cmd:
                data = json.loads((self.root / "installed.json").read_text())
                for n in cmd[cmd.index("--with-deps") + 1:]:
                    data["installed_packages"].get(n, {}).pop("needs_rebuild", None)
                (self.root / "installed.json").write_text(json.dumps(data))
            return mock.Mock(returncode=status)
        with mock.patch.object(rebuild.subprocess, "run", fake), redirect_stdout(io.StringIO()) as out, \
                mock.patch("sys.stderr", io.StringIO()):
            status = rebuild.main(argv)
        return status, calls, out.getvalue()

    def test_lfs_db_first(self):
        status, calls, out = self.run_main(["--yes"])
        self.assertEqual(status, 0)
        self.assertEqual(calls, [["lfs_db", "install", "--with-deps", "dbus", "meson", "--yes"],
                                 ["install_db", "install", "--with-deps", "cython", "newt", "--yes"]])
        self.assertIn("shadow: its record doesn't name its database", out)
        self.assertIn("nano: lfs_db doesn't have it", out)

    def test_a_failure_stops_the_rest(self):
        status, calls, _ = self.run_main([], results=[1])
        self.assertEqual(status, 1)
        self.assertEqual([c[0] for c in calls], ["lfs_db"])

    def test_dry_run(self):
        # the plans, with the options deps takes too (not --yes)
        status, calls, _ = self.run_main(["--dry-run", "--yes", "--skip-tests", "--with", "doxygen",
                                          "--installed", str(self.root / "installed.json")])
        self.assertEqual(status, 0)
        self.assertEqual(calls, [
            ["lfs_db", "deps", "dbus", "meson", "--skip-tests", "--with", "doxygen",
             "--installed", str(self.root / "installed.json")],
            ["install_db", "deps", "cython", "newt", "--skip-tests", "--with", "doxygen",
             "--installed", str(self.root / "installed.json")]])

    def test_installed_only_with_dry_run(self):
        status, calls, _ = self.run_main(["--installed", str(self.root / "installed.json")])
        self.assertEqual((status, calls), (2, []))

    def test_nothing_marked(self):
        self.write({"zsh": ("5.9", "install_db", None)})
        status, calls, out = self.run_main([])
        self.assertEqual((status, calls), (0, []))
        self.assertIn("nothing needs a rebuild", out)


class Databases(unittest.TestCase):
    def test_those_sharing_the_install_records(self):
        # lfs_tools_db keeps its records with the LFS sources (the built-in settings,
        # without the tests' SOL_PKG_STATE, which is every database's)
        with mock.patch.dict("os.environ"):
            del os.environ["SOL_PKG_STATE"]
            with settings.use(settings.load()):
                self.assertEqual(rebuild.databases(), ["lfs_db", "install_db"])


if __name__ == "__main__":
    unittest.main()
