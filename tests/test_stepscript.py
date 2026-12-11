"""stepscript.py and `sol-pkg steps PKG --script`: a package's steps as a script
to run by hand, which stops at the first failure as the runner does."""
import getpass
import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "lib")]

import runner  # noqa: E402
import settings  # noqa: E402
import stepscript as ss  # noqa: E402
import system_config  # noqa: E402
from tests.test_deps import FakeDB  # noqa: E402

ME = getpass.getuser()


def package(steps: list[ss.ScriptStep], sources: str, **kw) -> ss.ScriptPackage:
    return ss.ScriptPackage(full="demo-1.0", db="test_db", user=kw.pop("user", ME), sources=sources,
                            src_dir="demo-1.0", unpack=['mkdir -v "$PACKAGE"'], steps=steps, **kw)


class Render(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.out = self.dir / "out.txt"

    def tearDown(self):
        self.tmp.cleanup()

    def run_script(self, pkg: ss.ScriptPackage) -> subprocess.CompletedProcess:
        script = self.dir / "s.sh"
        script.write_text(ss.render(pkg))
        self.assertEqual(subprocess.run(["bash", "-n", str(script)]).returncode, 0, script.read_text())
        return subprocess.run(["bash", str(script)], capture_output=True, text=True, cwd=self.dir,
                              env={**os.environ, "JOBS": "3"})

    def test_steps_carry_cd_and_variables(self):
        steps = [ss.ScriptStep(0, "user", [], "mkdir build\ncd build"),
                 ss.ScriptStep(1, "user", [], "V=from-step-1"),
                 ss.ScriptStep(2, "user", [], f'echo "$V $(basename $PWD) -j$JOBS" > {self.out}')]
        res = self.run_script(package(steps, str(self.dir)))
        self.assertEqual(self.out.read_text(), "from-step-1 build -j3\n")
        self.assertIn("demo-1.0 OK", res.stdout)
        self.assertIn("sources removed", res.stdout)
        self.assertFalse((self.dir / "demo-1.0").exists())

    def test_a_failure_stops_the_build_and_keeps_the_tree(self):
        steps = [ss.ScriptStep(0, "user", [], f"echo one >> {self.out}\nfalse\necho not-this >> {self.out}"),
                 ss.ScriptStep(1, "user", [], f"echo two >> {self.out}")]
        res = self.run_script(package(steps, str(self.dir)))
        self.assertEqual(self.out.read_text(), "one\n")
        self.assertNotIn("OK", res.stdout)
        self.assertTrue((self.dir / "demo-1.0").is_dir())  # left for a look
        # an exit in a step (the sanity checks) ends the build, not the shell it was pasted in
        steps = [ss.ScriptStep(0, "user", [], "exit 1"), ss.ScriptStep(1, "user", [], f"echo after >> {self.out}")]
        script = ss.render(package(steps, str(self.dir))) + f"echo still-here >> {self.out}\n"
        self.out.unlink()
        subprocess.run(["bash", "-c", script], capture_output=True, cwd=self.dir)
        self.assertEqual(self.out.read_text(), "still-here\n")

    def test_tags(self):
        steps = [ss.ScriptStep(0, "user", ["test", "may-fail"], "false"),
                 ss.ScriptStep(1, "user", ["matches-fail"], "grep -q nothing /dev/null"),
                 ss.ScriptStep(2, "user", ["opt:docs"], f"echo docs >> {self.out}", skip="option docs off"),
                 ss.ScriptStep(3, "user", [], f"echo end >> {self.out}")]
        res = self.run_script(package(steps, str(self.dir)))
        self.assertIn("!! step 0 failed (may-fail, continuing)", res.stdout)
        self.assertEqual(self.out.read_text(), "end\n")
        self.assertIn("# step 2 skipped (option docs off): user[opt:docs]: echo docs", ss.render(package(steps, "/s")))
        steps = [ss.ScriptStep(0, "user", ["matches-fail"], "echo found | grep found"),
                 ss.ScriptStep(1, "user", [], f"echo not-this >> {self.out}")]
        self.out.unlink()
        res = self.run_script(package(steps, str(self.dir)))
        self.assertIn("!! step 0 found matches", res.stdout)
        self.assertFalse(self.out.exists())

    def test_config_files_and_root_steps(self):
        dest = self.dir / "etc" / "demo.conf"
        steps = [ss.ScriptStep(0, "user", [], "make"),
                 ss.ScriptStep(1, "root", [], "make install"),
                 ss.ScriptStep(2, "root", [], "", config_file=(str(dest), 0o600, "a = $NOT_EXPANDED\n")),
                 ss.ScriptStep(3, "root", ["session-bus"], "make check")]
        text = ss.render(package(steps, "/s"))
        self.assertIn("as_root() {", text)
        # the two plain root steps in a row share one as_root
        self.assertEqual(text.count("as_root << 'SOL_PKG_ROOT'"), 1)
        self.assertIn("as_root dbus-run-session -- << 'SOL_PKG_ROOT'", text)
        self.assertIn(f'cat > {dest} << "SOL_PKG_EOF"\na = $NOT_EXPANDED\nSOL_PKG_EOF\nchmod 600 {dest}', text)
        # a root script needs no as_root
        steps = [ss.ScriptStep(0, "root", [], "", config_file=(str(dest), 0o600, "a = $NOT_EXPANDED"))]
        text = ss.render(package(steps, str(self.dir), user="root"))
        self.assertNotIn("as_root", text)
        self.assertIn('[ "$EUID" -eq 0 ] || { echo "run this as root"; exit 1; }', text)
        # run as a user: the config file step itself, written by the script
        steps = [ss.ScriptStep(0, "user", [], "", config_file=(str(dest), 0o600, "a = $NOT_EXPANDED"))]
        self.run_script(package(steps, str(self.dir)))
        self.assertEqual(dest.read_text(), "a = $NOT_EXPANDED\n")
        self.assertEqual(dest.stat().st_mode & 0o777, 0o600)

    def test_max_build_jobs_also_caps_a_jobs_set_by_hand(self):
        # binutils-pass1 with one job: its build time is the SBU
        steps = [ss.ScriptStep(0, "user", [], f'echo "-j$JOBS $MAKEFLAGS" > {self.out}')]
        self.run_script(package(steps, str(self.dir), jobs=1, max_jobs=1, parallel_make=True))  # JOBS=3 given
        self.assertEqual(self.out.read_text(), "-j1 -j1\n")
        self.run_script(package(steps, str(self.dir), jobs=8, max_jobs=4))
        self.assertEqual(self.out.read_text(), "-j3 \n")  # under the cap: as given

    def test_heredocs_keep_their_text(self):
        body = "cat > f << EOF\n  two spaces\nEOF\necho done"
        text = ss._indent(body)
        self.assertEqual(text, "    cat > f << EOF\n  two spaces\nEOF\n    echo done")
        self.assertEqual(ss._indent("# cat << EOF\necho x"), "    # cat << EOF\n    echo x")
        self.assertEqual(ss._indent("x <<< word\necho y"), "    x <<< word\n    echo y")

    def test_environment_and_lfs(self):
        text = ss.render(package([ss.ScriptStep(0, "user", [], "make")], "$LFS/sources", needs_lfs=True,
                                 environment="LFS_TGT=x\nexport LFS_TGT\n", parallel_make=True, jobs=7))
        self.assertIn(': "${LFS:?LFS is not set}"', text)
        self.assertIn("    LFS_TGT=x\n    export LFS_TGT", text)
        self.assertIn("JOBS=${JOBS:-7}", text)
        self.assertIn("export MAKEFLAGS=-j$JOBS TESTSUITEFLAGS=-j$JOBS", text)
        self.assertIn('cd "$LFS/sources"', text)


class FromTheRunner(unittest.TestCase):
    def script(self, data: dict, _archives: dict | None = None, **override) -> str:
        with FakeDB({"demo": data}), tempfile.TemporaryDirectory() as src, \
                settings.override(**{"sources_dir": Path(src), **override}):
            for name, top in (_archives or {}).items():
                with tarfile.open(Path(src) / name, "w:gz") as tf:
                    for member in top:
                        info = tarfile.TarInfo(member)
                        info.type = tarfile.DIRTYPE if member.endswith("/") else tarfile.REGTYPE
                        tf.addfile(info, io.BytesIO(b""))
            data, files_dir = runner.load_package("demo")  # as write_scripts has it: {version} filled in
            values, shown = runner.apply_config({"skip_tests": False, "opt": {}, "optional": False, "without": set()},
                                                system_config.SystemConfig(), "demo", data, set())
            return runner.script_package("demo", data, files_dir, values, shown, False, set(),
                                         system_config.SystemConfig(), ME, False)

    def data(self, url="https://example.org/demo-{version}.tar.gz"):
        return {"download": [{"urls": [url], "sums": {"md5sum": "0" * 32}}] if url else [], "dl_size": 0, "inst_size": 0,
                "meta": {"version": "1.0", "dependencies": {"required": [], "recommended": [], "optional": []}},
                "installation": ["user: ./configure --prefix=/usr", "user: make -j{build_jobs}",
                                 "root: make install", "user[opt:docs]: make html"],
                "options": {"docs": {"description": "html", "default": False}}}

    def test_steps_and_options(self):
        text = self.script(self.data())
        self.assertIn("    make -j$JOBS\n", text)
        self.assertIn("# option docs: off (default)", text)
        self.assertIn("# step 3 skipped (option docs off): user[opt:docs]: make html", text)
        self.assertIn("as_root << 'SOL_PKG_ROOT'\n# step 2: root\nmake install\nSOL_PKG_ROOT", text)
        self.assertIn("PACKAGE=demo-1.0", text)
        self.assertIn("isn't in", text)  # a guess: the tarball isn't there

    def test_where_the_sources_unpack(self):
        # the archive's own top directory
        text = self.script(self.data(), _archives={"demo-1.0.tar.gz": ["demo-src/", "demo-src/a"]})
        self.assertIn("PACKAGE=demo-src", text)
        self.assertIn("    tar xvf demo-1.0.tar.gz\n", text)
        self.assertNotIn("isn't in", text)
        # none: unpacked into NAME-VERSION, as the runner does
        text = self.script(self.data(), _archives={"demo-1.0.tar.gz": ["a", "b"]})
        self.assertIn('PACKAGE=demo-1.0', text)
        self.assertIn('    mkdir -v "$PACKAGE"\n    tar xvf demo-1.0.tar.gz -C "$PACKAGE"\n', text)
        # cups-2.4.19-source.tar.gz: cups-2.4.19, not the file's name
        text = self.script(self.data("https://example.org/demo-{version}-source.tar.gz"))
        self.assertIn("PACKAGE=demo-1.0\n", text)
        # no downloads: an empty directory
        self.assertIn('    mkdir -v "$PACKAGE"\n    cd "$PACKAGE"', self.script(self.data(None)))

    def test_lfs_sources(self):
        with tempfile.TemporaryDirectory() as lfs:
            text = self.script(self.data(), lfs_dir=Path(lfs))
            self.assertIn(': "${LFS:?LFS is not set}"', text)
        with FakeDB({}), settings.override(lfs_dir=Path("/mnt/lfs"), sources_dir=Path("/mnt/lfs/sources")):
            self.assertEqual(runner.script_sources_text(), "$LFS/sources")
        with FakeDB({}), settings.override(lfs_dir=Path("/mnt/lfs"), sources_dir=Path("/mnt/lfsx/sources")):
            self.assertEqual(runner.script_sources_text(), "/mnt/lfsx/sources")

    def test_in_the_chroot(self):
        # LFS chapter 7: as root, inside `sol-pkg lfs chroot`, its sources in /sources
        data = self.data()
        data["installation"] = ["root: ./configure --prefix=/usr", "root: make install"]
        data["chroot"] = True
        with tempfile.TemporaryDirectory() as lfs:
            Path(lfs, "profile.sh").write_text("export LFS_TGT=x\n")
            text = self.script(data, lfs_dir=Path(lfs), sources_dir=Path(lfs, "sources"),
                               profile=Path(lfs, "profile.sh"))
        self.assertIn("# run as: root, in the chroot (sol-pkg lfs chroot)", text)
        self.assertIn("[ ! / -ef /proc/1/root/. ] || {", text)
        self.assertNotIn("LFS", text.replace("lfs chroot", ""))  # no $LFS guard, no lfs user's profile
        self.assertNotIn("as_root", text)
        self.assertIn('    cd "/sources"\n', text)

    def test_chroot_guard(self):
        guard = '[ ! / -ef /proc/1/root/. ] || { echo "run this in the chroot (sol-pkg lfs chroot)"; exit 1; }'
        out = subprocess.run(["bash", "-c", guard.replace("/proc/1/", "/proc/self/") + "; echo inside"],
                             capture_output=True, text=True)
        self.assertEqual(out.stdout.strip(), "run this in the chroot (sol-pkg lfs chroot)")  # / is /: not inside

    def test_loop_pages_are_refused(self):
        data = self.data()
        data["installation"] = ["user: {components}"]
        data["components"] = {"url": "https://example.org/{name}-{version}.tar.xz", "steps": ["user: make"],
                              "list": [{"name": "a", "version": "1", "md5sum": "0" * 32}]}
        with self.assertRaisesRegex(runner.RunnerError, "loop page"):
            self.script(data)

    def test_command_line(self):
        opts = runner.parse_args(["demo", "--script"])
        self.assertTrue(opts["script"] and opts["dry_run"])
        opts = runner.parse_args(["demo", "--script-dir", "/tmp/x"])
        self.assertEqual((opts["script_dir"], opts["dry_run"]), (Path("/tmp/x"), True))
        with FakeDB({"demo": self.data()}), tempfile.TemporaryDirectory() as d, \
                settings.override(sources_dir=Path(d)), redirect_stdout(io.StringIO()):
            opts = runner.parse_args(["demo", "--script-dir", d])
            self.assertEqual(runner.write_scripts(["demo"], opts, system_config.SystemConfig(), set()), 0)
            path = Path(d) / "01-demo.sh"
            self.assertTrue(os.access(path, os.X_OK))
            self.assertTrue(path.read_text().startswith("#!/bin/bash\n# demo-1.0 from install_db"))


if __name__ == "__main__":
    unittest.main()
