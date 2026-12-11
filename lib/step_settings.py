"""Settings: values steps use as {setting:NAME}, which the book leaves to you
(the timezone, the hostname, the keymap).

A value comes from, first match wins:
    1. the command line: --set NAME=VALUE (for every package of the run);
    2. the config file's [settings] (system.toml; lfs.toml for lfs_db): a string,
       or a list of strings, which the step gets space-separated;
    3. the package's own default, in its file:

    "settings": {
        "hostname": {
            "description": "the computer's name (/etc/hostname)",   # what it's for
            "default": "lfs"                                       # a string or a list
        }
    }

A setting without any of these stops the step that uses it (and an install with
--with-deps checks its whole plan for that before it starts). A package may use
a setting without defining it (lfs_db's glibc: timezone), and then it has no
default. The value goes into the step as it is, without quoting.
"""
import re

SETTING_RE = re.compile(r"(?<!\$)\{setting:([a-z][a-z0-9_-]*)\}")
NAME_RE = re.compile(r"^[a-z][a-z0-9_-]*$")
DEF_KEYS = {"description": str, "default": (str, list)}


def defaults(data: dict) -> dict:
    """The package's defaults: NAME -> value."""
    defs = data.get("settings") or {}
    return {n: d["default"] for n, d in defs.items() if isinstance(d, dict) and "default" in d}


def values(data: dict, config_settings: dict) -> dict:
    """The settings the package's steps get: its defaults, overridden by the
    config's [settings] (which already holds --set)."""
    return {**defaults(data), **config_settings}


def used_names(data: dict) -> set[str]:
    """The settings the package's steps (its components' too) use."""
    import components
    return {n for cmd in components.step_strings(data) if isinstance(cmd, str)
            for n in SETTING_RE.findall(cmd)}


def parse_set_arg(value: str) -> tuple[str, str]:
    """--set hostname=vegalfs -> ("hostname", "vegalfs"). An empty value is a value."""
    name, eq, val = value.partition("=")
    if not eq:
        raise ValueError(f"--set {value}: use NAME=VALUE, e.g. --set hostname=lfs")
    if not NAME_RE.match(name):
        raise ValueError(f"--set {value}: '{name}' is not a setting name (lowercase letters, digits, _ and -)")
    return name, val


def check(pkg: str, data: dict, errors: list[str], warnings: list[str]) -> None:
    """The validator's checks of a package's "settings"."""
    raw = data.get("settings")
    if raw is None:
        return
    if not isinstance(raw, dict):
        errors.append(f"[{pkg}] settings must be an object")
        return
    used = used_names(data)
    for name, d in raw.items():
        where = f"[{pkg}] settings.{name}"
        if not NAME_RE.match(name):
            errors.append(f"{where}: setting names are lowercase letters, digits, '_' and '-'")
        if not isinstance(d, dict):
            errors.append(f"{where} must be an object")
            continue
        for k, v in d.items():
            if k not in DEF_KEYS:
                errors.append(f"{where}: unknown key '{k}' (allowed: {', '.join(DEF_KEYS)})")
        if not isinstance(d.get("description"), str) or not d["description"].strip():
            errors.append(f"{where}: needs a description (what the value is for)")
        if "default" in d:
            v = d["default"]
            if not (isinstance(v, str) or isinstance(v, list) and all(isinstance(x, str) for x in v)):
                errors.append(f"{where}.default must be a string or a list of strings")
        if name not in used:
            warnings.append(f"{where} is not used by any step")
