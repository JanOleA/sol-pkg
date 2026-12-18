"""book.py: finding a package's page, its address on the website, the page as text
and its sections; bookdiff's link to the page. The tests on real pages are skipped
when the book isn't in books/."""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "lib"), str(ROOT / "dev")]

import blfs_import as b  # noqa: E402
import book  # noqa: E402
import bookdiff as bd  # noqa: E402
from tests.test_import import book as book_root  # noqa: E402

PAGE = """<html><head><title>x</title></head><body>
<div class="navheader">Prev Next</div>
<div class="sect1"><h1 class="sect1">Foo-1.0</h1>
<div class="package"><h2 class="sect2">Introduction to Foo</h2><p>Foo does   things.</p>
<div class="itemizedlist"><ul><li><p>Download (HTTP): https://example.org/foo-1.0.tar.xz</p></li></ul></div>
<h3 class="sect3">Foo Dependencies</h3><h4>Optional</h4><p>Bar-2.0</p></div>
<div class="installation"><h2 class="sect2">Installation of Foo</h2><p>Install Foo:</p>
<pre class="userinput"><kbd>./configure --prefix=/usr \\
            --disable-bar &amp;&amp;
make</kbd></pre></div>
<div class="commands"><h2 class="sect2">Command Explanations</h2><p><code>--disable-bar</code>: Remove it if you have Bar.</p></div>
<div class="content"><h2 class="sect2">Contents</h2><p>Installed Programs: foo</p></div>
</div><div class="navfooter">Prev Next</div></body></html>"""


class Text(unittest.TestCase):
    def page(self):
        return book.blocks(b.parse_html(PAGE))

    def test_text_without_navigation(self):
        text = book.render(self.page(), 100)
        self.assertNotIn("Prev Next", text)
        self.assertIn("# Foo-1.0", text)
        self.assertIn("Foo does things.", text)
        self.assertIn("- Download (HTTP): https://example.org/foo-1.0.tar.xz", text)  # the <li>'s <p>
        self.assertIn("    ./configure --prefix=/usr \\\n                --disable-bar &&\n    make", text)

    def test_sections(self):
        text = book.render(book.select(self.page(), ["explanations"]), 100)
        self.assertEqual(text, "## Command Explanations\n\n--disable-bar: Remove it if you have Bar.\n")
        deps = book.render(book.select(self.page(), ["deps"]), 100)
        self.assertIn("Bar-2.0", deps)
        self.assertNotIn("Installation", deps)  # up to the next heading of its level or above
        both = book.render(book.select(self.page(), ["deps", "Contents"]), 100)
        self.assertIn("Bar-2.0", both)
        self.assertIn("Installed Programs: foo", both)
        self.assertEqual(book.select(self.page(), ["nosuch"]), [])


class SiteUrl(unittest.TestCase):
    def url(self, index: str, page: str = "x/foo.html", anchor=None, name="blfs") -> str:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "index.html").write_text(index)
            return book.site_url(name, root, root / page, anchor)

    def test_systemd_edition(self):
        index = ('<title>Beyond Linux From Scratch (systemd Edition)</title>'
                 '<h2 class="subtitle">\n  Version 13.1\n</h2>')
        self.assertEqual(self.url(index, anchor="libinput"),
                         "https://www.linuxfromscratch.org/blfs/view/13.1-systemd/x/foo.html#libinput")

    def test_development_books(self):
        # rendered from git checkouts: the development books' addresses, not /view/r13.1-50-systemd/
        site = "https://www.linuxfromscratch.org"
        lfs = '<title>Linux From Scratch</title><h2 class="subtitle">Version r13.1-50-systemd</h2>'
        self.assertEqual(self.url(lfs, "chapter08/zlib.html", name="lfs"), f"{site}/lfs/view/systemd/chapter08/zlib.html")
        lfs_wip = lfs.replace("systemd<", "systemd-wip<")
        self.assertEqual(self.url(lfs_wip, "chapter08/zlib.html", name="lfs"), f"{site}/lfs/view/systemd/chapter08/zlib.html")
        blfs = ('<title>Beyond Linux From Scratch (systemd Edition)</title>'
                '<h2 class="subtitle">\n  Version r13.1-885-wip\n</h2>')
        self.assertEqual(self.url(blfs), f"{site}/blfs/view/systemd/x/foo.html")
        slfs = '<title>Supplemental Linux From Scratch</title><h2 class="subtitle">Version #ee5fb</h2>'
        self.assertEqual(self.url(slfs, "general/foo.html", name="slfs"), f"{site}/slfs/view/dev/general/foo.html")

    def test_version_with_systemd(self):
        index = '<title>Linux From Scratch</title><h2 class="subtitle">Version 13.1-systemd</h2>'
        self.assertEqual(self.url(index, "chapter08/zlib.html", name="lfs"),
                         "https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter08/zlib.html")


class Link(unittest.TestCase):
    def test_plain_without_a_terminal(self):
        self.assertEqual(bd.page_link("foo", "blfs", Path("/books/blfs"), Path("x/foo.html"), tty=False),
                         "BLFS x/foo.html")

    def test_hyperlink(self):
        self.assertEqual(bd.hyperlink("BLFS x/foo.html", "file:///b/x/foo.html"),
                         "\033]8;;file:///b/x/foo.html\033\\BLFS x/foo.html\033]8;;\033\\")


class RealPages(unittest.TestCase):
    def test_own_page(self):
        root = book_root("blfs")
        name, found_root, path, anchor = book.locate("libdrm", {"blfs": root})
        self.assertEqual((name, path.relative_to(root).as_posix(), anchor), ("blfs", "x/libdrm.html", None))

    def test_section_of_a_page_of_several(self):
        root = book_root("blfs")
        _, _, path, anchor = book.locate("libinput", {"blfs": root})
        self.assertEqual((path.name, anchor), ("x7driver.html", "libinput"))
        text = book.render(book.blocks(book.section_node(b.parse_html(path.read_text()), anchor)), 100)
        self.assertIn("Installation of Libinput", text)
        self.assertNotIn("Installation of libevdev", text)  # only its own section
        link = bd.page_link("libinput", "blfs", root, path.relative_to(root), tty=True)
        self.assertIn("x7driver.html#libinput", link)

    def test_not_in_the_book(self):
        self.assertIsNone(book.locate("no-such-package", {"blfs": book_root("blfs")}))


if __name__ == "__main__":
    unittest.main()
