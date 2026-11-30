"""Packages the book builds from a list of tarballs in one loop: x7lib, x7app,
x7font, x7legacy, xcb-utilities, frameworks6, plasma-all. One package file holds
the list, with each tarball's checksum, and the steps that build each one:

    "components": {
        "url": "https://www.x.org/pub/individual/lib/{file}",
        "file": "{name}-{version}.tar.xz",          # the default
        "steps": ["user: ./configure $XORG_CONFIG {args}",
                  "user: make -j{build_jobs}", "root: make install"],
        "list": [
            {"name": "xtrans", "version": "1.6.0", "md5sum": "..."},
            {"name": "libXt", "version": "1.3.1", "md5sum": "...",
             "args": "--with-appdefaultdir=/etc/X11/app-defaults"},
            {"name": "libpciaccess", "version": "0.19", "md5sum": "...",
             "steps": ["user: meson setup --prefix=$XORG_PREFIX build", "..."]},
            {"name": "breeze-icons", "md5sum": "...", "skip": "a package of its own"},
            {"name": "discover", "md5sum": "...", "option": "discover"}
        ]
    },
    "installation": ["root: ...", "root: {components}", "root: ..."]

The {components} step is where they are built, in list order (the book's order
matters). For each component the runner unpacks its tarball in SOURCES_DIR,
runs its steps there, and removes the tree again (unless --keep):
  * "version": the component's version; default: the package's.
  * "file": its tarball's name; "url": where it is downloaded from (x7legacy's
    are in different directories). Both may use {name}, {version} and {file}.
  * "steps": its own steps instead of the shared ones (the book's `case`
    statements: libpciaccess builds with meson, kapidox with pip).
  * "args": the text for {args} in the shared steps (default: nothing).
  * "skip": the reason it isn't built here (the book comments it out:
    breeze-icons has a page of its own). It is kept so bookdiff can compare the
    list with the book.
  * "option": only built when that package option is on (plasma-all's discover,
    which the book comments out because it needs AppStream built with Qt).
In the component steps, {version} is the component's version and {name} its
name; the other placeholders and tags work as in "installation".
"""
import re
from dataclasses import dataclass, field

from steps import parse_step

MARKER = "{components}"
DEFAULT_FILE = "{name}-{version}.tar.xz"
SET_KEYS = {"url": str, "file": str, "steps": list, "list": list}
COMPONENT_KEYS = {"name": str, "version": str, "file": str, "url": str, "md5sum": str, "sha256sum": str,
                  "args": str, "steps": list, "skip": str, "option": str}
PLACEHOLDERS = {"name", "args"}  # besides the usual ones; {version} is the component's
# the runner's own steps around each component's: unpack it / remove it
INTERNAL_RE = re.compile(r"^\{component-(start|end):([^}]+)\}$")


@dataclass
class Component:
    name: str
    version: str
    file: str
    url: str
    sums: dict
    steps: list[str] = field(default_factory=list)   # its own, or the shared ones
    args: str = ""
    skip: str | None = None
    option: str | None = None

    @property
    def full(self) -> str:
        return f"{self.name}-{self.version}"


def fill(text: str, c: "Component") -> str:
    """{name}, {version}, {file} and {args} of a component (not ${name} shell variables)."""
    values = {"name": c.name, "version": c.version, "file": c.file, "args": c.args}
    if not c.args:
        text = re.sub(r"[ \t]*(?<!\$)\{args\}", "", text)  # no trailing space where there are none
    return re.sub(r"(?<!\$)\{(name|version|file|args)\}", lambda m: values[m.group(1)], text)


def components(data: dict) -> list[Component]:
    """The package's components, skipped ones included ([] for an ordinary package).
    Expects a package that validates."""
    spec = data.get("components")
    if not isinstance(spec, dict):
        return []
    out = []
    for item in spec.get("list", []):
        c = Component(name=item["name"], version=item.get("version", data["meta"]["version"]), file="", url="",
                      sums={k: item[k] for k in ("md5sum", "sha256sum") if k in item},
                      args=item.get("args", ""), skip=item.get("skip"), option=item.get("option"))
        c.file = fill(item.get("file", spec.get("file", DEFAULT_FILE)), c)
        c.url = fill(item.get("url", spec["url"]), c)
        c.steps = [fill(s, c) for s in item.get("steps", spec.get("steps", []))]
        out.append(c)
    return out


def built(data: dict) -> list[Component]:
    """The components the package builds (not the skipped ones)."""
    return [c for c in components(data) if not c.skip]


def only(pkg: str, data: dict, names: list[str]) -> dict:
    """`install PKG --only NAME,...`: the package narrowed to those components, in
    list order, with {components} its only step (plasma-all's symlinks and PAM
    files are not redone). Raises ValueError for a name it doesn't build."""
    every = {c.name: c for c in components(data)}
    if not every:
        raise ValueError(f"{pkg} has no components; --only is for loop pages (x7lib, frameworks6, plasma-all)")
    for n in names:
        if n not in every:
            raise ValueError(f"{pkg} has no component '{n}' (its components: {', '.join(every)})")
        if every[n].skip:
            raise ValueError(f"{pkg} doesn't build {n}: {every[n].skip}")
    out = dict(data)
    out["components"] = dict(data["components"])
    out["components"]["list"] = [i for i in data["components"]["list"] if i["name"] in names]
    out["installation"] = [s for s in data["installation"] if is_marker(parse_step(s)[2])]
    return out


def downloads(data: dict) -> list[dict]:
    """A download item for each component built, like those in "download"."""
    return [{"urls": [c.url], "sums": c.sums, **({"option": c.option} if c.option else {})}
            for c in built(data)]


def is_marker(body: str) -> bool:
    return body.strip() == MARKER


def step_strings(data: dict) -> list[str]:
    """Every step of the package as written: "installation", the shared component
    steps and each component's own (for the checks that look at tags and options)."""
    out = [s for s in data.get("installation", []) if isinstance(s, str)]
    spec = data.get("components")
    if isinstance(spec, dict):
        out += [s for s in spec.get("steps", []) if isinstance(s, str)]
        for item in spec.get("list", []) if isinstance(spec.get("list"), list) else []:
            if isinstance(item, dict) and isinstance(item.get("steps"), list):
                out += [s for s in item["steps"] if isinstance(s, str)]
    return out


def option_names(data: dict) -> set[str]:
    spec = data.get("components")
    if not isinstance(spec, dict) or not isinstance(spec.get("list"), list):
        return set()
    return {i["option"] for i in spec["list"] if isinstance(i, dict) and isinstance(i.get("option"), str)}


def expand(steps: list[tuple[str, list[str], str]], data: dict) -> list[tuple[str, list[str], str, str]]:
    """The package's steps with {components} replaced by each component's: the
    runner's unpack step, its steps, and the runner's cleanup step, all tagged
    opt:OPTION for a component that has one. (role, tags, body, component name;
    "" outside the components.) Skipped components are left out."""
    out = []
    for role, tags, body in steps:
        if not is_marker(body):
            out.append((role, tags, body, ""))
            continue
        for c in built(data):
            extra = [f"opt:{c.option}"] if c.option else []
            out.append(("root", list(extra), f"{{component-start:{c.name}}}", c.name))
            for s in c.steps:
                r, t, b = parse_step(s)
                out.append((r, t + [x for x in extra if x not in t], b, c.name))
            out.append(("root", list(extra), f"{{component-end:{c.name}}}", c.name))
    return out


def check(pkg: str, data: dict, errors: list[str], warnings: list[str]) -> list[tuple[str, list]]:
    """The validator's checks of "components" and the {components} step. Returns
    (where, steps) for the step lists, which the validator checks like
    "installation" (with {name} and {args} allowed)."""
    spec = data.get("components")
    steps = data.get("installation") if isinstance(data.get("installation"), list) else []
    markers = [i for i, s in enumerate(steps) if isinstance(s, str) and s.partition(":")[2].strip() == MARKER]
    if spec is None:
        for i in markers:
            errors.append(f"[{pkg}] installation[{i}]: {MARKER} without a \"components\" list")
        return []
    where = f"[{pkg}] components"
    if not isinstance(spec, dict):
        errors.append(f"{where} must be an object")
        return []
    if len(markers) != 1:
        errors.append(f"[{pkg}] installation needs exactly one '{MARKER}' step (where the components are built); "
                      f"it has {len(markers)}")
    for k in sorted(set(spec) - set(SET_KEYS)):
        errors.append(f"{where}: unknown key '{k}' (allowed: {', '.join(SET_KEYS)})")
    for k, t in SET_KEYS.items():
        if k in spec and not isinstance(spec[k], t):
            errors.append(f"{where}.{k} must be a {t.__name__}")
    if not isinstance(spec.get("url"), str) or "{file}" not in spec.get("url", "") and "{name}" not in spec.get("url", ""):
        errors.append(f"{where}.url is needed, with {{file}} (or {{name}}) in it")
    items = spec.get("list") if isinstance(spec.get("list"), list) else []
    if not items:
        errors.append(f"{where}.list must list the components")
    step_lists = []
    if isinstance(spec.get("steps"), list):
        step_lists.append(("components.steps", spec["steps"]))
    seen = set()
    for i, item in enumerate(items):
        w = f"{where}.list[{i}]"
        if not isinstance(item, dict):
            errors.append(f"{w} must be an object")
            continue
        for k in sorted(set(item) - set(COMPONENT_KEYS)):
            errors.append(f"{w}: unknown key '{k}' (allowed: {', '.join(COMPONENT_KEYS)})")
        for k, t in COMPONENT_KEYS.items():
            if k in item and not isinstance(item[k], t):
                errors.append(f"{w}.{k} must be a {t.__name__}")
        name = item.get("name")
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]*", name):
            errors.append(f"{w}: needs a \"name\" (letters, digits, . _ + -)")
        elif name in seen:
            errors.append(f"{w}: '{name}' is listed twice")
        seen.add(name)
        if not any(isinstance(item.get(k), str) and item[k] for k in ("md5sum", "sha256sum")):
            errors.append(f"{w}: needs an md5sum or sha256sum")
        if "skip" in item and ("option" in item or "steps" in item or "args" in item):
            errors.append(f"{w}: a skipped component isn't built; leave out option/steps/args")
        if isinstance(item.get("steps"), list):
            step_lists.append((f"components.list[{i}].steps ({name})", item["steps"]))
        elif "skip" not in item and not isinstance(spec.get("steps"), list):
            errors.append(f"{w}: no steps (neither its own nor components.steps)")
    return step_lists
