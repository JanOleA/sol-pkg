#!/usr/bin/env python3
"""book: open a package's page in the books (BLFS, SLFS, LFS), for a quick look.

Usage: book.py PKG [--text [-s SECTION]] [--url] [--book blfs|slfs|lfs]

The page is found as bookdiff finds it, in the books in books/ (the same
version bookdiff compares with): a package of install_db or any page name
(x7driver, basicnet/wget, x7driver#libinput). A package with its own section
on a page of several (libinput on x7driver) opens at that section.

  (default)    open the page in the browser ($BROWSER, or xdg-open)
  --text       print the page as text (just the package's section, on a page
               of several), for reading in the terminal
  -s SECTION   with --text: only that part of the page: intro, kernel, deps,
               install, explanations, config, contents, or any words of a
               heading ("Configuring"); several: -s deps -s explanations
  --url        print the page's address on linuxfromscratch.org
  --book NAME  only look in that book
"""
import contextlib
import io
import re
import shutil
import sys
import textwrap
import webbrowser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import blfs_import as b  # noqa: E402

SITE = "https://www.linuxfromscratch.org"
# -s names for the headings the books use (each matches a heading containing it)
SECTIONS = {"intro": "introduction", "kernel": "kernel configuration", "deps": "dependencies",
            "install": "installation of", "explanations": "command explanations",
            "config": "configuring", "contents": "contents"}
BLOCK_TAGS = {"p", "div", "table", "tr", "ul", "ol", "dl", "dt", "dd", "li", "blockquote", "br", "h1",
              "h2", "h3", "h4", "h5", "h6"}
SKIP_CLASSES = {"navheader", "navfooter", "toc"}


def roots(only: str | None = None) -> dict[str, Path]:
    """book name -> its HTML pages, in the order pages are looked up."""
    out = {}
    for name in (only,) if only else b.search_books():
        with contextlib.redirect_stdout(io.StringIO()):
            root = b.book_root(name)
        if root is not None:
            out[name] = root
    return out


def locate(name: str, books: dict[str, Path]) -> tuple[str, Path, Path, str | None] | None:
    """(book, its root, the page, the package's section anchor or None) for a package
    or page name; None if no book has it."""
    lfs_pages = {v: k for k, v in b.LFS_NAMES.items()}  # elfutils is LFS's libelf page
    for book_name, root in books.items():
        for page in dict.fromkeys((lfs_pages.get(name, name), name, name.lower())):
            try:
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    path, only = b.find_page(root, page, b.db_chapters(book_name))
            except (LookupError, SystemExit):
                continue
            anchor = only
            if anchor is None and "#" not in page:
                sections = [s for s, _ in b.package_sections(b.parse_html(path.read_text(encoding="utf-8")))]
                anchor = next((s for s in sections if s in (name, name.lower())), None)
            return book_name, root, path, anchor
    return None


def file_uri(path: Path, anchor: str | None = None) -> str:
    return path.resolve().as_uri() + (f"#{anchor}" if anchor else "")


def site_url(book_name: str, root: Path, path: Path, anchor: str | None = None) -> str:
    """The page on linuxfromscratch.org, for the version of the book in books/
    (BLFS: /blfs/view/13.1-systemd/x/x7driver.html)."""
    index = (root / "index.html").read_text(encoding="utf-8", errors="replace")
    version = re.search(r'class="subtitle"[^>]*>\s*Version\s+(\S+?)\s*<', index)
    version = version[1] if version else "stable"
    title = re.search(r"<title>(.*?)</title>", index, re.S)
    systemd = "systemd" in version or bool(title and "systemd" in title[1])
    if re.match(r"r\d|#", version):
        # rendered from a git checkout (git describe: r13.1-50, SLFS #ee5fb): the
        # development book, which has its own address
        version = {"lfs": "systemd" if systemd else "development",
                   "blfs": "systemd" if systemd else "svn"}.get(book_name, "dev")
    elif systemd and "systemd" not in version:
        version += "-systemd"  # BLFS's title says "systemd Edition", its version doesn't
    return f"{SITE}/{book_name}/view/{version}/{path.relative_to(root).as_posix()}" + (f"#{anchor}" if anchor else "")


def blocks(node: "b.Node") -> list[tuple[str, int, str]]:
    """The page as (kind, heading level, text): kind h (a heading), p (text) or pre
    (a command block, as it is)."""
    out: list[tuple[str, int, str]] = []
    buf: list[str] = []
    prefix = [""]  # a list item's "- ", put before its first text (which may be in a <p>)

    def flush() -> None:
        text = re.sub(r"\s+", " ", "".join(buf)).strip()
        buf.clear()
        if text:
            out.append(("p", 0, prefix[0] + text))
            prefix[0] = ""

    def walk(n) -> None:
        if isinstance(n, str):
            buf.append(n)
            return
        if set(n.classes) & SKIP_CLASSES or n.tag in ("script", "style", "head"):
            return
        if n.tag == "pre":
            flush()
            out.append(("pre", 0, n.raw_text().strip("\n")))
        elif re.fullmatch(r"h[1-6]", n.tag):
            flush()
            out.append(("h", int(n.tag[1]), n.text()))
        elif n.tag in BLOCK_TAGS:
            flush()
            if n.tag in ("li", "dd"):
                prefix[0] = "- " if n.tag == "li" else "  "
            for c in n.children:
                walk(c)
            flush()
        else:
            for c in n.children:
                walk(c)

    walk(node)
    flush()
    return out


def section_node(doc: "b.Node", anchor: str) -> "b.Node":
    """The sect2 of a page of several packages that the anchor names."""
    for sect in doc.find_all("div", "sect2"):
        if any(n.attrs.get("id") == anchor for n in sect.iter()):
            return sect
    return doc


def select(page: list[tuple[str, int, str]], wanted: list[str]) -> list[tuple[str, int, str]]:
    """The parts of the page under the headings wanted names, each up to the next
    heading of its level or above."""
    keys = [SECTIONS.get(w.lower(), w.lower()) for w in wanted]
    out, level = [], None
    for kind, lvl, text in page:
        if kind == "h" and level is not None and lvl <= level:
            level = None
        if kind == "h" and level is None and any(k in text.lower() for k in keys):
            level = lvl
        if level is not None:
            out.append((kind, lvl, text))
    return out


def render(page: list[tuple[str, int, str]], width: int) -> str:
    lines: list[str] = []
    for kind, lvl, text in page:
        if kind == "h":
            lines += ["", f"{'#' * lvl} {text}", ""]
        elif kind == "pre":
            lines += ["    " + line for line in text.splitlines()] + [""]
        else:
            indent = re.match(r"(- |  )?", text)[0]
            lines += textwrap.wrap(text, width, subsequent_indent=" " * len(indent)) + [""]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip() + "\n"


def main(argv: list[str]) -> int:
    name, text, url, only_book, wanted = None, False, False, None, []
    it = iter(argv)
    for a in it:
        if a in ("-h", "--help"):
            print(__doc__)
            return 0
        elif a == "--text":
            text = True
        elif a == "-s":
            s = next(it, None)
            if s is None:
                print("-s needs a section: " + ", ".join(SECTIONS), file=sys.stderr)
                return 2
            wanted.append(s)
        elif a == "--url":
            url = True
        elif a == "--book":
            only_book = next(it, None)
            if only_book not in b.BOOK_NAMES:
                print(f"--book needs one of: {', '.join(b.BOOK_NAMES)}", file=sys.stderr)
                return 2
        elif a.startswith("-"):
            print(f"unknown option {a}", file=sys.stderr)
            return 2
        elif name is None:
            name = a
        else:
            print("name one package or page", file=sys.stderr)
            return 2
    if name is None:
        print(__doc__.split("\n\n")[1], file=sys.stderr)
        return 2
    if wanted:
        text = True
    books = roots(only_book)
    if not books:
        print(f"no books in {b.BOOKS_DIR}", file=sys.stderr)
        return 2
    found = locate(name, books)
    if found is None:
        print(f"{name}: no page in {', '.join(n.upper() for n in books)}", file=sys.stderr)
        return 1
    book_name, root, path, anchor = found
    if url:
        print(site_url(book_name, root, path, anchor))
        return 0
    if not text:
        uri = file_uri(path, anchor)
        print(f"{book_name.upper()} {path.relative_to(root)}{'#' + anchor if anchor else ''}", flush=True)
        if not webbrowser.open(uri):
            print(f"no browser found; open {uri}", file=sys.stderr)
            return 1
        return 0
    doc = b.parse_html(path.read_text(encoding="utf-8"))
    page = blocks(section_node(doc, anchor) if anchor else doc)
    if wanted:
        page = select(page, wanted)
        if not page:
            heads = [t for k, _, t in blocks(section_node(doc, anchor) if anchor else doc) if k == "h"]
            print(f"no such section; the headings are:\n  " + "\n  ".join(heads), file=sys.stderr)
            return 1
    width = min(shutil.get_terminal_size((100, 24)).columns, 100)
    sys.stdout.write(render(page, width))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except BrokenPipeError:  # piped into head or a pager that quit
        sys.exit(0)
