"""blfs_import.py on real pages of the books in books/ (skipped when a book isn't
there). Each test pins down something the importer once got wrong, or a page
shape it has to handle."""
import contextlib
import io
import shutil
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import blfs_import as b  # noqa: E402

_roots: dict[str, Path | None] = {}


def book(name: str) -> Path:
    """The book's HTML root, or skip the test if it isn't available here."""
    if name not in _roots:
        if b.book_source(name) is None:
            _roots[name] = None
        elif name == "slfs" and not (shutil.which("xsltproc") and shutil.which("make")):
            _roots[name] = None  # rendering the XML needs them (unless already cached)
            cached = sorted((ROOT / ".book-cache").glob("slfs*"))
            if cached and (cached[0] / "index.html").exists():
                _roots[name] = cached[0]
        else:
            try:
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    _roots[name] = b.book_root(name)
            except SystemExit:
                _roots[name] = None
    if _roots[name] is None:
        raise unittest.SkipTest(f"the {name} book isn't available")
    return _roots[name]


def import_page(page: str, book_name: str = "blfs") -> dict[str, tuple[dict, dict[str, str]]]:
    """Convert a page as `sol-pkg import PAGE` does: name -> (draft, config files)."""
    root = book(book_name)
    path, only = b.find_page(root, page)
    doc = b.parse_html(path.read_text(encoding="utf-8"))
    sections = b.package_sections(doc)
    if only is not None:
        sections = [s for s in sections if s[0] == only]
    out = {}
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        for conv in [b.Converter(path, root, doc, s) for s in sections] or [b.Converter(path, root, doc)]:
            _, draft = conv.convert()
            out[conv.name] = (draft, dict(conv.files))
    return out


def steps_of(draft: dict) -> str:
    return "\n".join(draft["installation"])


class Helpers(unittest.TestCase):
    def test_split_commands(self):
        self.assertEqual(b.split_commands("./configure --prefix=/usr &&\nmake"),
                         ["./configure --prefix=/usr", "make"])
        self.assertEqual(b.split_commands("./configure \\\n  --prefix=/usr"),
                         ["./configure --prefix=/usr"])
        self.assertIsNone(b.split_commands("for i in a b; do\n  echo $i\ndone"))

    def test_parallel_make(self):
        self.assertEqual(b.parallel_make("make"), "make -j{build_jobs}")
        self.assertEqual(b.parallel_make("make install"), "make install")

    def test_sizes_and_sbu(self):
        self.assertEqual(b.size_mb("12 MB"), 12.0)
        self.assertEqual(b.parse_sbu("0.4 SBU (add 1.2 SBU for tests)"), (0.4, 1.2))


class BLFS(unittest.TestCase):
    def test_plain_page(self):
        draft, _ = import_page("wget")["wget"]
        self.assertRegex(draft["meta"]["version"], r"^\d+(\.\d+)+$")
        self.assertTrue(draft["download"][0]["sums"].get("md5sum"))
        self.assertIn("make -j{build_jobs}", steps_of(draft))
        self.assertIn("_review", draft)  # drafts must be reviewed before use

    def test_section_page_by_anchor(self):
        got = import_page("x7driver#libinput")
        self.assertEqual(list(got), ["libinput"])

    def test_section_found_by_name(self):
        self.assertIn("libinput", import_page("libinput"))

    def test_heredoc_becomes_config_file(self):
        draft, files = import_page("linux-pam")["linux-pam"]
        self.assertIn("etc/pam.d/system-auth", files)
        self.assertIn("{config-file:etc/pam.d/system-auth}", steps_of(draft))

    def test_misspelt_dependency_class(self):
        # tesseract's page has class="requrired"; the heading decides the kind
        draft, _ = import_page("tesseract")["tesseract"]
        self.assertIn("leptonica", draft["meta"]["dependencies"]["required"])

    def test_dependency_remarks_kept(self):
        # the remark that would have stopped glycin being left out of gdk-pixbuf
        draft, _ = import_page("gdk-pixbuf")["gdk-pixbuf"]
        notes = draft["meta"]["dependency_notes"]
        self.assertTrue(notes["glycin"].startswith("circular: build gdk-pixbuf without glycin first"))
        self.assertEqual(notes["libavif"], "runtime, deprecated")
        self.assertNotIn("shared-mime-info", notes)  # no remark in the book

    def test_python_venv_rewritten(self):
        # each step is a new shell, so activate/deactivate can't work
        draft, _ = import_page("fuse")["fuse"]
        text = steps_of(draft)
        self.assertNotIn("bin/activate", text)
        self.assertNotIn("deactivate", text)


class SLFS(unittest.TestCase):
    def test_download_from_introduction(self):
        draft, _ = import_page("socat", "slfs")["socat"]
        urls = [u for d in draft["download"] for u in d["urls"]]
        self.assertTrue(any("socat-{version}" in u for u in urls), urls)
        self.assertTrue(any(u.endswith(".patch") for u in urls), urls)

    def test_note_box_before_download(self):
        # Go's page has a Note (an <h3>) before the Download line, which once
        # ended the introduction early: "no download URL in Package Information"
        draft, _ = import_page("go", "slfs")["go"]
        self.assertIn("go{version}", draft["download"][0]["urls"][0])


if __name__ == "__main__":
    unittest.main()
