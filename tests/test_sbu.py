"""sbu.py and sbu_minutes = "auto": minutes per SBU learned from this machine's
builds, and the SBU the runner records for each build."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "lib")]

import runner  # noqa: E402
import sbu  # noqa: E402
import settings as st  # noqa: E402


def record(seconds, sbu_=None, version="1.0", **installed):
    inst = {"build_seconds": seconds, "skip_tests": False, **installed}
    if sbu_ is not None:
        inst["sbu"] = sbu_
    return {"version": version, "installed": inst}


def package(sbu_, sbu_tests=None, tests=True, version="1.0"):
    steps = ["user: make"] + (["user[test]: make check"] if tests else [])
    return {"meta": {"version": version}, "sbu": sbu_, "sbu_tests": sbu_tests, "installation": steps}


class Learn(unittest.TestCase):
    def test_totals_not_an_average_of_ratios(self):
        # 2 min/SBU and 6 min/SBU: by totals (20 + 6) / (10 + 1), not (2 + 6) / 2
        recs = {"big": record(20 * 60, 10.0), "small": record(6 * 60, 1.0)}
        minutes, total, count = sbu.learn(recs, lambda n: None, 1)
        self.assertEqual((minutes, total, count), (26.0, 11.0, 2))

    def test_only_builds_of_at_least_min_sbu(self):
        recs = {"big": record(20 * 60, 10.0), "tiny": record(60, 0.1), "none": record(0, 5.0)}
        self.assertEqual(sbu.learn(recs, lambda n: None, 1), (20.0, 10.0, 1))
        self.assertEqual(sbu.learn(recs, lambda n: None, 0.1), (21.0, 10.1, 2))

    def test_records_before_the_sbu_field(self):
        pkgs = {"notests": package(4.0, tests=False), "skipped": package(4.0, 2.0),
                "maybe": package(4.0, 2.0), "old": package(4.0, tests=False, version="2.0")}
        recs = {"notests": record(600), "skipped": record(600, skip_tests=True),
                "maybe": record(600),  # tests could have run or not: left out
                "old": record(600),    # another version than the package file's: left out
                "gone": record(600)}   # no package file: left out
        self.assertEqual(sbu.learn(recs, pkgs.get, 1), (20.0, 8.0, 2))

    def test_a_recorded_sbu_wins_over_the_package_file(self):
        recs = {"p": record(600, 6.0)}
        self.assertEqual(sbu.learn(recs, lambda n: package(4.0, 2.0), 1), (10.0, 6.0, 1))
        # a partial build records None: not counted
        recs = {"p": record(600, None)}
        recs["p"]["installed"]["sbu"] = None
        self.assertEqual(sbu.learn(recs, lambda n: package(4.0, tests=False), 1), (0.0, 0.0, 0))


class Auto(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        (self.dir / "db" / "install_db" / "cat").mkdir(parents=True)
        (self.dir / "state").mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def load(self, toml: str, records: dict) -> st.Settings:
        (self.dir / "state" / "installed.json").write_text(json.dumps({"installed_packages": records}))
        path = self.dir / "sol-pkg.toml"
        path.write_text(f'db_dir = "{self.dir / "db"}"\nstate_dir = "{self.dir / "state"}"\n' + toml)
        return st.load({}, path)

    def test_learned(self):
        s = self.load('sbu_minutes = "auto"\n', {"a": record(40 * 60, 10.0), "b": record(8 * 60, 2.0)})
        self.assertEqual(s.sbu_minutes, 4.0)
        self.assertIn("auto: 2 builds of 1 SBU or more", s.origin["sbu_minutes"])
        self.assertEqual(dict((k, v) for k, v, _ in s.rows())["sbu_minutes"], "4")

    def test_the_default_until_enough_is_learned(self):
        s = self.load('sbu_minutes = "auto"\nsbu_auto_default = 5.5\n', {"a": record(60 * 60, 6.0)})
        self.assertEqual(s.sbu_minutes, 5.5)  # 6 SBU so far, under MIN_TOTAL_SBU
        self.assertIn("sbu_auto_default until", s.origin["sbu_minutes"])
        s = self.load('sbu_minutes = "auto"\n', {})
        self.assertEqual(s.sbu_minutes, 3)  # the built-in default

    def test_min_sbu_setting(self):
        recs = {"a": record(30 * 60, 10.0), "b": record(30 * 60, 0.5)}
        self.assertEqual(self.load('sbu_minutes = "auto"\n', recs).sbu_minutes, 3.0)
        self.assertEqual(self.load('sbu_minutes = "auto"\nsbu_auto_min_sbu = 0.5\n', recs).sbu_minutes, 5.71)

    def test_learned_only_when_used(self):
        s = self.load('sbu_minutes = "auto"\n', {"a": record(40 * 60, 10.0)})
        self.assertNotIn("sbu_minutes", vars(s))
        self.assertEqual(s.sbu_minutes, 4.0)
        self.assertEqual(vars(s)["sbu_minutes"], 4.0)  # worked out once

    def test_a_number_is_used_as_it_is(self):
        s = self.load("sbu_minutes = 4.5\n", {"a": record(40 * 60, 10.0)})
        self.assertEqual(s.sbu_minutes, 4.5)

    def test_only_auto_as_text(self):
        with self.assertRaises(st.SettingsError) as cm:
            self.load('sbu_minutes = "fast"\n', {})
        self.assertIn("'sbu_minutes' must be a number or \"auto\"", str(cm.exception))


class Recorded(unittest.TestCase):
    STEPS = [runner.Step(0, "user", [], "make"), runner.Step(1, "user", ["test"], "make check")]
    DATA = {"sbu": 2.0, "sbu_tests": 1.5}

    def test_with_and_without_tests(self):
        self.assertEqual(runner.built_sbu(self.DATA, self.STEPS, [0, 1], [], []), 3.5)
        self.assertEqual(runner.built_sbu(self.DATA, self.STEPS, [0], [], []), 2.0)  # tests skipped
        self.assertEqual(runner.built_sbu({"sbu_tests": 1.0}, self.STEPS, [0, 1], [], []), None)

    def test_in_the_install_record(self):
        import io
        from unittest import mock
        with tempfile.TemporaryDirectory() as d, st.override(state_dir=Path(d)):
            Path(d, "installed.json").write_text('{"installed_packages": {}}')
            data = {"meta": {"version": "1.0", "dependencies": {}}, "sbu": 2.0, "installation": []}
            opts = {"only": [], "values": {}, "skip_tests": False, "reason": "requested"}
            with mock.patch("sys.stdout", io.StringIO()):
                runner.finish_install("pkg", data, None, opts, [], [], 600, sbu=3.5)  # no start time: no scan
            rec = json.loads(Path(d, "installed.json").read_text())["installed_packages"]["pkg"]["installed"]
        self.assertEqual((rec["build_seconds"], rec["sbu"]), (600, 3.5))

    def test_partial_builds(self):
        self.assertIsNone(runner.built_sbu(self.DATA, self.STEPS, [0, 1], [1], []))   # skipped at --step
        self.assertIsNone(runner.built_sbu(self.DATA, self.STEPS, [0], [], ["comp"]))  # --only


if __name__ == "__main__":
    unittest.main()
