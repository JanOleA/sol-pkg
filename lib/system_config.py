#!/usr/bin/env python3
"""The system's build choices, kept in one file instead of in the packages:
/etc/sol-pkg/system.toml (system.toml in the sol-pkg directory, above lib/, when /etc has none;
system.toml.example is a start), or the file another package database's
settings.json names ("config": "lfs.toml" for lfs_db); SOL_PKG_CONFIG=FILE reads
another file, and --no-config in deps.py and runner.py ignores it.

    [defaults]                  # for every package
    with = ["vala"]             # optional dependencies to pull in wherever they are listed
    without = ["sphinx"]        # recommended dependencies never to pull in
    options = { docs = true }   # package options (options.py) on or off wherever they exist
    skip_tests = false          # leave out [test] steps

    [settings]                  # values steps use as {setting:NAME}: a string, or a
    timezone = "Europe/Oslo"    # list of strings (put in the step space-separated);
    extra_locales = ["nb_NO.UTF-8"]   # lfs_db's glibc, groff, ... use these

    [packages.ffmpeg]           # for one package; overrides [defaults]
    with = ["zimg"]             # its optional dependencies to pull in
    without = []                # its recommended dependencies to leave out
    options = { zimg = true, docs = false }
    skip_tests = true
    reason = "why: shown with the plan and kept in the install record"

`with`/`without` add to what --with/--without/--no-recommended give on the
command line; --opt NAME[=off] and --optional override `options` for the
requested package, and --skip-tests adds to `skip_tests` (--no-config ignores
the file). Install records keep what the file decided for a build ("config").

Usage:
    system_config.py PKG... [--installed FILE]
        each package's dependencies with the book's remark on each, which are
        installed, what system.toml decides for them, and its optional and test
        steps: what there is to choose, before installing
    system_config.py [--installed FILE]
        what system.toml sets, checked against install_db
"""
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

import options as package_options
from options import NAME_RE as OPTION_NAME_RE
from packages import PACKAGE_NAME_RE, JSONLoadError, group_of, load_index, load_json, one_of_groups
import settings
import step_settings
from steps import conditional_tag, parse_step

# key: (type, applies to [defaults], applies to [packages.X])
KEYS = {
    "with": (list, True, True),
    "without": (list, True, True),
    "options": (dict, True, True),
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
    settings: dict = field(default_factory=dict)  # [settings]: NAME -> str or list of str

    def _pkg(self, name: str) -> dict:
        return self.packages.get(name, {})

    def with_for(self, name: str) -> set[str]:
        """Optional dependencies of name to pull in."""
        return set(self.defaults.get("with", [])) | set(self._pkg(name).get("with", []))

    def without_for(self, name: str) -> set[str]:
        """Recommended dependencies of name to leave out."""
        return set(self.defaults.get("without", [])) | set(self._pkg(name).get("without", []))

    def option(self, name: str, opt: str) -> bool | None:
        """Whether the file switches package option opt of name on or off (None: it doesn't say)."""
        for table in (self._pkg(name), self.defaults):
            if opt in table.get("options", {}):
                return table["options"][opt]
        return None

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
        options = {**self.defaults.get("options", {}), **self._pkg(name).get("options", {})}
        for key, val in (("with", sorted(self.with_for(name))), ("without", sorted(self.without_for(name))),
                         ("options", options), ("skip_tests", self.skip_tests(name)),
                         ("reason", self.reason(name))):
            if val:
                rec[key] = val
        return rec


def show_settings(data: dict, cfg: SystemConfig) -> None:
    """The settings ({setting:NAME}) the package's steps use: value, and where it comes from."""
    used = step_settings.used_names(data)
    if not used:
        return
    defs = data.get("settings") or {}
    defaults = step_settings.defaults(data)
    fmt = lambda v: " ".join(v) if isinstance(v, list) else v
    rows = []
    for n in sorted(used):
        if n in cfg.settings:
            state = f"{fmt(cfg.settings[n])!r} ({cfg.path.name if cfg.path else 'system.toml'} [settings])"
        elif n in defaults:
            state = f"{fmt(defaults[n])!r} (default)"
        else:
            state = "not set: steps that use it stop"
        rows.append((n, state, defs.get(n, {}).get("description", "")))
    nw, sw = max(len(r[0]) for r in rows), max(len(r[1]) for r in rows)
    for i, (n, state, desc) in enumerate(rows):
        print(f"  {'settings' if i == 0 else '':<12} {n:<{nw}}  {state:<{sw}}  {desc}".rstrip())
    print(f"  {'':<12} set with [settings] NAME = \"VALUE\" in {cfg.path.name if cfg.path else 'system.toml'}, "
          "or --set NAME=VALUE")


def structure_errors(data: dict) -> list[str]:
    """Wrong tables, keys or types (the file is unusable with any of these)."""
    errors = []
    for top in data:
        if top not in ("defaults", "packages", "settings"):
            errors.append(f"unknown table [{top}] (only [defaults], [settings] and [packages.NAME])")
    for name, value in (data.get("settings") or {}).items():
        if not OPTION_NAME_RE.match(name.replace("_", "-")):
            errors.append(f"[settings]: '{name}' is not a setting name (lowercase letters, digits, _ and -)")
        if not (isinstance(value, str) or isinstance(value, list) and all(isinstance(v, str) for v in value)):
            errors.append(f"[settings]: '{name}' must be a string or a list of strings")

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
            elif key == "options":
                for o, on in value.items():
                    if not OPTION_NAME_RE.match(o) or not isinstance(on, bool):
                        errors.append(f"{where}: options must be NAME = true/false, got '{o} = {on!r}'")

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
    path = path or settings.get().config_path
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
    return SystemConfig(data.get("defaults", {}), data.get("packages", {}), path, data.get("settings", {}))


def check(cfg: SystemConfig, packages: dict[str, dict]) -> tuple[list[str], list[str]]:
    """Choices that can't work (errors) or do nothing (warnings), against the
    packages (name -> package data)."""
    errors, warnings = [], []
    metas = {n: d["meta"] for n, d in packages.items() if isinstance(d.get("meta"), dict)}
    defs = {n: package_options.definitions(d) for n, d in packages.items()}
    for o in cfg.defaults.get("options", {}):
        if not any(o in x for x in defs.values()):
            warnings.append(f"[defaults] options: no package has an option '{o}'; it has no effect")
    optional_anywhere = {d for m in metas.values() for d in m["dependencies"].get("optional", [])}
    recommended_anywhere = {d for m in metas.values() for d in m["dependencies"].get("recommended", [])}
    for d in cfg.defaults.get("with", []):
        if d not in metas:
            warnings.append(f"[defaults] with: '{d}' is not in {settings.get().db_label}; plans that pull it in will "
                            "report it missing")
        elif d not in optional_anywhere:
            warnings.append(f"[defaults] with: no package lists '{d}' as optional; it has no effect")
    for d in cfg.defaults.get("without", []):
        if d not in recommended_anywhere:
            warnings.append(f"[defaults] without: no package recommends '{d}'; it has no effect")
    for name, table in cfg.packages.items():
        where = f"[packages.{name}]"
        if name not in metas:
            warnings.append(f"{where}: '{name}' is not in {settings.get().db_label}")
            continue
        deps = metas[name]["dependencies"]
        groups = group_of(deps)
        for o in table.get("options", {}):
            if o not in defs.get(name, {}):
                known = ", ".join(sorted(defs.get(name, {}))) or "none"
                warnings.append(f"{where} options: {name} has no option '{o}' (its options: {known})")
        for d in table.get("with", []):
            if d in groups and d not in deps.get("optional", []):
                pass  # picks d among its alternatives
            elif d in deps.get("required", []) or d in deps.get("recommended", []):
                kind = "required" if d in deps.get("required", []) else "recommended"
                warnings.append(f"{where} with: '{d}' is already {kind}; it has no effect")
            elif d not in deps.get("optional", []):
                warnings.append(f"{where} with: '{d}' is not one of {name}'s optional dependencies; "
                                "it has no effect")
            elif d not in metas:
                warnings.append(f"{where} with: '{d}' is not in {settings.get().db_label}; plans for {name} will "
                                "report it missing")
        for d in table.get("without", []):
            if d in groups and any(a not in table.get("without", []) for a in groups[d]):
                pass  # another alternative will do
            elif d in deps.get("required", []):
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
    # the alternative each required/recommended one_of group gets: the one a plan
    # building name today picks (deps.py), with why, so it is the same as in
    # `sol-pkg deps` and `install --with-deps`. Not installed, for the plan: an
    # installed package's build dependencies aren't looked at
    picks = {}
    if one_of_groups(deps):
        import deps as planner  # here: deps is name's dependencies
        others = {n: e for n, e in installed.items() if n != name}
        plan = planner.resolve([name], others, config=cfg)
        for group, chosen, why in plan.alternatives.get(name, []):
            for d in group:  # one package may be in two groups (scenefx: Mesa for GBM and OpenGL)
                was_chosen, alts, was_why = picks.get(d, (False, "", ""))
                picks[d] = (was_chosen or d in chosen, f"{alts}, {'/'.join(group)}" if alts else "/".join(group),
                            was_why or (why if d in chosen else ""))
    width = max((len(d) for k in ("required", "recommended", "optional") for d in deps.get(k, [])), default=0)
    for kind in ("required", "recommended", "optional"):
        for i, d in enumerate(deps.get(kind, [])):
            remark = notes.get(d, "")
            if d in picks:
                chosen, alts, why = picks[d]
                status = (("installed" if d in installed else "pulled in") if chosen else "-") + f" (one of {alts})"
                if chosen:
                    remark = f"{why}{'; ' + remark if remark else ''}"
            elif d in installed:
                status = "installed"
            elif kind == "recommended" and d in without:
                status = f"left out: {cfg.where(name, 'without', d)}"
            elif kind == "optional" and d in with_:
                status = f"pulled in: {cfg.where(name, 'with', d)}"
            elif kind == "optional":
                status = "-"
            else:
                status = "pulled in"
            if d in runtime and "runtime" not in remark.lower():
                remark = f"runtime{'; ' + remark if remark else ''}"
            need = (meta.get("dependency_options") or {}).get(d, [])
            if need:
                remark = f"built with its option {', '.join(need)} on{'; ' + remark if remark else ''}"
                built = (installed.get(d, {}).get("installed") or {}).get("options")
                lacking = [o for o in need if built is not None and not built.get(o)]
                if d in installed and lacking:
                    status = f"installed without {', '.join(lacking)}: rebuilt"
            label = kind if i == 0 else ""
            print(f"  {label:<12} {d:<{width}}  {status:<28} {remark}".rstrip())
    steps = [parse_step(s) for s in data["installation"]]
    defs = package_options.definitions(data)
    if defs:
        values = package_options.decide(data, name, installed, cfg)
        uses = {}
        for s in steps:
            if not s:
                continue
            for t in s[1]:
                if (ot := package_options.option_tag(t)):
                    uses.setdefault(ot[1], [0, 0])[0] += 1
            for o in package_options.PLACEHOLDER_RE.findall(s[2]):
                uses.setdefault(o, [0, 0])[1] += 1
        ow = max(len(o) for o in defs)
        sw = max(len(f"{'on' if v[0] else 'off'} ({v[1]})") for v in values.values())
        for i, (o, d) in enumerate(sorted(defs.items())):
            on, why = values[o]
            n_steps, n_switch = uses.get(o, [0, 0])
            what = ", ".join(x for x in (f"{n_steps} step{'s' if n_steps != 1 else ''}" if n_steps else "",
                                          "build switch" if n_switch else "") if x)
            state = f"{'on' if on else 'off'} ({why})"
            print(f"  {'options' if i == 0 else '':<12} {o:<{ow}}  {state:<{sw}}  {d.get('description', '')}"
                  + (f" [{what}]" if what else "") + (f"; needs {', '.join(d['needs'])}" if d.get("needs") else ""))
        print(f"  {'':<12} switch with --opt NAME / --opt NAME=off, or options = {{ NAME = true }} in system.toml")
    show_settings(data, cfg)
    tests = [s for s in steps if s and "test" in s[1]]
    conds = sorted({t for s in steps if s for t in s[1] if conditional_tag(t)})
    if tests:
        off = cfg.skip_tests(name)
        print(f"  {'tests':<12} {len(tests)} [test] step{'s' if len(tests) != 1 else ''}: "
              + (f"skipped ({cfg.where(name, 'skip_tests')})" if off else "run (--skip-tests leaves them out)"))
    if conds:
        print(f"  {'if:':<12} steps that depend on what is installed: {', '.join(conds)}")

def main(argv: list[str]) -> int:
    installed_path = settings.get().installed_path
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
            print(f"No {settings.get().config_path} (nothing is decided there; see 'system_config.py --help').")
            return 0
        packages = {}
        for n, rel in index.items():
            try:
                packages[n] = load_json(settings.get().db_root / rel)
            except JSONLoadError:
                pass
        print(f"{cfg.path}:")
        for key in ("with", "without", "options", "skip_tests"):
            if key in cfg.defaults:
                print(f"  [defaults] {key} = {cfg.defaults[key]}")
        for n, table in sorted(cfg.packages.items()):
            print(f"  [packages.{n}] " + ", ".join(f"{k} = {v}" for k, v in table.items() if k != "reason"))
        errors, warnings = check(cfg, packages)
        for w in warnings:
            print(f"warning: {w}")
        for e in errors:
            print(f"error: {e}")
        return 1 if errors else 0
    status = 0
    for i, name in enumerate(names):
        if name not in index:
            print(f"error: {name} is not in {settings.get().db_label}", file=sys.stderr)
            status = 1
            continue
        if i:
            print()
        show_choices(name, load_json(settings.get().db_root / index[name]), cfg, installed)
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
