#!/usr/bin/env python3
"""Validate the package database in install_db/.

Usage:
    validate_db.py [-v|--verbose] [--strict] [--no-optional | --summary] [--installed FILE]

Errors make validation fail. Warnings (e.g. a dependency that has no package
file yet) are printed but only fail validation with --strict.

    --no-optional   leave out the warnings about optional dependencies that
                    have no package file (most packages list many you'll never
                    install); only their number is shown
    --summary       group the warnings by what to do about them: missing
                    required/recommended dependencies (each with the packages
                    that need it), if:/if-not: tags naming unpackaged packages,
                    other warnings, then only a count and the most wanted of
                    the missing optional dependencies
    --installed FILE
                    read installed packages from FILE instead of
                    installed.json in the state directory, e.g. a test copy
"""
import json
import os
import posixpath
import sys
import re
from pathlib import Path
from urllib.parse import unquote, urlsplit

from generate_index import (DB_NAME, DB_ROOT, DB_SETTINGS, SETTINGS_KEYS, build_index, how_to_run,  # noqa: F401
                            load_index, package_files_dir)
from options import NAME_RE as OPTION_NAME_RE, option_tag

ROOT = Path(__file__).resolve().parent
GROUPS_PATH = DB_ROOT / "groups.json"
# What is installed on this system: kept outside the repo, with the system it describes.
# LFS_INSTALLER_STATE points elsewhere, e.g. /mnt/lfs/var/lib/lfs-installer from the host.
STATE_DIR = Path(os.environ.get("LFS_INSTALLER_STATE", "/var/lib/lfs-installer"))
INSTALLED_PATH = STATE_DIR / "installed.json"
EXAMPLE_PATH = DB_ROOT / "item_example.json"

REQUIRED_TOP_KEYS = {
    "download": list,
    "dl_size": (int, float),
    "inst_size": (int, float),
    "meta": dict,
    "installation": list,
}

OPTIONAL_TOP_KEYS = {
    "sbu": (int, float),
    "sbu_tests": (int, float),
    "max_build_jobs": (int, str),
    "notes": list,
    "installed_programs": list,
    "installed_libraries": list,
    "installed_directories": list,
    "options": dict,   # the book's choices for this package; see options.py
    "components": dict,  # a list of tarballs built in one loop (x7lib, frameworks6); see components.py
}

REQUIRED_META_KEYS = {
    "version": str,
    "dependencies": dict,
}

OPTIONAL_META_KEYS = {
    "license": str,
    # installed packages the book says to rebuild once this one is installed,
    # e.g. linux-pam: shadow, systemd; harfbuzz: cairo (which also breaks the
    # cairo <-> harfbuzz cycle: cairo is built first without it)
    "rebuilds": list,
    # of those, the ones --with-deps rebuilds even when they're outside the plan
    # (linux-pam: shadow and systemd, which only use PAM once rebuilt)
    "rebuilds_always": list,
    # the book's remark on a dependency, by name: {"libavif": "runtime, deprecated"}
    # (shown by `sol-pkg choices`)
    "dependency_notes": dict,
    # differences from the book that are on purpose, with the reason; keys as
    # `sol-pkg bookdiff` prints them: "version", "dep:NAME", "switch:NAME", "choice:NAME", "tied:NAME", "one_of:A/B", "component:NAME"
    "book_differences": dict,
}

BOOK_DIFFERENCE_KEY_RE = re.compile(r"^(version|(dep|switch|choice|tied|one_of|component):\S+)$")

REQUIRED_DEPS_KEYS = {
    "required": list,
    "recommended": list,
    "optional": list,
}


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

CHECKSUM_KEYS = ("md5sum", "sha256sum")

# role[tag,tag]: command   (tags optional; DOTALL: a command may span several lines, e.g. a heredoc)
STEP_RE = re.compile(r"^(user|root)(?:\[([^\]]*)\])?:\s*(.*)$", re.IGNORECASE | re.DOTALL)
# optional: only with --optional; test: skipped with --skip-tests; may-fail: failure is
# logged but the install continues; if:PKG / if-not:PKG (not listed here): only when
# PKG is / is not installed; graphical: only in a graphical session; session-bus: run
# under dbus-run-session
KNOWN_TAGS = {"test", "may-fail", "graphical", "session-bus"}
TRAILING_AND_RE = re.compile(r"\s&&\s*$")
# (?<!\$) so shell variables like ${foo} are not mistaken for placeholders
PLACEHOLDER_NAME_RE = re.compile(r"(?<!\$)\{([a-z_][a-z0-9_]*)\}")
ALLOWED_PLACEHOLDERS = {"nproc", "mem_gb", "build_jobs", "version"}
# Fields outside the steps that may use {version} (and nothing else)
# An absolute path, or one under an environment variable the book uses for a
# prefix, e.g. $XORG_PREFIX/share/util-macros or ${QT6DIR}/bin
ABS_DIR_RE = re.compile(r"^(/|\$[A-Za-z_]\w*/|\$\{[A-Za-z_]\w*\}/)")
VERSION_FIELDS = ("installed_programs", "installed_libraries", "installed_directories")
# {config-file:SRC[,DEST[,MODE]]}; must be the whole command. SRC is relative to the
# package's files directory (security/linux-pam/ for security/linux-pam.json)
CONFIG_FILE_RE = re.compile(r"\{config-file:([^}]*)\}")
# Package names are file names in install_db/, so no spaces or slashes
PACKAGE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]*$")
# max_build_jobs as a string: placeholders, numbers and simple arithmetic only
BUILD_JOBS_EXPR_RE = re.compile(r"^[\s\d+\-*/()]*$")


class JSONLoadError(Exception):
    pass


def load_json(path: Path):
    try:
        return json.loads(path.read_text())
    except json.JSONDecodeError as e:
        raise JSONLoadError(f"JSON parse error in {path}: {e}")


def type_name(t) -> str:
    if isinstance(t, tuple):
        return " or ".join(x.__name__ for x in t)
    return t.__name__


def is_type(value, t) -> bool:
    # bool is a subclass of int; never accept true/false as a number
    if isinstance(value, bool) and bool not in (t if isinstance(t, tuple) else (t,)):
        return False
    return isinstance(value, t)


def download_filename(url: str) -> str:
    """The local file name for a download URL (last path component, without ?query)."""
    return posixpath.basename(unquote(urlsplit(url).path))


def _check_version_only(where: str, text: str, errors: list[str]) -> None:
    for pm in PLACEHOLDER_NAME_RE.finditer(text):
        if pm.group(1) != "version":
            errors.append(f"{where}: only {{version}} can be used here, not '{{{pm.group(1)}}}'")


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


def _warn_literal_version(name: str, data: dict, warnings: list[str]) -> None:
    """Point out spelled-out versions that {version} could replace."""
    version = (data.get("meta") or {}).get("version")
    if not isinstance(version, str) or "." not in version:  # too likely to match by accident
        return
    pat = re.compile(r"(?<![0-9.])" + re.escape(version) + r"(?![0-9])")
    places = []
    for i, item in enumerate(data.get("download") or []):
        if isinstance(item, dict):
            places += [(f"download[{i}].urls[{j}]", u) for j, u in enumerate(item.get("urls") or [])]
    for k in ("installation",) + VERSION_FIELDS:
        places += [(f"{k}[{i}]", x) for i, x in enumerate(data.get(k) or [])]
    hits = [where for where, text in places if isinstance(text, str) and pat.search(text)]
    if hits:
        warnings.append(f"[{name}] version {version} is spelled out in {', '.join(hits)}; use {{version}}")


def _check_download_item(name: str, idx: int, item, errors: list[str]) -> int:
    """{"urls": [...], "sums": {"md5sum"|"sha256sum": "..."}, "option": NAME}. Returns URL count.

    Every download is needed unless it names an option (only needed when that
    option is on). The first download is the source tarball and is always needed."""
    where = f"[{name}] download[{idx}]"
    if not isinstance(item, dict):
        errors.append(f"{where} must be an object with 'urls' and 'sums'")
        return 0
    if "optional" in item:
        errors.append(f"{where}: \"optional\" is replaced by \"option\": NAME (the option that needs it, "
                      "e.g. \"docs\")")
    for k in sorted(set(item) - {"urls", "sums", "option", "optional"}):
        errors.append(f"{where}: unknown key '{k}'")
    if "option" in item and not isinstance(item["option"], str):
        errors.append(f"{where}.option must be an option name")
    elif idx == 0 and item.get("option"):
        errors.append(f"{where} is the source tarball and is always needed")
    urls = item.get("urls")
    if not isinstance(urls, list) or not urls or not all(isinstance(u, str) and u for u in urls):
        errors.append(f"{where}.urls must be a non-empty list of strings")
        urls = []
    for j, u in enumerate(urls):
        _check_version_only(f"{where}.urls[{j}]", u, errors)
        if not download_filename(u) or download_filename(u) in (".", ".."):
            errors.append(f"{where}.urls[{j}] '{u}' does not end in a file name")
        elif urlsplit(u).scheme not in ("http", "https", "ftp"):
            errors.append(f"{where}.urls[{j}] '{u}' must be an http, https or ftp URL")
    names = {download_filename(u) for u in urls}
    if len(names) > 1:
        errors.append(f"{where}: all mirrors must have the same file name (the first URL's, "
                      f"'{download_filename(urls[0])}', is used), got {', '.join(sorted(names))}")
    sums = item.get("sums")
    if not isinstance(sums, dict):
        errors.append(f"{where}.sums must be an object containing checksums")
    else:
        if not any(k in sums for k in CHECKSUM_KEYS):
            errors.append(f"{where}.sums must contain at least one of: {', '.join(CHECKSUM_KEYS)}")
        for k, v in sums.items():
            if k not in CHECKSUM_KEYS:
                errors.append(f"{where}.sums: unknown checksum type '{k}' (allowed: {', '.join(CHECKSUM_KEYS)})")
            elif not isinstance(v, str) or not v:
                errors.append(f"{where}.sums.{k} must be a non-empty string")
    return len(urls)


def _check_optional_downloads(name: str, data: dict, warnings: list[str]) -> None:
    """An optional download used by a step that always runs would be missing when it's needed."""
    downloads, steps = data.get("download"), data.get("installation")
    if not isinstance(downloads, list) or not isinstance(steps, list):
        return
    version = (data.get("meta") or {}).get("version")
    fill = lambda t: t.replace("{version}", version) if isinstance(version, str) else t
    for i, item in enumerate(downloads):
        if not (isinstance(item, dict) and isinstance(item.get("option"), str) and isinstance(item.get("urls"), list)
                and item["urls"] and isinstance(item["urls"][0], str)):
            continue
        fname = fill(download_filename(item["urls"][0]))
        for j, cmd in enumerate(steps):
            step = parse_step(cmd) if isinstance(cmd, str) else None
            if step and f"opt:{item['option']}" not in step[1] and fname and fname in fill(step[2]):
                warnings.append(f"[{name}] installation[{j}] uses {fname}, but download[{i}] is only fetched "
                                f"with option {item['option']}; tag the step [opt:{item['option']}]")


def parse_step(cmd: str) -> tuple[str, list[str], str] | None:
    """'user[optional,test]: make check' -> ('user', ['optional', 'test'], 'make check')."""
    m = STEP_RE.match(cmd)
    if not m:
        return None
    tags = [t.strip() for t in m.group(2).split(",")] if m.group(2) is not None else []
    return m.group(1).lower(), tags, m.group(3)


def conditional_tag(tag: str) -> tuple[bool, str] | None:
    """'if:PKG' -> (True, PKG), 'if-not:PKG' -> (False, PKG), anything else -> None."""
    if tag.startswith("if:"):
        return True, tag[3:]
    if tag.startswith("if-not:"):
        return False, tag[7:]
    return None


def _check_tags(where: str, tags: list[str], is_config_file: bool, known_packages: set[str],
                errors: list[str], warnings: list[str]) -> None:
    seen = set()
    for tag in tags:
        if tag in seen:
            errors.append(f"{where}: tag '{tag}' is listed twice")
        seen.add(tag)
        ot = option_tag(tag)
        if ot:
            if not OPTION_NAME_RE.match(ot[1]):
                errors.append(f"{where}: '{tag}': option names are lowercase letters, digits and '-'")
            continue
        cond = conditional_tag(tag)
        if cond:
            pkg = cond[1]
            if not PACKAGE_NAME_RE.match(pkg):
                errors.append(f"{where}: '{tag}' does not name a valid package")
            elif pkg not in known_packages:
                warnings.append(f"{where}: '{tag}' refers to a package not in the database or installed packages")
        elif tag == "optional":
            errors.append(f"{where}: [optional] is replaced by named options: [opt:docs], [opt:tests] "
                          "or [opt:NAME] with NAME in \"options\" (see options.py)")
        elif tag not in KNOWN_TAGS:
            errors.append(f"{where}: unknown tag '{tag}' (allowed: {', '.join(sorted(KNOWN_TAGS))}, if:PACKAGE, "
                          "if-not:PACKAGE, opt:NAME, opt-not:NAME)")
    for tag in seen:
        if tag.startswith("opt:") and f"opt-not:{tag[4:]}" in seen:
            errors.append(f"{where}: '{tag}' and 'opt-not:{tag[4:]}' together: the step can never run")
        if tag.startswith("if:") and f"if-not:{tag[3:]}" in seen:
            errors.append(f"{where}: '{tag}' and 'if-not:{tag[3:]}' together: the step can never run")
    if is_config_file and "may-fail" in seen:
        errors.append(f"{where}: 'may-fail' makes no sense on a {{config-file:...}} step")


def parse_config_file_args(args: str) -> tuple[str, str, int]:
    """'SRC[,DEST[,MODE]]' from {config-file:...} -> (src, dest, mode).

    SRC is a path inside the package's files directory, DEST defaults to /SRC,
    MODE is octal and defaults to 644. Raises ValueError if malformed."""
    parts = [a.strip() for a in args.split(",")]
    if not 1 <= len(parts) <= 3 or not all(parts):
        raise ValueError("expected {config-file:SRC}, {config-file:SRC,DEST} or {config-file:SRC,DEST,MODE}")
    src = parts[0]
    src_parts = src.split("/")
    if src.startswith("/") or ".." in src_parts or "" in src_parts or "." in src_parts:
        raise ValueError(f"config file '{src}' must be a plain relative path inside the package's files directory")
    dest = parts[1] if len(parts) > 1 else "/" + src
    if not dest.startswith("/") or dest.endswith("/"):
        raise ValueError(f"config file destination '{dest}' must be an absolute file path")
    mode = 0o644
    if len(parts) == 3:
        if not re.fullmatch(r"[0-7]{3,4}", parts[2]):
            raise ValueError(f"config file mode '{parts[2]}' must be octal, e.g. 644 or 0600")
        mode = int(parts[2], 8)
    return src, dest, mode


def package_file_listing(files_dir: Path) -> set[str]:
    """All files in a package's files directory, as paths relative to it."""
    if not files_dir.is_dir():
        return set()
    return {p.relative_to(files_dir).as_posix() for p in files_dir.rglob("*") if p.is_file()}


def _check_commands(name: str, field: str, cmds: list, files_dir: Path, used_files: set[str],
                    known_packages: set[str], errors: list[str], warnings: list[str],
                    placeholders: frozenset[str] = frozenset()) -> None:
    """placeholders: allowed besides ALLOWED_PLACEHOLDERS ({name} and {args} in component steps)."""
    for i, cmd in enumerate(cmds):
        where = f"[{name}] {field}[{i}]"
        if not isinstance(cmd, str):
            errors.append(f"{where} must be a string command")
            continue
        step = parse_step(cmd)
        if not step:
            errors.append(f"{where} has no valid 'user:' / 'root:' prefix (optionally with tags, e.g. 'user[test]:')")
        role, tags, body = step if step else (None, [], cmd)
        _check_tags(where, tags, bool(CONFIG_FILE_RE.search(body)), known_packages, errors, warnings)
        if TRAILING_AND_RE.search(body):
            errors.append(f"{where} ends with '&&' — combine with next command or remove")

        cf = CONFIG_FILE_RE.search(body)
        if cf:
            if body.strip() != cf.group(0):
                errors.append(f"{where}: {{config-file:...}} must be the whole command")
            try:
                src, dest, _mode = parse_config_file_args(cf.group(1))
            except ValueError as e:
                errors.append(f"{where}: {e}")
                continue
            used_files.add(src)
            if not (files_dir / src).is_file():
                errors.append(f"{where}: config file '{src}' does not exist in {files_dir.name}/")
            if role == "user" and not dest.startswith("/home/"):
                errors.append(f"{where}: writing {dest} needs a 'root:' prefix")

        if body.strip() == "{components}":
            continue  # checked by components.check()
        for pm in PLACEHOLDER_NAME_RE.finditer(body):
            if pm.group(1) not in ALLOWED_PLACEHOLDERS | placeholders:
                errors.append(f"{where}: unknown placeholder '{{{pm.group(1)}}}'")


def validate_item(name: str, path: Path, known_packages: set[str],
                  errors: list[str], warnings: list[str], verbose: bool = False) -> dict | None:
    """Validate one package file. Returns the parsed data (or None if unreadable)."""
    try:
        data = load_json(path)
    except JSONLoadError as e:
        errors.append(f"[{name}] {e}")
        return None
    if not isinstance(data, dict):
        errors.append(f"[{name}] top level must be an object")
        return None

    if not PACKAGE_NAME_RE.match(name):
        errors.append(f"[{name}] package file name is not a valid package name")

    # top-level keys: required, optional, and nothing else
    for k, t in REQUIRED_TOP_KEYS.items():
        if k not in data:
            errors.append(f"[{name}] missing key: {k}")
        elif not is_type(data[k], t):
            errors.append(f"[{name}] '{k}' has wrong type: {type(data[k]).__name__}, expected {type_name(t)}")
    for k, t in OPTIONAL_TOP_KEYS.items():
        if k in data and not is_type(data[k], t):
            errors.append(f"[{name}] '{k}' has wrong type: {type(data[k]).__name__}, expected {type_name(t)}")
    for k in sorted(set(data) - set(REQUIRED_TOP_KEYS) - set(OPTIONAL_TOP_KEYS)):
        hint = ""
        if k.replace(" ", "_") in OPTIONAL_TOP_KEYS:
            hint = f" (did you mean '{k.replace(' ', '_')}'?)"
        if k == "md5sum":
            hint = " (use download[*].sums instead)"
        if k == "config_files":
            hint = f" (put each file in {path.stem}/ next to {path.name}, e.g. {path.stem}/etc/foo.conf)"
        if k == "_review":
            hint = (f" (left by {how_to_run('sol-pkg import', 'blfs_import.py')}: "
                    "go through the notes, then delete the key)")
        if k == "optional_installation":
            hint = " (move these steps into 'installation' with an [optional] tag, e.g. 'user[optional]: ...')"
        errors.append(f"[{name}] unknown key '{k}'{hint}")

    for k in ("dl_size", "inst_size", "sbu", "sbu_tests"):
        if is_type(data.get(k), (int, float)) and data[k] < 0:
            errors.append(f"[{name}] '{k}' must not be negative")

    # lists of strings
    for k in ("notes", "installed_programs", "installed_libraries", "installed_directories"):
        val = data.get(k)
        if isinstance(val, list):
            for i, item in enumerate(val):
                if not isinstance(item, str) or not item:
                    errors.append(f"[{name}] {k}[{i}] must be a non-empty string")
    if isinstance(data.get("installed_directories"), list):
        for i, d in enumerate(data["installed_directories"]):
            if isinstance(d, str) and d and not ABS_DIR_RE.match(d):
                errors.append(f"[{name}] installed_directories[{i}] '{d}' must be an absolute path "
                              "(or start with a variable such as $XORG_PREFIX/)")
    for k in VERSION_FIELDS:
        if isinstance(data.get(k), list):
            for i, item in enumerate(data[k]):
                if isinstance(item, str):
                    _check_version_only(f"[{name}] {k}[{i}]", item, errors)
    _warn_literal_version(name, data, warnings)

    # max_build_jobs: positive int, or an arithmetic expression using {nproc}/{mem_gb}
    mbj = data.get("max_build_jobs")
    if is_type(mbj, int) and mbj < 1:
        errors.append(f"[{name}] max_build_jobs must be at least 1")
    elif isinstance(mbj, str):
        expr = PLACEHOLDER_NAME_RE.sub(lambda m: "" if m.group(1) in ("nproc", "mem_gb") else m.group(0), mbj)
        if not BUILD_JOBS_EXPR_RE.match(expr):
            errors.append(f"[{name}] max_build_jobs '{mbj}' may only use numbers, + - * / ( ), {{nproc}} and {{mem_gb}}")

    # download
    total_urls = 0
    if isinstance(data.get("download"), list):
        for i, item in enumerate(data["download"]):
            total_urls += _check_download_item(name, i, item, errors)
    _check_optional_downloads(name, data, warnings)
    import options  # the same module as option_tag above; check() reads steps with parse_step
    options.check(name, data, errors, warnings)

    # installation, and the config files in the package's files directory
    files_dir = package_files_dir(path)
    used_files: set[str] = set()
    if isinstance(data.get("installation"), list):
        _check_commands(name, "installation", data["installation"], files_dir, used_files,
                        known_packages, errors, warnings)
    import components
    for field, cmds in components.check(name, data, errors, warnings):
        _check_commands(name, field, cmds, files_dir, used_files, known_packages, errors, warnings,
                        frozenset(components.PLACEHOLDERS))
    for f in sorted(package_file_listing(files_dir) - used_files):
        warnings.append(f"[{name}] {files_dir.name}/{f} is never used by a {{config-file:...}} step")

    # placeholders in notes
    if isinstance(data.get("notes"), list):
        for i, line in enumerate(data["notes"]):
            if isinstance(line, str):
                for pm in PLACEHOLDER_NAME_RE.finditer(line):
                    if pm.group(1) not in ALLOWED_PLACEHOLDERS:
                        errors.append(f"[{name}] notes[{i}]: unknown placeholder '{{{pm.group(1)}}}'")

    # meta block
    meta = data.get("meta")
    if isinstance(meta, dict):
        for k, t in REQUIRED_META_KEYS.items():
            if k not in meta:
                errors.append(f"[{name}] meta: missing key '{k}'")
            elif not is_type(meta[k], t):
                errors.append(f"[{name}] meta.{k} has wrong type: {type(meta[k]).__name__}, expected {type_name(t)}")
        for k, t in OPTIONAL_META_KEYS.items():
            if k in meta and not (is_type(meta[k], t) and meta[k]):
                errors.append(f"[{name}] meta.{k} must be a non-empty {type_name(t)} (or left out)")
        for k in sorted(set(meta) - set(REQUIRED_META_KEYS) - set(OPTIONAL_META_KEYS)):
            hint = " (no longer used; remove it)" if k == "author" else ""
            errors.append(f"[{name}] meta: unknown key '{k}'{hint}")
        if isinstance(meta.get("version"), str) and not meta["version"]:
            errors.append(f"[{name}] meta.version must not be empty")
        if isinstance(meta.get("rebuilds"), list):
            seen_rebuilds = set()
            for r in meta["rebuilds"]:
                if not isinstance(r, str) or not PACKAGE_NAME_RE.match(r):
                    errors.append(f"[{name}] meta.rebuilds: '{r}' is not a valid package name")
                elif r == name:
                    errors.append(f"[{name}] meta.rebuilds: a package cannot rebuild itself")
                elif r in seen_rebuilds:
                    errors.append(f"[{name}] meta.rebuilds: '{r}' is listed twice")
                elif r not in known_packages:
                    warnings.append(f"[{name}] meta.rebuilds: '{r}' is not in the database or installed packages")
                seen_rebuilds.add(r)

        deps = meta.get("dependencies")
        if isinstance(meta.get("dependency_notes"), dict) and isinstance(deps, dict):
            listed = {d for k in REQUIRED_DEPS_KEYS for d in deps.get(k, []) if isinstance(deps.get(k), list)}
            for d, remark in meta["dependency_notes"].items():
                if not isinstance(remark, str) or not remark.strip():
                    errors.append(f"[{name}] meta.dependency_notes: '{d}' must be a non-empty string")
                elif d not in listed:
                    warnings.append(f"[{name}] meta.dependency_notes: '{d}' is not one of its dependencies")
        always = meta.get("rebuilds_always")
        if isinstance(always, list):
            for r in always:
                if r not in (meta.get("rebuilds") or []):
                    errors.append(f"[{name}] meta.rebuilds_always: '{r}' is not in meta.rebuilds")
        if isinstance(meta.get("book_differences"), dict):
            for key, why in meta["book_differences"].items():
                if not BOOK_DIFFERENCE_KEY_RE.match(key):
                    errors.append(f"[{name}] meta.book_differences: '{key}' is not a bookdiff key "
                                  "(version, dep:NAME, switch:NAME, choice:NAME, tied:NAME, one_of:A/B or component:NAME)")
                elif not isinstance(why, str) or not why.strip():
                    errors.append(f"[{name}] meta.book_differences: '{key}' needs the reason as a string")
        if isinstance(deps, dict):
            for k in sorted(set(deps) - set(REQUIRED_DEPS_KEYS) - {"runtime", "one_of"}):
                errors.append(f"[{name}] meta.dependencies: unknown key '{k}'")
            seen: dict[str, str] = {}
            for k, t in REQUIRED_DEPS_KEYS.items():
                if k not in deps:
                    errors.append(f"[{name}] meta.dependencies: missing key '{k}'")
                    continue
                if not is_type(deps[k], t):
                    errors.append(f"[{name}] meta.dependencies.{k} has wrong type: {type(deps[k]).__name__}, expected {type_name(t)}")
                    continue
                for dep in deps[k]:
                    where = f"[{name}] meta.dependencies.{k}"
                    if not isinstance(dep, str) or not PACKAGE_NAME_RE.match(dep):
                        errors.append(f"{where}: '{dep}' is not a valid package name (no spaces; must match a package file name)")
                        continue
                    if dep == name:
                        errors.append(f"{where}: package depends on itself")
                    if dep in seen:
                        errors.append(f"{where}: '{dep}' is already listed under '{seen[dep]}'")
                    seen.setdefault(dep, k)
                    if dep not in known_packages:
                        warnings.append(f"{where}: '{dep}' is not in the database or installed packages")
            # runtime: which of the dependencies above are only needed to run the package,
            # not to build it (so they may be installed after it)
            rt = deps.get("runtime")
            if rt is not None:
                if not isinstance(rt, list):
                    errors.append(f"[{name}] meta.dependencies.runtime must be a list")
                else:
                    for dep in rt:
                        if dep not in seen:
                            errors.append(f"[{name}] meta.dependencies.runtime: '{dep}' is not listed as "
                                          "required, recommended or optional")
            # one_of: alternatives, any one of which will do ("GTK-3 or GTK-4")
            groups = deps.get("one_of")
            if groups is not None:
                where = f"[{name}] meta.dependencies.one_of"
                if not isinstance(groups, list) or not all(isinstance(g, list) for g in groups):
                    errors.append(f"{where} must be a list of lists of package names")
                else:
                    in_group: dict[str, int] = {}
                    for i, g in enumerate(groups):
                        if len(g) < 2 or not all(isinstance(d, str) for d in g):
                            errors.append(f"{where}[{i}]: a group is two or more package names")
                            continue
                        kinds = {seen.get(d) for d in g}
                        for d in g:
                            if d not in seen:
                                errors.append(f"{where}[{i}]: '{d}' is not listed as required, recommended "
                                              "or optional")
                            elif d in in_group:
                                errors.append(f"{where}[{i}]: '{d}' is already in group {in_group[d]}")
                            in_group.setdefault(d, i)
                        if len(kinds - {None}) > 1:
                            errors.append(f"{where}[{i}]: the alternatives must all be the same kind "
                                          f"(here {', '.join(sorted(k for k in kinds if k))})")

    if verbose:
        version = meta.get("version") if isinstance(meta, dict) else None
        steps = len(data["installation"]) if isinstance(data.get("installation"), list) else 0
        tagged = {}
        for cmd in data.get("installation", []) if isinstance(data.get("installation"), list) else []:
            step = parse_step(cmd) if isinstance(cmd, str) else None
            for tag in step[1] if step else []:
                tag = tag.split(":")[0]  # if:PKG -> if, if-not:PKG -> if-not
                tagged[tag] = tagged.get(tag, 0) + 1
        tag_info = "".join(f", {t}={n}" for t, n in sorted(tagged.items()))
        sources = len(data["download"]) if isinstance(data.get("download"), list) else 0
        print(f"- {name}: version={version}, sources={sources}, mirrors={total_urls}, steps={steps}{tag_info}")

    return data


def find_required_cycles(packages: dict[str, dict]) -> list[list[str]]:
    """Cycles through 'required' dependencies between packages in the database
    that the resolver (deps.py) can't order. It skips the same edges it does:
      * runtime: the dependency is installed after the package (cups-filters
        after cups, which the book calls "Required (Postinstall)");
      * A requires B, and B's meta.rebuilds lists A: A is built first without
        B, then B, then A is rebuilt."""
    def meta(name):
        m = packages[name].get("meta") if isinstance(packages[name], dict) else None
        return m if isinstance(m, dict) else {}

    graph = {}
    for name in packages:
        deps = meta(name).get("dependencies")
        deps = deps if isinstance(deps, dict) else {}
        reqs = deps.get("required") if isinstance(deps.get("required"), list) else []
        runtime = deps.get("runtime") if isinstance(deps.get("runtime"), list) else []
        alternatives = group_of(deps)  # one of several will do: not a fixed edge
        graph[name] = [d for d in reqs if isinstance(d, str) and d in packages and d not in runtime
                       and d not in alternatives and name not in (meta(d).get("rebuilds") or [])]

    cycles, state, stack = [], {}, []

    def visit(n):
        state[n] = "active"
        stack.append(n)
        for d in graph[n]:
            if state.get(d) == "active":
                cycles.append(stack[stack.index(d):] + [d])
            elif d not in state:
                visit(d)
        stack.pop()
        state[n] = "done"

    for n in sorted(graph):
        if n not in state:
            visit(n)
    return cycles


def load_installed_names(errors: list[str], path: Path = INSTALLED_PATH) -> set[str]:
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


def validate_groups(known_packages: set[str], errors: list[str], warnings: list[str]) -> None:
    if not GROUPS_PATH.exists():
        return
    try:
        groups = load_json(GROUPS_PATH)
    except JSONLoadError as e:
        errors.append(f"[groups] {e}")
        return
    if not isinstance(groups, dict):
        errors.append("[groups] top level must be an object")
        return
    for gname, group in groups.items():
        where = f"[groups] {gname}"
        if not isinstance(group, dict):
            errors.append(f"{where} must be an object")
            continue
        for k, t in (("name", str), ("description", str), ("members", list)):
            if not isinstance(group.get(k), t):
                errors.append(f"{where}: '{k}' must be a {t.__name__}")
        members = group.get("members")
        if isinstance(members, list):
            seen = set()
            for m in members:
                if m in seen:
                    errors.append(f"{where}: '{m}' is listed twice")
                seen.add(m)
                if not isinstance(m, str) or not PACKAGE_NAME_RE.match(m):
                    errors.append(f"{where}: '{m}' is not a valid package name")
                elif m not in known_packages:
                    warnings.append(f"{where}: '{m}' is not in the database or installed packages")


# "[pkg] meta.dependencies.optional: 'x' is not in the database or installed packages"
OPTIONAL_DEP_WARNING_RE = re.compile(r"^\[[^\]]+\] meta\.dependencies\.optional: ")
# the same for any kind, and for if:/if-not: tags, taken apart for --summary
MISSING_DEP_RE = re.compile(r"^\[([^\]]+)\] meta\.dependencies\.(\w+): '([^']+)' is not in the database")
MISSING_TAG_RE = re.compile(r"^\[([^\]]+)\] installation\[(\d+)\]: '(if(?:-not)?):([^']+)' refers to a package not in")
SUMMARY_TOP_OPTIONAL = 10


def summarize(errors: list[str], warnings: list[str]) -> None:
    """--summary: the warnings grouped by what to do about them, most important first:
    missing required/recommended/runtime dependencies (by the missing package, with
    who needs it), if:/if-not: tags naming unpackaged packages, other warnings, and
    only a count (plus the most wanted) for missing optional dependencies."""
    needed: dict[str, list[str]] = {}       # missing package -> ["pkg (required)", ...]
    tags: dict[str, list[str]] = {}         # missing package -> ["pkg step 3 (if)", ...]
    optional: dict[str, set[str]] = {}      # missing package -> {pkg, ...}
    other: list[str] = []
    for w in warnings:
        if m := MISSING_DEP_RE.match(w):
            pkg, kind, dep = m.groups()
            if kind == "optional":
                optional.setdefault(dep, set()).add(pkg)
            else:
                needed.setdefault(dep, []).append(pkg if kind == "required" else f"{pkg} ({kind})")
        elif m := MISSING_TAG_RE.match(w):
            pkg, idx, kind, dep = m.groups()
            tags.setdefault(dep, []).append(f"{pkg} step {idx} ({kind})")
        else:
            other.append(w)

    if errors:
        print(f"Errors ({len(errors)}):")
        for e in errors:
            print("- " + e)
        print()
    if needed:
        print(f"Required/recommended dependencies not packaged or installed ({len(needed)}):")
        for dep in sorted(needed, key=lambda d: (-len(needed[d]), d.lower())):
            print(f"- {dep}: needed by {', '.join(sorted(needed[dep]))}")
        print()
    if tags:
        print(f"if:/if-not: tags naming packages not packaged or installed ({len(tags)}):")
        for dep in sorted(tags, key=str.lower):
            print(f"- {dep}: {', '.join(tags[dep])}")
        print()
    if other:
        print(f"Other warnings ({len(other)}):")
        for w in other:
            print("- " + w)
        print()
    if optional:
        refs = sum(len(v) for v in optional.values())
        top = sorted(optional, key=lambda d: (-len(optional[d]), d.lower()))[:SUMMARY_TOP_OPTIONAL]
        print(f"Optional dependencies not packaged: {len(optional)} packages, {refs} mentions. "
              f"Most often named:")
        print("  " + ", ".join(f"{d} ({len(optional[d])})" for d in top))
        print()


def main() -> int:
    args = sys.argv[1:]
    verbose = any(a in ("-v", "--verbose") for a in args)
    strict = "--strict" in args
    no_optional = "--no-optional" in args
    summary = "--summary" in args
    installed_path = INSTALLED_PATH
    if "--installed" in args:
        i = args.index("--installed")
        if i + 1 >= len(args):
            print("error: --installed needs a file", file=sys.stderr)
            return 2
        installed_path = Path(args[i + 1])
        if not installed_path.is_file():
            print(f"error: {installed_path} does not exist", file=sys.stderr)
            return 1

    errors: list[str] = []
    warnings: list[str] = []

    index, dup_errors = build_index(DB_ROOT)  # see generate_index.py
    errors.extend(f"[index] {e}" for e in dup_errors)

    known_packages = set(index) | load_installed_names(errors, installed_path)

    packages: dict[str, dict] = {}
    for pkg, rel in index.items():
        p = DB_ROOT / rel
        if verbose:
            print(f"Validating {pkg} -> {rel}")
        data = validate_item(pkg, p, known_packages, errors, warnings, verbose=verbose)
        if data is not None:
            packages[pkg] = data

    # the documented example must stay a valid package too
    if EXAMPLE_PATH.exists():
        validate_item(EXAMPLE_PATH.stem, EXAMPLE_PATH, known_packages, errors, warnings, verbose=verbose)

    for cycle in find_required_cycles(packages):
        errors.append(f"[deps] required dependency cycle: {' -> '.join(cycle)}")

    validate_groups(known_packages, errors, warnings)

    import system_config  # here: it imports this module
    try:
        cfg = system_config.load()
    except system_config.ConfigError as e:
        errors.append(f"[system.toml] {e}")
    else:
        if cfg.path is not None:
            cfg_errors, cfg_warnings = system_config.check(cfg, packages)
            errors.extend(f"[system.toml] {e}" for e in cfg_errors)
            warnings.extend(f"[system.toml] {w}" for w in cfg_warnings)
            # a recommended dependency system.toml leaves out is decided, not missing
            def decided(w: str) -> bool:
                m = MISSING_DEP_RE.match(w)
                return bool(m) and m.group(2) == "recommended" and m.group(3) in cfg.without_for(m.group(1))
            warnings = [w for w in warnings if not decided(w)]

    if summary:
        summarize(errors, warnings)
        failed = bool(errors) or (strict and bool(warnings))
        print(f"Validation: {'FAIL' if failed else 'PASS'} ({len(errors)} errors, {len(warnings)} warnings)")
        return 1 if failed else 0

    hidden = 0
    if no_optional:
        kept = [w for w in warnings if not OPTIONAL_DEP_WARNING_RE.match(w)]
        hidden, warnings = len(warnings) - len(kept), kept
    if warnings:
        print("Warnings:")
        for w in warnings:
            print("- " + w)
        print()

    failed = bool(errors) or (strict and bool(warnings))
    if errors:
        print("Errors:")
        for e in errors:
            print("- " + e)
        print()
    hidden_note = f", {hidden} about optional dependencies not shown" if hidden else ""
    print(f"Validation: {'FAIL' if failed else 'PASS'} ({len(errors)} errors, {len(warnings)} warnings{hidden_note})")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
