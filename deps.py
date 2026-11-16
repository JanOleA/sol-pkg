#!/usr/bin/env python3
"""Work out what installing packages takes: their dependencies, in build order.

Usage:
    deps.py PKG... [--no-recommended] [--with PKG[,PKG...]]...

    --no-recommended   leave out recommended dependencies (pulled in by default,
                       as BLFS asks for them "for a clean and trouble-free build")
    --with PKG,...     also pull in these optional dependencies wherever a
                       package lists them; may be given several times

Which dependencies are pulled in:
  * required: always; recommended: unless --no-recommended; optional: only
    those named with --with.
  * Installed packages (in installed.json) are not rebuilt, and their own
    dependencies are not looked at. If install_db has another version of
    one, that is reported.
  * A dependency that is also listed under "runtime" is only needed to run
    the package, so it is installed after the package instead of before.
    That also resolves the usual runtime cycles (A needs B to run, B needs
    A to build).
  * A cycle through build dependencies cannot be ordered; it is reported
    and nothing is planned. The book resolves those in its text, e.g. "build
    A without B first, then rebuild A".

Exit status: 0 if everything can be planned, 1 if a package is missing from
install_db, or a cycle was found.
"""
import sys
from dataclasses import dataclass, field

from validate_db import DB_ROOT, INDEX_PATH, load_json

KINDS = ("required", "recommended", "optional")


@dataclass
class Plan:
    order: list[str] = field(default_factory=list)              # to install, in this order
    reason: dict[str, str] = field(default_factory=dict)        # pkg -> why it is in the plan
    installed: dict[str, str] = field(default_factory=dict)     # skipped -> why it was wanted
    outdated: dict[str, tuple[str, str]] = field(default_factory=dict)  # installed, install_db version
    missing: dict[str, list[str]] = field(default_factory=dict)  # not in install_db -> wanted by
    cycle: list[str] | None = None                              # a build cycle, first == last
    versions: dict[str, str] = field(default_factory=dict)      # pkg -> install_db version

    @property
    def ok(self) -> bool:
        return not self.missing and self.cycle is None


class _Cycle(Exception):
    pass


def resolve(targets: list[str], installed: dict[str, dict], recommended: bool = True,
            with_optional: frozenset[str] = frozenset()) -> Plan:
    """installed: the installed_packages object of installed.json."""
    index = load_json(INDEX_PATH)
    plan = Plan()
    metas: dict[str, dict] = {}
    state: dict[str, str] = {}   # "visiting" while its build deps are being placed, then "done"
    stack: list[str] = []

    def meta(name: str) -> dict:
        if name not in metas:
            metas[name] = load_json(DB_ROOT / index[name])["meta"]
            plan.versions[name] = metas[name]["version"]
        return metas[name]

    def wanted(name: str) -> list[tuple[str, str, bool]]:
        """(dependency, kind, runtime only) for the dependencies that are pulled in."""
        deps = meta(name)["dependencies"]
        runtime = set(deps.get("runtime", []))
        out = []
        for kind in KINDS:
            for d in deps.get(kind, []):
                if kind == "required" or (kind == "recommended" and recommended) or d in with_optional:
                    out.append((d, kind, d in runtime))
        return out

    def visit(name: str, why: str, runtime_only: bool = False) -> None:
        if name in installed:
            plan.installed.setdefault(name, why)
            if name in index and installed[name].get("version") != meta(name)["version"]:
                plan.outdated[name] = (installed[name].get("version", "?"), meta(name)["version"])
            return
        if name not in index:
            plan.missing.setdefault(name, []).append(why)
            return
        if state.get(name) == "done":
            return
        if state.get(name) == "visiting":
            if runtime_only:  # an ancestor still being placed: it is installed soon after
                return
            plan.cycle = stack[stack.index(name):] + [name]
            raise _Cycle
        state[name] = "visiting"
        stack.append(name)
        after = []
        for dep, kind, runtime_only in wanted(name):
            if runtime_only:
                after.append((dep, f"{kind} at runtime by {name}"))
            else:
                visit(dep, f"{kind} by {name}")
        stack.pop()
        state[name] = "done"
        plan.order.append(name)
        plan.reason[name] = why
        for dep, dep_why in after:
            visit(dep, dep_why, runtime_only=True)

    try:
        for t in targets:
            visit(t, "requested")
    except _Cycle:
        plan.order = []
    return plan


def print_plan(targets: list[str], plan: Plan) -> None:
    if plan.cycle:
        print("Cannot order these: they need each other to build:")
        print("  " + " -> ".join(plan.cycle))
        print("Break the cycle: install one of them without the next (e.g. --no-recommended,")
        print("or build it by hand and record it with 'sol-pkg add'), as the book describes.")
        return
    if plan.order:
        width = max(len(f"{n} {plan.versions[n]}") for n in plan.order)
        print(f"To install {', '.join(targets)}:")
        for i, n in enumerate(plan.order, 1):
            print(f"  {i:3d}. {f'{n} {plan.versions[n]}':<{width}}  {plan.reason[n]}")
    else:
        print(f"Nothing to install: {', '.join(targets)} {'is' if len(targets) == 1 else 'are'} installed.")
    names = sorted(n for n in plan.installed if n not in targets)
    if names:
        print(f"\nAlready installed ({len(names)}): {', '.join(names)}")
    for n, (have, db) in sorted(plan.outdated.items()):
        print(f"note: {n} {have} is installed; install_db has {db} (not rebuilt)")
    if plan.missing:
        print("\nNot in install_db (write a package, or record it with 'sol-pkg add NAME=VERSION'):")
        for n, why in sorted(plan.missing.items()):
            print(f"  {n:<20} {'; '.join(why)}")


def main(argv: list[str]) -> int:
    targets, recommended, with_optional = [], True, set()
    it = iter(argv)
    for a in it:
        if a in ("-h", "--help"):
            print(__doc__)
            return 0
        if a == "--no-recommended":
            recommended = False
        elif a == "--with":
            value = next(it, None)
            if not value:
                print("error: --with needs package names", file=sys.stderr)
                return 2
            with_optional |= {v.strip() for v in value.split(",") if v.strip()}
        elif a.startswith("-"):
            print(f"error: unknown option {a}", file=sys.stderr)
            return 2
        else:
            targets.append(a)
    if not targets:
        print(__doc__)
        return 2

    import installed_db
    if not installed_db.INSTALLED_PATH.exists():
        print(f"error: {installed_db.INSTALLED_PATH} does not exist", file=sys.stderr)
        return 1
    installed = installed_db.load_db()["installed_packages"]
    index = load_json(INDEX_PATH)
    unknown = [t for t in targets if t not in index and t not in installed]
    if unknown:
        print(f"error: not in install_db: {', '.join(unknown)}", file=sys.stderr)
        return 1

    plan = resolve(targets, installed, recommended, frozenset(with_optional))
    print_plan(targets, plan)
    return 0 if plan.ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
