"""dev/logcheck.py: configure output read from build logs, providers from file
lists, and the categories it reports. Uses a small temporary database, logs,
file lists and installed.json."""
import io
import json
import sys
from contextlib import redirect_stdout
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "lib"), str(ROOT / "dev")]

import logcheck  # noqa: E402
import settings  # noqa: E402
from tests.test_deps import pkg  # noqa: E402

MESON_LOG = """# step 2 (user): meson setup ..
Source dir: /blfs_sources/app-1.0
Run-time dependency needed found: NO (tried pkgconfig and cmake)
Run-time dependency opt found: NO (tried pkgconfig and cmake)
Dependency other found: NO (tried pkgconfig and cmake)
Dependency early found: NO (tried pkgconfig and cmake)
Run-time dependency hidden found: YES 1.0
Run-time dependency glib found: YES 2.88.3
Dependency lua-5.4 found: NO (tried pkgconfig and cmake)
Dependency lua found: YES 5.4.8
Program nm found: YES (/usr/bin/nm)
Dependency missingfeat found: NO (tried pkgconfig and cmake)
"""

CMAKE_LOG = """# step 9 (user): cmake ..
-- Checking for module 'opt'
--   Package 'opt' not found
-- Could NOT find Needed (missing: NEEDED_LIBRARY)
-- The following OPTIONAL packages have not been found:

 * Other, a library, <https://example.org>

-- Build files have been written to: /blfs_sources/comp-1.0/build
"""


class Parsing(unittest.TestCase):
    def test_scan_log(self):
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "09-user.log"
            log.write_text(CMAKE_LOG)
            tree, found = logcheck.scan_log(log)
        self.assertEqual(tree, "comp-1.0")
        self.assertEqual(found, [("opt", "pkg-config", False), ("Needed", "cmake", False),
                                 ("Other", "cmake summary", False)])

    def test_runtime_packages_left_out(self):
        # plasma-disks: find_package(smartctl) with TYPE RUNTIME; the program is
        # run by name, so a rebuild after installing smartmontools changes nothing
        text = """# step 9 (user): cmake ..
-- Could NOT find smartctl (missing: SMARTCTL_EXECUTABLE)
-- Could NOT find Needed (missing: NEEDED_LIBRARY)
-- The following RUNTIME packages have not been found:

 * smartctl, S.M.A.R.T. disk monitoring tool, <https://www.smartmontools.org>

-- The following OPTIONAL packages have not been found:

 * Other

-- Build files have been written to: /blfs_sources/plasma-disks-6.7.4/build
"""
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "09-user.log"
            log.write_text(text)
            _, found = logcheck.scan_log(log)
        self.assertEqual(found, [("Needed", "cmake", False), ("Other", "cmake summary", False)])

    def test_keys(self):
        self.assertEqual(logcheck.keys("gudev-1.0")[:2], ["gudev-1.0", "gudev"])
        self.assertIn("edit", logcheck.keys("LibEdit"))
        self.assertEqual(logcheck.split_dir("gst10-plugins-good-1.28.1"), ("gst10-plugins-good", "1.28.1"))


class Report(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = self.root = Path(tmp.name)
        db = {"app": pkg(required=["needed", "lua"], optional=["opt"]),
              "needed": pkg(), "opt": pkg(), "other": pkg(), "early": pkg(), "hidden": pkg(),
              "lua": pkg(), "netman": pkg(), "missingfeat": pkg(), "late": pkg(),
              "loop": pkg(),
              # kio requires acts, which big builds too: big counts as a dependency
              "kio": pkg(required=["acts"]), "acts": pkg(), "big": pkg()}
        db["big"]["meta"]["provides"] = ["acts"]
        db["loop"]["components"] = {"url": "https://example.org/{file}", "steps": ["user: cmake .."],
                                    "list": [{"name": "comp", "md5sum": "0" * 32}]}
        db["loop"]["installation"] = ["root: {components}"]
        for base, packages in (("install_db", db), ("lfs_db", {"glibc": pkg()})):
            (root / base / "cat").mkdir(parents=True)
            for name, data in packages.items():
                (root / base / "cat" / f"{name}.json").write_text(json.dumps(data))
        logs = root / "logs"
        (logs / "app-1.0").mkdir(parents=True)
        (logs / "app-1.0" / "02-user.log").write_text(MESON_LOG)
        (logs / "kio-1.0").mkdir()
        (logs / "kio-1.0" / "02-user.log").write_text("Run-time dependency big found: YES 1.0\n")
        (logs / "loop-1.0").mkdir()
        (logs / "app-1.0.prev-1").mkdir()  # an earlier build's logs: not checked
        (logs / "app-1.0.prev-1" / "02-user.log").write_text("Dependency hidden2 found: YES\n")
        (logs / "loop-1.0" / "09-user.log").write_text(CMAKE_LOG)
        files = root / "files"
        files.mkdir()
        lists = {"needed": ["/usr/lib/pkgconfig/needed.pc"], "opt": ["/usr/lib/pkgconfig/opt.pc"],
                 "other": ["/usr/lib/pkgconfig/other.pc"], "early": ["/usr/lib/pkgconfig/early.pc"],
                 "hidden": ["/usr/lib/pkgconfig/hidden.pc"], "lua": ["/usr/lib/pkgconfig/lua.pc"],
                 "glibc": ["/usr/lib/pkgconfig/glib.pc"],
                 "netman": ["/usr/lib/libnm.so"], "big": ["/usr/lib/pkgconfig/big.pc"],  # not binutils' nm program
                 # installed later, while a stopped build of "late" was waiting: not its file
                 "late": ["/usr/lib/pkgconfig/hidden.pc"]}
        for name, paths in lists.items():
            (files / f"{name}.list").write_text("".join(p + "\n" for p in paths))
        dates = {"big": "2026-11-01", "kio": "2026-11-02", "early": "2026-11-01", "hidden": "2026-11-01", "lua": "2026-11-01", "glibc": "2026-10-01",
                 "app": "2026-11-02", "loop": "2026-11-02", "needed": "2026-11-03", "opt": "2026-11-03",
                 "other": "2026-11-03", "netman": "2026-11-03", "late": "2026-11-04"}
        installed = root / "installed.json"
        installed.write_text(json.dumps({"installed_groups": [], "installed_packages": {
            n: {"version": "1.0", "installed": {"date": d}} for n, d in dates.items()}}))
        self.enterContext(settings.override(db_root=root / "install_db"))
        self.report = {k: sorted(set(w for w, _, _ in v)) for k, v in
                       logcheck.check(logs, files, installed).items()}

    def test_categories(self):
        self.assertEqual(self.report, {
            (1, "needed"): ["app"],          # required, installed after app
            (2, "needed"): ["loop/comp"],    # loop declares nothing; by component
            (2, "opt"): ["loop/comp"],
            (2, "other"): ["app", "loop/comp"],  # not a dependency at all
            (3, "opt"): ["app"],             # optional, installed later
            (4, "early"): ["app"],           # installed before, still not found
            (5, "missingfeat"): ["app"],     # in install_db, not installed
            (6, "hidden"): ["app"],          # found, not a dependency
        })
        # not reported: lua (lua-5.4 missing, lua found), glib (base LFS), nm (a program),
        # "late", whose list has hidden.pc only because it was installed later, and big
        # for kio (it provides kio's acts)

    def test_rebuilds_from_this_machines_own_files(self):
        """With no paths given, the machine's own logs, file lists and records
        (settings); --rebuilds lists categories 1-3 by the package to rebuild."""
        root = self.root
        out = io.StringIO()
        with settings.override(logs_dir=root / "logs", state_dir=root), redirect_stdout(out):
            status = logcheck.main(["--rebuilds"])
        self.assertEqual(status, 0)
        lines = out.getvalue().splitlines()
        self.assertEqual(lines[:2], ["app: needed, opt, other", "loop/comp: needed, opt, other"])
        self.assertIn("2 to rebuild", out.getvalue())

    def test_known_non_findings_left_out(self):
        root = self.root
        with mock.patch.dict(logcheck.IGNORE, {("app", "other"): "checked", ("loop/comp", "opt"): "checked"}):
            report = logcheck.check(root / "logs", root / "files", root / "installed.json")
        self.assertEqual(sorted(w for w, _, _ in report[(2, "other")]), ["loop/comp"])  # not app's
        self.assertNotIn((2, "opt"), report)  # by component
        self.assertIn((3, "opt"), report)     # app's opt still

    def test_a_file_in_several_lists(self):
        with tempfile.TemporaryDirectory() as d:
            files = Path(d)
            # an old list of a resumed build also holds what was installed meanwhile
            (files / "appstream-glib.list").write_text("/usr/lib/pkgconfig/libheif.pc\n/usr/lib/pkgconfig/x.pc\n")
            (files / "libheif.list").write_text("/usr/lib/pkgconfig/libheif.pc\n")
            (files / "other.list").write_text("/usr/lib/pkgconfig/x.pc\n/usr/lib/pkgconfig/y.pc\n")
            # recorded as modified: not the one providing it
            (files / "early.list").write_text("/usr/lib/pkgconfig/y.pc\n")
            (files / "early.modified").write_text("/usr/lib/pkgconfig/y.pc\n")
            dates = {"appstream-glib": "2026-11-20", "libheif": "2026-11-24", "other": "2026-11-21",
                     "early": "2026-11-01"}
            prov = logcheck.providers_from_lists(files, dates)
        self.assertEqual(prov["libheif"], {"libheif"})  # named after it, though installed later
        self.assertEqual(prov["x"], {"appstream-glib"})  # no name to go by: the first installed
        self.assertEqual(prov["y"], {"other"})

    def test_documentation_tools_left_out(self):
        with mock.patch.object(logcheck, "DOC_TOOLS", {"opt"}):
            status, out = self._main(["--rebuilds"])
            self.assertEqual(out.splitlines()[:2], ["app: needed, other", "loop/comp: needed, other"])
            self.assertIn("2 hits on documentation tools left out (opt); --docs shows them.", out)
            status, out = self._main(["--rebuilds", "--docs"])
            self.assertEqual(out.splitlines()[0], "app: needed, opt, other")
            self.assertNotIn("left out", out)

    def _main(self, argv):
        root = self.root
        out = io.StringIO()
        with settings.override(logs_dir=root / "logs", state_dir=root), redirect_stdout(out):
            status = logcheck.main(argv)
        return status, out.getvalue()

    def test_only_some_packages(self):
        root = self.root
        report = logcheck.check(root / "logs", root / "files", root / "installed.json", {"loop"})
        self.assertEqual({p for _, p in report}, {"needed", "opt", "other"})


if __name__ == "__main__":
    unittest.main()
