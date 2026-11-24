#!/usr/bin/env python3
"""The package index: package name -> its file under install_db/.

There is no index file: the tools build the index from the files on disk each
time they need one (it takes a few milliseconds), so it can't go stale after
an edit or a `git pull`.

Every *.json file in a subdirectory of install_db/ is a package; its key in the
index is the file name without .json (e.g. security/linux-pam.json -> "linux-pam").
Top-level files in install_db/ (groups.json, item_example.json) are
not packages and are ignored, as is everything inside a package's files
directory (security/linux-pam/ next to security/linux-pam.json).

Usage:
    generate_index.py           list every package and its file; exit 2 if two
                                packages have the same name
"""
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
# Which package database: install_db (BLFS and the rest, on top of a finished LFS),
# or another directory next to it, e.g. lfs_db (LFS chapter 8, built in the
# chroot). SOL_PKG_DB=lfs_db, or `sol-pkg --db lfs_db ...`, picks it.
DB_NAME = os.environ.get("SOL_PKG_DB") or "install_db"
DB_ROOT = Path(DB_NAME) if os.path.isabs(DB_NAME) else ROOT / DB_NAME
# <database>/settings.json: what differs for that database, e.g. for lfs_db
# {"book": "lfs", "sources_dir": "/sources", "build_user": "root", "config": "lfs.toml"}
SETTINGS_KEYS = {"description": str, "book": str, "sources_dir": str, "build_user": str, "config": str,
                 "parallel_make": bool}


def db_settings(db_root: Path = DB_ROOT) -> dict:
    path = db_root / "settings.json"
    return json.loads(path.read_text()) if path.is_file() else {}


DB_SETTINGS = db_settings()

# sol-pkg sets this when it starts one of the scripts, so messages can suggest
# sol-pkg commands instead of the script names.
VIA_SOL_PKG = os.environ.get("SOL_PKG") == "1"


def how_to_run(sol_pkg: str, direct: str) -> str:
    """The command to suggest in a message: the sol-pkg form when run through sol-pkg."""
    return sol_pkg if VIA_SOL_PKG else direct


def package_files_dir(package_json: Path) -> Path:
    """security/linux-pam.json -> security/linux-pam/ (the package's config files)."""
    return package_json.with_suffix("")


def in_package_files_dir(path: Path, db_root: Path) -> bool:
    """True if path is inside some package's files directory (a dir with a sibling <dir>.json)."""
    for parent in path.parents:
        if parent == db_root:
            return False
        if parent.with_suffix(".json").is_file():
            return True
    return False


def build_index(db_root: Path = DB_ROOT) -> tuple[dict[str, str], list[str]]:
    """Return (index, errors). Index maps package name -> path relative to db_root."""
    index: dict[str, str] = {}
    errors: list[str] = []
    for path in sorted(db_root.rglob("*.json")):
        rel = path.relative_to(db_root)
        if len(rel.parts) < 2:  # top-level metadata file, not a package
            continue
        if in_package_files_dir(path, db_root):  # a config file that happens to be JSON
            continue
        name = path.stem
        if name in index:
            errors.append(f"duplicate package name '{name}': {index[name]} and {rel.as_posix()}")
            continue
        index[name] = rel.as_posix()
    return dict(sorted(index.items(), key=lambda kv: kv[0].lower())), errors


def render(index: dict[str, str]) -> str:
    return json.dumps(index, indent=4) + "\n"


def load_index(db_root: Path = DB_ROOT) -> dict[str, str]:
    """The index, built from the files on disk, so it is never out of date.
    Two packages with the same name stop the calling tool with an error."""
    index, errors = build_index(db_root)
    if errors:
        sys.exit("error: " + "\n       ".join(errors) + "\nRename one of them; package names must be unique.")
    return index


def main() -> int:
    index, errors = build_index()
    for e in errors:
        print(f"error: {e}", file=sys.stderr)
    width = max((len(n) for n in index), default=0)
    for name, path in index.items():
        print(f"{name:<{width}}  {path}")
    print(f"{len(index)} packages", file=sys.stderr)
    return 2 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
