"""validate_db.py: step syntax, single packages, the --summary grouping, and the
whole install_db (which must always validate without errors)."""
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "lib"), str(ROOT / "dev")]

import validate_db as v  # noqa: E402


def package(**over) -> dict:
    """A minimal valid package; keyword arguments replace top-level keys."""
    data = {
        "download": [{"urls": ["https://example.org/foo-{version}.tar.xz"],
                      "sums": {"md5sum": "0" * 32}}],
        "dl_size": 1.0,
        "inst_size": 2.0,
        "meta": {"version": "1.2.3",
                 "dependencies": {"required": [], "recommended": [], "optional": []}},
        "installation": ["user: ./configure --prefix=/usr", "user: make -j{build_jobs}",
                         "root: make install"],
    }
    data.update(over)
    return data


class StepSyntax(unittest.TestCase):
    def test_parse_step(self):
        self.assertEqual(v.parse_step("user: make"), ("user", [], "make"))
        self.assertEqual(v.parse_step("root[test,may-fail]: make check"),
                         ("root", ["test", "may-fail"], "make check"))
        role, tags, body = v.parse_step("root: cat > /etc/x << EOF\na\nEOF")
        self.assertEqual(body, "cat > /etc/x << EOF\na\nEOF")
        self.assertIsNone(v.parse_step("make install"))

    def test_conditional_tag(self):
        self.assertEqual(v.conditional_tag("if:glycin"), (True, "glycin"))
        self.assertEqual(v.conditional_tag("if-not:opencv"), (False, "opencv"))
        self.assertIsNone(v.conditional_tag("test"))


class ValidateItem(unittest.TestCase):
    def check(self, data: dict, known=frozenset()) -> tuple[list[str], list[str]]:
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "foo.json"
            p.write_text(json.dumps(data))
            errors, warnings = [], []
            v.validate_item("foo", p, set(known), errors, warnings)
            return errors, warnings

    def test_minimal_package_is_valid(self):
        self.assertEqual(self.check(package()), ([], []))

    def test_tags_may_name_another_databases_packages(self):
        """appstream's if:sol-release names an lfs_db package: no warning. A
        dependency on another database's package still warns (BLFS's gcc isn't
        lfs_db's), and so does a tag naming a package of none."""
        data = package(installation=["root[if:there]: true", "root[if-not:nowhere]: true"])
        data["meta"]["dependencies"]["optional"] = ["there"]
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "foo.json"
            p.write_text(json.dumps(data))
            errors, warnings = [], []
            v.validate_item("foo", p, set(), errors, warnings, other_packages={"there"})
        self.assertEqual(errors, [])
        self.assertEqual(warnings, [
            "[foo] installation[1]: 'if-not:nowhere' refers to a package not in the database or installed packages",
            "[foo] meta.dependencies.optional: 'there' is not in the database or installed packages"])

    def test_missing_required_key(self):
        data = package()
        del data["dl_size"]
        errors, _ = self.check(data)
        self.assertTrue(any("dl_size" in e for e in errors), errors)

    def test_review_key_from_importer_is_rejected(self):
        errors, _ = self.check(package(_review=["check this"]))
        self.assertTrue(any("_review" in e for e in errors), errors)

    def test_sbu_jobs(self):
        self.assertEqual(self.check(package(sbu=11, sbu_jobs=8)), ([], []))
        for data in (package(sbu=1, sbu_jobs=4), package(sbu_jobs=8), package(sbu=1, sbu_jobs="8")):
            errors, _ = self.check(data)
            self.assertTrue(any("sbu_jobs" in e for e in errors), errors)

    def test_chroot(self):
        self.assertEqual(self.check(package(installation=["root: make install"], chroot=True)), ([], []))
        errors, _ = self.check(package(installation=["user: make"], chroot=True))
        self.assertTrue(any("as root" in e for e in errors), errors)
        errors, _ = self.check(package(installation=["root: chown -R root $LFS/usr"], chroot=True))
        self.assertTrue(any("$LFS" in e for e in errors), errors)
        self.assertEqual(self.check(package(installation=["root: echo $LFS_TGT ${LFS}x"]))[0], [])
        errors, _ = self.check(package(chroot="yes"))
        self.assertTrue(errors)

    def test_trailing_and_is_an_error(self):
        errors, _ = self.check(package(installation=["user: make &&"]))
        self.assertTrue(errors)

    def test_unknown_tag_and_placeholder(self):
        errors, _ = self.check(package(installation=["user[sometimes]: make {jobs}"]))
        self.assertTrue(any("sometimes" in e for e in errors), errors)
        self.assertTrue(any("{jobs}" in e for e in errors), errors)

    def test_shell_variables_are_not_placeholders(self):
        errors, _ = self.check(package(installation=["user: echo ${FOO} {a,b}"]))
        self.assertEqual(errors, [])

    def test_missing_dependency_and_if_tag_warn(self):
        data = package(installation=["user[if:bar]: make"])
        data["meta"]["dependencies"]["required"] = ["baz"]
        errors, warnings = self.check(data)
        self.assertEqual(errors, [])
        self.assertTrue(any("'baz'" in w for w in warnings), warnings)
        self.assertTrue(any("if:bar" in w for w in warnings), warnings)
        self.assertEqual(self.check(data, known={"bar", "baz"}), ([], []))

    def test_old_optional_tag_is_an_error(self):
        errors, _ = self.check(package(installation=["user[optional]: make docs"]))
        self.assertTrue(any("replaced by named options" in e for e in errors), errors)

    def test_options(self):
        good = package(installation=["user[opt:docs]: make docs", "user: ./configure {opt:gl}",
                                     "user[opt:tests,test]: make fate"],
                       options={"gl": {"description": "OpenGL", "needs": ["mesa"], "on": "--with-gl"}})
        good["meta"]["dependencies"]["optional"] = ["mesa"]
        self.assertEqual(self.check(good, known={"mesa"}), ([], []))
        bad = package(installation=["user[opt:nope]: x", "user[opt:tests]: make fate", "user: {opt:gl}",
                                    "user[opt:docs,opt-not:docs]: y"],
                      options={"gl": {"needs": ["mesa"]}, "unused": {"description": "u"}})
        errors, warnings = self.check(bad)
        text = "\n".join(errors + warnings)
        for expect in ("option 'nope' is used but not defined", "must also be [test]",
                       "options.gl: needs a description", "'mesa' is not one of foo's dependencies",
                       "{opt:gl} needs \"on\" and/or \"off\"", "the step can never run",
                       "options.unused is not used"):
            self.assertIn(expect, text)

    def test_shared_options_with_needs_stay_off(self):
        # docs and tests are off unless switched on: with needs but no default,
        # they would turn on whenever their tools are installed
        def data(**docs):
            d = package(installation=["user: meson setup {opt:docs}"],
                        options={"docs": {"description": "API docs", "needs": ["doxygen"], "off": "-D docs=false", **docs}})
            d["meta"]["dependencies"]["optional"] = ["doxygen"]
            return d
        errors, _ = self.check(data(), known={"doxygen"})
        self.assertTrue(any("docs is off unless switched on" in e for e in errors), errors)
        self.assertEqual(self.check(data(default=False), known={"doxygen"}), ([], []))

    def test_download_option(self):
        data = package(installation=["user[opt:docs]: tar -xf ../foo-docs.tar.xz"])
        data["download"].append({"urls": ["https://example.org/foo-docs.tar.xz"], "sums": {"md5sum": "0" * 32},
                                 "option": "docs"})
        self.assertEqual(self.check(data), ([], []))
        data["download"][1]["optional"] = True
        errors, _ = self.check(data)
        self.assertTrue(any('"optional" is replaced' in e for e in errors), errors)

    def test_one_of(self):
        data = package()
        deps = data["meta"]["dependencies"]
        deps.update(required=["gtk3", "gtk4"], optional=["x"], one_of=[["gtk3", "gtk4"]])
        self.assertEqual(self.check(data, known={"gtk3", "gtk4", "x"}), ([], []))
        deps["one_of"] = [["gtk3", "x"], ["gtk4"], ["gtk3", "nope"]]
        errors, _ = self.check(data, known={"gtk3", "gtk4", "x"})
        text = "\n".join(errors)
        for expect in ("must all be the same kind", "a group is two or more", "'nope' is not listed"):
            self.assertIn(expect, text)
        # one package in two groups (scenefx: "GBM (libgbm or Mesa)", "OpenGL (libglvnd or Mesa)")
        deps.update(required=["gtk3", "gtk4", "x"], optional=[], one_of=[["gtk3", "gtk4"], ["x", "gtk4"]])
        self.assertEqual(self.check(data, known={"gtk3", "gtk4", "x"}), ([], []))

    def test_a_dependency_list_of_the_wrong_type(self):
        # with dependency_notes there, it was read before its type was checked
        errors, _ = self.check(package(meta={"version": "1", "dependency_notes": {"x": "why"}, "dependencies": {
            "required": 5, "recommended": [], "optional": []}}))
        self.assertTrue(any("meta.dependencies.required has wrong type" in e for e in errors), errors)

    def test_rebuilds_always_must_be_in_rebuilds(self):
        data = package()
        data["meta"]["rebuilds"] = ["shadow"]
        data["meta"]["rebuilds_always"] = ["shadow", "systemd"]
        errors, _ = self.check(data, known={"shadow", "systemd"})
        self.assertEqual(errors, ["[foo] meta.rebuilds_always: 'systemd' is not in meta.rebuilds"])

    def test_book_differences(self):
        data = package()
        data["meta"]["book_differences"] = {"version": "newer on purpose", "dep:linux-pam": "later"}
        self.assertEqual(self.check(data), ([], []))
        data["meta"]["book_differences"] = {"linux-pam": "no kind", "dep:x": ""}
        errors, _ = self.check(data)
        self.assertTrue(any("'linux-pam' is not a bookdiff key" in e for e in errors), errors)
        self.assertTrue(any("'dep:x' needs the reason" in e for e in errors), errors)

    def test_book_page_and_upstream(self):
        data = package()
        data["meta"].update(book_page="BLFS postlfs/profile.html", upstream="https://example.org/releases/")
        self.assertEqual(self.check(data), ([], []))
        data["meta"].update(book_page="postlfs/profile.html", upstream="example.org")
        errors, _ = self.check(data)
        self.assertTrue(any("meta.book_page: 'postlfs/profile.html' is not a book page" in e for e in errors), errors)
        self.assertTrue(any("meta.upstream: 'example.org' is not a URL" in e for e in errors), errors)

    def test_dependency_options(self):
        data = package()
        data["meta"]["dependencies"]["required"] = ["libcanberra"]
        data["meta"]["dependency_options"] = {"libcanberra": ["gtk3"]}
        self.assertEqual(self.check(data, known={"libcanberra"}), ([], []))
        data["meta"]["dependency_options"] = {"gtk3": ["x"], "libcanberra": ["GTK", "gtk3", "gtk3"]}
        errors, _ = self.check(data, known={"libcanberra", "gtk3"})
        self.assertIn("[foo] meta.dependency_options: 'gtk3' is not one of its dependencies", errors)
        self.assertIn("[foo] meta.dependency_options.libcanberra: 'GTK' is not an option name", errors)
        self.assertIn("[foo] meta.dependency_options.libcanberra: an option is listed twice", errors)
        data["meta"]["dependency_options"] = {"libcanberra": []}
        errors, _ = self.check(data, known={"libcanberra"})
        self.assertIn("[foo] meta.dependency_options.libcanberra must be a non-empty list of option names", errors)

    def test_provides(self):
        data = package()
        data["meta"]["provides"] = ["libfoo-stats"]
        self.assertEqual(self.check(data, known={"libfoo-stats"}), ([], []))
        data["meta"]["provides"] = ["foo", "bar", "bar", "not a name"]
        errors, warnings = self.check(data)
        self.assertIn("[foo] meta.provides: a package cannot provide itself", errors)
        self.assertIn("[foo] meta.provides: 'bar' is listed twice", errors)
        self.assertIn("[foo] meta.provides: 'not a name' is not a valid package name", errors)
        self.assertIn("[foo] meta.provides: 'bar' is not in the database or installed packages", warnings)

    def test_named_options_exist_on_the_other_package(self):
        canberra = package(options={"gtk3": {"description": "g", "needs": [], "off": "--disable-gtk3"}},
                           installation=["user: ./configure {opt:gtk3}"])
        nd = package()
        nd["meta"]["dependency_options"] = {"canberra": ["gtk3", "gtk2"]}
        plasma = package(options={"discover": {"description": "d", "needs": ["canberra:qt", "canberra:gtk3"]}})
        errors = []
        v.validate_named_options({"canberra": canberra, "nd": nd, "plasma": plasma, "other": package()}, errors)
        self.assertEqual(errors, [
            "[nd] meta.dependency_options.canberra: canberra has no option 'gtk2' (its options: gtk3)",
            "[plasma] options.discover.needs: canberra has no option 'qt' (its options: gtk3)",
        ])

    def test_spelled_out_version_warns(self):
        _, warnings = self.check(package(installed_directories=["/usr/share/doc/foo-1.2.3"]))
        self.assertTrue(any("spelled out" in w for w in warnings), warnings)


class RequiredCycles(unittest.TestCase):
    def test_cycle_found(self):
        pkgs = {n: package() for n in "abc"}
        pkgs["a"]["meta"]["dependencies"]["required"] = ["b"]
        pkgs["b"]["meta"]["dependencies"]["required"] = ["a"]
        cycles = v.find_required_cycles(pkgs)
        self.assertEqual(len(cycles), 1)
        self.assertEqual(set(cycles[0]), {"a", "b"})

    def test_no_cycle(self):
        pkgs = {n: package() for n in "ab"}
        pkgs["a"]["meta"]["dependencies"]["required"] = ["b"]
        self.assertEqual(v.find_required_cycles(pkgs), [])


class Summary(unittest.TestCase):
    def test_grouping(self):
        warnings = [
            "[mesa] meta.dependencies.required: 'x7lib' is not in the database or installed packages",
            "[cairo] meta.dependencies.recommended: 'x7lib' is not in the database or installed packages",
            "[numpy] meta.dependencies.required: 'cython' is not in the database or installed packages",
            "[stow] installation[2]: 'if:perl-test-output' refers to a package not in the database or installed packages",
            "[7zip] meta.dependencies.optional: 'uasm' is not in the database or installed packages",
            "[foo] meta.dependencies.optional: 'uasm' is not in the database or installed packages",
            "[scenefx] version 0.5 is spelled out in installed_libraries[0]; use {version}",
        ]
        out = io.StringIO()
        with redirect_stdout(out):
            v.summarize([], warnings)
        text = out.getvalue()
        self.assertIn("- x7lib: needed by cairo (recommended), mesa", text)
        self.assertIn("- perl-test-output: stow step 2 (if)", text)
        self.assertIn("[scenefx] version 0.5", text)
        self.assertIn("1 packages, 2 mentions", text)
        # most-needed missing package first, sections in order of importance
        self.assertLess(text.index("x7lib"), text.index("cython"))
        self.assertLess(text.index("Required/recommended"), text.index("if:/if-not:"))
        self.assertLess(text.index("if:/if-not:"), text.index("Other warnings"))
        self.assertLess(text.index("Other warnings"), text.index("Optional dependencies"))

    def test_alternatives_apart_from_missing_dependencies(self):
        # scenefx: libgbm or Mesa; Mesa is packaged, libgbm isn't, and neither is libdisplay-info
        data = package()
        data["meta"]["dependencies"]["required"] = ["libgbm", "mesa", "libdisplay-info"]
        data["meta"]["dependencies"]["one_of"] = [["libgbm", "mesa"]]
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "scenefx.json"
            path.write_text(json.dumps(data))
            errors, warnings = [], []
            v.validate_item("scenefx", path, {"mesa"}, errors, warnings)
        self.assertEqual(errors, [])
        self.assertIn("'libgbm' is not in the database or installed packages (an alternative: mesa will do)",
                      "\n".join(warnings))
        out = io.StringIO()
        with redirect_stdout(out):
            v.summarize([], warnings)
        text = out.getvalue()
        missing, _, rest = text.partition("Alternatives not packaged")
        self.assertIn("- libdisplay-info: needed by scenefx", missing)
        self.assertNotIn("libgbm", missing)
        self.assertIn("- libgbm: scenefx (required; mesa will do)", rest)


class Groups(unittest.TestCase):
    def test_members_in_other_databases(self):
        """A group member counts as known when another database next to this one
        has it (base-lfs's members are lfs_db's), not only this one's or the
        installed packages."""
        with tempfile.TemporaryDirectory() as d:
            db_dir = Path(d)
            for db, names in (("install_db", ["here"]), ("lfs_db", ["there"])):
                (db_dir / db / "cat").mkdir(parents=True)
                for n in names:
                    (db_dir / db / "cat" / f"{n}.json").write_text("{}")
            groups = db_dir / "install_db" / "groups.json"
            groups.write_text(json.dumps({"base": {"name": "B", "description": "b",
                                                   "members": ["here", "there", "installed", "nowhere"]}}))
            other = v.other_database_packages(db_dir, db_dir / "install_db")
            self.assertEqual(other, {"there"})
            errors, warnings = [], []
            v.validate_groups({"here", "installed"}, errors, warnings, other, groups)
        self.assertEqual(errors, [])
        self.assertEqual(warnings, ["[groups] base: 'nowhere' is not in any database or installed packages"])


class WholeDatabase(unittest.TestCase):
    def test_install_db_has_no_errors(self):
        """Every package in install_db validates (warnings are fine: they name
        packages that aren't packaged or installed on this machine)."""
        with tempfile.TemporaryDirectory() as state:
            Path(state, "installed.json").write_text('{"installed_groups": [], "installed_packages": {}}')
            env = {**os.environ, "SOL_PKG_STATE": state}
            r = subprocess.run([sys.executable, str(ROOT / "lib" / "validate_db.py"), "--summary"],
                               capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("(0 errors,", r.stdout)


if __name__ == "__main__":
    unittest.main()
