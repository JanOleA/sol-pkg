#!/usr/bin/env python3
"""Generate install_db/index.json from the package files under install_db/.

Every *.json file in a subdirectory of install_db/ is a package; its key in the
index is the file name without .json (e.g. security/linux-pam.json -> "linux-pam").
Top-level files in install_db/ (index.json, groups.json, item_example.json) are
not packages and are ignored, as is everything inside a package's files
directory (security/linux-pam/ next to security/linux-pam.json).

Usage:
    generate_index.py           write install_db/index.json
    generate_index.py --check   exit 1 if index.json is out of date (writes nothing)
"""
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DB_ROOT = ROOT / "install_db"
INDEX_PATH = DB_ROOT / "index.json"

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


def main() -> int:
    check = "--check" in sys.argv[1:]
    index, errors = build_index()
    if errors:
        for e in errors:
            print(f"error: {e}", file=sys.stderr)
        return 2

    new_text = render(index)
    old_text = INDEX_PATH.read_text() if INDEX_PATH.exists() else ""

    if check:
        if old_text == new_text:
            print(f"index.json is up to date ({len(index)} packages)")
            return 0
        old = json.loads(old_text) if old_text else {}
        for name in sorted(set(index) - set(old)):
            print(f"+ {name}: {index[name]}")
        for name in sorted(set(old) - set(index)):
            print(f"- {name}: {old[name]}")
        for name in sorted(set(old) & set(index)):
            if old[name] != index[name]:
                print(f"~ {name}: {old[name]} -> {index[name]}")
        print(f"index.json is out of date; run {how_to_run('sol-pkg index', 'generate_index.py')}")
        return 1

    if old_text != new_text:
        INDEX_PATH.write_text(new_text)
        print(f"Wrote {INDEX_PATH.relative_to(ROOT)} ({len(index)} packages)")
    else:
        print(f"index.json already up to date ({len(index)} packages)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
