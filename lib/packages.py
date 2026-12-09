"""Reading the package database: package files, the index (package name -> its
file), and the names in installed.json. Nothing here checks a package; that's
validate_db.py.

There is no index file: the index is built from the files on disk each time
it's needed (a few milliseconds), so it can't go stale after an edit or a
`git pull`. Every *.json file in a subdirectory of the database is a package,
named after the file (security/linux-pam.json -> "linux-pam"). Top-level files
(groups.json, item_example.json, settings.json) are not packages, and neither
is anything in a package's files directory (security/linux-pam/).
"""
import json
import posixpath
import re
import sys
from pathlib import Path
from urllib.parse import unquote, urlsplit

import settings
from steps import PLACEHOLDER_NAME_RE

# Package names are file names in install_db/, so no spaces or slashes
PACKAGE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]*$")

VERSION_FIELDS = ("installed_programs", "installed_libraries", "installed_directories")

# Documentation tools: a build that didn't find one only lacks documentation
# (API references, man pages), which the packages' docs/man options decide. Plans
# don't place one early for a package that can use it (deps.py), and logcheck
# leaves them out of its report unless --docs.
DOC_TOOLS = frozenset({"gi-docgen", "doxygen", "xmlto", "gtk-doc", "sphinx", "docutils", "scdoc", "hotdoc",
                       "asciidoc", "texlive"})


class JSONLoadError(Exception):
    pass


# a word after the numbers that marks a version before the release (1.0rc1 < 1.0);
# any other word marks one after it (openssh's 10.2p1 > 10.2)
PRE_RELEASE = {"alpha", "beta", "rc", "pre", "dev", "a", "b"}


def compare_versions(a: str, b: str) -> int:
    """-1, 0 or 1 as version a is older than, the same as, or newer than b: their
    numbers compared as numbers, part by part (6.10.1 > 6.9.2). Good enough to tell
    a downgrade, not a full version scheme."""
    def parts(v: str) -> list:
        return [int(x) if x.isdigit() else x.lower() for x in re.findall(r"\d+|[A-Za-z]+", v)]
    pa, pb = parts(a), parts(b)
    for x, y in zip(pa, pb):
        if x == y:
            continue
        if isinstance(x, int) and isinstance(y, int):
            return -1 if x < y else 1
        if isinstance(x, int) != isinstance(y, int):  # a number beats a word: 1.0.1 > 1.0rc1
            if isinstance(x, int):
                return -1 if y not in PRE_RELEASE else 1
            return 1 if x not in PRE_RELEASE else -1
        return -1 if x < y else 1
    if len(pa) == len(pb):
        return 0
    longer, sign = (pa, 1) if len(pa) > len(pb) else (pb, -1)
    extra = longer[min(len(pa), len(pb))]
    newer = not (isinstance(extra, str) and extra in PRE_RELEASE)  # 1.0rc1 < 1.0 < 1.0.1, 1.0p1
    return sign if newer else -sign


def load_json(path: Path):
    try:
        return json.loads(path.read_text())
    except json.JSONDecodeError as e:
        raise JSONLoadError(f"JSON parse error in {path}: {e}")


def one_of_groups(deps) -> list[list[str]]:
    """meta.dependencies.one_of: groups of alternatives, any one of which will do
    ("GTK-3 or GTK-4"). Each group's names are also in one of the kind lists."""
    groups = deps.get("one_of") if isinstance(deps, dict) else None
    if not isinstance(groups, list):
        return []
    return [[d for d in g if isinstance(d, str)] for g in groups if isinstance(g, list)]


def group_of(deps) -> dict[str, list[str]]:
    """dependency -> the one_of group it is in."""
    return {d: g for g in one_of_groups(deps) for d in g}


def download_filename(url: str) -> str:
    """The local file name for a download URL (last path component, without ?query)."""
    return posixpath.basename(unquote(urlsplit(url).path))


def expand_version(data: dict) -> dict:
    """A copy of a package with {version} filled in everywhere outside the steps
    (download URLs, installed_* lists). Steps and notes are filled by the runner
    along with the other placeholders."""
    version = data["meta"]["version"]
    fill = lambda t: PLACEHOLDER_NAME_RE.sub(lambda m: version if m.group(1) == "version" else m.group(0), t)
    out = dict(data)
    out["download"] = [dict(item, urls=[fill(u) for u in item["urls"]]) for item in data["download"]]
    for k in VERSION_FIELDS:
        if k in data:
            out[k] = [fill(x) for x in data[k]]
    return out


def load_installed_names(errors: list[str], path: Path | None = None) -> set[str]:
    path = path or settings.get().installed_path
    if not path.exists():
        return set()
    try:
        installed = load_json(path)
    except JSONLoadError as e:
        errors.append(f"[installed] {e}")
        return set()
    pkgs = installed.get("installed_packages") if isinstance(installed, dict) else None
    if not isinstance(pkgs, dict):
        errors.append(f"[installed] {path.name}: 'installed_packages' must be an object")
        return set()
    return set(pkgs)


def provides_map(index: dict[str, str], db_root: Path | None = None) -> dict[str, list[str]]:
    """meta.provides, the other way round: package -> the packages that build it
    too (plasma-activities -> [plasma-all], whose loop builds it). Reads every
    package file."""
    db_root = db_root or settings.get().db_root
    out: dict[str, list[str]] = {}
    for name, rel in sorted(index.items()):
        try:
            provides = load_json(db_root / rel).get("meta", {}).get("provides") or []
        except (JSONLoadError, OSError, AttributeError):
            continue
        for p in provides if isinstance(provides, list) else []:
            out.setdefault(p, []).append(name)
    return out


def provided(installed, pmap: dict[str, list[str]]) -> dict[str, str]:
    """The packages that count as installed because an installed package provides
    them: name -> its provider (the first one installed, by name)."""
    return {p: next(n for n in provs if n in installed) for p, provs in pmap.items()
            if p not in installed and any(n in installed for n in provs)}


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


def read_list(path: Path) -> list[str]:
    """The names in a package list (@FILE): whitespace-separated, # starts a comment.
    (lib/sol-pkg reads @FILE arguments the same way, on its own.)"""
    return [w for line in path.read_text().splitlines() for w in line.partition("#")[0].split()]


def build_index(db_root: Path | None = None) -> tuple[dict[str, str], list[str]]:
    """Return (index, errors). Index maps package name -> path relative to db_root
    (default: the database in use)."""
    db_root = db_root or settings.get().db_root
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


def load_index(db_root: Path | None = None) -> dict[str, str]:
    """The index, built from the files on disk, so it is never out of date.
    Two packages with the same name stop the calling tool with an error."""
    index, errors = build_index(db_root)
    if errors:
        sys.exit("error: " + "\n       ".join(errors) + "\nRename one of them; package names must be unique.")
    return index
