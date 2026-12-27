"""sol-pkg status: the install running now (or the last one), from another terminal.

Usage: status.py [-a|--all]

Shows the command, how long it has run, each package of its plan with how long
it took (done), the step running now with its status line (lines, share done,
time left; see runner.py), and what is still to come with an estimate: how long
the package's last build here took ("last time"), else the book's SBU
(sbu_minutes in sol-pkg.toml). With sbu_minutes = "auto" the estimates follow what
the run's own builds teach. Of the packages done, only the last few are listed;
--all lists every one.

The runner writes this to /var/lib/sol-pkg/run.json when an install starts and
after each package; the step running now writes its status line to step.json in
the build's state directory (SOURCES_DIR/.state/<pkg>-<ver>/) every few seconds.
No root needed.
"""
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

import deps
import sbu
import settings
from text import format_duration, plural

DONE_SHOWN = 5  # the last packages done, without --all


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:  # root's, and we aren't root
        return True
    return True


def read_json(path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def when(ts: float) -> str:
    t = datetime.fromtimestamp(ts)
    return t.strftime("%H:%M" if t.date() == datetime.now().date() else "%b %d %H:%M")


def build_state_dir(db: str | None) -> Path:
    """The .state/ of the database the run is in: lfs_db's builds have their own
    sources directory, also when status is asked without --db."""
    here = settings.get()
    if not db or db == here.db_label:
        return here.build_state_dir
    return settings.load(env={**os.environ, "SOL_PKG_DB": db}).build_state_dir


def step_lines(entry: dict, state_dir: Path) -> list[str]:
    """The running package's step: 'step 7/12, 3m 10s: ninja' and its status line."""
    state = state_dir / entry["full"]
    progress = read_json(state / "progress.json")
    step = read_json(state / "step.json")
    if not progress:
        return ["preparing (unpacking, noting the files already installed)"]
    total = progress.get("total_steps", 0) - 1
    pos, selected = progress.get("pos", 0), progress.get("selected", [])
    if pos >= len(selected):
        return ["after its last step: writing the file list and install record"]
    idx = selected[pos]
    if not step or step.get("step") != idx or (step.get("started") or 0) < entry.get("started", 0):
        return [f"step {idx}/{total} ({pos + 1} of {len(selected)} to run)"]
    took = format_duration((step.get("ended") or time.time()) - step["started"])
    lines = [f"step {idx}/{total} ({pos + 1} of {len(selected)} to run), {took}: {step.get('label', '')}"]
    if step.get("ended"):
        lines.append("between steps")
    else:
        parts = [plural(step.get("lines", 0), "line")]
        if step.get("estimate"):
            parts.insert(0, step["estimate"])
        if step.get("last"):
            parts.append(step["last"])
        lines.append(" | ".join(parts))
    return lines


def main(argv: list[str]) -> int:
    if argv and argv[0] in ("-h", "--help"):
        print(__doc__.rstrip())
        return 0
    show_all = "-a" in argv or "--all" in argv
    unknown = [a for a in argv if a not in ("-a", "--all")]
    if unknown:
        print(f"status: unknown argument {unknown[0]} (status --help)", file=sys.stderr)
        return 2
    run = read_json(settings.get().run_path)
    if run is None:
        print(f"No install recorded ({settings.get().run_path}; installs started by an older sol-pkg aren't).")
        return 1
    now = time.time()
    pkgs = run.get("packages", [])
    running = run.get("finished") is None and alive(run.get("pid", 0))
    if run.get("finished"):
        state = f"{'finished' if run.get('status') == 'done' else 'failed'} at {when(run['finished'])}"
        took = run["finished"] - run["started"]
    elif running:
        state, took = "running", now - run["started"]
        if run.get("phase") == "fetching sources":
            state += ", fetching sources"
    else:
        state, took = "stopped (interrupted, or failed)", None
    done = [p for p in pkgs if p["state"] == "done"]
    print(run.get("command", "?") + (f"  (--db {run['db']})" if run.get("db") != "install_db" else "")
          + (f"  [sol-pkg {run['sol_pkg']}]" if run.get("sol_pkg") else ""))
    print(f"{state}; started {when(run['started'])}"
          + (f", {format_duration(took)}" if took is not None else "")
          + f"; {len(done)} of {len(pkgs)} done")

    width = max((len(p["full"]) + (10 if p["rebuild"] else 0) for p in pkgs), default=0)
    earlier = 0 if show_all else max(0, len(done) - DONE_SHOWN)
    if earlier:
        print(f"  ... {earlier} done before these (--all lists them)")
    skipped = 0
    for p in pkgs:
        if p["state"] == "done" and skipped < earlier:
            skipped += 1
            continue
        name = p["full"] + (" (rebuild)" if p["rebuild"] else "")
        book = deps.format_minutes(p["minutes"]) if p.get("minutes") is not None else "?"
        estimate = f" ({'last time' if p.get('last') else 'book'}: {book})" if p.get("minutes") else ""
        st = p["state"]
        if st == "running" and not running:
            st = "stopped"
        if st == "done" or st == "failed":
            what = format_duration(p["seconds"] or 0) + estimate
        elif st in ("running", "stopped"):
            what = (f"{format_duration(now - p['started'])} so far" if st == "running" else "")
            what += estimate
        else:
            what = f"~{book}"
        print(f"  {st:<8} {name:<{width}}  {what.strip()}")
        if st == "running":
            for line in step_lines(p, build_state_dir(run.get("db"))):
                print(f"  {'':<8} {line}")

    waiting = [p for p in pkgs if p["state"] == "waiting"]
    if waiting and (running or not run.get("finished")):
        minutes = sum(p["minutes"] or 0 for p in waiting)
        unknown = sum(1 for p in waiting if p.get("minutes") is None)
        last = sum(1 for p in waiting if p.get("last"))
        print(f"\nStill to come: {plural(len(waiting), 'package')}, about "
              f"{deps.format_minutes(minutes)} ({sbu.rates_text(settings.get())}"
              f"{f'; {last} by the time of the last build here' if last else ''}"
              f"{'; tests left out' if run.get('skip_tests') else ''})"
              + (f"; no estimate for {unknown}" if unknown else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
