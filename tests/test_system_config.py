"""system_config.py (system.toml), and how deps.py, runner.py and the importer
use it: with/without in plans, optional/skip_tests in runs, and the book's
remarks on dependencies."""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import runner  # noqa: E402
import system_config as sc  # noqa: E402
from blfs_import import paragraph_remarks  # noqa: E402
from tests.test_deps import pkg, plan_for  # noqa: E402


def config(text: str) -> sc.SystemConfig:
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "system.toml"
        p.write_text(text)
        return sc.load(p)


EXAMPLE = """
[defaults]
with = ["vala"]
without = ["sphinx"]

[packages.ffmpeg]
with = ["zimg"]
skip_tests = true
reason = "zscale"

[packages.qt6]
optional = true
without = ["qtwebengine-docs"]
"""


class Loading(unittest.TestCase):
    def test_no_file_or_disabled_is_empty(self):
        self.assertIsNone(sc.load(Path("/nonexistent/system.toml")).path)
        self.assertEqual(sc.load(enabled=False).with_for("ffmpeg"), set())

    def test_lookups(self):
        cfg = config(EXAMPLE)
        self.assertEqual(cfg.with_for("ffmpeg"), {"vala", "zimg"})
        self.assertEqual(cfg.with_for("other"), {"vala"})
        self.assertEqual(cfg.without_for("qt6"), {"sphinx", "qtwebengine-docs"})
        self.assertTrue(cfg.skip_tests("ffmpeg"))
        self.assertFalse(cfg.skip_tests("qt6"))
        self.assertTrue(cfg.optional_steps("qt6"))
        self.assertEqual(cfg.where("ffmpeg", "with", "zimg"), "[packages.ffmpeg]")
        self.assertEqual(cfg.where("ffmpeg", "with", "vala"), "[defaults]")

    def test_package_overrides_defaults(self):
        cfg = config("[defaults]\nskip_tests = true\n[packages.gcc]\nskip_tests = false\n")
        self.assertFalse(cfg.skip_tests("gcc"))
        self.assertTrue(cfg.skip_tests("zsh"))

    def test_record(self):
        rec = config(EXAMPLE).record("ffmpeg")
        self.assertEqual(rec, {"with": ["vala", "zimg"], "without": ["sphinx"], "skip_tests": True,
                               "reason": "zscale"})
        self.assertEqual(config("").record("ffmpeg"), {})

    def test_structure_errors(self):
        for text, expect in [
            ("[packages.x]\nwith = \"zimg\"\n", "list of package names"),
            ("[packages.x]\nwiht = []\n", "unknown key 'wiht'"),
            ("[defaults]\nreason = \"no\"\n", "unknown key 'reason'"),
            ("[other]\n", "unknown table"),
            ("[packages.x]\nwith = [\"has space\"]\n", "not a package name"),
            ("[packages.x\n", "system.toml"),  # TOML syntax error
        ]:
            with self.subTest(text=text), self.assertRaises(sc.ConfigError) as cm:
                config(text)
            self.assertIn(expect, str(cm.exception))


class Check(unittest.TestCase):
    METAS = {
        "ffmpeg": {"dependencies": {"required": [], "recommended": ["nasm"], "optional": ["zimg", "frei0r"]}},
        "zimg": {"dependencies": {"required": [], "recommended": [], "optional": []}},
        "nasm": {"dependencies": {"required": [], "recommended": [], "optional": []}},
    }

    def check(self, text):
        return sc.check(config(text), self.METAS)

    def test_clean(self):
        self.assertEqual(self.check('[packages.ffmpeg]\nwith = ["zimg"]\nwithout = ["nasm"]\n'), ([], []))

    def test_without_required_is_an_error(self):
        metas = dict(self.METAS, foo={"dependencies": {"required": ["nasm"], "recommended": [], "optional": []}})
        errors, _ = sc.check(config('[packages.foo]\nwithout = ["nasm"]\n'), metas)
        self.assertTrue(any("can't be left out" in e for e in errors), errors)

    def test_choices_without_effect_warn(self):
        _, w = self.check('[packages.ffmpeg]\nwith = ["nasm", "x"]\nwithout = ["zimg"]\n'
                          '[packages.nope]\nwith = []\n[defaults]\nwith = ["nasm"]\n')
        text = "\n".join(w)
        self.assertIn("'nasm' is already recommended", text)
        self.assertIn("'x' is not one of ffmpeg's optional", text)
        self.assertIn("'zimg' is not one of ffmpeg's recommended", text)
        self.assertIn("'nope' is not in install_db", text)
        self.assertIn("no package lists 'nasm' as optional", text)

    def test_with_unpackaged_warns(self):
        _, w = self.check('[packages.ffmpeg]\nwith = ["frei0r"]\n')
        self.assertTrue(any("frei0r" in x and "missing" in x for x in w), w)


class Plans(unittest.TestCase):
    DB = {"app": pkg(recommended=["docs", "lib"], optional=["extra", "other"]),
          "docs": pkg(), "lib": pkg(), "extra": pkg(), "other": pkg()}

    def test_with_and_without_from_config(self):
        cfg = config('[packages.app]\nwith = ["extra"]\nwithout = ["docs"]\n')
        plan = plan_for(self.DB, ["app"], config=cfg)
        self.assertEqual(plan.order, ["lib", "extra", "app"])
        self.assertEqual(plan.left_out, {"app": ["docs"]})
        self.assertEqual(plan.reason["extra"], "optional (system.toml) by app")

    def test_defaults_apply_to_every_package(self):
        cfg = config('[defaults]\nwith = ["other"]\nwithout = ["lib"]\n')
        self.assertEqual(plan_for(self.DB, ["app"], config=cfg).order, ["docs", "other", "app"])

    def test_command_line_without(self):
        plan = plan_for(self.DB, ["app"], without=frozenset({"lib"}))
        self.assertEqual(plan.order, ["docs", "app"])

    def test_config_doesnt_touch_required(self):
        db = {"app": pkg(required=["lib"]), "lib": pkg()}
        plan = plan_for(db, ["app"], config=config('[defaults]\nwithout = ["lib"]\n'))
        self.assertEqual(plan.order, ["lib", "app"])


class RunnerOptions(unittest.TestCase):
    def opts(self, **kw):
        return {"optional": False, "skip_tests": False, "config": {}, **kw}

    def test_config_switches_steps(self):
        cfg = config('[packages.qt6]\noptional = true\nskip_tests = true\nreason = "slow"\n')
        opts = self.opts()
        changed = runner.apply_config(opts, cfg, "qt6")
        self.assertTrue(opts["optional"] and opts["skip_tests"])
        self.assertEqual(len(changed), 2)
        self.assertEqual(opts["config"], {"optional": True, "skip_tests": True, "reason": "slow"})

    def test_command_line_already_on(self):
        opts = self.opts(optional=True)
        self.assertEqual(runner.apply_config(opts, config(""), "qt6"), [])
        self.assertTrue(opts["optional"])
        self.assertEqual(opts["config"], {})


class BookRemarks(unittest.TestCase):
    def test_paragraph_remarks(self):
        text = ("Gi-DocGen-2026.1 (to generate documentation), libavif-1.4.2 (runtime, deprecated),\n"
                "  libjpeg-turbo-3.2.0, and tiff-4.7.2 (built after X (see below))")
        self.assertEqual(paragraph_remarks(text, ["Gi-DocGen-2026.1", "libavif-1.4.2",
                                                  "libjpeg-turbo-3.2.0", "tiff-4.7.2"]),
                         ["to generate documentation", "runtime, deprecated", None, "built after X (see below)"])

    def test_missing_link_text(self):
        self.assertEqual(paragraph_remarks("a (b)", ["zzz", "a"]), [None, "b"])


if __name__ == "__main__":
    unittest.main()
