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
                    that need it), then those that are alternatives of a one_of
                    group another member of which is packaged or installed,
                    if:/if-not: tags naming unpackaged packages,
                    other warnings, then only a count and the most wanted of
                    the missing optional dependencies
    --installed FILE
                    read installed packages from FILE instead of
                    installed.json in the state directory, e.g. a test copy
"""
import sys
import re
from pathlib import Path
from urllib.parse import urlsplit

import options as package_options
from options import NAME_RE as OPTION_NAME_RE, option_tag
from packages import (PACKAGE_NAME_RE, VERSION_FIELDS, JSONLoadError, build_index, download_filename,  # noqa: F401
                      expand_version, group_of, load_index, load_installed_names, load_json, one_of_groups,
                      package_files_dir)
import settings
from settings import ROOT, how_to_run  # noqa: F401
from steps import (CONFIG_FILE_RE, KNOWN_TAGS, PLACEHOLDER_NAME_RE, conditional_tag,  # noqa: F401
                   parse_config_file_args, parse_step)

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
    "chroot": bool,  # the steps run in lfs_dir's chroot (LFS chapter 7 after changingowner)
    "notes": list,
    "installed_programs": list,
    "installed_libraries": list,
    "installed_directories": list,
    "options": dict,   # the book's choices for this package; see options.py
    "settings": dict,  # defaults for the {setting:NAME} values its steps use; see step_settings.py
    "components": dict,  # a list of tarballs built in one loop (x7lib, frameworks6); see components.py
    "kernel": list,  # the kernel options it needs, and what for; see kernel.py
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
    # packages this one builds too, which then count as installed with it:
    # plasma-all's loop builds plasma-activities, which okular and kio-extras
    # require ("normally built with Plasma")
    "provides": list,
    # the book's remark on a dependency, by name: {"libavif": "runtime, deprecated"}
    # (shown by `sol-pkg choices`)
    "dependency_notes": dict,
    # dependencies that must be built with some of their options on, by name:
    # {"libcanberra": ["gtk3"]} (the book: "libcanberra, built with GTK-3 support");
    # a plan switches them on and rebuilds an installed copy built without them
    "dependency_options": dict,
    # differences from the book that are on purpose, with the reason; keys as
    # `sol-pkg bookdiff` prints them: "version", "dep:NAME", "switch:NAME", "choice:NAME", "tied:NAME", "one_of:A/B", "component:NAME"
    "book_differences": dict,
    # a package made from a book page that isn't a package page, which bookdiff
    # can't convert: "BLFS postlfs/profile.html" (the book, and the page as the
    # book's directory has it); bookdiff then counts it as from the books
    "book_page": str,
    # where new versions are announced, for a package bookdiff can't follow (not
    # in the books, or a newer version than the book's): `bookdiff --outside`
    # lists it; without it, bookdiff works one out from the download URL
    "upstream": str,
}

BOOK_PAGE_RE = re.compile(r"^(BLFS|SLFS|LFS) \S+\.html$")
BOOK_DIFFERENCE_KEY_RE = re.compile(r"^(version|(dep|switch|choice|tied|one_of|component|kernel):\S+)$")

REQUIRED_DEPS_KEYS = {
    "required": list,
    "recommended": list,
    "optional": list,
}


CHECKSUM_KEYS = ("md5sum", "sha256sum")

TRAILING_AND_RE = re.compile(r"\s&&\s*$")
ALLOWED_PLACEHOLDERS = {"nproc", "mem_gb", "build_jobs", "version"}
# Fields outside the steps that may use {version} (and nothing else)
# An absolute path, or one under an environment variable the book uses for a
# prefix, e.g. $XORG_PREFIX/share/util-macros or ${QT6DIR}/bin
ABS_DIR_RE = re.compile(r"^(/|\$[A-Za-z_]\w*/|\$\{[A-Za-z_]\w*\}/)")
LFS_VAR_RE = re.compile(r"\$\{?LFS\b")
# max_build_jobs as a string: placeholders, numbers and simple arithmetic only
BUILD_JOBS_EXPR_RE = re.compile(r"^[\s\d+\-*/()]*$")


def type_name(t) -> str:
    if isinstance(t, tuple):
        return " or ".join(x.__name__ for x in t)
    return t.__name__


def is_type(value, t) -> bool:
    # bool is a subclass of int; never accept true/false as a number
    if isinstance(value, bool) and bool not in (t if isinstance(t, tuple) else (t,)):
        return False
    return isinstance(value, t)


def _check_version_only(where: str, text: str, errors: list[str]) -> None:
    for pm in PLACEHOLDER_NAME_RE.finditer(text):
        if pm.group(1) != "version":
            errors.append(f"{where}: only {{version}} can be used here, not '{{{pm.group(1)}}}'")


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


def package_file_listing(files_dir: Path) -> set[str]:
    """All files in a package's files directory, as paths relative to it."""
    if not files_dir.is_dir():
        return set()
    return {p.relative_to(files_dir).as_posix() for p in files_dir.rglob("*") if p.is_file()}


def _check_commands(name: str, field: str, cmds: list, files_dir: Path, used_files: set[str],
                    known_packages: set[str], errors: list[str], warnings: list[str],
                    placeholders: frozenset[str] = frozenset()) -> None:
    """placeholders: allowed besides ALLOWED_PLACEHOLDERS ({name} and {args} in component steps).
    known_packages: what if:/if-not: tags may name."""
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
                  errors: list[str], warnings: list[str], verbose: bool = False,
                  other_packages: set[str] = frozenset()) -> dict | None:
    """Validate one package file. Returns the parsed data (or None if unreadable).
    other_packages: the other databases' (lfs_db's), which if:/if-not: tags may name
    too (appstream's if:sol-release), while dependencies stay this database's."""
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

    # chroot: as root, in the chroot, where there is no $LFS (its / is $LFS)
    if data.get("chroot") is True and isinstance(data.get("installation"), list):
        for i, cmd in enumerate(data["installation"]):
            step = parse_step(cmd) if isinstance(cmd, str) else None
            if step and step[0] != "root":
                errors.append(f"[{name}] installation[{i}] is a {step[0]} step, but the steps in the chroot "
                              "run as root")
            if step and LFS_VAR_RE.search(step[2]):
                errors.append(f"[{name}] installation[{i}] uses $LFS, which the chroot doesn't have "
                              "(its / is $LFS)")

    # download
    total_urls = 0
    if isinstance(data.get("download"), list):
        for i, item in enumerate(data["download"]):
            total_urls += _check_download_item(name, i, item, errors)
    _check_optional_downloads(name, data, warnings)
    import options  # the same module as option_tag above; check() reads steps with parse_step
    options.check(name, data, errors, warnings)
    import step_settings
    step_settings.check(name, data, errors, warnings)

    # installation, and the config files in the package's files directory
    files_dir = package_files_dir(path)
    used_files: set[str] = set()
    if isinstance(data.get("installation"), list):
        _check_commands(name, "installation", data["installation"], files_dir, used_files,
                        known_packages | other_packages, errors, warnings)
    import components
    for field, cmds in components.check(name, data, errors, warnings):
        _check_commands(name, field, cmds, files_dir, used_files, known_packages | other_packages, errors,
                        warnings, frozenset(components.PLACEHOLDERS))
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

        if isinstance(meta.get("provides"), list):
            for i, p in enumerate(meta["provides"]):
                if not isinstance(p, str) or not PACKAGE_NAME_RE.match(p):
                    errors.append(f"[{name}] meta.provides: '{p}' is not a valid package name")
                elif p == name:
                    errors.append(f"[{name}] meta.provides: a package cannot provide itself")
                elif p in meta["provides"][:i]:
                    errors.append(f"[{name}] meta.provides: '{p}' is listed twice")
                elif p not in known_packages:
                    warnings.append(f"[{name}] meta.provides: '{p}' is not in the database or installed packages")

        deps = meta.get("dependencies")
        if isinstance(meta.get("dependency_notes"), dict) and isinstance(deps, dict):
            listed = {d for k in REQUIRED_DEPS_KEYS for d in deps.get(k, []) if isinstance(deps.get(k), list)}
            for d, remark in meta["dependency_notes"].items():
                if not isinstance(remark, str) or not remark.strip():
                    errors.append(f"[{name}] meta.dependency_notes: '{d}' must be a non-empty string")
                elif d not in listed:
                    warnings.append(f"[{name}] meta.dependency_notes: '{d}' is not one of its dependencies")
        if isinstance(meta.get("dependency_options"), dict) and isinstance(deps, dict):
            listed = {d for k in REQUIRED_DEPS_KEYS for d in deps.get(k, []) if isinstance(deps.get(k), list)}
            for d, opts in meta["dependency_options"].items():
                where = f"[{name}] meta.dependency_options.{d}"
                if d not in listed:
                    errors.append(f"[{name}] meta.dependency_options: '{d}' is not one of its dependencies")
                if not isinstance(opts, list) or not opts:
                    errors.append(f"{where} must be a non-empty list of option names")
                    continue
                for o in opts:
                    if not isinstance(o, str) or not OPTION_NAME_RE.match(o):
                        errors.append(f"{where}: '{o}' is not an option name")
                if len(set(map(str, opts))) != len(opts):
                    errors.append(f"{where}: an option is listed twice")
        always = meta.get("rebuilds_always")
        if isinstance(always, list):
            for r in always:
                if r not in (meta.get("rebuilds") or []):
                    errors.append(f"[{name}] meta.rebuilds_always: '{r}' is not in meta.rebuilds")
        if isinstance(meta.get("book_page"), str) and meta["book_page"] and not BOOK_PAGE_RE.match(meta["book_page"]):
            errors.append(f"[{name}] meta.book_page: '{meta['book_page']}' is not a book page "
                          "(BLFS, SLFS or LFS, a space, and the page: \"BLFS postlfs/profile.html\")")
        if isinstance(meta.get("upstream"), str) and meta["upstream"] and not re.match(r"^https?://\S+$", meta["upstream"]):
            errors.append(f"[{name}] meta.upstream: '{meta['upstream']}' is not a URL")
        if isinstance(meta.get("book_differences"), dict):
            for key, why in meta["book_differences"].items():
                if not BOOK_DIFFERENCE_KEY_RE.match(key):
                    errors.append(f"[{name}] meta.book_differences: '{key}' is not a bookdiff key "
                                  "(version, dep:NAME, switch:NAME, choice:NAME, tied:NAME, one_of:A/B, component:NAME or "
                                  "kernel:SYMBOL)")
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
                        # an alternative of a one_of group another member of which is
                        # there (libgbm: Mesa will do): said so, for --summary
                        others = sorted({o for g in one_of_groups(deps) if dep in g for o in g
                                         if o != dep and o in known_packages})
                        also = f" (an alternative: {', '.join(others)} will do)" if others else ""
                        warnings.append(f"{where}: '{dep}' is not in the database or installed packages{also}")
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
                    # a package may be in two groups: Mesa gives scenefx both GBM and OpenGL
                    for i, g in enumerate(groups):
                        if len(g) < 2 or not all(isinstance(d, str) for d in g):
                            errors.append(f"{where}[{i}]: a group is two or more package names")
                            continue
                        kinds = {seen.get(d) for d in g}
                        for d in g:
                            if d not in seen:
                                errors.append(f"{where}[{i}]: '{d}' is not listed as required, recommended "
                                              "or optional")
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


def validate_named_options(packages: dict[str, dict], errors: list[str]) -> None:
    """Options named on another package exist there: an option's needs
    ("appstream:qt") and meta.dependency_options ({"libcanberra": ["gtk3"]})."""
    import options

    def check(where: str, pkg: str, opt: str) -> None:
        if pkg in packages and opt not in options.definitions(packages[pkg]):
            known = ", ".join(sorted(options.definitions(packages[pkg]))) or "none"
            errors.append(f"{where}: {pkg} has no option '{opt}' (its options: {known})")

    for name, data in sorted(packages.items()):
        for oname, d in (data.get("options") or {}).items() if isinstance(data.get("options"), dict) else ():
            for n in d.get("needs", []) if isinstance(d, dict) and isinstance(d.get("needs"), list) else []:
                if isinstance(n, str) and n.count(":") == 1:
                    pkg, _, opt = n.partition(":")
                    check(f"[{name}] options.{oname}.needs", pkg, opt)
        meta = data.get("meta") if isinstance(data.get("meta"), dict) else {}
        dep_opts = meta.get("dependency_options")
        for pkg, opts in dep_opts.items() if isinstance(dep_opts, dict) else ():
            for opt in opts if isinstance(opts, list) else []:
                if isinstance(opt, str):
                    check(f"[{name}] meta.dependency_options.{pkg}", pkg, opt)


def other_database_packages(db_dir: Path, db_root: Path) -> set[str]:
    """The packages in the other databases in db_dir (lfs_db's, when checking
    install_db): base-lfs lists them as its members."""
    if not db_dir.is_dir():
        return set()
    out: set[str] = set()
    for d in sorted(db_dir.iterdir()):
        if d.is_dir() and d.resolve() != db_root.resolve():
            out |= set(build_index(d)[0])
    return out


def validate_groups(known_packages: set[str], errors: list[str], warnings: list[str],
                    other_packages: set[str] = frozenset(), path: Path | None = None) -> None:
    """groups.json (path; default: the database's). A member may be in this database,
    in another one next to it (other_packages: base-lfs's members are lfs_db's), or
    only installed."""
    path = path or settings.get().db_root / "groups.json"
    if not path.exists():
        return
    try:
        groups = load_json(path)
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
                elif m not in known_packages and m not in other_packages:
                    warnings.append(f"{where}: '{m}' is not in any database or installed packages")


# "[pkg] meta.dependencies.optional: 'x' is not in the database or installed packages"
OPTIONAL_DEP_WARNING_RE = re.compile(r"^\[[^\]]+\] meta\.dependencies\.optional: ")
# the same for any kind, and for if:/if-not: tags, taken apart for --summary
MISSING_DEP_RE = re.compile(r"^\[([^\]]+)\] meta\.dependencies\.(\w+): '([^']+)' is not in the database")
# ... (an alternative: mesa will do)
ALTERNATIVE_RE = re.compile(r"\(an alternative: (.+) will do\)$")
MISSING_TAG_RE = re.compile(r"^\[([^\]]+)\] installation\[(\d+)\]: '(if(?:-not)?):([^']+)' refers to a package not in")
SUMMARY_TOP_OPTIONAL = 10


def summarize(errors: list[str], warnings: list[str]) -> None:
    """--summary: the warnings grouped by what to do about them, most important first:
    missing required/recommended/runtime dependencies (by the missing package, with
    who needs it), if:/if-not: tags naming unpackaged packages, other warnings, and
    only a count (plus the most wanted) for missing optional dependencies."""
    needed: dict[str, list[str]] = {}       # missing package -> ["pkg (required)", ...]
    # the same for alternatives of a one_of group another member of which is there
    alternatives: dict[str, list[str]] = {}  # missing package -> ["pkg (mesa)", ...]
    tags: dict[str, list[str]] = {}         # missing package -> ["pkg step 3 (if)", ...]
    optional: dict[str, set[str]] = {}      # missing package -> {pkg, ...}
    other: list[str] = []
    for w in warnings:
        if m := MISSING_DEP_RE.match(w):
            pkg, kind, dep = m.groups()
            if kind == "optional":
                optional.setdefault(dep, set()).add(pkg)
            elif alt := ALTERNATIVE_RE.search(w):
                alternatives.setdefault(dep, []).append(f"{pkg} ({kind}; {alt.group(1)} will do)")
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
    if alternatives:
        print(f"Alternatives not packaged, where another of the group is ({len(alternatives)}):")
        for dep in sorted(alternatives, key=str.lower):
            print(f"- {dep}: {', '.join(sorted(alternatives[dep]))}")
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


def check_database(db_root: Path, installed_path: Path | None = None, extra: dict[str, Path] | None = None,
                   verbose: bool = False) -> tuple[list[str], list[str]]:
    """(errors, warnings) for the database at db_root. extra: package files to
    check as if they were in it, by name (promote --dry-run's drafts; one of a name
    the database has replaces it)."""
    errors: list[str] = []
    warnings: list[str] = []

    index, dup_errors = build_index(db_root)  # see generate_index.py
    errors.extend(f"[index] {e}" for e in dup_errors)
    files = {pkg: db_root / rel for pkg, rel in index.items()}
    files.update(extra or {})

    known_packages = set(files) | load_installed_names(errors, installed_path or settings.get().installed_path)
    others = other_database_packages(db_root.parent, db_root)

    packages: dict[str, dict] = {}
    for pkg, p in files.items():
        if verbose:
            print(f"Validating {pkg} -> {p.relative_to(db_root) if p.is_relative_to(db_root) else p}")
        data = validate_item(pkg, p, known_packages, errors, warnings, verbose=verbose, other_packages=others)
        if data is not None:
            packages[pkg] = data

    # the documented example must stay a valid package too
    example = db_root / "item_example.json"
    if example.exists():
        validate_item(example.stem, example, known_packages, errors, warnings, verbose=verbose,
                      other_packages=others)

    for cycle in find_required_cycles(packages):
        errors.append(f"[deps] required dependency cycle: {' -> '.join(cycle)}")

    validate_named_options(packages, errors)

    import kernel
    menus = kernel.check_table(db_root, known_packages, errors, warnings)
    for pkg, data in packages.items():
        if "kernel" in data:
            names = set(package_options.definitions(data)) | set(package_options.STANDARD)
            kernel.check_groups(f"[{pkg}] kernel", data["kernel"], menus, names, known_packages, errors, warnings)

    validate_groups(known_packages, errors, warnings, others, db_root / "groups.json")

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
    return errors, warnings


def main() -> int:
    args = sys.argv[1:]
    verbose = any(a in ("-v", "--verbose") for a in args)
    strict = "--strict" in args
    no_optional = "--no-optional" in args
    summary = "--summary" in args
    installed_path = settings.get().installed_path
    if "--installed" in args:
        i = args.index("--installed")
        if i + 1 >= len(args):
            print("error: --installed needs a file", file=sys.stderr)
            return 2
        installed_path = Path(args[i + 1])
        if not installed_path.is_file():
            print(f"error: {installed_path} does not exist", file=sys.stderr)
            return 1

    errors, warnings = check_database(settings.get().db_root, installed_path, verbose=verbose)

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
