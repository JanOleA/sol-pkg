#!/usr/bin/env python3
"""Turn BLFS (or SLFS) book pages into draft package files.

Usage:
    blfs_import.py PAGE... [--book blfs|slfs] [--category NAME] [--force] [--diff] [--fetch-sums]

    PAGE          a package page of the book: wget, basicnet/wget or basicnet/wget.html.
                  A page with several packages (x7driver, python-modules, perl-modules,
                  ...) gives one draft per package, named after its anchor in the book;
                  for just one of them use x7driver#libinput, or the anchor alone:
                  libinput. With an LFS database (lfs_db, lfs_tools_db): a page of
                  its chapters, or a whole chapter (chapter05) in the book's order
    --book        look in this book only (default: BLFS, then SLFS for pages BLFS doesn't have)
    --category    category directory for the draft (default: from the book's chapter title)
    --force       overwrite an existing draft
    --diff        also show how the draft differs from the package in install_db/
    --fetch-sums  download files the book gives no checksum for (patches) and record their md5

Reads the books in books/: books/blfs-<version>/ is the HTML book, unpacked or as its
tarball (then unpacked once into .book-cache/); books/slfs-<version>/ holds SLFS's
DocBook XML sources, rendered into .book-cache/ with the book's Makefile (make,
xsltproc, xmllint and the DocBook XSL stylesheets), again when a source changes.
Any book may be a git checkout of its XML sources (books/lfs-git/), rendered the same way.
It writes drafts/<category>/<name>.json, plus drafts/<category>/<name>/ for config
files the book creates with `cat > /etc/... << "EOF"`.

A draft is a starting point, not a finished package: everything the converter had
to guess is listed under "_review" in the draft (and printed). validate_db.py
rejects that key, so go through the list, fix what needs fixing, delete the key
and move the draft into install_db/.

After each draft it says whether the package is already in install_db, and which
of its required and recommended dependencies are not yet ("(draft)": one is
waiting in drafts/), so you can import those next.

A `make install-<unit>` from the BLFS Systemd Units package becomes
`make -C /usr/src/blfs-systemd-units install-<unit>` (as root), with the
blfs-systemd-units package as a required dependency.
"""
import contextlib
import difflib
import fnmatch
import hashlib
import html
import io
import json
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))  # the runtime modules
import sbu  # noqa: E402
import settings  # noqa: E402
from packages import PACKAGE_NAME_RE, download_filename, load_index, load_json  # noqa: E402
from settings import ROOT  # noqa: E402
from steps import parse_step  # noqa: E402

DEV_DIR = Path(__file__).resolve().parent
BOOKS_DIR = DEV_DIR / "books"
BOOK_NAMES = ("blfs", "slfs", "lfs")
CACHE_DIR = DEV_DIR / ".book-cache"


def search_books() -> tuple[str, ...]:
    """The books searched for a page, in this order (SLFS has packages BLFS doesn't:
    scenefx, socat, ...), or the book of the package database (lfs_db: the LFS
    book); --book picks one."""
    book = settings.get().db_settings.get("book")
    return (book,) if book else ("blfs", "slfs")


def drafts_dir() -> Path:
    """Drafts for install_db in drafts/, for another database in drafts/<its name>/."""
    name = settings.get().db_name
    return DEV_DIR / "drafts" if name == "install_db" else DEV_DIR / "drafts" / Path(name).name


VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "wbr"}
# The text before a command block that suggests the block is optional
# ("The GCC documentation recommends building GCC in a dedicated build directory" is not a choice)
# (not "If you are building on x86_64", which is about the machine)
OPTIONAL_HINT_RE = re.compile(r"\b(if you(?! are building on\b)|if desired|optional(ly)?|you (can|may)|documentation(?! recommends))\b", re.I)
DOC_HINT_RE = re.compile(r"\b(doc|docs|documentation|doxygen|gtk-?doc|gi-docgen|sphinx|api|manual|man[ -]?pages?|"
                         r"html|pdf|postscript|texi\w*|dvi)\b|/share/doc/|\bdoc/", re.I)
TEST_HINT_RE = re.compile(r"\b(to test|test suite|run the tests?|tests?,? (issue|run)|test the results"
                          r"|tests? (can|should|must|may) be run)\b", re.I)
# a command that runs a test suite, wherever it is: the Perl modules' standard
# "perl Makefile.PL && make && make test" has it in the build's block
# LFS's box before a test suite that must not be skipped ("the test suite for Glibc is
# considered critical"; GCC's "considered important"): its tests run even with
# --skip-tests ([critical], not [test]), and are may-fail (docs/lfs.md)
CRITICAL_TESTS_RE = re.compile(r"\btest suite\b.*\bconsidered (critical|important)\b", re.I | re.S)
TEST_CMD_IN_RE = re.compile(r"\b(make|ninja)\b.*\b(check|test)\b")
TEST_CMD_RE = re.compile(r"^(?:\w+=\S+\s+)*(?:make(?:\s+-[jksi]\S*)*\s+(?:test|check)|ninja(?:\s+-j\S*)*\s+test"
                         r"|meson\s+test|ctest)(?:\s|$)")
SIZE_RE = re.compile(r"([\d.]+)\s*([KMG])B", re.I)
# a sentence saying the tests need a graphical session or a D-Bus session bus
# ("An already active graphical session with a bus address is necessary to run the
# tests"); not one about a single test, or about what fails without one
TESTS_IN_RE = re.compile(r"\b(the tests|test suite|run the tests|to test the results|tests (must|need|should|require))", re.I)
GRAPHICAL_HINT_RE = re.compile(r"\bgraphical (session|environment)|\bX (session|Window display)|\bWayland session|"
                               r"\brunning X\b", re.I)
SESSION_BUS_HINT_RE = re.compile(r"\bbus address|\bsession bus\b", re.I)
NOT_ALL_TESTS_RE = re.compile(r"^\s*(one|some|several|a few)\b|\bfail|\bvia an? (SSH or )?graphical", re.I)


def test_session_tags(text: str) -> tuple[list[str], list[str]]:
    """([graphical] / [session-bus] the page's test steps need, the sentences saying so)."""
    tags, why = [], []
    for sentence in re.split(r"(?<=[.!?])\s+", " ".join(text.split())):
        if not TESTS_IN_RE.search(sentence) or NOT_ALL_TESTS_RE.search(sentence):
            continue
        found = [t for t, r in (("graphical", GRAPHICAL_HINT_RE), ("session-bus", SESSION_BUS_HINT_RE))
                 if r.search(sentence) and t not in tags]
        if found:
            tags += found
            why.append(sentence[:300])
    return tags, why


# ---------------------------------------------------------------- a minimal DOM

class Node:
    def __init__(self, tag: str, attrs: dict, parent: "Node | None"):
        self.tag, self.attrs, self.parent = tag, attrs, parent
        self.children: list["Node | str"] = []

    @property
    def classes(self) -> list[str]:
        return (self.attrs.get("class") or "").split()

    def raw_text(self) -> str:
        return "".join(c if isinstance(c, str) else c.raw_text() for c in self.children)

    def text(self) -> str:
        return re.sub(r"\s+", " ", self.raw_text()).strip()

    def iter(self):
        yield self
        for c in self.children:
            if isinstance(c, Node):
                yield from c.iter()

    def find_all(self, tag: str | None = None, cls: str | None = None) -> list["Node"]:
        return [n for n in self.iter() if (tag is None or n.tag == tag) and (cls is None or cls in n.classes)]

    def find(self, tag: str | None = None, cls: str | None = None) -> "Node | None":
        found = self.find_all(tag, cls)
        return found[0] if found else None


class TreeBuilder(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Node("#root", {}, None)
        self.cur = self.root

    def handle_starttag(self, tag, attrs):
        node = Node(tag, dict(attrs), self.cur)
        self.cur.children.append(node)
        if tag not in VOID_TAGS:
            self.cur = node

    def handle_startendtag(self, tag, attrs):
        self.cur.children.append(Node(tag, dict(attrs), self.cur))

    def handle_endtag(self, tag):
        n = self.cur
        while n is not self.root and n.tag != tag:
            n = n.parent
        if n is not self.root:
            self.cur = n.parent

    def handle_data(self, data):
        self.cur.children.append(data)


def parse_html(text: str) -> Node:
    b = TreeBuilder()
    b.feed(text)
    b.close()
    return b.root


# ---------------------------------------------------------------- the book

def book_source(name: str) -> Path | None:
    """books/<name>-<version>/ (or books/<name>/), None if that book isn't there."""
    if not BOOKS_DIR.is_dir():
        return None
    hits = sorted(d for d in BOOKS_DIR.iterdir()
                  if d.is_dir() and (d.name == name or d.name.startswith(f"{name}-")))
    if len(hits) > 1:
        sys.exit(f"error: several {name} books in {BOOKS_DIR.relative_to(ROOT)}/; keep only one: "
                 + ", ".join(d.name for d in hits))
    return hits[0] if hits else None


def book_root(name: str) -> Path | None:
    """The HTML pages of a book in books/: an unpacked HTML book is used as it is,
    an HTML tarball is unpacked into .book-cache/, and a book's XML sources (SLFS
    only comes as XML) are rendered into .book-cache/ with its own Makefile."""
    src = book_source(name)
    if src is None:
        return None
    if (src / "index.html").exists():
        return src
    # XML sources first: a checkout may hold tarballs its Makefile made (LFS's
    # lfs-bootscripts-*.tar.xz), which aren't the book
    if (src / "index.xml").exists() and (src / "Makefile").exists():
        return render_book(src)
    tarballs = sorted(src.glob("*.tar.*"))
    if len(tarballs) > 1:
        sys.exit(f"error: several book tarballs in {src.relative_to(ROOT)}/; keep only one: "
                 + ", ".join(t.name for t in tarballs))
    if tarballs:
        return unpack_book(tarballs[0])
    sys.exit(f"error: {src.relative_to(ROOT)}/ has no index.html, HTML tarball or XML sources (index.xml)")


def book_stab(src: Path) -> str:
    """SLFS's STAB for rendering src: release for a copy without git or a checkout at
    a release tag, development for one past it (its links and patch URLs are then the
    development books', and its version git describe's, #c6f7)."""
    if not (src / ".git").exists() or shutil.which("git") is None:
        return "release"
    r = subprocess.run(["git", "-C", str(src), "describe", "--tags", "--exact-match"],
                       capture_output=True, text=True)
    return "release" if r.returncode == 0 else "development"


def render_book(src: Path) -> Path:
    """Render a book's DocBook XML into chunked HTML in .book-cache/<dir name>/,
    again whenever a source file is newer than the last rendering. Rendered from a
    copy, since the Makefile writes version.ent and conditional.ent next to the sources."""
    dest = CACHE_DIR / src.name
    stamp = dest / ".rendered"
    # not .git's files: a git fetch changes them, not the book
    newest = max(p.stat().st_mtime for p in src.rglob("*")
                 if p.is_file() and ".git" not in p.relative_to(src).parts)
    if stamp.exists() and stamp.stat().st_mtime >= newest:
        return dest
    for tool in ("make", "xsltproc", "xmllint"):
        if shutil.which(tool) is None:
            sys.exit(f"error: rendering {src.relative_to(ROOT)}/ needs {tool} (and the DocBook XSL stylesheets)")
    print(f"Rendering {src.relative_to(ROOT)}/ into {dest.relative_to(ROOT)}/ ...", file=sys.stderr)
    if dest.exists():
        shutil.rmtree(dest)
    # the chunked HTML is `html` in BLFS's and SLFS's Makefiles, `book` in LFS's
    makefile = (src / "Makefile").read_text(errors="replace")
    target = "html" if re.search(r"^html\s*:", makefile, re.M) else "book"
    with tempfile.TemporaryDirectory() as tmp:
        # a copy with .git, which git-version.sh asks for the version (r13.1-50)
        work = Path(tmp) / src.name
        shutil.copytree(src, work, symlinks=True)
        # REV=systemd: the systemd edition. STAB (SLFS): the release or the development
        # book (book_stab). RENDERTMP: the intermediate files, which LFS's and BLFS's
        # Makefiles put in ~/tmp. tidy is optional (the Makefile ignores it failing)
        r = subprocess.run(["make", target, "REV=systemd", f"STAB={book_stab(src)}", f"BASEDIR={dest}",
                            f"RENDERTMP={Path(tmp) / 'render'}"], cwd=work, capture_output=True, text=True)
    if r.returncode != 0 or not (dest / "index.html").exists():
        out = "\n".join((r.stdout + r.stderr).strip().splitlines()[-20:])
        sys.exit(f"error: rendering {src.relative_to(ROOT)}/ failed:\n{out}")
    stamp.touch()
    return dest


def unpack_book(tarball: Path) -> Path:
    dest = CACHE_DIR / tarball.name.split(".tar.")[0]
    tarballs = [tarball]
    if not (dest / "index.html").exists():
        print(f"Unpacking {tarballs[0].name} into {dest.relative_to(ROOT)}/ ...", file=sys.stderr)
        dest.mkdir(parents=True, exist_ok=True)
        with tarfile.open(tarballs[0]) as tf:
            tf.extractall(dest, filter="data")
        # the tarball may or may not have a top-level directory
        if not (dest / "index.html").exists():
            subdirs = [d for d in dest.iterdir() if d.is_dir()]
            if len(subdirs) == 1 and (subdirs[0] / "index.html").exists():
                for item in subdirs[0].iterdir():
                    item.rename(dest / item.name)
                subdirs[0].rmdir()
    return dest


def package_sections(doc: "Node") -> list[tuple[str, "Node"]]:
    """(anchor, section) for each package of a page with several (x7driver,
    python-modules, ...): a sect2 with its own package block. [] for a normal page."""
    out = []
    for sect in doc.find_all("div", "sect2"):
        h2 = sect.find("h2")
        anchor = h2.find("a") if h2 else None
        if anchor is not None and sect.find("div", "package") is not None:
            out.append((anchor.attrs.get("id", ""), sect))
    return out


# a link to another book's page: .../blfs/view/13.1-systemd/x/x7driver.html#libinput
def _opens_providers(text: str) -> bool:
    """Whether the text after a dependency's link opens a bracket of providers for
    the next item: ", GBM (" (libgbm or Mesa), not " (runtime" or ", Xvfb (from"."""
    head, _, tail = text.rpartition("(")
    name = re.split(r"[,;]|\band\b", head)[-1]
    return bool(name.strip()) and not tail.strip()


BOOK_LINK_RE = re.compile(r"linuxfromscratch\.org/(blfs|slfs|glfs)/view/[^/]+/(?:[^/#]+/)*([\w.+-]+)\.html"
                          r"(?:#([\w.+-]+))?")
SECTION_ANCHOR_RE = re.compile(r'<h2 class="sect2">\s*<a id="([^"]+)"')


def find_section(book: Path, name: str) -> Path | None:
    """The page with a package section whose anchor is name (libinput -> x/x7driver.html)."""
    for path in sorted(book.glob("*/*.html")):
        text = path.read_text(encoding="utf-8")
        if name in SECTION_ANCHOR_RE.findall(text) and text.count('<div class="package"') > 1:
            return path
    return None


def db_chapters(book_name: str) -> list[str] | None:
    """The chapters the package database comes from, if it is from that book
    (lfs_db: LFS chapter08, lfs_tools_db: chapter05 to chapter07)."""
    db = settings.get().db_settings
    return db.get("chapters") if db.get("book") == book_name else None


def find_page(book: Path, page: str, chapters: list[str] | None = None) -> tuple[Path, str | None]:
    """(page, the one package section to convert, or None for all of them).
    page: wget, basicnet/wget, wget.html, x7driver#libinput, or a section's
    anchor alone (libinput), looked up when no page has that name. chapters: look
    only in these (LFS: glibc is in chapter 5 and chapter 8)."""
    page, _, section = page.removesuffix(".html").partition("#")
    page = page.removesuffix(".html")
    if "/" in page:
        path = book / f"{page}.html"
        if path.is_file():
            return path, section or None
        raise LookupError(f"no page {page}.html")
    hits = sorted(book.glob(f"*/{page}.html"))
    if chapters is not None:
        hits = [h for h in hits if h.parent.name in chapters]
        if not hits:
            raise LookupError(f"no page {page}.html in {', '.join(chapters)}")
    if not hits and not section:
        path = find_section(book, page)
        if path is not None:
            return path, page
    if not hits:
        raise LookupError(f"no page or package section named {page}")
    if len(hits) > 1 and any(h.parent.name == "chapter08" for h in hits):
        hits = [h for h in hits if h.parent.name == "chapter08"]  # LFS: chapter 7 has temporary builds
    if len(hits) > 1:
        sys.exit(f"error: {page}.html is in several chapters; name one: "
                 + ", ".join(str(h.relative_to(book).with_suffix("")) for h in hits))
    return hits[0], section or None


# ---------------------------------------------------------------- helpers

def size_mb(text: str) -> float | None:
    m = SIZE_RE.search(text)
    if not m:
        return None
    n = float(m.group(1)) * {"K": 1 / 1024, "M": 1, "G": 1024}[m.group(2).upper()]
    return round(n, 1) if n >= 0.1 else round(n, 2)


SBU_RE = re.compile(r"([\d.]*\d)(?:\s*(?:to|-)\s*([\d.]*\d))?\s*SBU", re.I)


def parse_sbu(text: str) -> tuple[float | None, float | None]:
    """The book's "Estimated build time" -> (build, extra for tests), in SBU.

    "less than 0.1 SBU" counts as 0.1; "0.4 SBU (with tests)" has the tests in the
    build time; "1.2 SBU (add 0.5 SBU for tests)" and "... (add 2 to 5 SBU for
    tests, depending on disk speed)" give the tests separately (a range: its top).
    """
    num = lambda m: float(m.group(2) or m.group(1))
    found = list(SBU_RE.finditer(text))
    if not found:
        return None, None
    build, tests = num(found[0]), None
    for m in found[1:]:
        # the rest of the clause the number is in: "for tests", "for docs", ...
        clause = re.split(r"[;,)]|\band\b", text[m.end():], maxsplit=1)[0]
        if tests is None and re.search(r"\btest|\bchecks?\b", clause, re.I):
            tests = num(m)
    tidy = lambda x: None if x is None else int(x) if x == int(x) else x
    return tidy(build), tidy(tests)


def parse_sbu_jobs(text: str) -> int | None:
    """The jobs the book timed a build with ("11 SBU (using parallelism=8)"), if so
    many that the time has a rate of its own (lib/sbu.py), else None."""
    m = re.search(r"\bparallelism\s*=\s*(\d+)", text, re.I)
    return int(m.group(1)) if m and sbu.is_wide(int(m.group(1))) else None


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def version_re(version: str) -> re.Pattern:
    return re.compile(r"(?<![0-9.])" + re.escape(version) + r"(?![0-9])")


def flatten_blocks(node: Node) -> list[tuple[str, Node]]:
    """The section's content in document order: ('p'|'pre'|'h'|'admon'|'list', node)."""
    out = []
    for c in node.children:
        if not isinstance(c, Node):
            continue
        if c.tag == "pre":
            out.append(("pre", c))
        elif c.tag == "p":
            out.append(("p", c))
        elif c.tag in ("h2", "h3", "h4", "h5"):
            out.append(("h", c))
        elif c.tag == "div" and "admon" in c.classes:
            out.append(("admon", c))
        else:
            out.extend(flatten_blocks(c))
    return out


NEGATIVE_SWITCH_RE = re.compile(r"^--(disable|without)-|=(false|disabled|off|no|0)$", re.I)


# pip's own flags, which the Python module pages explain once for all modules: not
# build choices of a package
PIP_FLAGS = {"--upgrade", "--force-reinstall", "--no-deps", "--no-build-isolation", "--no-index",
             "--no-user", "--no-cache-dir", "--user"}


def switch_option_name(switch: str) -> tuple[str, bool] | None:
    """An option name for a build switch, and whether the switch turns something
    off: '-D gtk_doc=true' -> ('gtk-doc', False), '--disable-static' -> ('static',
    True), '-D wallpaper=disabled' -> ('wallpaper', True),
    '-D OPENCV_EXTRA_MODULES_PATH=...' -> ('opencv-extra-modules-path', False)."""
    s = switch.strip()
    m = (re.match(r"^-D\s*([A-Za-z0-9_.-]+)", s) or re.match(r"^--(?:enable|with|disable|without)-([A-Za-z0-9_-]+)", s)
         or re.match(r"^--?([A-Za-z0-9][A-Za-z0-9_-]*)", s))
    if not m:
        return None
    name = re.sub(r"[^a-z0-9-]+", "-", m.group(1).lower().replace("_", "-")).strip("-")
    return (name, NEGATIVE_SWITCH_RE.search(s) is not None) if name else None


def paragraph_remarks(text: str, link_texts: list[str]) -> list[str | None]:
    """The parenthesised remark right after each link in a dependency paragraph,
    e.g. "libavif-1.4.2 (runtime, deprecated)" -> "runtime, deprecated"; None where
    there is none. Taken from the paragraph's text, so a remark that holds a link
    of its own ("(built after X)") is kept whole."""
    text = " ".join(text.split())
    out, pos = [], 0
    for lt in link_texts:
        lt = " ".join(lt.split())
        i = text.find(lt, pos) if lt else -1
        if i < 0:
            out.append(None)
            continue
        pos = i + len(lt)
        rest = text[pos:]
        stripped = rest.lstrip()
        if not stripped.startswith("("):
            out.append(None)
            continue
        depth, start = 0, len(rest) - len(stripped)
        for j, ch in enumerate(rest[start:], start):
            depth += {"(": 1, ")": -1}.get(ch, 0)
            if depth == 0:
                out.append(" ".join(rest[start + 1:j].split()) or None)
                break
        else:
            out.append(None)
    return out


def split_list(text: str) -> list[str]:
    """'a, b and c' -> [a, b, c], leaving brace expansions like /etc/{a,b} whole."""
    out, depth, cur, i = [], 0, "", 0
    while i < len(text):
        ch = text[i]
        depth += (ch == "{") - (ch == "}")
        if depth == 0 and (ch == "," or text.startswith(" and ", i)):
            out.append(cur)
            cur = ""
            i += 1 if ch == "," else 5
            continue
        cur += ch
        i += 1
    out.append(cur)
    return [p.strip().rstrip(".") for p in out if p.strip()]


def step_range(first: int, last: int) -> str:
    return f"step {first}" if first == last else f"steps {first}-{last}"


def command_texts(p: Node) -> list[str]:
    return [n.text() for n in p.find_all(cls="command")]


# ---------------------------------------------------------------- shell commands

HEREDOC_START_RE = re.compile(r"^cat\s+>\s*(/\S+)\s+<<\s*\"?'?(\w+)'?\"?\s*(&&)?\s*$")
# `<< "EOF"` / `<< 'EOF'`: the body is taken literally; a bare `<< EOF` expands $VARS
QUOTED_HEREDOC_RE = re.compile(r"<<\s*[\"']")
EXPORT_LINE_RE = re.compile(r"^export\s+[A-Za-z_]\w*=\S+$")
# sentences about rebuilding one package after another, or cycles
_IN_SENTENCE = r"(?:[^.]|\.(?=\S))*"  # up to the end of the sentence; dots in versions are fine
REBUILD_HINT_RE = re.compile(rf"\b(re-?build|re-?install|re-?compil)\w*\b{_IN_SENTENCE}\b(after|once|when|before)\b|"
                             rf"\b(after|once|when|before)\b{_IN_SENTENCE}\b(re-?build|re-?install|re-?compil)\w*\b|"
                             r"circular dependenc", re.I)
CONTROL_RE = re.compile(r"^\s*(for|while|until|if|case|function|select)\b|^\s*\(|\{\s*$|^\s*\}")


def split_commands(text: str) -> list[str] | None:
    """Split a command block at top-level '&&' line ends and newlines into separate
    commands, joining '\\' continuations onto one line. None if the block has
    constructs this simple splitter can't see through (loops, ifs, heredocs, subshells)."""
    lines = [l.rstrip() for l in text.strip("\n").split("\n")]
    if any("<<" in l or CONTROL_RE.search(l) for l in lines):
        return None
    cmds, cur = [], []
    for line in lines:
        if not line.strip() and not cur:
            continue
        if line.endswith("\\"):
            cur.append(line[:-1].strip())
            continue
        if re.search(r"(\|\||\|)$", line):
            cur.append(line.strip())
            continue
        cur.append(line.strip().removesuffix("&&").rstrip())
        cmd = " ".join(p for p in cur if p)
        if cmd:
            cmds.append(cmd)
        cur = []
    if cur:
        cmds.append(" ".join(p for p in cur if p))
    return cmds


DIR_STACK_RE = re.compile(r"^(pushd|popd)\b")


# BLFS Systemd Units: the importer's way of installing a unit from it (see the
# blfs-systemd-units package, which keeps the tree at this path)
SYSTEMD_UNITS_PKG = "blfs-systemd-units"
SYSTEMD_UNITS_DIR = "/usr/src/blfs-systemd-units"
UNIT_INSTALL_RE = re.compile(r"^make (install-[\w-]+)$")
# the book's words for "install this unit if you want the daemon started at boot"
BOOT_HINT_RE = re.compile(r"\b(at (system )?boot|bootup|startup|only need|if you (need|want))\b", re.I)

# Python venvs for tests: each step runs in a new shell and only variables carry
# over, so `deactivate` (a function from activate) would not exist in a later
# step. Steps call the venv's programs by path instead.
VENV_ACTIVATE_RE = re.compile(r"^(?:source|\.) +(\S+)/bin/activate$")
VENV_CMD_RE = re.compile(r"^((?:\w+=\S* +)*)(python3?|pip3?|pytest)\b")


def in_venv(cmd: str, venv: str) -> str:
    """cmd with python/pip (after any VAR=value prefixes) run from the venv."""
    def repl(m: re.Match) -> str:
        prog = m.group(2)
        prog = "python3 -m pytest" if prog == "pytest" else prog
        return f"{m.group(1)}{venv}/bin/{prog}"
    return VENV_CMD_RE.sub(repl, cmd, count=1)


def links_systemd_units(node: Node) -> bool:
    """Whether the div around a command block links to the book's BLFS Systemd Units
    page: then its `make install-<unit>` is run in that package, not this one."""
    while node is not None and node.tag != "div":
        node = node.parent
    return node is not None and any(
        Path(a.attrs.get("href", "").partition("#")[0]).stem == "systemd-units" for a in node.find_all("a"))


def parallel_make(cmd: str) -> str:
    """A plain make, also after variables for it (libxcb: LC_ALL=en_US.UTF-8 make)."""
    m = re.fullmatch(r"((?:[A-Za-z_]\w*=\S*\s+)*)make", cmd.strip())
    return f"{m[1]}make -j{{build_jobs}}" if m else cmd


def group_dir_stack(cmds: list[str]) -> tuple[list[str], bool]:
    """Join each `pushd ...` through its matching `popd` into one multi-line command:
    every step is a new bash, which keeps the current directory but not pushd's
    directory stack, so a popd in a later step would fail. Returns (commands,
    whether a pushd or popd had no partner in this block)."""
    out, group, depth, unmatched = [], [], 0, False
    for c in cmds:
        m = DIR_STACK_RE.match(c)
        if m and m.group(1) == "pushd":
            depth += 1
        elif m and m.group(1) == "popd":
            if depth == 0:
                unmatched = True
                out.append(c)
                continue
            depth -= 1
        if depth or group:
            group.append(parallel_make(c))
            if depth == 0:
                out.append("\n".join(group))
                group = []
        else:
            out.append(c)
    if group:  # a pushd without popd: keep its commands as separate steps
        unmatched = True
        out.extend(group)
    return out, unmatched


def extract_config_files(text: str) -> list[tuple[str, str]]:
    """Split a block into ('cmd', text) and ('file', '/abs/path\\0content') parts,
    pulling out `cat > /abs/path << "EOF" ... EOF` heredocs.

    A heredoc with an unquoted delimiter (`<< EOF`) whose body uses $ or `
    is filled in by the shell (e.g. Exec=$QT6PREFIX/bin/assistant), so copying
    it as a file would be wrong: it becomes a ('heredoc', '/abs/path\\0command')
    part, kept as one shell step."""
    parts, buf = [], []
    lines = text.strip("\n").split("\n")
    i = 0
    while i < len(lines):
        m = HEREDOC_START_RE.match(lines[i].strip())
        if m:
            end = next((j for j in range(i + 1, len(lines)) if lines[j] == m.group(2)), None)
            if end is not None:
                if buf:
                    parts.append(("cmd", "\n".join(buf)))
                    buf = []
                body = lines[i + 1:end]
                if not QUOTED_HEREDOC_RE.search(lines[i]) and any("$" in l or "`" in l for l in body):
                    start = lines[i].strip().removesuffix("&&").rstrip()
                    parts.append(("heredoc", m.group(1) + "\0" + "\n".join([start, *body, lines[end]])))
                else:
                    parts.append(("file", m.group(1) + "\0" + "\n".join(body) + "\n"))
                i = end + 1
                continue
        buf.append(lines[i])
        i += 1
    if buf and "\n".join(buf).strip():
        parts.append(("cmd", "\n".join(buf)))
    return parts


# ---------------------------------------------------------------- the converter

# a dependency that is installed after the package, not before: "Required (Runtime)",
# "Recommended (at run time)", "(runtime)" after a link, and cups's "Required (Postinstall)"
RUNTIME_RE = re.compile(r"\brun[\s-]?time\b|\bpost-?install", re.I)


class Converter:
    def __init__(self, page: Path, book: Path, doc: Node | None = None,
                 section: tuple[str, Node] | None = None):
        """section: (anchor, node) to convert one package of a page with several."""
        self.page, self.book = page, book
        self.doc = doc or parse_html(page.read_text(encoding="utf-8"))
        # everything about the package is looked up inside scope; in a section,
        # its headings are one level lower (h4 instead of h3, h5 instead of h4)
        if section is None:
            self.name, self.scope, self.h_sec, self.h_sub = page.stem, self.doc, "h3", "h4"
        else:
            (self.name, self.scope), self.h_sec, self.h_sub = section, "h4", "h5"
        self.review: list[str] = []
        self.files: dict[str, str] = {}  # path inside the files dir -> content
        self.uses_units = False  # a step installs a unit from blfs-systemd-units
        self.venv: str | None = None  # venv activated by an earlier command, until deactivate
        self.dep_notes: dict[str, str] = {}  # dependency -> the book's remark on it
        self.one_of: list[list[str]] = []    # alternatives: "GTK-3 or GTK-4", "one of Lynx, Links, or W3m"
        self.options: dict[str, dict] = {}   # options created from the book's text (besides docs/tests)

    def note(self, msg: str) -> None:
        self.review.append(msg)

    # -- page level

    def check_page(self) -> Node:
        packages = self.scope.find_all("div", "package")
        if len(packages) != 1:
            what = "no package section" if not packages else f"{len(packages)} packages"
            sys.exit(f"error: {self.page.relative_to(self.book)} has {what} and no sections "
                     "with one package each; the converter can't split it")
        if not PACKAGE_NAME_RE.match(self.name):
            sys.exit(f"error: '{self.name}' is not a valid package name")
        return packages[0]

    def title_version(self) -> str:
        h = self.scope.find("h1" if self.scope is self.doc else "h2")
        title = h.text() if h else ""
        # "Xorg Evdev Driver-2.11.0", "LWP (libwww-perl-6.83)", "texlive-20260301-source",
        # "Avahi-0.9-rc5" (a pre-release suffix is part of the version),
        # or with a space: "libevdev 1.13.6"
        m = (re.search(r"-(\d[\w.+~]*(?:-(?:rc|alpha|beta|pre)\d*)?)(?:[\s)]|-[A-Za-z]+\s*$|$)", title)
             or re.search(r"\s(\d[\w.+~]*)\s*$", title)
             # or between words: "Kea 3.0.2 DHCP Server"
             or re.search(r"\s(\d+(?:\.\d+)+)\s", title))
        if not m:
            sys.exit(f"error: cannot find a version in the page title '{title}'")
        return m.group(1)

    def chapter(self) -> str:
        nav = self.doc.find("div", "navheader")
        h3 = nav.find("h3") if nav else None
        title = re.sub(r"^Chapter\s+[\d.]+\s*\.?\s*", "", h3.text() if h3 else "", flags=re.I)
        return slug(title) or self.page.parent.name

    # -- package information

    def info_items(self, package: Node, heading: str | None) -> list[Node]:
        """The <p> of each list item under the heading named heading (up to the next
        one); heading None: the items before the first heading (SLFS lists "Download:"
        in the introduction, without a "Package Information" heading)."""
        items, seen_heading = [], heading is None
        for n in package.iter():
            # not a Note box's title (SLFS: class="title"; BLFS: an <h3> in div.admon, as
            # between lightdm's "Additional download" and the greeter's download)
            if n.tag == self.h_sec and "title" not in n.classes and not (n.parent and "admon" in n.parent.classes):
                if seen_heading:
                    break
                seen_heading = heading is not None and n.text().lower() == heading.lower()
            elif seen_heading and n.tag == "p" and (n.parent.tag == "li" or "title" in n.classes):
                items.append(n)
        return items

    def downloads(self, package: Node) -> tuple[list[dict], float | None, float | None]:
        main = {"urls": [], "sums": {}}
        dl_size = inst_size = None
        self.sbu = self.sbu_tests = self.sbu_jobs = None
        # "Package Information", or with a name when the page has more than one
        # download: "Lightdm Package Information", "Back Ends Package Information" (sane)
        titles = [h.text().strip() for h in package.find_all(self.h_sec) if "title" not in h.classes]
        main_heading = next((t for t in titles if t.lower() == "package information"),
                            next((t for t in titles if t.lower().endswith(" package information")
                                  and not t.lower().startswith("binary ")), "Package Information"))
        info = self.info_items(package, main_heading)
        if not info:
            info = self.info_items(package, None)
            if info:
                self.note("no Package Information section (SLFS): the download is from the introduction, "
                          "and there are no sizes, checksum or build time to take; fill them in")
        for p in info:
            label, _, value = p.text().partition(":")
            label = label.strip().lower()
            link = p.find("a")
            if (label.startswith("download (") or label == "download") and link is not None:
                main["urls"].append(link.attrs.get("href", "").strip())
            elif label == "download md5 sum":
                main["sums"]["md5sum"] = value.strip()
            elif label == "download size":
                dl_size = size_mb(value)
            elif label == "estimated disk space required":
                inst_size = size_mb(value)
            elif label == "estimated build time":
                self.sbu, self.sbu_tests = parse_sbu(value)
                self.sbu_jobs = parse_sbu_jobs(value)
                if self.sbu is None:
                    self.note(f"no SBU estimate in '{p.text().strip()}'; set sbu by hand if you know it")
            else:
                self.note(f"Package Information has an entry the converter doesn't know: '{p.text()}'")
        if not main["urls"]:
            sys.exit("error: no download URL in Package Information")
        if not main["sums"]:
            self.note("the book gives no MD5 sum for the source tarball")
        items = [main]

        # "Additional Downloads", "Optional Download", "Required Additional Download",
        # "Binary Package Information", ...: every other heading about downloads
        headings = [h.text() for h in package.find_all(self.h_sec)
                    if h.text().strip() != main_heading
                    and re.search(r"download|package information", h.text(), re.I)]
        for heading in headings:
            if heading.lower() not in ("additional downloads", "additional download"):
                self.note(f"downloads taken from the section '{heading}'; check them")
            heading_optional = bool(re.search(r"\boptional\b", heading, re.I))
            self._extra_downloads(package, heading, heading_optional, items)
        items = [i for i in items if i["urls"]]
        for i in items[1:]:
            if not i["sums"]:
                self.note(f"the book gives no checksum for {download_filename(i['urls'][0])}; "
                          "rerun with --fetch-sums or fill in its md5sum")
        return items, dl_size, inst_size

    def _extra_downloads(self, package: Node, heading: str, heading_optional: bool, items: list[dict]) -> None:
        def new_item(urls: list[str], optional: bool) -> dict:
            item = {"urls": urls, "sums": {}}
            if optional:
                item["option"] = "?"  # settled in convert(), from the steps that use it
            items.append(item)
            return item

        cur = None
        for p in self.info_items(package, heading):
            text = p.text()
            label, _, value = text.partition(":")
            label_l = label.strip().lower()
            link = p.find("a")
            url = link.attrs.get("href", "").strip() if link is not None else None
            if url and label_l.startswith("download ("):
                if cur is not None and not cur["urls"]:
                    cur["urls"].append(url)
                elif cur is not None and download_filename(cur["urls"][0]) == download_filename(url):
                    cur["urls"].append(url)  # another mirror
                else:
                    cur = new_item([url], heading_optional)
            elif url and ":" in text:
                if label_l.startswith("required"):
                    optional = False
                elif label_l.startswith(("optional", "recommended")):
                    optional = True
                else:
                    optional = heading_optional
                cur = new_item([url], optional)
                if optional:
                    self.note(f"download '{download_filename(url)}' is marked optional (book: '{label.strip()}'); "
                              "check that only optional steps use it")
                if len(text.partition(url)[2].strip()) > 1:
                    self.note(f"the book says about {download_filename(url)}: '{text}'")
            elif "md5 sum" in label_l and cur is not None:
                cur["sums"]["md5sum"] = value.strip()
            elif re.search(r"size|estimated", label_l):
                continue
            elif not url and len(text) < 60 and ":" not in text:
                # a heading such as "Optional Documentation" for the items that follow;
                # documentation is never needed to build, e.g. freetype's "Additional Documentation"
                optional = heading_optional or text.lower().startswith(("optional", "recommended")) \
                    or "documentation" in text.lower()
                cur = new_item([], optional)
                if optional and not heading_optional:
                    self.note(f"the downloads under '{text}' are marked optional; check that only "
                              "optional steps use them")
            else:
                self.note(f"'{heading}' text not converted: '{text}'")

    def dependencies(self, package: Node) -> dict:
        deps = {"required": [], "recommended": [], "optional": []}
        runtime = []
        heading = ""
        # The book marks each dependency list with its kind (<p class="required">,
        # ...), so those are what is read, wherever they are: libgudev's page has
        # no "Dependencies" heading. Headings inside note boxes are not section
        # headings (graphviz has a note right after its "Dependencies" heading).
        list_kind = None  # an empty <p class="recommended"> followed by a list (mesa): the items' kind
        for n in package.iter():
            if self._in_admon(n, package):
                continue
            if n.tag == self.h_sec:
                heading, list_kind = "", None
            elif n.tag == self.h_sub:
                heading, list_kind = n.text(), None
            elif n.tag == "p" and list_kind and not n.classes and n.parent is not None and n.parent.tag == "li":
                self._deps_paragraph(n, list_kind, heading, deps, runtime)
            elif n.tag == "p":
                kind = next((c for c in n.classes if c in deps), None)
                list_kind = kind if kind and not n.find("a") and not n.text() else None
                if kind is None and n.classes:
                    # a misspelt class (tesseract has <p class="requrired">): go by the
                    # heading above it if that names a kind
                    kind = next((k for k in deps if heading.strip().lower().startswith(k)), None)
                    if kind is not None:
                        self.note(f"a dependency list has class '{' '.join(n.classes)}'; read as {kind} "
                                  f"from its heading '{heading.strip()}'")
                if kind is None:
                    continue
                self._deps_paragraph(n, kind, heading, deps, runtime)
        if runtime:
            deps["runtime"] = runtime
        return deps

    _package_pages: dict[Path, bool] = {}

    def _is_package_page(self, href: str) -> bool:
        """Whether the book page a link points to could be a package: it has a package
        block, or at least commands (config pages like tex-path, frameworks6). Pages
        that only explain or list choices (x/installing.html, server/mail.html) can't."""
        path = (self.page.parent / href).resolve()
        if path not in self._package_pages:
            try:
                text = path.read_text(encoding="utf-8")
                self._package_pages[path] = ('<div class="package"' in text
                                             or re.search(r'<pre class="(userinput|root)"', text) is not None)
            except OSError:
                self._package_pages[path] = True  # not in the book: let the name through as before
        return self._package_pages[path]

    def _link_package(self, a: Node) -> str | None:
        """The package a dependency link names: a page of this book (or a section's
        anchor), a page of another LFS book by URL, or an outside link's text."""
        href = a.attrs.get("href", "")
        target, _, anchor = href.partition("#")
        if "xref" in a.classes:
            if target and not anchor and not self._is_package_page(target):
                return None
            stem = Path(target).stem
            return anchor if anchor and anchor != stem else stem
        m = BOOK_LINK_RE.search(href)
        if m:
            _, stem, anchor = m.groups()
            return anchor if anchor and anchor != stem else stem
        name = slug(re.sub(r"-\d[\w.]*$", "", a.text()))
        return name if name and PACKAGE_NAME_RE.match(name) else None

    @staticmethod
    def _in_admon(n: Node, top: Node) -> bool:
        node = n
        while node is not None and node is not top:
            if node.tag == "div" and "admon" in node.classes:
                return True
            node = node.parent
        return False

    def _deps_paragraph(self, p: Node, kind: str, heading: str, deps: dict, runtime: list) -> None:
        heading_runtime = RUNTIME_RE.search(heading) is not None
        # text after each link, up to the next link, e.g. "(runtime, built after ...)"
        links, after, cur, lead = [], {}, None, ""

        def inline(children):
            # a link inside an element, e.g. the book's <span class="phrase">, which
            # wraps "Systemd-261.2 (runtime)": its own link, not text after the one before
            for c in children:
                if isinstance(c, Node) and c.tag != "a" and c.find("a") is not None:
                    yield from inline(c.children)
                else:
                    yield c

        for c in inline(p.children):
            if isinstance(c, Node) and c.tag == "a":
                cur = c
                links.append(c)
                after[id(c)] = ""
            elif cur is not None:
                after[id(cur)] += c if isinstance(c, str) else c.raw_text()
            else:
                lead += c if isinstance(c, str) else c.raw_text()
        remarks = dict(zip(map(id, links), paragraph_remarks(p.text(), [a.text() for a in links])))
        recorded: dict[int, str] = {}  # link -> the dependency it was recorded as
        nested_links: set[int] = set()

        def tracked(links):
            for a in links:
                n0 = len(deps[kind])
                yield a
                if len(deps[kind]) > n0:
                    recorded[id(a)] = deps[kind][-1]

        depth = 0
        previous = [None]  # the link before the one being looked at
        # "GBM (libgbm or Mesa)": a bracket right after a name that isn't a link holds
        # the packages that provide it, alternatives to each other (None: not in one)
        providers: list[str] | None = None

        def links_with_previous(links):
            for a in tracked(links):
                yield a
                previous[0] = a

        sentence_runtime = False  # "a backend is needed at runtime ..., such as A, B, and/or C"
        for a in links_with_previous(links):
            ctx = after[id(a)]
            # the text since the link before, without remarks in brackets: a sentence
            # that starts there and says "runtime" makes the links in it runtime ones
            lead_in = re.sub(r"\([^()]*\)", "", after[id(previous[0])] if previous[0] is not None else lead)
            # and a bracket closed or left open across links ("(runtime, built with" libvpx "), ")
            lead_in = re.sub(r"\([^)]*$", "", lead_in.rpartition(")")[2])
            sentences = re.split(r"[.;]\s", lead_in)
            if len(sentences) > 1:
                sentence_runtime = RUNTIME_RE.search(sentences[-1]) is not None
            elif RUNTIME_RE.search(lead_in):
                sentence_runtime = True
            if depth > 0:
                nested_links.add(id(a))
            # a link inside the parenthesised remark of the previous one ("built after X")
            nested = depth > 0
            depth += ctx.count("(") - ctx.count(")")
            if nested and providers is not None:
                name = self._link_package(a)
                if name:
                    if not any(name in v for v in deps.values()):
                        deps[kind].append(name)
                        if heading_runtime or sentence_runtime:
                            runtime.append(name)
                    if name not in providers:
                        providers.append(name)
                if depth <= 0:
                    if len(providers) >= 2:
                        self.one_of.append(providers)
                    providers = None
                continue
            if not nested and depth == 1 and _opens_providers(ctx):
                providers = []
            if "xref" not in a.classes:
                if nested:
                    continue
                m = BOOK_LINK_RE.search(a.attrs.get("href", ""))
                if m:
                    # SLFS links BLFS (and GLFS) pages by URL: the page (or a section's
                    # anchor) names the package, as when it's imported from that book
                    other, stem, anchor = m.groups()
                    name = anchor if anchor and anchor != stem else stem
                    if not any(name in v for v in deps.values()):
                        deps[kind].append(name)
                        self._remark(name, remarks[id(a)])
                        if heading_runtime or sentence_runtime or RUNTIME_RE.search(ctx.split(")")[0]):
                            runtime.append(name)  # SLFS: "Recommended Runtime" GPU drivers
                    if other != "blfs":
                        self.note(f"{kind} dependency '{a.text()}' is from the {other.upper()} book; "
                                  f"recorded as '{name}', check that it matches a package")
                    continue
                if "/lfs/view/" in a.attrs.get("href", ""):
                    self.note(f"{kind} dependency '{a.text()}' is from the LFS book; not recorded "
                              "(LFS packages are assumed to be installed)")
                    continue
                if re.match(r"\s*(https?|ftp)://", a.text()):
                    # "see https://wiki.linuxfromscratch.org/blfs/wiki/boost": a pointer, not a package
                    self.note(f"{kind} paragraph links {a.text().strip()}; not recorded as a dependency")
                    continue
                before = after[id(previous[0])] if previous[0] is not None else lead
                if (re.match(r"\s*(the|an?)\s", a.text(), re.I)
                        or re.search(r"\bfrom\s*$", before, re.I)):
                    # "or another theme, for example from the gnome-look website"
                    # (libcanberra): where to find one, not a package
                    self.note(f"{kind} paragraph links '{a.text().strip()}' ({a.attrs.get('href')}) "
                              f"as a place to find something; not recorded as a dependency")
                    continue
                name = slug(re.sub(r"-\d[\w.]*$", "", a.text()))
                if name and PACKAGE_NAME_RE.match(name) and not any(name in v for v in deps.values()):
                    deps[kind].append(name)
                    self._remark(name, remarks[id(a)])
                    if heading_runtime or sentence_runtime or RUNTIME_RE.search(ctx.split(")")[0]):
                        runtime.append(name)
                    self.note(f"{kind} dependency '{a.text()}' is not in the book ({a.attrs.get('href')}); "
                              f"recorded as '{name}'")
                continue
            href = a.attrs.get("href", "")
            target, _, anchor = href.partition("#")
            name = Path(target).stem
            if not nested and target and not anchor and not self._is_package_page(target):
                # e.g. "a graphical environment" -> x/installing.html
                self.note(f"{kind} dependency '{a.text()}' links to {target}, which is not a package "
                          f"page; not recorded: '{p.text()[:200]}'")
                continue
            if anchor and anchor != name:
                # a page with several packages (perl-modules.html#perl-http-daemon): the
                # anchor is the package's name, as when that page is imported
                name = anchor
            if nested:
                # "yasm-1.3.0 (or NASM-3.02)": an alternative to the one before it, not a remark
                before = previous[0]
                if (before is not None and id(before) in recorded and re.search(r"\(\s*or\s*$", after[id(before)])
                        and PACKAGE_NAME_RE.match(name) and not any(name in v for v in deps.values())):
                    first = recorded[id(before)]
                    deps[kind].append(name)
                    self.one_of.append([first, name])
                    if first in runtime:
                        runtime.append(name)
                    # the remark said "or NASM-3.02" (", for cryptography"): keep only the rest
                    rest = re.sub(r"^or\s+\S+(,\s*|\s*$)", "", self.dep_notes.get(first, ""))
                    if first in self.dep_notes:
                        if rest:
                            self.dep_notes[first] = rest
                        else:
                            del self.dep_notes[first]
                    continue
                self.note(f"'{name}' is mentioned in a remark about a {kind} dependency, not added: "
                          f"'{p.text()}'")
                continue
            if not PACKAGE_NAME_RE.match(name):
                self.note(f"{kind} dependency '{a.text()}' ({href}) has no usable package name")
                continue
            if name == self.name or any(name in v for v in deps.values()):
                continue
            deps[kind].append(name)
            self._remark(name, remarks[id(a)])
            if heading_runtime or sentence_runtime or RUNTIME_RE.search(ctx.split(")")[0]):
                runtime.append(name)
        self._alternatives(lead, [a for a in links if id(a) not in nested_links], links, after, recorded)

    def _alternatives(self, lead: str, top: list[Node], links: list[Node], after: dict[int, str],
                      recorded: dict[int, str]) -> None:
        """Groups of alternatives among a paragraph's dependencies: links joined by
        "or" ("GTK-3 or GTK-4", "cURL or Lynx or Wget"), or a list after "one of" /
        "either" ("one of Lynx, Links, or W3m", "at least one of: a, b, or c").
        Links inside another one's remark ("Xvfb (from Xorg-Server or Xwayland)")
        don't count; a group needs two recorded dependencies."""
        def clean(text: str) -> str:
            prev = None
            while prev != text:  # drop remarks, innermost first: "(or both)", "(for X (see below))"
                prev, text = text, re.sub(r"\([^()]*\)", "", text)
            # then a bracket left open or closed across links: "(NVIDIA (NVIDIA or
            # NVIDIA-r580) or Mesa)" is one choice of three
            return " ".join(text.replace("(", " ").replace(")", " ").split()).lower()

        # the text between each top-level link and the next one, with nested links' text
        seps = []
        for i, a in enumerate(top):
            j, text = links.index(a), after[id(a)]
            nxt = top[i + 1] if i + 1 < len(top) else None
            for b in links[j + 1:]:
                if b is nxt:
                    break
                text += b.text() + after[id(b)]
            seps.append(clean(text))
        group, listed, saw_or = [], False, False
        for i, a in enumerate(top):
            before = clean(lead) if i == 0 else seps[i - 1]
            if not group:
                listed = re.search(r"\b(one of|either)\s*:?$", before) is not None
                saw_or = False
            group.append(a)
            sep = seps[i]
            if re.fullmatch(r",? ?(and/)?or", sep):
                saw_or = True
                continue
            if sep == "," and not listed:
                # "A, B, C, and/or D": the whole list is one group (after a plain
                # "or", "A, B or C", only B and C are, as before)
                j = i
                while j < len(seps) and seps[j] == ",":
                    j += 1
                if j < len(seps) and re.fullmatch(r",? ?and/or", seps[j]):
                    continue
            if listed and not saw_or and sep == ",":
                continue
            names = [recorded[id(x)] for x in group if id(x) in recorded]
            if len(names) >= 2:
                self.one_of.append(names)
            group = []

    def _remark(self, name: str, remark: str | None) -> None:
        if remark:
            self.dep_notes[name] = remark

    # -- installation

    def steps(self, section: Node, where: str, steps: list[str]) -> None:
        """Append the section's commands to steps (so step numbers in notes are global)."""
        last_text = ""
        critical = False  # after LFS's "the test suite ... is considered critical" box
        for kind, node in flatten_blocks(section):
            if kind == "h":
                last_text = ""
                critical = False
                continue
            if kind == "admon":
                text = node.text()
                critical = critical or bool(CRITICAL_TESTS_RE.search(text))
                text = re.sub(r"^(Note|Important|Warning|Caution|Tip)\s*", "", text)
                self.note(f"{where} has a {node.classes[-1]} box: '{text[:300]}'")
                continue
            if kind == "p":
                last_text = node.text()
                if re.search(r"\btest", last_text, re.I):
                    cmds = [c for c in command_texts(node) if re.search(r"test|check", c)]
                    if cmds:
                        tags = ["test"]
                        if re.search(r"\b(fail|fails|failures?)\b", last_text, re.I):
                            tags.append("may-fail")
                        steps.append(f"user[{','.join(tags)}]: {cmds[0]}")
                        self.note(f"test step {len(steps) - 1} written from the text: '{last_text[:300]}'")
                continue
            # a command block; "screen" blocks only show sample output or files
            cls = node.classes
            if not {"userinput", "root", "test"} & set(cls):
                first_line = node.raw_text().strip().split("\n")[0]
                self.note(f"{where}: a sample block ('{first_line[:80]}') was not converted")
                continue
            role = "root" if "root" in cls else "user"
            tags = []
            if ("test" in cls or TEST_HINT_RE.search(last_text)) and not critical:
                tags.append("test")
            if OPTIONAL_HINT_RE.search(last_text):
                tags.insert(0, f"opt:{self._option_for(last_text, node.raw_text(), tags)}")
            text = node.raw_text()
            first = len(steps)
            for part, content in extract_config_files(text):
                if part == "heredoc":
                    path, cmd = content.split("\0", 1)
                    steps.append(self._step(role, tags, cmd))
                    self.note(f"step {len(steps) - 1} writes {path} with a heredoc that the shell fills in "
                              "($VARIABLES), so it is kept as a shell step rather than a config file; check "
                              "that the variables are set by then")
                    continue
                if part == "file":
                    path, body = content.split("\0", 1)
                    rel = path.lstrip("/")
                    arg = rel
                    if rel in self.files and self.files[rel] != body:
                        # the book writes this file twice (e.g. a temporary one for the tests)
                        n = 2
                        while f"alt{n}/{rel}" in self.files:
                            n += 1
                        rel = f"alt{n}/{rel}"
                        arg = f"{rel},{path}"
                        self.note(f"{path} is written twice with different contents; the version in "
                                  f"step {len(steps)} is stored as {rel}. If it's only for the tests, "
                                  "consider tagging the steps around it [test]")
                    self.files[rel] = body
                    steps.append(self._step(role, tags, f"{{config-file:{arg}}}"))
                    self.note(f"step {len(steps) - 1}: {path} is written to the files directory as {rel}; "
                              "check its contents and mode (default 644)")
                    continue
                cmds = split_commands(content)
                if cmds is None:
                    cmds = [content.strip("\n")]
                    self.note(f"step {len(steps)} is kept as one multi-line block: check it")
                else:
                    cmds, unmatched = group_dir_stack(cmds)
                    if unmatched:
                        self.note(f"{step_range(len(steps), len(steps) + len(cmds) - 1)}: a pushd or popd has no "
                                  "partner in the same block; the directory stack is not kept between steps, "
                                  "so use cd instead")
                units = links_systemd_units(node)
                # "Compile the package and generate the HTML documentation: make && make html":
                # the commands before the first documentation one are not [opt:docs] (what
                # follows it, like install-info for a built manual, still is)
                not_docs = 0
                if "opt:docs" in tags and len(cmds) > 1:
                    looks = [bool(DOC_HINT_RE.search(c)) for c in cmds]
                    if any(looks) and not all(looks):
                        not_docs = looks.index(True)
                untagged = [x for x in tags if x != "opt:docs"]
                ran_critical = False
                for n_cmd, c in enumerate(cmds):
                    m = UNIT_INSTALL_RE.match(c.strip()) if units else None
                    if m:
                        self.uses_units = True
                        self.note(f"step {len(steps)} installs a unit from {SYSTEMD_UNITS_PKG} (now a required "
                                  "dependency); it also enables the unit"
                                  + ("; the book shows it as a user command, but it has to run as root"
                                     if role != "root" else ""))
                        unit_tags = [x for x in tags if not x.startswith("opt:")]
                        if BOOT_HINT_RE.search(last_text):
                            # starting a daemon at boot is a choice: the shared option "service"
                            unit_tags.insert(0, "opt:service")
                            self.options.setdefault("service", {
                                "description": "install and enable the systemd unit: "
                                               + " ".join(last_text.split())[:250]})
                        steps.append(self._step("root", unit_tags, f"make -C {SYSTEMD_UNITS_DIR} {m.group(1)}"))
                        continue
                    m = VENV_ACTIVATE_RE.match(c.strip())
                    if m:
                        self.venv = m.group(1)
                        self.note(f"'{c.strip()}' was dropped (functions like deactivate don't carry over "
                                  f"between steps); python3, pip3 and pytest up to deactivate run from "
                                  f"{self.venv}/bin instead, starting at step {len(steps)}")
                        continue
                    if c.strip() == "deactivate" and self.venv:
                        self.venv = None
                        continue
                    if self.venv:
                        c = in_venv(c, self.venv)
                    step_tags = untagged if n_cmd < not_docs else tags
                    if critical and TEST_CMD_IN_RE.search(c):
                        step_tags = step_tags + ["critical", "may-fail"]
                        ran_critical = True
                        self.note(f"step {len(steps)} runs a test suite the book calls critical: [critical], so "
                                  "--skip-tests keeps it; may-fail, so look at its results")
                    elif "test" not in step_tags and TEST_CMD_RE.match(c.strip()):
                        step_tags = step_tags + ["test"]
                        self.note(f"step {len(steps)} tagged [test]: '{c.strip()[:80]}' runs the test suite")
                    steps.append(self._step(role, step_tags, c))
                if ran_critical:
                    critical = False  # what follows (checking the results) is an ordinary test step
            if tags:
                why = f"'{last_text[:200]}'" if last_text else "the block's class"
                self.note(f"{step_range(first, len(steps) - 1)} tagged [{','.join(tags)}] because of {why}")
            if where != "installation":
                self.note(f"from the {where} section, not the installation: {step_range(first, len(steps) - 1)}; "
                          "keep, tag or delete")

    def _option_for(self, text: str, cmd: str, tags: list[str]) -> str:
        """The option for steps the book offers as a choice: docs, tests (then also
        [test]), or a new option described by the book's sentence, to be named."""
        if "test" in tags:
            return "tests"
        if DOC_HINT_RE.search(text) or DOC_HINT_RE.search(cmd):
            return "docs"
        desc = " ".join(text.split())[:300]
        for name, d in self.options.items():
            if d["description"] == desc:
                return name
        name = "extra" if "extra" not in self.options else f"extra{len(self.options) + 1}"
        self.options[name] = {"description": desc}
        self.note(f"steps after '{desc[:120]}' got option '{name}': give it a better name (in the "
                  "steps' [opt:...] tags and in \"options\") and a shorter description")
        return name

    @staticmethod
    def _step(role: str, tags: list[str], cmd: str) -> str:
        cmd = parallel_make(cmd)
        return f"{role}[{','.join(tags)}]: {cmd}" if tags else f"{role}: {cmd}"

    def _settle_download_options(self, draft: dict) -> None:
        """An optional download belongs to the option of the steps that use it."""
        version = draft["meta"]["version"]
        for item in draft["download"]:
            if item.get("option") != "?":
                continue
            fname = download_filename(item["urls"][0])
            users = {t for s in draft["installation"] if fname in s or fname.replace(version, "{version}") in s
                     for t in (parse_step(s) or ("", [], ""))[1] if t.startswith("opt:")}
            if len(users) == 1:
                item["option"] = next(iter(users))[4:]
            else:
                item["option"] = "docs" if DOC_HINT_RE.search(fname) else "extra"
                if item["option"] == "extra" and "extra" not in self.options:
                    self.options["extra"] = {"description": f"the optional download {fname}"}
                self.note(f"download {fname} is optional in the book; it was given option "
                          f"'{item['option']}' (no step names one): check")

    def _switch_options(self, draft: dict, deps: dict) -> None:
        """Command Explanations write the switches a package can be built with but the
        book's commands don't use as <code class="option">: each becomes a draft
        option with the explanation as its description (and, if the explanation links
        one of the package's dependencies, that as what it needs). Where its
        {opt:NAME} goes in the commands is left to the review."""
        listed = {d for k in ("required", "recommended", "optional") for d in deps.get(k, [])}
        for section in self.scope.find_all("div", "commands"):
            for p in section.find_all("p"):
                code = p.find("code", "option")
                if code is None:
                    continue
                switch = code.text()
                if any(switch in s for s in draft["installation"]) or switch.strip() in PIP_FLAGS:
                    continue
                named = switch_option_name(switch)
                if not named or named[0] in self.options:
                    continue
                name, negative = named
                desc = p.text().partition(":")[2].strip() or p.text()
                # a switch that turns something off is the option's "off" text: the book's
                # own build (without the switch) is the option on
                opt = {"description": desc[:300], "off" if negative else "on": switch}
                needs = [Path(a.attrs.get("href", "")).stem for a in p.find_all("a")
                         if Path(a.attrs.get("href", "")).stem in listed]
                if needs:
                    opt["needs"] = sorted(set(needs))
                elif negative:
                    opt["default"] = True
                self.options[name] = opt
                self.note(f"option '{name}' drafted from the Command Explanations ('{switch}'): put "
                          f"{{opt:{name}}} in the command it belongs to, check its description and needs, "
                          "or delete it")

    # -- contents

    def contents(self) -> dict:
        out = {}
        content = self.scope.find("div", "content")
        if content is None:
            self.note("no Contents section")
            return out
        keys = {"program": "installed_programs", "librar": "installed_libraries", "director": "installed_directories"}
        for seg in content.find_all("div", "seg"):
            title = seg.find(cls="segtitle")
            body = seg.find(cls="segbody")
            if title is None or body is None:
                continue
            key = next((v for k, v in keys.items() if k in title.text().lower()), None)
            values = []
            for v in split_list(body.text()):
                if v.lower() == "none":
                    continue
                bare = re.sub(r"\s*\([^)]*\)\s*$", "", v)
                if bare != v:
                    self.note(f"Contents: remark removed from '{v}'")
                # "/usr/include/foo and optionally /usr/share/doc/foo-1.0"
                m = re.match(r"\(?(optionally|if enabled|possibly)\)?\s+(.*)", bare, re.I)
                if m:
                    bare = m.group(2)
                    self.note(f"Contents: '{bare}' is only there in some builds (book: '{m.group(1)}')")
                if " " in bare:
                    self.note(f"Contents: '{bare}' is a description, not a name; fix it by hand")
                values.append(bare)
            if key is None:
                if values:
                    self.note(f"Contents entry not converted: {title.text()} {', '.join(values)}")
                continue
            if values:
                out[key] = values
        return out

    # -- all together

    def prefix_exports(self) -> list[str]:
        """`export FOO=...` blocks outside the installation and configuration
        sections, e.g. qt6's "Setting the installation prefix" (QT6PREFIX). The
        steps need them, so they become the first steps."""
        steps = []
        skip = {"installation", "configuration"}
        for pre in self.scope.find_all("pre"):
            if not {"userinput", "root"} & set(pre.classes):
                continue
            node, inside = pre.parent, False
            while node is not None:
                if skip & set(node.classes):
                    inside = True
                    break
                node = node.parent
            if inside:
                continue
            lines = [l.strip().removesuffix("&&").strip() for l in pre.raw_text().strip().split("\n") if l.strip()]
            if lines and all(EXPORT_LINE_RE.match(l) for l in lines):
                for l in lines:
                    steps.append(self._step("user", [], l))
                    self.note(f"step {len(steps) - 1} ('{l}') is from outside the installation section; "
                              "the book sets it before building, check the value")
        return steps

    def rebuild_hints(self) -> None:
        """Notes for sentences that say to rebuild a package after another, or
        mention a cycle: candidates for meta.rebuilds, which the importer can't
        fill in itself (the wording, and which package it belongs on, vary)."""
        seen = set()
        for para in self.scope.find_all("p"):
            node, in_contents = para.parent, False
            while node is not None:
                if "content" in node.classes:
                    in_contents = True
                    break
                node = node.parent
            if in_contents:
                continue
            for sentence in re.split(r"(?<=[.!?])\s+", para.text()):
                if REBUILD_HINT_RE.search(sentence) and sentence not in seen:
                    seen.add(sentence)
                    self.note(f"the book mentions a rebuild or a cycle: '{sentence[:300]}'. If installing "
                              "package B means package A must be rebuilt, add A to B's meta.rebuilds (in "
                              "B's file); that also lets the resolver break an A <-> B cycle")

    def convert(self) -> tuple[str, dict]:
        package = self.check_page()
        version = self.title_version()
        downloads, dl_size, inst_size = self.downloads(package)
        deps = self.dependencies(package)

        steps = self.prefix_exports()
        for section_cls, where in (("installation", "installation"), ("configuration", "configuration")):
            for section in self.scope.find_all("div", section_cls):
                self.steps(section, where, steps)
        if not steps:
            self.note("no installation commands found")
        session, why = test_session_tags(" ".join(sec.text() for sec in self.scope.find_all("div", "installation")))
        tested = [i for i, st in enumerate(steps) if "test" in (parse_step(st) or ("", [], ""))[1]]
        if session and tested:
            for i in tested:
                role, tags, body = parse_step(steps[i])
                steps[i] = f"{role}[{','.join(tags + [t for t in session if t not in tags])}]: {body}"
            self.note(f"{step_range(tested[0], tested[-1])} tagged [{','.join(session)}] because of: "
                      + " / ".join(f"'{w}'" for w in why))
        kernel_needs = []
        for section in self.scope.find_all("div", "kernel"):
            groups = kernel_groups(section)
            if groups:
                kernel_needs += groups
            else:
                self.note("the book has a kernel configuration section without options to draft; add a "
                          f"\"kernel\" list if it names any (docs/packages.md): '{section.text()[:300]}'")
        if kernel_needs:
            self.note("\"kernel\" is drafted from the book's kernel configuration: reword each \"for\" (what "
                      "the options are needed for), and check \"when\" (test: only for the tests), \"any\" "
                      "(one of them will do) and \"optional\"; then dev/kernel_menus.py KERNEL_TREE adds "
                      "the symbols kernel.json doesn't have yet")
        self.rebuild_hints()
        for cls in ("using", "starting", "testing", "use"):
            for section in self.scope.find_all("div", cls):
                self.note(f"the book has a '{cls}' section that is not converted: '{section.text()[:200]}'")
        for dep, remark in self.dep_notes.items():
            if re.search(r"(?i)\b(built|compiled|configured) with\b", remark):
                self.note(f"{dep}: the book says '{remark}'. If that is one of {dep}'s options, list it "
                          f"in meta.dependency_options ({{\"{dep}\": [OPTION]}}), so a plan builds {dep} with it")

        draft = {
            "download": downloads,
            "dl_size": dl_size if dl_size is not None else 0,
            "inst_size": inst_size if inst_size is not None else 0,
            **({"sbu": self.sbu} if self.sbu is not None else {}),
            **({"sbu_tests": self.sbu_tests} if self.sbu_tests is not None else {}),
            **({"sbu_jobs": self.sbu_jobs} if self.sbu_jobs is not None else {}),
            "meta": {"version": version, "dependencies": {**deps, **({"one_of": self.one_of} if self.one_of else {})},
                     **({"dependency_notes": self.dep_notes} if self.dep_notes else {})},
            "installation": [rerunnable(s) for s in steps],
        }
        if self.uses_units and SYSTEMD_UNITS_PKG not in deps["required"]:
            deps["required"].append(SYSTEMD_UNITS_PKG)
        if dl_size is None or inst_size is None:
            self.note("download or installed size not found; set dl_size / inst_size")
        self._settle_download_options(draft)
        # an option created for a text whose steps ended up elsewhere (the unit step above)
        used = {t[4:] for s in draft["installation"] for t in (parse_step(s) or ("", [], ""))[1]
                if t.startswith("opt:")} | {i.get("option") for i in draft["download"]}
        self.options = {k: v for k, v in self.options.items() if k in used}
        self._switch_options(draft, deps)
        if self.options:
            draft["options"] = self.options
        if kernel_needs:
            draft["kernel"] = kernel_needs
        draft.update(self.contents())

        # {version} instead of the spelled-out version
        vre = version_re(version)
        fill = lambda s: vre.sub("{version}", s)
        for item in draft["download"]:
            item["urls"] = [fill(u) for u in item["urls"]]
        draft["installation"] = [fill(s) for s in draft["installation"]]
        for k in ("installed_programs", "installed_libraries", "installed_directories"):
            if k in draft:
                draft[k] = [fill(x) for x in draft[k]]

        if any("make -j{build_jobs}" in s for s in draft["installation"]):
            self.note("plain 'make' was changed to 'make -j{build_jobs}'")
        draft["_review"] = self.review
        return self.chapter(), draft


# ---------------------------------------------------------------- kernel configuration

# a line of the books' menuconfig trees: "  <*/M> FUSE (Filesystem in Userspace) support  [FUSE_FS]"
KERNEL_LINE_RE = re.compile(r"^\s*(<[^>]*>|\[[^\]]*\]|\{[^}]*\}|-\*-|\([^)]*\))\s+(.*?)\s*(?:\[([A-Z0-9_]+)\])?\s*$")
KERNEL_MORE_RE = re.compile(r"^\s*\.\.\.\s+\[([A-Z0-9_]+)\]\s*$")  # a long prompt's symbol, on the next line
KERNEL_VALUES = {"*/M": "y/m", "*": "y", "M": "m", " ": "n", "": "n"}


def kernel_value(marker: str) -> tuple[str, bool] | None:
    """The book's marker -> (value, soft): soft is "< /*/M>", "[ /*]": as the
    hardware or the use needs."""
    if marker == "-*-":
        return "y", False
    inner = marker[1:-1]
    if marker[0] == "(":
        return ("y", False) if inner == "X" else (f"={inner}", False)
    soft = inner.startswith(" /")
    inner = inner[2:] if soft else inner
    value = KERNEL_VALUES.get(inner)
    return (value, soft) if value else None


def kernel_groups(section: "Node") -> list[dict]:
    """A draft "kernel" list from a book page's kernel configuration section: one
    group for each menuconfig tree, with the text before it as what it is for."""
    groups, text = [], ""
    for node in section.iter():
        if node.tag == "p":
            text = node.text()
        elif node.tag == "pre" and "screen" in node.classes:
            hard, soft, last = {}, {}, None
            for line in node.raw_text().splitlines():
                if line.strip().startswith("#"):
                    continue
                more = KERNEL_MORE_RE.match(line)
                if more and last:
                    sym = more.group(1)
                    (soft if last[1] else hard)[sym] = last[0]
                    last = None
                    continue
                m = KERNEL_LINE_RE.match(line)
                last = None
                if not m or not (v := kernel_value(m.group(1))):
                    continue
                if m.group(3):
                    (soft if v[1] else hard)[m.group(3)] = v[0]
                else:
                    last = v  # its symbol is on the next line
            when = {"when": "test"} if re.search(r"(?i)\btest", text) else {}
            if hard:
                groups.append({"for": text, **when, "config": hard})
            if soft:
                groups.append({"for": f"{text} (marked as needed: one of them, or for some hardware)", **when,
                               "optional": True, "config": soft})
    return groups


# ---------------------------------------------------------------- the book's version

def shown_version(book: Path) -> str | None:
    """The version as index.html's subtitle has it: 13.1-systemd, r13.1-937, #c6f7."""
    index = book / "index.html"
    m = re.search(r'class="subtitle"[^>]*>\s*Version\s+(\S+?)\s*<',
                  index.read_text(encoding="utf-8", errors="replace")) if index.is_file() else None
    return m.group(1) if m else None


def book_version(book: Path) -> str | None:
    """The book's version, without the edition: 13.1 for LFS 13.1-systemd. A book
    rendered from a git checkout has git-version.sh's version, from `git describe`:
    r13.1-50 for r13.1-50-systemd (50 commits after r13.1), and r13.1-50-wip for
    r13.1-50-systemd-wip (the checkout had changes). None if what it shows isn't a
    version: SLFS's development book has a commit, a copy without git "unknown"."""
    version = re.sub(r"-systemd(?=-wip$|$)", "", shown_version(book) or "")
    return version if re.fullmatch(r"r?\d[\w.]*(?:-[\w.]+)*", version) else None


# ---------------------------------------------------------------- loop pages

# x7lib, x7app, frameworks6, plasma-all: a list of tarballs with their md5 sums
# (cat > lib-7.md5 << "EOF"), built one after another in a bash loop
MD5_LIST_RE = re.compile(r'cat > ([\w.+-]+\.(?:md5|dat)) << "?EOF"?\n(.*?)\nEOF', re.S)
LOOP_RE = re.compile(r"^\s*(for package in|while read)\b", re.M)
COMPONENT_FILE_RE = re.compile(r"^(?P<name>.+?)-(?P<version>\d[\w.]*?)\.(?P<ext>tar\.\w+|zip)$")
FUNC_DEF_RE = re.compile(r"^(\w+)\(\)\s*\{\s*(.*?);?\s*\}$")
CASE_PATTERN_RE = re.compile(r"^(.+?)\s*\)\s*$")


def is_loop_page(doc: "Node") -> bool:
    """A page that builds a list of tarballs in one loop."""
    text = "\n".join(p.raw_text() for p in doc.find_all("pre"))
    return MD5_LIST_RE.search(text) is not None and LOOP_RE.search(text) is not None


def _loop_lines(text: str) -> list[str]:
    """The loop's lines, '\\' continuations joined, comments and blank lines dropped."""
    out, cur = [], ""
    for raw in text.split("\n"):
        line = raw.strip()
        if line.endswith("\\"):
            cur += line[:-1].strip() + " "
            continue
        line = (cur + line).strip()
        cur = ""
        if line and not line.startswith("#"):
            out.append(line.removesuffix("&&").strip())
    return out


def _as_step(cmd: str) -> str:
    """A loop command as a step: as_root -> root, plain make in parallel, the
    loop's variables as the component's placeholders."""
    cmd = re.sub(r"\$\{?packagedir\}?", "{name}-{version}", cmd)
    cmd = re.sub(r"\$\{?name\}?", "{name}", cmd)
    role = "user"
    if cmd.startswith("as_root "):
        role, cmd = "root", cmd[len("as_root "):]
    return f"{role}: {parallel_make(cmd)}"


def parse_loop(text: str) -> tuple[list[str], list[tuple[list[str], list[str] | None]], list[str]]:
    """(shared steps, [(case patterns, the steps of the components they match, or
    None for the shared ones)], notes) from the book's loop. What is done before
    pushd (unpacking) and the cleanup after popd are the runner's job, except ldconfig."""
    lines = _loop_lines(text)
    notes = []
    try:
        start = next(i for i, l in enumerate(lines) if l.startswith("pushd"))
        end = max(i for i, l in enumerate(lines) if l.startswith("popd"))
    except (StopIteration, ValueError):
        return [], [], ["no pushd/popd in the loop: write the component steps by hand"]
    after = [l for l in lines[end + 1:] if l != "done" and not l.startswith("done ")]
    tail = [l for l in after if "ldconfig" in l]
    body = lines[start + 1:end]

    # function definitions (x7lib's do_build/do_test/do_install), a case statement
    funcs: dict[str, str] = {}
    before, branches, post, i = [], [], [], 0
    while i < len(body):
        line = body[i]
        if line.startswith("case "):
            j = i + 1
            pats, cmds, bfuncs = None, [], {}
            while j < len(body) and body[j] != "esac":
                l = body[j]
                m = CASE_PATTERN_RE.match(l)
                if pats is None and m:
                    pats, cmds, bfuncs = [p.strip() for p in m.group(1).split("|")], [], {}
                elif l == ";;":
                    branches.append((pats, cmds, bfuncs))
                    pats = None
                elif (fm := FUNC_DEF_RE.match(l)):
                    bfuncs[fm.group(1)] = fm.group(2)
                else:
                    cmds.append(l.removesuffix(";;").strip())
                    if l.endswith(";;"):
                        branches.append((pats, cmds, bfuncs))
                        pats = None
                j += 1
            i = j + 1
            continue
        if (fm := FUNC_DEF_RE.match(line)):
            funcs[fm.group(1)] = fm.group(2)
        elif line.startswith("unset "):
            pass
        elif branches:
            post.append(line)
        else:
            before.append(line)
        i += 1

    def steps_for(cmds: list[str], fns: dict[str, str], with_post: bool) -> list[str]:
        out = []
        for c in before + cmds + (post if with_post else []):
            if c.split()[0] in ("echo", "continue", "popd") or c.startswith("rm -rf") or c.startswith("as_root rm -rf"):
                continue
            c = fns.get(c, c)  # do_build -> make
            out += [_as_step(x.strip()) for x in c.split(";") if x.strip()]
        return out + [_as_step(t) for t in tail]

    default = next((b for b in branches if b[0] == ["*"]), None)
    shared = steps_for(default[1] if default else [], dict(funcs, **(default[2] if default else {})), True)
    special = []
    for pats, cmds, bfuncs in branches:
        if pats == ["*"]:
            continue
        own = steps_for(cmds, dict(funcs, **bfuncs), "continue" not in cmds)
        special.append((pats, own))
    if any("do_test" in l for l in text.split("\n")):
        notes.append("the book's loop has a commented-out test command; add a [test] step if you want "
                     "the components' tests run")
    return shared, special, notes


def _args_of(own: list[str], shared: list[str]) -> tuple[int, str] | None:
    """(index, extra text) if own is shared with text appended to one step."""
    if len(own) != len(shared):
        return None
    diff = [i for i, (a, b) in enumerate(zip(own, shared)) if a != b]
    if len(diff) == 1 and own[diff[0]].startswith(shared[diff[0]] + " "):
        return diff[0], own[diff[0]][len(shared[diff[0]]) + 1:]
    return None


def converters(path: Path, book: Path, doc: "Node", sections: list) -> list["Converter"]:
    """One converter per package section, or one for the page: a LoopConverter for
    a loop page."""
    if sections:
        return [Converter(path, book, doc, sec) for sec in sections]
    if (book / "wget-list-systemd").exists():  # the LFS book
        conv = (LfsSetupConverter if path.parent.name == "chapter07" and path.stem in LFS_SETUP_PAGES
                else LfsConverter)(path, book, doc)
        conv.name = LFS_NAMES.get(conv.name, conv.name)
        return [conv]
    return [(LoopConverter if is_loop_page(doc) else Converter)(path, book, doc)]


class LoopConverter(Converter):
    """A loop page (see is_loop_page): one package with a "components" list."""

    def check_page(self) -> Node:
        # frameworks6 and plasma-all have no package block: everything is in the page
        packages = self.scope.find_all("div", "package")
        return packages[0] if len(packages) == 1 else self.scope

    def title_version(self) -> str:
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                return super().title_version()
        except SystemExit:
            # "Building Plasma": the components' version, if they all have the same one;
            # "Xorg Libraries": each has its own, and the set takes the book's version
            listing = "\n".join(p.raw_text() for p in self.doc.find_all("pre"))
            m = MD5_LIST_RE.search(listing)
            versions = {fm.group("version") for line in (m.group(2) if m else "").split("\n") if line.split()
                        and (fm := COMPONENT_FILE_RE.match(line.split()[-1]))}
            if len(versions) == 1:
                return versions.pop()
            version = book_version(self.book)
            if not version:  # SLFS's development book only has a commit (#c6f7)
                m = re.search(r"-(\d[\w.]*)$", self.book.name)
                version = m.group(1) if m else "1"
            self.note(f"the page title has no version; the package's version is the book's ({version}), "
                      "and each component has its own")
            return version

    def downloads(self, package: Node) -> tuple[list[dict], float | None, float | None]:
        items, dl_size, inst_size = super().downloads(package)
        self.base_url = items[0]["urls"][0] if items else None
        # the Package Information download is the directory the components are in
        self.review = [r for r in self.review if "checksum" not in r and "MD5" not in r]
        return [], dl_size, inst_size

    def convert(self) -> tuple[str, dict]:
        chapter, draft = super().convert()
        version = draft["meta"]["version"]
        steps = draft["installation"]
        loop_i = next((i for i, s in enumerate(steps) if LOOP_RE.search(s.partition(":")[2])), None)
        loop_text = steps[loop_i].partition(":")[2] if loop_i is not None else ""
        if loop_i is not None:
            steps[loop_i] = "root: {components}"
        # the subshell around the loop: each step is a shell of its own anyway
        draft["installation"] = [s for s in steps if s.partition(":")[2].strip() not in ("bash -e", "exit")]
        # as_root outside the loop (x7app's rm -f xkeystone): a root step
        draft["installation"] = [re.sub(r"^user(\[[^\]]*\])?:\s*as_root\s+", r"root\1: ", s)
                                 for s in draft["installation"]]
        self.review = [r for r in self.review if not (
            "When installing multiple packages in a script" in r
            or (loop_i is not None and r.startswith(f"step {loop_i} is kept as one multi-line block")))]

        listing = "\n".join(p.raw_text() for p in self.doc.find_all("pre"))
        m = MD5_LIST_RE.search(listing)
        base = (self.base_url or "").rstrip("/")
        if version in base:
            base = base.replace(version, "{version}")
        items = []
        for line in (m.group(2) if m else "").split("\n"):
            parts = line.split()
            if len(parts) < 2:
                continue
            commented = parts[0].startswith("#")
            md5, file = parts[0].lstrip("#"), parts[-1]
            fm = COMPONENT_FILE_RE.match(file)
            if not fm:
                self.note(f"component file '{file}' has no name-version: add it by hand")
                continue
            item = {"name": fm.group("name")}
            if fm.group("version") != version:
                item["version"] = fm.group("version")
            if fm.group("ext") != "tar.xz":
                item["file"] = "{name}-{version}." + fm.group("ext")
            if len(parts) == 3:  # x7legacy: md5, directory, file
                item["url"] = f"{base.rsplit('/', 1)[0] if base.endswith('/' + parts[1].strip('/')) else base}/{parts[1].strip('/')}/{{file}}"
            item["md5sum"] = md5
            if commented:
                item["skip"] = "commented out in the book"
            items.append(item)

        shared, special, notes = parse_loop(loop_text)
        for n in notes:
            self.note(n)
        # a case branch that only adds to one shared step becomes "args" ({args} in that step)
        arg_steps = set()
        for pats, own in special:
            for item in items:
                full = f"{item['name']}-{item.get('version', version)}"
                if not any(fnmatch.fnmatch(full, p) or fnmatch.fnmatch(item["name"], p) for p in pats):
                    continue
                a = _args_of(own, shared)
                if a:
                    arg_steps.add(a[0])
                    item["args"] = a[1]
                else:
                    item["steps"] = own
        for i in arg_steps:
            shared[i] += " {args}"
        spec = {"url": f"{base}/{{file}}", "steps": shared, "list": items}
        # before "installation", whose {components} step builds them
        draft = {**{k: v for k, v in draft.items() if k != "installation"}, "components": spec,
                 "installation": draft["installation"]}
        draft = {k: draft[k] for k in [k for k in draft if k not in ("installed_programs", "installed_libraries",
                                       "installed_directories", "_review")]
                 + [k for k in ("installed_programs", "installed_libraries", "installed_directories") if k in draft]}
        if loop_i is None:
            self.note("no build loop found: add the '{components}' step where the components are built")
        if not shared:
            self.note(f"the loop could not be converted; write components.steps from it: '{loop_text[:800]}'")
        skipped = [i["name"] for i in items if "skip" in i]
        if skipped:
            self.note(f"commented out in the book (\"skip\"): {', '.join(skipped)}. Give the reason from the "
                      "page, or make one an option (\"option\": NAME) instead of skipping it")
        self.note(f"{len(items)} components, built with: {' / '.join(shared)}; check the steps against "
                  "the book's loop, and which components have their own")
        draft["_review"] = self.review
        return chapter, draft


# ---------------------------------------------------------------- the LFS book

# LFS pages whose package name differs from the page's (the names base-lfs uses)
LFS_NAMES = {"libelf": "elfutils", "flit-core": "flit_core"}
# pages of a chapter that aren't packages (besides its introduction): chapter 7's
# kernfs and chroot mount and enter the chroot, which is left to you
LFS_NOT_PACKAGES = {"chapter07": {"kernfs", "chroot"},
                    "chapter08": {"pkgmgt", "aboutdebug", "stripping", "cleanup"}}
# chapter 7 pages that set up the chroot instead of building a package: their
# steps, without sources (LfsSetupConverter)
LFS_SETUP_PAGES = {"changingowner", "creatingdirs", "createfiles", "cleanup"}
# chapters built as the lfs user (the build user), on the host; the others as root
LFS_USER_CHAPTERS = {"chapter05", "chapter06"}
# chapter 7 runs in the chroot ("chroot": true), apart from these pages, on the host
LFS_CHROOT_CHAPTER, LFS_HOST_PAGES = "chapter07", {"changingowner"}


def lfs_sources(book: Path) -> tuple[dict[str, str], dict[str, str], dict[str, float]]:
    """(file -> URL, file -> md5sum, file -> size in MB) from the book's wget-list-systemd,
    md5sums and chapter 3 (the sources every package of the book is built from)."""
    urls = {}
    for line in (book / "wget-list-systemd").read_text().split():
        urls[download_filename(line)] = line
    sums = {}
    for line in (book / "md5sums").read_text().splitlines():
        parts = line.split()
        if len(parts) == 2:
            sums[parts[1]] = parts[0]
    sizes = {}
    for page in ("packages", "patches"):
        path = book / "chapter03" / f"{page}.html"
        if path.is_file():
            text = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", path.read_text())).split())
            for m in re.finditer(r"- ([\d,.]+) KB\s*:.*?Download: (\S+)", text):
                sizes[download_filename(m.group(2))] = round(float(m.group(1).replace(",", "")) / 1024, 1)
    return urls, sums, sizes


class LfsConverter(Converter):
    """A package page of the LFS book (chapters 5 to 8). Its package block has only
    the build time and disk space; the sources are in the book's lists (chapter 3):
    the package's tarball, found by name and version, and every other listed file
    its commands use (patches, tzdata, the systemd man pages)."""

    def downloads(self, package: Node) -> tuple[list[dict], float | None, float | None]:
        text = " ".join(package.text().split())
        m = re.search(r"Approximate build time:\s*(.+?SBU[^R]*?)\s*Required disk space:\s*([\d.,]+\s*[KMG]B)", text)
        self.sbu = self.sbu_tests = self.sbu_jobs = None
        inst_size = None
        if m:
            self.sbu, self.sbu_tests = parse_sbu(m.group(1))
            self.sbu_jobs = parse_sbu_jobs(m.group(1))
            inst_size = size_mb(m.group(2))
        urls, sums, sizes = lfs_sources(self.book)
        title = " ".join((self.scope.find("h1") or self.scope).text().split())
        version = self.title_version()
        norm = lambda s: re.sub(r"[^a-z0-9]", "", s.lower())
        words = [norm(w) for w in re.sub(r"^[\d.]+\s*", "", title).rsplit("-", 1)[0].split()]
        with_version = [f for f in urls if version in f and not f.endswith(".patch")]
        main = next((f for f in with_version if any(norm(f).startswith(w + norm(version)) for w in words)), None) \
            or next((f for f in with_version if any(norm(f).startswith(w) for w in words)), None) \
            or (with_version[0] if len(with_version) == 1 else None)
        if main is None:
            sys.exit(f"error: no source for '{title}' in the book's wget-list-systemd")
        commands = "\n".join(p.raw_text() for p in self.scope.find_all("pre"))
        files = [main] + [f for f in urls if f != main and re.search(r"(?<![\w.-])" + re.escape(f), commands)]
        items = [{"urls": [urls[f]], "sums": {"md5sum": sums[f]} if f in sums else {}} for f in files]
        for f in files:
            if f not in sums:
                self.note(f"no md5sum for {f} in the book's md5sums")
        dl_size = round(sum(sizes.get(f, 0) for f in files), 1) or None
        return items, dl_size, inst_size

    def convert(self) -> tuple[str, dict]:
        chapter, draft = super().convert()
        self.lfs_steps(draft)
        # a source only steps of one option use (tcl's HTML docs: docs) is only needed then
        for item in draft["download"][1:]:
            name = download_filename(item["urls"][0])
            name_v = name.replace(draft["meta"]["version"], "{version}")
            users = [parse_step(s)[1] for s in draft["installation"] if name in s or name_v in s]
            opts = {t for tags in users for t in tags if t.startswith("opt:")}
            if users and len(opts) == 1 and all(next(iter(opts)) in tags for tags in users):
                item["option"] = next(iter(opts))[4:]
        return chapter, draft

    def lfs_steps(self, draft: dict) -> None:
        """Every step runs as the chapter's user: chapters 5 and 6 as the lfs user (the
        book's blocks don't say), 7 and 8 as root; chapter 7's in the chroot, which
        the runner enters for them (chapter 8 runs in there itself)."""
        chapter = self.page.parent.name
        steps, notes = [], []
        for s in draft["installation"]:
            role, tags, body = parse_step(s)
            # chapter 8: a failed test is reported, not the end of an unattended run
            if chapter == "chapter08" and "test" in tags and "may-fail" not in tags:
                tags = tags + ["may-fail"]
            role = "user" if chapter in LFS_USER_CHAPTERS else "root"
            s = f"{role}{'[' + ','.join(tags) + ']' if tags else ''}: {body}"
            body = body.strip()
            if body.startswith("exec /usr/bin/bash"):
                continue  # every step is a new shell, which is the new bash already
            if body in ("passwd root", "tzselect"):
                notes.append(f"run '{body}' yourself: it asks questions")
                continue
            steps.append(rerunnable(s))
        draft["installation"] = steps
        if chapter == LFS_CHROOT_CHAPTER and self.name not in LFS_HOST_PAGES:
            draft["chroot"] = True
        if notes:
            draft["notes"] = draft.get("notes", []) + notes


def lfs_book_version(book: Path) -> str:
    """book_version, for the pages that need it: stops when the book has none."""
    version = book_version(book)
    if not version:
        shown = shown_version(book)
        sys.exit(f"error: no version in {book / 'index.html'}" if shown is None else
                 f"error: the book's version is {shown!r} in {book / 'index.html'}: rendered from "
                 "a copy without git? (git-version.sh needs the checkout's git history)")
    return version


class LfsSetupConverter(LfsConverter):
    """A chapter 7 page that sets up the chroot (changingowner, creatingdirs,
    createfiles, cleanup): its commands as a package without sources, at the book's
    version. Of cleanup, only "Cleaning": leaving the chroot and the backup are yours."""

    def check_page(self) -> Node:
        if not PACKAGE_NAME_RE.match(self.name):
            sys.exit(f"error: '{self.name}' is not a valid package name")
        sect = self.scope.find("div", "sect1")
        if sect is None:
            sys.exit(f"error: {self.page.relative_to(self.book)} has no section")
        for part in sect.find_all("div", "sect2"):
            h = part.find("h2")
            if h and re.search(r"\bCleaning\b", h.text()):
                return part  # cleanup: not the backup and restore after it
        return sect

    def convert(self) -> tuple[str, dict]:
        section = self.check_page()
        steps: list[str] = []
        self.steps(section, "installation", steps)
        if not steps:
            self.note("no commands found")
        draft = {
            "download": [], "dl_size": 0, "inst_size": 0, "sbu": 0,
            "meta": {"version": lfs_book_version(self.book),
                     "dependencies": {"required": [], "recommended": [], "optional": []}},
            "installation": [rerunnable(s) for s in steps],
        }
        self.lfs_steps(draft)
        # these pages have no choices: "remove the documentation" read as one
        for i, s in enumerate(draft["installation"]):
            role, tags, body = parse_step(s)
            opts = [x for x in tags if x.startswith("opt:")]
            if opts:
                tags = [x for x in tags if x not in opts]
                draft["installation"][i] = f"{role}{'[' + ','.join(tags) + ']' if tags else ''}: {body}"
                self.review = [r for r in self.review if f"[{opts[0]}]" not in r]
        draft["_review"] = self.review
        return self.chapter(), draft


LN_NO_FORCE_RE = re.compile(r"^(\s*ln -)([a-eg-z]*s[a-eg-z]*)(?= )", re.M)
DOC_MV_RE = re.compile(r"^(\s*)mv (-v )?(/usr/share/doc/[^\s{]+)(?: (/usr/share/doc/\S+)|\{,(-\S+)\})\s*$", re.M)
# "useradd -c ... -u 27 -g polkitd -s /bin/false polkitd": the name is the last word, after
# an option's value (not "groupadd -g 102 dummy -U tester", whose last word is -U's)
ACCOUNT_ADD_RE = re.compile(r"^(\s*)(useradd|groupadd)( +(?:\S+ +)*?(?!-)\S+ +)([a-z_][a-z0-9_-]*)\s*$", re.M)


def rerunnable(step: str) -> str:
    """The book's commands assume a first install; make them work on a reinstall
    of the same version too: `ln -sv` -> `ln -sfnv` (n: replace a link to a
    directory, as vim's doc link, instead of putting a new one inside it), and
    `rm -rf` the target of a doc directory's `mv` first (else it moves inside), and
    `useradd`/`groupadd` NAME only if there is no such user or group yet. Doing it
    again changes nothing (LFS pages go through it twice)."""
    head, sep, body = step.partition(": ")
    body = LN_NO_FORCE_RE.sub(lambda m: m.group(1) + m.group(2).replace("s", "sfn", 1), body)

    def rm_first(m: re.Match) -> str:
        rm = f"{m.group(1)}rm -rf {m.group(4) or m.group(3) + m.group(5)}\n"
        return m.group(0) if m.string[:m.start()].endswith(rm) else rm + m.group(0)
    body = DOC_MV_RE.sub(rm_first, body)
    body = ACCOUNT_ADD_RE.sub(lambda m: f"{m.group(1)}getent {'passwd' if m.group(2) == 'useradd' else 'group'} "
                              f"{m.group(4)} > /dev/null || {m.group(0).strip()}", body)
    return head + sep + body


def lfs_chapter(book: Path, chapter: str) -> list[tuple[Path, str]]:
    """(page, package name) for each package of an LFS chapter (chapter05), in the
    book's order."""
    toc = parse_html((book / chapter / f"{chapter}.html").read_text())
    skip = {chapter, "introduction"} | LFS_NOT_PACKAGES.get(chapter, set())
    out = []
    for a in toc.find_all("a"):
        href = a.attrs.get("href", "")
        stem = Path(href.partition("#")[0]).stem
        if not href or "/" in href.partition("#")[0] or stem in skip or any(p.stem == stem for p, _ in out):
            continue
        out.append((book / chapter / f"{stem}.html", LFS_NAMES.get(stem, stem)))
    return out


def lfs_chapter8(book: Path) -> list[tuple[Path, str]]:
    return lfs_chapter(book, "chapter08")


def lfs_chain(book: Path, chapters: list[str]) -> list[tuple[Path, str]]:
    """The packages of the chapters, in the book's order: each one is built after
    (requires) the one before it, across the chapters too (chapter 6's m4 after
    chapter 5's gcc-libstdc++)."""
    return [x for ch in chapters for x in lfs_chapter(book, ch)]


def lfs_previous(book: Path, path: Path, chapters: list[str] | None) -> str | None:
    """The package before the page's in its chain: of the database's chapters, or
    of its own chapter when the database doesn't have it."""
    chapter = path.parent.name
    chain = lfs_chain(book, chapters if chapters and chapter in chapters else [chapter])
    pages = [p for p, _ in chain]
    i = pages.index(path) if path in pages else 0
    return chain[i - 1][1] if i else None


# ---------------------------------------------------------------- output

def render(draft: dict) -> str:
    text = json.dumps(draft, indent=4, ensure_ascii=False)
    # "sums": {"md5sum": "..."} on one line, like the hand-written files
    text = re.sub(r'"sums": \{\s*("[^"]+": "[^"]*")\s*\}', r'"sums": {\1}', text)
    return text + "\n"


def fetch_sums(draft: dict) -> None:
    for item in draft["download"]:
        if item["sums"]:
            continue
        url = item["urls"][0].replace("{version}", draft["meta"]["version"])
        print(f"Fetching {url} for its checksum ...", file=sys.stderr)
        req = urllib.request.Request(url, headers={"User-Agent": "blfs-import/1"})
        with urllib.request.urlopen(req, timeout=60) as resp:
            item["sums"]["md5sum"] = hashlib.md5(resp.read()).hexdigest()
        name = download_filename(url)
        draft["_review"] = [r for r in draft["_review"] if f"no checksum for {name}" not in r]
        draft["_review"].append(f"md5sum of {name} was computed from a download, not taken from the book")


def database_status(name: str, draft: dict) -> list[str]:
    """Lines about the package and its dependencies vs install_db and drafts/."""
    index = load_index()
    lines = []
    if name in index:
        have = load_json(settings.get().db_root / index[name])["meta"]["version"]
        same = "the same version" if have == draft["meta"]["version"] else f"version {have}"
        lines.append(f"warning: {name} is already in install_db ({index[name]}, {same}); "
                     "--diff shows how the draft differs")
    drafts = {p.stem for p in drafts_dir().glob("*/*.json")}
    deps = draft["meta"]["dependencies"]
    for kind in ("required", "recommended"):
        todo = [d if d not in drafts else f"{d} (draft)" for d in deps.get(kind, []) if d not in index]
        if todo:
            lines.append(f"{kind} dependencies not in install_db yet: {', '.join(todo)}")
    return lines


def show_diff(name: str, draft: dict) -> None:
    index = load_index()
    if name not in index:
        print(f"(--diff: {name} is not in install_db yet)")
        return
    current = load_json(settings.get().db_root / index[name])
    new = {k: v for k, v in draft.items() if k != "_review"}
    a = render(current).splitlines(keepends=True)
    b = render(new).splitlines(keepends=True)
    diff = "".join(difflib.unified_diff(a, b, f"install_db/{index[name]}", "draft"))
    print(diff or f"(--diff: the draft matches install_db/{index[name]})")


def main(argv: list[str]) -> int:
    pages, category, force, diff, sums, only_book = [], None, False, False, False, None
    it = iter(argv)
    for a in it:
        if a in ("-h", "--help"):
            print(__doc__)
            return 0
        elif a == "--category":
            category = next(it, None) or sys.exit("--category needs a name")
        elif a == "--book":
            only_book = next(it, None)
            if only_book not in BOOK_NAMES:
                sys.exit(f"--book needs one of: {', '.join(BOOK_NAMES)}")
        elif a == "--force":
            force = True
        elif a == "--diff":
            diff = True
        elif a == "--fetch-sums":
            sums = True
        elif a.startswith("-"):
            sys.exit(f"unknown option {a}")
        else:
            pages.append(a)
    if not pages:
        print(__doc__)
        return 2

    books = {}  # name -> HTML root, rendered/unpacked only when a page is looked up there
    def root_of(name: str) -> Path | None:
        if name not in books:
            books[name] = book_root(name)
        return books[name]

    names = (only_book,) if only_book else search_books()
    status = 0
    jobs = []
    for page in pages:
        if re.fullmatch(r"chapter\d\d", page) and "lfs" in names and root_of("lfs"):
            # every package of an LFS chapter, in the book's order, each requiring the one
            # before (the last of the chapter before, of the database's chapters)
            for path, pkg in lfs_chapter(root_of("lfs"), page):
                jobs += converters(path, root_of("lfs"), parse_html(path.read_text(encoding="utf-8")), [])
            continue
        found, misses = None, []
        for name in names:
            book = root_of(name)
            if book is None:
                misses.append(f"{name}: not in {BOOKS_DIR.relative_to(ROOT)}/")
                continue
            try:
                found = (name, book, *find_page(book, page, db_chapters(name)))
                break
            except LookupError as e:
                misses.append(f"{name}: {e}")
        if found is None:
            sys.exit(f"error: {page} not found ({'; '.join(misses)})")
        name, book, path, only = found
        if name != search_books()[0]:
            print(f"{page}: from the {name.upper()} book ({path.relative_to(book)})", file=sys.stderr)
        doc = parse_html(path.read_text(encoding="utf-8"))
        sections = package_sections(doc)
        if only is not None:
            match = [sec for sec in sections if sec[0] == only]
            if not match:
                sys.exit(f"error: {path.relative_to(book)} has no package section '{only}'"
                         + (f"; it has: {', '.join(a for a, _ in sections)}" if sections else ""))
            sections = match
        elif sections:
            print(f"{path.relative_to(book)} has {len(sections)} packages: "
                  f"{', '.join(a for a, _ in sections)}", file=sys.stderr)
        jobs += converters(path, book, doc, sections)

    for conv in jobs:
        chapter, draft = conv.convert()
        if isinstance(conv, LfsConverter):  # the LFS chain: built after the package before it
            previous = lfs_previous(conv.book, conv.page, db_chapters("lfs"))
            if previous:
                draft["meta"]["dependencies"]["required"].insert(0, previous)
        if sums:
            fetch_sums(draft)
        cat = category or chapter
        out = drafts_dir() / cat / f"{conv.name}.json"
        files_dir = out.with_suffix("")
        if out.exists() and not force:
            print(f"error: {out.relative_to(ROOT)} exists; use --force to overwrite it", file=sys.stderr)
            status = 1
            continue
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(render(draft))
        for rel, content in conv.files.items():
            dest = files_dir / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(content)
        print(f"\n== {conv.name}-{draft['meta']['version']}: {out.relative_to(ROOT)}"
              f" ({len(draft['installation'])} steps, {len(conv.files)} config files)")
        for i, r in enumerate(draft["_review"], 1):
            print(f"  {i:2d}. {r}")
        for line in database_status(conv.name, draft):
            print(f"  {line}")
        if diff:
            show_diff(conv.name, draft)
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
