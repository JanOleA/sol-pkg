#!/usr/bin/env python3
"""The installed-packages database (/var/lib/lfs-installer/installed.json) and file lists.

Each entry in "installed_packages" is the package's "meta" block from install_db
plus, for packages installed through this tool, an "installed" record:

    "installed": {
        "date": "2026-11-13T14:02:11",
        "optional": false, "skip_tests": false, "may_failed": [],
        "files": "/var/lib/lfs-installer/files/zsh.list", "file_count": 1234
    }

The file list holds every non-directory path (files and symlinks) whose ctime
changed while the package was being installed. It also includes files the
package modified rather than created (e.g. /etc/shells for zsh).

Usage:
    installed_db.py add PKG[=VERSION]...
                                       record packages as installed (no file list),
                                       e.g. ones built by hand from the book. A
                                       package in install_db takes its meta from
                                       there; any other needs =VERSION.
    installed_db.py owner PATH...      which package lists contain PATH
"""
import json
import os
import sys
from datetime import datetime
from pathlib import Path

from validate_db import DB_ROOT, INDEX_PATH, INSTALLED_PATH, STATE_DIR, load_json

FILES_DIR = STATE_DIR / "files"

# Not scanned for installed files: pseudo filesystems, scratch and log areas,
# home directories, the build area and this tool's own directory.
SCAN_EXCLUDE = {
    "/proc", "/sys", "/dev", "/run", "/tmp", "/var/tmp", "/var/log", "/var/cache",
    "/home", "/root", "/mnt", "/media", "/lost+found",
}
# Shared indexes rebuilt by many packages, and state files that change on their
# own; they belong to no single package.
SHARED_FILES = {"/etc/ld.so.cache", "/usr/share/info/dir", "/var/lib/systemd/timesync/clock"}

SUMMARY_NAME_WIDTH = 30


# ---------------------------------------------------------------- database

def load_db() -> dict:
    if not INSTALLED_PATH.exists():
        raise FileNotFoundError(f"{INSTALLED_PATH} does not exist")
    return load_json(INSTALLED_PATH)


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
    """Atomically replace path, keeping its owner and mode (the runner runs as root)."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text)
    if path.exists():
        st = path.stat()
        os.chmod(tmp, st.st_mode & 0o7777)
        if os.geteuid() == 0:
            os.chown(tmp, st.st_uid, st.st_gid)
    os.replace(tmp, path)


def save_db(db: dict) -> None:
    rebuild_summary(db)
    _write_keeping_owner(INSTALLED_PATH, json.dumps(db, indent=4) + "\n")


def record_install(name: str, meta: dict, installed: dict | None) -> dict:
    """Add or replace name's entry. An existing entry keeps its position in the list."""
    db = load_db()
    entry = dict(meta)
    if installed is not None:
        entry["installed"] = installed
    db["installed_packages"][name] = entry
    save_db(db)
    return db


# ---------------------------------------------------------------- file lists

def scan_changed_since(since_ns: int, extra_exclude: set[str] = frozenset(), top: str = "/") -> list[str]:
    """Every non-directory path under / whose ctime is >= since_ns.

    ctime rather than mtime: tar -x, cp -p and install -p keep old mtimes, but
    nothing can set a ctime back, and creating or rewriting a file updates it.
    """
    exclude = SCAN_EXCLUDE | extra_exclude
    found = []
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
                        if e.path not in exclude:
                            stack.append(e.path)
                        continue
                    st = e.stat(follow_symlinks=False)
                except OSError:
                    continue
                if st.st_ctime_ns >= since_ns and e.path not in SHARED_FILES:
                    found.append(e.path)
    return sorted(found)


def list_path(name: str) -> Path:
    return FILES_DIR / f"{name}.list"


def read_list(path: Path) -> list[str]:
    return [l for l in path.read_text().splitlines() if l]


def write_list(name: str, files: list[str]) -> Path:
    FILES_DIR.mkdir(parents=True, exist_ok=True)
    path = list_path(name)
    _write_keeping_owner(path, "".join(f + "\n" for f in files))
    return path


def other_owners(name: str, files: list[str]) -> dict[str, list[str]]:
    """{other package: [files of ours it also lists]}."""
    ours = set(files)
    result = {}
    if FILES_DIR.is_dir():
        for p in sorted(FILES_DIR.glob("*.list")):
            if p.stem != name:
                shared = sorted(ours.intersection(read_list(p)))
                if shared:
                    result[p.stem] = shared
    return result


# ---------------------------------------------------------------- CLI

def cmd_add(args: list[str]) -> int:
    """add PKG[=VERSION]...: all are checked first, then all are recorded."""
    if not INSTALLED_PATH.exists():
        print(f"error: {INSTALLED_PATH} does not exist", file=sys.stderr)
        return 1
    index = load_json(INDEX_PATH)
    metas = {}
    for arg in args:
        name, _, version = arg.partition("=")
        if not name:
            print(f"error: '{arg}': no package name", file=sys.stderr)
            return 1
        if name in index:
            meta = dict(load_json(DB_ROOT / index[name])["meta"])
            if version and version != meta["version"]:
                print(f"note: {name}: recording version {version}; install_db has {meta['version']}")
                meta["version"] = version
        elif version:
            meta = {"version": version,
                    "dependencies": {"required": [], "recommended": [], "optional": []}}
        else:
            print(f"error: '{name}' is not in install_db; give its version: {name}=VERSION",
                  file=sys.stderr)
            return 1
        metas[name] = meta

    db = load_db()
    date = datetime.now().isoformat(timespec="seconds")
    for name, meta in metas.items():
        old = db["installed_packages"].get(name)
        installed = {"date": date, "files": None}
        # A file list from an earlier install by the runner still describes files on disk.
        old_files = (old or {}).get("installed", {}).get("files")
        if old_files:
            installed["files"] = old_files
            installed["file_count"] = old["installed"].get("file_count")
        db["installed_packages"][name] = {**meta, "installed": installed}
        detail = "kept the file list from the earlier install" if old_files else "no file list"
        print(f"{'Updated' if old else 'Added'} {name}-{meta['version']} ({detail})")
    save_db(db)
    return 0


def cmd_owner(paths: list[str]) -> int:
    lists = {p.stem: set(read_list(p)) for p in sorted(FILES_DIR.glob("*.list"))} if FILES_DIR.is_dir() else {}
    status = 0
    for raw in paths:
        path = os.path.abspath(raw)
        owners = [n for n, files in lists.items() if path in files]
        if owners:
            print(f"{path}: {', '.join(owners)}")
        else:
            print(f"{path}: not in any file list")
            status = 1
    return status


def main(argv: list[str]) -> int:
    if len(argv) >= 2 and argv[0] == "add":
        return cmd_add(argv[1:])
    if len(argv) >= 2 and argv[0] == "owner":
        return cmd_owner(argv[1:])
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
