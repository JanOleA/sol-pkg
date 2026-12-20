"""Shell completion for sol-pkg: what to offer for the word being typed.

The bash and zsh scripts in lib/completion/ ask `sol-pkg __complete`, so what
each command takes is known in one place, here:

    sol-pkg __complete [--bash | --zsh] WORD...

The WORDs are the command line after `sol-pkg`, the last one the word being
completed (empty after a space); --bash LINE takes the line up to the cursor
instead, since bash splits words at = and :. The first line of the output says
what follows:

    words       candidates, one per line
    described   candidates with a description (zsh: WORD:DESCRIPTION)
    files       nothing: let the shell complete a path (dirs: a directory, users: a user;
                atfiles: a path after the @ of @FILE, a package list)

For bash, a candidate is cut after the last = or : of the word being completed,
because bash replaces only the part after it.
"""
import json
import shlex
import sys
from pathlib import Path

# kinds of values: the arguments of a command, and the value after a flag
PACKAGE = "package"          # a package in the database
INSTALLED = "installed"      # an installed package
PACKAGES = "packages"        # PKG,PKG,... (--with, --without)
OPTIONS = "options"          # NAME[=off],... of the packages on the line (--opt)
SETTINGS = "settings"        # NAME= of the settings the packages on the line use (--set)
COMPONENTS = "components"    # COMPONENT,... of the loop page on the line (--only)
COMMAND = "command"          # a sol-pkg command (help)
SECTION = "section"          # a part of a book page (book -s)
DRAFT = "draft"              # a draft in dev/drafts/ (promote)
LFS_ACTION = "lfs-action"    # start, check, prepare, mount, umount, chroot, backup (lfs)
FILE, DIR, USER = "file", "dir", "user"
BOOK, CATEGORY, DB = "book", "category", "db"
NONE = None                  # nothing to offer

# command: (description, its flags: {flag: kind of its value, or None}, kind of its arguments)
_RUNNER = {"--opt": OPTIONS, "--optional": None, "--set": SETTINGS, "--skip-tests": None, "--resume": None, "--step": None,
           "--keep": None, "--show-output": None, "--with-deps": None, "--yes": None,
           "--no-recommended": None, "--with": PACKAGES, "--without": PACKAGES, "--rebuilds": None,
           "--upgrade": None, "--no-download": None, "--insecure-tls": None, "--user": USER, "--no-config": None,
           "--only": COMPONENTS, "--downgrade": None}
_REBUILD = {**{f: k for f, k in _RUNNER.items() if f not in ("--with-deps", "--only", "--step", "--resume", "--upgrade")},
            "--dry-run": None, "--installed": FILE}
COMMANDS = {
    "install": ("build and install packages", _RUNNER, PACKAGE),
    "lfs": ("the host for LFS chapters 5 to 7: prepare it, the chroot, the backup",
            {"--config": FILE, "--force": None, "--dry-run": None}, LFS_ACTION),
    "steps": ("what would run, with placeholders filled in",
              {**_RUNNER, "--script": None, "--script-dir": DIR}, PACKAGE),
    "download": ("only fetch the sources", {"--optional": None, "--opt": OPTIONS, "--insecure-tls": None},
                 PACKAGE),
    "status": ("the install running now, or the last one", {"-a": None, "--all": None}, NONE),
    "list": ("installed packages", {"--outdated": None, "--needs-rebuild": None, "--options-changed": None},
             INSTALLED),
    "info": ("details of installed packages", {}, INSTALLED),
    "files": ("the files a package installed", {"--created": None, "--modified": None, "--dirs": None}, INSTALLED),
    "owner": ("which package installed a file", {}, FILE),
    "stale": ("files an upgrade left behind", {"--remove": None, "--yes": None}, INSTALLED),
    "available": ("packages not installed yet", {"--ready": None, "--installed": FILE}, PACKAGE),
    "deps": ("what installing a package takes",
             {"--no-recommended": None, "--rebuilds": None, "--upgrade": None, "--with": PACKAGES, "--without": PACKAGES,
              "--no-config": None, "--opt": OPTIONS, "--optional": None, "--skip-tests": None,
              "--installed": FILE}, PACKAGE),
    "kernel": ("the kernel options packages need, checked",
               {"--with-deps": None, "--system": None, "--all": None, "--lfs": None, "--config": FILE,
                "--missing": None, "--no-check": None, "--fragment": None, "--skip-tests": None,
                "--no-recommended": None, "--with": PACKAGES, "--without": PACKAGES, "--opt": OPTIONS,
                "--optional": None, "--no-config": None, "--installed": FILE}, PACKAGE),
    "add": ("record a package installed by hand", {}, PACKAGE),
    "forget": ("drop an install record", {"--force": None}, INSTALLED),
    "unmark": ("drop a rebuild mark", {}, INSTALLED),
    "rebuild": ("rebuild every package marked for a rebuild", _REBUILD, NONE),
    "upgrade": ("install every newer version, and rebuild the marked", _REBUILD, NONE),
    "choices": ("what there is to choose for a package", {"--installed": FILE}, PACKAGE),
    "sync": ("update this tool: git pull, or the latest release",
             {"--check": None, "--yes": None, "--from": FILE}, NONE),
    "validate": ("check the database", {"-v": None, "--verbose": None, "--strict": None,
                                        "--no-optional": None, "--summary": None, "--installed": FILE}, NONE),
    "index": ("list every package file", {}, NONE),
    "import": ("draft packages from the books", {"--book": BOOK, "--category": CATEGORY, "--force": None,
                                                 "--diff": None, "--fetch-sums": None}, NONE),
    "promote": ("move finished drafts into the database", {"--all": None, "--force": None,
                                                            "--dry-run": None}, DRAFT),
    "bookdiff": ("how the database differs from the books", {"-v": None, "-a": None, "--accepted": None,
                                                             "--strict": None, "--outside": None,
                                                             "--book": BOOK}, PACKAGE),
    "book": ("a package's page in the books", {"--text": None, "-s": SECTION, "--url": None, "--book": BOOK},
             PACKAGE),
    "logcheck": ("what builds didn't find", {"--files": DIR, "--installed": FILE, "--rebuilds": None,
                                             "--docs": None, "-v": None}, PACKAGE),
    "settings": ("the settings in effect", {}, NONE),
    "test": ("the tools' own tests", {"-v": None}, NONE),
    "help": ("the full help of a command", {}, COMMAND),
}
GLOBAL_FLAGS = {"--db": DB, "--help": None, "--version": None}
BOOKS = ("blfs", "slfs", "lfs")
SECTIONS = ("intro", "kernel", "deps", "install", "explanations", "config", "contents")  # book.py's
CUT = "=:"  # bash's word breaks that can occur in a candidate


def _split(line: str) -> list[str]:
    """The words of a command line up to the cursor; the last is the word being
    completed ('' after a space)."""
    try:
        words = shlex.split(line)
    except ValueError:  # an open quote
        words = line.split()
    if not line or line[-1].isspace():
        words.append("")
    return words


def candidates(words: list[str]) -> tuple[str, list[str]]:
    """(kind of output, candidates) for the last of words, the line after sol-pkg."""
    *before, cur = words or [""]
    db = None
    if before[:1] == ["--db"]:
        if len(before) == 1:
            return "words", _filter(_databases(), cur)
        db, before = before[1], before[2:]
    elif before == [] and cur.startswith("-"):
        return "words", _filter(GLOBAL_FLAGS, cur)
    if not before:
        return "described", [f"{c}\t{COMMANDS[c][0]}" for c in COMMANDS if c.startswith(cur)]
    command = before[0]
    if command not in COMMANDS:
        return "words", []
    _, flags, args_kind = COMMANDS[command]
    if len(before) > 1 and before[-1] in flags and flags[before[-1]]:
        kind = flags[before[-1]]
    elif cur.startswith("@") and args_kind in (PACKAGE, INSTALLED):
        return "atfiles", []  # @FILE: a package list
    elif cur.startswith("-"):
        return "words", _filter(flags, cur)
    else:
        kind = args_kind
    if kind in (FILE, DIR, USER):
        return {FILE: "files", DIR: "dirs", USER: "users"}[kind], []
    return "words", _values(kind, cur, _positional(before[1:], flags), db)


def _positional(args: list[str], flags: dict) -> list[str]:
    """The arguments that aren't flags or flag values (the packages named)."""
    out, skip = [], False
    for a in args:
        if skip:
            skip = False
        elif a in flags:
            skip = flags[a] is not None
        elif not a.startswith("-"):
            out.append(a)
    return out


def _filter(names, cur: str) -> list[str]:
    return sorted(n for n in names if n.startswith(cur))


def _values(kind, cur: str, named: list[str], db: str | None) -> list[str]:
    if kind is None:
        return []
    if kind == COMMAND:
        return _filter(COMMANDS, cur)
    if kind == BOOK:
        return _filter(BOOKS, cur)
    if kind == SECTION:
        return _filter(SECTIONS, cur)
    if kind == LFS_ACTION:
        return _filter(("start", "check", "prepare", "mount", "umount", "chroot", "backup"), cur)
    if kind == DB:
        return _filter(_databases(), cur)
    import packages
    import settings
    if kind == DRAFT:
        return _filter(_drafts(db), cur)
    root = settings.db_path(db, settings.get().db_dir) if db else settings.get().db_root
    try:
        index = packages.load_index(root)
    except SystemExit:  # two packages with one name: nothing to offer
        index = {}
    if kind == CATEGORY:
        return _filter({rel.split("/")[0] for rel in index.values()}, cur)
    if kind == PACKAGE:
        return _filter(index, cur)
    if kind == INSTALLED:
        try:
            installed = json.loads(settings.get().installed_path.read_text())["installed_packages"]
        except (OSError, ValueError, KeyError):
            installed = {}
        return _filter(installed, cur)
    if kind == SETTINGS:  # one NAME=VALUE: offer the names
        import step_settings
        datas = [packages.load_json(root / index[n]) for n in named if n in index]
        return _filter({f"{s}=" for d in datas for s in step_settings.used_names(d) | set(d.get("settings") or {})},
                       cur)
    # comma lists: complete the part after the last comma, keep the rest
    head, _, last = cur.rpartition(",")
    head = head + "," if head else ""
    done = set(head.split(","))
    if kind == PACKAGES:
        names = index
    else:
        datas = [packages.load_json(root / index[n]) for n in named if n in index]
        if kind == OPTIONS:
            import options
            names = {v for d in datas for o in options.definitions(d) for v in (o, f"{o}=off")}
            done |= {d.partition("=")[0] for d in done}
            names = {n for n in names if n.partition("=")[0] not in done}
        else:  # COMPONENTS
            import components
            names = {c.name for d in datas for c in components.components(d) if not c.skip}
    return [head + n for n in _filter(set(names) - done, last)]


def _drafts(db: str | None) -> list[str]:
    """The drafts blfs_import.py wrote for the database (dev/drafts/, another one's in drafts/NAME/)."""
    import settings
    name = db or settings.get().db_name
    where = Path(__file__).resolve().parent.parent / "dev" / "drafts"
    if name != "install_db":
        where = where / Path(name).name
    return sorted({p.stem for p in where.glob("*/*.json")})


def _databases() -> list[str]:
    import settings
    where = Path(settings.get().db_dir)
    return sorted(p.name for p in where.iterdir() if p.is_dir()) if where.is_dir() else []


def main(argv: list[str]) -> int:
    shell = None
    if argv[:1] in (["--bash"], ["--zsh"]):
        shell, argv = argv[0][2:], argv[1:]
    words = _split(argv[0] if shell == "bash" and argv else "")[1:] if shell == "bash" else argv
    try:
        kind, found = candidates(words)
    except (Exception, SystemExit):  # never a traceback or an error (bad settings) in the middle of typing
        return 1
    cur = words[-1] if words else ""
    print(kind)
    for c in found:
        word, _, desc = c.partition("\t")
        if shell == "bash":
            cut = max(cur.rfind(ch) for ch in CUT) + 1
            print(word[cut:])
        elif shell == "zsh" and kind == "described":
            print(word.replace(":", "\\:") + (f":{desc}" if desc else ""))
        else:
            print(c)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
