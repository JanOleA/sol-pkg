#!/usr/bin/env python3
import json
import sys
import re
from pathlib import Path

from generate_index import build_index

ROOT = Path(__file__).resolve().parent
DB_ROOT = ROOT / "install_db"
INDEX_PATH = DB_ROOT / "index.json"

REQUIRED_TOP_KEYS = {
    "download": list,
    "dl_size": (int, float),
    "inst_size": (int, float),
    "meta": dict,
    "installation": list,
}

REQUIRED_META_KEYS = {
    "version": str,
    "author": str,
    "license": str,
    "dependencies": dict,
}

REQUIRED_DEPS_KEYS = {
    "required": list,
    "recommended": list,
    "optional": list,
}

TRAILING_AND_RE = re.compile(r"\s&&\s*$")
# (?<!\$) so shell variables like ${foo} are not mistaken for placeholders
PLACEHOLDER_NAME_RE = re.compile(r"(?<!\$)\{([a-z_][a-z0-9_]*)\}")
ALLOWED_PLACEHOLDERS = {"nproc", "mem_gb", "build_jobs"}


class JSONLoadError(Exception):
    pass


def load_json(path: Path):
    try:
        return json.loads(path.read_text())
    except json.JSONDecodeError as e:
        raise JSONLoadError(f"JSON parse error in {path}: {e}")


ROLE_PREFIX_RE = re.compile(r"^(user|root):\s*(.*)$", re.IGNORECASE)


def _normalize_download_item(name: str, idx: int, item) -> tuple[list[str], dict] | None:
    """Only allow object form: {"urls": [...], "sums": {"md5sum"|"sha256sum": "…"}}"""
    if not isinstance(item, dict):
        raise ValueError(f"[{name}] download[{idx}] must be an object with 'urls' and 'sums'")
    urls = item.get("urls")
    if not isinstance(urls, list) or not urls or not all(isinstance(u, str) for u in urls):
        raise ValueError(f"[{name}] download[{idx}].urls must be a non-empty list of strings")
    sums = item.get("sums")
    if not isinstance(sums, dict):
        raise ValueError(f"[{name}] download[{idx}].sums must be an object containing checksums")
    if not any(k in sums for k in ("sha256sum", "md5sum")):
        raise ValueError(f"[{name}] download[{idx}].sums must contain at least one of: sha256sum, md5sum")
    return urls, sums


def validate_item(name: str, path: Path, verbose: bool = False) -> list[str]:
    errors: list[str] = []
    try:
        data = load_json(path)
    except JSONLoadError as e:
        return [f"[{name}] {e}"]
    if not isinstance(data, dict):
        return [f"[{name}] top level must be an object"]

    # top-level keys
    for k, t in REQUIRED_TOP_KEYS.items():
        if k not in data:
            errors.append(f"[{name}] Missing key: {k}")
        elif not isinstance(data[k], t):
            errors.append(f"[{name}] Key '{k}' has wrong type: {type(data[k]).__name__}, expected {t}")

    # download: enforce current object-based format only
    total_urls = 0
    if "download" in data and isinstance(data["download"], list):
        for i, item in enumerate(data["download"]):
            try:
                urls, sums = _normalize_download_item(name, i, item)
            except ValueError as e:
                errors.append(str(e))
                continue
            total_urls += len(urls)
    else:
        errors.append(f"[{name}] 'download' must be a list")
    # Disallow legacy top-level checksum field entirely
    if "md5sum" in data:
        errors.append(f"[{name}] top-level 'md5sum' is not allowed; use download[*].sums instead")
    # installation should be list[str] and no trailing && (after role prefix)
    if "installation" in data and isinstance(data["installation"], list):
        for i, cmd in enumerate(data["installation"]):
            if not isinstance(cmd, str):
                errors.append(f"[{name}] installation[{i}] must be a string command")
                continue
            m = ROLE_PREFIX_RE.match(cmd)
            cmd_body = m.group(2) if m else cmd
            if TRAILING_AND_RE.search(cmd_body):
                errors.append(f"[{name}] installation[{i}] ends with '&&' — combine with next command or remove")
    elif "installation" in data and not isinstance(data["installation"], list):
        errors.append(f"[{name}] 'installation' must be a list of commands")

    # optional_installation has same rules as installation, but is optional
    if "optional_installation" in data:
        if isinstance(data["optional_installation"], list):
            for i, cmd in enumerate(data["optional_installation"]):
                if not isinstance(cmd, str):
                    errors.append(f"[{name}] optional_installation[{i}] must be a string command")
                    continue
                m = ROLE_PREFIX_RE.match(cmd)
                cmd_body = m.group(2) if m else cmd
                if TRAILING_AND_RE.search(cmd_body):
                    errors.append(f"[{name}] optional_installation[{i}] ends with '&&' — combine with next command or remove")
        else:
            errors.append(f"[{name}] 'optional_installation' must be a list of commands if present")

    # meta block
    meta = data.get("meta", {})
    if isinstance(meta, dict):
        for k, t in REQUIRED_META_KEYS.items():
            if k not in meta:
                errors.append(f"[{name}] meta: missing key '{k}'")
            elif not isinstance(meta[k], t):
                errors.append(f"[{name}] meta.{k} wrong type: {type(meta[k]).__name__}, expected {t}")
        deps = meta.get("dependencies", {})
        if isinstance(deps, dict):
            for k, t in REQUIRED_DEPS_KEYS.items():
                if k not in deps:
                    errors.append(f"[{name}] meta.dependencies: missing key '{k}'")
                elif not isinstance(deps[k], t):
                    errors.append(f"[{name}] meta.dependencies.{k} wrong type: {type(deps[k]).__name__}, expected {t}")
    else:
        errors.append(f"[{name}] meta must be an object")

    # placeholders sanity check
    # Allow {build_jobs}, {nproc}, {mem_gb} in commands or notes
    for field in ("installation", "optional_installation", "notes"):
        val = data.get(field)
        if isinstance(val, list):
            for i, line in enumerate(val):
                if isinstance(line, str):
                    check_line = ROLE_PREFIX_RE.sub(r"\2", line)  # strip role prefix if present
                    for m in PLACEHOLDER_NAME_RE.finditer(check_line):
                        ph = m.group(1)
                        if ph not in ALLOWED_PLACEHOLDERS:
                            errors.append(f"[{name}] unknown placeholder '{{{ph}}}' in {field}[{i}]")

    if verbose:
        version = meta.get("version") if isinstance(meta, dict) else None
        steps = len(data.get("installation", [])) if isinstance(data.get("installation"), list) else 0
        opt_steps = len(data.get("optional_installation", [])) if isinstance(data.get("optional_installation"), list) else 0
        print(f"- {name}: version={version}, sources={len(data.get('download', []))}, mirrors={total_urls}, steps={steps}, optional_steps={opt_steps}")

    return errors


def main() -> int:
    verbose = any(a in ("-v", "--verbose") for a in sys.argv[1:])
    if not INDEX_PATH.exists():
        print(f"Missing index.json at {INDEX_PATH}")
        return 2
    try:
        index = load_json(INDEX_PATH)
    except JSONLoadError as e:
        print(e)
        return 2
    errors: list[str] = []

    # index should match the package files on disk (see generate_index.py)
    on_disk, dup_errors = build_index(DB_ROOT)
    errors.extend(f"[index] {e}" for e in dup_errors)
    for pkg in sorted(set(on_disk) - set(index)):
        errors.append(f"[index] {on_disk[pkg]} is not in index.json; run generate_index.py")

    # index should map name->relative path
    for pkg, rel in index.items():
        if pkg == "package_name":  # allow template/example entry
            continue
        p = DB_ROOT / rel
        if not p.exists():
            errors.append(f"[index] entry '{pkg}' points to missing file: {rel}")
            continue
        if verbose:
            print(f"Validating {pkg} -> {rel}")
        errors.extend(validate_item(pkg, p, verbose=verbose))

    if errors:
        print("Validation: FAIL\n")
        for e in errors:
            print("- " + e)
        print(f"\nTotal issues: {len(errors)}")
        return 1
    else:
        print("Validation: PASS")
        return 0


if __name__ == "__main__":
    sys.exit(main())
