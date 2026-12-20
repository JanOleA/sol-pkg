#!/usr/bin/env python3
"""Rebuild every installed package marked for a rebuild (`sol-pkg list
--needs-rebuild`), or upgrade every installed package its database has a newer
version of (and rebuild the marked ones with them), database by database: lfs_db's
first, since the others' packages are built with its tools (after Python, lfs_db's
meson and setuptools before install_db's modules).

Usage:
    rebuild.py [--dry-run [--installed FILE]] [INSTALL OPTIONS]
    rebuild.py upgrade [--dry-run [--installed FILE]] [INSTALL OPTIONS]

Each database's packages go to one `sol-pkg --db DB install --with-deps PKG...`,
which plans them with what they need (marked dependencies are rebuilt first, and
what an upgrade marks is rebuilt right after it when the plan has it) and asks
before it starts, unless --yes. A database's run that fails stops the rest. The
records are read again before each run: an upgrade or rebuild can mark packages
in the next database, or ones in its own that its plan didn't have, which get a
run of their own before the next database's.

    --dry-run          only show each database's plan (`sol-pkg deps`); of the
                       options, those deps takes go to it
    --installed FILE   with --dry-run: the records and plans from FILE, a copy of
                       another system's installed.json
    INSTALL OPTIONS    go to each install: --yes, --skip-tests, --no-download,
                       --no-recommended, --with PKG,..., --without PKG,..., ...

A package is rebuilt or upgraded from the database its install record names; a
record from before records named theirs is in the database that has the package
(of those whose records are in this installed.json). A marked one that is in
several of them (dbus, shadow and systemd are in lfs_db and install_db) is in the
one with its version, else it is left out with a note, as is one no database has:
`sol-pkg --db DB install PKG` rebuilds it, `sol-pkg unmark PKG` drops the mark.
An upgrade leaves out packages recorded by hand (`sol-pkg add`: sol-pkg didn't
build them), and those whose database has an older version than the installed one,
with a note.
"""
import os
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

import settings
from packages import compare_versions, load_index, load_json
from settings import how_to_run

LIB = Path(__file__).resolve().parent
FIRST = ("lfs_db",)  # built before the others: they are built with its tools
# the options deps takes too (--dry-run): flags, and those followed by a value
DEPS_FLAGS = ("--no-recommended", "--rebuilds", "--upgrade", "--no-config", "--optional", "--skip-tests")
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


@dataclass
class Work:
    groups: dict[str, list[str]] = field(default_factory=dict)  # database -> its packages to install
    upgrades: dict[str, tuple[str, str]] = field(default_factory=dict)  # pkg -> (installed, newer)
    marked: set[str] = field(default_factory=set)               # of groups: those marked for a rebuild
    unplaced: dict[str, str] = field(default_factory=dict)      # marked, in no database here -> why
    older: dict[str, tuple[str, str]] = field(default_factory=dict)  # pkg -> (installed, older in its db)
    by_hand: dict[str, tuple[str, str]] = field(default_factory=dict)  # recorded with add -> (it, newer)


def collect(installed_path: Path, dbs: list[str], upgrade: bool) -> Work:
    """What there is to do: the marked packages, and with upgrade the outdated ones."""
    pkgs = load_json(installed_path)["installed_packages"]
    indexes: dict[str, dict[str, str]] = {}

    def index(db: str) -> dict[str, str]:
        if db not in indexes:
            indexes[db] = load_index(settings.db_path(db, settings.get().db_dir))
        return indexes[db]

    def version(db: str, name: str) -> str | None:
        return load_json(settings.db_path(db, settings.get().db_dir) / index(db)[name])["meta"].get("version")

    work = Work()
    for name, entry in sorted(pkgs.items()):
        rec = entry.get("installed") or {}
        marked = bool(entry.get("needs_rebuild"))
        if not marked and not upgrade:
            continue
        db = rec.get("db")
        if db in dbs:
            have = [db] if name in index(db) else []
        else:
            have = [d for d in dbs if name in index(d)]
            if len(have) > 1:
                have = [d for d in have if version(d, name) == entry.get("version")] or have
        if len(have) != 1:
            if marked and have:
                work.unplaced[name] = (f"its record doesn't name its database, and {' and '.join(have)} "
                                       f"have it: sol-pkg --db DB install {name}")
            elif marked:
                work.unplaced[name] = f"{db or ' or '.join(dbs)} doesn't have it"
            continue
        db, have_version = have[0], entry.get("version", "")
        newer = version(db, name) if upgrade else None
        step = compare_versions(newer, have_version) if newer else 0
        if step and "build_seconds" not in rec:  # recorded with add, not built here
            if step > 0:
                work.by_hand[name] = (have_version, newer)
            if not marked:
                continue
        if step < 0:
            work.older[name] = (have_version, newer)
            if not marked:
                continue
        if marked or step > 0:
            work.groups.setdefault(db, []).append(name)
            if marked:
                work.marked.add(name)
            if step > 0 and "build_seconds" in rec:
                work.upgrades[name] = (have_version, newer)
    return work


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


def run(db: str, names: list[str], work: Work, args: list[str], dry_run: bool) -> int:
    cmd = (["deps", *names, *deps_args(args)] if dry_run else ["install", "--with-deps", *names, *args])
    up = [f"{n} {work.upgrades[n][0]} -> {work.upgrades[n][1]}" for n in names if n in work.upgrades]
    again = [n for n in names if n in work.marked and n not in work.upgrades]
    print(f"\n=== {db}: " + "; ".join(part for part in (
        f"upgrade {', '.join(up)}" if up else "", f"rebuild {', '.join(again)}" if again else "") if part)
        + "\n", flush=True)
    return subprocess.run([sys.executable, str(LIB / "sol-pkg"), "--db", db, *cmd]).returncode


def main(argv: list[str]) -> int:
    if argv[:1] in (["-h"], ["--help"]):
        print(__doc__)
        return 0
    upgrade = argv[:1] == ["upgrade"]
    argv = argv[1:] if upgrade else argv
    what = "upgrade" if upgrade else "rebuild"
    dry_run = "--dry-run" in argv
    args = [a for a in argv if a not in ("--dry-run", "--upgrade")] + (["--upgrade"] if upgrade else [])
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
    given: dict[str, set[str]] = {}  # database -> the packages its runs were given
    work = Work()
    while True:
        work = collect(installed_path, dbs, upgrade)
        # a database's packages not given to it yet: all of them first, then those a
        # run marked that its plan didn't rebuild (or that a later database's marked),
        # before the next database's; a dry run changes nothing, so once each
        todo = [(db, [n for n in work.groups.get(db, []) if n not in given.get(db, set())]) for db in dbs]
        todo = [(db, names) for db, names in todo if names and (db not in given or not dry_run)]
        if not todo:
            break
        db, names = todo[0]
        given.setdefault(db, set()).update(names)
        status = run(db, names, work, args, dry_run)
        if status and not dry_run:
            print(f"\nerror: the {what} in {db} failed; nothing after it was done", file=sys.stderr)
            return status
    done = list(given)
    if not done and not work.unplaced:
        print("nothing to upgrade or rebuild" if upgrade else "nothing needs a rebuild")
    if work.unplaced:
        print("\nnote: not rebuilt, marked for a rebuild but in no database here:" if done else
              "\nnothing to rebuild here; marked for a rebuild but in no database here:")
        for name, why in work.unplaced.items():
            print(f"  {name}: {why}")
        print(f"'{how_to_run('sol-pkg unmark PKG', 'installed_db.py unmark PKG')}' drops a mark you don't need")
    if work.older:
        print(f"\nnote: not downgraded, their database has an older version: "
              f"{', '.join(f'{n} {have} ({new})' for n, (have, new) in work.older.items())}")
    if work.by_hand:
        print(f"\nnote: not upgraded, recorded by hand ('sol-pkg add'): "
              f"{', '.join(f'{n} {have} ({new})' for n, (have, new) in work.by_hand.items())}; "
              "'sol-pkg install PKG' builds one")
    if done and not dry_run:
        left = [n for db in dbs for n in work.groups.get(db, [])]
        if left:
            print(f"\nnote: still to {what}: {', '.join(left)}; "
                  f"'{how_to_run(f'sol-pkg {what}', f'rebuild.py {what}' if upgrade else 'rebuild.py')}' "
                  "again does them")
    return 1 if work.unplaced and not done else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
