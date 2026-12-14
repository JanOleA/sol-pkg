#!/usr/bin/env python3
"""promote: move finished drafts from drafts/ into the package database.

Usage: promote.py NAME... [--force] [--dry-run]
       promote.py --all [--force] [--dry-run]

A draft drafts/<category>/<name>.json goes to <database>/<category>/<name>.json,
with its config files (drafts/<category>/<name>/) next to it. With
`sol-pkg --db lfs_db`, the drafts in drafts/lfs_db/ go to lfs_db.

  NAME...     the drafts to move: a package name or the draft's path
  --all       every draft that is finished (has no _review key) and isn't in
              the database yet (with --force: also those that are); the
              others are listed as left
  --force     replace a package the database already has. It stays where it
              is, even if the draft's category differs; its config files are
              replaced by the draft's, and any others are kept
  --dry-run   only show what would be moved, and what `sol-pkg validate` would
              find then that it doesn't now (exit 1 if that includes errors)

A draft that still has its _review key is not moved: go through the key, then
delete it (see docs/maintaining.md, "Finishing a draft"). Empty category
directories left in drafts/ are removed. Run `sol-pkg validate` afterwards.
"""
import argparse
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lib"))
from packages import build_index  # noqa: E402
import settings  # noqa: E402
from settings import how_to_run  # noqa: E402
import validate_db  # noqa: E402

DEV_DIR = Path(__file__).resolve().parent


def drafts_dir() -> Path:
    """As blfs_import.py writes them: install_db's in drafts/, another database's in drafts/<its name>/."""
    name = settings.get().db_name
    return DEV_DIR / "drafts" if name == "install_db" else DEV_DIR / "drafts" / Path(name).name


class Problem(Exception):
    pass


def drafts(drafts_dir: Path) -> dict[str, Path]:
    """name -> draft file, for every draft of this database."""
    return {p.stem: p for p in sorted(drafts_dir.glob("*/*.json"))}


def find(arg: str, drafts_dir: Path) -> Path:
    """The draft file NAME or PATH names."""
    path = Path(arg)
    if path.suffix == ".json" and path.is_file():
        path = path.resolve()
        if path.parent.parent != drafts_dir.resolve():
            raise Problem(f"{arg}: not a draft in {drafts_dir}/<category>/")
        return path
    found = drafts(drafts_dir).get(arg)
    if found is None:
        raise Problem(f"{arg}: no draft {drafts_dir}/*/{arg}.json")
    return found


def plan(draft: Path, db_root: Path, index: dict[str, str], force: bool) -> tuple[Path, list[str]]:
    """Where the draft goes, and notes about it; Problem if it can't go."""
    name, category = draft.stem, draft.parent.name
    try:
        data = json.loads(draft.read_text())
    except (OSError, ValueError) as e:
        raise Problem(f"{name}: can't read the draft: {e}")
    if not isinstance(data, dict):
        raise Problem(f"{name}: the draft is not a JSON object")
    if "_review" in data:
        raise Problem(f"{name}: still has _review ({len(data['_review'])} to go through); "
                      "go through it and delete the key first")
    notes = []
    if name in index:
        existing = db_root / index[name]
        if not force:
            raise Problem(f"{name}: already in the database as {index[name]} (--force replaces it)")
        notes.append(f"replaces {index[name]}")
        if existing.parent.name != category:
            notes.append(f"stays in {existing.parent.name}/ (the draft is in {category}/)")
        return existing, notes
    return db_root / category / f"{name}.json", notes


def move(draft: Path, target: Path) -> list[str]:
    """Move the draft and its config directory; returns what was moved."""
    moved = [f"{draft} -> {target}"]
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(draft, target)
    config, target_config = draft.with_suffix(""), target.with_suffix("")
    if config.is_dir():
        for f in sorted(p for p in config.rglob("*") if not p.is_dir()):
            dest = target_config / f.relative_to(config)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(f, dest)
        shutil.rmtree(config)
        moved.append(f"{config}/ -> {target_config}/")
    return moved


def validation_changes(db_root: Path, moves: dict[str, Path]) -> tuple[list[str], list[str], int]:
    """What validating the database finds with the drafts moved (moves: name ->
    draft file) that it doesn't find now: (new errors, new warnings, the number of
    warnings that go away, such as an optional dependency that is then packaged)."""
    before_errors, before_warnings = validate_db.check_database(db_root)
    after_errors, after_warnings = validate_db.check_database(db_root, extra=moves)
    gone = len(set(before_warnings) - set(after_warnings))
    return ([e for e in after_errors if e not in set(before_errors)],
            [w for w in after_warnings if w not in set(before_warnings)], gone)


def remove_empty_dirs(drafts_dir: Path) -> None:
    for d in sorted(drafts_dir.glob("*/"), reverse=True):
        if d.is_dir() and not any(d.iterdir()):
            d.rmdir()


def promote(names: list[str], drafts_dir: Path, db_root: Path, force: bool = False,
            dry_run: bool = False, all_ready: bool = False) -> int:
    index, errors = build_index(db_root)
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    problems = []
    if all_ready:
        files = list(drafts(drafts_dir).values())
    else:
        files = []
        for arg in names:
            try:
                files.append(find(arg, drafts_dir))
            except Problem as e:
                problems.append(str(e))
    todo, left = [], []
    for draft in files:
        try:
            target, notes = plan(draft, db_root, index, force)
        except Problem as e:
            (left if all_ready else problems).append(str(e))
            continue
        todo.append((draft, target, notes))
    for draft, target, notes in todo:
        rel = target.relative_to(db_root.parent)
        extra = f" ({'; '.join(notes)})" if notes else ""
        if dry_run:
            config = " with its config files" if draft.with_suffix("").is_dir() else ""
            print(f"would move {draft.stem}{config} -> {rel}{extra}")
        else:
            move(draft, target)
            print(f"moved {draft.stem} -> {rel}{extra}")
    invalid = False
    if dry_run and todo:
        errors, warnings, gone = validation_changes(db_root, {d.stem: d for d, _, _ in todo})
        invalid = bool(errors)
        fixed = f"; {gone} {'warning goes' if gone == 1 else 'warnings go'} away" if gone else ""
        if errors or warnings:
            print(f"validation would then find {len(errors)} new {'error' if len(errors) == 1 else 'errors'}"
                  f" and {len(warnings)} new {'warning' if len(warnings) == 1 else 'warnings'}{fixed}:")
            for e in errors:
                print(f"  error: {e}")
            for w in warnings:
                print(f"  warning: {w}")
        else:
            print(f"validation would find nothing new{fixed}")
    if not dry_run:
        remove_empty_dirs(drafts_dir)
    for p in left:
        print(f"left: {p}")
    for p in problems:
        print(f"not moved: {p}", file=sys.stderr)
    if todo and not dry_run:
        print(f"now run: {how_to_run('sol-pkg validate', 'lib/validate_db.py')}")
    if not todo and not problems:
        print("no finished drafts to move" if left else "no drafts to move")
    return 1 if problems or invalid else 0


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="promote", usage=__doc__.split("\n\n")[1].removeprefix("Usage: "),
                                 description="Move finished drafts into the package database.")
    ap.add_argument("names", nargs="*")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    if bool(args.names) == args.all:
        ap.error("name the drafts, or give --all")
    return promote(args.names, drafts_dir(), settings.get().db_root, args.force, args.dry_run, args.all)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
