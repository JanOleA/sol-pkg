#!/usr/bin/env python3
"""logcheck: what the configure steps of a machine's builds looked for, checked
against the package database and what is installed there now.

Usage: logcheck.py [LOGS_DIR] [--files DIR] [--installed FILE] [PKG...] [--rebuilds] [--docs] [-v]

    LOGS_DIR         a copy of the machine's logs_dir (<pkg>-<ver>/NN-role.log);
                     default: this machine's own (sol-pkg settings: logs_dir)
    --files DIR      a copy of its /var/lib/sol-pkg/files (<pkg>.list);
                     default: this machine's
    --installed FILE a copy of its installed.json (for the install dates);
                     default: this machine's
    PKG...           only these packages' logs (with no LOGS_DIR, a first
                     argument that is a directory is taken as LOGS_DIR)
    --rebuilds       only what a rebuild would change (categories 1-3: not found
                     when built, installed now), by the package to rebuild
    --docs           also documentation tools (gi-docgen, doxygen, xmlto, scdoc,
                     ...: DOC_TOOLS), which are left out by default
    -v               also list where each name was looked for

On a build machine, `sol-pkg logcheck --rebuilds` (sol-pkg installed with
--with-dev) lists the packages that a rebuild would give a feature they were
built without, because what it needs was installed after them.

It reads what meson (`Dependency X found: NO`, `Program X found: YES`), CMake
(`Could NOT find X`, pkg_check_modules, KDE's feature summary) and pkg-config
report, finds the installed package that provides each name today (its .pc
file, CMake config directory, program or library in the file lists), and
reports:

  1-3. not found, but installed now, after the package: one it needs (a build
       order problem), one that isn't a dependency at all (missing from the
       package file?), or an optional one (the feature is missing until a rebuild)
  4. not found, though installed before it (a version, prefix or detection problem)
  5. not found, not installed, but in install_db: a feature left out (by name;
     a guess, so check it)
  6. found, but not a dependency of the package, directly or through its
     required and recommended dependencies: on another machine the plan may
     build it later, and the package then quietly goes without

Packages of the base LFS system (lfs_db) are never reported as providers, and
the names in IGNORE (known non-findings, with the reason) are never reported.
"""
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))  # the runtime modules
import components  # noqa: E402
from packages import DOC_TOOLS, load_index, load_json  # noqa: E402
import settings  # noqa: E402

KINDS = ("required", "recommended", "optional")

# Documentation tools (packages.DOC_TOOLS): left out of the report unless --docs.

# Known non-findings: (package, or package/component of a loop page; the name
# looked for) -> why it doesn't matter. Each was checked against a build log;
# they are left out of every category.
IGNORE = {
    ("systemd", "polkit-gobject-1"):
        "only looked for to install the old .pkla rules (polkit <= 0.105); polkit support is "
        "built in without it (the summary lists polkit as enabled, the .policy files are installed)",
    ("systemd", "git"): "only for the version string, from a git checkout",
    ("systemd", "rsync"): "only a build helper",
    ("systemd", "pwquality"): "password checks for homectl and systemd-firstboot, both disabled here (-D homed=disabled, "
                              "-D firstboot=false)",
    ("systemd", "glib-2.0"): "tests only",
    ("systemd", "gobject-2.0"): "tests only",
    ("systemd", "gio-2.0"): "tests only",
    ("systemd", "xsltproc"): "the man pages (-D man=auto)",
    # cairo: only its test suite (test/, boilerplate/) uses these, to render and
    # compare its PostScript, PDF and SVG output; libcairo is the same without them
    ("cairo", "gs"): "test suite only (renders the PostScript output)",
    ("cairo", "poppler-glib"): "test suite only (renders the PDF output)",
    ("cairo", "librsvg-2.0"): "test suite only (renders the SVG output)",
    # the book: "Cairo (for some GObject Introspection tests)"; the cairo-1.0
    # gir and typelib are installed either way
    ("glib2", "cairo"): "GObject Introspection's tests only",
    ("glib2", "cairo-gobject"): "GObject Introspection's tests only",
    ("graphviz", "GLUT"): "only for smyrna, which also needs GtkGLExt and libGTS",
    ("graphviz", "Lua"): "the language bindings are built only with SWIG",
    ("gst10-plugins-bad", "gtk+-3.0"): "the book: for examples",
    ("gst10-plugins-bad", "gtk+-wayland-3.0"): "the waylandsink example only",
    ("gst10-plugins-bad", "libexif"): "the book: for one test",
    ("gst10-plugins-base", "gtk+-3.0"): "the book: for examples",
    ("gst10-plugins-base", "gtk+-x11-3.0"): "examples only",
    ("gst10-plugins-base", "gtk+-wayland-3.0"): "examples only",
    ("gst10-plugins-base", "gdk-pixbuf-2.0"): "examples only",
    ("gst10-plugins-base", "sdl2"): "the GL examples only (tests/examples/gl/sdl)",
    ("gst10-plugins-good", "libraw1394"): "FireWire (the dv1394 plugin), not libraw: logcheck strips the "
                                          "1394 and matches libraw",
    ("gstreamer10", "gtk+-3.0"): "the book: for examples",
    ("gtk3", "sassc"): "only regenerates the Adwaita CSS, which the release tarball already has",
    ("libdisplay-info", "edid-decode"): "the test suite compares its output with v4l-utils' edid-decode",
    ("libdrm", "cairo"): "the book: for tests",
    ("libgudev", "vala"): "only the Vala bindings (gudev-1.0.vapi), for building Vala programs against it; "
                          "not in the book",
    ("libgudev", "vapigen"): "only the Vala bindings (gudev-1.0.vapi)",
    # it tries xkeyboard-config-12 down to -2, then xkeyboard-config
    **{("libxkbcommon", n): "only asked for its xkb_base; without it the default is the same /usr/share/X11/xkb"
       for n in ["xkeyboard-config"] + [f"xkeyboard-config-{v}" for v in range(2, 13)]},
    ("libxkbcommon", "Xvfb"): "the book: for the tests",
    # Linux-PAM: the book installs the prebuilt documentation instead
    ("linux-pam", "xsltproc"): "the book: to build the documentation and man pages",
    ("linux-pam", "xmllint"): "the book: to build the documentation and man pages",
    ("linux-pam", "libtirpc"): "NIS for pam_unix, which also needs libnsl; NIS isn't used",
    ("llvm", "Git"): "only for the revision in the version string, from a git checkout; a tarball has none",
    **{("mesa", n): "only the freedreno (Adreno) tools use Lua, and they aren't built here"
       for n in ("lua54", "lua5.4", "lua-5.4", "lua53", "lua5.3", "lua-5.3", "lua")},
    ("pipewire", "sdl2"): "the book: for some examples",
    ("pixman", "gtk+-3.0"): "the book: for tests and demos",
    ("poppler", "gtk+-3.0"): "only the poppler-glib demo, which isn't installed",
    ("pulseaudio", "gtk+-3.0"): "only a test program; and only the client libraries are built here (-D daemon=false)",
    ("bolt", "git"): "only for the version string, from a git checkout",
    ("swayfx", "git"): "only for the version string, from a git checkout",
    ("wlroots", "cairo"): "the examples, which aren't installed",
    ("xkeyboard-config", "xsltproc"): "the man page",
    ("xorg-server", "xsltproc"): "the documentation",
    ("linux-pam", "xmlcatalog"): "the book: to build the documentation and man pages",
    ("pipewire", "gstack"): "gdb's gstack, for the test setups",
    **{(p, n): "meson's test setups (valgrind runs of the tests)"
       for p in ("colord", "glib2", "libxkbcommon", "pipewire", "wireplumber") for n in ("valgrind",)},
    ("xdg-desktop-portal", "flatpak"): "the book: for building the documentation",
    ("xorg-server", "nettle"): "one of the SHA1 implementations it chooses from; without it another is used (OpenSSL's)",
    ("xorg-server", "libgcrypt"): "one of the SHA1 implementations it chooses from; without it another is used (OpenSSL's)",
    ("xwayland", "nettle"): "one of the SHA1 implementations it chooses from; without it another is used (OpenSSL's)",
    ("xwayland", "libgcrypt"): "one of the SHA1 implementations it chooses from; without it another is used (OpenSSL's)",
}

# what a configure step reports: (regex, how it was looked for, group of the name, found?)
MESON = re.compile(r"^(Run-time dependency|Build-time dependency|Dependency|Program|Library) "
                   r"(\S+)(?: for \S+ machine)? found: (YES|NO)")
CMAKE_PC_MISSING = re.compile(r"^--\s+(?:Package '([^']+)' not found|No package '([^']+)' found)")
CMAKE_PC_CHECK = re.compile(r"^-- Checking for module '([^']+)'")
CMAKE_PC_FOUND = re.compile(r"^--\s+Found (\S+), version")
CMAKE_NOT_FOUND = re.compile(r"^-- Could NOT find (\S+?)(?:\s|$)")
CMAKE_FOUND = re.compile(r"^-- Found (\S+?): ")
SUMMARY_HEAD = re.compile(r"^-- The following (?:(\w+) )?packages have (not )?been found:")
SUMMARY_ITEM = re.compile(r"^\s+\* ([^\s,]+)")
SOURCE_DIR = re.compile(r"/blfs_sources/([^/\s'\"]+)/")


def split_dir(name: str) -> tuple[str, str]:
    """'gst10-plugins-good-1.28.1' -> ('gst10-plugins-good', '1.28.1')."""
    m = re.match(r"^(.*?)-(\d[^-]*)$", name)
    return (m.group(1), m.group(2)) if m else (name, "")


def keys(name: str) -> list[str]:
    """The names a provider may be filed under: 'gudev-1.0' -> gudev-1.0, gudev;
    'LibEdit' -> libedit, edit."""
    n = name.lower().split(">")[0].split("=")[0].split("<")[0].strip()
    out = [n]
    short = re.sub(r"[-_.]?\d+(\.\d+)*$", "", n)
    out.append(short)
    for k in list(out):
        out.append(k[3:] if k.startswith("lib") else "lib" + k)
    return [k for i, k in enumerate(out) if k and k not in out[:i]]


def providers_from_lists(files_dir: Path, date: dict[str, str]) -> dict[str, set[str]]:
    """name (lower case) -> the packages whose file list provides it.

    A file can be in several lists: one package modified another's file, or an
    older list holds every file changed while its build ran, so a build stopped
    and resumed days later also lists what was installed in between (plasma-all:
    Lua, Qt6, gdk-pixbuf). Then a package that recorded it as modified
    (<pkg>.modified) doesn't count, a package the name points to wins (libheif.pc:
    libheif), and otherwise the package installed first."""
    owners: dict[str, list[str]] = defaultdict(list)
    for lst in files_dir.glob("*.list"):
        mod = lst.with_suffix(".modified")
        modified = set(mod.read_text(errors="replace").splitlines()) if mod.exists() else set()
        for line in lst.read_text(errors="replace").splitlines():
            if line not in modified:
                owners[line].append(lst.stem)
    prov: dict[str, set[str]] = defaultdict(set)
    pats = [re.compile(r"/pkgconfig/([^/]+)\.pc$"),
            re.compile(r"/(?:lib|lib64|share)/cmake/([^/]+)/"),
            re.compile(r"/cmake/[^/]+/([A-Za-z0-9_.+-]+?)(?:Config|-config)\.cmake$"),
            re.compile(r"/lib(?:64)?/(lib[^/]+?)\.so$")]
    program = re.compile(r"/s?bin/([^/]+)$")
    for line, pkgs in owners.items():
        first = min(pkgs, key=lambda n: date.get(n) or "~")
        for p in pats:
            m = p.search(line)
            if m:
                named = [n for n in pkgs if n.lower() in keys(m.group(1))] if len(pkgs) > 1 else []
                prov[m.group(1).lower()].add(named[0] if len(named) == 1 else first)
        m = program.search(line)
        if m:  # matched only by its exact name (libssh is not ssh)
            prov["bin:" + m.group(1).lower()].add(first)
    return prov


def scan_log(path: Path) -> tuple[str | None, list[tuple[str, str, bool]]]:
    """(the source tree's directory name, [(name, how, found)]) of one step's log.

    A package CMake's summary lists as RUNTIME is only used by the built program
    when it runs (plasma-disks calls smartctl by name), so a rebuild changes
    nothing: its not-found lines are left out."""
    found: list[tuple[str, str, bool]] = []
    runtime: set[str] = set()
    tree = None
    checking: str | None = None
    summary: bool | None = None
    summary_runtime = False
    for line in path.read_text(errors="replace").splitlines():
        if tree is None:
            m = SOURCE_DIR.search(line)
            if m:
                tree = m.group(1)
        if summary is not None:
            m = SUMMARY_ITEM.match(line)
            if m:
                if summary_runtime:
                    runtime.add(m.group(1).lower())
                else:
                    found.append((m.group(1), "cmake summary", summary))
                continue
            if line.strip() and not line.startswith("   "):
                summary = None
        if m := SUMMARY_HEAD.match(line):
            summary = m.group(2) is None
            summary_runtime = m.group(1) == "RUNTIME"
        elif m := MESON.match(line):
            how = "meson program" if m.group(1) == "Program" else "meson"
            found.append((m.group(2), how, m.group(3) == "YES"))
        elif m := CMAKE_PC_CHECK.match(line):
            checking = m.group(1)
        elif m := CMAKE_PC_MISSING.match(line):
            found.append((m.group(1) or m.group(2), "pkg-config", False))
            checking = None
        elif checking and (m := CMAKE_PC_FOUND.match(line)):
            found.append((checking.split(">")[0].split("=")[0].strip(), "pkg-config", True))
            checking = None
        elif m := CMAKE_NOT_FOUND.match(line):
            found.append((m.group(1), "cmake", False))
        elif m := CMAKE_FOUND.match(line):
            found.append((m.group(1), "cmake", True))
    return tree, [f for f in found if f[2] or f[0].lower() not in runtime]


def closure(pkg: str, metas: dict[str, dict], kinds=KINDS) -> set[str]:
    """pkg's dependencies of these kinds, and what those need (required,
    recommended) to build, transitively: what a plan builds before pkg (kinds
    required and recommended), or at least knows of (any kind)."""
    deps = metas.get(pkg, {}).get("dependencies", {})
    runtime = set(deps.get("runtime", []))
    seen = {d for k in kinds for d in deps.get(k, []) if d not in runtime or len(kinds) == 3}
    todo = list(seen)
    while todo:
        d = metas.get(todo.pop(), {}).get("dependencies", {})
        runtime = set(d.get("runtime", []))
        for k in ("required", "recommended"):
            for x in d.get(k, []):
                if x not in seen and x not in runtime:
                    seen.add(x)
                    todo.append(x)
    return seen


def main(argv: list[str]) -> int:
    args, files_dir, installed_path, verbose, rebuilds, docs = [], None, None, False, False, False
    it = iter(argv)
    for a in it:
        if a in ("-h", "--help"):
            print(__doc__)
            return 0
        elif a == "--files":
            files_dir = Path(next(it, "") or sys.exit("--files needs a directory"))
        elif a == "--installed":
            installed_path = Path(next(it, "") or sys.exit("--installed needs a file"))
        elif a == "-v":
            verbose = True
        elif a == "--rebuilds":
            rebuilds = True
        elif a == "--docs":
            docs = True
        elif a.startswith("-"):
            sys.exit(f"unknown option {a}")
        else:
            args.append(a)
    # this machine's own logs, file lists and records, unless copies are named
    logs_dir = Path(args.pop(0)) if args and Path(args[0]).is_dir() else settings.get().logs_dir
    files_dir = files_dir or settings.get().files_dir
    installed_path = installed_path or settings.get().installed_path
    for path in (logs_dir, files_dir, installed_path):
        if not path.exists():
            sys.exit(f"error: {path} does not exist")
    report = check(logs_dir, files_dir, installed_path, set(args))
    hidden = 0
    if not docs:
        doc_keys = [k for k in report if k[1] in DOC_TOOLS and (not rebuilds or k[0] in (1, 2, 3))]
        hidden = sum(len({w for w, _, _ in report[k]}) for k in doc_keys)
        report = {k: v for k, v in report.items() if k[1] not in DOC_TOOLS}
    note = (f"\n{hidden} hits on documentation tools left out ({', '.join(sorted(DOC_TOOLS))}); "
            "--docs shows them.") if hidden else ""
    if rebuilds:
        status = print_rebuilds(report, verbose)
        if note:
            print(note)
        return status
    if not report:
        print("Nothing to report.")
    for cat in sorted(TITLES):
        items = sorted((p, v) for (c, p), v in report.items() if c == cat)
        if not items:
            continue
        print(f"\n{cat}. {TITLES[cat]} ({len(items)}):")
        for p, uses in items:
            wheres = sorted({w for w, _, _ in uses})
            print(f"  {p}: {', '.join(wheres)}")
            if verbose:
                for w, name, how in sorted(set(uses)):
                    print(f"      {w}: {name} ({how})")
    if note:
        print(note)
    return 0


def print_rebuilds(report: dict, verbose: bool = False) -> int:
    """Categories 1-3 by the package to rebuild: what it didn't find when it was
    built, and that is installed now (so a rebuild would find it)."""
    by_pkg: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    for (cat, provider), uses in report.items():
        if cat in (1, 2, 3):
            for where, name, _ in uses:
                by_pkg[where][provider].add(name)
    if not by_pkg:
        print("Nothing to rebuild: every dependency a build didn't find is still missing, or was found.")
        return 1
    for where in sorted(by_pkg):
        provs = by_pkg[where]
        print(f"{where}: {', '.join(sorted(provs))}")
        if verbose:
            for p in sorted(provs):
                print(f"    {p}: looked for {', '.join(sorted(provs[p]))}")
    print(f"\n{len(by_pkg)} to rebuild for what was installed after them "
          "(sol-pkg install PKG; for a loop page's component: sol-pkg install PKG --only COMPONENT).")
    return 0


TITLES = {1: "Not found when built, installed later, though the package needs it (required or "
             "recommended, or through those): a build order problem",
          2: "Not found when built, installed later, and not a dependency: one the package file "
             "may be missing",
          3: "Not found when built: an optional dependency, installed later (rebuild for the feature)",
          4: "Not found when built, though installed before: a version, prefix or detection problem",
          5: "Not found, not installed, but in install_db (matched by name: check)",
          6: "Found, but not among the package's dependencies (or what they build on): another "
             "machine's plan may build it later"}


def check(logs_dir: Path, files_dir: Path, installed_path: Path,
          only: set[str] = frozenset()) -> dict[tuple[int, str], list[tuple[str, str, str]]]:
    """(category (see TITLES), provider or install_db package) -> [(package or
    package/component, the name looked for, how)]."""
    index = load_index(settings.get().db_root)
    base = set(load_index(settings.get().db_root.parent / "lfs_db"))
    datas = {n: load_json(settings.get().db_root / p) for n, p in index.items()}
    metas = {n: d["meta"] for n, d in datas.items()}
    comp_names = {n: {c.name for c in components.components(d)} for n, d in datas.items()}
    records = load_json(installed_path)["installed_packages"]
    date = {n: (e.get("installed") or {}).get("date", "") for n, e in records.items()}
    prov = providers_from_lists(files_dir, date)

    def provider(name: str, how: str = "") -> set[str]:
        if how == "meson program":  # nm is binutils' program, not NetworkManager's libnm
            return prov.get("bin:" + name.lower(), set())
        for k in keys(name):
            if k in prov:
                return prov[k]
        return prov.get("bin:" + name.lower(), set())

    db_by_key: dict[str, str] = {}
    for n in index:
        for k in keys(n):
            db_by_key.setdefault(k, n)

    # (category, provider or db package) -> [(where, name, how)]
    report: dict[tuple[int, str], list[tuple[str, str, str]]] = defaultdict(list)
    # <pkg>-<ver>.prev-N: earlier builds' logs; only the last build is checked
    for d in sorted(p for p in logs_dir.iterdir() if p.is_dir() and not re.search(r"\.prev-\d+$", p.name)):
        pkg, _ = split_dir(d.name)
        if pkg not in index or (only and pkg not in only):
            continue
        known = closure(pkg, metas) | {pkg}
        needed = closure(pkg, metas, ("required", "recommended"))
        # a package that builds a dependency too (meta.provides: plasma-all builds
        # plasma-activities, which kio-extras requires) is as good as that dependency
        for deps in (known, needed):
            deps |= {n for n, m in metas.items() if set(m.get("provides") or []) & deps}
        direct = {d: k for k in reversed(KINDS) for d in metas[pkg]["dependencies"].get(k, [])}
        per_where: dict[str, dict[str, tuple[str, bool]]] = defaultdict(dict)
        for log in sorted(d.glob("*.log")):
            tree, found = scan_log(log)
            comp = split_dir(tree)[0] if tree else ""
            where = f"{pkg}/{comp}" if comp in comp_names[pkg] else pkg
            for name, how, ok in found:
                # a name found once counts as found (meson tries lua-5.4, then lua)
                prev = per_where[where].get(name)
                if not prev or (ok and not prev[1]):
                    per_where[where][name] = (how, ok)
        for where, names in per_where.items():
            found_provs = {p for n, (h, ok) in names.items() if ok for p in provider(n, h)}
            for name, (how, ok) in sorted(names.items()):
                if (pkg, name) in IGNORE or (where, name) in IGNORE:
                    continue
                provs = provider(name, how) - {pkg} - base
                if ok:
                    for p in sorted(provs - known):
                        if p in index:
                            report[(6, p)].append((where, name, how))
                    continue
                if provs:
                    if provs & found_provs:
                        continue  # found under another name (an alternative)
                    for p in sorted(provs):
                        if date.get(p, "") <= date.get(pkg, ""):
                            cat = 4  # there, and still not found
                        elif p in needed:
                            cat = 1  # the plan should have built it first
                        elif p in direct:
                            cat = 3  # an optional dependency, built later
                        else:
                            cat = 2  # not a dependency at all
                        report[(cat, p)].append((where, name, how))
                    continue
                guess = next((db_by_key[k] for k in keys(name) if k in db_by_key), None)
                if guess and guess not in records and guess != pkg:
                    report[(5, guess)].append((where, name, how))
    return dict(report)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
