"""bookdiff.py: switches, the comparison of a package file with the draft from
its book page, accepted differences, and a few real pages (skipped when the
book isn't in books/)."""
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "lib"), str(ROOT / "dev")]

import bookdiff as bd  # noqa: E402
import settings  # noqa: E402
from tests.test_import import book  # noqa: E402


def pkg(version="1.0", required=(), recommended=(), optional=(), runtime=(), steps=(), options=None) -> dict:
    deps = {"required": list(required), "recommended": list(recommended), "optional": list(optional)}
    if runtime:
        deps["runtime"] = list(runtime)
    data = {"meta": {"version": version, "dependencies": deps}, "installation": list(steps)}
    if options:
        data["options"] = options
    return data


def keys(diffs) -> dict[str, str]:
    return {d.key: d.text for d in diffs}


class Switches(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(bd.switches("meson setup -D qt=true -DFOO=bar --enable-x --without-y --with-ssl=openssl"),
                         {"qt": "-D qt=true", "FOO": "-D FOO=bar", "x": "--enable-x", "y": "--without-y",
                          "ssl": "--with-ssl=openssl"})

    def test_options_placeholders_left_out(self):
        self.assertEqual(bd.step_switches(["user: meson setup {opt:qt} -D man=false .."]),
                         {"man": "-D man=false"})


class Compare(unittest.TestCase):
    def test_same_is_empty(self):
        data = pkg(required=["a"], steps=["user: ./configure --disable-static"])
        self.assertEqual(bd.compare(data, pkg(required=["a"], steps=["user: ./configure --disable-static"])), [])

    def test_version_and_dependencies(self):
        here = pkg("1.1", required=["PyYAML"], recommended=["b"], optional=["c", "d"], runtime=["d"])
        book = pkg("1.0", required=["pyyaml"], optional=["b", "c", "d", "e"], recommended=["f"])
        got = keys(bd.compare(here, book))
        self.assertEqual(got["version"], "book 1.0, here 1.1")
        self.assertNotIn("dep:PyYAML", got)  # same package, other spelling
        self.assertEqual(got["dep:b"], "optional in the book, recommended here")
        self.assertEqual(got["dep:f"], "recommended in the book, not listed here")
        self.assertEqual(got["dep:d"], "a runtime dependency here only")
        minor = {d.key for d in bd.compare(here, book) if d.minor}
        self.assertEqual(minor, {"dep:d", "dep:e"})

    def test_switches(self):
        here = pkg(steps=["user: meson setup -D a=1 -D b=2 {opt:qt} -D local=yes .."],
                   options={"qt": {"description": "q", "on": "-D qt=true"}})
        book = pkg(steps=["user: meson setup -D a=1 -D b=3 -D gone=x -D qt=false .."])
        got = keys(bd.compare(here, book))
        self.assertEqual(got["switch:b"], "book -D b=3, here -D b=2")
        self.assertEqual(got["switch:gone"], "the book uses -D gone=x, not here")
        self.assertEqual(got["switch:local"], "-D local=yes is not in the book's commands")
        self.assertNotIn("switch:qt", got)  # an option here covers it
        self.assertNotIn("switch:a", got)

    def test_switch_only_in_optional_steps(self):
        """A switch the book only uses in steps it offers as a choice (dbus's extra
        test run) is reported as such, not as part of the book's build."""
        here = pkg(steps=["user: meson setup -D x=1 ..", "user[test]: ninja test"])
        book = pkg(steps=["user: meson setup -D x=1 ..", "user[test]: ninja test",
                          "user[opt:tests,test]: meson configure -D asserts=true -D x=1", "user[opt:tests,test]: ninja test"])
        self.assertEqual(keys(bd.compare(here, book)), {
            "switch:asserts": "the book uses -D asserts=true only in steps it offers as a choice "
                              "(the draft's [opt:tests]), which aren't here"})
        here["installation"] += ["user[opt:tests,test]: meson configure -D asserts=true", "user[opt:tests,test]: ninja test"]
        self.assertEqual(bd.compare(here, book), [])

    def test_switch_changed_by_option_steps_is_not_tied(self):
        """gcr: -D gtk_doc=false in the build, and the book's API docs steps (meson
        configure -D gtk_doc=true) under [opt:docs]: the switch already follows an
        option, though the book's explanation ties it to gi-docgen."""
        steps = ["user: meson setup -D gtk_doc=false ..",
                 "user[opt:docs,if:gi-docgen]: meson configure -D gtk_doc=true"]
        book = pkg(optional=["gi-docgen"], steps=steps)
        conv = mock.Mock()
        with mock.patch.object(bd, "explanations", return_value={
                "gtk_doc": ("-D gtk_doc=true: Allow building this package without Gi-DocGen installed.",
                            {"gi-docgen"})}), \
                mock.patch.object(bd, "offered", return_value={}):
            self.assertEqual(bd.compare(pkg(optional=["gi-docgen"], steps=steps), book, conv), [])
            fixed = pkg(optional=["gi-docgen"], steps=["user: meson setup -D gtk_doc=true .."])
            self.assertEqual(list(keys(bd.compare(fixed, pkg(optional=["gi-docgen"], steps=fixed["installation"]),
                                                  conv))), ["tied:gtk_doc"])

    def test_fixed_choice_and_choice_without_option(self):
        # without a converter, the draft's options stand for the book's choices
        book = pkg(steps=["user: ./configure"], options={"gl": {"description": "", "on": "--with-gl"},
                                                         "x": {"description": "", "on": "--enable-x"}})
        diffs = bd.compare(pkg(steps=["user: ./configure --with-gl"]), book)
        got = keys(diffs)
        self.assertIn("the book offers it as a choice", got["switch:gl"])
        self.assertIn("choice:x", got)
        self.assertEqual([d.key for d in diffs if d.minor], ["choice:x"])


class Alternatives(unittest.TestCase):
    def test_groups_compared(self):
        book = pkg(required=["gtk3", "gtk4"])
        book["meta"]["dependencies"]["one_of"] = [["gtk3", "gtk4"]]
        got = keys(bd.compare(pkg(required=["gtk3", "gtk4"]), book))
        self.assertEqual(got, {"one_of:gtk3/gtk4": "alternatives (one of them will do) in the book, not here"})
        self.assertEqual(bd.compare(book, book), [])


class Accepted(unittest.TestCase):
    def test_sort_out(self):
        diffs = [bd.Difference("dep:a", "x"), bd.Difference("version", "y"),
                 bd.Difference("dep:b", "z", minor=True)]
        major, minor, acc, stale = bd.sort_out(diffs, {"version": "newer on purpose", "dep:gone": "old"})
        self.assertEqual([d.key for d in major], ["dep:a"])
        self.assertEqual([d.key for d in minor], ["dep:b"])
        self.assertEqual([d.key for d in acc], ["version"])
        self.assertEqual(stale, ["dep:gone"])


    def test_accepted_version_is_a_newer_one(self):
        """An accepted version (a security update the book hasn't caught up with)
        shows again once the book has a newer one than the package."""
        accepted = {"version": "1.27.4: needed by DMS"}
        for book, shown in (("1.26.6", False), ("1.28.0", True)):
            with self.subTest(book=book):
                major, _, acc, stale = bd.sort_out(bd.compare(pkg("1.27.4"), pkg(book)), accepted)
                self.assertEqual(([d.key for d in major], [d.key for d in acc], stale),
                                 (["version"], [], []) if shown else ([], ["version"], []))
        _, _, _, stale = bd.sort_out(bd.compare(pkg("1.27.4"), pkg("1.27.4")), accepted)
        self.assertEqual(stale, ["version"])  # the book caught up


class RealPages(unittest.TestCase):
    def diff(self, name: str) -> dict[str, str]:
        roots = {"blfs": book("blfs")}
        found = bd.book_draft(name, roots)
        self.assertIsNotNone(found)
        _, _, draft, conv = found
        rel = bd.load_index()[name]
        data = json.loads((settings.get().db_root / rel).read_text())
        return keys(bd.compare(data, draft, conv, {n.lower() for n in bd.load_index()}))

    def test_switch_tied_to_a_dependency(self):
        # "The loader is useless when gdk-pixbuf is built with ... glycin": named, not linked.
        # The book's own commands as the package file, so an option added to libavif doesn't matter
        _, _, draft, conv = bd.book_draft("libavif", {"blfs": book("blfs")})
        got = keys(bd.compare(draft, draft, conv, {n.lower() for n in bd.load_index()}))
        self.assertIn("gdk-pixbuf", got["tied:AVIF_BUILD_GDK_PIXBUF"])

    def test_options_cover_the_books_choices(self):
        # appstream's switches are all options now: nothing about them is reported
        got = self.diff("appstream")
        self.assertFalse([k for k in got if k.startswith(("switch:", "choice:", "tied:"))], got)


if __name__ == "__main__":
    unittest.main()
