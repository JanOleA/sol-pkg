"""deps.py: build order, which dependencies are pulled in, runtime dependencies,
installed packages, and cycles broken through meta.rebuilds. Uses a small
temporary install_db, plus one plan against the real one."""
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "lib"), str(ROOT / "dev")]

import deps  # noqa: E402
import settings  # noqa: E402
from generate_index import build_index  # noqa: E402


def pkg(required=(), recommended=(), optional=(), runtime=(), rebuilds=(), version="1.0", one_of=()) -> dict:
    meta = {"version": version,
            "dependencies": {"required": list(required), "recommended": list(recommended),
                             "optional": list(optional)}}
    if one_of:
        meta["dependencies"]["one_of"] = [list(g) for g in one_of]
    if runtime:
        meta["dependencies"]["runtime"] = list(runtime)
    if rebuilds:
        meta["rebuilds"] = list(rebuilds)
    return {"download": [], "dl_size": 0, "inst_size": 0, "sbu": 1, "meta": meta,
            "installation": ["user: true"]}


class FakeDB:
    """A temporary install_db that every module reads instead of the real one
    while in the with block (settings.override(db_root=...))."""

    def __init__(self, packages: dict[str, dict], name: str = "install_db"):
        self.dir = tempfile.TemporaryDirectory()
        self.root = Path(self.dir.name) / name
        self.root.mkdir()
        for name, data in packages.items():
            (self.root / "cat").mkdir(exist_ok=True)
            (self.root / "cat" / f"{name}.json").write_text(json.dumps(data))
        _, errors = build_index(self.root)
        assert not errors, errors
        self.override = settings.override(db_root=self.root)

    def __enter__(self):
        self.override.__enter__()
        return self

    def __exit__(self, *exc):
        self.override.__exit__(*exc)
        self.dir.cleanup()


def plan_for(packages, targets, installed=None, **kw) -> deps.Plan:
    with FakeDB(packages):
        return deps.resolve(targets, installed or {}, **kw)


class Order(unittest.TestCase):
    def test_required_chain(self):
        plan = plan_for({"a": pkg(required=["b"]), "b": pkg(required=["c"]), "c": pkg()}, ["a"])
        self.assertEqual(plan.order, ["c", "b", "a"])
        self.assertTrue(plan.ok)

    def test_recommended_unless_turned_off(self):
        db = {"a": pkg(recommended=["b"]), "b": pkg()}
        self.assertEqual(plan_for(db, ["a"]).order, ["b", "a"])
        self.assertEqual(plan_for(db, ["a"], recommended=False).order, ["a"])

    def test_optional_only_when_named(self):
        db = {"a": pkg(optional=["b", "c"]), "b": pkg(), "c": pkg()}
        self.assertEqual(plan_for(db, ["a"]).order, ["a"])
        self.assertEqual(plan_for(db, ["a"], with_optional=frozenset({"c"})).order, ["c", "a"])

    def test_optional_in_the_plan_anyway_comes_first(self):
        # xdotool's tests want xorg-server's Xvfb; xorg-server is in the plan for
        # another package, so it is built before xdotool, not after
        db = {"top": pkg(required=["xdotool", "evdev"]), "xdotool": pkg(optional=["xorg-server"]),
              "evdev": pkg(required=["xorg-server"]), "xorg-server": pkg()}
        plan = plan_for(db, ["top"])
        self.assertEqual(plan.order, ["xorg-server", "xdotool", "evdev", "top"])
        self.assertEqual(plan.reason["xorg-server"], "required by evdev; before xdotool, which can use it")
        # --no-recommended: a recommended one in the plan anyway, too
        db["xdotool"] = pkg(recommended=["xorg-server"])
        self.assertEqual(plan_for(db, ["top"], recommended=False).order, ["xorg-server", "xdotool", "evdev", "top"])
        # but not one left out (--without), or that is only needed at runtime
        db["xdotool"] = pkg(optional=["xorg-server"])
        self.assertEqual(plan_for(db, ["top"], without=frozenset({"xorg-server"})).order[:2], ["xdotool", "xorg-server"])
        # nor a documentation tool: the docs option decides whether it is used
        doc = {"top": pkg(required=["a", "b"]), "a": pkg(optional=["doxygen"]), "b": pkg(required=["doxygen"]),
               "doxygen": pkg()}
        self.assertEqual(plan_for(doc, ["top"]).order, ["a", "doxygen", "b", "top"])
        db["xdotool"] = pkg(optional=["xorg-server"], runtime=["xorg-server"])
        self.assertEqual(plan_for(db, ["top"]).order[:2], ["xdotool", "xorg-server"])

    def test_optional_in_the_plan_anyway_not_into_a_cycle(self):
        # b can use a, but a needs b: b stays first, the plan doesn't fail
        db = {"a": pkg(required=["b"]), "b": pkg(optional=["a"])}
        plan = plan_for(db, ["a"])
        self.assertTrue(plan.ok)
        self.assertEqual(plan.order, ["b", "a"])
        # a longer cycle: c -> a -> b -> c, through two optional edges
        db = {"top": pkg(required=["a", "c"]), "a": pkg(required=["b"]), "b": pkg(optional=["c"]),
              "c": pkg(optional=["a"])}
        plan = plan_for(db, ["top"])
        self.assertTrue(plan.ok)
        self.assertEqual(sorted(plan.order), ["a", "b", "c", "top"])
        pos = {n: i for i, n in enumerate(plan.order)}
        self.assertLess(pos["b"], pos["a"])

    def test_runtime_dependency_comes_after(self):
        db = {"a": pkg(required=["b"], runtime=["b"]), "b": pkg()}
        self.assertEqual(plan_for(db, ["a"]).order, ["a", "b"])

    def test_runtime_dependency_after_its_dependents(self):
        # xdg-desktop-portal needs its -gtk/-wlr backends at runtime; -gtk needs the
        # portal to build, -wlr recommends -gtk: portal, gtk, wlr (not a cycle)
        db = {"portal-gtk": pkg(required=["portal"]),
              "portal": pkg(required=["portal-gtk", "portal-wlr"], runtime=["portal-gtk", "portal-wlr"]),
              "portal-wlr": pkg(required=["portal"], recommended=["portal-gtk"])}
        plan = plan_for(db, ["portal-gtk"])
        self.assertTrue(plan.ok, plan.cycle)
        self.assertEqual(plan.order, ["portal", "portal-gtk", "portal-wlr"])

    def test_runtime_cycle_resolves(self):
        # a needs b to run, b needs a to build
        db = {"a": pkg(required=["b"], runtime=["b"]), "b": pkg(required=["a"])}
        plan = plan_for(db, ["a"])
        self.assertTrue(plan.ok)
        self.assertEqual(plan.order, ["a", "b"])


class Estimate(unittest.TestCase):
    def test_test_time_only_where_a_test_step_runs(self):
        # svt-av1: 31 SBU for tests behind [opt:tests], which is off by default
        def with_tests(steps):
            return {**pkg(), "sbu_tests": 10, "installation": ["user: make", *steps]}
        db = {"a": pkg(required=["gated", "plain", "none"]),
              "gated": with_tests(["user[opt:tests,test]: make check"]),
              "plain": with_tests(["user[test]: make check"]),
              "none": with_tests([])}
        plan = plan_for(db, ["a"])
        self.assertEqual(plan.no_tests, {"a", "gated", "none"})
        plan = plan_for(db, ["a"], options={"tests": True})  # --opt is for the targets only
        self.assertIn("gated", plan.no_tests)
        plan = plan_for(db, ["gated"], options={"tests": True})
        self.assertNotIn("gated", plan.no_tests)


class Alternatives(unittest.TestCase):
    """one_of: "GTK-3 or GTK-4" -- one of the group is pulled in, not all."""
    DB = {"icons": pkg(required=["gtk3", "gtk4", "rsvg"], one_of=[["gtk3", "gtk4"]]),
          "gtk3": pkg(), "gtk4": pkg(), "rsvg": pkg()}

    def test_first_listed(self):
        plan = plan_for(self.DB, ["icons"])
        self.assertEqual(plan.order, ["gtk3", "rsvg", "icons"])
        self.assertEqual(plan.reason["gtk3"], "required (one of gtk3 / gtk4) by icons")
        self.assertEqual(plan.alternatives["icons"], [(["gtk3", "gtk4"], ["gtk3"], "the first the book lists that is packaged")])

    def test_installed_one_is_enough(self):
        installed = {"gtk4": {"version": "1.0", "dependencies": self.DB["gtk4"]["meta"]["dependencies"]}}
        plan = plan_for(self.DB, ["icons"], installed)
        self.assertEqual(plan.order, ["rsvg", "icons"])
        self.assertIn("gtk4", plan.installed)

    def test_already_in_the_plan(self):
        db = dict(self.DB, app=pkg(required=["gtk4", "icons"]))
        self.assertEqual(plan_for(db, ["app"]).order, ["gtk4", "rsvg", "icons", "app"])

    def test_with_and_without_pick(self):
        self.assertEqual(plan_for(self.DB, ["icons"], with_optional=frozenset({"gtk4"})).order, ["gtk4", "rsvg", "icons"])
        self.assertEqual(plan_for(self.DB, ["icons"], without=frozenset({"gtk3"})).order, ["gtk4", "rsvg", "icons"])

    def test_required_group_never_empty(self):
        plan = plan_for(self.DB, ["icons"], without=frozenset({"gtk3", "gtk4"}))
        self.assertIn("gtk3", plan.order)

    def test_recommended_group_all_left_out(self):
        db = {"jpeg": pkg(recommended=["nasm", "yasm"], one_of=[["nasm", "yasm"]]), "nasm": pkg(), "yasm": pkg()}
        plan = plan_for(db, ["jpeg"], without=frozenset({"nasm", "yasm"}))
        self.assertEqual(plan.order, ["jpeg"])
        self.assertEqual(plan.left_out, {"jpeg": ["nasm", "yasm"]})

    def test_one_needed_anyway_preferred(self):
        # libjpeg takes nasm or yasm, libaom yasm or nasm, and dav1d needs nasm: only nasm,
        # whichever order they are planned in
        db = {"app": pkg(recommended=["libjpeg", "libaom", "dav1d"]),
              "libjpeg": pkg(recommended=["nasm", "yasm"], one_of=[["nasm", "yasm"]]),
              "libaom": pkg(recommended=["yasm", "nasm"], one_of=[["yasm", "nasm"]]),
              "dav1d": pkg(recommended=["nasm"]), "nasm": pkg(), "yasm": pkg()}
        plan = plan_for(db, ["app"])
        self.assertNotIn("yasm", plan.order)
        self.assertLess(plan.order.index("nasm"), plan.order.index("libjpeg"))

    def test_packaged_one_preferred(self):
        db = {"xdg": pkg(required=["w3m", "lynx"], one_of=[["w3m", "lynx"]]), "lynx": pkg()}
        plan = plan_for(db, ["xdg"])
        self.assertTrue(plan.ok, plan.missing)
        self.assertEqual(plan.order, ["lynx", "xdg"])

    # scenefx: "GBM (libgbm or Mesa)" and "OpenGL (libglvnd or Mesa)": Mesa in both groups
    SHARED = {"fx": pkg(required=["gbm", "mesa", "glvnd"], one_of=[["gbm", "mesa"], ["glvnd", "mesa"]]),
              "mesa": pkg(), "glvnd": pkg()}  # gbm isn't packaged

    def test_one_in_two_groups_picked_for_both(self):
        plan = plan_for(self.SHARED, ["fx"])
        self.assertTrue(plan.ok, plan.missing)
        self.assertEqual(plan.order, ["mesa", "fx"])
        self.assertEqual(plan.alternatives["fx"][1], (["glvnd", "mesa"], ["mesa"], "picked for another group"))

    def test_passed_over_in_one_group_kept_for_the_other(self):
        # glvnd named for the second group: mesa is still the first group's pick
        plan = plan_for(self.SHARED, ["fx"], with_optional=frozenset({"glvnd"}))
        self.assertEqual(plan.order, ["mesa", "glvnd", "fx"])


class InstalledAndMissing(unittest.TestCase):
    def test_installed_skipped(self):
        db = {"a": pkg(required=["b"]), "b": pkg(required=["c"]), "c": pkg()}
        installed = {"b": {"version": "1.0", "dependencies": db["b"]["meta"]["dependencies"]}}
        plan = plan_for(db, ["a"], installed)
        self.assertEqual(plan.order, ["a"])  # c isn't looked at: b is already built
        self.assertIn("b", plan.installed)

    def test_missing_reported(self):
        plan = plan_for({"a": pkg(required=["nope"])}, ["a"])
        self.assertFalse(plan.ok)
        self.assertIn("nope", plan.missing)

    def test_outdated_reported(self):
        db = {"a": pkg(required=["b"]), "b": pkg(version="2.0")}
        installed = {"b": {"version": "1.0", "dependencies": db["b"]["meta"]["dependencies"]}}
        plan = plan_for(db, ["a"], installed)
        self.assertEqual(plan.outdated.get("b"), ("1.0", "2.0"))

    def test_outdated_from_another_database(self):
        """dbus in lfs_db's plan, installed from install_db (which has its version):
        the note says where it came from."""
        db = {"a": pkg(required=["dbus", "b"]), "dbus": pkg(version="1.16.6"), "b": pkg(version="2.0")}
        installed = {"dbus": {"version": "1.16.2", "installed": {"db": "install_db"}},
                     "b": {"version": "1.0", "installed": {"db": "lfs_db"}}}
        with FakeDB(db, "lfs_db"):
            plan = deps.resolve(["a"], installed)
            out = io.StringIO()
            with redirect_stdout(out):
                deps.print_plan(["a"], plan)
        self.assertIn("note: dbus 1.16.2 is installed from install_db; lfs_db has 1.16.6 (not rebuilt)",
                      out.getvalue())
        self.assertIn("note: b 1.0 is installed; lfs_db has 2.0 (not rebuilt)", out.getvalue())


class Times(unittest.TestCase):
    def shown(self, plan, records=None, wide=4) -> str:
        with settings.override(sbu_minutes=2) as s, redirect_stdout(io.StringIO()) as out:
            s.sbu_minutes_wide = wide
            deps.print_plan(["app"], plan, records=records)
        return out.getvalue()

    def test_estimates(self):
        db = {"app": pkg(["qt6", "lib"]), "qt6": {**pkg(), "sbu": 10, "sbu_jobs": 8}, "lib": {**pkg(), "sbu": 5}}
        plan = plan_for(db, ["app"])
        out = self.shown(plan)
        self.assertRegex(out, r"qt6 1.0 +40m ")
        self.assertRegex(out, r"lib 1.0 +10m ")
        self.assertIn("Estimated build time: 16.0 SBU, about 52m at 2 min per SBU, 4 for the book's 8-job times\n", out)
        # by how long the last build took, for the packages built here before
        out = self.shown(plan, {"qt6": {"version": "0.9", "installed": {"build_seconds": 1800, "sbu": 10}}})
        self.assertRegex(out, r"qt6 1.0 +30m ")
        self.assertIn("16.0 SBU, about 42m at 2 min per SBU; 1 by the time of the last build here\n", out)


class Cycles(unittest.TestCase):
    def test_cycle_broken_through_rebuilds(self):
        # the gdk-pixbuf <-> glycin case: gdk-pixbuf first without glycin, then
        # glycin, then gdk-pixbuf again
        db = {"gdk-pixbuf": pkg(recommended=["glycin"]),
              "glycin": pkg(recommended=["gdk-pixbuf"], rebuilds=["gdk-pixbuf"])}
        plan = plan_for(db, ["gdk-pixbuf"])
        self.assertTrue(plan.ok)
        self.assertEqual(plan.order, ["gdk-pixbuf", "glycin"])
        self.assertEqual(plan.rebuilds, {"glycin": ["gdk-pixbuf"]})
        self.assertEqual(plan.built_without, {"gdk-pixbuf": ["glycin"]})

    def test_deferred_package_waits_for_the_one_that_pulled_its_package_in(self):
        # librsvg pulls in gdk-pixbuf, built without glycin; glycin recommends
        # librsvg, so right after gdk-pixbuf (librsvg not placed yet) it would be a
        # cycle: it comes after librsvg instead
        db = {"librsvg": pkg(recommended=["gdk-pixbuf"]),
              "gdk-pixbuf": pkg(recommended=["glycin"]),
              "glycin": pkg(recommended=["librsvg"], rebuilds=["gdk-pixbuf"])}
        plan = plan_for(db, ["librsvg"])
        self.assertTrue(plan.ok, plan.cycle)
        self.assertEqual(plan.order, ["gdk-pixbuf", "librsvg", "glycin"])
        self.assertEqual(plan.built_without, {"gdk-pixbuf": ["glycin"]})
        self.assertEqual(plan.rebuilds, {"glycin": ["gdk-pixbuf"]})
        # without the cycle it still comes right after
        db["glycin"] = pkg(rebuilds=["gdk-pixbuf"])
        db["gdk-pixbuf"] = pkg(recommended=["glycin"])
        db["other"] = pkg(recommended=["gdk-pixbuf"])
        db["glycin"]["meta"]["dependencies"]["recommended"] = ["gdk-pixbuf"]
        plan = plan_for(db, ["librsvg", "other"])
        self.assertTrue(plan.ok, plan.cycle)
        self.assertEqual(plan.order[:2], ["gdk-pixbuf", "glycin"])

    def test_deferred_package_waits_only_for_what_it_needs(self):
        # Regression (a Plasma plan): gtk3 pulls in gdk-pixbuf, built without glycin,
        # and glycin needs libheif, which needs gtk3, so glycin can't come right
        # after gdk-pixbuf. It used to wait for all of plasma's dependencies, so
        # appstream-glib was built against a gdk-pixbuf that loads no images and
        # its tests failed; it comes right after gtk3 instead
        db = {"plasma": pkg(required=["gtk3", "appstream-glib"]),
              "gtk3": pkg(required=["gdk-pixbuf"]),
              "appstream-glib": pkg(required=["gdk-pixbuf"]),
              "gdk-pixbuf": pkg(recommended=["glycin"]),
              "glycin": pkg(required=["libheif"], recommended=["librsvg"], rebuilds=["gdk-pixbuf"]),
              "libheif": pkg(recommended=["gtk3"]),
              "librsvg": pkg(recommended=["gdk-pixbuf"])}
        plan = plan_for(db, ["plasma"])
        self.assertTrue(plan.ok, plan.cycle)
        self.assertEqual(plan.order, ["gdk-pixbuf", "gtk3", "libheif", "librsvg", "glycin", "appstream-glib",
                                      "plasma"])
        self.assertEqual(plan.rebuilds, {"glycin": ["gdk-pixbuf"]})

    def test_a_stopped_run_still_owes_the_rebuild(self):
        # Regression: a run built gdk-pixbuf without glycin and stopped (at libvpx)
        # before glycin came. The next plan saw gdk-pixbuf installed and left glycin
        # out, so appstream-glib's tests failed with a gdk-pixbuf that loads no images
        db = {"plasma": pkg(required=["gtk3", "appstream-glib"]),
              "gtk3": pkg(required=["gdk-pixbuf"]),
              "appstream-glib": pkg(required=["gdk-pixbuf"]),
              "gdk-pixbuf": pkg(recommended=["glycin"]),
              "glycin": pkg(required=["libheif"], recommended=["librsvg"], rebuilds=["gdk-pixbuf"]),
              "libheif": pkg(recommended=["gtk3"]),
              "librsvg": pkg(recommended=["gdk-pixbuf"]), "other": pkg()}
        owing = {"gdk-pixbuf": {"version": "1.0", "built_without": ["glycin"]}}
        plan = plan_for(db, ["plasma"], owing)
        self.assertTrue(plan.ok, plan.cycle)
        self.assertEqual(plan.order, ["gtk3", "libheif", "librsvg", "glycin", "appstream-glib", "plasma"])
        self.assertEqual(plan.rebuilds, {"glycin": ["gdk-pixbuf"]})
        self.assertIn("gdk-pixbuf (installed, built without it)", plan.reason["glycin"])
        # stopped after gtk3
        plan = plan_for(db, ["plasma"], {**owing, "gtk3": {"version": "1.0"}})
        self.assertLess(plan.order.index("glycin"), plan.order.index("appstream-glib"))
        # not when glycin is left out or installed, the plan doesn't use gdk-pixbuf, or it
        # was built without glycin on purpose (nothing recorded)
        self.assertNotIn("glycin", plan_for(db, ["plasma"], owing, without=frozenset(["glycin"])).order)
        self.assertNotIn("glycin", plan_for(db, ["plasma"], owing, recommended=False).order)
        self.assertNotIn("glycin", plan_for(db, ["plasma"], {**owing, "glycin": {"version": "1.0"}}).order)
        self.assertEqual(plan_for(db, ["other"], owing).order, ["other"])
        self.assertNotIn("glycin", plan_for(db, ["plasma"], {"gdk-pixbuf": {"version": "1.0"}}).order)

    def test_runtime_dependency_before_a_rebuild(self):
        # glycin needs bubblewrap only to run, but gdk-pixbuf, rebuilt right after
        # glycin, loads images through it: bubblewrap must be there before glycin
        db = {"gdk-pixbuf": pkg(recommended=["glycin"]),
              "glycin": pkg(required=["bubblewrap"], runtime=["bubblewrap"], recommended=["gdk-pixbuf"],
                            rebuilds=["gdk-pixbuf"]),
              "bubblewrap": pkg()}
        plan = plan_for(db, ["gdk-pixbuf"])
        self.assertTrue(plan.ok)
        self.assertLess(plan.order.index("bubblewrap"), plan.order.index("glycin"))
        self.assertIn("for its rebuild of gdk-pixbuf", plan.reason["bubblewrap"])
        # without a rebuild it stays after
        plan = plan_for({"glycin": pkg(required=["bubblewrap"], runtime=["bubblewrap"]), "bubblewrap": pkg()},
                        ["glycin"])
        self.assertEqual(plan.order, ["glycin", "bubblewrap"])

    def test_runtime_dependency_that_is_rebuilt_stays_after(self):
        # vulkan-loader: mesa is runtime, and also what it rebuilds
        db = {"vulkan-loader": pkg(recommended=["mesa"], runtime=["mesa"], rebuilds=["mesa"]),
              "mesa": pkg(recommended=["vulkan-loader"])}
        plan = plan_for(db, ["vulkan-loader"])
        self.assertTrue(plan.ok)
        self.assertEqual(plan.order, ["vulkan-loader", "mesa"])

    def test_runtime_dependency_kept_after_when_moving_it_is_a_cycle(self):
        # moving c before a for a's rebuild of b would need a before c: c stays after
        db = {"a": pkg(recommended=["c"], runtime=["c"], rebuilds=["b"]), "b": pkg(),
              "c": pkg(required=["a"])}
        plan = plan_for(db, ["a"])
        self.assertTrue(plan.ok)
        self.assertEqual(plan.order, ["a", "c"])

    def test_cycle_without_rebuilds_is_reported(self):
        plan = plan_for({"a": pkg(required=["b"]), "b": pkg(required=["a"])}, ["a"])
        self.assertFalse(plan.ok)
        self.assertIsNotNone(plan.cycle)

    def test_rebuilds_always(self):
        # linux-pam: shadow and systemd only use PAM once rebuilt, plan or not
        db = {"linux-pam": pkg(rebuilds=["shadow"]), "shadow": pkg()}
        db["linux-pam"]["meta"]["rebuilds_always"] = ["shadow"]
        installed = {"shadow": {"version": "1.0", "dependencies": db["shadow"]["meta"]["dependencies"]}}
        plan = plan_for(db, ["linux-pam"], installed)
        self.assertEqual(plan.rebuilds, {"linux-pam": ["shadow"]})
        self.assertEqual(plan.marks, {})

    def test_installed_package_only_marked_unless_asked(self):
        db = {"linux-pam": pkg(rebuilds=["shadow"]), "shadow": pkg()}
        installed = {"shadow": {"version": "1.0", "dependencies": db["shadow"]["meta"]["dependencies"]}}
        plan = plan_for(db, ["linux-pam"], installed)
        self.assertEqual(plan.marks, {"linux-pam": ["shadow"]})
        plan = plan_for(db, ["linux-pam"], installed, rebuild_installed=True)
        self.assertEqual(plan.rebuilds, {"linux-pam": ["shadow"]})


class MarkedRebuilds(unittest.TestCase):
    """An installed dependency already marked as needing a rebuild (an earlier run
    only marked it, or its rebuild failed) is rebuilt before what needs it."""
    DB = {"appstream-glib": pkg(required=["gdk-pixbuf"]),
          "gdk-pixbuf": pkg(required=["glib2"], recommended=["glycin"]),
          "glycin": pkg(required=["bubblewrap"], rebuilds=["gdk-pixbuf"]),
          "glib2": pkg(), "bubblewrap": pkg()}

    def installed(self, **marks) -> dict:
        return {n: {"version": "1.0", "dependencies": self.DB[n]["meta"]["dependencies"],
                    **({"needs_rebuild": marks[n]} if n in marks else {})}
                for n in ("gdk-pixbuf", "glycin", "glib2", "bubblewrap")}

    def test_marked_dependency_rebuilt_first(self):
        plan = plan_for(self.DB, ["appstream-glib"], self.installed(**{"gdk-pixbuf": ["glycin"]}))
        self.assertTrue(plan.ok)
        self.assertEqual(plan.order, ["gdk-pixbuf", "appstream-glib"])
        self.assertIn("rebuilt, marked since glycin was installed", plan.reason["gdk-pixbuf"])
        self.assertNotIn("gdk-pixbuf", plan.installed)

    def test_unmarked_dependency_left_alone(self):
        plan = plan_for(self.DB, ["appstream-glib"], self.installed())
        self.assertEqual(plan.order, ["appstream-glib"])
        self.assertIn("gdk-pixbuf", plan.installed)

    def test_marked_package_the_plan_does_not_need(self):
        db = {**self.DB, "other": pkg(required=["glib2"])}
        plan = plan_for(db, ["other"], self.installed(**{"gdk-pixbuf": ["glycin"]}))
        self.assertEqual(plan.order, ["other"])


class MarkedOptional(unittest.TestCase):
    """An installed, marked package that a planned one can use without pulling it
    in comes first, since its build finds it: after Python, markdown before glib2
    (gobject-introspection's g-ir-doc-tool is only built when markdown loads)."""
    DB = {"glib2": pkg(optional=["markdown", "gi-docgen", "bindfs", "sysprof", "gjs"]),
          "markdown": pkg(), "gi-docgen": pkg(), "bindfs": pkg(), "sysprof": pkg(),
          "gjs": pkg(required=["glib2"]), "lxml": pkg(recommended=["cython"]), "cython": pkg()}

    def installed(self, *names, **marks) -> dict:
        return {n: {"version": "1.0", **({"needs_rebuild": marks[n]} if n in marks else {})}
                for n in [*names, *marks]}

    def test_rebuilt_first(self):
        # gi-docgen: a documentation tool; bindfs: not marked; sysprof: not installed
        plan = plan_for(self.DB, ["glib2"], self.installed("bindfs", glib2=["Python"], markdown=["Python"],
                                                           **{"gi-docgen": ["Python"]}))
        self.assertTrue(plan.ok)
        self.assertEqual(plan.order, ["markdown", "glib2"])
        self.assertEqual(plan.reason["markdown"],
                         "optional (installed) by glib2; rebuilt, marked since Python was installed")

    def test_not_one_left_out(self):
        plan = plan_for(self.DB, ["glib2"], self.installed(glib2=["Python"], markdown=["Python"]),
                        without=frozenset({"markdown"}))
        self.assertEqual(plan.order, ["glib2"])

    def test_not_where_it_closes_a_cycle(self):
        # gjs needs glib2, which can use gjs: gjs comes after it, as without the mark
        plan = plan_for(self.DB, ["glib2", "gjs"], self.installed(glib2=["Python"], gjs=["Python"]))
        self.assertTrue(plan.ok)
        self.assertEqual(plan.order, ["glib2", "gjs"])

    def test_recommended_without_recommended(self):
        plan = plan_for(self.DB, ["lxml"], self.installed(cython=["Python"]), recommended=False)
        self.assertEqual(plan.order, ["cython", "lxml"])


class Upgrade(unittest.TestCase):
    """--upgrade: the requested packages installed with an older version are built,
    after those of them they need; without it, an installed one isn't."""
    DB = {"meson": pkg(required=["ninja"], version="1.12.1"), "ninja": pkg(version="1.13.2"),
          "zstd": pkg(version="1.6.0"), "gawk": pkg(version="5.4.1")}
    INSTALLED = {"meson": {"version": "1.12.0"}, "ninja": {"version": "1.13.1"}, "zstd": {"version": "1.6.0"},
                 "gawk": {"version": "5.4.2"}}

    def test_upgrade(self):
        # zstd: up to date; gawk: install_db's is older
        plan = plan_for(self.DB, ["meson", "ninja", "zstd", "gawk"], dict(self.INSTALLED), upgrade=True)
        self.assertTrue(plan.ok)
        self.assertEqual(plan.order, ["ninja", "meson"])
        self.assertEqual(plan.reason["meson"], "requested; upgraded from 1.12.0")
        self.assertEqual(plan.reason["ninja"], "required by meson; upgraded from 1.13.1")
        self.assertIn("zstd", plan.installed)
        self.assertIn("gawk", plan.installed)

    def test_without_upgrade(self):
        plan = plan_for(self.DB, ["meson"], dict(self.INSTALLED))
        self.assertEqual(plan.order, [])
        self.assertEqual(plan.outdated["meson"], ("1.12.0", "1.12.1"))

    def test_through_installed_packages(self):
        # lfs_db's chain: openssl requires gzip (installed, up to date), which
        # requires zlib: zlib's upgrade comes first, though not asked for first
        db = {"openssl": pkg(required=["gzip"], version="4.1.1"), "gzip": pkg(required=["zlib"]),
              "zlib": pkg(version="1.4")}
        installed = {"openssl": {"version": "4.0.3"}, "gzip": {"version": "1.0"}, "zlib": {"version": "1.3.2"}}
        plan = plan_for(db, ["openssl", "zlib"], installed, upgrade=True)
        self.assertEqual(plan.order, ["zlib", "openssl"])
        plan = plan_for(db, ["openssl", "zlib"], installed)
        self.assertEqual(plan.order, [])

    def test_only_the_requested(self):
        # ninja is outdated, but not requested: meson's upgrade uses it as it is
        plan = plan_for(self.DB, ["meson"], dict(self.INSTALLED), upgrade=True)
        self.assertEqual(plan.order, ["meson"])


class OtherDatabaseMarks(unittest.TestCase):
    """Packages marked for a rebuild that another database has (lfs_db's meson after
    Python) are named in the plan: no plan here rebuilds them."""
    def test_named(self):
        installed = {
            "meson": {"version": "1.12.0", "needs_rebuild": ["Python"], "installed": {"db": "lfs_db"}},
            "setuptools": {"version": "84", "needs_rebuild": ["Python"], "installed": {"db": "lfs_db"}},
            "nano": {"version": "8", "installed": {"db": "lfs_db"}},  # not marked
            "glib2": {"version": "1.0", "needs_rebuild": ["x"], "installed": {"db": "install_db"}},
            # marked, from another database, but this one has it too: a plan here rebuilds it
            "systemd": {"version": "1.0", "needs_rebuild": ["linux-pam"], "installed": {"db": "lfs_db"}},
        }
        db = {"a": pkg(required=["glib2"]), "glib2": pkg(), "systemd": pkg()}
        with FakeDB(db):
            plan = deps.resolve(["a"], installed)
            out = io.StringIO()
            with redirect_stdout(out):
                deps.print_plan(["a"], plan)
        self.assertEqual(plan.other_marks, {"lfs_db": {"meson": ["Python"], "setuptools": ["Python"]}})
        self.assertIn("note: marked for a rebuild in lfs_db, which a plan here can't rebuild: meson, setuptools "
                      "(since Python was installed)", out.getvalue())
        self.assertIn("sol-pkg --db lfs_db install --with-deps meson setuptools", out.getvalue())

    def test_record_without_its_database(self):
        # recorded before records named their database: the database that has it
        installed = {"meson": {"version": "1.12.0", "needs_rebuild": ["Python"], "installed": {}},
                     "gone": {"version": "1", "needs_rebuild": ["Python"], "installed": {}}}  # in none
        with FakeDB({"a": pkg()}) as fake:
            lfs = fake.root.parent / "lfs_db"
            (lfs / "cat").mkdir(parents=True)
            (lfs / "cat" / "meson.json").write_text(json.dumps(pkg()))
            plan = deps.resolve(["a"], installed)
        self.assertEqual(plan.other_marks, {"lfs_db": {"meson": ["Python"]}})


class Provides(unittest.TestCase):
    """meta.provides: plasma-all's loop builds plasma-activities, which kio-extras
    requires; with plasma-all installed or planned first, it isn't built again."""
    DB = {"plasma-all": pkg(required=["frameworks6"]), "frameworks6": pkg(),
          "plasma-activities": pkg(required=["frameworks6"]),
          "kio-extras": pkg(required=["plasma-activities", "frameworks6"])}
    DB["plasma-all"]["meta"]["provides"] = ["plasma-activities"]

    def installed(self, *names) -> dict:
        return {n: {"version": "1.0", "dependencies": self.DB[n]["meta"]["dependencies"]} for n in names}

    def test_provider_installed(self):
        plan = plan_for(self.DB, ["kio-extras"], self.installed("frameworks6", "plasma-all"))
        self.assertEqual(plan.order, ["kio-extras"])
        self.assertEqual(plan.provided, {"plasma-activities": "plasma-all"})
        self.assertIn("plasma-activities", plan.installed)

    def test_provider_earlier_in_the_plan(self):
        plan = plan_for(self.DB, ["plasma-all", "kio-extras"], self.installed("frameworks6"))
        self.assertEqual(plan.order, ["plasma-all", "kio-extras"])
        self.assertEqual(plan.provided, {"plasma-activities": "plasma-all (earlier in this plan)"})

    def test_the_summary(self):
        # one provided by a package of this plan isn't installed; requested ones that are, are named
        import contextlib, io
        plan = plan_for(self.DB, ["plasma-all", "kio-extras", "frameworks6"], self.installed("frameworks6"))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            deps.print_plan(["plasma-all", "kio-extras", "frameworks6"], plan)
        text = out.getvalue()
        self.assertNotIn("Already installed", text)
        self.assertIn("Requested, already installed (1): frameworks6 (not built again; install it without", text)

    def test_without_the_provider_it_is_built(self):
        plan = plan_for(self.DB, ["kio-extras"], self.installed("frameworks6"))
        self.assertEqual(plan.order, ["plasma-activities", "kio-extras"])
        self.assertEqual(plan.provided, {})


class RealDatabase(unittest.TestCase):
    def test_gdk_pixbuf_gets_glycin_and_a_rebuild(self):
        """Regression: glycin must be pulled in for gdk-pixbuf, which loads no
        images without it, and gdk-pixbuf rebuilt after it."""
        plan = deps.resolve(["gdk-pixbuf"], {})
        self.assertIn("glycin", plan.order)
        self.assertLess(plan.order.index("gdk-pixbuf"), plan.order.index("glycin"))
        self.assertIn("gdk-pixbuf", plan.rebuilds.get("glycin", []))

    def test_xmlcatalog_is_there_for_the_stylesheets(self):
        # their install steps run libxml2's xmlcatalog, which the book calls a runtime dependency
        for name in ("docbook-xsl", "docbook-xsl-ns"):
            order = deps.resolve([name], {}).order
            self.assertLess(order.index("libxml2"), order.index(name))


if __name__ == "__main__":
    unittest.main()


class Downgrades(unittest.TestCase):
    def test_compare_versions(self):
        from packages import compare_versions
        for older, newer in (("6.9.2", "6.10.1"), ("1.7.2", "1.7.10"), ("10.2", "10.2p1"), ("1.0rc1", "1.0"),
                             ("1.0rc1", "1.0.1"), ("1.0b1", "1.0b2"), ("0.2.0", "0.3.0"), ("3.0.0-beta1", "3.0.0"),
                             ("1.0rc1", "1.0p1"), ("1.0.1", "1.0p1"),
                             ("13.1", "r13.1-53"), ("r13.1-53", "r13.1-973"), ("r13.1-973", "13.2"),
                             ("r13.1-973", "14.0")):
            self.assertEqual((compare_versions(older, newer), compare_versions(newer, older)), (-1, 1),
                             f"{older} < {newer}")
        self.assertEqual(compare_versions("2.44", "2.44"), 0)
        self.assertEqual(compare_versions("13.1", "r13.1"), 0)

    def test_no_rebuild_of_a_package_still_to_come(self):
        # lib is built after tool anyway: it isn't rebuilt first as well
        db = {"app": pkg(["lib"]), "lib": pkg(["tool"]), "tool": pkg(rebuilds=["lib"])}
        old = {"lib": {"version": "0.9"}}
        plan = plan_for(db, ["app", "lib"], old, upgrade=True)
        self.assertEqual(plan.order, ["tool", "lib", "app"])
        self.assertEqual((plan.rebuilds, plan.marks), ({}, {}))

    def test_a_rebuild_that_would_downgrade(self):
        # lib 2.0 is installed (from a newer release than the database knows), install_db has 1.0
        db = {"app": pkg(rebuilds=["lib"]), "lib": pkg(version="1.0")}
        plan = plan_for(db, ["app"], {"lib": {"version": "2.0"}}, rebuild_installed=True)
        self.assertEqual(plan.rebuilds, {"app": ["lib"]})
        self.assertEqual(plan.downgrades, {"lib": ("2.0", "1.0")})
        out = io.StringIO()
        with FakeDB(db), redirect_stdout(out):
            deps.print_plan(["app"], plan)
        self.assertIn("DOWNGRADE: lib 2.0 is installed, and install_db has the older 1.0", out.getvalue())
        out = io.StringIO()
        with FakeDB(db, "lfs_tools_db"), redirect_stdout(out):  # named after the database in use
            deps.print_plan(["app"], plan)
            self.assertEqual(settings.get().db_label, "lfs_tools_db")
        self.assertIn("DOWNGRADE: lib 2.0 is installed, and lfs_tools_db has the older 1.0", out.getvalue())
        # a newer one in install_db is an update, not a downgrade
        self.assertEqual(plan_for(db, ["app"], {"lib": {"version": "0.9"}}, rebuild_installed=True).downgrades, {})

    def test_deps_without_install_records(self):
        """sol-pkg --db lfs_db deps sol-release in a fresh chroot, before the first
        install creates installed.json: plans as if nothing is installed, without
        creating it, unless records look lost or --installed names a missing file."""
        import tempfile
        from contextlib import redirect_stderr
        db = {"sol-release": pkg(["e2fsprogs"]), "e2fsprogs": pkg()}
        with tempfile.TemporaryDirectory() as d, FakeDB(db):
            state = Path(d) / "state"
            out, err = io.StringIO(), io.StringIO()
            with settings.override(state_dir=state), redirect_stdout(out), redirect_stderr(err):
                rc = deps.main(["sol-release", "--no-config"])
            self.assertEqual(rc, 0, err.getvalue())
            self.assertIn("planned as if nothing is installed", out.getvalue())
            self.assertIn("e2fsprogs", out.getvalue())
            self.assertIn("sol-release", out.getvalue())
            self.assertFalse((state / "installed.json").exists())

            # missing --installed FILE is still an error
            err = io.StringIO()
            with settings.override(state_dir=state), redirect_stderr(err):
                rc = deps.main(["sol-release", "--no-config", "--installed", str(Path(d) / "nope.json")])
            self.assertEqual(rc, 1)
            self.assertIn("does not exist", err.getvalue())

            # lost records (file lists without installed.json) are still an error
            (state / "files").mkdir(parents=True)
            (state / "files" / "e2fsprogs.list").write_text("/usr/sbin/mke2fs\n")
            err = io.StringIO()
            with settings.override(state_dir=state), redirect_stderr(err):
                rc = deps.main(["sol-release", "--no-config"])
            self.assertEqual(rc, 1)
            self.assertIn("file lists of installed packages", err.getvalue())
