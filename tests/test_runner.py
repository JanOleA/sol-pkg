"""runner.py: which steps run, build jobs, placeholders and where a source
archive unpacks. Nothing here builds anything or needs root."""
import hashlib
import io
import json
import os
import pwd
import shutil
import sys
import tarfile
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "lib"), str(ROOT / "dev")]

import runner  # noqa: E402
import settings  # noqa: E402


def steps(*cmds: str) -> list[runner.Step]:
    return runner.parse_steps({"installation": list(cmds)})


class OldLogs(unittest.TestCase):
    """A package built again keeps the logs of the builds before it."""

    def test_kept_and_rotated(self):
        with tempfile.TemporaryDirectory() as d:
            logs = Path(d) / "zsh-5.9"
            for build in range(1, 6):  # five builds, each with one log naming it
                runner.keep_old_logs(logs, keep=3)
                logs.mkdir()
                (logs / "02-user.log").write_text(f"build {build}\n")
            got = {p.name: (p / "02-user.log").read_text() for p in Path(d).iterdir()}
        self.assertEqual(got, {"zsh-5.9": "build 5\n", "zsh-5.9.prev-1": "build 4\n",
                               "zsh-5.9.prev-2": "build 3\n", "zsh-5.9.prev-3": "build 2\n"})

    def test_nothing_to_keep(self):
        with tempfile.TemporaryDirectory() as d:
            runner.keep_old_logs(Path(d) / "zsh-5.9")
            self.assertEqual(list(Path(d).iterdir()), [])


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

    def test_graphical_only_in_a_session(self):
        import os
        s = steps("user[test,graphical]: ninja test", "user[opt:tests,test,graphical]: ninja test")
        with mock.patch.dict(os.environ):
            for k in ("DISPLAY", "WAYLAND_DISPLAY"):
                os.environ.pop(k, None)
            self.assertEqual(runner.skip_reason(s[0], {}, False, set()), "no graphical session")
            self.assertEqual(runner.skip_reason(s[1], {}, False, set()), "option tests off")  # the first reason
            os.environ["WAYLAND_DISPLAY"] = "wayland-0"
            self.assertIsNone(runner.skip_reason(s[0], {}, False, set()))

    def test_graphical_session_passed_on(self):
        import os
        import pwd
        user = pwd.getpwuid(os.getuid())
        with mock.patch.dict(os.environ, {"DISPLAY": ":0", "XAUTHORITY": "/home/x/.Xauthority"}):
            self.assertEqual(runner.make_env("user", user, Path("/tmp"), graphical=True)["DISPLAY"], ":0")
            self.assertNotIn("DISPLAY", runner.make_env("user", user, Path("/tmp")))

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
        self.enterContext(settings.override(sources_dir=self.dir / "sources"))

    def tearDown(self):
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
                         (settings.get().sources_dir / "foo-1.0", settings.get().sources_dir))

    def test_top_dir_named_differently(self):
        # quickshell's tarball unpacks to quickshell/, not quickshell-0.3.2/
        t = self.tarball("quickshell/CMakeLists.txt")
        self.assertEqual(runner.source_layout(t, "quickshell-0.3.2")[0],
                         settings.get().sources_dir / "quickshell")

    def test_flat_tarball(self):
        t = self.tarball("bin/kitty", "lib/kitty/x.so", "share/applications/kitty.desktop")
        self.assertEqual(runner.source_layout(t, "kitty-0.51.0"),
                         (settings.get().sources_dir / "kitty-0.51.0", settings.get().sources_dir / "kitty-0.51.0"))

    def test_flat_zip(self):
        path = self.dir / "docbook-xml-4.5.zip"
        with zipfile.ZipFile(path, "w") as zf:
            zf.writestr("docbookx.dtd", "x")
            zf.writestr("ent/isoamsa.ent", "x")
        self.assertEqual(runner.source_layout(path, "docbook-xml-4.5")[0],
                         settings.get().sources_dir / "docbook-xml-4.5")

    def test_crate_detected_by_content(self):
        # swayr's .crate is a gzipped tarball with another extension
        t = self.tarball("swayr-0.28.3/Cargo.toml")
        crate = t.rename(self.dir / "swayr-0.28.3.crate")
        self.assertEqual(runner.source_layout(crate, "swayr-0.28.3")[0],
                         settings.get().sources_dir / "swayr-0.28.3")


class StepOutput(unittest.TestCase):
    """Step output goes to the log; the terminal gets a status line, the result
    and, when the step fails, the log's last lines (--show-output: everything)."""

    def run_step(self, body: str, show_output: bool = False, tags=()) -> tuple[int, str, str]:
        import os
        import pwd
        with tempfile.TemporaryDirectory() as d:
            state = Path(d)
            (state / "cwd").write_text(f"{d}\n")
            (state / "vars.sh").write_text("")
            (state / "baseline").write_text("")
            log = state / "03-root.log"
            out = io.TextIOWrapper(io.BytesIO(), write_through=True)
            with mock.patch.object(sys, "stdout", out):
                status = runner.run_shell_step(3, "root", body, pwd.getpwuid(os.getuid()), state, log,
                                               show_output=show_output, tags=tags)
            return status, out.buffer.getvalue().decode(), log.read_text()

    def test_variables_and_directory_carried(self):
        """What a step leaves for the next one: the directory, and the variables it
        changed. A multi-line one the profile sets counts as changed though one of its
        lines is still in the profile's variables (its `declare -p` was matched line by
        line), and a step may leave IFS changed."""
        with tempfile.TemporaryDirectory() as d:
            state = Path(d)
            (state / "profile").write_text("export KEPT=k ML=$'one\\ntwo' SAME=$'a\\nb'\n")
            (state / "cwd").write_text(f"{d}\n")
            (state / "vars.sh").write_text("")
            me = pwd.getpwuid(os.getuid())
            runner.write_baseline(state, me)

            def run(body):
                with mock.patch.object(sys, "stdout", io.TextIOWrapper(io.BytesIO(), write_through=True)):
                    self.assertEqual(runner.run_shell_step(0, "root", body, me, state, state / "00-root.log"), 0)
                return (state / "00-root.log").read_text()
            with settings.override(profile=state / "profile"):
                run("mkdir b; cd b; ML=$'new\ntwo'; ARR=(x 'y z'); IFS=:")
                carried = (state / "vars.sh").read_text()
                log = run('echo "<$ML|${ARR[1]}|$KEPT|$PWD>"')
            self.assertNotIn("KEPT", carried)
            self.assertNotIn("SAME", carried)
            self.assertNotIn("__runner", carried)
            self.assertIn(f"<new\ntwo|y z|k|{d}/b>", log)

    def test_only_in_the_log(self):
        status, shown, log = self.run_step("echo compiling foo.c; echo compiling bar.c")
        self.assertEqual(status, 0)
        self.assertIn("compiling bar.c", log)
        self.assertNotIn("compiling", shown)
        self.assertIn("done in", shown)
        self.assertIn("2 lines", shown)

    def test_failure_shows_the_tail(self):
        status, shown, _ = self.run_step("for i in $(seq 50); do echo line $i; done; echo 'error: boom' >&2; exit 3")
        self.assertEqual(status, 3)
        self.assertIn("failed in", shown)
        self.assertIn("| error: boom", shown)
        self.assertIn("| line 50", shown)
        self.assertNotIn("| line 20\n", shown)  # only the last 30 lines

    @unittest.skipUnless(shutil.which("dbus-run-session", path=runner.BASE_PATH), "no dbus-run-session")
    def test_session_bus(self):
        # gnome-keyring: "A session bus address is necessary to run the tests"
        status, _, log = self.run_step('echo "bus=${DBUS_SESSION_BUS_ADDRESS:-none}"', tags=["session-bus"])
        self.assertEqual(status, 0)
        self.assertRegex(log, r"bus=unix:")
        self.assertIn("bus=none", self.run_step('echo "bus=${DBUS_SESSION_BUS_ADDRESS:-none}"')[2])

    def test_matches_fail(self):
        # glibc: grep "Timed out" $(find -name \*.out) finding nothing is the good outcome
        tags = ["test", "may-fail", "matches-fail"]
        self.assertEqual(self.run_step("echo ok | grep 'Timed out'", tags=tags)[0], 0)
        status, _, log = self.run_step("echo 'Timed out' | grep 'Timed out'", tags=tags)
        self.assertEqual(status, 1)
        self.assertIn("matches found", log)
        self.assertEqual(self.run_step("grep x /no/such/file", tags=tags)[0], 2)  # an error stays one
        self.assertEqual(self.run_step("echo ok | grep 'Timed out'", tags=["may-fail"])[0], 1)

    def test_output_file_kept(self):
        # vim: make test &> vim-test.log, in a source tree removed after the install
        import os
        import pwd
        with tempfile.TemporaryDirectory() as d:
            state, logs = Path(d) / "state", Path(d) / "logs"
            state.mkdir(), logs.mkdir()
            (state / "cwd").write_text(f"{d}\n")
            (state / "vars.sh").write_text("")
            (state / "baseline").write_text("")
            body = "mkdir -p sub; echo 'FAILED: 2' &> vim-test.log; echo x 2>&1 | tee sub/check.log >/dev/null"
            for tags, kept in (([], set()), (["test", "may-fail"], {"05-root.log", "05-vim-test.log", "05-check.log"})):
                for f in logs.iterdir():
                    f.unlink()
                with mock.patch.object(sys, "stdout", io.TextIOWrapper(io.BytesIO(), write_through=True)):
                    runner.run_shell_step(5, "root", body, pwd.getpwuid(os.getuid()), state, logs / "05-root.log",
                                          tags=tags)
                self.assertEqual({f.name for f in logs.iterdir()}, kept or {"05-root.log"})
            self.assertEqual((logs / "05-vim-test.log").read_text(), "FAILED: 2\n")

    def test_output_file_not_a_fifo(self):
        # vim's test step reads its stdin from a FIFO (<>vim-test.stdin): copying that
        # would block forever, so only the log is kept
        vim = Path(__file__).parent.parent / "db/lfs_db/installing-basic-system-software/vim.json"
        step = next(s for s in json.loads(vim.read_text())["installation"] if "make -j1 test" in s)
        body = step.split(": ", 1)[1]
        with tempfile.TemporaryDirectory() as d:
            src, logs = Path(d) / "src", Path(d) / "logs"
            src.mkdir(), logs.mkdir()
            os.mkfifo(src / "vim-test.stdin")
            (src / "vim-test.log").write_text("ok\n")
            with (logs / "05-root.log").open("a") as log:
                kept = runner.keep_output_files(body, src, logs / "05-root.log", log)
            self.assertIn("vim-test.stdin", runner.OUTPUT_FILE_RE.findall(body))
            self.assertEqual([p.name for p in kept], ["05-vim-test.log"])

    def test_output_file_names(self):
        names = lambda body: runner.OUTPUT_FILE_RE.findall(body)  # noqa: E731
        self.assertEqual(names('su tester -c "make -j1 test" &> vim-test.log'), ["vim-test.log"])
        self.assertEqual(names("make check 2>&1 | tee ../check.log"), ["../check.log"])
        self.assertEqual(names("echo x > /etc/os-release; make >/dev/null 2>&1; echo >&2 y"), [])
        self.assertEqual(names("make -j$(($(nproc)>4?$(nproc):4)) check"), [])

    def test_progress_counters(self):
        p = runner.parse_progress
        self.assertEqual(p("[12/345] Compiling C object foo.o"), (12, 345))
        self.assertEqual(p("[ 45%] Building CXX object a.o"), (45, 100))
        self.assertEqual(p(" 123/1862 systemd:test-foo     OK   0.04s"), (123, 1862))
        self.assertEqual(p("0:02:10 load avg: 4.17 [347/538/2] test_urllib2 failed"), (347, 538))
        self.assertEqual(p("Running test 12 out of 345"), (12, 345))
        self.assertIsNone(p("checking for gcc... gcc"))
        self.assertIsNone(p("[9/3] nonsense"))

    def test_time_left(self):
        now = [0.0]
        p = runner.StepProgress(clock=lambda: now[0])
        p.feed("checking for gcc... gcc\n")
        self.assertEqual(p.estimate(), "")
        p.feed("Shared 89374 out of 157067 states by creating 15335 new states\n")  # gcc: once, no counter
        self.assertEqual(p.estimate(), "")
        now[0] = 100.0  # configure took 100 s, then ninja starts: counted from its first line
        p.feed("[1/1000] Compiling a.o\n")
        now[0] = 105.0
        p.feed("[2/1000] Compiling b.o\n")
        self.assertEqual(p.estimate(), "")  # two lines aren't a counter yet
        p.feed("[3/1000] Compiling b2.o\n")
        self.assertEqual(p.estimate(), "0%")  # too early to say
        now[0] = 150.0
        p.feed("[251/1000] Compiling c.o\n")  # 25% in 50 s: 150 s for the other 75%
        self.assertEqual(p.estimate(), f"25%, ~{runner.format_duration(150.0)} left")
        p.feed("[1000/1000] Linking\n")
        self.assertEqual(p.estimate(), "")
        now[0] = 200.0  # the tests: another counter, starting over
        p.feed("  1/40 test-one   OK\n  2/40 test-two   OK\n  3/40 test-three OK\n")
        self.assertEqual(p.estimate(), "7%")
        now[0] = 220.0
        p.feed(" 10/40 test-ten   OK\n  9/40 test-nine  OK\n")  # out of order: the highest counts
        # 1/40 to 10/40 in 20 s: 9 tests per 20 s, 30 more to go
        self.assertEqual(p.estimate(), f"25%, ~{runner.format_duration(20 * 30 / 9)} left")

    def test_show_output(self):
        status, shown, log = self.run_step("echo hello", show_output=True)
        self.assertEqual((status, shown), (0, "hello\n"))
        self.assertIn("hello", log)

    def test_status_line_text(self):
        p = runner.StepProgress()
        p.feed("\x1b[32m[1/9]\x1b[0m Building CXX object a.o\n[2/9] Buil")
        self.assertEqual((p.lines, p.last), (1, "[1/9] Building CXX object a.o"))
        p.feed("ding b.o\n 45% [====>    ]\r 90% [=======> ]\r")
        self.assertEqual((p.lines, p.last), (2, "90% [=======> ]"))

    def test_flag(self):
        self.assertTrue(runner.parse_args(["zsh", "--show-output"])["show_output"])
        self.assertFalse(runner.parse_args(["zsh"])["show_output"])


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
        with FakeDB(db):
            self.assertEqual(runner.order_targets(["curl", "lib", "brotli"]), ["brotli", "curl", "lib"])
            # a runtime dependency doesn't need to be built first
            self.assertEqual(runner.order_targets(["app", "curl"]), ["app", "curl"])


    def test_unknown_package(self):
        # `sol-pkg steps NAME --script` ended in a KeyError
        from tests.test_deps import FakeDB, pkg
        with FakeDB({"lib": pkg()}), self.assertRaisesRegex(runner.RunnerError, "not in .*: nosuch"):
            runner.order_targets(["lib", "nosuch"])

    def test_steps_of_several(self):
        """`sol-pkg steps a b`: an option's value that is also one of the packages stays
        its value, and a package that can't be shown doesn't stop the others."""
        shown = []

        def run_package(opts):
            shown.append((opts["package"], opts["without"]))
            if opts["package"] == "a":
                raise runner.RunnerError("no such option")
        with mock.patch.object(sys, "argv", ["runner.py", "--dry-run", "a", "vim", "--without", "vim"]), \
                mock.patch.object(runner, "run_package", run_package), \
                mock.patch("sys.stdout", io.StringIO()), mock.patch("sys.stderr", io.StringIO()) as err:
            self.assertEqual(runner.main(), 1)
        self.assertEqual(shown, [("a", {"vim"}), ("vim", {"vim"})])
        self.assertIn("error: no such option", err.getvalue())

    def test_rebuild_still_to_come_is_not_done_twice(self):
        """aa's meta.rebuilds marks bb, which the same command builds after it: that
        build is the rebuild (bb was built twice, and after a failure --resume found
        nothing to resume the second time)."""
        from tests.test_deps import FakeDB, pkg
        db = {"aa": pkg(rebuilds=["bb"]), "bb": pkg(["aa"])}
        built = []

        def run(args, env):
            name = args[2]
            built.append(name)
            runner.installed_db.record_install(name, {"version": "1.0"}, {"date": "2026-12-01T10:00:00"})
            runner.installed_db.mark_rebuilds(name, db[name]["meta"].get("rebuilds", []))
            return mock.Mock(returncode=0)
        with tempfile.TemporaryDirectory() as d, FakeDB(db), \
                settings.override(state_dir=Path(d), sources_dir=Path(d), logs_dir=Path(d) / "logs"), \
                mock.patch.object(runner.os, "geteuid", return_value=0), \
                mock.patch.object(runner.subprocess, "run", run), mock.patch.object(runner, "take_lock"), \
                mock.patch("sys.stdout", io.StringIO()) as out:
            (Path(d) / "installed.json").write_text(json.dumps(
                {"installed_groups": [], "installed_packages": {"bb": {"version": "0.9"}}}))
            self.assertEqual(runner.install_with_deps(runner.parse_args(["bb", "aa", "--yes", "--no-download"])), 0)
            self.assertNotIn("needs_rebuild", runner.installed_db.load_db()["installed_packages"]["bb"])
        self.assertEqual(built, ["aa", "bb"])
        self.assertNotIn("marked as needing a rebuild", out.getvalue())

    def test_estimates_follow_the_run(self):
        """With sbu_minutes = "auto", what a build teaches changes the estimates of the
        packages after it, also of a rebuild; they were those of the run's start."""
        from tests.test_deps import FakeDB, pkg
        db = {"aa": {**pkg(rebuilds=["old"]), "sbu": 10}, "bb": {**pkg(["aa"]), "sbu": 5}, "old": {**pkg(), "sbu": 2}}
        shown = []

        def run(args, env):
            shown.append({p["name"]: (p["minutes"], p["last"]) for p in
                          json.loads(settings.get().run_path.read_text())["packages"]})
            name = args[2]
            seconds = db[name]["sbu"] * 60 * 7  # 7 minutes per SBU
            runner.installed_db.record_install(name, {"version": "1.0"}, {
                "date": "2026-12-01T10:00:00", "build_seconds": seconds, "sbu": db[name]["sbu"], "sbu_jobs": None})
            runner.installed_db.mark_rebuilds(name, db[name]["meta"].get("rebuilds", []))
            return mock.Mock(returncode=0)
        with tempfile.TemporaryDirectory() as d, FakeDB(db), \
                settings.override(state_dir=Path(d), sources_dir=Path(d), logs_dir=Path(d) / "logs", sbu_auto=True,
                                  sbu_auto_default=3, sbu_auto_min_sbu=1, sbu_minutes=3), \
                mock.patch.object(runner.os, "geteuid", return_value=0), \
                mock.patch.object(runner.subprocess, "run", run), mock.patch.object(runner, "take_lock"), \
                mock.patch("sys.stdout", io.StringIO()):
            (Path(d) / "installed.json").write_text(json.dumps({"installed_groups": [], "installed_packages": {
                "old": {"version": "1.0", "installed": {"build_seconds": 420, "sbu": 1}}}}))
            args = ["bb", "--with-deps", "--rebuilds", "--yes", "--no-download", "--no-config"]
            self.assertEqual(runner.install_with_deps(runner.parse_args(args)), 0)
        self.assertEqual(shown[0], {"aa": (30, False), "bb": (15, False)})
        self.assertEqual(shown[1]["bb"], (35, False))
        self.assertEqual(shown[1]["old"], (14, True))  # 7 minutes last time, for half the SBU

    def test_rebuild_waits_for_what_it_is_built_with(self):
        """Python 3.15 marks wheel, whose build needs flit_core and packaging: they
        are upgraded first (3.15 doesn't find the ones for 3.14), and wheel comes
        before setuptools, which needs it. A rebuild that needs nothing to come is next."""
        from tests.test_deps import FakeDB, pkg
        db = {"Python": pkg(version="2.0", rebuilds=["jinja2", "wheel", "expect"]), "flit_core": pkg(["Python"], version="2.0"),
              "packaging": pkg(["flit_core"], version="2.0"), "wheel": pkg(["packaging"]),
              "setuptools": pkg(["wheel"], version="2.0"), "markupsafe": pkg(["setuptools"], version="2.0"),
              "jinja2": pkg(["markupsafe"]), "expect": pkg()}
        built = []

        def run(args, env):
            name = args[2]
            built.append(name)
            runner.installed_db.record_install(name, {"version": db[name]["meta"]["version"]}, {"date": "2026-12-01T10:00:00"})
            runner.installed_db.mark_rebuilds(name, db[name]["meta"].get("rebuilds", []))
            return mock.Mock(returncode=0)
        with tempfile.TemporaryDirectory() as d, FakeDB(db), \
                settings.override(state_dir=Path(d), sources_dir=Path(d), logs_dir=Path(d) / "logs"), \
                mock.patch.object(runner.os, "geteuid", return_value=0), \
                mock.patch.object(runner.subprocess, "run", run), mock.patch.object(runner, "take_lock"), \
                mock.patch("sys.stdout", io.StringIO()):
            (Path(d) / "installed.json").write_text(json.dumps(
                {"installed_groups": [], "installed_packages": {n: {"version": "1.0"} for n in db}}))
            args = ["Python", "flit_core", "packaging", "setuptools", "markupsafe", "--with-deps", "--upgrade", "--rebuilds",
                    "--yes", "--no-download", "--no-config"]
            self.assertEqual(runner.install_with_deps(runner.parse_args(args)), 0)
            shown = json.loads((Path(d) / "run.json").read_text())["packages"]
        self.assertEqual(built, ["Python", "expect", "flit_core", "packaging", "wheel", "setuptools", "markupsafe", "jinja2"])
        self.assertEqual([p["name"] for p in shown], built)  # sol-pkg status has them in that order


class StoppedInACycle(unittest.TestCase):
    def test_the_next_run_finishes_it(self):
        """A run that stops between gdk-pixbuf (built without glycin) and glycin: the
        next one installs glycin and rebuilds gdk-pixbuf before what uses it."""
        from tests.test_deps import FakeDB, pkg
        db = {"app": pkg(["gdk-pixbuf", "vpx", "user"]), "gdk-pixbuf": pkg(recommended=["glycin"]),
              "glycin": pkg(["vpx", "gdk-pixbuf"], rebuilds=["gdk-pixbuf"]), "vpx": pkg(), "user": pkg(["gdk-pixbuf"])}
        built, fails = [], {"vpx"}

        def run(args, env):
            name = args[2]
            if name in fails:
                return mock.Mock(returncode=1)
            built.append(name)
            runner.installed_db.record_install(name, {"version": "1.0"}, {"date": "2026-12-01T10:00:00"})
            runner.installed_db.mark_rebuilds(name, db[name]["meta"].get("rebuilds", []))
            return mock.Mock(returncode=0)
        with tempfile.TemporaryDirectory() as d, FakeDB(db), \
                settings.override(state_dir=Path(d), sources_dir=Path(d), logs_dir=Path(d) / "logs"), \
                mock.patch.object(runner.os, "geteuid", return_value=0), \
                mock.patch.object(runner.subprocess, "run", run), mock.patch.object(runner, "take_lock"), \
                mock.patch("sys.stdout", io.StringIO()), mock.patch("sys.stderr", io.StringIO()):
            (Path(d) / "installed.json").write_text('{"installed_groups": [], "installed_packages": {}}')
            args = ["app", "--with-deps", "--yes", "--no-download", "--no-config"]
            self.assertEqual(runner.install_with_deps(runner.parse_args(args)), 1)
            self.assertEqual(built, ["gdk-pixbuf"])
            self.assertEqual(runner.installed_db.load_db()["installed_packages"]["gdk-pixbuf"]["built_without"], ["glycin"])
            fails.clear()
            self.assertEqual(runner.install_with_deps(runner.parse_args([*args, "--resume"])), 0)
            left = runner.installed_db.load_db()["installed_packages"]["gdk-pixbuf"]
        self.assertEqual(built, ["gdk-pixbuf", "vpx", "glycin", "gdk-pixbuf", "user", "app"])
        self.assertEqual({"built_without", "needs_rebuild"} & set(left), set())  # the rebuild settled it


class Downgrade(unittest.TestCase):
    def installed(self, version: str) -> Path:
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        path = Path(d.name) / "installed.json"
        path.write_text(json.dumps({"installed_groups": [], "installed_packages": {"lib": {"version": version}}}))
        self.enterContext(settings.override(state_dir=path.parent))
        return path

    def test_one_package(self):
        self.installed("2.0")
        opts = runner.parse_args(["lib"])
        with self.assertRaisesRegex(runner.RunnerError, "lib 2.0 is installed, and install_db has the older 1.0"):
            runner.check_downgrade("lib", "1.0", opts)
        runner.check_downgrade("lib", "1.0", runner.parse_args(["lib", "--downgrade"]))
        runner.check_downgrade("lib", "2.1", opts)  # an update

    def test_plan_stops_before_it_starts(self):
        from tests.test_deps import FakeDB, pkg
        self.installed("2.0")
        with FakeDB({"lib": pkg(version="1.0")}), \
                mock.patch.object(runner, "check_can_install", lambda *a: None), \
                mock.patch.object(runner, "take_lock") as lock, \
                mock.patch("sys.stdout", io.StringIO()) as out:
            opts = runner.parse_args(["lib"])  # named, installed: built again
            opts["yes"] = True
            with self.assertRaisesRegex(runner.RunnerError, "would downgrade lib"):
                runner.install_with_deps(opts)
        lock.assert_not_called()  # nothing started
        self.assertIn("DOWNGRADE: lib 2.0 is installed", out.getvalue())

    def test_flag_passed_on(self):
        self.assertTrue(runner.parse_args(["lib", "--downgrade"])["downgrade"])
        self.assertFalse(runner.parse_args(["lib"])["downgrade"])


class FirstInstall(unittest.TestCase):
    """A new system has no installed.json: the first install makes it; a plan, the
    steps, a download, or a user who isn't root doesn't."""
    def run_first(self, *args: str, uid: int = 0) -> tuple[int | None, str, dict | None]:
        from tests.test_deps import FakeDB, pkg

        def run(argv, env):
            runner.installed_db.record_install(argv[2], {"version": "1.0"}, {"date": "2026-12-01T10:00:00"})
            return mock.Mock(returncode=0)
        with tempfile.TemporaryDirectory() as d, FakeDB({"app": pkg(required=["lib"]), "lib": pkg()}), \
                settings.override(state_dir=Path(d) / "state", sources_dir=Path(d), logs_dir=Path(d) / "logs"), \
                mock.patch.object(runner.os, "geteuid", return_value=uid), \
                mock.patch.object(runner.subprocess, "run", run), mock.patch.object(runner, "take_lock"), \
                mock.patch("sys.stdout", io.StringIO()) as out:
            try:
                status = runner.install_with_deps(runner.parse_args(["app", "--with-deps", "--no-config", *args]))
            except runner.RunnerError as e:
                status = None
                print(e, file=out)
            path = Path(d) / "state" / "installed.json"
            return status, out.getvalue(), json.loads(path.read_text()) if path.exists() else None

    def test_makes_the_records(self):
        status, out, db = self.run_first("--yes", "--no-download")
        self.assertEqual(status, 0, out)
        self.assertIn("nothing is installed yet", out)
        self.assertEqual(set(db["installed_packages"]), {"lib", "app"})

    def test_not_for_a_plan_or_another_user(self):
        status, out, db = self.run_first("--dry-run")
        self.assertEqual((status, db), (0, None))
        self.assertIn("planned as if nothing is installed", out)
        status, out, db = self.run_first("--yes", "--no-download", uid=1000)
        self.assertEqual((status, db), (None, None))
        self.assertIn("must run as root", out)

    def test_one_package(self):
        with tempfile.TemporaryDirectory() as d, settings.override(state_dir=Path(d)), \
                mock.patch.object(runner.os, "geteuid", return_value=0), mock.patch("sys.stdout", io.StringIO()):
            runner.check_can_install({"step": False}, "app")
            self.assertEqual(runner.installed_db.load_db()["installed_packages"], {})
            (Path(d) / "installed.json").unlink()
            (Path(d) / "files").mkdir()
            (Path(d) / "files" / "app.list").write_text("/usr/bin/app\n")
            with self.assertRaisesRegex(runner.RunnerError, "file lists of installed packages"):
                runner.check_can_install({"step": False}, "app")


class SettingsBeforeAPlan(unittest.TestCase):
    """A step using {setting:NAME} that [settings] doesn't have stops the plan before
    it starts, not when that package's turn comes (networkmanager's desktop_user)."""
    def run_plan(self, config_settings: dict, *args: str) -> tuple[int | None, str, mock.Mock]:
        from tests.test_deps import FakeDB, pkg
        app = pkg(required=["lib"])
        app["installation"] = ["root: for u in {setting:desktop_user}; do usermod -a -G netdev \"$u\"; done"]
        lib = pkg()  # an off option's step needs no value
        lib["options"] = {"tz": {"description": "x", "default": False}}
        lib["installation"] = ["root[opt:tz]: ln -sfv {setting:timezone} /etc/localtime", "root: true"]
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "installed.json"
            path.write_text(json.dumps({"installed_groups": [], "installed_packages": {}}))
            with FakeDB({"app": app, "lib": lib}), \
                    settings.override(state_dir=Path(d)), \
                    mock.patch.object(runner, "load_config",
                                      lambda opts: runner.system_config.SystemConfig(settings=config_settings)), \
                    mock.patch.object(runner, "check_can_install", lambda *a: None), \
                    mock.patch.object(runner, "take_lock", side_effect=RuntimeError("started")) as lock, \
                    mock.patch("sys.stdout", io.StringIO()) as out:
                opts = runner.parse_args(["app", "--with-deps", "--yes", *args])
                try:
                    status = runner.install_with_deps(opts)
                except (runner.RunnerError, RuntimeError) as e:
                    status = None
                    print(e, file=out)
        return status, out.getvalue(), lock

    def test_stops_before_it_starts(self):
        status, out, lock = self.run_plan({})
        self.assertIsNone(status)
        self.assertIn("a setting the plan needs isn't set:\n  app: step 0 needs a value for 'desktop_user'", out)
        self.assertNotIn("timezone", out)
        lock.assert_not_called()

    def test_set(self):
        status, out, lock = self.run_plan({"desktop_user": "me"})
        lock.assert_called_once()  # got as far as starting
        self.assertIn("started", out)

    def test_dry_run_notes_it(self):
        status, out, _ = self.run_plan({}, "--dry-run")
        self.assertEqual(status, 0)
        self.assertIn("note: app: step 0 needs a value for 'desktop_user'", out)


class FileLists(unittest.TestCase):
    """What goes in a package's file list, and which of its files it modified."""
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "files").mkdir()
        self.enterContext(settings.override(state_dir=self.root))  # files/, installed.json

    def touch(self, name: str) -> str:
        path = self.root / name
        path.write_text(name)
        time.sleep(0.05)  # a tick of the coarse clock file ctimes come from
        return str(path)

    def test_not_what_changed_while_paused(self):
        # the build ran (a), failed; a dependency was installed (b); --resume ran (c)
        a, b, c = self.touch("a"), self.touch("b"), self.touch("c")
        ct = {p: os.lstat(p).st_ctime_ns for p in (a, b, c)}
        windows = [[ct[a], ct[a]], [ct[c], None]]
        self.assertEqual(runner.installed_db.scan_changed_during(windows, top=str(self.root)), [a, c])
        self.assertEqual(runner.installed_db.scan_changed_during([[ct[a], None]], top=str(self.root)), [a, b, c])

    def test_snapshot(self):
        a = self.touch("a")
        self.assertEqual(runner.installed_db.scan_existing({str(self.root / "files")}, top=str(self.root)), [a])

    def test_other_filesystems_not_scanned(self):
        """A filesystem mounted somewhere the exclude list doesn't name (a data disk
        in /srv/data) isn't scanned; a separate /usr or /boot is."""
        for d in ("srv/data", "usr/lib", "boot"):
            (self.root / d).mkdir(parents=True)
        lib, kernel, _ = (self.touch(n) for n in ("usr/lib/libz.so", "boot/vmlinuz", "srv/data/photo.jpg"))
        mounts = {str(self.root / "srv/data"): 7, str(self.root / "usr"): 8, str(self.root / "boot"): 9}
        real = runner.installed_db._device
        with mock.patch.object(runner.installed_db, "_device", lambda p: mounts.get(p) or real(p)):
            found = runner.installed_db.scan_existing({str(self.root / "files")}, top=str(self.root))
            changed = runner.installed_db.scan_changed_during([[0, None]], {str(self.root / "files")},
                                                                top=str(self.root))
        self.assertEqual(found, sorted([kernel, lib]))
        self.assertEqual(changed, found)

    def test_split_modified(self):
        own, mod, kept, kept_mod, shells, new = (self.touch(n) for n in (
            "own", "mod", "kept", "kept-mod", "shells", "new"))
        gone = str(self.root / "gone")
        runner.installed_db.write_list("pkg", sorted([own, mod, kept, kept_mod, gone]))
        runner.installed_db.write_modified("pkg", [mod, kept_mod])
        existing = {own, mod, kept, kept_mod, shells}
        changed = [own, mod, shells, new]
        files, modified = runner.split_modified("pkg", changed, existing)
        self.assertEqual(files, sorted([own, mod, kept, kept_mod, shells, new]))
        # own: the previous install created it; shells: there before, not this package's
        self.assertEqual(modified, sorted([mod, kept_mod, shells]))
        # no snapshot (a build started by an older runner): not known
        self.assertEqual(runner.split_modified("pkg", changed, None), (files, None))
        # a list from before .modified: its files count as created
        runner.installed_db.write_modified("pkg", None)
        self.assertEqual(runner.split_modified("pkg", changed, existing)[1], [shells])

    def test_previous_list_of_a_resumed_build(self):
        # appstream-glib's old list also holds libheif.pc, from libheif installed while
        # its build waited; a.pc is appstream-glib's own; shells another package only modified
        heif, a, shells = self.touch("libheif.pc"), self.touch("a.pc"), self.touch("shells")
        idb = runner.installed_db
        idb.write_list("appstream-glib", [a, heif, shells])
        idb.write_list("libheif", [heif])
        idb.write_list("zsh", [shells])
        idb.write_modified("zsh", [shells])
        idb.write_list("older", [a])
        records = {"appstream-glib": "2026-11-20T18:17:16", "libheif": "2026-11-24T21:10:42",
                   "zsh": "2026-11-25T10:00:00", "older": "2026-11-01T10:00:00"}
        path = self.root / "installed.json"
        path.write_text(json.dumps({"installed_groups": [], "installed_packages": {
            n: {"version": "1", "installed": {"date": d}} for n, d in records.items()}}))
        taken = idb.taken_by_later("appstream-glib", [a, heif, shells], records["appstream-glib"])
        self.assertEqual(taken, {heif: "libheif"})  # not zsh's modified file, not older's
        # the other way round, libheif's reinstall keeps its own file
        self.assertEqual(idb.taken_by_later("libheif", [heif], records["libheif"]), {})
        files, _ = runner.split_modified("appstream-glib", [], set(), set(taken))
        self.assertEqual(files, sorted([a, shells]))

    def test_first_install(self):
        shells, new = self.touch("shells"), self.touch("new")
        self.assertEqual(runner.split_modified("other", [shells, new], {shells}),
                         (sorted([new, shells]), [shells]))

    def test_directories_scanned(self):
        (self.root / "usr/lib").mkdir(parents=True)
        lib = self.touch("usr/lib/libz.so")
        dirs = []
        self.assertEqual(runner.installed_db.scan_existing({str(self.root / "files")}, top=str(self.root), dirs=dirs),
                         [lib])
        self.assertEqual(dirs, [str(self.root / "usr"), str(self.root / "usr/lib")])
        # changed during the build: the new directory, and usr whose entries changed
        start = time.time_ns()
        time.sleep(0.05)
        (self.root / "usr/include").mkdir()
        changed = []
        runner.installed_db.scan_changed_during([[start, None]], {str(self.root / "files")}, top=str(self.root),
                                                dirs=changed)
        self.assertEqual(changed, [str(self.root / "usr"), str(self.root / "usr/include")])

    def test_split_dirs(self):
        usr, inc, old, gone = (str(self.root / d) for d in ("usr", "usr/include/foo", "usr/share/foo", "gone"))
        os.makedirs(inc)
        os.makedirs(old)
        # first install: the changed ones that weren't there before
        self.assertEqual(runner.split_dirs("foo", [usr, inc], {usr}), [inc])
        self.assertIsNone(runner.split_dirs("foo", [usr, inc], None))  # no snapshot of the directories
        # a reinstall keeps those of the previous install's still there
        runner.installed_db.write_list("foo", [])
        runner.installed_db.write_dirs("foo", [old, gone])
        self.assertEqual(runner.split_dirs("foo", [usr, inc], {usr, inc, old}), [old])
        # the previous install didn't record them: which it created isn't known
        runner.installed_db.write_dirs("foo", None)
        self.assertIsNone(runner.split_dirs("foo", [usr, inc], {usr, inc, old}))

    def test_finish_install_records_directories_and_sonames(self):
        from tests import test_elf
        fs = self.root / "fs"
        (fs / "usr/lib").mkdir(parents=True)
        existing_dirs = {str(fs / "usr"), str(fs / "usr/lib")}
        start = time.time_ns()
        time.sleep(0.05)
        (fs / "usr/include/foo").mkdir(parents=True)
        (fs / "usr/bin").mkdir()
        header = self.touch("fs/usr/include/foo/foo.h")
        lib = test_elf.make_elf(fs / "usr/lib/libfoo.so.1.0", "libfoo.so.1", ["libc.so.6"])
        prog = test_elf.make_elf(fs / "usr/bin/foo", None, ["libfoo.so.1", "libz.so.1"], e_type=2)
        (self.root / "installed.json").write_text(json.dumps({"installed_groups": [], "installed_packages": {}}))
        real = runner.installed_db.scan_changed_during
        data = {"meta": {"version": "1.0", "dependencies": {}}, "installation": []}
        opts = {"values": {}, "skip_tests": False, "reason": "requested"}
        with mock.patch.object(runner.installed_db, "scan_changed_during",
                               lambda w, ex, dirs=None: real(w, ex, top=str(fs), dirs=dirs)), \
                mock.patch("sys.stdout", io.StringIO()) as out:
            runner.finish_install("foo", data, [[start, None]], opts, [], [], 60, set(), None, existing_dirs)
        self.assertIn("3 directories created", out.getvalue())
        idb = runner.installed_db
        self.assertEqual(idb.read_list(idb.list_path("foo")), sorted([prog, header, lib]))
        self.assertEqual(idb.read_dirs("foo"), [str(fs / "usr/bin"), str(fs / "usr/include"),
                                                 str(fs / "usr/include/foo")])
        self.assertEqual(idb.read_sonames("foo"), {"v": 2, "provides": {lib: "libfoo.so.1"},
                                                   "needs": ["libc.so.6", "libz.so.1"]})
        rec = json.loads((self.root / "installed.json").read_text())["installed_packages"]["foo"]["installed"]
        self.assertEqual((rec["db"], rec["dir_count"], rec["file_count"]), (settings.get().db_label, 3, 3))


class Checksums(unittest.TestCase):
    def test_checked_and_never_passed_without_a_sum(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "src.tar.xz"
            path.write_bytes(b"source")
            runner.verify_checksum(path, {"md5sum": hashlib.md5(b"source").hexdigest()})
            with self.assertRaises(runner.ChecksumError):
                runner.verify_checksum(path, {"sha256sum": "0" * 64})
            for sums in ({}, {"sha512sum": "0" * 128}):
                with self.subTest(sums=sums), self.assertRaisesRegex(runner.RunnerError, "no sha256sum or md5sum"):
                    runner.verify_checksum(path, sums)


class ProgressFile(unittest.TestCase):
    def test_replaced_whole(self):
        """progress.json (what --resume reads) is replaced, not rewritten in place: a
        reader, or a runner killed while writing it, sees the old version or the new."""
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "progress.json"
            path.write_text('{"pos": 1}')
            with path.open() as reader:
                runner.replace_file(path, '{"pos": 2}')
                self.assertEqual(reader.read(), '{"pos": 1}')  # the old file, whole
            self.assertEqual(path.read_text(), '{"pos": 2}')
            self.assertEqual([p.name for p in Path(d).iterdir()], ["progress.json"])


class ParentLock(unittest.TestCase):
    def test_only_the_parent_runs_lock_counts(self):
        """A run skips the lock only when __RUNNER_PARENT_LOCK names the process that
        started it (a --with-deps runner); a value left over from elsewhere doesn't do."""
        import subprocess
        code = "import runner; print(runner.under_with_deps())"
        for value, expected in ((str(os.getpid()), "True"), ("1", "False"), (str(os.getpid() + 1), "False")):
            with self.subTest(value=value):
                out = subprocess.run([sys.executable, "-c", code], cwd=ROOT / "lib", capture_output=True, text=True,
                                     env=dict(os.environ, __RUNNER_PARENT_LOCK=value), check=True).stdout
                self.assertEqual(out.strip(), expected)


class Download(unittest.TestCase):
    def test_into_another_directory(self):
        """sol-pkg lfs prepare fetches into $LFS/blfs_sources, not the database's sources_dir;
        a mirror with a wrong file is passed over."""
        import hashlib
        item = {"urls": ["https://a.example/x-1.tar.xz", "https://b.example/x-1.tar.xz"],
                "sums": {"md5sum": hashlib.md5(b"right").hexdigest()}}
        def fetch(url, dest, ctx):
            dest.write_bytes(b"wrong" if "a.example" in url else b"right")
        with tempfile.TemporaryDirectory() as d, mock.patch.object(runner, "_fetch", fetch), \
                settings.override(sources_dir=Path(d) / "elsewhere"), \
                mock.patch("sys.stdout", io.StringIO()), mock.patch("sys.stderr", io.StringIO()):
            path = runner.download(item, False, dest_dir=Path(d))
            self.assertEqual((path, path.read_bytes()), (Path(d) / "x-1.tar.xz", b"right"))
            self.assertEqual(sorted(p.name for p in Path(d).iterdir()), ["x-1.tar.xz"])


class DownloadOnly(unittest.TestCase):
    def test_several_without_root_or_install_records(self):
        """sol-pkg download A B on a machine without installed.json (a dev machine,
        filling a sources copy) fetches, without asking for root."""
        from tests.test_deps import FakeDB, pkg
        opts = runner.parse_args(["--download-only", "zsh", "tree"])
        fetched = []
        with tempfile.TemporaryDirectory() as d, \
                FakeDB({"zsh": pkg(), "tree": pkg()}), \
                settings.override(state_dir=Path(d)), \
                mock.patch.object(runner.os, "geteuid", return_value=1000), \
                mock.patch.object(runner, "fetch_sources", lambda full, *a: fetched.append(full)), \
                mock.patch("sys.stdout", io.StringIO()):
            self.assertEqual(runner.install_with_deps(opts), 0)
        self.assertEqual(sorted(f.rsplit("-", 1)[0] for f in fetched), ["tree", "zsh"])


    def test_a_plan_without_install_records(self):
        """sol-pkg steps PKG --with-deps (or --script-dir) on a machine without
        installed.json, e.g. lfs_tools_db before `sol-pkg lfs prepare`: no root needed."""
        from tests.test_deps import FakeDB, pkg
        opts = runner.parse_args(["--dry-run", "--with-deps", "zsh"])
        out = io.StringIO()
        with tempfile.TemporaryDirectory() as d, FakeDB({"zsh": pkg()}), \
                settings.override(state_dir=Path(d)), \
                mock.patch.object(runner.os, "geteuid", return_value=1000), mock.patch("sys.stdout", out):
            self.assertEqual(runner.install_with_deps(opts), 0)
        self.assertIn("planned as if nothing is installed", out.getvalue())


class Incomplete(unittest.TestCase):
    def test_failed_tests_and_critical_suites_count_as_tests(self):
        """glibc's make check always has failures: it is [critical] (runs with
        --skip-tests), not [test], and its failure isn't an incomplete build, which
        would hold all of an upgrade's stale files and skip its rebuild marks."""
        data = {"installation": ["root: make", "root[critical,may-fail]: make check",
                                 "root[test,may-fail]: grep FAIL *.log", "root[may-fail]: make install-extra",
                                 "root: make install"]}
        done = {"skipped": [], "may_failed": [1, 2]}
        self.assertEqual(runner.incomplete(data, done), [])
        self.assertEqual(runner.incomplete(data, {**done, "may_failed": [1, 3]}), ["step 3 failed (may-fail)"])


class RootSteps(unittest.TestCase):
    def test_tar_leaves_owners_to_root(self):
        """alsa-lib's step unpacks alsa-ucm-conf into /usr/share/alsa as root, which
        kept the tarball's owner (uid 50501): root steps get TAR_OPTIONS, in the
        runner and in steps --script, and a user step doesn't."""
        import pwd
        import stepscript as ss
        builder = pwd.struct_passwd(("builder", "x", 1000, 1000, "", "/home/b", "/bin/bash"))
        self.assertEqual(runner.make_env("root", builder, Path("/tmp"))["TAR_OPTIONS"], "--no-same-owner")
        self.assertNotIn("TAR_OPTIONS", runner.make_env("user", builder, Path("/tmp")))
        with tempfile.TemporaryDirectory() as d:  # nor carried from a root step to a user step
            with mock.patch.object(runner.subprocess, "run") as run:
                run.return_value.stdout = "HOME PATH"
                runner.write_baseline(Path(d), builder)
            self.assertIn("TAR_OPTIONS", Path(d, "baseline").read_text().split())

        def script(user, role):
            return ss.render(ss.ScriptPackage(full="alsa-lib-1.2", db="install_db", user=user, sources="/s",
                                              src_dir="alsa-lib", unpack=[],
                                              steps=[ss.ScriptStep(0, role, [], "tar -xf x.tar")]))
        self.assertIn('sudo "$@" env TAR_OPTIONS=--no-same-owner bash', script("builder", "root"))
        self.assertIn("export TAR_OPTIONS=--no-same-owner", script("root", "root"))
        self.assertNotIn("TAR_OPTIONS", script("builder", "user"))


class ChownTree(unittest.TestCase):
    def test_files_linked_from_outside_stay(self):
        """rust's install hard-links /usr/bin/llc into its tree: chown -R after the step
        gave llc to the build user. Only files all of whose links are in the tree are
        chowned."""
        import pwd
        builder = pwd.struct_passwd(("builder", "x", 54321, 54321, "", "/home/b", "/bin/bash"))  # not us
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "usr").mkdir()
            (d / "usr/llc").write_text("system")
            tree = d / "src"
            (tree / "build/bin").mkdir(parents=True)
            os.link(d / "usr/llc", tree / "build/bin/llc")  # also outside the tree
            (tree / "a.o").write_text("x")
            os.link(tree / "a.o", tree / "build/a.o")         # both links in the tree
            os.symlink("/usr/bin", tree / "bin")
            with mock.patch.object(runner.os, "lchown") as lchown:
                runner.chown_tree(tree, builder)
            chowned = {str(Path(c.args[0]).relative_to(tree)) for c in lchown.call_args_list}
            self.assertTrue(all(c.args[1:] == (54321, 54321) for c in lchown.call_args_list))
            self.assertNotIn("build/bin/llc", chowned)
            self.assertTrue({".", "build", "build/bin", "bin"} <= chowned, chowned)
            self.assertEqual(len({"a.o", "build/a.o"} & chowned), 1)  # one inode, chowned once


if __name__ == "__main__":
    unittest.main()
