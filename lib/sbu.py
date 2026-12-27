"""How long a build takes on this machine: for plans, the running install and
sol-pkg status.

A package built here before takes as long as its last build did, scaled by the
book's SBU if that changed (another version, or tests on or off). Any other takes
the book's SBU times the minutes per SBU: sbu_minutes, a number or "auto".

sbu_minutes = "auto" learns the minutes per SBU from this machine's own builds.
Each install record has the build's time (build_seconds: the steps only, not
downloads or pauses) and, since 0.5.1, the book's SBU for what that build ran
("sbu": the package's sbu, plus its sbu_tests if a test step ran). The minutes
per SBU are the total time of the builds counted divided by their total SBU, so
a long build weighs more than a short one.

A build counts if:
  - it is of at least sbu_auto_min_sbu SBU (default 1). Small builds are mostly
    configure and other fixed costs, which SBUs don't scale with. On one
    machine's 544 builds, the average of each build's minutes per SBU was 2.2,
    against 2.9 for the 69 builds of 1 SBU or more (by totals: 3.1 and 3.3);
  - it has an SBU figure. A record from before 0.5.1 has none; its package file's
    is used when the version is the one installed and it's certain whether
    tests ran (they were skipped, or the package has no test time).

What the book times with 8 jobs (the package's sbu_jobs: LLVM, Qt 6, Plasma) has
a rate of its own. A machine with fewer cores can't keep up with such a figure:
on one with 4 cores those builds took 3.6 minutes per SBU, and the others about 2.

Until the builds counted add up to MIN_TOTAL_SBU, sbu_auto_default (default 3)
is used, so that one odd build can't set the value; for the 8-job figures, the
rate of the others.
"""
import json
from pathlib import Path
from typing import NamedTuple

from text import plural

MIN_TOTAL_SBU = 10.0
WIDE_JOBS = 8  # a book time with this many jobs or more has its own rate; sbu_jobs is only set for those


class Learned(NamedTuple):
    minutes: float = 0.0
    sbu: float = 0.0
    builds: int = 0


class Estimate(NamedTuple):
    minutes: float
    last: bool = False  # from the package's last build here, not the book's SBU


def is_wide(sbu_jobs: int | None) -> bool:
    return (sbu_jobs or 0) >= WIDE_JOBS


def run_sbu(data: dict, tests_ran: bool) -> float | None:
    """The book's SBU for a build: the package's, plus its tests' if they ran."""
    if data.get("sbu") is None:
        return None
    return data["sbu"] + ((data.get("sbu_tests") or 0) if tests_ran else 0)


def _test_steps(data: dict) -> bool:
    import deps  # here: deps imports settings, which imports this
    return bool(deps.test_gates(data))


def record_sbu(record: dict, package) -> float | None:
    """The SBU a recorded build stands for: its own "sbu", or for an older record the
    package file's (package(): its data or None) when that is certain."""
    inst = record.get("installed") or {}
    if "sbu" in inst:
        return inst["sbu"]
    data = package()
    if not data or data.get("sbu") is None or data.get("meta", {}).get("version") != record.get("version"):
        return None
    if inst.get("skip_tests") or not data.get("sbu_tests") or not _test_steps(data):
        return data["sbu"]
    return None  # tests may or may not have run (if: tags, a console without a display)


def record_wide(record: dict, package) -> bool:
    """Whether the book times a recorded build with 8 jobs: its own "sbu_jobs", or
    for a record from before 0.6.0 the package file's (package(): its data or None)."""
    inst = record.get("installed") or {}
    return is_wide(inst["sbu_jobs"] if "sbu_jobs" in inst else (package() or {}).get("sbu_jobs"))


def learn(installed: dict, package, min_sbu: float) -> tuple[Learned, Learned]:
    """The builds that count, from the installed_packages of installed.json: those the
    book times with 8 jobs second, the others first. package(name): its data or None."""
    found = [Learned(), Learned()]
    for name, record in installed.items():
        seconds = (record.get("installed") or {}).get("build_seconds")
        if not seconds:
            continue
        sbu = record_sbu(record, lambda: package(name))
        if sbu is None or sbu < min_sbu or sbu <= 0:
            continue
        kind = record_wide(record, lambda: package(name))
        minutes, total, count = found[kind]
        found[kind] = Learned(minutes + seconds / 60, total + sbu, count + 1)
    return found[0], found[1]


def _package_finder(s):
    """name -> package data, looked up in this database, then in the others in
    db_dir (chapter 8's records are lfs_db's, in the same installed.json)."""
    from packages import build_index, database_dirs  # here: packages imports settings
    index: dict[str, Path] = {}  # read when a record needs it: only those from before 0.5.1 do

    def find(name: str) -> dict | None:
        if not index:
            for root in [s.db_root] + [d for d in database_dirs(s.db_dir) if d != s.db_root]:
                for found, rel in build_index(root)[0].items():
                    index.setdefault(found, root / rel)
        try:
            return json.loads(index[name].read_text())
        except (KeyError, OSError, json.JSONDecodeError):
            return None
    return find


def minutes_per_sbu(s) -> tuple[float, float, str]:
    """(minutes per SBU, the same for what the book times with 8 jobs, where they come
    from) for settings s with sbu_minutes = "auto"."""
    try:
        installed = json.loads(s.installed_path.read_text()).get("installed_packages", {})
    except (OSError, json.JSONDecodeError, AttributeError):
        installed = {}
    most, wide = learn(installed, _package_finder(s), s.sbu_auto_min_sbu)
    builds = f"{plural(most.builds, 'build')} of {s.sbu_auto_min_sbu:g} SBU or more"
    if most.sbu < MIN_TOTAL_SBU:
        rate = s.sbu_auto_default
        origin = (f"auto: sbu_auto_default until the builds add up to {MIN_TOTAL_SBU:g} SBU "
                  f"({builds}, {most.sbu:.1f} SBU so far)")
    else:
        rate = round(most.minutes / most.sbu, 2)
        origin = f"auto: {builds} in {s.installed_path} ({most.sbu:.1f} SBU in {most.minutes:.0f} min)"
    if wide.sbu < MIN_TOTAL_SBU:
        return rate, rate, origin
    wide_rate = round(wide.minutes / wide.sbu, 2)
    return rate, wide_rate, (f"{origin}; {wide_rate:g} for the book's 8-job times "
                             f"({plural(wide.builds, 'build')}, {wide.sbu:.1f} SBU in {wide.minutes:.0f} min)")


def estimate(s, data: dict, tests_run: bool, record: dict | None = None) -> Estimate | None:
    """How long a build of a package (data: its file) takes with settings s, with its
    tests or not. record: its install record on this machine, if it has one. None
    without an SBU figure, unless it was built here before."""
    now = run_sbu(data, tests_run)
    inst = (record or {}).get("installed") or {}
    seconds = inst.get("build_seconds")
    if seconds and not inst.get("skipped"):  # with steps skipped, the time isn't the package's
        if now is None:
            return Estimate(seconds / 60, True)
        then = record_sbu(record, lambda: data)
        if then:
            return Estimate(seconds / 60 * now / then, True)
    if now is None:
        return None
    return Estimate(now * (s.sbu_minutes_wide if is_wide(data.get("sbu_jobs")) else s.sbu_minutes))


def rates_text(s, wide: bool = True) -> str:
    """'2.39 min per SBU, 3.57 for the book's 8-job times' (wide: with the second, if it differs)."""
    text = f"{s.sbu_minutes:g} min per SBU"
    if wide and s.sbu_minutes_wide != s.sbu_minutes:
        text += f", {s.sbu_minutes_wide:g} for the book's 8-job times"
    return text
