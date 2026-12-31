#!/usr/bin/env python3
"""Work out what installing packages takes: their dependencies, in build order.

Usage:
    deps.py PKG... [--no-recommended] [--with PKG[,PKG...]]... [--without PKG[,PKG...]]...
            [--opt NAME[=off],...] [--optional] [--rebuilds] [--upgrade] [--installed FILE] [--skip-tests]
            [--no-config]

    --no-recommended   leave out recommended dependencies (pulled in by default,
                       as BLFS asks for them "for a clean and trouble-free build")
    --with PKG,...     also pull in these optional dependencies wherever a
                       package lists them, and pick these among alternatives
                       (one_of); may be given several times
    --without PKG,...  leave out these recommended dependencies wherever a
                       package lists them; may be given several times
    --opt NAME[=off],...  switch options of the requested packages on (or off);
                       an option switched on pulls in what it needs (see options.py)
    --optional         switch every option of the requested packages on
    --no-config        ignore system.toml (see system_config.py)
    --rebuilds         also rebuild installed packages outside the plan that a
                       planned package lists in meta.rebuilds (otherwise they
                       are only marked; see `sol-pkg list --needs-rebuild`)
    --upgrade          build the requested packages that are installed with an
                       older version (otherwise an installed one isn't built
                       again), after those of them they need, also through
                       installed packages they require (lfs_db's book order)
    --skip-tests       leave the time for tests out of the estimates, and what
                       only the tests need out of the kernel notes
    --installed FILE   read installed packages from FILE instead of
                       installed.json in the state directory, e.g. a test copy
                       (another system's: no kernel notes)

The plan's notes include the kernel options the packages it builds need that
the running kernel lacks (see kernel.py, `sol-pkg kernel`); they only warn.

Which dependencies are pulled in:
  * required: always; recommended: unless --no-recommended, --without or
    system.toml's `without` leaves them out; optional: only those named with
    --with or system.toml's `with`.
  * Installed packages (in installed.json) are not rebuilt, and their build
    dependencies are not looked at. Their runtime dependencies are: one that
    is missing (e.g. because an earlier run stopped right after the package)
    is installed. If install_db has another version of an installed package,
    that is reported.
  * Alternatives (meta.dependencies.one_of, "GTK-3 or GTK-4"): of a required
    or recommended group, one is pulled in: the ones named with --with or
    system.toml's `with` (or an option's needs), else one that is installed or
    already in the plan (or needed anyway by another package in it: nasm, which
    dav1d needs, for libjpeg's "NASM or yasm"), else the first the book lists that isn't left out
    (--without, `without`). The others aren't. Optional groups are like any
    optional dependency.
  * An option switched on that needs a package built with one of its options
    ("appstream:qt" for plasma-all's discover) switches that option on for the
    package too: what it needs is planned before it, and an installed copy whose
    record says it was built without the option is rebuilt.
  * A dependency that is also listed under "runtime" is only needed to run
    the package, so it is installed after the package instead of before.
    That also resolves the usual runtime cycles (A needs B to run, B needs
    A to build).
    Except for a package that lists meta.rebuilds: the rebuild runs right after
    it and uses it at once (gdk-pixbuf loads images through glycin, which runs
    bubblewrap), so its runtime dependencies come before it, unless one of them
    is what it rebuilds or that would be a build cycle.
  * A cycle through build dependencies is broken where the book allows it:
    if A needs B and B's meta.rebuilds lists A, A is built first without B,
    then B, then A is rebuilt. Other cycles are reported, nothing is planned.
  * Rebuilds: when a planned package lists in meta.rebuilds a package that is
    installed by then and part of this plan (or one of its installed
    dependencies), that package is rebuilt right after it. Other installed
    packages it lists are only marked, unless --rebuilds or the package's
    meta.rebuilds_always lists them (linux-pam: shadow and systemd).
  * A package that another one builds too (its meta.provides: plasma-all builds
    plasma-activities) counts as installed when that one is installed, or
    placed earlier in the plan.
  * An installed package the plan needs that is already marked as needing a
    rebuild (`sol-pkg list --needs-rebuild`: an earlier run only marked it, or
    its rebuild failed) is rebuilt before the first package that needs it;
    `sol-pkg unmark PKG` drops a mark that isn't wanted. So is a marked one that
    a planned package can use without pulling it in (optional, or recommended
    with --no-recommended), since its build finds it installed: after Python,
    markdown before glib2, whose g-ir-doc-tool is only built when markdown loads.
    Not one left out (--without, `without`, an option off), only needed at
    runtime, a documentation tool, or where it would close a cycle.
  * Installed packages marked for a rebuild that another database has (lfs_db's
    meson and setuptools, after Python) are named in a note, with the command
    that rebuilds them: no plan here can, and what it builds may need them. A
    record from before records named their database counts as the database's
    that has the package.

Exit status: 0 if everything can be planned, 1 if a package is missing from
install_db, or a cycle was found.
"""
import sys
from dataclasses import dataclass, field
from pathlib import Path

import options as package_options
from packages import (DOC_TOOLS, KINDS, compare_versions, database_dirs, load_index, load_json, one_of_groups,
                      provided, provides_map)
import sbu
import settings
from steps import parse_step

ANYWAY = "(in the plan anyway)"


@dataclass
class Plan:
    order: list[str] = field(default_factory=list)              # to install, in this order
    reason: dict[str, str] = field(default_factory=dict)        # pkg -> why it is in the plan
    installed: dict[str, str] = field(default_factory=dict)     # skipped -> why it was wanted
    outdated: dict[str, tuple[str, str]] = field(default_factory=dict)  # installed, install_db version
    outdated_db: dict[str, str] = field(default_factory=dict)  # outdated -> the database it came from
    missing: dict[str, list[str]] = field(default_factory=dict)  # not in install_db -> wanted by
    cycle: list[str] | None = None                              # a build cycle, first == last
    versions: dict[str, str] = field(default_factory=dict)      # pkg -> install_db version
    built_without: dict[str, list[str]] = field(default_factory=dict)  # pkg -> deps it is built without first
    rebuilds: dict[str, list[str]] = field(default_factory=dict)  # pkg -> packages rebuilt right after it
    marks: dict[str, list[str]] = field(default_factory=dict)   # pkg -> installed packages only marked
    files: dict[str, dict] = field(default_factory=dict)        # pkg -> its package file, for the time estimates
    # installed packages the plan builds (or rebuilds) whose install_db version is older
    # than the installed one: pkg -> (installed, install_db version)
    downgrades: dict[str, tuple[str, str]] = field(default_factory=dict)
    no_tests: set[str] = field(default_factory=set)  # no test step runs: no [test] step, or all are opt: tagged and off
    left_out: dict[str, list[str]] = field(default_factory=dict)  # pkg -> recommended deps left out (--without, system.toml)
    # pkg -> (one_of group, the alternatives pulled in, why those)
    alternatives: dict[str, list[tuple[list[str], list[str], str]]] = field(default_factory=dict)
    # pkg -> {option: who needs it}: options switched on because an option of another
    # package needs PKG:OPTION (appstream: {qt: "plasma-all's discover"})
    required_options: dict[str, dict[str, str]] = field(default_factory=dict)
    restart: bool = False  # internal: a required option turned up for a package already placed
    # internal: (A, B): B is runtime-only for A, but placed before A, as A lists meta.rebuilds
    promoted: set[tuple[str, str]] = field(default_factory=set)
    # internal: (A, B): B is an optional (or, with --no-recommended, recommended)
    # dependency of A that is in the plan anyway, so it is placed before A
    anyway_edges: set[tuple[str, str]] = field(default_factory=set)
    # pkg -> the package whose meta.provides covers it, installed or earlier in this
    # plan (plasma-activities: plasma-all); such a pkg counts as installed
    provided: dict[str, str] = field(default_factory=dict)
    # those of provided whose provider is in this plan, not installed: not "already installed"
    provided_in_plan: set[str] = field(default_factory=set)
    # internal: B -> A for (A, B) in deferred: B was placed right after A, which is
    # built without it first
    after_of: dict[str, str] = field(default_factory=dict)
    # database -> {pkg: [marked since]}: installed packages marked for a rebuild that
    # this database doesn't have (lfs_db's meson after Python), so no plan here rebuilds them
    other_marks: dict[str, dict[str, list[str]]] = field(default_factory=dict)

    @property
    def walk(self) -> set[str]:
        """Every package this plan installs or depends on: rebuilds of these are part of the run."""
        return set(self.order) | set(self.installed)

    @property
    def ok(self) -> bool:
        return not self.missing and self.cycle is None


class _Cycle(Exception):
    pass


class _Restart(Exception):
    pass


@dataclass
class _Request:
    """What resolve() was asked for, what it has read, and what it has learned from the
    orders tried so far, for the next _resolve_once()."""
    targets: list[str]
    installed: dict[str, dict]
    recommended: bool
    with_optional: frozenset[str]
    without: frozenset[str]
    config: object
    cli_options: dict[str, bool]
    all_options: bool
    upgrade: bool
    index: dict[str, str]
    provides: dict[str, list[str]]  # package -> those that build it too (meta.provides)
    # read once: package -> its meta, its option definitions, its file, test_gates(file)
    metas: dict[str, dict] = field(default_factory=dict)
    odefs: dict[str, dict] = field(default_factory=dict)
    files: dict[str, dict] = field(default_factory=dict)
    gates: dict[str, list] = field(default_factory=dict)
    # learned (all of these only grow, so the tries end)
    deferred: set[tuple[str, str]] = field(default_factory=set)  # (A, B): A is built without B first, B after it
    # (A, B) of deferred where B goes later: right after A, B would need a package that is
    # still being placed, the one that pulled A in or one further up (librsvg -> gdk-pixbuf,
    # built without glycin; glycin recommends librsvg), so B waits until those are placed,
    # and comes right after the last of them: until then, what is built against A gets it
    # without B (a gdk-pixbuf that loads no images). None: B waits until the requested
    # package's build dependencies are placed, as runtime dependencies do
    late: dict[tuple[str, str], frozenset[str] | None] = field(default_factory=dict)
    keep_runtime: set[tuple[str, str]] = field(default_factory=set)  # (A, B): B stays after A, though A lists rebuilds
    required: dict[str, dict[str, str]] = field(default_factory=dict)  # options other packages' options need
    prefer: set[str] = field(default_factory=set)  # alternatives the plan needs anyway
    # what the plan builds anyway: an optional dependency among these is placed before
    # the package that can use it (xorg-server, for xdotool's tests), unless that is a
    # cycle (those edges: not_before)
    anyway: set[str] = field(default_factory=set)
    not_before: set[tuple[str, str]] = field(default_factory=set)


def resolve(targets: list[str], installed: dict[str, dict], recommended: bool = True,
            with_optional: frozenset[str] = frozenset(), rebuild_installed: bool = False,
            without: frozenset[str] = frozenset(), config=None,
            options: dict[str, bool] | None = None, all_options: bool = False, upgrade: bool = False) -> Plan:
    """installed: the installed_packages object of installed.json. with_optional and
    without apply to every package; config (system_config.SystemConfig) adds its
    [defaults] and per-package with/without and options. options / all_options
    (--opt, --optional) are for the targets: an option switched on pulls in what
    it needs, one switched off leaves that out. upgrade (--upgrade): the targets
    installed with an older version than the database's are built, after what they
    need, as a marked one is (otherwise an installed target isn't built again); the
    placing goes through the installed packages' required dependencies, so a
    target that another needs through installed ones comes first."""
    index = load_index()
    # what installed packages provide counts as installed (meta.provides)
    pmap = provides_map(index, settings.get().db_root)
    installed = {**installed, **{p: {"version": installed[n].get("version"), "provided_by": n}
                                 for p, n in provided(installed, pmap).items()}}
    r = _Request(targets, installed, recommended, with_optional, without, config, options or {}, all_options,
                 upgrade, index, pmap)
    reasons: dict[str, str] = {}  # why each package is in the plan, not counting that
    while True:
        plan = _resolve_once(r)
        if plan.restart:
            continue  # again, now knowing the option before the package is placed
        for n, why in plan.reason.items():
            if ANYWAY not in why:
                reasons.setdefault(n, why)
        if plan.cycle is None:
            # an alternative picked where another one of its group is in the plan anyway
            # (libjpeg: nasm or yasm, and dav1d needs nasm): plan again, preferring that one
            outright = {n for n in plan.order if "(one of " not in plan.reason.get(n, "")}
            better = {d for groups in plan.alternatives.values() for group, chosen, _ in groups
                      if not set(chosen) & outright for d in group if d in outright} - r.prefer
            if better:
                r.prefer |= better
                continue
            if set(plan.order) - r.anyway:
                r.anyway |= set(plan.order)
                continue
            break
        cyc = plan.cycle
        # an optional dependency placed first because it is in the plan anyway closes a
        # cycle: the cycle's last such edge goes back to placing it as before (that keeps
        # the edges near the top, e.g. gtk3 -> cups, and gives up ones deep in the chain)
        soft = [(a, b) for a, b in zip(cyc, cyc[1:]) if (a, b) in plan.anyway_edges]
        if soft:
            r.not_before.add(soft[-1])
            continue
        # a runtime dependency moved before its package (for a rebuild) that closes a
        # cycle goes back to after it
        back = {(a, b) for a, b in zip(cyc, cyc[1:]) if (a, b) in plan.promoted} - r.keep_runtime
        if back:
            r.keep_runtime |= back
            continue
        # a package placed right after the one built without it that closes a cycle:
        # placed later instead, once the cycle's outermost package still being placed
        # (cyc[0], below it on the stack) is placed; if the cycle starts at it, once
        # the requested package's build dependencies are
        grown = False
        for n in cyc:
            if n not in plan.after_of:
                continue
            pair = (plan.after_of[n], n)
            if pair in r.late and r.late[pair] is None:
                continue
            wait = None if cyc.index(n) == 0 else r.late.get(pair, frozenset()) | {cyc[0]}
            if pair not in r.late or wait != r.late[pair]:
                r.late[pair] = wait
                grown = True
        if grown:
            continue
        # break the cycle at an edge A -> B where B's meta.rebuilds lists A
        edge = next(((a, b) for a, b in zip(cyc, cyc[1:])
                     if a in r.metas.get(b, {}).get("rebuilds", []) and (a, b) not in r.deferred), None)
        if edge is None:
            return plan
        r.deferred.add(edge)
    for n, why in plan.reason.items():
        if ANYWAY in why and n in reasons:  # "required by evdev; before xdotool, which can use it"
            plan.reason[n] = f"{reasons[n]}; before {why.rsplit(' by ', 1)[1]}, which can use it"
    _predict_rebuilds(plan, installed, r.metas, rebuild_installed)
    find_downgrades(plan, installed, index)
    find_other_marks(plan, installed, index)
    return plan


def find_other_marks(plan: Plan, installed: dict[str, dict], index: dict[str, str]) -> None:
    """plan.other_marks: the installed packages marked for a rebuild that this
    database doesn't have, by the database their record names. A plan here can't
    rebuild them, and what it builds may need them: after Python, lfs_db's meson
    and setuptools are marked, and install_db's packages are built with them."""
    root = settings.get().db_root
    others: dict[str, dict[str, str]] = {}  # the other databases' indexes, read when needed

    def holder(name: str) -> str | None:
        """For a record from before records named their database: the other one that has name."""
        if not others:
            others.update({d.name: load_index(d) for d in database_dirs(root.parent) if d != root})
        return next((db for db, idx in others.items() if name in idx), None)

    for n, entry in sorted(installed.items()):
        if not entry.get("needs_rebuild") or n in index:
            continue
        db = (entry.get("installed") or {}).get("db") or holder(n)
        if db and db != root.name:
            plan.other_marks.setdefault(db, {})[n] = entry["needs_rebuild"]


def find_downgrades(plan: Plan, installed: dict[str, dict], index: dict[str, str]) -> None:
    """plan.downgrades: what the plan would build at an older version than the one
    installed (a database older than the package, e.g. sol-pkg installed from a
    newer release tarball than its database knows)."""
    rebuilt = [r for rs in plan.rebuilds.values() for r in rs]
    for n in [*plan.order, *rebuilt]:
        have = installed.get(n, {}).get("version")
        db = plan.versions.get(n)
        if db is None and n in index:
            db = plan.versions[n] = load_json(settings.get().db_root / index[n])["meta"]["version"]
        if have and db and compare_versions(db, have) < 0:
            plan.downgrades[n] = (have, db)


def _predict_rebuilds(plan: Plan, installed: dict[str, dict], metas: dict[str, dict],
                      rebuild_installed: bool) -> None:
    """Which rebuilds the install will do (the runner applies the same rule as it goes)."""
    present, to_come = set(installed), set(plan.order)
    for n in plan.order:
        present.add(n)
        to_come.discard(n)
        for r in metas[n].get("rebuilds", []):
            if r not in present or r == n or r in to_come:  # to_come: built after n anyway
                continue
            if r in plan.walk or rebuild_installed or r in metas[n].get("rebuilds_always", []):
                plan.rebuilds.setdefault(n, []).append(r)
            else:
                plan.marks.setdefault(n, []).append(r)


def _resolve_once(r: _Request) -> Plan:
    """One try at an order: a plan, one with a cycle to break, or one to restart."""
    targets, installed, index, config = r.targets, r.installed, r.index, r.config
    recommended, required = r.recommended, r.required
    plan = Plan(required_options=required)
    state: dict[str, str] = {}   # "visiting" while its build deps are being placed, then "done"
    stack: list[str] = []

    def meta(name: str) -> dict:
        if name not in r.metas:
            data = load_json(settings.get().db_root / index[name])
            r.metas[name] = data["meta"]
            r.odefs[name] = package_options.definitions(data)
            r.files[name], r.gates[name] = data, test_gates(data)
        plan.versions[name] = r.metas[name]["version"]
        plan.files[name] = r.files[name]
        return r.metas[name]

    def wanted(name: str) -> list[tuple[str, str, bool]]:
        """(dependency, kind, runtime only) for the dependencies that are pulled in."""
        deps = meta(name)["dependencies"]
        runtime = set(deps.get("runtime", []))
        # a package name lists in meta.rebuilds is rebuilt right after it and uses it at
        # once, so what name needs to run must be there before it (glycin: bubblewrap,
        # which the gdk-pixbuf rebuild's image loading runs). Not the rebuilt packages
        # themselves (vulkan-loader: mesa), and not where that would be a build cycle
        rebuilt = meta(name).get("rebuilds", [])
        promote = {d for d in runtime if d not in rebuilt and (name, d) not in r.keep_runtime} if rebuilt else set()
        runtime -= promote
        cfg_with = config.with_for(name) if config else set()
        leave_out = set(r.without) | (config.without_for(name) if config else set())
        # options switched on or off (command line for the targets, system.toml)
        defs = r.odefs.get(name, {})
        decided = package_options.explicit(defs, name, config, r.cli_options if name in targets else None,
                                           r.all_options and name in targets, required.get(name))
        # the book's test time only where a test step runs (svt-av1's are [opt:tests], off)
        on = lambda o: decided[o][0] if o in decided else defs.get(o, {}).get("default", bool(defs.get(o, {}).get("needs")))
        if not tests_run(r.gates[name], on):
            plan.no_tests.add(name)
        # PKG:OPTION needs of the options switched on: that option on for PKG too
        for o, (on, _) in decided.items():
            for n in defs[o].get("needs", []) if on else []:
                pkg, _, opt = n.partition(":")
                if opt and opt not in required.get(pkg, {}):
                    required.setdefault(pkg, {})[opt] = f"{name}'s {o}"
                    if state.get(pkg):  # placed (or looked at) before this was known
                        raise _Restart
        need = package_options.need_package
        opt_on = {need(n): o for o, (on, _) in decided.items() if on for n in defs[o].get("needs", [])}
        opt_off = {need(n): o for o, (on, _) in decided.items() if not on
                   for n in defs[o].get("needs", []) if need(n) not in opt_on}
        picked, passed_over = pick_alternatives(name, deps, recommended, opt_on, opt_off,
                                                r.with_optional | cfg_with, leave_out)
        out = []
        for kind in KINDS:
            for d in deps.get(kind, []):
                if d in passed_over:
                    continue
                if d in picked:
                    out.append((d, picked[d], d in runtime))
                elif kind == "required":
                    out.append((d, kind, d in runtime))
                elif d in opt_on:
                    out.append((d, f"{kind} (option {opt_on[d]})", d in runtime))
                elif d in opt_off:
                    if kind == "recommended" and recommended and d not in plan.left_out.setdefault(name, []):
                        plan.left_out[name].append(d)
                elif kind == "recommended" and recommended:
                    if d in leave_out:
                        if d not in plan.left_out.setdefault(name, []):
                            plan.left_out[name].append(d)
                    else:
                        out.append((d, kind, d in runtime))
                elif kind == "optional" and d in r.with_optional:
                    out.append((d, kind, d in runtime))
                elif kind == "optional" and d in cfg_with:
                    out.append((d, "optional (system.toml)", d in runtime))
                elif (d in installed and d in index and marked(d) and d not in leave_out and d not in runtime
                      and d not in DOC_TOOLS and (name, d) not in r.not_before):
                    # installed, name's build finds it, but it needs a rebuild itself:
                    # rebuilt first (glib2 after Python: gobject-introspection's
                    # g-ir-doc-tool only if markdown, a module for the old Python
                    # until it is rebuilt, loads). Dropped where it closes a cycle
                    out.append((d, f"{kind} (installed)", False))
                    plan.anyway_edges.add((name, d))
                elif (d in r.anyway and d not in leave_out and d not in runtime and d not in DOC_TOOLS
                      and (name, d) not in r.not_before):
                    out.append((d, f"{kind} {ANYWAY}", False))
                    plan.anyway_edges.add((name, d))
        if promote:
            plan.promoted |= {(name, d) for d, _, _ in out if d in promote}
            out = [(d, f"{k} (runtime; before it for its rebuild of {', '.join(rebuilt)})" if d in promote else k, rt)
                   for d, k, rt in out]
        return out

    def pick_alternatives(name, deps, recommended, opt_on, opt_off, named, leave_out):
        """(dependency -> why it is pulled in, the alternatives that aren't) for name's
        required and recommended one_of groups."""
        picked, passed_over = {}, set()
        records = []
        for group in one_of_groups(deps):
            kind = next((k for k in KINDS if group[0] in deps.get(k, [])), "optional")
            if kind == "optional" or (kind == "recommended" and not recommended):
                continue  # pulled in (or not) like any other dependency of that kind
            usable = [d for d in group if d not in leave_out and d not in opt_off]
            chosen, why = [d for d in group if d in opt_on or d in named], "named"
            if not chosen:
                # one package in two groups (scenefx: GBM and OpenGL, both from Mesa)
                chosen, why = [d for d in usable if d in picked][:1], "picked for another group"
            if not chosen:
                chosen, why = [d for d in usable if d in installed][:1], "installed"
            if not chosen:
                chosen, why = [d for d in usable if d in r.prefer][:1], "needed by another package in this plan"
            if not chosen:
                chosen, why = [d for d in usable if state.get(d) or d in targets][:1], "in this plan"
            if not chosen:
                chosen, why = [d for d in usable if d in index][:1], "the first the book lists that is packaged"
            if not chosen:
                chosen, why = usable[:1], "the first the book lists"
            if not chosen and kind == "required":
                chosen, why = group[:1], "all were left out, but one is required"
            if not chosen:
                plan.left_out.setdefault(name, []).extend(d for d in group if d not in plan.left_out[name])
                why = "all left out"
            label = f"{kind} (one of {' / '.join(group)})"
            picked.update({d: label for d in chosen})
            passed_over.update(d for d in group if d not in chosen)
            records.append((group, chosen, why))
        if records:
            plan.alternatives[name] = records
        return picked, passed_over - set(picked)  # passed over in one group, picked in another

    def need_dependency_options(name: str, pulled_in: set[str]) -> None:
        """meta.dependency_options of a package being built: those options on for the
        dependencies it pulls in (notification-daemon: libcanberra built with gtk3)."""
        for dep, opts in (meta(name).get("dependency_options") or {}).items():
            if dep not in pulled_in:
                continue
            for opt in opts:
                if opt not in required.get(dep, {}):
                    required.setdefault(dep, {})[opt] = name
                    if state.get(dep):  # placed (or looked at) before this was known
                        raise _Restart

    def built_without(name: str) -> list[str]:
        """Options other packages need on that name's install record says were off."""
        built = (installed[name].get("installed") or {}).get("options")
        return [] if built is None else [o for o in required.get(name, {}) if not built.get(o)]

    def marked(name: str) -> list[str]:
        """What installed name is marked to be rebuilt after (meta.rebuilds of a package
        installed since, whose own run didn't rebuild it, or failed to)."""
        return list(installed[name].get("needs_rebuild") or [])

    def still_without(name: str, deps_wanted) -> list[tuple[str, str]]:
        """(dependency, why) that installed name was built without to break a cycle, in a
        run that stopped before it came (gdk-pixbuf without glycin): it is still to be
        installed, and name rebuilt after it. Not one this plan leaves out."""
        owed = installed[name].get("built_without") or []
        return [(d, f"{kind} by {name} (installed, built without it)") for d, kind, runtime_only in deps_wanted
                if d in owed and d not in installed and d in index and not runtime_only]

    def place_after(name: str, after: list[tuple[str, str]]) -> None:
        """Place what name is built without first, now that name is there: right after it,
        or after the packages it has to wait for (late)."""
        for dep, dep_why in after:
            wait = r.late.get((name, dep), frozenset())
            if wait is None:
                pending.append((dep, dep_why))
            elif any(state.get(w) != "done" for w in wait):
                waiting.append((name, dep, dep_why, wait))
                pending.append((dep, dep_why))  # in case one of them isn't placed after all
            else:
                plan.after_of.setdefault(dep, name)
                visit(dep, dep_why, runtime_only=True)

    def upgraded(name: str) -> bool:
        """With upgrade: whether name is a target installed with an older version."""
        return (r.upgrade and name in targets and not installed[name].get("provided_by")
                and compare_versions(meta(name)["version"], installed[name].get("version") or "") > 0)

    def visit(name: str, why: str, runtime_only: bool = False) -> None:
        if name in installed and name in index and built_without(name):
            missing = built_without(name)
            why = (f"{why}; rebuilt with {', '.join(missing)} on, for "
                   f"{', '.join(sorted({required[name][o] for o in missing}))}")
        elif name in installed and name in index and marked(name):
            # rebuilt before anything in the plan uses it (gdk-pixbuf, marked by glycin
            # when its rebuild failed: built without glycin, it loads no images)
            by = marked(name)
            why = f"{why}; rebuilt, marked since {', '.join(by)} {'was' if len(by) == 1 else 'were'} installed"
        elif name in installed and name in index and upgraded(name):
            why = f"{why}; upgraded from {installed[name].get('version')}"
        elif name in installed:
            plan.installed.setdefault(name, why)
            if installed[name].get("provided_by"):
                plan.provided[name] = installed[name]["provided_by"]
            if name not in index or state.get(name):
                return
            state[name] = "done"
            if installed[name].get("version") != meta(name)["version"]:
                plan.outdated[name] = (installed[name].get("version", "?"), meta(name)["version"])
                if (from_db := (installed[name].get("installed") or {}).get("db")):
                    plan.outdated_db[name] = from_db
            # its build dependencies were there when it was built, but a runtime
            # one may be missing, e.g. when an earlier run stopped after it
            deps_wanted = wanted(name)
            for dep, kind, runtime_only in deps_wanted:
                if runtime_only:
                    pending.append((dep, f"{kind} at runtime by {name} (installed)"))
            if r.upgrade:
                # through it to the packages to upgrade that it requires, so they come
                # in the order the whole chain gives (lfs_db: each package requires
                # the one before it in the book, so zlib comes before openssl, though
                # the installed ones between them aren't built). Not into one still
                # being placed: that would make a cycle of what isn't built
                for dep, kind, runtime_only in deps_wanted:
                    if kind.startswith("required") and not runtime_only and dep in installed \
                            and state.get(dep) != "visiting":
                        visit(dep, f"{kind} by {name}")
            place_after(name, still_without(name, deps_wanted))
            return
        if name not in index:
            plan.missing.setdefault(name, []).append(why)
            return
        if state.get(name) == "done":
            return
        by = next((p for p in r.provides.get(name, []) if p in plan.order), None)
        if by:  # placed earlier in this plan, and it builds name too
            plan.installed.setdefault(name, why)
            plan.provided[name] = f"{by} (earlier in this plan)"
            plan.provided_in_plan.add(name)
            state[name] = "done"
            return
        if state.get(name) == "visiting":
            if runtime_only:  # an ancestor still being placed: it is installed soon after
                return
            plan.cycle = stack[stack.index(name):] + [name]
            raise _Cycle
        state[name] = "visiting"
        stack.append(name)
        after = []
        deps_wanted = wanted(name)
        need_dependency_options(name, {d for d, _, _ in deps_wanted})
        for dep, kind, runtime_only in deps_wanted:
            if runtime_only:
                # only needed once name is used: placed after everything the requested
                # package needs to build, so a runtime dependency that itself needs one
                # of name's dependents (xdg-desktop-portal -> its -wlr backend, which
                # recommends the -gtk one being built) doesn't look like a build cycle
                pending.append((dep, f"{kind} at runtime by {name}"))
            elif (name, dep) in r.deferred:
                plan.built_without.setdefault(name, []).append(dep)
                after.append((dep, f"{kind} by {name}"))
            else:
                visit(dep, f"{kind} by {name}")
        stack.pop()
        state[name] = "done"
        plan.order.append(name)
        plan.reason[name] = why
        place_after(name, after)
        # what waited for name (and the others it waits for, placed already) comes now
        for entry in [e for e in waiting if name in e[3] and all(state.get(w) == "done" for w in e[3])]:
            waiting.remove(entry)
            a, dep, dep_why, _ = entry
            plan.after_of.setdefault(dep, a)
            visit(dep, dep_why, runtime_only=True)

    pending: list[tuple[str, str]] = []
    # (A, B, why, packages B waits for): B, which A is built without first, comes right
    # after the last of those is placed (late)
    waiting: list[tuple[str, str, str, frozenset[str]]] = []
    try:
        for t in targets:
            visit(t, "requested")
            while pending:
                dep, why = pending.pop(0)
                visit(dep, why, runtime_only=True)
    except _Cycle:
        plan.order = []
    except _Restart:
        plan.restart = True
    return plan


def format_minutes(minutes: float) -> str:
    if minutes < 1:
        return "<1m"
    m = round(minutes)
    return f"{m}m" if m < 60 else f"{m // 60}h{m % 60:02d}m"


def test_gates(data: dict) -> list[list[tuple[bool, str]]]:
    """For each [test] step, the opt:/opt-not: tags it runs under: [(want on, option)]."""
    gates = []
    for cmd in data.get("installation", []):
        step = parse_step(cmd) if isinstance(cmd, str) else None
        if step and "test" in step[1]:
            gates.append([ot for t in step[1] if (ot := package_options.option_tag(t))])
    return gates


def tests_run(gates: list[list[tuple[bool, str]]], on) -> bool:
    """Whether a [test] step runs, given test_gates(data) and on(option) -> bool:
    some test step's opt:/opt-not: tags all match (lvm2's are [opt:tests], off)."""
    return any(all(on(o) == want for want, o in gate) for gate in gates)


def _file_of(plan: Plan, name: str) -> dict:
    if name not in plan.files:
        index = load_index()
        data = plan.files[name] = load_json(settings.get().db_root / index[name]) if name in index else {}
        if not test_gates(data):
            plan.no_tests.add(name)
    return plan.files[name]


def print_plan(targets: list[str], plan: Plan, skip_tests: bool = False, kernel_notes: list[str] = (),
               records: dict[str, dict] | None = None) -> None:
    """skip_tests: leave the book's extra time for tests out of the estimates.
    kernel_notes: kernel.notes() for the plan, printed with the others. records:
    this machine's installed_packages, for the time each package took last."""
    if plan.cycle:
        print("Cannot order these: they need each other to build:")
        print("  " + " -> ".join(plan.cycle))
        print("Break the cycle: install one of them without the next (e.g. --no-recommended,")
        print("or build it by hand and record it with 'sol-pkg add'), as the book describes.")
        return
    if plan.order:
        width = max(len(f"{n} {plan.versions[n]}") for n in plan.order)
        total, tests_total, minutes, unknown, last, wide = 0.0, 0.0, 0.0, [], 0, False

        def estimate(name: str) -> str:
            nonlocal total, tests_total, minutes, last, wide
            data = _file_of(plan, name)
            tests = not skip_tests and name not in plan.no_tests
            found = sbu.estimate(settings.get(), data, tests, (records or {}).get(name))
            if found is None:
                unknown.append(name)
                return "?"
            total += sbu.run_sbu(data, tests) or 0
            tests_total += (data.get("sbu_tests") or 0) if tests else 0
            minutes += found.minutes
            last += found.last
            wide = wide or not found.last and sbu.is_wide(data.get("sbu_jobs"))
            return format_minutes(found.minutes)

        print(f"To install {', '.join(targets)}:")
        for i, n in enumerate(plan.order, 1):
            without = f"; built without {', '.join(plan.built_without[n])} first" if n in plan.built_without else ""
            print(f"  {i:3d}. {f'{n} {plan.versions[n]}':<{width}} {estimate(n):>6}  {plan.reason[n]}{without}")
            for r in plan.rebuilds.get(n, []):
                print(f"       {'':<{width}} {estimate(r):>6}  then rebuild {r} ({n} lists it in meta.rebuilds)")
        tests_part = f", of which tests {tests_total:.1f} SBU" if tests_total else ""
        print(f"\nEstimated build time: {total:.1f} SBU{tests_part}, about "
              f"{format_minutes(minutes)} at {sbu.rates_text(settings.get(), wide)}"
              + (f"; {last} by the time of the last build here" if last else ""))
        if unknown:
            print(f"  no estimate for {len(unknown)}: {', '.join(unknown)}")
        for n, deps_ in sorted(plan.left_out.items()):
            if n in plan.order:
                print(f"note: {n} is built without its recommended {', '.join(deps_)} "
                      "(--without or system.toml)")
        for n, groups in sorted(plan.alternatives.items()):
            if n not in plan.order:
                continue
            for group, chosen, why in groups:
                if chosen:
                    print(f"note: {n} needs one of {', '.join(group)}: {', '.join(chosen)} ({why}; "
                          "--with NAME or system.toml `with` picks another)")
        for n, opts_ in sorted(plan.required_options.items()):
            if n in plan.order:
                for o, who in opts_.items():
                    print(f"note: {n} is built with its option {o} on: {who} needs it")
        for n, by in sorted(plan.provided.items()):
            print(f"note: {n} is not built on its own: {by} builds it too (meta.provides)")
        for n, rs in plan.marks.items():
            print(f"note: {n} lists {', '.join(rs)} in meta.rebuilds; {'it is' if len(rs) == 1 else 'they are'} "
                  "installed and will be marked as needing a rebuild (--rebuilds: rebuild in this run)")
        for line in kernel_notes:
            print(line)
    else:
        print(f"Nothing to install: {', '.join(targets)} {'is' if len(targets) == 1 else 'are'} installed.")
    names = sorted(n for n in plan.installed if n not in targets and n not in plan.provided_in_plan)
    if names:
        print(f"\nAlready installed ({len(names)}): {', '.join(names)}")
    # requested, but installed: left out of a plan that builds others (alone, "Nothing to install" says it)
    requested = sorted(n for n in targets if n in plan.installed and n not in plan.provided_in_plan)
    if plan.order and requested:
        print(f"Requested, already installed ({len(requested)}): {', '.join(requested)} (not built again; "
              f"install {'it' if len(requested) == 1 else 'them'} without --with-deps to rebuild)")
    for n, (have, db) in sorted(plan.outdated.items()):
        older = " (older)" if compare_versions(db, have) < 0 else ""
        here = settings.get().db_label
        # dbus in lfs_db's plan, installed from install_db, which has that version
        source = f" from {plan.outdated_db[n]}" if plan.outdated_db.get(n, here) != here else ""
        print(f"note: {n} {have} is installed{source}; {here} has {db}{older} (not rebuilt)")
    for n, (have, db) in sorted(plan.downgrades.items()):
        print(f"DOWNGRADE: {n} {have} is installed, and {settings.get().db_label} has the older {db}: the plan builds "
              f"{db} over it (install takes it only with --downgrade)")
    for db, marked in sorted(plan.other_marks.items()):
        since = sorted({t for ts in marked.values() for t in ts})
        print(f"note: marked for a rebuild in {db}, which a plan here can't rebuild: {', '.join(marked)} "
              f"(since {', '.join(since)} {'was' if len(since) == 1 else 'were'} installed). What this plan "
              f"builds may need them; rebuild them first: sol-pkg --db {db} install --with-deps {' '.join(marked)}")
    if plan.missing:
        print(f"\nNot in {settings.get().db_label} (write a package, or record it with 'sol-pkg add NAME=VERSION'):")
        for n, why in sorted(plan.missing.items()):
            print(f"  {n:<20} {'; '.join(why)}")


def parse_opt_arg(value: str) -> dict[str, bool]:
    """--opt docs,zimg=off -> {"docs": True, "zimg": False}."""
    out = {}
    for part in (p.strip() for p in value.split(",")):
        if not part:
            continue
        name, _, state = part.partition("=")
        if state not in ("", "on", "off", "yes", "no", "true", "false"):
            raise ValueError(f"--opt {part}: use NAME, NAME=on or NAME=off")
        if not package_options.NAME_RE.match(name):
            raise ValueError(f"--opt {part}: '{name}' is not an option name")
        out[name] = state in ("", "on", "yes", "true")
    if not out:
        raise ValueError("--opt needs option names, e.g. --opt docs or --opt wallpaper=off")
    return out


@dataclass
class PlanOptions:
    """The options that change a plan, as sol-pkg deps and sol-pkg kernel take them."""
    recommended: bool = True
    with_optional: set[str] = field(default_factory=set)
    without: set[str] = field(default_factory=set)
    options: dict[str, bool] = field(default_factory=dict)
    all_options: bool = False
    use_config: bool = True
    skip_tests: bool = False
    installed_path: Path | None = None

    def take(self, arg: str, rest) -> bool:
        """Whether arg is one of these; its value is taken from rest (an iterator).
        A ValueError says what is wrong with it."""
        if arg == "--no-recommended":
            self.recommended = False
        elif arg in ("--with", "--without"):
            names = {v.strip() for v in option_value(arg, rest, "package names").split(",") if v.strip()}
            (self.with_optional if arg == "--with" else self.without).update(names)
        elif arg == "--no-config":
            self.use_config = False
        elif arg == "--opt":
            self.options.update(parse_opt_arg(next(rest, "")))
        elif arg == "--optional":
            self.all_options = True
        elif arg == "--skip-tests":
            self.skip_tests = True
        elif arg == "--installed":
            self.installed_path = Path(option_value(arg, rest, "a file"))
        else:
            return False
        return True


def option_value(arg: str, rest, what: str) -> str:
    """The value of option arg, the next of rest; a ValueError without one."""
    value = next(rest, "")
    if not value:
        raise ValueError(f"{arg} needs {what}")
    return value


def main(argv: list[str]) -> int:
    opts, targets, rebuild_installed, upgrade = PlanOptions(), [], False, False
    it = iter(argv)
    try:
        for a in it:
            if a in ("-h", "--help"):
                print(__doc__)
                return 0
            if a == "--rebuilds":
                rebuild_installed = True
            elif a == "--upgrade":
                upgrade = True
            elif opts.take(a, it):
                pass
            elif a.startswith("-"):
                raise ValueError(f"unknown option {a}")
            else:
                targets.append(a)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    if not targets:
        print(__doc__)
        return 2

    path = opts.installed_path or settings.get().installed_path
    if path.is_file():
        installed = load_json(path)["installed_packages"]
    elif opts.installed_path is not None:
        print(f"error: {path} does not exist", file=sys.stderr)
        return 1
    else:
        import installed_db
        if (problem := installed_db.lost_records()):
            print(f"error: {problem}", file=sys.stderr)
            return 1
        print(f"note: no {path}: planned as if nothing is installed")
        installed = {}
    index = load_index()
    unknown = [t for t in targets if t not in index and t not in installed]
    if unknown:
        print(f"error: not in {settings.get().db_label}: {', '.join(unknown)}", file=sys.stderr)
        return 1

    import system_config
    try:
        config = system_config.load(enabled=opts.use_config)
    except system_config.ConfigError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    without = frozenset(opts.without)
    plan = resolve(targets, installed, opts.recommended, frozenset(opts.with_optional), rebuild_installed,
                   without, config, opts.options, opts.all_options, upgrade)
    kernel_notes = []
    # with --installed the plan is another system's: the running kernel isn't its
    if plan.ok and opts.installed_path is None:
        import kernel
        kernel_notes = kernel.notes(
            kernel.plan_sources(plan, targets, installed, config, opts.options, opts.all_options, opts.skip_tests,
                                without),
            kernel.hint_args(opts.skip_tests, opts.use_config, without, opts.options, opts.all_options), targets)
    # nor are its build times this machine's
    print_plan(targets, plan, opts.skip_tests, kernel_notes, installed if opts.installed_path is None else None)
    return 0 if plan.ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
