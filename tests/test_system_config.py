"""system_config.py (system.toml), and how deps.py, runner.py and the importer
use it: with/without in plans, optional/skip_tests in runs, and the book's
remarks on dependencies."""
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "lib"), str(ROOT / "dev")]

import options  # noqa: E402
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
options = { docs = true }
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
        self.assertTrue(cfg.option("qt6", "docs"))
        self.assertIsNone(cfg.option("ffmpeg", "docs"))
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
            ("[packages.x]\noptions = { docs = \"yes\" }\n", "NAME = true/false"),
            ("[packages.x\n", "system.toml"),  # TOML syntax error
        ]:
            with self.subTest(text=text), self.assertRaises(sc.ConfigError) as cm:
                config(text)
            self.assertIn(expect, str(cm.exception))


def meta(required=(), recommended=(), optional=()) -> dict:
    return {"meta": {"dependencies": {"required": list(required), "recommended": list(recommended),
                                      "optional": list(optional)}}, "installation": []}


class Check(unittest.TestCase):
    METAS = {
        "ffmpeg": {**meta(recommended=["nasm"], optional=["zimg", "frei0r"]),
                   "options": {"zimg": {"description": "z", "needs": ["zimg"], "on": "--enable-libzimg"}},
                   "installation": ["user: ./configure {opt:zimg}"]},
        "zimg": meta(),
        "nasm": meta(),
    }

    def check(self, text):
        return sc.check(config(text), self.METAS)

    def test_clean(self):
        self.assertEqual(self.check('[packages.ffmpeg]\nwith = ["zimg"]\nwithout = ["nasm"]\n'), ([], []))

    def test_without_required_is_an_error(self):
        metas = dict(self.METAS, foo=meta(required=["nasm"]))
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

    def test_unknown_option_warns(self):
        _, w = self.check('[packages.ffmpeg]\noptions = { zimg = true, nope = false }\n[defaults]\noptions = { zzz = true }\n')
        text = "\n".join(w)
        self.assertIn("ffmpeg has no option 'nope' (its options: zimg)", text)
        self.assertIn("no package has an option 'zzz'", text)
        self.assertNotIn("'zimg'", text.split("nope")[0])

    def test_alternatives_with_and_without(self):
        metas = dict(self.METAS, icons={**meta(required=["gtk3", "gtk4"])})
        metas["icons"]["meta"]["dependencies"]["one_of"] = [["gtk3", "gtk4"]]
        errors, w = sc.check(config('[packages.icons]\nwith = ["gtk4"]\nwithout = ["gtk3"]\n'), metas)
        self.assertEqual((errors, w), ([], []))  # picking one of the alternatives
        errors, _ = sc.check(config('[packages.icons]\nwithout = ["gtk3", "gtk4"]\n'), metas)
        self.assertEqual(len(errors), 2)  # not both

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


class Choices(unittest.TestCase):
    """sol-pkg choices shows the alternative a plan picks (deps.py), with why."""

    def shown(self, db: dict, name: str, installed: dict | None = None) -> dict[str, str]:
        from tests.test_deps import FakeDB
        out = io.StringIO()
        with FakeDB({n: d for n, d in db.items() if n != "unpackaged"}), redirect_stdout(out):
            sc.show_choices(name, db[name], sc.SystemConfig(), installed or {})
        rows = {}
        for line in out.getvalue().splitlines()[1:]:  # [kind] dependency  status  remark
            words = line.split()
            words = words[1:] if words[0] in ("required", "recommended", "optional") else words
            rows[words[0]] = " ".join(words[1:])
        return rows

    def test_the_first_that_is_packaged(self):
        db = {"app": pkg(required=["unpackaged", "lib"], one_of=[["unpackaged", "lib"]]), "lib": pkg()}
        rows = self.shown(db, "app")
        self.assertTrue(rows["lib"].startswith("pulled in (one of unpackaged/lib)"), rows)
        self.assertIn("the first the book lists that is packaged", rows["lib"])
        self.assertTrue(rows["unpackaged"].startswith("- (one of"), rows)

    def test_the_one_the_plan_needs_anyway(self):
        # libjpeg: "NASM or yasm", and dav1d needs nasm
        db = {"app": pkg(required=["yasm", "nasm", "dav1d"], one_of=[["yasm", "nasm"]]),
              "yasm": pkg(), "nasm": pkg(), "dav1d": pkg(required=["nasm"])}
        rows = self.shown(db, "app")
        self.assertTrue(rows["nasm"].startswith("pulled in (one of yasm/nasm)"), rows)
        self.assertTrue(rows["yasm"].startswith("- (one of"), rows)

    def test_installed_package_as_if_built_again(self):
        db = {"app": pkg(required=["unpackaged", "lib"], one_of=[["unpackaged", "lib"]]), "lib": pkg()}
        rows = self.shown(db, "app", {"app": {"version": "1.0"}})
        self.assertTrue(rows["lib"].startswith("pulled in"), rows)


class RunnerOptions(unittest.TestCase):
    DATA = {"meta": {"version": "1", "dependencies": {"required": [], "recommended": ["gnome-desktop"], "optional": []}},
            "download": [], "installation": ["user[opt:docs]: make docs", "user: meson {opt:wallpaper}"],
            "options": {"wallpaper": {"description": "w", "needs": ["gnome-desktop"],
                                      "on": "-D wallpaper=enabled", "off": "-D wallpaper=disabled"}}}

    def opts(self, **kw):
        return {"optional": False, "opt": {}, "without": set(), "skip_tests": False, "config": {}, **kw}

    def test_config_options_and_skip_tests(self):
        cfg = config('[packages.p]\noptions = { docs = true }\nskip_tests = true\nreason = "slow"\n')
        opts = self.opts()
        values, shown = runner.apply_config(opts, cfg, "p", self.DATA, set())
        self.assertEqual(values["docs"], (True, "system.toml [packages.p]"))
        self.assertTrue(opts["skip_tests"])
        self.assertEqual(opts["config"], {"options": {"docs": True}, "skip_tests": True, "reason": "slow"})

    def test_unknown_command_line_option(self):
        with self.assertRaises(runner.RunnerError):
            runner.apply_config(self.opts(opt={"nope": True}), config(""), "p", self.DATA, set())


class Deciding(unittest.TestCase):
    """options.decide(): command line, then system.toml, then default, then needs."""
    DATA = RunnerOptions.DATA

    def decide(self, installed=(), cfg="", **kw):
        return {o: v[0] for o, v in options.decide(self.DATA, "p", set(installed), config(cfg), **kw).items()}

    def test_needs_follow_installed(self):
        self.assertEqual(self.decide(), {"wallpaper": False, "docs": False})
        self.assertTrue(self.decide(["gnome-desktop"])["wallpaper"])

    def test_without_turns_switch_off(self):
        # the user's case: without = ["gnome-desktop"] gives -D wallpaper=disabled,
        # even if gnome-desktop is installed for something else
        cfg = '[packages.p]\nwithout = ["gnome-desktop"]\n'
        self.assertFalse(self.decide(["gnome-desktop"], cfg)["wallpaper"])
        self.assertFalse(self.decide(["gnome-desktop"], without=frozenset({"gnome-desktop"}))["wallpaper"])

    def test_precedence(self):
        cfg = '[defaults]\noptions = { docs = true }\n[packages.p]\noptions = { wallpaper = false }\n'
        self.assertEqual(self.decide(["gnome-desktop"], cfg), {"wallpaper": False, "docs": True})
        self.assertTrue(self.decide([], cfg, cli={"wallpaper": True})["wallpaper"])
        self.assertTrue(self.decide([], "", cli_all=True)["wallpaper"])

    def test_need_with_an_option(self):
        # plasma-all's discover needs AppStream built with Qt
        data = {"meta": {"version": "1", "dependencies": {"required": [], "recommended": [],
                                                         "optional": ["appstream"]}},
                "download": [], "installation": ["user[opt:discover]: make discover"],
                "options": {"discover": {"description": "d", "needs": ["appstream:qt"]}}}
        rec = lambda opts: {"appstream": {"version": "1", "installed": {"options": opts} if opts is not None else {}}}  # noqa: E731
        decide = lambda installed, **kw: options.decide(data, "p", installed, **kw)["discover"]  # noqa: E731
        self.assertEqual(decide(rec({"qt": True})), (True, "appstream with qt installed"))
        self.assertEqual(decide(rec({"qt": False})), (False, "appstream built without qt"))
        self.assertTrue(decide(rec(None))[0])  # no options recorded: counts as built with it
        self.assertTrue(decide({"appstream"})[0])  # names only
        on, why = decide(rec({"qt": False}), cli={"discover": True})
        self.assertTrue(on)
        self.assertIn("but appstream built without qt", why)
        # in a plan, it pulls in the package
        plan = plan_for({"app": dict(pkg(optional=["appstream"]), options=data["options"],
                                     installation=data["installation"]), "appstream": pkg()},
                        ["app"], options={"discover": True})
        self.assertIn("appstream", plan.order)

    def test_default_key(self):
        data = dict(self.DATA, options={"wallpaper": dict(self.DATA["options"]["wallpaper"], default=True)})
        self.assertTrue(options.decide(data, "p", set())["wallpaper"][0])


class OptionPlans(unittest.TestCase):
    DB = {"app": dict(pkg(recommended=["gd"], optional=["extra"]),
                      options={"wallpaper": {"description": "w", "needs": ["gd"], "off": "-D w=off"},
                               "fancy": {"description": "f", "needs": ["extra"], "on": "--fancy"}},
                      installation=["user: ./configure {opt:wallpaper} {opt:fancy}"]),
          "gd": pkg(), "extra": pkg()}

    def test_option_on_pulls_in_needs(self):
        plan = plan_for(self.DB, ["app"], options={"fancy": True})
        self.assertIn("extra", plan.order)
        self.assertEqual(plan.reason["extra"], "optional (option fancy) by app")

    def test_option_off_leaves_needs_out(self):
        plan = plan_for(self.DB, ["app"], config=config('[packages.app]\noptions = { wallpaper = false }\n'))
        self.assertEqual(plan.order, ["app"])
        self.assertEqual(plan.left_out, {"app": ["gd"]})

    def test_needed_option_switched_on_for_the_dependency(self):
        # plasma-all's discover needs appstream:qt -> appstream built with qt, so qt6 first
        db = {"plasma": dict(pkg(optional=["appstream"]),
                             options={"discover": {"description": "d", "needs": ["appstream:qt"]}},
                             installation=["user[opt:discover]: make discover"]),
              "appstream": dict(pkg(optional=["qt6"]), options={"qt": {"description": "q", "needs": ["qt6"],
                                                                        "on": "-D qt=true"}},
                                installation=["user: meson {opt:qt}"]),
              "qt6": pkg()}
        plan = plan_for(db, ["plasma"], options={"discover": True})
        self.assertEqual(plan.order, ["qt6", "appstream", "plasma"])
        self.assertEqual(plan.required_options, {"appstream": {"qt": "plasma's discover"}})
        # installed without qt: rebuilt; installed with no options recorded: left alone
        rec = lambda opts: {"appstream": {"version": "1.0", "dependencies": {},  # noqa: E731
                                          "installed": {"options": opts} if opts is not None else {}},
                            "qt6": {"version": "1.0", "dependencies": {}}}
        plan = plan_for(db, ["plasma"], rec({"qt": False}), options={"discover": True})
        self.assertEqual(plan.order, ["appstream", "plasma"])
        self.assertIn("rebuilt with qt on, for plasma's discover", plan.reason["appstream"])
        self.assertEqual(plan_for(db, ["plasma"], rec(None), options={"discover": True}).order, ["plasma"])
        self.assertEqual(plan_for(db, ["plasma"], rec({"qt": True}), options={"discover": True}).order, ["plasma"])

    def test_needed_option_found_after_the_package_was_placed(self):
        # t needs a then b; a needs p (placed first); b's option o (system.toml) needs p:x,
        # whose x needs q: planned again, so q comes before p
        db = {"t": pkg(required=["a", "b"]), "a": pkg(required=["p"]),
              "b": dict(pkg(required=["p"]), options={"o": {"description": "o", "needs": ["p:x"]}},
                        installation=["user[opt:o]: true"]),
              "p": dict(pkg(optional=["q"]), options={"x": {"description": "x", "needs": ["q"]}},
                        installation=["user[opt:x]: true"]),
              "q": pkg()}
        plan = plan_for(db, ["t"], config=config("[packages.b]\noptions = { o = true }\n"))
        self.assertEqual(plan.order, ["q", "p", "a", "b", "t"])

    # notification-daemon needs libcanberra built with gtk3 (meta.dependency_options)
    CANBERRA = {"nd": dict(pkg(required=["canberra"])),
                "canberra": dict(pkg(recommended=["gtk3"]),
                                 options={"gtk3": {"description": "g", "needs": ["gtk3"], "off": "--disable-gtk3"}},
                                 installation=["user: ./configure {opt:gtk3}"]),
                "gtk3": pkg()}

    def canberra_db(self, extra_required=()):
        db = json.loads(json.dumps(self.CANBERRA))
        db["nd"]["meta"]["dependencies"]["required"] = list(extra_required) + ["canberra"]
        db["nd"]["meta"]["dependency_options"] = {"canberra": ["gtk3"]}
        return db

    def test_dependency_options_switch_the_option_on(self):
        # without the entry, --no-recommended builds libcanberra without gtk3
        self.assertEqual(plan_for(self.CANBERRA, ["nd"], recommended=False).order, ["canberra", "nd"])
        plan = plan_for(self.canberra_db(), ["nd"], recommended=False)
        self.assertEqual(plan.order, ["gtk3", "canberra", "nd"])
        self.assertEqual(plan.required_options, {"canberra": {"gtk3": "nd"}})
        # system.toml switching it off doesn't win either
        cfg = config("[packages.canberra]\noptions = { gtk3 = false }\n")
        self.assertEqual(plan_for(self.canberra_db(), ["nd"], config=cfg).order, ["gtk3", "canberra", "nd"])

    def test_dependency_options_rebuild_an_installed_copy_built_without(self):
        rec = lambda opts: {"canberra": {"version": "1.0", "dependencies": {},  # noqa: E731
                                         "installed": {"options": opts} if opts is not None else {}}}
        plan = plan_for(self.canberra_db(), ["nd"], rec({"gtk3": False}), recommended=False)
        self.assertEqual(plan.order, ["gtk3", "canberra", "nd"])
        self.assertIn("rebuilt with gtk3 on, for nd", plan.reason["canberra"])
        self.assertEqual(plan_for(self.canberra_db(), ["nd"], rec({"gtk3": True})).order, ["nd"])
        self.assertEqual(plan_for(self.canberra_db(), ["nd"], rec(None)).order, ["nd"])

    def test_dependency_options_found_after_the_package_was_placed(self):
        # t needs a, then nd; a places canberra (without gtk3) before nd is looked at
        db = self.canberra_db()
        db["a"] = pkg(required=["canberra"])
        db["t"] = pkg(required=["a", "nd"])
        plan = plan_for(db, ["t"], recommended=False)
        self.assertEqual(plan.order, ["gtk3", "canberra", "a", "nd", "t"])

    def test_dependency_options_only_for_dependencies_pulled_in(self):
        db = self.canberra_db()
        db["nd"]["meta"]["dependencies"] = {"required": [], "recommended": [], "optional": ["canberra"]}
        plan = plan_for(db, ["nd"])
        self.assertEqual((plan.order, plan.required_options), (["nd"], {}))

    def test_choices_show_dependency_options(self):
        data = self.canberra_db()["nd"]
        installed = {"canberra": {"version": "1.0", "installed": {"options": {"gtk3": False}}}}
        out = io.StringIO()
        with redirect_stdout(out):
            sc.show_choices("nd", data, config(""), installed)
        line = next(x for x in out.getvalue().splitlines() if "canberra" in x)
        self.assertIn("installed without gtk3: rebuilt", line)
        self.assertIn("built with its option gtk3 on", line)

    def test_command_line_beats_config(self):
        cfg = config('[packages.app]\nwithout = ["gd"]\n')
        self.assertNotIn("gd", plan_for(self.DB, ["app"], config=cfg).order)
        self.assertIn("gd", plan_for(self.DB, ["app"], config=cfg, options={"wallpaper": True}).order)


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
