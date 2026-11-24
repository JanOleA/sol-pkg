"""runner.py: which steps run, build jobs, placeholders and where a source
archive unpacks. Nothing here builds anything or needs root."""
import io
import sys
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import runner  # noqa: E402


def steps(*cmds: str) -> list[runner.Step]:
    return runner.parse_steps({"installation": list(cmds)})


class StepSelection(unittest.TestCase):
    STEPS = steps("user: ./configure",
                  "user[opt:docs]: make docs",
                  "user[test]: make check",
                  "user[if:glycin]: echo with-glycin",
                  "user[if-not:glycin]: echo without-glycin",
                  "user[test,if:pytest]: pytest",
                  "user[opt-not:wallpaper]: echo no-wallpaper",
                  "root: make install")

    def bodies(self, options=None, **kw) -> list[str]:
        values = {o: (on, "test") for o, on in (options or {}).items()}
        args = {"skip_tests": False, "installed": set(), **kw}
        return [s.body for s in runner.select_steps(self.STEPS, values, **args)]

    def test_defaults(self):
        self.assertEqual(self.bodies(), ["./configure", "make check", "echo without-glycin",
                                         "echo no-wallpaper", "make install"])

    def test_options_and_skip_tests(self):
        got = self.bodies({"docs": True, "wallpaper": True}, skip_tests=True)
        self.assertIn("make docs", got)
        self.assertNotIn("echo no-wallpaper", got)
        self.assertNotIn("make check", got)

    def test_if_tags_follow_installed(self):
        got = self.bodies(installed={"glycin", "pytest"})
        self.assertIn("echo with-glycin", got)
        self.assertNotIn("echo without-glycin", got)
        self.assertIn("pytest", got)  # both tags allow it

    def test_skip_reason_text(self):
        s = steps("user[if:glycin]: x", "user[opt:docs]: y")
        self.assertEqual(runner.skip_reason(s[0], {}, False, set()), "glycin not installed")
        self.assertEqual(runner.skip_reason(s[1], {}, False, set()), "option docs off")

    def test_step_index_kept(self):
        # --resume and the logs refer to the position in "installation"
        selected = runner.select_steps(self.STEPS, {}, False, set())
        self.assertEqual([s.idx for s in selected], [0, 2, 4, 6, 7])


class OptionsInSteps(unittest.TestCase):
    DATA = {"meta": {"version": "4.13.0", "dependencies": {"required": [], "recommended": [], "optional": ["x"]}},
            "download": [{"urls": ["https://e.org/a-{version}.tar.gz"], "sums": {"md5sum": "0"}},
                         {"urls": ["https://e.org/contrib-{version}.tar.gz"], "sums": {"md5sum": "0"},
                          "option": "contrib"}],
            "installation": ["user[opt:contrib]: tar -xf ../contrib-{version}.tar.gz",
                             "user: cmake {opt:contrib} {opt:x} -j{build_jobs} .."],
            "options": {"contrib": {"description": "extra modules",
                                    "on": "-D EXTRA=../contrib-{version}/modules"},
                        "x": {"description": "x", "needs": ["x"], "off": "-D X=OFF"}}}

    def test_switches_filled(self):
        on = {"contrib": (True, ""), "x": (False, "")}
        _, s = runner.filled_steps(self.DATA, on)
        self.assertIn("-D EXTRA=../contrib-4.13.0/modules -D X=OFF", s[1].body)
        _, s = runner.filled_steps(self.DATA, {"contrib": (False, ""), "x": (True, "")})
        self.assertNotIn("EXTRA", s[1].body)
        self.assertNotIn("X=OFF", s[1].body)

    def test_downloads_follow_options(self):
        self.assertEqual(len(runner.needed_downloads(self.DATA, {})), 1)
        self.assertEqual(len(runner.needed_downloads(self.DATA, {"contrib": (True, "")})), 2)


class BuildJobs(unittest.TestCase):
    def test_default_is_nproc_plus_one(self):
        self.assertEqual(runner.build_jobs(None, 4, 16), 5)

    def test_capped_and_at_least_one(self):
        self.assertEqual(runner.build_jobs(64, 4, 16), 5)
        self.assertEqual(runner.build_jobs("{mem_gb} / 8", 16, 4), 1)
        self.assertEqual(runner.build_jobs("{mem_gb} / 2", 16, 16), 8)

    def test_rejects_code(self):
        with self.assertRaises(runner.RunnerError):
            runner.build_jobs("__import__('os')", 4, 16)


class Placeholders(unittest.TestCase):
    def test_fill(self):
        text = "make -j{build_jobs} V={version} ${FOO} {a,b} {unknown}"
        self.assertEqual(runner.fill_placeholders(text, {"build_jobs": 5, "version": "1.2"}),
                         "make -j5 V=1.2 ${FOO} {a,b} {unknown}")


class SourceLayout(unittest.TestCase):
    """One top-level directory: unpack into the sources directory as it is.
    Anything else (kitty's bin/ lib/ share/, docbook-xml's flat zip): unpack into
    <name>-<version>."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.patch = mock.patch.object(runner, "SOURCES_DIR", self.dir / "sources")
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def tarball(self, *names: str) -> Path:
        path = self.dir / "src.tar.gz"
        with tarfile.open(path, "w:gz") as tf:
            for n in names:
                info = tarfile.TarInfo(n)
                if n.endswith("/"):
                    info.type = tarfile.DIRTYPE
                    tf.addfile(info)
                else:
                    info.size = 1
                    tf.addfile(info, io.BytesIO(b"x"))
        return path

    def test_single_top_directory(self):
        t = self.tarball("foo-1.0/", "foo-1.0/configure", "foo-1.0/src/main.c")
        self.assertEqual(runner.source_layout(t, "foo-1.0"),
                         (runner.SOURCES_DIR / "foo-1.0", runner.SOURCES_DIR))

    def test_top_dir_named_differently(self):
        # quickshell's tarball unpacks to quickshell/, not quickshell-0.3.2/
        t = self.tarball("quickshell/CMakeLists.txt")
        self.assertEqual(runner.source_layout(t, "quickshell-0.3.2")[0],
                         runner.SOURCES_DIR / "quickshell")

    def test_flat_tarball(self):
        t = self.tarball("bin/kitty", "lib/kitty/x.so", "share/applications/kitty.desktop")
        self.assertEqual(runner.source_layout(t, "kitty-0.51.0"),
                         (runner.SOURCES_DIR / "kitty-0.51.0", runner.SOURCES_DIR / "kitty-0.51.0"))

    def test_flat_zip(self):
        path = self.dir / "docbook-xml-4.5.zip"
        with zipfile.ZipFile(path, "w") as zf:
            zf.writestr("docbookx.dtd", "x")
            zf.writestr("ent/isoamsa.ent", "x")
        self.assertEqual(runner.source_layout(path, "docbook-xml-4.5")[0],
                         runner.SOURCES_DIR / "docbook-xml-4.5")

    def test_crate_detected_by_content(self):
        # swayr's .crate is a gzipped tarball with another extension
        t = self.tarball("swayr-0.28.3/Cargo.toml")
        crate = t.rename(self.dir / "swayr-0.28.3.crate")
        self.assertEqual(runner.source_layout(crate, "swayr-0.28.3")[0],
                         runner.SOURCES_DIR / "swayr-0.28.3")


class SeveralPackages(unittest.TestCase):
    def test_arguments(self):
        opts = runner.parse_args(["curl", "brotli", "curl", "--yes"])
        self.assertEqual(opts["packages"], ["curl", "brotli"])  # each once
        with self.assertRaises(SystemExit):
            runner.parse_args(["curl", "--yes"])  # nothing to confirm without a plan

    def test_order_follows_their_dependencies(self):
        from tests.test_deps import FakeDB, pkg
        db = {"curl": pkg(optional=["brotli"]), "brotli": pkg(), "app": pkg(required=["curl"], runtime=["curl"]),
              "lib": pkg()}
        with FakeDB(db) as fake, mock.patch.object(runner, "load_index", lambda: __import__("deps").load_index()), \
                mock.patch.object(runner, "DB_ROOT", __import__("deps").DB_ROOT):
            self.assertEqual(runner.order_targets(["curl", "lib", "brotli"]), ["brotli", "curl", "lib"])
            # a runtime dependency doesn't need to be built first
            self.assertEqual(runner.order_targets(["app", "curl"]), ["app", "curl"])


if __name__ == "__main__":
    unittest.main()
