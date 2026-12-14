#!/usr/bin/env python3
"""The kernel options packages need, and whether a kernel configuration has them.

Usage:
    kernel.py PKG... [--with-deps [DEPS OPTIONS]] [CHECK OPTIONS]
    kernel.py --system [CHECK OPTIONS]
    kernel.py --all [CHECK OPTIONS]

    PKG...        these packages (@FILE: the names in FILE)
    --with-deps   the plan for them, as `sol-pkg deps` makes it: the packages it
                  builds, and the installed ones it uses; it takes deps' options
                  (--no-recommended, --with, --without, --opt, --optional,
                  --no-config, --installed FILE)
    --system      every installed package, and what the database itself lists
                  (lfs_db: what LFS 10.3 asks for)
    --all         everything the database records, whatever the options
    --lfs         also what LFS asks for (lfs_db's list), e.g. for a new kernel
    --skip-tests  leave out what only the tests need

  CHECK OPTIONS:
    --config FILE  check against FILE: a .config (or a kernel tree with one), or a
                   config.gz; default: the running kernel's, /proc/config.gz
                   (CONFIG_IKCONFIG_PROC) or /boot/config-RELEASE (the running kernel's)
    --missing      show only what the configuration doesn't have
    --no-check     only list them
    --fragment     print them as a kernel configuration fragment instead, to merge
                   into a kernel tree's .config (with --missing: only what the
                   configuration lacks); exit status 0

The options are shown as menuconfig shows them, under the menus they are in,
each with its symbol (CONFIG_ left out), whether the configuration has it, and
the packages that need it; then what each package needs them for. In
`make menuconfig`, / searches for a symbol and the number by a result jumps
there.

A fragment (--fragment) has a line for each option to set, and for the menus
above it; one of several, or optional, is left as a comment. One that may be
built in or a module keeps what the configuration has, else is a module (built
in when something under it has to be); without a configuration (--no-check),
string lists such as LSM are left as comments too. Its first lines give the
command that merges it into a .config (the kernel's merge_config.sh, then make
olddefconfig).

Exit status: 0 if every option that isn't optional is set (or nothing was
checked), 1 if one is missing, 2 for a usage error.

A package file lists what it needs under "kernel" (docs/packages.md):

    "kernel": [
        {"for": "mounting FUSE file systems", "config": {"FUSE_FS": "y/m"}},
        {"for": "test_cuse", "when": "test", "config": {"FUSE_FS": "y/m", "CUSE": "y/m"}},
        {"for": "your GPU's driver", "any": true, "config": {"DRM_AMDGPU": "y/m", "DRM_I915": "y/m"}}
    ]

  config    symbol -> value: y (built in), m (a module), y/m (either), n (off),
            =TEXT (a string option set to TEXT), has:WORD (a list such as LSM
            with WORD in it)
  when      tags, comma-separated, as on steps: test (only for the tests),
            opt:NAME / opt-not:NAME, if:PKG / if-not:PKG, and kernel:SYMBOL (only
            when the configuration has SYMBOL: what a driver needs on top)
  any       one of them is enough (drivers: the one for your hardware)
  optional  not needed, but worth having (the book: "optionally", "if needed")

Where each symbol is in the menus comes from the database's kernel.json
("menus", written by dev/kernel_menus.py from a kernel tree's Kconfig). Its
"system" list, in the same form, is what the system itself needs (LFS's own
in lfs_db).
"""
import json
import os
import re
import shutil
import subprocess
import sys
import textwrap
from dataclasses import dataclass, field
from pathlib import Path

from packages import load_index, load_json
import settings

TABLE = "kernel.json"
SYMBOL_RE = re.compile(r"^[A-Z0-9_]+$")
VALUE_RE = re.compile(r"^(y|m|y/m|n|=.*|has:[^\s,]+)$")
GROUP_KEYS = {"for": str, "config": dict, "when": str, "any": bool, "optional": bool}
TREE_WIDTH = 64  # the menu tree's column, as in the books (prompts cut with ...)
NOT_SET_RE = re.compile(r"^# CONFIG_([A-Za-z0-9_]+) is not set$")
SEARCH_HINT = ("In make menuconfig, / searches for a symbol (without CONFIG_); the number by a "
               "result jumps to it.")


# ---- the database's side ------------------------------------------------------------

def when_tags(group: dict) -> list[str]:
    w = group.get("when") if isinstance(group, dict) else None
    return [t.strip() for t in w.split(",") if t.strip()] if isinstance(w, str) else []


def load_table(db_root: Path) -> dict:
    """The database's kernel.json ({} if it has none)."""
    path = db_root / TABLE
    return load_json(path) if path.is_file() else {}


def dump_table(table: dict) -> str:
    """kernel.json as text: one line per symbol in "menus"."""
    parts = []
    for k, v in table.items():
        if k == "menus":
            body = ",\n".join(f"        {json.dumps(s)}: {json.dumps(m, ensure_ascii=False)}" for s, m in v.items())
            parts.append(f'    "menus": {{\n{body}\n    }}')
        else:
            text = json.dumps(v, indent=4, ensure_ascii=False).replace("\n", "\n    ")
            parts.append(f"    {json.dumps(k)}: {text}")
    return "{\n" + ",\n".join(parts) + "\n}\n"


def check_groups(where: str, groups, menus: dict, option_names: set[str] | None,
                 known_packages: set[str], errors: list[str], warnings: list[str]) -> None:
    """Validate a "kernel" list (a package's, or kernel.json's "system": option_names None)."""
    from steps import conditional_tag
    from options import option_tag
    if not isinstance(groups, list) or not groups:
        errors.append(f"{where} must be a non-empty list of objects")
        return
    for i, g in enumerate(groups):
        at = f"{where}[{i}]"
        if not isinstance(g, dict):
            errors.append(f"{at} must be an object")
            continue
        for k in g:
            if k not in GROUP_KEYS:
                errors.append(f"{at}: unknown key '{k}' (allowed: {', '.join(GROUP_KEYS)})")
            elif not isinstance(g[k], GROUP_KEYS[k]):
                errors.append(f"{at}.{k} must be a {GROUP_KEYS[k].__name__}")
        if not (isinstance(g.get("for"), str) and g["for"].strip()):
            errors.append(f"{at}: 'for' says what the options are needed for")
        config = g.get("config")
        if not isinstance(config, dict) or not config:
            errors.append(f"{at}: 'config' maps kernel symbols to values")
            config = {}
        for sym, value in config.items():
            if sym.startswith("CONFIG_"):
                errors.append(f"{at}: '{sym}': leave out CONFIG_ ('{sym[7:]}')")
            elif not SYMBOL_RE.match(sym):
                errors.append(f"{at}: '{sym}' is not a kernel symbol")
            elif sym not in menus:
                errors.append(f"{at}: '{sym}' is not in {TABLE}'s menus (dev/kernel_menus.py KERNEL_TREE adds it)")
            if not isinstance(value, str) or not VALUE_RE.match(value):
                errors.append(f"{at}: {sym}: '{value}' is not a value (y, m, y/m, n, =TEXT, has:WORD)")
        if g.get("any") and len(config) < 2:
            errors.append(f"{at}: 'any' needs two or more options to pick from")
        for tag in when_tags(g):
            ot, cond = option_tag(tag), conditional_tag(tag)
            if tag == "test":
                continue
            if ot:
                if option_names is None:
                    errors.append(f"{at}: '{tag}': the database's own list has no options")
                elif ot[1] not in option_names:
                    errors.append(f"{at}: '{tag}': the package has no option '{ot[1]}'")
            elif cond:
                if cond[1] not in known_packages:
                    warnings.append(f"{at}: '{tag}' refers to a package not in the database or installed packages")
            elif tag.startswith("kernel:"):
                if tag[7:] not in menus:
                    errors.append(f"{at}: '{tag}': {tag[7:]} is not in {TABLE}'s menus")
            else:
                errors.append(f"{at}: unknown 'when' tag '{tag}' (test, opt:NAME, opt-not:NAME, if:PKG, "
                              "if-not:PKG, kernel:SYMBOL)")


def check_table(db_root: Path, known_packages: set[str], errors: list[str], warnings: list[str]) -> dict:
    """Validate the database's kernel.json; its menus ({} without one)."""
    path = db_root / TABLE
    if not path.is_file():
        return {}
    try:
        table = load_json(path)
    except Exception as e:  # JSONLoadError
        errors.append(f"[{TABLE}] {e}")
        return {}
    menus = table.get("menus", {})
    for k in table:
        if k not in ("name", "kernel", "system", "menus"):
            errors.append(f"[{TABLE}] unknown key '{k}' (name, kernel, system, menus)")
    for sym, m in menus.items():
        if not isinstance(m, dict) or not isinstance(m.get("prompt"), str) or not isinstance(m.get("path"), list):
            errors.append(f"[{TABLE}] menus.{sym}: needs 'prompt' and 'path'")
            continue
        for p in m["path"]:
            if SYMBOL_RE.match(p) and p not in menus:
                errors.append(f"[{TABLE}] menus.{sym}: its path names {p}, which menus doesn't have")
    if "system" in table:
        check_groups(f"[{TABLE}] system", table["system"], menus, None, known_packages, errors, warnings)
    return menus


# ---- the kernel configuration ---------------------------------------------------------

def gunzip(raw: bytes) -> bytes:
    try:
        import gzip
        return gzip.decompress(raw)
    except ImportError:  # no zlib: the LFS chroot's Python
        r = subprocess.run(["gzip", "-dc"], input=raw, capture_output=True)
        if r.returncode:
            raise OSError(r.stderr.decode(errors="replace").strip() or "gzip -dc failed")
        return r.stdout


def read_config(path: Path) -> dict[str, str]:
    """A kernel configuration: SYMBOL -> y, m, n ("is not set") or a string's text."""
    if path.is_dir():
        path = path / ".config"
    raw = path.read_bytes()
    if raw[:2] == b"\x1f\x8b":
        raw = gunzip(raw)
    out = {}
    for line in raw.decode(errors="replace").splitlines():
        if line.startswith("CONFIG_") and "=" in line:
            k, _, v = line[7:].partition("=")
            if len(v) >= 2 and v[0] == v[-1] == '"':
                v = v[1:-1].replace('\\"', '"').replace("\\\\", "\\")
            out[k] = v
        elif (m := NOT_SET_RE.match(line)):
            out[m.group(1)] = "n"
    return out


def running_config() -> Path | None:
    for p in (Path("/proc/config.gz"), Path(f"/boot/config-{os.uname().release}")):
        if p.is_file():
            return p
    return None


def satisfied(want: str, have: str | None) -> bool:
    if want == "n":
        return have in (None, "n")
    if have in (None, "n"):
        return False
    if want == "y/m":
        return have in ("y", "m")
    if want.startswith("="):
        return have == want[1:]
    if want.startswith("has:"):
        return want[4:] in [w.strip() for w in have.split(",")]
    return have == want


def shown(have: str | None, kind: str) -> str:
    if have is None:
        return "absent"
    if have == "n":
        return "not set"
    return have if kind in ("bool", "tristate", "choice") and have in ("y", "m") else json.dumps(have)


# ---- what applies ---------------------------------------------------------------------

@dataclass
class Context:
    """What decides a package's "when" tags."""
    tests: bool = True
    options: dict[str, bool] = field(default_factory=dict)
    present: set[str] = field(default_factory=set)   # installed, or in the plan
    everything: bool = False   # --all: every group applies


@dataclass
class Need:
    who: str          # a package, or the database's own list ("LFS")
    group: dict
    label: str        # "tests", "option X", ... ("" when always)

    @property
    def soft(self) -> bool:
        return bool(self.group.get("optional") or self.group.get("any"))

    @property
    def name(self) -> str:
        return f"{self.who}, {self.label}" if self.label else self.who

    @property
    def when(self) -> str:
        """The label without "one of" and "optional": what the need depends on."""
        return ", ".join(p for p in self.label.split(", ") if p not in ("", "one of", "optional"))


def applies(group: dict, ctx: Context, config: dict | None) -> tuple[bool, str]:
    """(whether the group applies, its label or why it doesn't)."""
    from options import option_tag
    from steps import conditional_tag
    labels = []
    for tag in when_tags(group):
        ot, cond = option_tag(tag), conditional_tag(tag)
        if tag == "test":
            if not (ctx.tests or ctx.everything):
                return False, "tests not run"
            labels.append("tests")
        elif ot:
            want, name = ot
            if not ctx.everything and ctx.options.get(name, False) != want:
                return False, f"option {name} {'off' if want else 'on'}"
            labels.append(f"option {name}" if want else f"without option {name}")
        elif cond:
            want, pkg = cond
            if not ctx.everything and (pkg in ctx.present) != want:
                return False, f"{pkg} {'not ' if want else ''}installed"
            labels.append(f"with {pkg}" if want else f"without {pkg}")
        elif tag.startswith("kernel:"):
            sym = tag[7:]
            if config is not None and not ctx.everything and not satisfied("y/m", config.get(sym)):
                return False, f"{sym} not set"
            labels.append(f"if {sym} is set")
    if group.get("any"):
        labels.append("one of")
    elif group.get("optional"):
        labels.append("optional")
    return True, ", ".join(labels)


def collect(sources: list[tuple[str, list, Context]], config: dict | None) -> tuple[list[Need], list[str]]:
    """The needs that apply, and what was left out (who: why)."""
    needs, left_out = [], {}
    for who, groups, ctx in sources:
        for g in groups:
            ok, label = applies(g, ctx, config)
            if ok:
                needs.append(Need(who, g, label))
            else:
                left_out.setdefault(who, [])
                if label not in left_out[who]:
                    left_out[who].append(label)
    return needs, [f"{w} ({'; '.join(why)})" for w, why in left_out.items()]


# ---- the report -----------------------------------------------------------------------

STRICT = ("=", "has:", "y", "m", "y/m", "n")


def strictest(wants: list[str]) -> str:
    return min(wants, key=lambda w: next(i for i, p in enumerate(STRICT) if w == p or
                                         (p in ("=", "has:") and w.startswith(p))))


def marker(want: str | None, kind: str, soft: bool) -> str:
    if want is None:
        return ""
    if want.startswith("="):
        return f"({want[1:]})"
    if want.startswith("has:"):
        return f"({want[4:]})"
    if kind == "choice":
        inner = "( )" if want == "n" else "(X)"
        return inner if not soft else "( /X)"
    if kind == "tristate":
        inner = {"y": "*", "m": "M", "y/m": "*/M", "n": " "}[want]
        return f"< /{inner}>" if soft and want != "n" else f"<{inner}>"
    inner = " " if want == "n" else "*"
    return f"[ /{inner}]" if soft and want != "n" else f"[{inner}]"


def need_text(sym: str, want: str) -> str:
    """FUSE_FS, USER_NS=y, LSM has landlock, ..."""
    if want == "y/m":
        return sym
    if want.startswith("has:"):
        return f"{sym} has {want[4:]}"
    if want.startswith("="):
        return f"{sym}={json.dumps(want[1:])}"
    return f"{sym}={want}"


def group_met(n: Need, config: dict | None) -> bool | None:
    """Whether the configuration meets the need (None: nothing to check against)."""
    if config is None:
        return None
    results = [satisfied(v, config.get(s)) for s, v in n.group["config"].items()]
    return any(results) if n.group.get("any") else all(results)


def summary(needs: list[Need], config: dict) -> str:
    """CUSE (fuse, tests), one of DRM_RADEON, DRM_AMDGPU (mesa), ..."""
    by_what: dict[str, list[Need]] = {}
    for n in needs:
        bad = [s for s, v in n.group["config"].items() if not satisfied(v, config.get(s))]
        what = f"one of {', '.join(bad)}" if n.group.get("any") else None
        for w in [what] if what else bad:
            by_what.setdefault(w, []).append(n)
    return "; ".join(f"{w} ({'; '.join(dict.fromkeys(n.name for n in ns))})" for w, ns in by_what.items())


def who_needs(needs: list[Need]) -> str:
    """fuse, mesa (one of), polkit (tests): each package once, with what its needs
    depend on when none of them always applies."""
    labels: dict[str, list[str]] = {}
    for n in needs:
        labels.setdefault(n.who, [])
        if n.label not in labels[n.who]:
            labels[n.who].append(n.label)
    return ", ".join(w if "" in ls else f"{w} ({'; '.join(ls)})" for w, ls in labels.items())


@dataclass
class Line:
    depth: int
    text: str
    symbol: str | None = None
    status: str = ""
    who: str = ""


UNKNOWN_PROMPT = "(not in kernel.json: its menu isn't known)"


def wanted(needs: list[Need]) -> dict[str, list[tuple[str, Need]]]:
    """symbol -> [(value, the need that wants it)]."""
    wants: dict[str, list[tuple[str, Need]]] = {}
    for n in needs:
        for sym, value in n.group["config"].items():
            wants.setdefault(sym, []).append((value, n))
    return wants


def placed(wants: dict, menus: dict) -> dict:
    """menus, with one kernel.json doesn't have (a package newer than it): at the
    top, unplaced."""
    return {**menus, **{s: {"prompt": UNKNOWN_PROMPT, "type": "tristate", "path": [], "pos": -1}
                        for s in wants if s not in menus}}


def parents(sym: str, menus: dict) -> list[str]:
    """The symbols above sym in the menus that have to be set for it to be: not one
    that only shows its prompt (EFI_PARTITION is on without PARTITION_ADVANCED)."""
    m = menus.get(sym, {})
    return [p for p in m.get("path", []) if p in menus and p != m.get("visible_if")]


def implicit_parents(wants: dict, menus: dict) -> dict[str, bool]:
    """The symbols above the wanted ones, which have to be set too, or what is
    under them can't be: symbol -> needed by something that isn't soft."""
    implicit: dict[str, bool] = {}
    for sym, ws in wants.items():
        if not any(v != "n" for v, _ in ws):
            continue
        hard_child = any(v != "n" and not n.soft for v, n in ws)
        for p in parents(sym, menus):
            implicit[p] = implicit.get(p, False) or hard_child
    return implicit


def report(needs: list[Need], menus: dict, config: dict | None, missing_only: bool) -> tuple[list[str], list[Need]]:
    """The menu tree and the purposes, as lines; and the needs that aren't met
    (that aren't optional: any group with none set, or a required option missing)."""
    wants = wanted(needs)
    menus = placed(wants, menus)
    implicit = implicit_parents(wants, menus)

    def ok(sym: str, value: str) -> bool | None:
        return None if config is None else satisfied(value, config.get(sym))

    unmet = [n for n in needs if group_met(n, config) is False]
    unmet_hard = [n for n in unmet if not n.group.get("optional")]
    bad_syms = {s for n in unmet for s, v in n.group["config"].items() if not ok(s, v)}

    # the tree: each symbol under its path; menus sorted by where their first symbol is
    pos = {s: m.get("pos", i) for i, (s, m) in enumerate(menus.items())}
    symbols = set(wants) | set(implicit)
    if missing_only and config is not None:
        # what isn't met, and the menus above it that aren't set either (the rest of the
        # path is shown anyway)
        symbols = bad_syms | {s for s, hard in implicit.items() if hard and not ok(s, "y/m")}
    trie: dict = {}
    for s in symbols:
        node = trie
        for p in menus[s]["path"] + [s]:
            node = node.setdefault(p, {})
    first: dict[int, int] = {}

    def order(name: str, node: dict) -> int:
        key = id(node)
        if key not in first:
            first[key] = min([pos.get(name, 1 << 30)] + [order(k, v) for k, v in node.items()])
        return first[key]

    lines: list[Line] = []

    def walk(node: dict, depth: int) -> None:
        for name, sub in sorted(node.items(), key=lambda kv: order(*kv)):
            if name in menus:
                m = menus[name]
                ws = wants.get(name, [])
                hard = [v for v, n in ws if not n.soft]
                want = strictest(hard or [v for v, _ in ws]) if ws else ("y/m" if name in implicit else None)
                kind = m.get("type", "bool")
                if want == "y/m" and kind != "tristate":
                    want = "y"
                soft = bool(ws) and not hard or (not ws and not implicit.get(name))
                text = f"{marker(want, kind, soft)} {m['prompt']}{' --->' if m.get('submenu') else ''}".strip()
                status = ""
                if config is not None:
                    have = config.get(name)
                    if not ws and name not in implicit:  # only a menu on the way
                        status = f"({shown(have, kind)})"
                    else:
                        if ws:
                            good = all(satisfied(v, have) for v, _ in ws if not hard or v in hard)
                        else:
                            good = satisfied("y/m", have)
                        verdict = "ok" if good else ("MISSING" if not soft else "-")
                        if not good and want == "n":
                            verdict = "SET" if not soft else "-"
                        status = f"{verdict} ({shown(have, kind)})"
                lines.append(Line(depth, text, name, status, who_needs([n for _, n in ws])))
            else:
                lines.append(Line(depth, f"{name} --->"))
            walk(sub, depth + 1)

    walk(trie, 0)
    out = []
    if lines:
        width = min(max(2 * ln.depth + len(ln.text) for ln in lines), TREE_WIDTH)
        swidth = max((len(ln.symbol) + 2 for ln in lines if ln.symbol), default=0)
        stwidth = min(max((len(ln.status) for ln in lines), default=0), 16)
        for ln in lines:
            left = "  " * ln.depth + ln.text
            if len(left) > width:
                left = left[:width - 3] + "..."
            if not ln.symbol:
                out.append(left)
                continue
            row = f"{left:<{width}}  {f'[{ln.symbol}]':<{swidth}}"
            if config is not None:
                row += f"  {ln.status:<{stwidth}}"
            out.append(f"{row}  {ln.who}".rstrip())
    shown_needs = [n for n in needs if not missing_only or n in unmet]
    if shown_needs:
        cols = max(shutil.get_terminal_size((100, 24)).columns, 60)
        out += ["", "What for:"]
        for n in shown_needs:
            out += textwrap.wrap(f"{n.name}: {n.group['for']}", cols - 2, initial_indent="  ",
                                 subsequent_indent="      ")
            parts = []
            for s, v in n.group["config"].items():
                good = ok(s, v)
                if missing_only and good:
                    continue
                state = "" if good is None else (" ok" if good else " MISSING" if v != "n" else " SET")
                parts.append(need_text(s, v) + state)
            out += textwrap.wrap((" or " if n.group.get("any") else ", ").join(parts), cols - 2,
                                 initial_indent="      ", subsequent_indent="      ", break_on_hyphens=False)
    return out, unmet_hard


# ---- the fragment ---------------------------------------------------------------------

FRAGMENT_USE = ("# Merge it into a kernel tree's .config, and let Kconfig settle the rest:",
                "#   scripts/kconfig/merge_config.sh -m .config FILE && make olddefconfig",
                "# then `sol-pkg kernel ... --config .config --missing` shows what didn't take.")


def comment(text: str, width: int = 78) -> list[str]:
    """Comment lines. Never `# CONFIG_...`: merge_config.sh takes such a line for a
    setting of that symbol and drops the .config's own."""
    lines = textwrap.wrap(text, width - 2, break_on_hyphens=False) or [""]
    return [f"# {lines[0]}"] + [f"#   {ln}" for ln in lines[1:]]


def setting(sym: str, value: str, kind: str | None, text: bool = False) -> str:
    """A .config line: CONFIG_X=y, # CONFIG_X is not set, CONFIG_X="text", CONFIG_X=64.
    text: value is a string's or a number's (kind None: a symbol kernel.json lacks)."""
    if value == "n" and not text:
        return f"# CONFIG_{sym} is not set"
    if text and (kind == "string" or kind is None and not re.fullmatch(r"-?\d+|0x[0-9a-fA-F]+", value)):
        return f'CONFIG_{sym}="' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return f"CONFIG_{sym}={value}"


def fragment(needs: list[Need], menus: dict, config: dict | None, missing_only: bool) -> list[str]:
    """The needs as a kernel configuration fragment: a line for each option that
    has to be set, and for the menus above it; what is a choice (one of several,
    optional) as comments. An option that may be built in or a module keeps what
    the configuration has, else is a module (built in when something under it has
    to be, or without CONFIG_MODULES). missing_only: what the configuration
    doesn't have yet. Without a configuration, what applies only when it has an
    option (kernel:SYMBOL) is a comment too: setting it would switch SYMBOL on."""
    def choice(n: Need) -> bool:
        return n.soft or config is None and any(t.startswith("kernel:") for t in when_tags(n.group))

    hard = wanted([n for n in needs if not choice(n)])
    known = menus
    menus = placed(hard, menus)
    implicit = {p for p, h in implicit_parents(hard, menus).items() if h and p not in hard}
    modules = (config or {}).get("MODULES") != "n"

    def kind(sym: str) -> str | None:
        return known.get(sym, {}).get("type")

    def have(sym: str) -> str:
        return (config or {}).get(sym) or "n"

    # deepest first, so that a tristate built in makes the ones above it built in too
    symbols = sorted(set(hard) | implicit, key=lambda s: -len(menus[s].get("path", [])))
    chosen: dict[str, str] = {}
    text: set[str] = set()   # chosen is a string's or a number's
    problems: dict[str, str] = {}
    must_be_y: set[str] = set()
    for s in symbols:
        values = [v for v, _ in hard.get(s, [])] or ["y/m"]
        if "n" in values and any(v != "n" for v in values):
            problems[s] = "is needed off by some, on by others"
            continue
        texts = {v[1:] for v in values if v.startswith("=")}
        words = [v[4:] for v in values if v.startswith("has:")]
        if len(texts) > 1:
            problems[s] = f"is needed with different values: {', '.join(map(json.dumps, sorted(texts)))}"
            continue
        if texts or words:
            text.add(s)
        if texts:
            chosen[s] = texts.pop()
        elif words:
            current = [w.strip() for w in have(s).split(",") if w.strip()] if have(s) != "n" else []
            if not current:
                problems[s] = (f"has to include {', '.join(words)}: add {'it' if len(words) == 1 else 'them'} "
                               "to its list (there is no configuration to take the list from)")
                continue
            chosen[s] = ",".join(current + [w for w in dict.fromkeys(words) if w not in current])
        elif "n" in values:
            chosen[s] = "n"
        elif "y" in values or s in must_be_y or kind(s) != "tristate" or not modules:
            chosen[s] = "y"
        elif "m" in values:
            chosen[s] = "m"
        else:  # y/m
            chosen[s] = have(s) if have(s) in ("y", "m") else "m"
        if chosen[s] == "y" and s not in text and kind(s) == "tristate":
            must_be_y.update(parents(s, menus))

    out = []
    pos = {s: m.get("pos", 0) for s, m in menus.items()}
    top = None
    for s in sorted(chosen, key=lambda s: pos[s]):
        if missing_only and config is not None and have(s) == chosen[s]:
            continue
        path = menus[s].get("path", [])
        head = (menus[path[0]]["prompt"] if path[0] in menus else path[0]) if path else menus[s]["prompt"]
        if head != top:
            out += ["", *comment(head)]
            top = head
        who = who_needs([n for _, n in hard.get(s, [])]) or "for what is under it"
        out += comment(f"{menus[s]['prompt']}: {who}") + [setting(s, chosen[s], kind(s), s in text)]
    left = [f"{'; '.join(dict.fromkeys(n.name for _, n in hard[s]))}: {s} {why}" for s, why in problems.items()]
    for n in needs:
        if choice(n) and group_met(n, config) is not True:
            syms = list(n.group["config"])
            what = (f"one of {', '.join(syms)}" if n.group.get("any") else ", ".join(
                need_text(s, v) for s, v in n.group["config"].items()
                if config is None or not satisfied(v, config.get(s))))
            who = ", ".join([n.who] + [n.when] * bool(n.when) + ["optional"] * bool(n.group.get("optional")))
            left.append(f"{who}: {n.group['for']}: {what}")
    if left:
        out += ["", *comment("Not set here, yours to choose or settle (in menuconfig, / finds a symbol):")]
        for text in left:
            out += comment(f"- {text}")
    return out


# ---- the command ----------------------------------------------------------------------

def read_installed(path: Path | None) -> dict:
    path = path or settings.get().installed_path
    if not path.is_file():
        return {}
    return load_json(path).get("installed_packages", {})


def recorded_options(record: dict) -> dict[str, bool]:
    return dict((record.get("installed") or {}).get("options") or {})


def package_context(data: dict, name: str, present: set[str], cfg, cli: dict, cli_all: bool,
                    skip_tests: bool, extra_on: dict | None = None,
                    without: frozenset[str] = frozenset()) -> Context:
    """The options and tests a build of name would have now (as runner.py decides them).
    extra_on: the options another package's option needs on (the plan's required_options)."""
    import deps
    import options as package_options
    cli = {**{o: True for o in (extra_on or {})}, **cli}
    values = {k: v for k, (v, _) in package_options.decide(data, name, present, cfg, cli, cli_all,
                                                            frozenset(without)).items()}
    skip = skip_tests or (cfg is not None and cfg.skip_tests(name))
    tests = not skip and deps.tests_run(deps.test_gates(data), lambda o: values.get(o, False))
    return Context(tests=tests, options=values, present=present)


# ---- the notes in plans and installs ----------------------------------------------------

def plan_sources(plan, targets: list[str], installed: dict, cfg, cli_options: dict, all_options: bool,
                 skip_tests: bool, without: frozenset[str] = frozenset()) -> list[tuple[str, list, Context]]:
    """What the packages a plan builds need, each with the options and tests it will be
    built with (as far as can be told before the earlier ones are built). --opt and
    --optional are the named packages' (targets)."""
    index, root = load_index(), settings.get().db_root
    present = set(installed) | set(plan.order)
    out = []
    for name in plan.order:
        data = load_json(root / index[name]) if name in index else {}
        if data.get("kernel"):
            out.append((name, data["kernel"], package_context(
                data, name, present, cfg, cli_options if name in targets else {},
                all_options and name in targets, skip_tests, plan.required_options.get(name), without)))
    return out


def hint_args(skip_tests: bool = False, use_config: bool = True, without=(),
              cli_options: dict | None = None, all_options: bool = False) -> tuple[list[str], list[str]]:
    """The flags for the hint's `sol-pkg kernel` that make it decide as the plan or
    install did: (those for every package, those for the named ones: --opt, --optional)."""
    every = (["--skip-tests"] if skip_tests else []) + ([] if use_config else ["--no-config"])
    if without:
        every += ["--without", ",".join(sorted(without))]
    named = ["--optional"] if all_options else []
    if cli_options:
        named += ["--opt", ",".join(k if v else f"{k}=off" for k, v in cli_options.items())]
    return every, named


def notes(sources: list[tuple[str, list, Context]], args: tuple[list[str], list[str]] = ([], []),
          targets=(), config: dict | None = None) -> list[str]:
    """The notes a plan or an install prints: what the running kernel lacks that the
    packages need (config: the configuration to check instead). They only warn, so
    there are none when the running kernel's configuration isn't there to check.
    args: hint_args(), for the hint's command; the second part only when the
    packages it names are all targets (what --opt and --optional were for)."""
    if not sources:
        return []
    if config is None:
        path = running_config()
        if path is None:
            return []
        try:
            config = read_config(path)
        except Exception:  # unreadable, or not gzip after all (zlib.error): no warnings
            return []
    needs, _ = collect(sources, config)
    unmet = [n for n in needs if group_met(n, config) is False]
    if not unmet:
        return []
    lacks: dict[str, list[str]] = {}   # package (and when) -> what it lacks
    optional: dict[str, int] = {}
    for n in unmet:
        if n.group.get("optional"):
            optional[n.who] = optional.get(n.who, 0) + 1
            continue
        when = n.when
        bad = [need_text(s, v) for s, v in n.group["config"].items() if not satisfied(v, config.get(s))]
        text = (" or " if n.group.get("any") else ", ").join(bad)
        lacks.setdefault(f"{n.who}, {when}" if when else n.who, []).append(text)
    out = [f"note: the running kernel lacks {'; '.join(texts)} ({who})" for who, texts in lacks.items()]
    if optional:
        k = sum(optional.values())
        out.append(f"note: {'and ' if lacks else 'the running kernel lacks '}{k} optional kernel "
                   f"feature{'s' if k > 1 else ''} ({', '.join(optional)})")
    pkgs = list(dict.fromkeys(n.who for n in unmet))
    every, named = args
    cmd = pkgs + every + (named if set(pkgs) <= set(targets) else []) + ["--missing"]
    out.append(f"note: `sol-pkg kernel {' '.join(cmd)}` shows where they are in menuconfig")
    return out


def main(argv: list[str]) -> int:
    targets, with_deps, system, everything, lfs = [], False, False, False, False
    config_path, missing_only, no_check, skip_tests, as_fragment = None, False, False, False, False
    recommended, with_optional, without, use_config = True, set(), set(), True
    cli_options, all_options, installed_path = {}, False, None
    it = iter(argv)
    try:
        for a in it:
            if a in ("-h", "--help"):
                print(__doc__.rstrip())
                return 0
            if a == "--with-deps":
                with_deps = True
            elif a == "--system":
                system = True
            elif a == "--all":
                everything = True
            elif a == "--lfs":
                lfs = True
            elif a == "--config":
                config_path = Path(next(it))
            elif a == "--missing":
                missing_only = True
            elif a == "--no-check":
                no_check = True
            elif a == "--fragment":
                as_fragment = True
            elif a == "--skip-tests":
                skip_tests = True
            elif a == "--no-recommended":
                recommended = False
            elif a in ("--with", "--without"):
                names = {v.strip() for v in next(it).split(",") if v.strip()}
                (with_optional if a == "--with" else without).update(names)
            elif a == "--no-config":
                use_config = False
            elif a == "--opt":
                import deps
                cli_options.update(deps.parse_opt_arg(next(it)))
            elif a == "--optional":
                all_options = True
            elif a == "--installed":
                installed_path = Path(next(it))
            elif a.startswith("-"):
                print(f"error: unknown option {a}", file=sys.stderr)
                return 2
            else:
                targets.append(a)
    except StopIteration:
        print(f"error: {a} needs a value", file=sys.stderr)
        return 2
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    if sum(map(bool, (targets, system, everything))) != 1 or (with_deps and not targets):
        print(__doc__.rstrip())
        return 2

    s = settings.get()
    index = load_index()
    unknown = [t for t in targets if t not in index]
    if unknown:
        print(f"error: not in {s.db_label}: {', '.join(unknown)}", file=sys.stderr)
        return 1
    table = load_table(s.db_root)
    menus = dict(table.get("menus", {}))
    lfs_table = {}
    if lfs:
        lfs_root = settings.db_path("lfs_db", s.db_dir)
        lfs_table = load_table(lfs_root) if lfs_root != s.db_root else table
        if not lfs_table.get("system"):
            print(f"error: --lfs: {lfs_root / TABLE} lists nothing", file=sys.stderr)
            return 1
        menus = {**lfs_table.get("menus", {}), **menus}

    config = config_file = None
    if not no_check:
        config_file = config_path or running_config()
        if config_file is not None:
            try:
                config = read_config(config_file)
            except OSError as e:
                print(f"error: {config_file}: {e.strerror or e}", file=sys.stderr)
                return 1

    try:
        installed = read_installed(installed_path)
    except Exception as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    import system_config
    try:
        cfg = system_config.load(enabled=use_config)
    except system_config.ConfigError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1

    def data_of(name: str) -> dict:
        return load_json(s.db_root / index[name])

    sources: list[tuple[str, list, Context]] = []
    if everything:
        title = f"everything {s.db_label} records"
        for name in sorted(index, key=str.lower):
            groups = data_of(name).get("kernel")
            if groups:
                sources.append((name, groups, Context(everything=True)))
        if table.get("system"):
            sources.insert(0, (table.get("name") or s.db_label, table["system"], Context(everything=True)))
    elif system:
        title = "the installed system"
        present = set(installed)
        if table.get("system"):
            sources.append((table.get("name") or s.db_label, table["system"], Context(present=present)))
        for name in sorted(installed, key=str.lower):
            if name in index and (groups := data_of(name).get("kernel")):
                sources.append((name, groups, Context(tests=False, options=recorded_options(installed[name]),
                                                      present=present)))
    elif with_deps:
        import deps
        plan = deps.resolve(targets, installed, recommended, frozenset(with_optional), False,
                            frozenset(without), cfg, cli_options, all_options)
        if not plan.ok:
            deps.print_plan(targets, plan, skip_tests)
            return 1
        present = set(installed) | set(plan.order)
        title = f"the plan for {', '.join(targets)} ({len(plan.order)} to build, {len(plan.installed)} installed)"
        sources += plan_sources(plan, targets, installed, cfg, cli_options, all_options, skip_tests,
                                frozenset(without))
        for name in sorted(plan.installed, key=str.lower):
            if name in index and name in installed and (groups := data_of(name).get("kernel")):
                sources.append((name, groups, Context(tests=False, options=recorded_options(installed[name]),
                                                      present=present)))
    else:
        title = ", ".join(targets)
        present = set(installed) | set(targets)
        for name in targets:
            data = data_of(name)
            if data.get("kernel"):
                sources.append((name, data["kernel"], package_context(data, name, present, cfg, cli_options,
                                                                       all_options, skip_tests,
                                                                       without=frozenset(without))))
    if lfs:
        sources.insert(0, (lfs_table.get("name") or "LFS", lfs_table["system"],
                           Context(everything=everything, present=set(installed))))

    needs, left_out = collect(sources, config)
    if as_fragment:
        where = ("no configuration given: an option that can be a module is set as one" if config is None
                 else f"checked against {config_file}" + (", the running kernel" if config_path is None else ""))
        lines = [*comment(f"Kernel options for {title}, from sol-pkg kernel --fragment ({where})."),
                 *FRAGMENT_USE]
        if left_out:
            lines += comment(f"Not needed here: {', '.join(left_out)}")
        body = fragment(needs, menus, config, missing_only)
        if not needs:
            body = ["", *comment("None recorded." if not left_out else "None that apply.")]
        elif not any(ln and not ln.startswith("#") for ln in body) and config is not None:
            body = ["", *comment("The configuration has every one of them.")] + body
        print("\n".join(lines + body))
        return 0
    print(f"Kernel options for {title}")
    if no_check:
        print("Not checked (--no-check).")
    elif config is None:
        print("Not checked: the running kernel's configuration isn't there (/proc/config.gz needs "
              f"CONFIG_IKCONFIG_PROC; or /boot/config-{os.uname().release}); --config FILE names one.")
    else:
        print(f"Checked against {config_file}{', the running kernel' if config_path is None else ''}.")
    print()
    lines, unmet = report(needs, menus, config, missing_only)
    if not needs:
        print("None recorded." if not left_out else "None that apply.")
    elif missing_only and config is not None and not any(group_met(n, config) is False for n in needs):
        lines = []
    for ln in lines:
        print(ln)
    if left_out:
        print()
        print(textwrap.fill(f"Not needed here: {', '.join(left_out)}", max(shutil.get_terminal_size((100, 24)).columns, 60) - 2,
                            subsequent_indent="  "))
    if config is not None and needs:
        print()
        optional = [n for n in needs if n.group.get("optional") and group_met(n, config) is False]
        if unmet:
            print(f"Missing: {summary(unmet, config)}")
        else:
            print("Everything needed is set.")
        if optional:
            print(f"Optional, not set: {summary(optional, config)}")
    if needs:
        print(SEARCH_HINT)
    return 1 if unmet else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
