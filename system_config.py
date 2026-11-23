#!/usr/bin/env python3
"""The system's build choices, kept in one file instead of in the packages:
system.toml next to this script (SOL_PKG_CONFIG=FILE reads another file, and
--no-config in deps.py and runner.py ignores it).

    [defaults]                  # for every package
    with = ["vala"]             # optional dependencies to pull in wherever they are listed
    without = ["sphinx"]        # recommended dependencies never to pull in
    optional = false            # run [optional] steps (mostly extra documentation)
    skip_tests = false          # leave out [test] steps

    [packages.ffmpeg]           # for one package; overrides [defaults]
    with = ["zimg"]             # its optional dependencies to pull in
    without = []                # its recommended dependencies to leave out
    optional = true
    skip_tests = true
    reason = "why: shown with the plan and kept in the install record"

`with`/`without` add to what --with/--without/--no-recommended give on the
command line, and --optional/--skip-tests add to `optional`/`skip_tests` (they
can't switch the file's choices off; --no-config ignores the file). Install
records keep what the file decided for a build ("config").

Usage:
    system_config.py PKG... [--installed FILE]
        each package's dependencies with the book's remark on each, which are
        installed, what system.toml decides for them, and its optional and test
        steps: what there is to choose, before installing
    system_config.py [--installed FILE]
        what system.toml sets, checked against install_db
"""
import os
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from validate_db import (DB_ROOT, INSTALLED_PATH, PACKAGE_NAME_RE, JSONLoadError, conditional_tag,
                         load_index, load_json, parse_step)

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = Path(os.environ.get("SOL_PKG_CONFIG", ROOT / "system.toml"))

# key: (type, applies to [defaults], applies to [packages.X])
KEYS = {
    "with": (list, True, True),
    "without": (list, True, True),
    "optional": (bool, True, True),
    "skip_tests": (bool, True, True),
    "reason": (str, False, True),
}


class ConfigError(Exception):
    pass


@dataclass
class SystemConfig:
    defaults: dict = field(default_factory=dict)
    packages: dict = field(default_factory=dict)
    path: Path | None = None   # None: no file (or --no-config)

    def _pkg(self, name: str) -> dict:
        return self.packages.get(name, {})

    def with_for(self, name: str) -> set[str]:
        """Optional dependencies of name to pull in."""
        return set(self.defaults.get("with", [])) | set(self._pkg(name).get("with", []))

    def without_for(self, name: str) -> set[str]:
        """Recommended dependencies of name to leave out."""
        return set(self.defaults.get("without", [])) | set(self._pkg(name).get("without", []))

    def optional_steps(self, name: str) -> bool:
        return self._pkg(name).get("optional", self.defaults.get("optional", False))

    def skip_tests(self, name: str) -> bool:
        return self._pkg(name).get("skip_tests", self.defaults.get("skip_tests", False))

    def reason(self, name: str) -> str | None:
        return self._pkg(name).get("reason")

    def where(self, name: str, key: str, value=None) -> str:
        """Which table sets key (or puts value in a list key), for messages."""
        p = self._pkg(name)
        if key in p and (value is None or value in p[key]):
            return f"[packages.{name}]"
        return "[defaults]"

    def record(self, name: str) -> dict:
        """What the file decides for name, for its install record ({} if nothing)."""
        rec = {}
        for key, val in (("with", sorted(self.with_for(name))), ("without", sorted(self.without_for(name))),
                         ("optional", self.optional_steps(name)), ("skip_tests", self.skip_tests(name)),
                         ("reason", self.reason(name))):
            if val:
                rec[key] = val
        return rec


def structure_errors(data: dict) -> list[str]:
    """Wrong tables, keys or types (the file is unusable with any of these)."""
    errors = []
    for top in data:
        if top not in ("defaults", "packages"):
            errors.append(f"unknown table [{top}] (only [defaults] and [packages.NAME])")

    def check_table(where: str, table, in_defaults: bool) -> None:
        if not isinstance(table, dict):
            errors.append(f"{where} must be a table")
            return
        for key, value in table.items():
            if key not in KEYS or not KEYS[key][1 if in_defaults else 2]:
                errors.append(f"{where}: unknown key '{key}'")
                continue
            t = KEYS[key][0]
            if not isinstance(value, t):
                errors.append(f"{where}: '{key}' must be a {'list of package names' if t is list else t.__name__}")
            elif t is list:
                for v in value:
                    if not isinstance(v, str) or not PACKAGE_NAME_RE.match(v):
                        errors.append(f"{where}: '{key}' has '{v}', which is not a package name")

    check_table("[defaults]", data.get("defaults", {}), True)
    packages = data.get("packages", {})
    if not isinstance(packages, dict):
        errors.append("[packages] must hold one table per package: [packages.NAME]")
    else:
        for name, table in packages.items():
            if not PACKAGE_NAME_RE.match(name):
                errors.append(f"[packages.{name}]: '{name}' is not a package name")
            check_table(f"[packages.{name}]", table, False)
    return errors


def load(path: Path | None = None, enabled: bool = True) -> SystemConfig:
    """The config; empty if disabled or there is no file. ConfigError if it can't be used."""
    if not enabled:
        return SystemConfig()
    path = path or CONFIG_PATH
    if not path.is_file():
        return SystemConfig()
    try:
        with path.open("rb") as f:
            data = tomllib.load(f)
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"{path}: {e}") from None
    errors = structure_errors(data)
    if errors:
        raise ConfigError(f"{path}:\n  " + "\n  ".join(errors))
    return SystemConfig(data.get("defaults", {}), data.get("packages", {}), path)


def check(cfg: SystemConfig, metas: dict[str, dict]) -> tuple[list[str], list[str]]:
    """Choices that can't work (errors) or do nothing (warnings), against the
    packages' meta blocks (name -> meta)."""
    errors, warnings = [], []
    optional_anywhere = {d for m in metas.values() for d in m["dependencies"].get("optional", [])}
    recommended_anywhere = {d for m in metas.values() for d in m["dependencies"].get("recommended", [])}
    for d in cfg.defaults.get("with", []):
        if d not in metas:
            warnings.append(f"[defaults] with: '{d}' is not in install_db; plans that pull it in will "
                            "report it missing")
        elif d not in optional_anywhere:
            warnings.append(f"[defaults] with: no package lists '{d}' as optional; it has no effect")
    for d in cfg.defaults.get("without", []):
        if d not in recommended_anywhere:
            warnings.append(f"[defaults] without: no package recommends '{d}'; it has no effect")
    for name, table in cfg.packages.items():
        where = f"[packages.{name}]"
        if name not in metas:
            warnings.append(f"{where}: '{name}' is not in install_db")
            continue
        deps = metas[name]["dependencies"]
        for d in table.get("with", []):
            if d in deps.get("required", []) or d in deps.get("recommended", []):
                kind = "required" if d in deps.get("required", []) else "recommended"
                warnings.append(f"{where} with: '{d}' is already {kind}; it has no effect")
            elif d not in deps.get("optional", []):
                warnings.append(f"{where} with: '{d}' is not one of {name}'s optional dependencies; "
                                "it has no effect")
            elif d not in metas:
                warnings.append(f"{where} with: '{d}' is not in install_db; plans for {name} will "
                                "report it missing")
        for d in table.get("without", []):
            if d in deps.get("required", []):
                errors.append(f"{where} without: '{d}' is required by {name} and can't be left out")
            elif d not in deps.get("recommended", []):
                warnings.append(f"{where} without: '{d}' is not one of {name}'s recommended dependencies; "
                                "it has no effect")
    return errors, warnings


# ---------------------------------------------------------------- choices command

def _installed(path: Path) -> dict:
    if not path.is_file():
        return {}
    return load_json(path).get("installed_packages", {})


def show_choices(name: str, data: dict, cfg: SystemConfig, installed: dict) -> None:
    meta = data["meta"]
    deps, notes = meta["dependencies"], meta.get("dependency_notes", {})
    runtime = set(deps.get("runtime", []))
    have = installed.get(name, {}).get("version")
    print(f"{name} {meta['version']}" + (f"  (installed: {have})" if have else ""))
    if cfg.reason(name):
        print(f"  system.toml: {cfg.reason(name)}")
    with_, without = cfg.with_for(name), cfg.without_for(name)
    width = max((len(d) for k in ("required", "recommended", "optional") for d in deps.get(k, [])), default=0)
    for kind in ("required", "recommended", "optional"):
        for i, d in enumerate(deps.get(kind, [])):
            if d in installed:
                status = "installed"
            elif kind == "recommended" and d in without:
                status = f"left out: {cfg.where(name, 'without', d)}"
            elif kind == "optional" and d in with_:
                status = f"pulled in: {cfg.where(name, 'with', d)}"
            elif kind == "optional":
                status = "-"
            else:
                status = "pulled in"
            remark = notes.get(d, "")
            if d in runtime and "runtime" not in remark.lower():
                remark = f"runtime{'; ' + remark if remark else ''}"
            label = kind if i == 0 else ""
            print(f"  {label:<12} {d:<{width}}  {status:<28} {remark}".rstrip())
    steps = [parse_step(s) for s in data["installation"]]
    optional = [s for s in steps if s and "optional" in s[1]]
    tests = [s for s in steps if s and "test" in s[1]]
    conds = sorted({t for s in steps if s for t in s[1] if conditional_tag(t)})
    if optional:
        on = cfg.optional_steps(name)
        print(f"  steps        {len(optional)} [optional]: {'on' if on else 'off'}"
              + (f" ({cfg.where(name, 'optional')})" if on else " (on with --optional or optional = true)"))
    if tests:
        off = cfg.skip_tests(name)
        print(f"  {'' if optional else 'steps':<12} {len(tests)} [test]: {'skipped' if off else 'run'}"
              + (f" ({cfg.where(name, 'skip_tests')})" if off else ""))
    if conds:
        print(f"  {'' if optional or tests else 'steps':<12} depend on what is installed: {', '.join(conds)}")


def main(argv: list[str]) -> int:
    installed_path = INSTALLED_PATH
    names = []
    it = iter(argv)
    for a in it:
        if a in ("-h", "--help"):
            print(__doc__)
            return 0
        if a == "--installed":
            installed_path = Path(next(it, "") or sys.exit("--installed needs a file"))
        elif a.startswith("-"):
            print(f"error: unknown option {a}", file=sys.stderr)
            return 2
        else:
            names.append(a)
    try:
        cfg = load()
    except ConfigError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    index = load_index()
    installed = _installed(installed_path)
    if not names:
        if cfg.path is None:
            print(f"No {CONFIG_PATH} (nothing is decided there; see 'system_config.py --help').")
            return 0
        metas = {}
        for n, rel in index.items():
            try:
                metas[n] = load_json(DB_ROOT / rel)["meta"]
            except (JSONLoadError, KeyError):
                pass
        print(f"{cfg.path}:")
        for key in ("with", "without", "optional", "skip_tests"):
            if key in cfg.defaults:
                print(f"  [defaults] {key} = {cfg.defaults[key]}")
        for n, table in sorted(cfg.packages.items()):
            print(f"  [packages.{n}] " + ", ".join(f"{k} = {v}" for k, v in table.items() if k != "reason"))
        errors, warnings = check(cfg, metas)
        for w in warnings:
            print(f"warning: {w}")
        for e in errors:
            print(f"error: {e}")
        return 1 if errors else 0
    status = 0
    for i, name in enumerate(names):
        if name not in index:
            print(f"error: {name} is not in install_db", file=sys.stderr)
            status = 1
            continue
        if i:
            print()
        show_choices(name, load_json(DB_ROOT / index[name]), cfg, installed)
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
