#!/usr/bin/env python3
"""Rebuild every installed package marked for a rebuild (`sol-pkg list
--needs-rebuild`), database by database: lfs_db's first, since the others' packages
are built with its tools (after Python, lfs_db's meson and setuptools before
install_db's modules).

Usage:
    rebuild.py [--dry-run [--installed FILE]] [INSTALL OPTIONS]

Each database's marked packages go to one `sol-pkg --db DB install --with-deps
PKG...`, which plans them with what they need (marked dependencies are rebuilt
first) and asks before it starts, unless --yes. A database's run that fails stops
the rest. The marks are read again before each database: a rebuild in one can mark
packages in the next.

    --dry-run          only show each database's plan (`sol-pkg deps`); of the
                       options, those deps takes go to it
    --installed FILE   with --dry-run: the marks and plans from FILE, a copy of
                       another system's installed.json
    INSTALL OPTIONS    go to each install: --yes, --skip-tests, --no-download,
                       --no-recommended, --with PKG,..., --without PKG,..., ...

A package is rebuilt from the database its install record names; a record from
before records named theirs is in the database that has the package (of those
whose records are in this installed.json). One that is in several of them (dbus,
shadow and systemd are in lfs_db and install_db) is in the one with its version,
else it is left out with a note, as is one no database has: `sol-pkg --db DB
install PKG` rebuilds it, `sol-pkg unmark PKG` drops the mark.
"""
import os
import subprocess
import sys
from pathlib import Path

import settings
from packages import load_index, load_json
from settings import how_to_run

LIB = Path(__file__).resolve().parent
FIRST = ("lfs_db",)  # built before the others: they are built with its tools
# the options deps takes too (--dry-run): flags, and those followed by a value
DEPS_FLAGS = ("--no-recommended", "--rebuilds", "--no-config", "--optional", "--skip-tests")
DEPS_VALUES = ("--with", "--without", "--opt", "--installed")


def databases() -> list[str]:
    """The databases whose install records are in this installed.json (the same
    state directory: not lfs_tools_db, kept with the LFS sources), lfs_db first."""
    here = settings.get()
    names = []
    for d in sorted(here.db_dir.iterdir()) if here.db_dir.is_dir() else []:
        if not d.is_dir() or d.name.startswith("."):
            continue
        try:
            there = settings.load(env={**os.environ, "SOL_PKG_DB": d.name})
        except settings.SettingsError:
            continue
        if there.state_dir == here.state_dir:
            names.append(d.name)
    return sorted(names, key=lambda n: (n not in FIRST, n))


def marked(installed_path: Path, dbs: list[str]) -> tuple[dict[str, list[str]], dict[str, str]]:
    """({database: its marked packages}, {marked package: why it has no database})."""
    pkgs = load_json(installed_path)["installed_packages"]
    indexes: dict[str, dict[str, str]] = {}

    def index(db: str) -> dict[str, str]:
        if db not in indexes:
            indexes[db] = load_index(settings.db_path(db, settings.get().db_dir))
        return indexes[db]

    def version(db: str, name: str) -> str | None:
        return load_json(settings.db_path(db, settings.get().db_dir) / index(db)[name])["meta"].get("version")

    groups: dict[str, list[str]] = {}
    unplaced: dict[str, str] = {}
    for name, entry in sorted(pkgs.items()):
        if not entry.get("needs_rebuild"):
            continue
        db = (entry.get("installed") or {}).get("db")
        if db in dbs:
            have = [db] if name in index(db) else []
        else:
            have = [d for d in dbs if name in index(d)]
            if len(have) > 1:
                have = [d for d in have if version(d, name) == entry.get("version")] or have
        if len(have) == 1:
            groups.setdefault(have[0], []).append(name)
        elif have:
            unplaced[name] = (f"its record doesn't name its database, and {' and '.join(have)} "
                              f"have it: sol-pkg --db DB install {name}")
        else:
            unplaced[name] = f"{db or ' or '.join(dbs)} doesn't have it"
    return groups, unplaced


def deps_args(args: list[str]) -> list[str]:
    """Those of args (install's options) that deps takes too, with their values."""
    out = []
    it = iter(args)
    for a in it:
        if a in DEPS_FLAGS:
            out.append(a)
        elif a in DEPS_VALUES:
            out += [a, next(it, "")]
    return out


def run(db: str, names: list[str], args: list[str], dry_run: bool) -> int:
    cmd = (["deps", *names, *deps_args(args)] if dry_run else ["install", "--with-deps", *names, *args])
    print(f"\n=== {db}: {', '.join(names)}\n", flush=True)
    return subprocess.run([sys.executable, str(LIB / "sol-pkg"), "--db", db, *cmd]).returncode


def main(argv: list[str]) -> int:
    if argv[:1] in (["-h"], ["--help"]):
        print(__doc__)
        return 0
    dry_run = "--dry-run" in argv
    args = [a for a in argv if a != "--dry-run"]
    installed_path = settings.get().installed_path
    if "--installed" in args:
        i = args.index("--installed")
        if not dry_run or i + 1 >= len(args):
            print("error: --installed FILE goes with --dry-run", file=sys.stderr)
            return 2
        installed_path = Path(args[i + 1])
    if not installed_path.is_file():
        print(f"error: {installed_path} does not exist", file=sys.stderr)
        return 1
    dbs = databases()
    done: list[str] = []
    while True:
        groups, unplaced = marked(installed_path, dbs)
        todo = [db for db in dbs if groups.get(db) and db not in done]
        if not todo:
            break
        db = todo[0]
        done.append(db)
        status = run(db, groups[db], args, dry_run)
        if status and not dry_run:
            print(f"\nerror: the rebuild in {db} failed; nothing after it was rebuilt", file=sys.stderr)
            return status
    if not done and not unplaced:
        print("nothing needs a rebuild")
        return 0
    if unplaced:
        print("\nnote: not rebuilt, marked for a rebuild but in no database here:" if done else
              "nothing to rebuild here; marked for a rebuild but in no database here:")
        for name, why in unplaced.items():
            print(f"  {name}: {why}")
        print(f"'{how_to_run('sol-pkg unmark PKG', 'installed_db.py unmark PKG')}' drops a mark you don't need")
    if done and not dry_run:
        left = [n for db in dbs for n in groups.get(db, [])]
        if left:
            print(f"\nnote: still marked for a rebuild: {', '.join(left)}; "
                  f"'{how_to_run('sol-pkg rebuild', 'rebuild.py')}' again rebuilds them")
    return 1 if unplaced and not done else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
