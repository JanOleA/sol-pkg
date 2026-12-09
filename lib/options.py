"""Package options: the choices the book offers for a package, kept in its file.

    "options": {
        "wallpaper": {
            "description": "the GNOME wallpaper portal",   # why you'd want it (from the book)
            "needs": ["gnome-desktop"],                    # dependencies it takes ("PKG:OPT":
                                                           # PKG built with its option OPT on)
            "on": "-D wallpaper=enabled",                  # text for {opt:wallpaper} when on
            "off": "-D wallpaper=disabled",                # ... and when off
            "default": false                               # optional; see below
        }
    }

Steps use an option in two ways:
    "user[opt:docs]: make docs"                 runs only when docs is on
    "user[opt-not:wallpaper]: ..."              runs only when it is off
    "user: meson setup .. {opt:wallpaper}"      the option's on/off text
A download with "option": "docs" is only needed when docs is on.

Two options exist in every package without being defined: `docs` (build and
install extra documentation) and `tests` (extra test suites: very long ones,
or ones that fetch data or modules from the network; their steps also carry
[test], so --skip-tests leaves them out). Both are off unless asked for.

Whether an option is on, first match wins:
    1. the command line: --opt NAME / --opt NAME=off (the requested package),
       --optional (every option of it on);
    2. system.toml: [packages.PKG] options, then [defaults] options;
    3. the option's "default";
    4. with "needs": on when everything it needs is installed and not left out
       for this package (system.toml `without`, --without); so leaving out a
       dependency turns its switch off, and `with` turns it on. A need
       "appstream:qt" is a package built with one of its options on (plasma-all's
       discover needs AppStream built with Qt): its install record says so;
       one that doesn't record options (installed before they existed, or by
       hand) counts as built with it;
    5. off.
An option switched on (by 1 or 2) pulls in what it needs; one switched off
leaves its recommended and optional needs out of the plan.
"""
import re

from packages import group_of
from steps import parse_step

STANDARD = {
    "docs": "build and install extra documentation",
    "tests": "extra test suites: very long, or fetching test data or modules from the network",
}
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
TAG_RE = re.compile(r"^opt(-not)?:(.+)$")
PLACEHOLDER_RE = re.compile(r"(?<!\$)\{opt:([^}]*)\}")
DEF_KEYS = {"description": str, "needs": list, "on": str, "off": str, "default": bool}


def need_package(need: str) -> str:
    """'appstream:qt' -> 'appstream' (the package an option needs)."""
    return need.partition(":")[0]


def unmet(needs: list[str], installed, left_out: set[str]) -> list[str]:
    """Why these needs aren't met ([] if they are). installed: names, or the
    installed_packages records, which also tell which options a package was built with."""
    out = []
    for n in needs:
        pkg, _, opt = n.partition(":")
        if pkg in left_out:
            out.append(f"{pkg} left out")
        elif pkg not in installed:
            out.append(f"{pkg} not installed")
        elif opt and isinstance(installed, dict):
            built = (installed[pkg].get("installed") or {}).get("options")
            if built is not None and not built.get(opt):
                out.append(f"{pkg} built without {opt}")
    return out


def option_tag(tag: str) -> tuple[bool, str] | None:
    """'opt:NAME' -> (True, NAME), 'opt-not:NAME' -> (False, NAME), else None."""
    m = TAG_RE.match(tag)
    return (m.group(1) is None, m.group(2)) if m else None


def definitions(data: dict) -> dict[str, dict]:
    """The package's options: its own, plus docs/tests where its steps or
    downloads use them."""
    defs = dict(data.get("options") or {})
    used = used_names(data)
    for std, desc in STANDARD.items():
        if std in used and std not in defs:
            defs[std] = {"description": desc}
    return defs


def used_names(data: dict) -> set[str]:
    """Option names the steps (tags, placeholders) and downloads refer to."""
    import components
    names = components.option_names(data)
    for cmd in components.step_strings(data):
        step = parse_step(cmd) if isinstance(cmd, str) else None
        if not step:
            continue
        for t in step[1]:
            if (ot := option_tag(t)):
                names.add(ot[1])
        names.update(PLACEHOLDER_RE.findall(step[2]))
    for item in data.get("download", []):
        if isinstance(item, dict) and isinstance(item.get("option"), str):
            names.add(item["option"])
    return names


def explicit(defs: dict, pkg: str, cfg=None, cli: dict[str, bool] | None = None,
             cli_all: bool = False, required: dict[str, str] | None = None) -> dict[str, tuple[bool, str]]:
    """Options decided by the command line or system.toml: name -> (on, why).
    required: options another package's option needs on (deps.py: plasma-all's
    discover needs appstream:qt), option -> who needs it."""
    out = {}
    for name in defs:
        if cli and name in cli:
            out[name] = (cli[name], "command line")
        elif required and name in required:
            out[name] = (True, f"needed by {required[name]}")
        elif cli_all:
            out[name] = (True, "--optional")
        elif cfg is not None and (v := cfg.option(pkg, name)) is not None:
            out[name] = (v, f"{cfg.path.name if cfg.path else 'system.toml'} {cfg.where(pkg, 'options', name)}")
    return out


def decide(data: dict, pkg: str, installed: set[str], cfg=None, cli: dict[str, bool] | None = None,
           cli_all: bool = False, without: frozenset[str] = frozenset()) -> dict[str, tuple[bool, str]]:
    """Every option of the package: name -> (on, why)."""
    defs = definitions(data)
    out = explicit(defs, pkg, cfg, cli, cli_all)
    left_out = set(without) | (cfg.without_for(pkg) if cfg is not None else set())
    for name, (on, why) in list(out.items()):
        problems = unmet(defs[name].get("needs", []), installed, set()) if on else []
        if problems:  # switched on anyway: say what is missing (the plan may still install it)
            out[name] = (on, f"{why}; but {', '.join(problems)}")
    for name, d in defs.items():
        if name in out:
            continue
        if "default" in d:
            out[name] = (d["default"], "default")
        elif d.get("needs"):
            problems = unmet(d["needs"], installed, left_out)
            if problems:
                out[name] = (False, ", ".join(problems))
            else:
                out[name] = (True, f"{', '.join(d['needs'])} installed".replace(":", " with "))
        else:
            out[name] = (False, "default")
    return out


def fill(body: str, values: dict[str, tuple[bool, str]], defs: dict) -> str:
    """{opt:NAME} -> the option's on or off text."""
    return PLACEHOLDER_RE.sub(lambda m: defs.get(m.group(1), {}).get(
        "on" if values.get(m.group(1), (False,))[0] else "off", ""), body)


def check(pkg: str, data: dict, errors: list[str], warnings: list[str]) -> None:
    """The validator's checks of a package's options and of the steps using them."""
    raw = data.get("options")
    if raw is not None and not isinstance(raw, dict):
        errors.append(f"[{pkg}] options must be an object")
        return
    raw = raw or {}
    deps = data.get("meta", {}).get("dependencies", {}) if isinstance(data.get("meta"), dict) else {}
    listed = {d for k in ("required", "recommended", "optional") for d in (deps.get(k) or [])}
    for name, d in raw.items():
        where = f"[{pkg}] options.{name}"
        if not NAME_RE.match(name):
            errors.append(f"{where}: option names are lowercase letters, digits and '-'")
        if not isinstance(d, dict):
            errors.append(f"{where} must be an object")
            continue
        for k, v in d.items():
            if k not in DEF_KEYS:
                errors.append(f"{where}: unknown key '{k}' (allowed: {', '.join(DEF_KEYS)})")
            elif not isinstance(v, DEF_KEYS[k]):
                errors.append(f"{where}.{k} must be a {DEF_KEYS[k].__name__}")
        if not isinstance(d.get("description"), str) or not d["description"].strip():
            errors.append(f"{where}: needs a description (why you'd want it; the book's reason)")
        for n in d.get("needs", []) if isinstance(d.get("needs"), list) else []:
            if not isinstance(n, str) or n.count(":") > 1 or n.endswith(":"):
                errors.append(f"{where}.needs: '{n}' is a package name, or PKG:OPTION")
                continue
            if ":" in n and not NAME_RE.match(n.partition(":")[2]):
                errors.append(f"{where}.needs: '{n.partition(':')[2]}' is not an option name")
            n = need_package(n)
            if n not in listed:
                errors.append(f"{where}.needs: '{n}' is not one of {pkg}'s dependencies")
            elif n in (deps.get("required") or []) and n not in group_of(deps):
                warnings.append(f"{where}.needs: '{n}' is required anyway; the option is always on")
        if name in STANDARD and d.get("needs") and d.get("default") is not False:
            # with needs and no default it would be on whenever they are installed
            errors.append(f"{where}: {name} is off unless switched on; give it \"default\": false "
                          f"(a {name} option that should follow what is installed needs another name)")
    defs = definitions(data)
    used = used_names(data)
    for name in sorted(used - set(defs)):
        errors.append(f"[{pkg}] option '{name}' is used but not defined in \"options\"")
    for name in sorted(set(raw) - used):
        warnings.append(f"[{pkg}] options.{name} is not used by any step or download")
    import components
    for i, cmd in enumerate(components.step_strings(data)):
        step = parse_step(cmd) if isinstance(cmd, str) else None
        if not step:
            continue
        tags = step[1]
        if "opt:tests" in tags and "test" not in tags:
            errors.append(f"[{pkg}] installation[{i}]: [opt:tests] steps must also be [test], "
                          "so --skip-tests leaves them out")
        for name in PLACEHOLDER_RE.findall(step[2]):
            d = defs.get(name, {})
            if name in defs and "on" not in d and "off" not in d:
                errors.append(f"[{pkg}] installation[{i}]: {{opt:{name}}} needs \"on\" and/or \"off\" "
                              f"text in options.{name}")
