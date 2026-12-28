#!/usr/bin/env python3
"""The installed-packages database (/var/lib/sol-pkg/installed.json) and file lists.

Each entry in "installed_packages" is the package's "meta" block from install_db
plus, for packages installed through this tool, an "installed" record:

    "installed": {
        "date": "2026-11-13T14:02:11", "time": 1794575531,
        "options": {"docs": false}, "skip_tests": false, "may_failed": [],
        "db": "install_db", "files": "files/zsh.list", "file_count": 1234
    }

"files" is set when there is a file list: files/<pkg>.list in the state
directory. Older records give its full path, e.g.
/var/lib/lfs-installer/files/zsh.list; either way the list is looked for in
the state directory, so the directory can be moved.

The file list holds every non-directory path (files and symlinks) whose ctime
changed while the package's steps ran (for a resumed build, not while it was
paused). It also includes files the package modified rather than created (e.g.
/etc/shells for zsh); since the runner takes a snapshot of the existing files
before each build, those are also in files/<pkg>.modified, and the record has
"modified_count". A list without one is from before this, and doesn't tell them
apart.

The directories the package created (those that weren't there before its first
install) are in files/<pkg>.dirs, and the record has "dir_count"; the snapshot
before the build has the directories too. A package installed before this has
none, and neither does its reinstall: the first install may have created some of
the directories there now. files/<pkg>.sonames (JSON) has the shared libraries in
the list, {path: soname} under "provides", and the sonames its programs and
libraries need from other packages under "needs" (elf.py reads them). A record
from a build says which database it came from ("db": install_db, lfs_db).

files/<pkg>.stale (JSON), after an upgrade or reinstall: the files the install
before created that this one didn't install again (gawk-5.4.1 after gawk 5.4.2),
"files" to remove and "held" ones left alone, with why. They stay in the list
until `stale PKG --remove` removes them (see sort_stale for what is left alone).

Every change to installed.json is made with updating(): read and written under
a lock (installed.json.lock), so two commands changing it at once, such as
`sol-pkg unmark` during an install, can't undo each other's change. The file is
replaced atomically and synced to disk, so a crash leaves the old or the new
version, never a mix.

Usage:
    installed_db.py add PKG[=VERSION]...
                                       record packages as installed (no file list),
                                       e.g. ones built by hand from the book. A
                                       package in install_db takes its meta from
                                       there; any other needs =VERSION.
    installed_db.py forget PKG... [--force]
                                       drop install records, e.g. a mistaken or
                                       duplicate add; files on disk are left alone.
                                       A package with a file list (installed by
                                       the runner) needs --force, and its list
                                       is removed too
    installed_db.py unmark PKG...      drop packages' rebuild marks without
                                       rebuilding them (a rebuild the book asks
                                       for that this system doesn't need), so
                                       plans stop rebuilding them; installing
                                       the triggering package again marks them
                                       again
    installed_db.py owner PATH...      which package lists contain PATH
    installed_db.py list [PATTERN...] [--outdated | --needs-rebuild | --options-changed]
                                       installed packages; a PATTERN is a glob
                                       (py*) or part of a name, in any case;
                                       --outdated: only those whose version
                                       differs from install_db; --needs-rebuild:
                                       only those to rebuild because a package
                                       that lists them in "rebuilds" was installed;
                                       --options-changed: those a build today
                                       would give other options than their
                                       record has (a dependency an option needs
                                       installed since, system.toml or the
                                       package file changed), so a rebuild would
                                       change them
    installed_db.py info PKG...        details of installed packages (exit 1 if
                                       one is not installed)
    installed_db.py files PKG [--created | --modified | --dirs]
                                       the package's file list; --created: only
                                       the files that weren't there before it,
                                       --modified: only those that were; --dirs:
                                       the directories it created instead
    installed_db.py available [PATTERN...] [--ready] [--installed FILE]
                                       packages in install_db that are not
                                       installed, with their missing required
                                       dependencies; --ready: only those with
                                       none missing; --installed FILE: read
                                       installed packages from FILE instead
                                       of installed.json, e.g. a test copy
    installed_db.py stale [PKG...] [--remove] [--yes]
                                       the files an upgrade left behind: created
                                       by the version before, not installed again;
                                       with PKG, each file, and why some are left
                                       alone; --remove: remove the others, and
                                       the directories they leave empty; without
                                       PKG, every package's, after asking (--yes:
                                       without asking). --remove refuses another
                                       system's records (SOL_PKG_STATE)

SOL_PKG_STATE=DIR (or state_dir in /etc/sol-pkg/sol-pkg.toml) uses DIR instead of
/var/lib/sol-pkg, e.g. to look at an LFS system from the host:
SOL_PKG_STATE=/mnt/lfs/var/lib/sol-pkg.
"""
import copy
import fcntl
import fnmatch
import json
import os
import re
import stat
import sys
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from packages import compare_versions, load_index, load_json, one_of_groups, provided, provides_map
import settings
from text import ask, format_duration, plural

# Not scanned for installed files: pseudo filesystems, scratch and log areas,
# home directories, the build area and this tool's own directory.
SCAN_EXCLUDE = {
    "/proc", "/sys", "/dev", "/run", "/tmp", "/var/tmp", "/var/log", "/var/cache",
    "/home", "/root", "/mnt", "/media", "/lost+found",
    "/var/lib/systemd/coredump",  # a program that crashed while a package was built (ibus-compose)
    "/var/lib/flatpak",  # applications installed with it while a package was built (frameworks6's list got LibreWolf)
}
# directories left out of the scans after lists had files in them: those files (and
# directories) go from a list at the package's next install
DROPPED_FROM_LISTS = ("/var/lib/systemd/coredump/", "/var/lib/flatpak/")
# The scans cover the filesystems of these directories (one for all of them, or a
# partition for /usr, /var or /boot), and no other filesystem mounted below them:
# a data disk, a network share, a btrfs subvolume of its own.
SYSTEM_DIRS = ("/", "/usr", "/usr/local", "/opt", "/etc", "/var", "/srv", "/boot", "/boot/efi", "/efi")
# Shared indexes rebuilt by many packages, and state files that change on their
# own; they belong to no single package.
SHARED_FILES = {"/etc/ld.so.cache", "/usr/share/info/dir", "/var/lib/systemd/timesync/clock"}

SUMMARY_NAME_WIDTH = 30
ETC = "/etc/"  # stale files there are left alone: configuration, maybe edited
VAR = "/var/"  # and there: state (flatpak's remotes, colord's databases, mailboxes), made once
STRIP_GAP_NS = 60_000_000_000  # programs changed this close together were stripped in one go,
STRIP_PACKAGES = 10            # when they are those of at least so many packages


# ---------------------------------------------------------------- database

# what installed.json starts as, on a system with nothing installed
EMPTY_TEXT = '{"installed_groups": [], "installed_packages": {}}\n'


class NoRecordsError(Exception):
    """installed.json isn't there, and an empty one would be wrong or can't be written."""


def lost_records() -> str | None:
    """When installed.json isn't there: why this isn't simply a system with nothing
    installed yet, so an empty one would hide what is wrong. None if it may be."""
    s = settings.get()
    path = s.installed_path
    if path.is_symlink():
        return f"{path} is a link to {os.readlink(path)}, which does not exist"
    if next(s.files_dir.glob("*.list"), None):
        return (f"{path} does not exist, but {s.files_dir} has the file lists of installed packages. "
                f"Put {path.name} back (from a backup), or move {s.files_dir} away to start with nothing installed")
    old = settings.OLD_STATE_DIR / path.name
    if s.origin.get("state_dir") == "default" and old.is_file():
        return f"{path} does not exist, but {old} does, from before sol-pkg had its name: move it to {s.state_dir}"
    if not s.state_dir.is_dir() and not s.state_dir.parent.is_dir():
        return (f"{path} does not exist, nor does {s.state_dir.parent}: is the partition it is on mounted, "
                "and state_dir right (sol-pkg settings)?")
    return None


def create_if_missing() -> bool:
    """Start the install records of a new system: an empty installed.json, if there
    is none. True if it was made. Raises NoRecordsError if it shouldn't be
    (lost_records) or can't be."""
    s = settings.get()
    if s.installed_path.exists():
        return False
    problem = lost_records()
    if problem:
        raise NoRecordsError(problem)
    try:
        s.state_dir.mkdir(exist_ok=True)
        with open(s.installed_lock_path, "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)  # as updating(): another command may be making it too
            if s.installed_path.exists():
                return False
            _write_keeping_owner(s.installed_path, EMPTY_TEXT)
    except OSError as e:
        raise NoRecordsError(f"can't create {s.installed_path}: {e.strerror}") from None
    print(f"Created {s.installed_path}: nothing is installed yet")
    return True


def load_db() -> dict:
    if not settings.get().installed_path.exists():
        raise FileNotFoundError(f"{settings.get().installed_path} does not exist")
    return load_json(settings.get().installed_path)


def rebuild_summary(db: dict) -> None:
    pkgs = db["installed_packages"]
    db["summary"] = {
        "package_count": len(pkgs),
        "installed_packages": [f"{n + ',':<{SUMMARY_NAME_WIDTH}}{e['version']}" for n, e in pkgs.items()],
    }
    # keep "summary" as the first key
    for key in [k for k in db if k != "summary"]:
        db[key] = db.pop(key)


def _write_keeping_owner(path: Path, text: str) -> None:
    """Atomically replace path, keeping its owner and mode (the runner runs as root).
    A file name in text that isn't UTF-8 is written as it is on disk (surrogateescape).
    The new file is on disk before it replaces the old one, and the rename is too,
    so a crash or power cut leaves one or the other, whole."""
    tmp = path.with_name(f".{path.name}.tmp{os.getpid()}")
    try:
        with open(tmp, "w", errors="surrogateescape") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        if path.exists():
            st = path.stat()
            os.chmod(tmp, st.st_mode & 0o7777)
            if os.geteuid() == 0:
                os.chown(tmp, st.st_uid, st.st_gid)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    fd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def save_db(db: dict) -> None:
    """Write installed.json. Use updating() to change it, which calls this."""
    rebuild_summary(db)
    _write_keeping_owner(settings.get().installed_path, json.dumps(db, indent=4) + "\n")


_changing: dict | None = None  # the database updating() is changing now


@contextmanager
def updating():
    """installed.json, to change: read under its lock and written when the with
    block ends without an error, if anything changed. The lock is held from the
    read to the write, so another command changing the file meanwhile waits
    instead of having its change overwritten. It is only held for the change
    itself, not for a build. Nested (record_install inside another update), it
    is the same database, written once, at the end of the outer block."""
    global _changing
    if _changing is not None:
        yield _changing
        return
    s = settings.get()
    with open(s.installed_lock_path, "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)  # released when the file is closed
        db = load_db()
        before = copy.deepcopy(db)
        _changing = db
        try:
            yield db
            if db != before:
                save_db(db)
        finally:
            _changing = None


def record_install(name: str, meta: dict, installed: dict | None) -> dict:
    """Add or replace name's entry. An existing entry keeps its position in the list."""
    with updating() as db:
        entry = dict(meta)
        if installed is not None:
            entry["installed"] = installed
        db["installed_packages"][name] = entry
    return db


def mark_rebuilds(name: str, targets: list[str]) -> list[str]:
    """After installing name: mark the installed ones among targets (its
    meta.rebuilds) as needing a rebuild. The mark ("needs_rebuild": [name, ...])
    goes away when the package is installed again (its entry is replaced)."""
    marked = []
    with updating() as db:
        pkgs = db["installed_packages"]
        for t in targets:
            if t in pkgs and t != name:
                needs = pkgs[t].setdefault("needs_rebuild", [])
                if name not in needs:
                    needs.append(name)
                marked.append(t)
    return marked


def note_built_without(name: str, deps: list[str]) -> None:
    """After a plan built name without deps to break a cycle (gdk-pixbuf without
    glycin): record that, so a later plan still installs them, and rebuilds name, if
    this run stops before they come. Goes away as the rebuild mark does."""
    with updating() as db:
        db["installed_packages"][name]["built_without"] = list(deps)


# ---------------------------------------------------------------- file lists

def _device(path: str) -> int:
    return os.stat(path).st_dev


def _system_devices(top: str) -> set[int]:
    """The filesystems of SYSTEM_DIRS under top (/ but in the tests)."""
    devices = set()
    for d in SYSTEM_DIRS:
        try:
            devices.add(_device(os.path.join(top, d.lstrip("/"))))
        except OSError:  # no such directory
            pass
    return devices


def _walk(top: str, exclude: set[str], dirs: list | None = None):
    """(path, DirEntry) of every non-directory under top, outside exclude and on
    the filesystems of SYSTEM_DIRS. dirs: a list to add the (path, DirEntry) of
    the directories it goes into to."""
    devices = _system_devices(top)
    stack = [top]
    while stack:
        try:
            it = os.scandir(stack.pop())
        except OSError:
            continue
        with it:
            for e in it:
                try:
                    if e.is_dir(follow_symlinks=False):
                        if e.path not in exclude and _device(e.path) in devices:
                            stack.append(e.path)
                            if dirs is not None:
                                dirs.append((e.path, e))
                        continue
                except OSError:
                    continue
                yield e.path, e


def scan_changed_during(windows: list, extra_exclude: set[str] = frozenset(), top: str = "/",
                        dirs: list | None = None) -> list[str]:
    """Every non-directory path under / whose ctime falls in one of windows,
    [start_ns, end_ns] pairs (end None: until now), the times the build's steps
    ran. A file changed between them, while a resumed build was paused (e.g. by
    a dependency installed to fix the failure), isn't the build's.
    dirs: a list to add the directories whose ctime falls in windows to, sorted
    (a directory created then has it, as has one whose entries changed then).

    ctime rather than mtime: tar -x, cp -p and install -p keep old mtimes, but
    nothing can set a ctime back, and creating or rewriting a file updates it.
    """
    def changed(e) -> bool:
        try:
            ct = e.stat(follow_symlinks=False).st_ctime_ns
        except OSError:
            return False
        return any(start <= ct and (end is None or ct <= end) for start, end in windows)

    exclude = SCAN_EXCLUDE | extra_exclude
    walked = [] if dirs is not None else None
    found = [path for path, e in _walk(top, exclude, walked) if path not in SHARED_FILES and changed(e)]
    if dirs is not None:
        dirs.extend(sorted(path for path, e in walked if changed(e)))
    return sorted(found)


def scan_existing(extra_exclude: set[str] = frozenset(), top: str = "/", dirs: list | None = None) -> list[str]:
    """Every non-directory path the scans look at, as it is now: taken before a
    build, so its file list can tell the files it created from those it modified.
    dirs: a list to add every directory the scans look at to, sorted, so the
    directories the build creates can be told apart too."""
    walked = [] if dirs is not None else None
    found = sorted(path for path, _ in _walk(top, SCAN_EXCLUDE | extra_exclude, walked))
    if dirs is not None:
        dirs.extend(sorted(path for path, _ in walked))
    return found


def list_path(name: str) -> Path:
    """files/<pkg>.list: every file the package installed or modified."""
    return settings.get().files_dir / f"{name}.list"


def modified_path(name: str) -> Path:
    """files/<pkg>.modified: the files of <pkg>.list that were there before the
    package first wrote them, so it modified them rather than created them."""
    return settings.get().files_dir / f"{name}.modified"


def dirs_path(name: str) -> Path:
    """files/<pkg>.dirs: the directories the package created (that weren't there
    before its first install), e.g. /usr/include/zsh. The file list has no
    directories."""
    return settings.get().files_dir / f"{name}.dirs"


def sonames_path(name: str) -> Path:
    """files/<pkg>.sonames: the shared libraries in its file list, by the soname
    they provide, and the sonames its programs and libraries need (elf.sonames)."""
    return settings.get().files_dir / f"{name}.sonames"


def stale_path(name: str) -> Path:
    """files/<pkg>.stale (JSON): the files the package's previous version created
    that its last install didn't install again, those to remove and those left
    alone, with why (see stale_report in runner.py)."""
    return settings.get().files_dir / f"{name}.stale"


def list_text(paths) -> str:
    return "".join(p + "\n" for p in paths)


def _list_lines(text: str) -> list[str]:
    # not splitlines(), which also breaks a name at a form feed or a \x85
    return [l for l in text.split("\n") if l]


def _read_text(path: Path) -> str:
    return path.read_text(errors="surrogateescape")


def read_list(path: Path) -> list[str]:
    return _list_lines(_read_text(path))


def _write_record(path: Path, text: str | None) -> None:
    """Write one of files/'s records. None (not known) removes it, so an old one
    isn't trusted."""
    if text is None:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    _write_keeping_owner(path, text)


def write_list(name: str, files: list[str]) -> Path:
    path = list_path(name)
    _write_record(path, list_text(files))
    return path


def read_modified(name: str) -> set[str] | None:
    """The package's modified files, or None if its list doesn't say (an install
    from before this was recorded)."""
    path = modified_path(name)
    return set(read_list(path)) if path.exists() else None


def write_modified(name: str, files: list[str] | None) -> None:
    _write_record(modified_path(name), None if files is None else list_text(files))


def read_dirs(name: str) -> list[str] | None:
    """The package's directories, or None if not known (an install from before
    this was recorded)."""
    path = dirs_path(name)
    return read_list(path) if path.exists() else None


def write_dirs(name: str, dirs: list[str] | None) -> None:
    _write_record(dirs_path(name), None if dirs is None else list_text(dirs))


def read_sonames(name: str) -> dict | None:
    path = sonames_path(name)
    return json.loads(path.read_text()) if path.exists() else None


def write_sonames(name: str, info: dict) -> None:
    _write_record(sonames_path(name), json.dumps(info, indent=1) + "\n")


def read_stale(name: str) -> dict | None:
    path = stale_path(name)
    return json.loads(path.read_text()) if path.exists() else None


def write_stale(name: str, report: dict | None) -> None:
    _write_record(stale_path(name), None if report is None else json.dumps(report, indent=1) + "\n")


def remove_lists(name: str) -> None:
    """The package's file list and what goes with it."""
    for path in (list_path(name), modified_path(name), dirs_path(name), sonames_path(name), stale_path(name)):
        path.unlink(missing_ok=True)


def package_lists(skip: str | None = None) -> list[tuple[str, Path]]:
    """(package, its file list's path) of every package with one but skip, by name."""
    return [(p.stem, p) for p in sorted(settings.get().files_dir.glob("*.list")) if p.stem != skip]


# ---------------------------------------------------------------- stale files

def since_ns(date: str) -> int:
    """An install record's date (local time, to the second) as the ctime after
    which a file was changed by something else: the date is taken once the build's
    steps are done, plus a second for its rounding."""
    return int((datetime.fromisoformat(date).timestamp() + 1) * 1_000_000_000)


def installed_ns(name: str, rec: dict, files: list[str] | None = None) -> int:
    """The ctime after which a file of name was changed by something else, from its
    install record: "time" (seconds since 1970), or its date for a record from
    before that. The date is in the time zone of the system then: UTC for what LFS's
    chapter 8 built before glibc's /etc/localtime (glibc itself, man-pages,
    iana-etc), so read in today's zone it is hours off. The file list was written
    right after it, so a list written whole quarters of an hour (what zones differ
    by) from the date gives the difference: a list older than the date, which can't
    be, or a later one when most of the package's files (files: its list) seem to
    have changed since the date too (else the list was only rewritten later)."""
    if "time" in rec:
        return (rec["time"] + 1) * 1_000_000_000
    since = since_ns(rec["date"])
    try:
        written = list_path(name).stat().st_mtime
    except OSError:
        return since
    quarter = 900
    diff = written - (since / 1_000_000_000 - 1)
    offset = int(diff // quarter) * quarter
    if offset == 0 or abs(offset) > 14 * 3600 or diff - offset > 300:
        return since
    if offset > 0:
        ctimes = [ct for f in (read_list(list_path(name)) if files is None else files)
                  if (ct := _ctime_ns(f)) is not None]
        if 2 * sum(ct > since for ct in ctimes) <= len(ctimes):
            return since
    return since + offset * 1_000_000_000


def _ctime_ns(path: str) -> int | None:
    try:
        return os.lstat(path).st_ctime_ns
    except OSError:
        return None


def _strippable(path: str) -> bool:
    """Whether path is something strip works on: a regular ELF file or a static library."""
    try:
        if not stat.S_ISREG(os.lstat(path).st_mode):
            return False
        with open(path, "rb") as f:
            return f.read(8).startswith((b"\x7fELF", b"!<arch>\n"))
    except OSError:
        return False


def strip_windows() -> list[list[int]]:
    """When the system's programs and libraries were stripped (LFS 8.83, by hand), as
    [first, last] ctimes: programs and libraries of at least STRIP_PACKAGES packages
    changed after their packages were installed, within STRIP_GAP_NS of each other.
    Those found are kept in stripped.json: once most of the packages are upgraded
    there is less to tell it by."""
    path = settings.get().state_dir / "stripped.json"
    try:
        known = json.loads(path.read_text())
    except (OSError, ValueError):
        known = []
    changed = []
    pkgs = load_db()["installed_packages"] if settings.get().installed_path.exists() else {}
    for name, lst in package_lists():
        rec = (pkgs.get(name) or {}).get("installed") or {}
        if not rec.get("date"):
            continue
        files = read_list(lst)
        since = installed_ns(name, rec, files)
        changed += [(ct, name) for f in files if (ct := _ctime_ns(f)) is not None and ct > since and _strippable(f)]
    found, group = [], []
    for ct, name in sorted(changed) + [(None, None)]:
        if group and (ct is None or ct - group[-1][0] > STRIP_GAP_NS):
            if len({n for _, n in group}) >= STRIP_PACKAGES:
                found.append([group[0][0], group[-1][0]])
            group = []
        group.append((ct, name))
    windows = known + [w for w in found if not any(a <= w[0] and w[1] <= b for a, b in known)]
    if windows != known:
        try:
            _write_record(path, json.dumps(windows) + "\n")
        except OSError:  # not root: worked out again next time
            pass
    return windows


def stripped_since(name: str, candidates, since_of) -> set[str]:
    """Those of candidates (name's files) whose only change since since_of(file) is
    that they were stripped, as far as that shows: programs and libraries changed
    during a strip (strip_windows) that no other package's list has."""
    changed = {f: ct for f in candidates if (ct := _ctime_ns(f)) is not None and ct > since_of(f) and _strippable(f)}
    if not changed:
        return set()
    windows = strip_windows()
    # name's own may have been the first or the last ones stripped, outside what the others' show
    hits = {f for f, ct in changed.items() if any(a - STRIP_GAP_NS <= ct <= b + STRIP_GAP_NS for a, b in windows)}
    return hits - set(listed_by_others(name, hits))


def package_sonames(name: str, files: list[str], modified: set[str] | None) -> dict:
    """elf.sonames of a package's files, where only the files it created provide:
    not one it only modified that another package created (expect's build touches
    tcl's libtcl8.6.so, which expect needs). One it modified that no package
    created counts as its own, as lfs_db's files over the temporary tools do
    (Python's libpython over chapter 7's)."""
    import elf
    info = elf.sonames(files)
    others = created_by_others({f for f in info["provides"] if f in (modified or ())}, skip=name)
    return elf.sonames(files, own=set(files) - others) if others else info


def sonames_of(name: str) -> dict | None:
    """name's .sonames. When it has none, or one written before elf.SONAMES_VERSION
    (an install by 0.5.x, or before libraries without a soname counted), they are
    worked out from its list and saved, when files/ can be written to (else again
    next time): otherwise expect, which needs Tcl 8.6's libtcl8.6.so, wasn't known
    to, and tcl 9 left it unmarked and the library to remove. None without either."""
    import elf
    info = read_sonames(name)
    if (info is None or info.get("v", 1) < elf.SONAMES_VERSION) and list_path(name).exists():
        info = package_sonames(name, read_list(list_path(name)), read_modified(name))
        try:
            write_sonames(name, info)
        except OSError:
            pass
    return info


def all_sonames(skip: str | None = None) -> dict[str, dict]:
    """{package: its .sonames (sonames_of)} of every package with a file list but skip."""
    names = {p.stem for kind in ("list", "sonames") for p in settings.get().files_dir.glob(f"*.{kind}")}
    return {name: info for name in sorted(names - {skip}) if (info := sonames_of(name)) is not None}


def soname_needers(skip: str | None = None, infos: dict[str, dict] | None = None) -> dict[str, list[str]]:
    """{soname: [the packages but skip whose programs and libraries need it]}, from
    their .sonames (infos: all_sonames(), when the caller has it)."""
    needers: dict[str, list[str]] = {}
    for name, info in (all_sonames(skip) if infos is None else infos).items():
        for so in info.get("needs", []) if name != skip else ():
            needers.setdefault(so, []).append(name)
    return needers


def link_target(path: str) -> str:
    """Where the link path points, one step."""
    return os.path.normpath(os.path.join(os.path.dirname(path), os.readlink(path)))


def same_version_reason(version: str) -> str:
    """Why the files of an install of version are left alone after a build of the
    same version (runner.same_version). In reports: outgrown_files depends on it."""
    return f"{version} is the version that installed them"


# a directory named after a version: python3.14, or perl5's 5.44
VERSION_NAMED_RE = re.compile(r"(\D*)(\d+(?:\.\d+)+)(\D*)")
# a file Python 3.14 made or loads: six.cpython-314.pyc, _snack.cpython-314-x86_64-linux-gnu.so
PYTHON_TAG_RE = re.compile(r"\.cpython-\d+(?=[.-][^/]*$)")


def outgrown_files(name: str, files) -> set[str]:
    """Those of files (name's list) that are for an older version of an interpreter
    than the one installed, while name has files for that one too. After Python 3.15,
    six 1.17.0 is built again, into python3.15: what its build before put in
    python3.14 is stale, though it is the same version of six. By the names:
      * in a directory named after another version than one beside it, which is named
        after the installed version of a package the path names (Python and
        /usr/lib/python3.15, perl and /usr/lib/perl5/5.44);
      * with another CPython tag than the installed Python's, when name has the same
        file with that one (foo.cpython-314.pyc and foo.cpython-315.pyc)."""
    if not settings.get().installed_path.exists():
        return set()
    versions = {p.lower(): e.get("version") or "" for p, e in load_db()["installed_packages"].items() if p != name}
    files = set(files)
    dirs: set[str] = set()
    for f in files:
        d = os.path.dirname(f)
        while d not in dirs and d not in ("/", ""):
            dirs.add(d)
            d = os.path.dirname(d)
    beside: dict[tuple[str, str, str], dict[str, str]] = {}  # {(parent, before, after): {version: directory}}
    for d in dirs:
        parent, base = os.path.split(d)
        if m := VERSION_NAMED_RE.fullmatch(base):
            beside.setdefault((parent, m[1], m[3]), {})[m[2]] = d
    old: list[str] = []
    for (parent, before, _), found in beside.items():
        if len(found) < 2:
            continue
        installed = [versions[w] for w in re.findall(r"[a-z]+", f"{parent}/{before}".lower()) if w in versions]
        current = {v for v in found if any(f"{i}.".startswith(f"{v}.") for i in installed)}
        if current:
            old += [d for v, d in found.items() if v not in current]
    roots = tuple(f"{d}/" for d in old)
    outgrown = {f for f in files if f.startswith(roots)} if roots else set()
    python = re.match(r"(\d+)\.(\d+)", versions.get("python", ""))
    if python:
        tag = f".cpython-{python[1]}{python[2]}"
        for f in files - outgrown:
            now = PYTHON_TAG_RE.sub(tag, f)
            if now != f and now in files:
                outgrown.add(f)
    return outgrown


def needs_replaced_library(name: str, files, infos: dict[str, dict] | None = None) -> set[str]:
    """Those of files (name's) that need a library only an upgrade of another package
    left behind: newt's whiptcl.so, which needs Tcl 8.6's libtcl8.6.so, after a
    build of newt with Tcl 9. That build can't have made them. infos: all_sonames(),
    when the caller has it."""
    import elf
    needed = {f: info[1] for f in files if (info := elf.dynamic(f))}
    if not needed:
        return set()
    stale, current = set(), set()
    for other, info in (all_sonames() if infos is None else infos).items():
        report = read_stale(other) or {}
        left = set() if report.get("held_all") or report.get("from") == report.get("to") \
            else set(report.get("files", ())) | set(report.get("held", ()))
        for f, so in info.get("provides", {}).items():
            (stale if f in left and other != name else current).add(so)
    stale -= current
    return {f for f, sonames in needed.items() if stale.intersection(sonames)}


def outdated_files(name: str, candidates, files, version: str, held_all: str | None,
                   earlier: dict[str, tuple[int, str, str | None]], infos: dict[str, dict] | None = None) -> set[str]:
    """Those of candidates (name's stale files) that the build of the same version
    didn't leave as they were, but replaced (outgrown_files, needs_replaced_library):
    sort_stale's outdated. files: name's list."""
    held = set()
    for f in candidates:
        _, f_version, f_held_all = earlier.get(f, (0, version, held_all))
        if f_held_all == same_version_reason(f_version):
            held.add(f)
    if not held:
        return set()
    outgrown = outgrown_files(name, files) & held
    return outgrown | needs_replaced_library(name, held - outgrown, infos)


def sort_stale(candidates, since: int, old_version: str, provides: dict[str, str], still_provided: set[str],
               needers: dict[str, list[str]], held_all: str | None = None,
               waiting: str | None = None, shared: dict[str, str] | None = None,
               earlier: dict[str, tuple[int, str, str | None]] | None = None,
               stripped: set[str] = frozenset(), current: set[str] = frozenset(),
               outdated: set[str] = frozenset()) -> tuple[list[str], dict[str, str]]:
    """(the files to remove, {file: why it is left alone}) of candidates: files the
    package's previous install (old_version) created that a later one didn't
    install. One that is gone is left out. Left alone: all of them with held_all
    (why none can be trusted, e.g. other options); files in /etc and /var; files changed
    after since (a ctime in ns: by another package, or by hand); a library whose
    soname (provides: {file: soname}) another package needs and the package no
    longer provides (still_provided), until those are rebuilt (the book's Upgrade
    Issues); the rest while packages marked for a rebuild after it are still marked
    (waiting: rebuilds_waiting's why: Python 3.14's interpreter, which meson's
    script still runs with); a file the package only modified that another
    package's list has too (shared: {file: that package}): patch's list got
    make's /usr/bin/make when its build's scan started in make's last second, and
    in lfs_db neither created it, both modified chapter 6's; and a link to a file
    left alone (libfoo.so.1 to libfoo.so.1.0.0), or to one of current, the package's
    files that aren't candidates (vim's ex.1 to vim.1, made only when it isn't there).
    earlier: {file: (since, old_version, held_all)} for those an install before the
    previous one left, which that one didn't install either: what counts for them is
    what changed since that install. stripped: files whose change was only that.
    outdated: those a build of the same version replaced (outdated_files), which are
    not left alone for being that version's."""
    remove, held = [], {}
    for f in sorted(candidates):
        try:
            ctime = os.lstat(f).st_ctime_ns
        except OSError:  # gone
            continue
        so = provides.get(f)
        f_since, f_version, f_held_all = (earlier or {}).get(f, (since, old_version, held_all))
        if f_held_all and not (f in outdated and f_held_all == same_version_reason(f_version)):
            held[f] = f_held_all
        elif f.startswith((ETC, VAR)):
            held[f] = "in /etc" if f.startswith(ETC) else "in /var"
        elif shared and f in shared:
            held[f] = f"also in {shared[f]}'s list"
        elif ctime > f_since and f not in stripped:
            held[f] = f"changed since {f_version} was installed"
        elif so and so not in still_provided and needers.get(so):
            held[f] = f"{so} is still needed by {', '.join(needers[so])}"
        elif waiting:
            held[f] = waiting
        else:
            remove.append(f)
    for f in remove:
        if not os.path.islink(f):
            continue
        if (target := os.path.realpath(f)) in held:
            held[f] = f"a link to {target}, which is left alone"
        elif (target := link_target(f)) in current:
            held[f] = "a link to a file that is installed"
    return [f for f in remove if f not in held], held


def report_since(report: dict) -> int:
    """A stale report's since (or that of one of its "earlier" installs) as a ctime."""
    return report["since_ns"] if "since_ns" in report else since_ns(report["since"])


def earlier_files(groups: list[dict]) -> dict[str, tuple[int, str, str | None]]:
    """sort_stale's earlier, from a report's "earlier" installs."""
    return {f: (report_since(g), g["from"], g.get("held_all")) for g in groups for f in g["files"]}


def stale_now(name: str, infos: dict[str, dict] | None = None) -> tuple[dict, list[str], dict[str, str]] | None:
    """(name's report, the files to remove, {file: why it is left alone}) as things
    are now: a file gone since, or no longer in the list, is left out, one changed
    since is left alone, and a library left alone because other packages needed it
    can go once none of them does, the rest once the packages marked for a rebuild
    after name are rebuilt (or unmarked). Files for an older interpreter that the
    report lacks (outgrown_files: reports from before those were told apart) count
    too. None without a report. infos: all_sonames(), when the caller has it."""
    report = read_stale(name)
    if report is None:
        return None
    listed = set(read_list(list_path(name))) if list_path(name).exists() else set()
    candidates = (set(report["files"]) | set(report["held"])) & listed
    if report["from"] == report["to"]:
        candidates |= outgrown_files(name, listed) - (read_modified(name) or set())
    provides = (sonames_of(name) or {}).get("provides", {})
    still = {so for f, so in provides.items() if f not in candidates}
    shared = listed_by_others(name, candidates & (read_modified(name) or set()))
    since, earlier = report_since(report), earlier_files(report.get("earlier", []))
    stripped = stripped_since(name, candidates, lambda f: earlier[f][0] if f in earlier else since)
    remove, held = sort_stale(candidates, since, report["from"], provides, still, soname_needers(name, infos),
                              report.get("held_all"), rebuilds_waiting(name), shared, earlier, stripped,
                              listed - candidates,
                              outdated_files(name, candidates, listed, report["from"], report.get("held_all"),
                                             earlier, infos))
    return report, remove, held


def marked_after(name: str) -> list[str]:
    """The installed packages still marked for a rebuild after name (needs_rebuild)."""
    if not settings.get().installed_path.exists():
        return []
    return sorted(p for p, e in load_db()["installed_packages"].items() if name in (e.get("needs_rebuild") or []))


def rebuilds_waiting(name: str) -> str | None:
    """Why name's stale files are left alone while packages marked for a rebuild
    after it are still marked, or None: the old version's files may be what they
    still run with (the book's Upgrade Issues: keep the old version until
    everything that uses it has been rebuilt)."""
    marked = marked_after(name)
    if not marked:
        return None
    shown = ", ".join(marked[:3]) + (f" and {len(marked) - 3} more" if len(marked) > 3 else "")
    return f"{shown} {'is' if len(marked) == 1 else 'are'} still marked for a rebuild after {name}"


def abandoned_dirs(old_dirs, new_files) -> list[str]:
    """The outermost of old_dirs (those a package's previous install created) that
    none of new_files (what its new install wrote) is in: /usr/lib/python3.14 once
    Python 3.15 is installed."""
    used: set[str] = set()
    for f in new_files:
        d = os.path.dirname(f)
        while d not in used and d not in ("/", ""):
            used.add(d)
            d = os.path.dirname(d)
    roots: list[str] = []
    for d in sorted(d for d in old_dirs if d not in used):
        if not roots or not d.startswith(roots[-1] + "/"):
            roots.append(d)
    return roots


def dirs_of_others(name: str) -> set[str]:
    """The directories the packages but name created (their .dirs)."""
    return {d for p in settings.get().files_dir.glob("*.dirs") if p.stem != name for d in read_list(p)}


def versioned_dirs(files, version: str) -> set[str]:
    """The directories a package may not have recorded as its own (chapter 7's Python
    created /usr/lib/python3.14, not chapter 8's; an older record has none): the directories of files (the package's) named
    after version or its first two parts, python3.14 for Python 3.14.7, 5.44 for
    Perl 5.44.0: where a version's modules go. Shared directories (/usr/lib)
    aren't named so. Only the whole version: jinja2 3.1.6's 3.1 isn't in python3.14
    (its modules are, and they would mark every package there for a rebuild)."""
    parts = version.split(".")
    names = {version} | ({".".join(parts[:2])} if len(parts) > 2 else set())
    named = re.compile("|".join(rf"(?<![\d.]){re.escape(n)}(?!\.?\d)" for n in sorted(names)))
    found: set[str] = set()
    for f in files:
        d = os.path.dirname(f)
        while d not in ("/", "") and d not in found:
            if named.search(os.path.basename(d)):
                found.add(d)
            d = os.path.dirname(d)
    return found


# a CPython extension module's ABI tag: _giscanner.cpython-314-x86_64-linux-gnu.so
# (a module built for the stable ABI, .abi3.so, loads in any Python 3)
ABI_TAG_RE = re.compile(r"\.(cpython-\d+[a-z]*)(?:-[^/]*)?\.so$")


def interpreter_tags(files) -> set[str]:
    """The ABI tags of the Python interpreter among files: those of the modules in
    its lib-dynload. A module's own tag says what it was built for, not what it
    loads: PyYAML going from cpython-314 to 315 takes nothing from other modules."""
    return abi_tags(f for f in files if "/lib-dynload/" in f)


def built_against_dirs(dirs, version: str) -> set[str]:
    """Those of dirs (a package's own) whose files from other packages may be built
    for it, so that they are lost when it no longer uses the directory: below a lib
    directory (python3.14, Ruby's gems/4.0.0), or named after version. Not shared
    data: vim leaves its icons alone when they are there, so an upgrade installs
    nothing into /usr/share/icons, which isn't lost to Dolphin."""
    named = versioned_dirs({f"{d}/." for d in dirs}, version)
    return {d for d in dirs if d in named or {"lib", "lib32", "lib64", "libexec"} & set(d.split("/")[:-1])}


def abi_tags(files) -> set[str]:
    """The ABI tags of the extension modules among files: {'cpython-314'}."""
    return {m.group(1) for f in files if (m := ABI_TAG_RE.search(f))}


def _created_files(texts, wanted, skip: str | None) -> dict[str, list[str]]:
    """{package: [the files it created that wanted(file) is true for]}, of the
    packages but skip. texts: a list with none of these in it has no such file, which
    spares looking at each of its lines. A list that doesn't say which files the
    package created counts as created throughout."""
    found: dict[str, list[str]] = {}
    for name, path in package_lists(skip):
        text = _read_text(path)
        if not any(t in text for t in texts):
            continue
        modified = read_modified(name) or set()
        if hits := [f for f in _list_lines(text) if wanted(f) and f not in modified]:
            found[name] = hits
    return found


def modules_tagged(tags: set[str], skip: str | None = None) -> dict[str, list[str]]:
    """{package: [its extension modules built for one of tags]}, of the packages
    but skip, wherever they are: gobject-introspection's _giscanner in
    /usr/lib/gobject-introspection. Only those a package created count."""
    return _created_files([f".{t}" for t in tags], lambda f: abi_tags([f]) & tags, skip)


# a program named after its version: /usr/bin/python3.14, tclsh8.6, perl5.44.0
VERSIONED_PROGRAM_RE = re.compile(r"/s?bin/[^/]*[A-Za-z+_-]\d+(?:\.\d+)*$")


def interpreter_of(path: str) -> str | None:
    """What a script's first line runs it with: '/usr/bin/python3.14', or 'python3.14'
    for '#!/usr/bin/env python3.14'. None for anything else."""
    try:
        st = os.lstat(path)
        if not stat.S_ISREG(st.st_mode) or not st.st_mode & 0o111:
            return None
        with open(path, "rb") as f:
            first = f.read(256)
    except OSError:
        return None
    words = os.fsdecode(first[2:].split(b"\n")[0]).split() if first.startswith(b"#!") else []
    if words and os.path.basename(words[0]) == "env":
        words = [w for w in words[1:] if not w.startswith("-") and "=" not in w]
    return words[0] if words else None


def scripts_run_by(interpreters: set[str], skip: str | None = None) -> dict[str, dict[str, str]]:
    """{package: {its script: which of interpreters runs it}}, of the packages but
    skip: the programs they created whose first line names one, but those an upgrade
    of theirs left behind (in their stale report), and those in /var (a Flatpak
    runtime installed during a build, which runs with its own Python)."""
    by_name = {**{os.path.basename(i): i for i in interpreters}, **{i: i for i in interpreters}}
    found: dict[str, dict[str, str]] = {}
    for name, path in package_lists(skip):
        report = read_stale(name) or {}
        not_its = (read_modified(name) or set()) | set(report.get("files", ())) | set(report.get("held", ()))
        hits = {f: by_name[i] for f in read_list(path)
                if f not in not_its and not f.startswith(VAR) and (i := interpreter_of(f)) in by_name}
        if hits:
            found[name] = hits
    return found


def files_in(dirs: list[str], skip: str | None = None) -> dict[str, list[str]]:
    """{package: [the files its list has in dirs]}, of the packages but skip. Only
    the files a package created count, when its list says which: one that only
    wrote into another package's files there (compiled a module of it) isn't
    affected."""
    roots = tuple(d.rstrip("/") + "/" for d in dirs)
    return _created_files(roots, lambda f: f.startswith(roots), skip)


def created_by_others(files, skip: str | None = None) -> set[str]:
    """Those of files that a package but skip lists as created (not in its
    .modified; a list without one counts as created throughout)."""
    found: set[str] = set()
    for name, mine in other_owners(skip, files).items():
        found |= set(mine) - (read_modified(name) or set())
    return found


def soname_providers(skip: str | None = None, exclude=frozenset()) -> dict[str, set[str]]:
    """{soname: the directories they are in} of the sonames the packages but skip
    provide, by their .sonames (all_sonames), from files not in exclude (skip's own:
    another package that lists one of them has the same file, not another copy). The
    directories, since a program's own copy isn't one others can use: kitty has
    Python's libpython3.14.so.1.0 in /opt/kitty/lib."""
    provided: dict[str, set[str]] = {}
    for info in all_sonames(skip).values():
        for f, so in info.get("provides", {}).items():
            if f not in exclude:
                provided.setdefault(so, set()).add(os.path.dirname(f))
    return provided


def summarize_reasons(held: dict[str, str], most: int = 3) -> str:
    """'2: in /etc; 1: changed since 1.0 was installed', the commonest reasons first."""
    counts: dict[str, int] = {}
    for why in held.values():
        counts[why] = counts.get(why, 0) + 1
    ranked = sorted(counts.items(), key=lambda kv: -kv[1])
    text = "; ".join(f"{n}: {why}" for why, n in ranked[:most])
    return text + (f"; {sum(n for _, n in ranked[most:])} for other reasons" if len(ranked) > most else "")


def taken_by_later(name: str, files, since: str) -> dict[str, str]:
    """{file: package} for those of files that a package installed after since
    (an ISO date) lists as its own: created by it, not recorded as modified.
    A list from before resumed builds were handled holds every file changed
    while its build waited, so another package's files can be in it; on a
    reinstall those are dropped."""
    if not settings.get().installed_path.exists():
        return {}
    dates = {n: (e.get("installed") or {}).get("date", "") for n, e in load_db()["installed_packages"].items()}
    taken: dict[str, str] = {}
    for other, shared in other_owners(name, files).items():
        if dates.get(other, "") > since:
            for f in set(shared) - (read_modified(other) or set()):
                taken.setdefault(f, other)
    return taken


def listed_by_others(name: str, files) -> dict[str, str]:
    """{file: the first other package (by name) whose list has it} of files."""
    found: dict[str, str] = {}
    for other, shared in other_owners(name, files).items():
        for f in shared:
            found.setdefault(f, other)
    return found


def other_owners(name: str | None, files) -> dict[str, list[str]]:
    """{other package: [files of ours it also lists]}."""
    ours = set(files)
    if not ours:
        return {}
    return {other: sorted(shared) for other, path in package_lists(name)
            if (shared := ours.intersection(read_list(path)))}


# ---------------------------------------------------------------- CLI

def cmd_add(args: list[str]) -> int:
    """add PKG[=VERSION]...: all are checked first, then all are recorded."""
    index = load_index()
    metas, dbs = {}, {}
    for arg in args:
        name, _, version = arg.partition("=")
        if not name:
            print(f"error: '{arg}': no package name", file=sys.stderr)
            return 1
        if name in index:
            meta = dict(load_json(settings.get().db_root / index[name])["meta"])
            if version and version != meta["version"]:
                print(f"note: {name}: recording version {version}; {settings.get().db_label} has {meta['version']}")
                meta["version"] = version
            dbs[name] = settings.get().db_label
        elif version:
            meta = {"version": version,
                    "dependencies": {"required": [], "recommended": [], "optional": []}}
        else:
            print(f"error: '{name}' is not in {settings.get().db_label}; give its version: {name}=VERSION",
                  file=sys.stderr)
            return 1
        metas[name] = meta

    try:
        create_if_missing()
    except NoRecordsError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    date, now = datetime.now().isoformat(timespec="seconds"), int(time.time())
    with updating() as db:
        for name, meta in metas.items():
            old = db["installed_packages"].get(name)
            installed = {"date": date, "time": now, **({"db": dbs[name]} if name in dbs else {}), "files": None}
            # A file list from an earlier install by the runner still describes files on disk.
            old_files = (old or {}).get("installed", {}).get("files")
            if old_files:
                installed["files"] = old_files
                for key in ("file_count", "modified_count", "dir_count"):
                    if key in old["installed"]:
                        installed[key] = old["installed"][key]
            db["installed_packages"][name] = {**meta, "installed": installed}
            detail = "kept the file list from the earlier install" if old_files else "no file list"
            print(f"{'Updated' if old else 'Added'} {name}-{meta['version']} ({detail})")
    return 0


def cmd_forget(args: list[str]) -> int:
    """forget PKG... [--force]: drop install records (e.g. a mistaken or duplicate
    `add`). Files on disk are never touched. A package installed by the runner
    has a file list; forgetting it needs --force, and its list is removed too."""
    force = "--force" in args
    names = list(dict.fromkeys(a for a in args if a != "--force"))  # once each
    if not names:
        print("error: forget needs a package name", file=sys.stderr)
        return 2
    if not _db_exists():
        return 1
    with updating() as db:
        pkgs = db["installed_packages"]
        for name in names:
            if not _is_installed(name, pkgs):
                return 1
            files = (pkgs[name].get("installed") or {}).get("files")
            if files and not force:
                print(f"error: {name} was installed by the runner and has a file list ({list_path(name)}); "
                      "forgetting it leaves its files on disk unowned. Use --force to do it anyway.",
                      file=sys.stderr)
                return 1
        lists = []
        for name in names:
            users = sorted(k for k, v in pkgs.items() if k not in names
                           and name in v.get("dependencies", {}).get("required", []))
            files = (pkgs.pop(name).get("installed") or {}).get("files")
            if files:
                lists.append(name)
            print(f"Forgot {name}" + (f" and removed {list_path(name)}" if files else "")
                  + (f"; still required by installed {', '.join(users)}" if users else ""))
    for name in lists:  # once the records that name them are gone
        remove_lists(name)
    return 0


def cmd_unmark(names: list[str]) -> int:
    """unmark PKG...: drop the rebuild marks (needs_rebuild) without rebuilding.
    All names are checked first; a package without a mark is only mentioned."""
    if not _db_exists():
        return 1
    with updating() as db:
        pkgs = db["installed_packages"]
        if not all(_is_installed(name, pkgs) for name in names):
            return 1
        for name in names:
            after = pkgs[name].pop("needs_rebuild", None)
            if after:
                print(f"Unmarked {name} (marked for a rebuild after {', '.join(after)})")
            else:
                print(f"{name} has no rebuild mark")
    return 0


def cmd_owner(paths: list[str]) -> int:
    lists = {name: set(read_list(path)) for name, path in package_lists()}
    status = 0
    for raw in paths:
        path = os.path.abspath(raw)
        owners = [n + (" (modified)" if path in (read_modified(n) or ()) else "")
                  for n, files in lists.items() if path in files]
        if owners:
            print(f"{path}: {', '.join(owners)}")
        else:
            print(f"{path}: not in any file list")
            status = 1
    return status


def print_table(head: tuple, rows: list[tuple]) -> None:
    widths = [max(len(r[i]) for r in rows + [head]) for i in range(len(head))]
    for r in [head] + rows:
        print("  ".join(f"{cell:<{w}}" for cell, w in zip(r, widths)).rstrip())


def _db_exists() -> bool:
    path = settings.get().installed_path
    if not path.exists():
        print(f"error: {lost_records() or f'{path} does not exist: nothing is installed yet'}", file=sys.stderr)
        return False
    return True


def _require_db() -> dict | None:
    return load_db() if _db_exists() else None


def _is_installed(name: str, pkgs: dict) -> bool:
    """True if name is installed; else says so, naming one that differs only in case."""
    if name in pkgs:
        return True
    close = [k for k in pkgs if k.lower() == name.lower()]
    hint = f" (installed: {', '.join(close)})" if close else ""
    print(f"error: {name} is not installed{hint}", file=sys.stderr)
    return False


def _db_versions() -> dict[str, str]:
    """{package: version} for every package in install_db."""
    index = load_index()
    return {n: load_json(settings.get().db_root / rel)["meta"]["version"] for n, rel in index.items()}


def _matches(name: str, patterns: list[str]) -> bool:
    if not patterns:
        return True
    name = name.lower()  # base LFS has e.g. "Python"
    for p in (p.lower() for p in patterns):
        if any(c in p for c in "*?["):
            if fnmatch.fnmatchcase(name, p):
                return True
        elif p in name:
            return True
    return False


def options_changed(pkgs: dict, index: dict[str, str], cfg) -> dict[str, list[tuple[str, bool | None, bool, str]]]:
    """Installed packages whose recorded options differ from what a build would
    choose today: name -> [(option, recorded (None: not in the record, the option
    is newer than the build), today, why)]. Records without options (built before
    they were recorded) are left out. An option another installed package needs
    on (its meta.dependency_options, or an option need like "appstream:qt" of an
    option it was built with) counts as on."""
    import options
    meta_of = {}

    def data_of(name):
        if name not in meta_of:
            meta_of[name] = load_json(settings.get().db_root / index[name])
        return meta_of[name]

    needed: dict[str, dict[str, str]] = {}  # package -> option -> who needs it on
    for q, entry in pkgs.items():
        if q not in index:
            continue
        data = data_of(q)
        for dep, opts in (data["meta"].get("dependency_options") or {}).items():
            for o in opts:
                needed.setdefault(dep, {}).setdefault(o, q)
        built = (entry.get("installed") or {}).get("options") or {}
        for o, d in (data.get("options") or {}).items():
            if built.get(o):
                for n in d.get("needs", []):
                    dep, _, dep_opt = n.partition(":")
                    if dep_opt:
                        needed.setdefault(dep, {}).setdefault(dep_opt, q)

    out = {}
    for name, entry in pkgs.items():
        built = (entry.get("installed") or {}).get("options")
        if built is None or name not in index:
            continue
        now = options.decide(data_of(name), name, pkgs, cfg)
        for o, q in needed.get(name, {}).items():
            if o in now:
                now[o] = (True, f"needed by {q}")
        changes = [(o, built.get(o), on, why) for o, (on, why) in sorted(now.items())
                   if (o in built and built[o] != on) or (o not in built and on)]
        if changes:
            out[name] = changes
    return out


def _options_changed_list(patterns: list[str]) -> int:
    import system_config
    db = _require_db()
    if db is None:
        return 1
    try:
        cfg = system_config.load()
    except system_config.ConfigError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    pkgs = db["installed_packages"]
    changed = options_changed(pkgs, load_index(), cfg)
    rows = [(n, pkgs[n]["version"], c) for n, c in sorted(changed.items()) if _matches(n, patterns)]
    if not rows:
        print("no matching packages" if patterns else "every recorded build has the options a build would choose today")
        return 1
    for name, version, changes in rows:
        print(f"{name}-{version}")
        for o, was, on, why in changes:
            state = "on" if on else "off"
            what = (f"{o}: {state} today, not in the build's record (an option added since)" if was is None
                    else f"{o}: {'on' if was else 'off'} in the build, {state} today")
            print(f"  {what} ({why})")
    print(f"\n{plural(len(rows), 'package')}; a rebuild (sol-pkg install PKG) "
          "builds them with today's options.")
    return 0


def cmd_list(args: list[str]) -> int:
    flags = ("--outdated", "--needs-rebuild", "--options-changed")
    outdated = "--outdated" in args
    rebuild = "--needs-rebuild" in args
    patterns = [a for a in args if a not in flags]
    if sum(f in args for f in flags) > 1:
        print("error: --outdated, --needs-rebuild and --options-changed can't be combined", file=sys.stderr)
        return 2
    if "--options-changed" in args:
        return _options_changed_list(patterns)
    db = _require_db()
    if db is None:
        return 1
    available = _db_versions() if outdated else {}
    rows = []
    for name, entry in sorted(db["installed_packages"].items()):
        if not _matches(name, patterns):
            continue
        rec = entry.get("installed")
        new = available.get(name)
        if outdated and (new is None or new == entry["version"]):
            continue
        if rebuild and not entry.get("needs_rebuild"):
            continue
        date = rec["date"].replace("T", " ")[:16] if rec else "-"
        files = str(rec.get("file_count", "-")) if rec and rec.get("files") else "-"
        if outdated and compare_versions(new, entry["version"]) < 0:
            new += " (older)"
        third = new if outdated else ", ".join(entry["needs_rebuild"]) if rebuild else date
        rows.append((name, entry["version"], third, files))
    if not rows:
        print("nothing needs a rebuild" if rebuild and not patterns else
              "no matching packages" if (patterns or outdated) else "nothing installed")
        return 1
    head = ("NAME", "VERSION", "IN INSTALL_DB" if outdated else "REBUILD AFTER" if rebuild else "INSTALLED", "FILES")
    print_table(head, rows)
    if not outdated and not rebuild:
        print(f"\n{plural(len(rows), 'package')}.")
    return 0


def cmd_info(names: list[str]) -> int:
    db = _require_db()
    if db is None:
        return 1
    index = load_index()
    status = 0
    for i, name in enumerate(names):
        if i:
            print()
        entry = db["installed_packages"].get(name)
        in_db = load_json(settings.get().db_root / index[name])["meta"]["version"] if name in index else None
        if entry is None:
            print(f"{name}: not installed" + (f" ({settings.get().db_label} has {in_db})" if in_db else ""))
            status = 1
            continue
        print(f"{name}-{entry['version']}")
        if in_db is None:
            print(f"  {settings.get().db_label + ':':<14}no package file")
        else:
            print(f"  {settings.get().db_label + ':':<14}{index[name]} ({in_db}{', differs' if in_db != entry['version'] else ''})")
        deps_of = entry.get("dependencies", {})
        for kind, deps in deps_of.items():
            if kind == "one_of":  # groups of alternatives, not names
                groups = one_of_groups(deps_of)
                if groups:
                    print(f"  {'one of:':<13} {'; '.join(' / '.join(g) for g in groups)}")
            elif deps:
                print(f"  {kind + ':':<13} {', '.join(deps)}")
        if entry.get("needs_rebuild"):
            print(f"  rebuild:      needed, {' and '.join(entry['needs_rebuild'])} "
                  f"{'was' if len(entry['needs_rebuild']) == 1 else 'were'} installed after it")
        owed = [d for d in entry.get("built_without", []) if d not in db["installed_packages"]]
        if owed:
            print(f"  without:      {', '.join(owed)}, to break a cycle; a plan that uses {name} installs "
                  f"{'it' if len(owed) == 1 else 'them'} and rebuilds {name}")
        rec = entry.get("installed")
        if not rec:
            print("  installed:    yes, no record (the base LFS system)")
            continue
        print(f"  installed:    {rec['date'].replace('T', ' ')}" + (f" ({rec['reason']})" if rec.get("reason") else ""))
        if "options" in rec or "optional" in rec:  # "optional": records from before named options
            on = [o for o, v in rec.get("options", {}).items() if v] + (["(all: --optional)"] if rec.get("optional") else [])
            off = [o for o, v in rec.get("options", {}).items() if not v]
            print(f"  options:      {'on: ' + ', '.join(on) if on else 'none on'}"
                  + (f"; off: {', '.join(off)}" if off else ""))
            if rec.get("skip_tests"):
                print("  tests:        skipped (--skip-tests)")
        if rec.get("components"):  # a loop page (x7lib, frameworks6): what this build built
            comps = rec["components"]
            same = len(set(comps.values())) == 1
            listed = ", ".join(comps) if same else ", ".join(f"{c}-{v}" for c, v in comps.items())
            print(f"  components:   {len(comps)}{f' ({next(iter(comps.values()))})' if same else ''}: {listed}")
        for comp, date in (rec.get("components_rebuilt") or {}).items():  # install PKG --only COMPONENT
            print(f"  rebuilt:      {comp}, {date.replace('T', ' ')} (--only)")
        if rec.get("config"):
            cfg = rec["config"]
            parts = [f"{k} {', '.join(v)}" if isinstance(v, list) else k for k, v in cfg.items()
                     if k != "reason"]
            print(f"  system.toml:  {'; '.join(parts)}" + (f" ({cfg['reason']})" if cfg.get("reason") else ""))
        if rec.get("skipped"):
            print(f"  skipped:      steps {', '.join(map(str, rec['skipped']))} (--step)")
        if rec.get("may_failed"):
            print(f"  failed steps: {', '.join(map(str, rec['may_failed']))} (may-fail)")
        if rec.get("build_seconds") is not None:
            print(f"  build time:   {format_duration(rec['build_seconds'])}")
        if rec.get("sol_pkg"):
            print(f"  built by:     sol-pkg {rec['sol_pkg']}" + (f", from {rec['db']}" if rec.get("db") else ""))
        elif rec.get("db"):
            print(f"  recorded:     from {rec['db']}")
        if rec.get("files"):
            mod = rec.get("modified_count")
            print(f"  files:        {rec.get('file_count', '?')}, in {list_path(name)}"
                  + (f"; {mod} of them modified, not created (files {name} --modified)" if mod else ""))
            if "dir_count" in rec:
                print(f"  directories:  {rec['dir_count']} created, in {dirs_path(name)}")
            libs = read_sonames(name)
            if libs and (libs["provides"] or libs["needs"]):
                print(f"  libraries:    provides {len(set(libs['provides'].values()))}, needs "
                      f"{len(libs['needs'])} from other packages, in {sonames_path(name)}")
        else:
            print("  files:        no list (recorded with 'add')" if "skip_tests" not in rec else "  files:        no list")
    return status


def cmd_available(args: list[str]) -> int:
    path = settings.get().installed_path
    if "--installed" in args:
        i = args.index("--installed")
        if i + 1 >= len(args):
            print("error: --installed needs a file", file=sys.stderr)
            return 2
        path = Path(args[i + 1])
        args = args[:i] + args[i + 2:]
    ready_only = "--ready" in args
    patterns = [a for a in args if a != "--ready"]
    if not path.is_file():
        print(f"error: {path} does not exist", file=sys.stderr)
        return 1
    db = load_json(path)
    installed = set(db["installed_packages"])
    index = load_index()
    installed |= set(provided(installed, provides_map(index)))  # plasma-all: plasma-activities
    rows = []
    for name, rel in sorted(index.items()):
        if name in installed or not _matches(name, patterns):
            continue
        meta = load_json(settings.get().db_root / rel)["meta"]
        deps = meta["dependencies"]
        # runtime ones are installed after the package (cups-filters after cups)
        missing = [d for d in deps.get("required", []) if d not in installed and d not in deps.get("runtime", [])]
        # of alternatives ("GTK-3 or GTK-4"), one installed is enough
        for group in one_of_groups(deps):
            gone = [d for d in group if d in missing]
            if gone and len(gone) < len(group):
                missing = [d for d in missing if d not in gone]
            elif gone:
                missing = [d for d in missing if d not in gone[1:]]
                missing[missing.index(gone[0])] = " or ".join(gone)
        if ready_only and missing:
            continue
        rows.append((name, meta["version"], rel.split("/")[0], ", ".join(missing) or "-"))
    if not rows:
        print("no matching packages" if (patterns or ready_only) else f"everything in {settings.get().db_label} is installed")
        return 1
    head = ("NAME", "VERSION", "CATEGORY", "MISSING REQUIRED DEPENDENCIES")
    print_table(head, rows)
    ready = sum(r[3] == "-" for r in rows)
    print(f"\n{len(rows)} not installed" + ("" if ready_only else f", {ready} with all required dependencies installed"))
    return 0


def cmd_files(args: list[str]) -> int:
    """files PKG [--created | --modified | --dirs]"""
    kinds = [a for a in args if a in ("--created", "--modified", "--dirs")]
    names = [a for a in args if a not in kinds]
    if len(names) != 1 or len(kinds) > 1:
        print("usage: installed_db.py files PKG [--created | --modified | --dirs]", file=sys.stderr)
        return 2
    name = names[0]
    path = list_path(name)
    if not path.exists():
        print(f"error: no file list for '{name}' ({path})", file=sys.stderr)
        return 1
    if kinds == ["--dirs"]:
        dirs = read_dirs(name)
        if dirs is None:
            print(f"error: {name}'s install didn't record the directories it created "
                  "(installed before this was recorded)", file=sys.stderr)
            return 1
        sys.stdout.write(list_text(dirs))
        return 0
    if not kinds:
        sys.stdout.write(_read_text(path))
        return 0
    modified = read_modified(name)
    if modified is None:
        print(f"error: {name}'s file list doesn't tell created files from modified ones "
              "(installed before this was recorded; reinstalling it records it)", file=sys.stderr)
        return 1
    files = read_list(path)
    keep = (lambda f: f in modified) if kinds[0] == "--modified" else (lambda f: f not in modified)
    sys.stdout.write(list_text(f for f in files if keep(f)))
    return 0


def _stale_now_all() -> list[tuple[str, dict, list[str], dict[str, str]]]:
    """(name, report, files to remove, files left alone) of each package with stale files."""
    out = []
    reports = sorted(settings.get().files_dir.glob("*.stale"))
    infos = all_sonames() if reports else {}
    for p in reports:
        now = stale_now(p.stem, infos)
        if now and (now[1] or now[2]):
            out.append((p.stem, *now))
    return out


def _stale_table(packages) -> None:
    rows = [(name, f"{report['from']} -> {report['to']}", str(len(remove)), str(len(held)))
            for name, report, remove, held in packages]
    head = ("NAME", "UPGRADE", "TO REMOVE", "LEFT ALONE")
    print_table(head, rows)


def _stale_summary() -> int:
    """stale: the packages with a report, and how many files each has to remove."""
    packages = _stale_now_all()
    if not packages:
        print("no stale files: no upgrade left files of the version before behind")
        return 1
    _stale_table(packages)
    print("\n'sol-pkg stale PKG' lists a package's files, with --remove it removes those to remove; "
          "'sol-pkg stale --remove' removes every package's.")
    return 0


def _confirm(question: str, yes: bool) -> bool | None:
    """yes, or the answer to question; None without a terminal to ask on."""
    if yes:
        return True
    return ask(question) if sys.stdin.isatty() else None


def _after_removal(name: str, report: dict, remove: list[str], held: dict[str, str], removed: list[str],
                   ok: bool) -> None:
    """name's report once removed of remove (its files to remove) are gone."""
    if not held and ok and set(removed) >= set(remove):
        write_stale(name, None)
    elif removed:
        write_stale(name, {**report, "files": [f for f in remove if f not in set(removed)], "held": held})


def _remove_all_stale(yes: bool) -> int:
    """stale --remove: every package's files to remove, after asking. Each package's
    are checked again when it comes up (one removed before may have changed them),
    and only those shown are removed: a removal can make others removable (the
    old libpython once newt's module for it is gone), which a run after this one
    takes."""
    packages = [p for p in _stale_now_all() if p[2]]
    if not packages:
        print("no stale files to remove")
        return 0
    _stale_table(packages)
    total = sum(len(remove) for _, _, remove, _ in packages)
    answer = _confirm(f"\nRemove {plural(total, 'file')} of {plural(len(packages), 'package')}?", yes)
    if answer is None:
        print("error: this asks before it removes anything; without a terminal, add --yes", file=sys.stderr)
        return 2
    if not answer:
        print("Nothing was removed.")
        return 1
    status = 0
    for name, _, shown, _ in packages:
        now = stale_now(name)
        if now is None:
            continue
        report, remove, held = now
        removed, removed_dirs, ok = _remove_stale(name, [f for f in remove if f in set(shown)], old_versions(report),
                                                  quiet=True)
        print(f"{name}: {plural(len(removed), 'file')} and {plural(len(removed_dirs), 'directory')} removed")
        status = status or (0 if ok else 1)
        _after_removal(name, report, remove, held, removed, ok)
    more = [p for p in _stale_now_all() if p[2]]
    if more:
        print(f"\nnote: {plural(sum(len(p[2]) for p in more), 'file')} of {', '.join(p[0] for p in more)} "
              "can go now that these are removed; 'sol-pkg stale' shows them, 'sol-pkg stale --remove' "
              "removes them")
    return status


def old_versions(report: dict) -> list[str]:
    """The versions whose files a stale report has."""
    return list(dict.fromkeys([report["from"], *(g["from"] for g in report.get("earlier", []))]))


def _remove_stale(name: str, remove: list[str], versions: list[str] = (),
                  quiet: bool = False) -> tuple[list[str], list[str], bool]:
    """Remove name's stale files, then the directories they leave empty that it
    created, or that are named after one of versions (those before) or are in one, or
    in an older interpreter's (outgrown_files: the last package's module takes
    /usr/lib/python3.14 with it):
    /usr/lib/python3.14 and what is in it, which lfs_db's Python doesn't record as
    created (chapter 7's temporary Python made it), nor a record from before
    directories were recorded. Then update its file list, directories, sonames and
    record. Returns (the files removed, the directories removed, whether all went
    well). quiet: without a line for each file and directory."""
    import elf
    dirs, modified = read_dirs(name), read_modified(name)
    own_dirs = set(dirs or [])
    outgrown = outgrown_files(name, read_list(list_path(name))) & set(remove)
    removed, removed_dirs, ok = [], [], True
    for f in remove:
        try:
            os.unlink(f)
        except OSError as e:
            print(f"error: can't remove {f}: {e.strerror}", file=sys.stderr)
            ok = False
            continue
        removed.append(f)
        if not quiet:
            print(f"removed {f}")
    versioned = {d for v in versions for d in versioned_dirs(removed, v)}
    for f in outgrown.intersection(removed):
        d = os.path.dirname(f)
        while d not in ("/", ""):
            if (m := VERSION_NAMED_RE.fullmatch(os.path.basename(d))) and m[1].lower() == "python":
                versioned.add(d)
            d = os.path.dirname(d)

    def removable(d: str) -> bool:
        return d in own_dirs or any(d == v or d.startswith(v + "/") for v in versioned)

    for d in sorted({os.path.dirname(f) for f in removed}, key=lambda d: -d.count("/")):
        while removable(d) and d not in removed_dirs:
            try:
                os.rmdir(d)  # only when empty
            except OSError:
                break
            removed_dirs.append(d)
            if not quiet:
                print(f"removed {d}/")
            d = os.path.dirname(d)
    if not removed:
        return removed, removed_dirs, ok
    gone = set(removed)
    files = [f for f in read_list(list_path(name)) if f not in gone]
    write_list(name, files)
    if dirs is not None:
        dirs = [d for d in dirs if d not in removed_dirs]
        write_dirs(name, dirs)
    if modified is not None:
        modified -= gone
        write_modified(name, sorted(modified))
    old_libs = set((read_sonames(name) or {}).get("provides", {}))
    write_sonames(name, package_sonames(name, files, modified))
    with updating() as db:
        rec = (db["installed_packages"].get(name) or {}).get("installed")
        if rec:
            rec["file_count"] = len(files)
            if modified is not None:
                rec["modified_count"] = len(modified)
            if dirs is not None:
                rec["dir_count"] = len(dirs)
    if gone & old_libs and os.geteuid() == 0 and os.path.exists("/usr/sbin/ldconfig"):
        import subprocess
        subprocess.run(["/usr/sbin/ldconfig"], check=False)  # the cache still names the removed libraries
    return removed, removed_dirs, ok


def other_system() -> str | None:
    """Where the install records in use are, when they aren't (or may not be) this
    system's: /mnt/lfs/var/lib/sol-pkg, or a copy that SOL_PKG_STATE names. The paths
    in them are those of the system they are from."""
    s = settings.get()
    here = (settings.DEFAULTS["state_dir"], str(settings.OLD_STATE_DIR))
    state = os.path.abspath(s.state_dir)
    if state in here:
        return None
    if state.endswith(here) or s.origin.get("state_dir") in ("SOL_PKG_STATE", "LFS_INSTALLER_STATE"):
        return state
    return None


def cmd_stale(args: list[str]) -> int:
    """stale [PKG...] [--remove] [--yes]"""
    remove_them = "--remove" in args
    yes = "--yes" in args
    names = [a for a in args if a not in ("--remove", "--yes")]
    if yes and not remove_them:
        print("error: --yes goes with --remove", file=sys.stderr)
        return 2
    if other := other_system():
        if remove_them:
            print(f"error: the install records in {other} are not this system's, and --remove would remove this "
                  "system's files. Run it on the system they are from, or in a chroot there", file=sys.stderr)
            return 2
        print(f"warning: the install records in {other} are not this system's, but the files are looked up on "
              "this one, so what is listed can be wrong. Run it on the system they are from, or in a chroot there",
              file=sys.stderr)
    if not names:
        return _remove_all_stale(yes) if remove_them else _stale_summary()
    status = 0
    for i, name in enumerate(names):
        if i:
            print()
        now = stale_now(name)
        if now is None or not (now[1] or now[2]):
            print(f"{name}: no stale files")
            continue
        report, remove, held = now
        print(f"{name}: {report['from']} -> {report['to']} (installed {report['date'].replace('T', ' ')})")
        if remove and not remove_them:
            print(f"  to remove: created by {report['from']}, not installed again by {report['to']}")
            for f in remove:
                print(f"    {f}")
        if held:
            print("  left alone:")
            for f, why in sorted(held.items()):
                print(f"    {f}  ({why})")
        if remove_them:
            removed, removed_dirs, ok = _remove_stale(name, remove, old_versions(report))
            print(f"{name}: {plural(len(removed), 'file')} and {plural(len(removed_dirs), 'directory')} removed")
            status = status or (0 if ok else 1)
            _after_removal(name, report, remove, held, removed, ok)
        elif remove:
            print(f"  'sol-pkg stale {name} --remove' removes the {plural(len(remove), 'file')} to remove")
    return status


# the commands, and whether each needs an argument
COMMANDS = {"add": (cmd_add, True), "forget": (cmd_forget, True), "unmark": (cmd_unmark, True),
            "owner": (cmd_owner, True), "list": (cmd_list, False), "info": (cmd_info, True),
            "available": (cmd_available, False), "files": (cmd_files, True), "stale": (cmd_stale, False)}


def main(argv: list[str]) -> int:
    command, needs_argument = COMMANDS.get(argv[0] if argv else "", (None, False))
    if command is None or (needs_argument and len(argv) < 2):
        print(__doc__)
        return 2
    return command(argv[1:])


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="surrogateescape")  # a file name that isn't UTF-8
    sys.exit(main(sys.argv[1:]))
