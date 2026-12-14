"""kernel.py (sol-pkg kernel): the kernel options packages need, checked against a
kernel configuration; dev/kernel_menus.py, which finds them in the menus; and the
"kernel" lists the importer drafts and bookdiff compares."""
import contextlib
import gzip
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "lib"), str(ROOT / "dev")]

import kernel  # noqa: E402
import settings as st  # noqa: E402

MENUS = {
    "NAMESPACES": {"prompt": "Namespaces support", "type": "bool", "path": ["General setup"], "pos": 1,
                   "submenu": True},
    "USER_NS": {"prompt": "User namespace", "type": "bool", "path": ["General setup", "NAMESPACES"], "pos": 2},
    "PID_NS": {"prompt": "PID Namespaces", "type": "bool", "path": ["General setup", "NAMESPACES"], "pos": 3},
    "PARTITION_ADVANCED": {"prompt": "Advanced partition selection", "type": "bool", "path": ["Partition Types"],
                           "pos": 4},
    "EFI_PARTITION": {"prompt": "EFI GUID Partition support", "type": "bool",
                      "path": ["Partition Types", "PARTITION_ADVANCED"], "pos": 5,
                      "visible_if": "PARTITION_ADVANCED"},
    "DRM": {"prompt": "Direct Rendering Manager", "type": "tristate", "path": ["Device Drivers"], "pos": 6},
    "DRM_AMDGPU": {"prompt": "AMD GPU", "type": "tristate", "path": ["Device Drivers", "DRM"], "pos": 7},
    "DRM_I915": {"prompt": "Intel Graphics", "type": "tristate", "path": ["Device Drivers", "DRM"], "pos": 8},
    "FUSE_FS": {"prompt": "FUSE support", "type": "tristate", "path": ["File systems"], "pos": 9},
    "CUSE": {"prompt": "Character device in Userspace", "type": "tristate", "path": ["File systems", "FUSE_FS"],
             "pos": 10},
    "LSM": {"prompt": "Ordered list of enabled LSMs", "type": "string", "path": ["Security options"], "pos": 11},
    "WERROR": {"prompt": "Warnings as errors", "type": "bool", "path": ["General setup"], "pos": 0},
}


def need(config, who="p", label="", **group):
    return kernel.Need(who, {"for": "x", "config": config, **group}, label)


class Values(unittest.TestCase):
    def test_satisfied(self):
        s = kernel.satisfied
        self.assertTrue(s("y", "y") and s("m", "m") and s("y/m", "m") and s("y/m", "y"))
        self.assertFalse(s("y", "m") or s("m", "y") or s("y/m", None) or s("y/m", "n"))
        self.assertTrue(s("n", None) and s("n", "n"))
        self.assertFalse(s("n", "y"))
        self.assertTrue(s("=*", "*") and s("has:landlock", "lockdown,landlock,yama"))
        self.assertFalse(s("=*", "") or s("has:landlock", "lockdown,yama") or s("has:landlock", None))

    def test_read_config(self):
        text = ('CONFIG_FUSE_FS=y\nCONFIG_CUSE=m\n# CONFIG_WERROR is not set\nCONFIG_LSM="landlock,yama"\n'
                'CONFIG_NR_CPUS=64\n# a comment\n')
        with tempfile.TemporaryDirectory() as d:
            Path(d, ".config").write_text(text)
            Path(d, "config.gz").write_bytes(gzip.compress(text.encode()))
            want = {"FUSE_FS": "y", "CUSE": "m", "WERROR": "n", "LSM": "landlock,yama", "NR_CPUS": "64"}
            self.assertEqual(kernel.read_config(Path(d, ".config")), want)
            self.assertEqual(kernel.read_config(Path(d)), want)  # a kernel tree: its .config
            self.assertEqual(kernel.read_config(Path(d, "config.gz")), want)
            # the LFS chroot's Python has no zlib, so no gzip module: gzip -dc reads it
            with mock.patch.dict(sys.modules, {"gzip": None}):
                self.assertEqual(kernel.read_config(Path(d, "config.gz")), want)


class Applies(unittest.TestCase):
    def test_tags(self):
        ctx = kernel.Context(tests=False, options={"landlock": True}, present={"python-dbusmock"})
        a = kernel.applies
        self.assertEqual(a({"when": "test"}, ctx, None), (False, "tests not run"))
        self.assertEqual(a({"when": "opt:landlock"}, ctx, None), (True, "option landlock"))
        self.assertEqual(a({"when": "opt-not:landlock"}, ctx, None), (False, "option landlock on"))
        self.assertEqual(a({"when": "opt:other"}, ctx, None), (False, "option other off"))
        self.assertEqual(a({"when": "if:python-dbusmock"}, ctx, None), (True, "with python-dbusmock"))
        self.assertEqual(a({"when": "if-not:python-dbusmock"}, ctx, None)[0], False)
        # kernel:SYMBOL: only when the configuration has it; without one, shown with the condition
        self.assertEqual(a({"when": "kernel:DRM_AMDGPU"}, ctx, {"DRM_AMDGPU": "m"}), (True, "if DRM_AMDGPU is set"))
        self.assertEqual(a({"when": "kernel:DRM_AMDGPU"}, ctx, {}), (False, "DRM_AMDGPU not set"))
        self.assertEqual(a({"when": "kernel:DRM_AMDGPU"}, ctx, None), (True, "if DRM_AMDGPU is set"))
        self.assertEqual(a({"any": True}, ctx, None), (True, "one of"))
        # --all: everything applies
        self.assertTrue(a({"when": "test,opt:other"}, kernel.Context(everything=True), {})[0])


class Report(unittest.TestCase):
    def report(self, needs, config, missing_only=False):
        lines, unmet = kernel.report(needs, MENUS, config, missing_only)
        return "\n".join(lines), unmet

    def test_tree_and_status(self):
        out, unmet = self.report([need({"FUSE_FS": "y/m"}, "fuse"), need({"CUSE": "y/m"}, "fuse", "tests")],
                                 {"FUSE_FS": "y"})
        self.assertIn("File systems --->", out)
        self.assertRegex(out, r"\n  <\*/M> FUSE support +\[FUSE_FS\] +ok \(y\) +fuse\n")
        self.assertRegex(out, r"\n    <\*/M> Character device in Userspace +\[CUSE\] +MISSING \(absent\) +fuse \(tests\)")
        self.assertEqual([n.who for n in unmet], ["fuse"])

    def test_a_menu_symbol_above_is_needed_too(self):
        out, unmet = self.report([need({"USER_NS": "y"}, "bubblewrap")], {})
        self.assertRegex(out, r"\[\*\] Namespaces support ---> +\[NAMESPACES\] +MISSING \(absent\)")

    def test_but_not_one_that_only_shows_it(self):
        # EFI_PARTITION is on, and only shown, with PARTITION_ADVANCED: that isn't needed
        out, unmet = self.report([need({"EFI_PARTITION": "y"}, "LFS")], {"EFI_PARTITION": "y"})
        self.assertRegex(out, r"Advanced partition selection +\[PARTITION_ADVANCED\] +\(absent\)\n")
        self.assertEqual(unmet, [])

    def test_any_and_optional(self):
        gpus = need({"DRM_AMDGPU": "y/m", "DRM_I915": "y/m"}, "mesa", "one of", any=True)
        out, unmet = self.report([gpus], {"DRM_I915": "m"})
        self.assertEqual(unmet, [])
        self.assertRegex(out, r"< /\*/M> AMD GPU +\[DRM_AMDGPU\] +- \(absent\)")
        out, unmet = self.report([gpus], {})
        self.assertEqual(len(unmet), 1)
        self.assertIn("DRM_AMDGPU MISSING or DRM_I915 MISSING", out)
        # optional: shown, but not missing
        out, unmet = self.report([need({"PID_NS": "y"}, "q", "optional", optional=True)], {})
        self.assertEqual(unmet, [])

    def test_off_and_strings(self):
        out, unmet = self.report([need({"WERROR": "n", "LSM": "has:landlock"}, "LFS")],
                                 {"WERROR": "y", "LSM": "yama"})
        self.assertRegex(out, r"\[ \] Warnings as errors +\[WERROR\] +SET \(y\)")
        self.assertRegex(out, r"\(landlock\) Ordered list of enabled LSMs +\[LSM\] +MISSING \(\"yama\"\)")
        self.assertIn("WERROR=n SET, LSM has landlock MISSING", out)

    def test_missing_only(self):
        needs = [need({"FUSE_FS": "y/m"}, "fuse"), need({"USER_NS": "y"}, "bubblewrap")]
        out, _ = self.report(needs, {"FUSE_FS": "m", "NAMESPACES": "y"}, missing_only=True)
        self.assertNotIn("FUSE_FS", out)
        self.assertIn("[USER_NS]", out)
        self.assertIn("[NAMESPACES]", out)  # the menu it is in, for finding it

    def test_a_symbol_kernel_json_lacks(self):
        # a package newer than the database's kernel.json: shown, not a crash
        out, unmet = self.report([need({"NEW_THING": "y/m"}, "p")], {"NEW_THING": "m"})
        self.assertRegex(out, r"^<\*/M> \(not in kernel.json: its menu isn't known\) +\[NEW_THING\] +ok \(m\)")

    def test_unchecked(self):
        out, unmet = self.report([need({"FUSE_FS": "y/m"}, "fuse")], None)
        self.assertRegex(out, r"<\*/M> FUSE support +\[FUSE_FS\] +fuse\n")
        self.assertEqual(unmet, [])


class Validate(unittest.TestCase):
    def errors(self, groups, options=frozenset({"landlock"})):
        errors, warnings = [], []
        kernel.check_groups("[p] kernel", groups, MENUS, set(options), {"glibc"}, errors, warnings)
        return errors + warnings

    def test_good(self):
        self.assertEqual(self.errors([{"for": "x", "config": {"FUSE_FS": "y/m"}},
                                      {"for": "y", "when": "test,opt:landlock,kernel:DRM,if:glibc",
                                       "any": True, "config": {"DRM_AMDGPU": "m", "DRM_I915": "y/m"}},
                                      {"for": "z", "optional": True, "config": {"LSM": "has:landlock",
                                                                                "WERROR": "n"}}]), [])

    def test_bad(self):
        def one(group, expect):
            errs = self.errors([group])
            self.assertTrue(any(expect in e for e in errs), (expect, errs))
        one({"for": "x", "config": {"CONFIG_FUSE_FS": "y"}}, "leave out CONFIG_")
        one({"for": "x", "config": {"NOT_THERE": "y"}}, "not in kernel.json's menus")
        one({"for": "x", "config": {"FUSE_FS": "yes"}}, "is not a value")
        one({"for": "x", "config": {}}, "'config' maps kernel symbols")
        one({"config": {"FUSE_FS": "y"}}, "'for' says what")
        one({"for": "x", "any": True, "config": {"FUSE_FS": "y"}}, "two or more")
        one({"for": "x", "when": "opt:nope", "config": {"FUSE_FS": "y"}}, "has no option 'nope'")
        one({"for": "x", "when": "sometimes", "config": {"FUSE_FS": "y"}}, "unknown 'when' tag")
        one({"for": "x", "when": "if:nopkg", "config": {"FUSE_FS": "y"}}, "not in the database")
        one({"for": "x", "config": {"FUSE_FS": "y"}, "why": "x"}, "unknown key 'why'")

    def test_the_databases(self):
        # every symbol the packages and the LFS lists name is in their database's menus
        for db in ("install_db", "lfs_db", "lfs_tools_db"):
            errors, warnings = [], []
            kernel.check_table(ROOT / "db" / db, set(), errors, warnings)
            self.assertEqual(errors, [], db)


class TempDB(unittest.TestCase):
    """A database of its own: fuse (FUSE_FS; CUSE for its tests) and plain (none);
    self.config has FUSE_FS=m."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.db = d / "db" / "test_db"
        (self.db / "cat").mkdir(parents=True)
        base = {"download": [], "dl_size": 0, "inst_size": 0, "sbu": 1, "meta": {
            "version": "1", "dependencies": {"required": [], "recommended": [], "optional": []}}}
        (self.db / "cat" / "fuse.json").write_text(json.dumps({
            **base, "installation": ["user: make", "user[test]: make check"],
            "kernel": [{"for": "mounting", "config": {"FUSE_FS": "y/m"}},
                       {"for": "test_cuse", "when": "test", "config": {"FUSE_FS": "y/m", "CUSE": "y/m"}}]}))
        (self.db / "cat" / "plain.json").write_text(json.dumps({**base, "installation": ["user: make"]}))
        (self.db / "kernel.json").write_text(kernel.dump_table({"system": [
            {"for": "booting", "config": {"WERROR": "n"}}], "menus": MENUS}))
        self.config = d / ".config"
        self.config.write_text("CONFIG_FUSE_FS=m\n")
        state = d / "state"
        state.mkdir()
        self.ctx = st.override(db_root=self.db, state_dir=state)
        self.ctx.__enter__()

    def tearDown(self):
        self.ctx.__exit__(None, None, None)
        self.tmp.cleanup()


class Command(TempDB):
    """sol-pkg kernel."""

    def run_(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = kernel.main([*args, "--no-config"])
        return code, out.getvalue()

    def test_check(self):
        code, out = self.run_("fuse", "--config", str(self.config))
        self.assertEqual(code, 1)
        self.assertIn(f"Checked against {self.config}.", out)
        self.assertIn("Missing: CUSE (fuse, tests)", out)
        self.assertIn("/ searches for a symbol", out)
        code, out = self.run_("fuse", "--config", str(self.config), "--skip-tests")
        self.assertEqual(code, 0)
        self.assertIn("Not needed here: fuse (tests not run)", out)
        self.assertIn("Everything needed is set.", out)

    def test_no_check(self):
        code, out = self.run_("fuse", "--no-check")
        self.assertEqual(code, 0)
        self.assertIn("Not checked (--no-check).", out)
        self.assertIn("[CUSE]", out)

    def test_nothing_recorded(self):
        code, out = self.run_("plain", "--no-check")
        self.assertEqual((code, "None recorded." in out), (0, True))

    def test_all_and_the_databases_own_list(self):
        code, out = self.run_("--all", "--config", str(self.config))
        self.assertIn("test_db: booting", out)
        self.assertIn("fuse, tests: test_cuse", out)

    def test_usage(self):
        self.assertEqual(self.run_()[0], 2)
        self.assertEqual(self.run_("fuse", "--all")[0], 2)
        self.assertEqual(self.run_("--system", "--with-deps")[0], 2)
        self.assertEqual(self.run_("nope")[0], 1)

    def test_fragment(self):
        code, out = self.run_("fuse", "--config", str(self.config), "--fragment")
        self.assertEqual(code, 0)   # not 1 for the missing CUSE: the output is the point
        self.assertTrue(out.startswith("# Kernel options for fuse, from sol-pkg kernel --fragment (checked"), out)
        self.assertIn("scripts/kconfig/merge_config.sh -m .config FILE && make olddefconfig", out)
        self.assertIn("\nCONFIG_FUSE_FS=m\n", out)   # what the configuration has
        self.assertIn("\nCONFIG_CUSE=m\n", out)
        code, out = self.run_("fuse", "--config", str(self.config), "--fragment", "--missing")
        self.assertNotIn("CONFIG_FUSE_FS", out)
        self.assertIn("\nCONFIG_CUSE=m\n", out)
        code, out = self.run_("fuse", "--config", str(self.config), "--fragment", "--skip-tests", "--missing")
        self.assertIn("# Not needed here: fuse (tests not run)", out)
        self.assertIn("# The configuration has every one of them.", out)


class Fragment(unittest.TestCase):
    """--fragment: the lines to merge into a .config."""

    def lines(self, groups, config=None, missing_only=False, ctx=None):
        needs, _ = kernel.collect([("p", groups, ctx or kernel.Context())], config)
        return kernel.fragment(needs, MENUS, config, missing_only)

    def settings(self, *args, **kw):
        return [ln for ln in self.lines(*args, **kw) if ln.startswith("CONFIG_") or ln.endswith(" is not set")]

    def test_values(self):
        g = [{"for": "x", "config": {"FUSE_FS": "y/m", "USER_NS": "y/m", "WERROR": "n", "LSM": "has:landlock",
                                     "DRM_AMDGPU": "m"}}]
        # without a configuration: a tristate is a module, a bool built in; the menus above
        # them are set (NAMESPACES), not the one that only shows a prompt
        self.assertEqual(self.settings(g), ["# CONFIG_WERROR is not set", "CONFIG_NAMESPACES=y", "CONFIG_USER_NS=y",
                                            "CONFIG_DRM=m", "CONFIG_DRM_AMDGPU=m", "CONFIG_FUSE_FS=m"])
        self.assertIn("# - p: LSM has to include landlock: add it to its list", "\n".join(self.lines(g)))
        # with one: what it has, and the list with the word added
        config = {"FUSE_FS": "y", "LSM": "lockdown,yama", "MODULES": "y"}
        self.assertIn("CONFIG_FUSE_FS=y", self.settings(g, config))
        self.assertIn('CONFIG_LSM="lockdown,yama,landlock"', self.settings(g, config))
        # a tristate built in makes the one above it built in; without modules all are
        self.assertEqual(self.settings([{"for": "x", "config": {"CUSE": "y"}}]), ["CONFIG_FUSE_FS=y", "CONFIG_CUSE=y"])
        self.assertEqual(self.settings([{"for": "x", "config": {"CUSE": "y/m"}}], {"MODULES": "n"}),
                         ["CONFIG_FUSE_FS=y", "CONFIG_CUSE=y"])
        self.assertEqual(self.settings([{"for": "x", "config": {"LSM": '=a "b"'}}]), ['CONFIG_LSM="a \\"b\\""'])

    def test_missing_only(self):
        g = [{"for": "x", "config": {"FUSE_FS": "y/m", "CUSE": "y/m", "WERROR": "n"}}]
        self.assertEqual(self.settings(g, {"FUSE_FS": "m", "MODULES": "y"}, missing_only=True), ["CONFIG_CUSE=m"])

    def test_choices_are_comments(self):
        g = [{"for": "your GPU's driver", "any": True, "config": {"DRM_AMDGPU": "y/m", "DRM_I915": "y/m"}},
             {"for": "extra", "optional": True, "config": {"CUSE": "m"}},
             {"for": "the driver's own", "when": "kernel:DRM_AMDGPU", "config": {"PID_NS": "y"}}]
        self.assertEqual(self.settings(g), [])   # without a configuration DRM_AMDGPU isn't switched on
        text = "\n".join(self.lines(g))
        self.assertIn("# - p: your GPU's driver: one of DRM_AMDGPU, DRM_I915", text)
        self.assertIn("# - p, optional: extra: CUSE=m", text)
        self.assertIn("# - p, if DRM_AMDGPU is set: the driver's own: PID_NS=y", text)
        # the configuration has the driver: what it needs then is set, and one of them is
        config = {"DRM_AMDGPU": "m", "MODULES": "y"}
        self.assertEqual(self.settings(g, config), ["CONFIG_NAMESPACES=y", "CONFIG_PID_NS=y"])
        self.assertNotIn("one of", "\n".join(self.lines(g, config)))

    def test_no_comment_looks_like_a_setting(self):
        """merge_config.sh takes `# CONFIG_X ...` for a setting of X, and drops the .config's."""
        g = [{"for": "CONFIG_FUSE_FS " * 20, "config": {"FUSE_FS": "y/m", "WERROR": "n"}},
             {"for": "CONFIG_CUSE", "optional": True, "config": {"CUSE": "y"}}]
        settings = set(self.settings(g))
        for ln in self.lines(g):
            if ln.startswith("# CONFIG_"):
                self.assertIn(ln, settings)


class Notes(unittest.TestCase):
    """The notes plans and installs print: what the running kernel lacks."""

    def notes(self, sources, config, **kw):
        return kernel.notes([(w, gs, ctx or kernel.Context()) for w, gs, ctx in sources], config=config, **kw)

    def test_what_is_missing(self):
        fuse = [{"for": "mounting", "config": {"FUSE_FS": "y/m"}},
                {"for": "test_cuse", "when": "test", "config": {"FUSE_FS": "y/m", "CUSE": "y/m", "LSM": "has:bpf"}}]
        mesa = [{"for": "your GPU's driver", "any": True, "config": {"DRM_AMDGPU": "y/m", "DRM_I915": "y/m"}},
                {"for": "UDMABUF", "optional": True, "config": {"UDMABUF": "y"}},
                {"for": "the Xe driver", "when": "kernel:DRM_XE", "config": {"DRM_XE_FORCE_PROBE": "=*"}}]
        out = self.notes([("fuse", fuse, None), ("mesa", mesa, None)],
                         {"FUSE_FS": "m", "LSM": "landlock", "DRM_XE": "m"})
        self.assertEqual(out, [
            "note: the running kernel lacks CUSE, LSM has bpf (fuse, tests)",
            "note: the running kernel lacks DRM_AMDGPU or DRM_I915 (mesa)",
            'note: the running kernel lacks DRM_XE_FORCE_PROBE="*" (mesa, if DRM_XE is set)',
            "note: and 1 optional kernel feature (mesa)",
            "note: `sol-pkg kernel fuse mesa --missing` shows where they are in menuconfig"])
        # only what applies: no tests, no Xe
        out = self.notes([("fuse", fuse, kernel.Context(tests=False)), ("mesa", mesa, None)],
                         {"FUSE_FS": "m", "DRM_I915": "y", "UDMABUF": "m"})
        self.assertEqual(out[0], "note: the running kernel lacks 1 optional kernel feature (mesa)")
        self.assertEqual(len(out), 2)

    def test_quiet(self):
        fuse = [{"for": "mounting", "config": {"FUSE_FS": "y/m"}}]
        self.assertEqual(self.notes([("fuse", fuse, None)], {"FUSE_FS": "y"}), [])   # set
        self.assertEqual(kernel.notes([], config={}), [])                              # nothing needed
        with mock.patch.object(kernel, "running_config", return_value=None):            # nothing to check
            self.assertEqual(self.notes([("fuse", fuse, None)], None), [])
        with tempfile.TemporaryDirectory() as d:                                         # unreadable
            bad = Path(d, "config.gz")
            bad.write_bytes(b"\x1f\x8bnot gzip")
            with mock.patch.object(kernel, "running_config", return_value=bad):
                self.assertEqual(self.notes([("fuse", fuse, None)], None), [])

    def test_the_hint_decides_as_the_plan_did(self):
        args = kernel.hint_args(True, False, {"b", "a"}, {"tests": True, "docs": False}, True)
        self.assertEqual(args, (["--skip-tests", "--no-config", "--without", "a,b"],
                                ["--optional", "--opt", "tests,docs=off"]))
        fuse = [{"for": "mounting", "config": {"FUSE_FS": "y/m"}}]
        # --opt was for the named packages: passed on only when the hint names just those
        self.assertIn("`sol-pkg kernel fuse --skip-tests --no-config --without a,b --optional --opt tests,docs=off "
                      "--missing`", self.notes([("fuse", fuse, None)], {}, args=args, targets=["fuse"])[-1])
        self.assertIn("`sol-pkg kernel fuse --skip-tests --no-config --without a,b --missing`",
                      self.notes([("fuse", fuse, None)], {}, args=args, targets=["gnome"])[-1])


class PlanNotes(TempDB):
    """deps, install --with-deps and a single install print them."""

    def setUp(self):
        super().setUp()
        import deps
        import runner
        self.deps, self.runner = deps, runner
        (st.get().state_dir / "installed.json").write_text(json.dumps({"installed_groups": [],
                                                                       "installed_packages": {}}))
        self.enterContext(mock.patch.object(kernel, "running_config", return_value=self.config))

    def output(self, fn, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            fn(*args)
        return out.getvalue()

    LACKS = "note: the running kernel lacks CUSE (fuse, tests)"

    def test_deps(self):
        out = self.output(self.deps.main, ["fuse", "--no-config"])
        self.assertIn(f"{self.LACKS}\nnote: `sol-pkg kernel fuse --no-config --missing` shows where", out)
        self.assertNotIn("lacks", self.output(self.deps.main, ["fuse", "--no-config", "--skip-tests"]))
        # another system's plan: the running kernel isn't its
        out = self.output(self.deps.main, ["fuse", "--no-config", "--installed",
                                           str(st.get().state_dir / "installed.json")])
        self.assertNotIn("lacks", out)

    def test_install_with_deps(self):
        opts = self.runner.parse_args(["fuse", "--with-deps", "--dry-run", "--no-config"])
        self.assertIn(self.LACKS, self.output(self.runner.install_with_deps, opts))

    def test_one_package(self):
        def run(*args):
            with mock.patch.object(sys, "argv", ["runner.py", "fuse", "--dry-run", "--no-config", *args]):
                return self.output(self.runner.main)
        out = run()
        self.assertIn(f"{self.LACKS}\nnote: `sol-pkg kernel fuse --no-config --missing` shows where", out)
        self.assertNotIn("lacks", run("--skip-tests"))
        # one of a --with-deps run's packages: its plan said it
        with mock.patch.object(self.runner, "under_with_deps", return_value=True):
            self.assertNotIn("lacks", run())


class Menus(unittest.TestCase):
    """dev/kernel_menus.py: where menuconfig shows each option, from Kconfig."""

    def test_paths(self):
        import kernel_menus
        with tempfile.TemporaryDirectory() as d:
            t = Path(d)
            (t / "fs").mkdir()
            (t / "Kconfig").write_text(
                'mainmenu "Linux"\n'
                'menu "General setup"\n'
                'menuconfig NAMESPACES\n\tbool "Namespaces support"\n'
                'if NAMESPACES\n'
                'config USER_NS\n\tbool "User namespace"\n'
                'endif\n'
                'menuconfig EXPERT\n\tbool "Configure standard kernel features (expert users)"\n'
                'config TIMERFD\n\tbool "Enable timerfd() system call" if EXPERT\n\tdefault y\n'
                'endmenu\n'
                'source "fs/Kconfig"\n'
                'source "arch/arm/Kconfig"\n')
            (t / "fs" / "Kconfig").write_text(
                'menu "File systems"\n'
                'config FUSE_FS\n\ttristate "FUSE support"\n'
                'config CUSE\n\ttristate "Character device in Userspace"\n\tdepends on FUSE_FS\n'
                'config HIDDEN\n\tbool\n'
                'endmenu\n')
            kc = kernel_menus.Kconfig(t)
            menus = kc.menus({"USER_NS", "CUSE", "TIMERFD"})
            # with the symbols above them, in menuconfig's order
            self.assertEqual(list(menus), ["NAMESPACES", "USER_NS", "EXPERT", "TIMERFD", "FUSE_FS", "CUSE"])
            self.assertEqual(menus["USER_NS"]["path"], ["General setup", "NAMESPACES"])
            self.assertTrue(menus["NAMESPACES"]["submenu"])
            self.assertEqual(menus["CUSE"]["path"], ["File systems", "FUSE_FS"])
            self.assertEqual(menus["CUSE"]["type"], "tristate")
            # shown only with EXPERT (and on by default): EXPERT isn't needed for it
            self.assertEqual(menus["TIMERFD"]["path"], ["General setup", "EXPERT"])
            self.assertEqual(menus["TIMERFD"]["visible_if"], "EXPERT")
            self.assertNotIn("visible_if", menus["CUSE"])
            with self.assertRaises(KeyError):
                kc.menus({"HIDDEN"})  # no prompt: not something to set
            with self.assertRaises(KeyError):
                kc.menus({"NOT_THERE"})


class Drafts(unittest.TestCase):
    """The importer drafts "kernel" from a page's kernel configuration; bookdiff
    reports the options a book names that a package doesn't."""

    PAGE = ('<div class="kernel"><h2>Kernel Configuration</h2><p>Enable the following options:</p>'
            '<pre class="screen">File systems ---&gt;\n'
            '  &lt;*/M&gt; FUSE (Filesystem in Userspace) support            [FUSE_FS]\n'
            '  # a comment\n'
            '  &lt; /*/M&gt; Something for your hardware                    [HW_ONE]\n'
            '  [ ]   Debugging                                              [FUSE_DEBUG]\n'
            '  (landlock) Ordered list of enabled LSMs                      [LSM]\n'
            '  &lt;*&gt; A very long prompt that goes on\n'
            '                                                     ...  [LONG_ONE]</pre>'
            '<p>For running the tests:</p>'
            '<pre class="screen">  [*] Character device                                   [CUSE]</pre></div>')

    def test_draft(self):
        import blfs_import as b
        section = b.parse_html(self.PAGE).find("div", "kernel")
        self.assertEqual(b.kernel_groups(section), [
            {"for": "Enable the following options:",
             "config": {"FUSE_FS": "y/m", "FUSE_DEBUG": "n", "LSM": "=landlock", "LONG_ONE": "y"}},
            {"for": "Enable the following options: (marked as needed: one of them, or for some hardware)",
             "optional": True, "config": {"HW_ONE": "y/m"}},
            {"for": "For running the tests:", "when": "test", "config": {"CUSE": "y"}}])

    def test_bookdiff(self):
        import bookdiff
        draft = {"kernel": [{"for": "mounting", "config": {"FUSE_FS": "y/m", "CUSE": "y/m"}},
                            {"for": "pid", "config": {"PID_NS": "y"}}]}
        data = {"kernel": [{"for": "x", "config": {"FUSE_FS": "y"}},
                           {"for": "y", "when": "kernel:PID_NS", "config": {"NAMESPACES": "y"}}]}
        self.assertEqual([d.key for d in bookdiff.compare_kernel(data, draft)], ["kernel:CUSE"])


if __name__ == "__main__":
    unittest.main()
