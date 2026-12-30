"""components.py: loop pages (x7lib, frameworks6, plasma-all) as one package with
a list of components -- the format, the validator's checks, how the runner
expands and builds them, the importer on the real pages, and bookdiff."""
import hashlib
import io
import json
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "lib"), str(ROOT / "dev")]

import bookdiff as bd  # noqa: E402
import components  # noqa: E402
import runner  # noqa: E402
import settings  # noqa: E402
from tests.test_import import import_page  # noqa: E402
from tests.test_validate import ValidateItem, package  # noqa: E402


def loop_package(**over) -> dict:
    data = package(download=[], installation=["root: {components}", "root: echo done"])
    data["components"] = {
        "url": "https://example.org/lib/{file}",
        "steps": ["user: ./configure {args}", "user: make -j{build_jobs}", "root: make install"],
        "list": [
            {"name": "libA", "version": "1.0", "md5sum": "a" * 32},
            {"name": "libB", "md5sum": "b" * 32, "args": "--with-x"},
            {"name": "libC", "version": "2.0", "md5sum": "c" * 32, "steps": ["user: meson setup build"]},
            {"name": "icons", "md5sum": "d" * 32, "skip": "a package of its own"},
            {"name": "extra", "md5sum": "e" * 32, "option": "extra"},
        ],
    }
    data["options"] = {"extra": {"description": "the extra component"}}
    data.update(over)
    return data


class Format(unittest.TestCase):
    def test_components(self):
        cs = {c.name: c for c in components.components(loop_package())}
        self.assertEqual(cs["libA"].file, "libA-1.0.tar.xz")
        self.assertEqual(cs["libB"].version, "1.2.3")  # the package's
        self.assertEqual(cs["libB"].url, "https://example.org/lib/libB-1.2.3.tar.xz")
        self.assertEqual(cs["libB"].steps[0], "user: ./configure --with-x")
        self.assertEqual(cs["libA"].steps[0], "user: ./configure")  # no trailing space for an empty {args}
        self.assertEqual(cs["libC"].steps, ["user: meson setup build"])
        self.assertEqual([c.name for c in components.built(loop_package())], ["libA", "libB", "libC", "extra"])

    def test_downloads(self):
        dl = components.downloads(loop_package())
        self.assertEqual(len(dl), 4)  # not the skipped one
        self.assertEqual(dl[3], {"urls": ["https://example.org/lib/extra-1.2.3.tar.xz"],
                                 "sums": {"md5sum": "e" * 32}, "option": "extra"})


class Validation(ValidateItem):
    def test_valid(self):
        self.assertEqual(self.check(loop_package()), ([], []))

    def test_errors(self):
        data = loop_package(installation=["root: echo no marker"])
        data["components"]["list"] += [{"name": "libA", "md5sum": "f" * 32},
                                       {"name": "nosum"},
                                       {"name": "both", "md5sum": "0" * 32, "skip": "x", "option": "extra"}]
        data["components"]["steps"].append("user: make {nope}")
        errors, _ = self.check(data)
        text = "\n".join(errors)
        for expect in ("exactly one '{components}' step", "'libA' is listed twice", "needs an md5sum",
                       "a skipped component isn't built", "unknown placeholder '{nope}'"):
            self.assertIn(expect, text)

    def test_marker_without_components(self):
        errors, _ = self.check(package(installation=["root: {components}"]))
        self.assertTrue(any("without a \"components\" list" in e for e in errors), errors)


class RunnerSteps(unittest.TestCase):
    def test_expanded(self):
        steps = runner.parse_steps(loop_package())
        bodies = [(s.component, s.body) for s in steps]
        self.assertEqual(bodies[:5], [("libA", "{component-start:libA}"), ("libA", "./configure"),
                                      ("libA", "make -j{build_jobs}"), ("libA", "make install"),
                                      ("libA", "{component-end:libA}")])
        self.assertEqual(bodies[-1], ("", "echo done"))
        self.assertNotIn("icons", {s.component for s in steps})
        # an optional component's steps, its unpack and cleanup included, follow its option
        extra = [s for s in steps if s.component == "extra"]
        self.assertTrue(all("opt:extra" in s.tags for s in extra))
        values = {"extra": (False, "default")}
        selected = runner.select_steps(steps, values, False, set())
        self.assertNotIn("extra", {s.component for s in selected})

    def test_needed_downloads(self):
        data = loop_package()
        names = lambda v: [Path(i["urls"][0]).name for i in runner.needed_downloads(data, v)]  # noqa: E731
        self.assertNotIn("extra-1.2.3.tar.xz", names({}))
        self.assertIn("extra-1.2.3.tar.xz", names({"extra": (True, "x")}))

    def test_own_download_is_not_the_source_tarball(self):
        # frameworks6 has a patch for one component: it was unpacked as the package's source
        patch = b"--- a/x\n+++ b/x\n"
        item = {"urls": ["https://example.org/libA-1.0-fixes-1.patch"],
                "sums": {"md5sum": hashlib.md5(patch).hexdigest()}}
        data = loop_package(download=[item])
        data["components"]["list"] = [c for c in data["components"]["list"] if "option" in c]  # off: no tarball needed
        with tempfile.TemporaryDirectory() as d, settings.override(sources_dir=Path(d)), \
                mock.patch("sys.stdout", io.StringIO()):
            (Path(d) / "libA-1.0-fixes-1.patch").write_bytes(patch)
            self.assertIsNone(runner.check_sources(data, {}, fetch=False, insecure_tls=False))
            (Path(d) / "libA-1.0-fixes-1.patch").write_bytes(b"not the patch")  # still checked
            with self.assertRaisesRegex(runner.RunnerError, "not the expected file"):
                runner.check_sources(data, {}, fetch=False, insecure_tls=False)

    def test_unpack_and_cleanup(self):
        with tempfile.TemporaryDirectory() as d:
            sources, state = Path(d) / "sources", Path(d) / "state"
            sources.mkdir(), state.mkdir()
            with tarfile.open(sources / "libA-1.0.tar.xz", "w:xz") as tf:
                info = tarfile.TarInfo("libA-1.0/configure")
                info.size = 1
                tf.addfile(info, io.BytesIO(b"x"))
            data = loop_package()
            steps = runner.parse_steps(data)
            with settings.override(sources_dir=sources), mock.patch.object(runner, "chown_tree"), \
                    mock.patch("sys.stdout", io.StringIO()):
                tree = runner.component_step(steps[0], data, sources / "pkg", state, None, keep=False, tree=None)
                self.assertEqual(tree, sources / "libA-1.0")
                self.assertTrue((tree / "configure").exists())
                self.assertEqual((state / "cwd").read_text(), f"{tree}\n")
                self.assertIsNone(runner.component_step(steps[4], data, sources / "pkg", state, None, keep=False,
                                                        tree=tree))
                self.assertFalse(tree.exists())
                self.assertEqual((state / "cwd").read_text(), f"{sources / 'pkg'}\n")


class Only(unittest.TestCase):
    """install PKG --only COMPONENT,...: rebuild some components of an installed loop page."""

    def test_narrowed_to_the_components(self):
        data = components.only("pkg", loop_package(), ["libC", "libA"])
        self.assertEqual([c.name for c in components.built(data)], ["libA", "libC"])  # list order
        self.assertEqual(data["installation"], ["root: {components}"])  # not the package's own steps
        self.assertEqual(len(components.built(loop_package())), 4)  # the original is left alone
        self.assertEqual([Path(i["urls"][0]).name for i in runner.needed_downloads(data, {})],
                         ["libA-1.0.tar.xz", "libC-2.0.tar.xz"])

    def test_names_it_does_not_build(self):
        for names, expect in ((["nope"], "no component 'nope'"), (["icons"], "a package of its own")):
            with self.assertRaises(ValueError) as e:
                components.only("pkg", loop_package(), names)
            self.assertIn(expect, str(e.exception))
        with self.assertRaises(ValueError):
            components.only("pkg", package(), ["libA"])

    def test_arguments(self):
        self.assertEqual(runner.parse_args(["pkg", "--only", "libA,libC", "--only", "libA"])["only"],
                         ["libA", "libC"])
        for args in (["pkg", "--only", "libA", "--with-deps"], ["pkg", "other", "--only", "libA"]):
            with self.assertRaises(SystemExit), mock.patch("sys.stderr", io.StringIO()):
                runner.parse_args(args)

    def test_component_option_switched_on(self):
        opts = {"only": ["extra"], "opt": {}}
        runner.narrow_to_components("pkg", loop_package(), opts)
        self.assertEqual(opts["opt"], {"extra": True})
        opts = {"only": ["extra"], "opt": {"extra": False}}  # --opt still decides
        runner.narrow_to_components("pkg", loop_package(), opts)
        self.assertEqual(opts["opt"], {"extra": False})

    def installed(self, entry: dict | None):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "installed.json"
        path.write_text(json.dumps({"installed_groups": [], "installed_packages": {"pkg": entry} if entry else {}}))
        self.enterContext(settings.override(state_dir=path.parent))
        return path

    def test_needs_the_same_version_installed(self):
        self.installed(None)
        with self.assertRaisesRegex(runner.RunnerError, "not installed"):
            runner.check_installed_version("pkg", "1.2.3")
        self.installed({"version": "1.2.2", "installed": {}})
        with self.assertRaisesRegex(runner.RunnerError, "1.2.2 is installed"):
            runner.check_installed_version("pkg", "1.2.3")
        self.installed({"version": "1.2.3", "installed": {}})
        runner.check_installed_version("pkg", "1.2.3")

    def test_record_updated_not_replaced(self):
        old = {"date": "2026-11-01T10:00:00", "reason": "requested", "options": {"extra": False},
               "build_seconds": 3600, "sbu": 20.0, "components": {"libA": "1.0", "libB": "1.2.3"},
               "files": "files/pkg.list", "file_count": 10}
        path = self.installed({"version": "1.2.3", "needs_rebuild": ["libfoo"], "installed": old})
        data = components.only("pkg", loop_package(), ["extra"])
        opts = {"only": ["extra"], "values": {"extra": (True, "command line")}, "skip_tests": False,
                "reason": "requested"}
        with mock.patch("sys.stdout", io.StringIO()), \
                mock.patch.object(runner.installed_db, "mark_rebuilds") as marks:
            runner.finish_install("pkg", data, None, opts, [], [], 60)  # no start time: no file scan
        marks.assert_not_called()
        entry = json.loads(path.read_text())["installed_packages"]["pkg"]
        rec = entry["installed"]
        self.assertEqual(entry["needs_rebuild"], ["libfoo"])
        for key in ("date", "build_seconds", "sbu", "files", "file_count"):  # sbu: with its build_seconds
            self.assertEqual(rec[key], old[key])
        self.assertEqual(rec["components"], {"libA": "1.0", "libB": "1.2.3", "extra": "1.2.3"})
        self.assertEqual(rec["options"], {"extra": True})
        self.assertEqual(list(rec["components_rebuilt"]), ["extra"])


class Importer(unittest.TestCase):
    def test_book_version_for_the_set(self):
        """Components with versions of their own: the set has the book's, from its
        title page, not its directory's name (blfs-git has none)."""
        import blfs_import as b
        page = ('<html><head><title>Xorg Libraries</title></head><body><div class="sect1"><h1 class="sect1">'
                'Xorg Libraries</h1><pre class="userinput">cat &gt; lib-7.md5 &lt;&lt; "EOF"\n'
                f'{"a" * 32}  xtrans-1.6.0.tar.xz\n{"b" * 32}  libX11-1.8.12.tar.xz\nEOF</pre></div></body></html>')
        cases = [("blfs-git", "r13.1-937", "r13.1-937"), ("blfs-13.1", "13.1", "13.1"),
                 ("slfs-git", "#c6f7", "1"), ("blfs-13.1", None, "13.1")]  # no usable one: the directory's
        for name, shown, want in cases:
            with self.subTest(name=name, shown=shown), tempfile.TemporaryDirectory() as d:
                book = Path(d) / name
                (book / "x").mkdir(parents=True)
                if shown:
                    (book / "index.html").write_text(f'<h2 class="subtitle">Version {shown}</h2>')
                conv = b.LoopConverter(book / "x" / "x7lib.html", book, b.parse_html(page))
                self.assertEqual(conv.title_version(), want)

    def test_x7lib(self):
        draft = import_page("x7lib")["x7lib"][0]
        spec = draft["components"]
        self.assertEqual(spec["url"], "https://www.x.org/pub/individual/lib/{file}")
        self.assertIn("user: ./configure $XORG_CONFIG $docdir {args}", spec["steps"])
        libs = {c["name"]: c for c in spec["list"]}
        self.assertEqual(libs["libXt"]["args"], "--with-appdefaultdir=/etc/X11/app-defaults")  # a case branch
        self.assertIn("user: ninja -C build", libs["libpciaccess"]["steps"])  # do_build() in its branch
        self.assertIn("root: {components}", draft["installation"])
        self.assertNotIn("user: bash -e", draft["installation"])

    def test_frameworks6(self):
        draft = import_page("frameworks6")["frameworks6"][0]
        self.assertEqual(draft["meta"]["version"], draft["components"]["list"][0].get("version", draft["meta"]["version"]))
        fw = {c["name"]: c for c in draft["components"]["list"]}
        self.assertEqual(fw["breeze-icons"]["skip"], "commented out in the book")
        self.assertTrue(any("pip3 install" in s for s in fw["kapidox"]["steps"]))  # its case branch, with continue
        self.assertNotIn("version", fw["attica"])

    def test_plasma_version_from_components(self):
        # "Building Plasma" has no version in its title: all components are the same version
        draft = import_page("plasma-all")["plasma-all"][0]
        self.assertRegex(draft["meta"]["version"], r"^6\.")
        self.assertEqual(draft["components"]["url"], "https://download.kde.org/stable/plasma/{version}/{file}")

    def test_x7legacy_urls(self):
        spec = import_page("x7legacy")["x7legacy"][0]["components"]
        urls = {c["name"]: c["url"] for c in spec["list"]}
        self.assertEqual(urls["bdftopcf"], "https://www.x.org/pub/individual/util/{file}")
        self.assertEqual(urls["font-misc-misc"], "https://www.x.org/pub/individual/font/{file}")


class BookDiff(unittest.TestCase):
    def test_components_compared(self):
        book = loop_package()
        here = json.loads(json.dumps(book))
        lst = here["components"]["list"]
        lst[0]["version"] = "1.1"                       # libA newer here
        lst[1]["md5sum"] = "9" * 32                     # libB another checksum
        del lst[2]                                      # libC not here
        lst[2]["skip"] = "not wanted"                   # icons: skipped on both sides
        lst.append({"name": "mine", "md5sum": "0" * 32})
        lst[0], lst[1] = lst[1], lst[0]
        got = {d.key: d.text for d in bd.compare_components(here, book)}
        self.assertEqual(got["component:libA"], "book libA-1.0, here 1.1")
        self.assertIn("md5sum of libB-1.2.3.tar.xz", got["component:libB"])
        self.assertIn("not listed here", got["component:libC"])
        self.assertIn("listed here, not in the book", got["component:mine"])
        self.assertIn("component:order", got)
        self.assertNotIn("component:icons", got)
        self.assertEqual(bd.compare_components(book, book), [])


if __name__ == "__main__":
    unittest.main()
