#!/usr/bin/env python3
"""bookdiff: compare install_db with the BLFS/SLFS books in books/.

Usage: bookdiff.py [PKG...] [-v] [-a] [--strict] [--outside] [--book blfs|slfs]

Each package's book page is converted as `sol-pkg import` would, and the draft
compared with the package file:

  version         the book's version differs
  dep:NAME        a dependency's kind differs (required/recommended/optional),
                  or the book lists it and the package doesn't (or the other way
                  round), or only one of them has it as a runtime dependency
  switch:NAME     a build switch (-D NAME=..., --enable-NAME, --with-NAME, ...):
                  the book's commands use it and the package doesn't (and has no
                  option for it), the package uses one the book doesn't, the values
                  differ, or the book offers it as a choice (Command Explanations)
                  and the package has it fixed in a command instead of an option
  choice:NAME     a switch the book offers as a choice that the package has no
                  option for
  one_of:A/B      a group of alternatives ("GTK-3 or GTK-4": one of them will
                  do) that only the book or only the package has
  component:NAME  a loop page's component (x7lib, frameworks6, plasma-all): one
                  only the book or only the package lists, another version or
                  checksum, or built on one side and commented out on the other;
                  component:order if they are built in another order
  kernel:SYMBOL   a kernel option the book's kernel configuration section names,
                  which the package's "kernel" list doesn't have
  tied:NAME       a switch both use, which the book's explanation ties to a
                  dependency that isn't required ("use this if you have not
                  installed X"): a candidate for an option with "needs"

Optional dependencies that differ, and choice:NAME, are counted per package and
listed with -v: the package files often leave out optional dependencies that
aren't packaged.

A difference that is on purpose goes into the package file with the reason:
  "meta": {"book_differences": {"dep:linux-pam": "PAM comes later; rebuilt then"}}
It is then shown as accepted (-a), and an entry that no longer matches a
difference is reported, so it can be removed.

A package made from a book page that isn't a package page (The Bash Shell
Startup Files, Which, the Xorg build environment) names it in meta.book_page:
  "meta": {"book_page": "BLFS postlfs/profile.html"}
It then counts as from the books; there is nothing to convert, but if it has a
download, the file name at its version has to be on the page (version: when
the book has moved on). Only a version entry of its book_differences is
checked; its other entries are notes nothing compares.

  PKG...       only these packages (default: all of install_db)
  -v           also list optional-dependency differences, choices, and the
               packages that aren't in the books
  -a, --accepted
               also list the accepted differences, with their reasons
  --strict     exit 1 if a difference that isn't accepted is found
  --outside    instead of the differences, the packages whose new versions come
               from upstream, not the books: those not in the books, and those
               with a newer version than the book's (an accepted version
               difference), with their version and where releases are announced
               (meta.upstream, else worked out from the download URL)
  --book NAME  only look in that book
"""
import contextlib
import io
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))  # the runtime modules
import blfs_import as b
import book
import components
from packages import compare_versions, download_filename, expand_version, load_index, one_of_groups
import settings

KINDS = ("required", "recommended", "optional")
OPT_PLACEHOLDER_RE = re.compile(r"\{opt:[^}]*\}")
# -D NAME=VALUE (meson, cmake; also -DNAME=VALUE) and autoconf's --enable/--disable/--with/--without
SWITCH_RE = re.compile(r"(?<![\w-])(?:-D\s*([A-Za-z_][\w.:-]*)=(\S*)"
                       r"|--(enable|disable|with|without)-([\w.+-]+)(?:=(\S*))?)")

# an explanation that makes a switch depend on what is installed ("Remove this if
# you have X installed", "requires X", "Use this switch if you have not installed X"),
# not one that just mentions a package
CONDITIONAL_RE = re.compile(r"\b(if|when|unless|remove|omit|requires?|required|needs?|instead|without)\b", re.I)


@dataclass
class Difference:
    key: str       # what book_differences names it by: version, dep:X, switch:X, choice:X, tied:X
    text: str
    minor: bool = False  # counted unless -v: optional dependencies, choices not offered
    acceptable: bool = True  # False: shown even when book_differences names it (the book passed a newer version)


MINOR_LABELS = {"dep": ("optional dependency", "optional dependencies"),
                "one_of": ("group of optional alternatives", "groups of optional alternatives"),
                "choice": ("choice without an option", "choices without an option"),
                "tied": ("switch tied to an unpackaged dependency", "switches tied to unpackaged dependencies")}


def plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def switches(text: str) -> dict[str, str]:
    """NAME -> the switch as written, for each build switch in text."""
    out = {}
    for m in SWITCH_RE.finditer(text):
        if m.group(1):
            name = m.group(1)
            out[name] = f"-D {name}={m.group(2).strip(chr(39) + chr(34))}"
        else:
            verb, name, value = m.group(3), m.group(4), m.group(5)
            out[name] = f"--{verb}-{name}" + (f"={value}" if value else "")
    return out


def step_switches(steps: list[str]) -> dict[str, str]:
    """Switches written in the steps' commands ({opt:NAME} placeholders left out)."""
    out = {}
    for s in steps:
        parsed = b.parse_step(s)
        out.update(switches(OPT_PLACEHOLDER_RE.sub(" ", parsed[2] if parsed else s)))
    return out


def optional_switches(steps: list[str]) -> dict[str, list[str]]:
    """Switches that only [opt:NAME] steps use -> those options (the book's extra
    test run: meson configure -D asserts=true in [opt:tests] steps)."""
    plain, optional = set(), {}
    for s in steps:
        parsed = b.parse_step(s)
        tags, cmd = (parsed[1], parsed[2]) if parsed else ([], s)
        opts = [t[4:] for t in tags if t.startswith("opt:")]
        for name in switches(OPT_PLACEHOLDER_RE.sub(" ", cmd)):
            if opts:
                optional.setdefault(name, []).extend(o for o in opts if o not in optional.get(name, []))
            else:
                plain.add(name)
    return {n: o for n, o in optional.items() if n not in plain}


def switches_in_option_steps(steps: list[str]) -> set[str]:
    """Switches set in [opt:NAME]/[opt-not:NAME] steps (gcr's meson configure -D
    gtk_doc=true for the docs): they change with an option, so they aren't fixed."""
    out = set()
    for s in steps:
        parsed = b.parse_step(s)
        if parsed and any(t.startswith(("opt:", "opt-not:")) for t in parsed[1]):
            out.update(switches(OPT_PLACEHOLDER_RE.sub(" ", parsed[2])))
    return out


def switches_gated(steps: list[str]) -> dict[str, set[str]]:
    """Switches set in steps tagged if:PKG/if-not:PKG -> those packages, lower-case
    (mutter's meson configure -D tests=enabled in [test,if:python-dbusmock] steps):
    they follow whether the package is installed, so they aren't fixed either."""
    out: dict[str, set[str]] = {}
    for s in steps:
        parsed = b.parse_step(s)
        if not parsed:
            continue
        deps = {t.split(":", 1)[1].lower() for t in parsed[1] if t.startswith(("if:", "if-not:"))}
        if deps:
            for name in switches(OPT_PLACEHOLDER_RE.sub(" ", parsed[2])):
                out.setdefault(name, set()).update(deps)
    return out


def option_switches(options: dict) -> dict[str, str]:
    """switch NAME -> the package option whose on/off text has it."""
    out = {}
    for opt, d in (options or {}).items():
        for text in (d.get("on", ""), d.get("off", "")):
            for name in switches(text):
                out[name] = opt
    return out


def explanations(conv: "b.Converter") -> dict[str, tuple[str, set[str]]]:
    """switch NAME -> (the book's explanation, the pages it links) from Command
    Explanations, for both the switches the commands use and those offered."""
    out = {}
    for section in conv.scope.find_all("div", "commands"):
        for p in section.find_all("p"):
            links = set()
            for a in p.find_all("a"):
                target, _, anchor = a.attrs.get("href", "").partition("#")
                links.add(anchor if anchor and anchor != Path(target).stem else Path(target).stem)
            text = " ".join(p.text().split())
            for code in p.find_all("code"):
                for name in switches(code.text()):
                    out.setdefault(name, (text, links))
    return out


def offered(conv: "b.Converter") -> dict[str, str]:
    """switch NAME -> switch, for the book's <code class="option"> choices."""
    out = {}
    for section in conv.scope.find_all("div", "commands"):
        for p in section.find_all("p"):
            code = p.find("code", "option")
            if code is not None:
                out.update(switches(code.text()))
    return out


def compare(data: dict, draft: dict, conv: "b.Converter | None" = None,
            packaged: set[str] | None = None) -> list[Difference]:
    """The differences between a package file and the draft from its book page.
    conv: the converter, for the book's Command Explanations (without it, the
    draft's options stand for the choices the book offers); packaged: the
    lower-case names in install_db (tied:NAME is minor if none of its packages is)."""
    out = []
    have_meta, book_meta = data["meta"], draft["meta"]
    if have_meta["version"] != book_meta["version"]:
        # an accepted version is a newer one here: once the book has a newer one still, it shows again
        newer_here = compare_versions(have_meta["version"], book_meta["version"]) > 0
        out.append(Difference("version", f"book {book_meta['version']}, here {have_meta['version']}"
                              + ("" if newer_here else " (older here)"), acceptable=newer_here))

    # dependencies, by lower-case name (PyYAML here, pyyaml in the book)
    have, book = have_meta["dependencies"], book_meta["dependencies"]
    kind_have = {d.lower(): (d, k) for k in KINDS for d in have.get(k, [])}
    kind_book = {d.lower(): (d, k) for k in KINDS for d in book.get(k, [])}
    rt_have = {d.lower() for d in have.get("runtime", [])}
    rt_book = {d.lower() for d in book.get("runtime", [])}
    for low in sorted(set(kind_have) | set(kind_book) | rt_have | rt_book):
        h, bk = kind_have.get(low), kind_book.get(low)
        name = (h or bk or (low,))[0]
        parts = []
        if not (h and bk and h[1] == bk[1]):
            if bk and not h:
                parts.append(f"{bk[1]} in the book, not listed here")
            elif h and not bk:
                parts.append(f"{h[1]} here, not in the book")
            else:
                parts.append(f"{bk[1]} in the book, {h[1]} here")
        if (low in rt_have) != (low in rt_book) and (h and bk):
            parts.append(f"a runtime dependency {'in the book' if low in rt_book else 'here'} only")
        if parts:
            minor = {h and h[1], bk and bk[1]} <= {"optional", None}
            out.append(Difference(f"dep:{name}", "; ".join(parts), minor))

    # alternatives (one_of), as sets of lower-case names
    groups_have = {frozenset(d.lower() for d in g): g for g in one_of_groups(have)}
    groups_book = {frozenset(d.lower() for d in g): g for g in one_of_groups(book)}
    for key in sorted(set(groups_have) ^ set(groups_book), key=sorted):
        g = groups_have.get(key) or groups_book[key]
        where = "in the book, not here" if key in groups_book else "here, not in the book"
        minor = all(kind_have.get(d.lower(), kind_book.get(d.lower(), ("", "optional")))[1] == "optional"
                    for d in g)
        out.append(Difference(f"one_of:{'/'.join(g)}", f"alternatives (one of them will do) {where}", minor))

    out += compare_components(data, draft)

    # build switches (in the component steps too)
    sw_have = step_switches(components.step_strings(data))
    sw_book = step_switches(components.step_strings(draft))
    book_optional = optional_switches(components.step_strings(draft))
    in_option_steps = switches_in_option_steps(components.step_strings(data))
    gated = switches_gated(components.step_strings(data))
    by_option = option_switches(data.get("options"))
    choices = offered(conv) if conv else option_switches(draft.get("options"))
    choices = choices if conv else {n: n for n in choices}
    explained = explanations(conv) if conv else {}
    not_required = {d.lower() for k in ("recommended", "optional") for d in book.get(k, [])}
    for name in sorted(set(sw_have) | set(sw_book) | set(choices)):
        h, bk = sw_have.get(name), sw_book.get(name)
        if h and bk:
            if h != bk:
                out.append(Difference(f"switch:{name}", f"book {bk}, here {h}"))
            elif name not in in_option_steps:
                why, links = explained.get(name, ("", set()))
                # linked, or named in the text ("the loader is useless when gdk-pixbuf ...")
                named = {d for d in not_required
                         if re.search(rf"(?<![\w-]){re.escape(d)}(?![\w-])", why, re.I)}
                tied = sorted((links & not_required) | named)
                if tied and CONDITIONAL_RE.search(why) and not set(tied) & gated.get(name, set()):
                    # nothing to switch on while none of them is packaged
                    unpackaged = packaged is not None and not packaged & set(tied)
                    out.append(Difference(f"tied:{name}", f"{h} is fixed here; the book ties it to "
                                          f"{', '.join(tied)}{' (not packaged)' if unpackaged else ''}: "
                                          f"\"{why[:160]}\"", unpackaged))
        elif bk:
            if name in by_option:
                pass
            elif name in book_optional:
                steps = ", ".join(f"[opt:{o}]" for o in book_optional[name])
                out.append(Difference(f"switch:{name}", f"the book uses {bk} only in steps it offers as a "
                                      f"choice (the draft's {steps}), which aren't here"))
            else:
                out.append(Difference(f"switch:{name}", f"the book uses {bk}, not here"))
        elif h:
            if name in choices:
                out.append(Difference(f"switch:{name}", f"{h} is fixed here; the book offers it as a "
                                      "choice: make it an option"))
            else:
                out.append(Difference(f"switch:{name}", f"{h} is not in the book's commands"))
        elif name not in by_option:
            why = explained.get(name, ("",))[0]
            out.append(Difference(f"choice:{name}", f"the book offers {choices[name]}, no option here"
                                  + (f": \"{why[:120]}\"" if why else ""), minor=True))
    out += compare_kernel(data, draft)
    return out


def compare_kernel(data: dict, draft: dict) -> list[Difference]:
    """kernel:SYMBOL for an option the book's kernel configuration names that the
    package's "kernel" list doesn't (the other way round isn't one: a package also
    lists what the book only mentions in its text)."""
    have = {s for g in data.get("kernel", []) for s in g.get("config", {})}
    have |= {w.strip()[len("kernel:"):] for g in data.get("kernel", []) for w in (g.get("when") or "").split(",")
             if w.strip().startswith("kernel:")}
    book = {s: g["for"] for g in draft.get("kernel", []) for s in g["config"]}
    return [Difference(f"kernel:{s}", f"the book's kernel configuration has it, the package's \"kernel\" "
                       f"doesn't: \"{why[:120]}\"") for s, why in book.items() if s not in have]


def compare_components(data: dict, draft: dict) -> list[Difference]:
    """A loop page's components (components.py): which the book builds and the
    package doesn't (or the other way round), versions, checksums, and the order."""
    have = {c.name: c for c in components.components(data)}
    book = {c.name: c for c in components.components(draft)}
    out = []
    for name in list(book) + [n for n in have if n not in book]:
        h, bk = have.get(name), book.get(name)
        key = f"component:{name}"
        if bk and not h:
            out.append(Difference(key, f"the book {'lists (commented out)' if bk.skip else 'builds'} "
                                       f"{bk.full}; not listed here"))
        elif h and not bk:
            out.append(Difference(key, f"{h.full} is listed here, not in the book"))
        elif h.version != bk.version:
            out.append(Difference(key, f"book {bk.full}, here {h.version}"))
        elif h.sums.get("md5sum") and bk.sums.get("md5sum") and h.sums["md5sum"] != bk.sums["md5sum"]:
            out.append(Difference(key, f"md5sum of {h.file}: book {bk.sums['md5sum']}, here {h.sums['md5sum']}"))
        elif bk.skip and not h.skip and not h.option:
            out.append(Difference(key, "commented out in the book, always built here (an option would keep "
                                       "the book's choice visible)"))
        elif h.skip and not bk.skip:
            out.append(Difference(key, f"the book builds it; not built here ({h.skip})"))
    order_have = [n for n in have if n in book]
    order_book = [n for n in book if n in have]
    if order_have != order_book:
        first = next(i for i, (a, x) in enumerate(zip(order_have, order_book)) if a != x)
        out.append(Difference("component:order", f"built in another order than the book's, from "
                                                 f"{order_have[first]} (book: {order_book[first]})"))
    return out


def sort_out(diffs: list[Difference], accepted: dict[str, str]
             ) -> tuple[list[Difference], list[Difference], list[Difference], list[str]]:
    """(differences to show, minor ones, accepted ones, accepted keys that match
    no difference any more) for meta.book_differences."""
    keys = {d.key for d in diffs}
    open_ = [d for d in diffs if d.key not in accepted or not d.acceptable]
    return ([d for d in open_ if not d.minor], [d for d in open_ if d.minor],
            [d for d in diffs if d.key in accepted and d.acceptable], sorted(k for k in accepted if k not in keys))


def book_draft(name: str, roots: dict[str, Path]) -> tuple[str, Path, dict, "b.Converter"] | None:
    """(book, page, draft, converter) for the book page of package name, or None."""
    lfs_pages = {v: k for k, v in b.LFS_NAMES.items()}  # elfutils is LFS's libelf page
    for book_name, root in roots.items():
        for page in dict.fromkeys((lfs_pages.get(name, name), name, name.lower())):
            try:
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    path, only = b.find_page(root, page, b.db_chapters(book_name))
            except (LookupError, SystemExit):
                continue
            doc = b.parse_html(path.read_text(encoding="utf-8"))
            sections = b.package_sections(doc)
            if sections:
                match = [s for s in sections if s[0] in (only, name, name.lower())]
                if not match:
                    return None  # a page of several packages (x7lib, frameworks6): a group
                section = match[0]
            else:
                section = None
            try:
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    conv = b.converters(path, root, doc, [section] if section else [])[0]
                    _, draft = conv.convert()
            except SystemExit:
                return None
            if isinstance(conv, b.LfsConverter):
                # LFS is built in the book's order: each package requires the one before
                previous = b.lfs_previous(root, path, b.db_chapters(book_name))
                if previous:
                    draft["meta"]["dependencies"]["required"].insert(0, previous)
            return book_name, path.relative_to(root), draft, conv
    return None


def hyperlink(text: str, uri: str) -> str:
    """text as a link a terminal can open (OSC 8; terminals without it show the text)."""
    return f"\033]8;;{uri}\033\\{text}\033]8;;\033\\"


def page_link(name: str, book_name: str, root: Path, page: Path, tty: bool | None = None) -> str:
    """BLFS x/libdrm.html, in a terminal a link to the page (at the package's section,
    on a page of several), as `sol-pkg book` opens it."""
    text = f"{book_name.upper()} {page}"
    if not (sys.stdout.isatty() if tty is None else tty):
        return text
    found = book.locate(name, {book_name: root})
    anchor = found[3] if found and found[2] == root / page else None
    return hyperlink(text, book.file_uri(root / page, anchor))


BOOK_PAGE_RE = re.compile(r"^(BLFS|SLFS|LFS) (\S+\.html)$")


def page_differences(data: dict, root: Path, page: str) -> list[Difference]:
    """A package made from a book page that isn't a package page (meta.book_page:
    BLFS's which.html, introduction/systemd-units.html): nothing to convert, but a
    download's file name at the package's version should be on the page, so a
    version the book has moved on from shows up."""
    text = (root / page).read_text(encoding="utf-8")
    for item in expand_version(data).get("download") or []:
        files = [download_filename(u) for u in item.get("urls") or []]
        if files and not any(f in text for f in files):
            return [Difference("version", f"the page doesn't name {files[0]}: the book has another version?")]
    return []


def release_page(data: dict) -> str | None:
    """Where a package's new versions are announced: meta.upstream, else worked out
    from its first download URL (a GitHub, GitLab or Forgejo project's releases,
    PyPI's or crates.io's page, or the download directory); None without a download."""
    upstream = data["meta"].get("upstream")
    if upstream:
        return upstream
    url = next((u for item in data.get("download") or [] for u in item.get("urls") or []), None)
    if url is None:
        return None
    for pattern, page in ((r"(https://github\.com/[^/]+/[^/]+)/", r"\1/releases"),
                          (r"(https://[^/]+/.+?)/-/(?:archive|releases)/", r"\1/-/releases"),
                          (r"(https://[^/]+/[^/]+/[^/]+)/archive/", r"\1/releases"),
                          (r"https://files\.pythonhosted\.org/packages/source/./([^/]+)/", r"https://pypi.org/project/\1/"),
                          (r"https://static\.crates\.io/crates/([^/]+)/", r"https://crates.io/crates/\1")):
        m = re.match(pattern, url)
        if m:
            return m.expand(page)
    cut = url.find("{version}")  # the directory above the first part with the version in it
    return url[:url.rfind("/", 0, cut if cut >= 0 else len(url)) + 1]


def outside_report(rows: list[tuple[str, str, dict, str | None]], index: dict[str, str]) -> str:
    """The packages to follow upstream, for --outside: rows of (name, kind, package
    data, the book's version); kind is "outside" (no book page), "here" (outside,
    with no download: written here) or "newer" (an accepted newer version than the
    book's)."""
    heads = {"outside": "Not in the books: new versions come from upstream",
             "newer": "Newer than the book (an accepted version difference): upstream until the book catches up",
             "here": "Written here, no download"}
    out = []
    for kind in ("outside", "newer", "here"):
        group = [r for r in rows if r[1] == kind]
        if not group:
            continue
        nw = max(len(r[0]) for r in group)
        vw = max(len(r[2]["meta"]["version"]) for r in group)
        cw = max(len(index[r[0]].split("/")[0]) for r in group)
        out.append(f"{heads[kind]} ({len(group)}):")
        for name, _, data, book_version in group:
            line = f"  {name:<{nw}}  {data['meta']['version']:<{vw}}  {index[name].split('/')[0]:<{cw}}"
            if kind == "newer":
                line += f"  book {book_version}"
            page = release_page(data)
            if page:
                line += f"  {page}"
            out.append(line.rstrip())
            if kind == "newer":
                out.append(f"  {'':<{nw}}  {data['meta']['book_differences']['version']}")
        out.append("")
    return "\n".join(out)


def main(argv: list[str]) -> int:
    names, verbose, show_accepted, strict, only_book, outside = [], False, False, False, None, False
    it = iter(argv)
    for a in it:
        if a in ("-h", "--help"):
            print(__doc__)
            return 0
        elif a == "-v":
            verbose = True
        elif a in ("-a", "--accepted"):
            show_accepted = True
        elif a == "--strict":
            strict = True
        elif a == "--outside":
            outside = True
        elif a == "--book":
            only_book = next(it, None)
            if only_book not in b.BOOK_NAMES:
                print(f"--book needs one of: {', '.join(b.BOOK_NAMES)}", file=sys.stderr)
                return 2
        elif a.startswith("-"):
            print(f"unknown option {a}", file=sys.stderr)
            return 2
        else:
            names.append(a)

    roots = {}
    for book_name in (only_book,) if only_book else b.search_books():
        with contextlib.redirect_stdout(io.StringIO()):
            root = b.book_root(book_name)
        if root is not None:
            roots[book_name] = root
    if not roots:
        print(f"no books in {b.BOOKS_DIR}", file=sys.stderr)
        return 2

    index = load_index()
    unknown = [n for n in names if n not in index]
    if unknown:
        print(f"not in install_db: {', '.join(unknown)}", file=sys.stderr)
        return 2
    packaged = {n.lower() for n in index}
    differing = accepted_total = 0
    unaccepted = False
    not_in_books, from_pages, report = [], [], []
    page_roots = dict(roots)
    for name in names or sorted(index, key=str.lower):
        data = json.loads((settings.get().db_root / index[name]).read_text())
        accepted = data["meta"].get("book_differences", {})
        page_ref = BOOK_PAGE_RE.match(data["meta"].get("book_page") or "")
        if page_ref:
            from_pages.append(name)
            book_name, page = page_ref[1].lower(), Path(page_ref[2])
            if book_name not in page_roots and not only_book:
                with contextlib.redirect_stdout(io.StringIO()):
                    page_roots[book_name] = b.book_root(book_name)
            root = page_roots.get(book_name)
            if root is None:
                continue  # that book isn't here (or --book names another)
            if not (root / page).is_file():
                unaccepted = True
                differing += 1
                if not outside:
                    print(f"== {name} ({index[name]})\n   meta.book_page: {book_name.upper()} has no {page}")
                continue
            diffs = page_differences(data, root, str(page))
            # only the version is compared; a dependency difference noted there stays as it is
            accepted = {k: v for k, v in accepted.items() if k == "version"}
        else:
            found = book_draft(name, roots)
            if found is None:
                not_in_books.append(name)
                if outside:
                    report.append((name, "outside" if data.get("download") else "here", data, None))
                continue
            book_name, page, draft, conv = found
            root = roots[book_name]
            diffs = compare(data, draft, conv, packaged)
            if outside and "version" in accepted and compare_versions(data["meta"]["version"], draft["meta"]["version"]) > 0:
                report.append((name, "newer", data, draft["meta"]["version"]))
        major, minor, acc, stale = sort_out(diffs, accepted)
        accepted_total += len(acc)
        if major:
            unaccepted = True
        if outside or not (major or stale or (verbose and minor) or (show_accepted and acc)):
            differing += bool(major or stale)
            continue
        differing += bool(major or stale)
        print(f"== {name} ({index[name]}; {page_link(name, book_name, root, page)})")
        shown = major + (minor if verbose else []) + (acc if show_accepted else [])
        width = max([len(d.key) for d in shown] + [len(k) for k in stale], default=0)
        for d in major + (minor if verbose else []):
            print(f"   {d.key:<{width}}  {d.text}")
        if show_accepted:
            for d in acc:
                print(f"   {d.key:<{width}}  accepted: {accepted[d.key]}  ({d.text})")
        for k in stale:
            print(f"   {k:<{width}}  meta.book_differences names a difference there no longer is; remove it")
        if minor and not verbose:
            count = {p: sum(d.key.startswith(p + ":") for d in minor) for p in MINOR_LABELS}
            parts = [plural(n, *MINOR_LABELS[p]) for p, n in count.items() if n]
            print(f"   (+ {', '.join(parts)}; -v lists them)")
    if outside:
        print(outside_report(report, index), end="")
        if differing:
            print(f"({plural(differing, 'package differs', 'packages differ')} from the books besides; bookdiff without --outside lists them)")
        return 1 if strict and unaccepted else 0
    checked = len(names or index) - len(not_in_books)
    print(f"\nbookdiff: {differing} of {checked} packages differ from the books"
          f" ({plural(accepted_total, 'accepted difference', 'accepted differences')}{'' if show_accepted or not accepted_total else ', -a lists them'}"
          + (f"; {plural(len(from_pages), 'package', 'packages')} from a book page that isn't a package page"
             + (f": {', '.join(from_pages)}" if verbose else "") if from_pages else "") + ");"
          f" {len(not_in_books)} not in the books"
          + (f": {', '.join(not_in_books)}" if verbose and not_in_books else " (-v lists them; --outside with versions and release pages)"
             if not_in_books else ""))
    return 1 if strict and unaccepted else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
