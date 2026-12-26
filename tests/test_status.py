"""status.py: the running install's plan and progress, as the runner records them."""
import io
import json
import os
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))

import runner  # noqa: E402
import settings  # noqa: E402
import status  # noqa: E402


class Status(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)
        # run.json in state_dir, the builds' .state/ in sources_dir
        self.enterContext(settings.override(state_dir=self.dir, sources_dir=self.dir))

    def show(self, *args) -> str:
        out = io.StringIO()
        with redirect_stdout(out):
            status.main(list(args))
        return out.getvalue()

    def start_run(self, n_done: int = 1) -> runner.RunRecord:
        names = [f"pkg{i}" for i in range(n_done)] + ["llvm", "rust"]
        record = runner.RunRecord([runner.RunRecord.entry(n, f"{n}-1.0", "required by x", False, 30.0)
                                   for n in names], skip_tests=False)
        for e in record.data["packages"][:n_done]:
            record.start(e)
            record.end(e, True, 65)
        return record

    def test_nothing_recorded(self):
        self.assertIn("No install recorded", self.show())

    def test_running_step(self):
        record = self.start_run()
        llvm = record.data["packages"][1]
        record.start(llvm)
        state = settings.get().build_state_dir / "llvm-1.0"
        state.mkdir(parents=True)
        (state / "progress.json").write_text(json.dumps({"total_steps": 12, "selected": [2, 5, 7], "pos": 1}))
        # what the step's status line writes as it runs
        p = runner.StepProgress(status_path=state / "step.json", step=5, label="ninja")
        p.feed("[1/100] a\n[2/100] b\n[3/100] Compiling c.o\n")
        p.save(force=True)
        shown = self.show()
        self.assertIn("running; started", shown)
        self.assertIn("1 of 3 done", shown)
        self.assertRegex(shown, r"done +pkg0-1.0 +1m 05s \(book: 30m\)")
        self.assertRegex(shown, r"running +llvm-1.0 +.*so far \(book: 30m\)")
        self.assertIn("step 5/11 (2 of 3 to run)", shown)
        self.assertIn(": ninja", shown)
        self.assertIn("3%", shown)
        self.assertIn("[3/100] Compiling c.o", shown)
        self.assertRegex(shown, r"waiting +rust-1.0 +~30m")
        self.assertIn("Still to come: 1 package, about 30m", shown)

    def test_step_of_another_database(self):
        """lfs_db's builds are in its own sources directory: without --db, status
        looked in install_db's, and said 'preparing' throughout."""
        record = self.start_run()
        record.data["db"] = "lfs_db"
        record.start(record.data["packages"][1])
        toml = self.dir / "sol-pkg.toml"
        toml.write_text(f'[db.lfs_db]\nsources_dir = "{self.dir}/lfs"\n')
        with mock.patch.dict(os.environ, {"SOL_PKG_SETTINGS": str(toml)}):
            self.assertIn("preparing", self.show())  # nothing there yet
            state = status.build_state_dir("lfs_db") / "llvm-1.0"
            self.assertTrue(state.is_relative_to(self.dir / "lfs"))
            state.mkdir(parents=True)
            (state / "progress.json").write_text(json.dumps({"total_steps": 12, "selected": [2, 5, 7], "pos": 1}))
            self.assertIn("step 5/11 (2 of 3 to run)", self.show())

    def test_done_ones_shortened(self):
        self.start_run(n_done=8)
        shown = self.show()
        self.assertIn("... 3 done before these", shown)
        self.assertNotIn("pkg2-1.0", shown)
        self.assertIn("pkg3-1.0", shown)
        self.assertIn("pkg2-1.0", self.show("--all"))

    def test_rebuild_added(self):
        record = self.start_run()
        e = runner.RunRecord.entry("shadow", "shadow-4.18", "rebuild after pkg0", True, 1.5)
        record.data["packages"].insert(1, e)
        record.save()
        self.assertRegex(self.show(), r"waiting +shadow-4.18 \(rebuild\) +~2m")

    def test_stopped_and_finished(self):
        record = self.start_run()
        record.start(record.data["packages"][1])
        record.data["pid"] = 2 ** 22 + 12345  # beyond pid_max: no such process
        record.save()
        shown = self.show()
        self.assertIn("stopped (interrupted, or failed)", shown)
        self.assertRegex(shown, r"stopped +llvm-1.0")
        record.data["pid"] = os.getpid()
        for e in record.data["packages"][1:]:
            record.start(e)
            record.end(e, True, 10)
        record.finish("done")
        shown = self.show()
        self.assertIn(f"finished at {time.strftime('%H:%M')}", shown)
        self.assertNotIn("Still to come", shown)

    def test_book_minutes(self):
        data = {"sbu": 2.0, "sbu_tests": 1.0, "installation": ["user[test]: make check"]}
        with settings.override(sbu_minutes=3):
            self.assertEqual(runner.book_minutes(data, skip_tests=False, values={}), 9.0)
            self.assertEqual(runner.book_minutes(data, skip_tests=True, values={}), 6.0)
            self.assertIsNone(runner.book_minutes({}, skip_tests=False, values={}))

    def test_book_minutes_tests_behind_an_option(self):
        # lvm2: 48 SBU of tests in [opt:tests] steps; with tests off they don't run
        data = {"sbu": 2.0, "sbu_tests": 1.0, "installation": ["user: make", "root[opt:tests,test]: make check"]}
        with settings.override(sbu_minutes=3):
            self.assertEqual(runner.book_minutes(data, False, {"tests": (False, "default")}), 6.0)
            self.assertEqual(runner.book_minutes(data, False, {"tests": (True, "command line")}), 9.0)
            self.assertEqual(runner.book_minutes(data, True, {"tests": (True, "command line")}), 6.0)


if __name__ == "__main__":
    unittest.main()
