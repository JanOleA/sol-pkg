#!/usr/bin/env python3
"""Run the installation steps of one package from install_db/.

Usage:
    runner.py PACKAGE [--optional] [--resume] [--keep] [--dry-run] [--user NAME]

    --optional   also run optional_installation after installation
    --resume     continue from the step that failed last time
    --keep       keep the unpacked source tree after a successful install
    --dry-run    print the steps (with placeholders filled in) and exit
    --user NAME  unprivileged user for 'user:' steps (default: builder)

Must run as root (except --dry-run). Source tarballs must already be in
SOURCES_DIR; downloading and dependency resolution are not handled yet.

How steps run:
  * Every step is a separate `bash -eo pipefail` process with stdin from
    /dev/null. 'root:' steps run as root, 'user:' steps as the build user.
  * The working directory and shell variables are saved after each step and
    restored before the next, so `cd build` or `export FOO=...` carry over
    regardless of which user runs the next step.
  * The source tree is unpacked in SOURCES_DIR (like /sources in LFS), so the
    book's relative paths such as ../foo-docs.tar.xz work unchanged.
  * {config-file:KEY[,DEST]} steps are written by the runner itself.
  * After each root step the source tree is chowned back to the build user.
  * Each step's output is shown and logged to LOGS_DIR/<pkg>-<ver>/.
"""
import ast
import hashlib
import json
import operator
import os
import pwd
import re
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

from validate_db import (
    CONFIG_FILE_RE,
    DB_ROOT,
    INDEX_PATH,
    PLACEHOLDER_NAME_RE,
    ROLE_PREFIX_RE,
    load_json,
    validate_item,
)

SOURCES_DIR = Path("/blfs_sources")
STATE_ROOT = SOURCES_DIR / ".state"
LOGS_ROOT = SOURCES_DIR / ".logs"
DEFAULT_BUILD_USER = "builder"
BASE_PATH = "/usr/bin:/usr/sbin"

# Appended to every step. Saves cwd and every shell variable that a fresh bash
# doesn't already have (listed in $__RUNNER_STATE/baseline).
STEP_EPILOGUE = r'''
__runner_status=$?
if [ "$__runner_status" -ne 0 ]; then exit "$__runner_status"; fi
pwd > "$__RUNNER_STATE/cwd"
{
    for __runner_v in $(compgen -v); do
        case "$__runner_v" in __runner_*|__RUNNER_*|_|BASH_*|FUNCNAME|PIPESTATUS) continue ;; esac
        grep -qxF -- "$__runner_v" "$__RUNNER_STATE/baseline" && continue
        declare -p -- "$__runner_v" 2>/dev/null || true
    done
} > "$__RUNNER_STATE/vars.sh.tmp"
mv -f -- "$__RUNNER_STATE/vars.sh.tmp" "$__RUNNER_STATE/vars.sh"
'''


class RunnerError(Exception):
    pass


# ---------------------------------------------------------------- build jobs

def system_nproc() -> int:
    return len(os.sched_getaffinity(0)) or 1


def system_mem_gb() -> int:
    with open("/proc/meminfo") as f:
        for line in f:
            if line.startswith("MemTotal:"):
                return max(1, int(line.split()[1]) // (1024 * 1024))
    return 1


_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
        ast.Div: operator.truediv, ast.FloorDiv: operator.floordiv}


def _eval_arith(node):
    if isinstance(node, ast.Expression):
        return _eval_arith(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_eval_arith(node.left), _eval_arith(node.right))
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return -_eval_arith(node.operand)
    raise RunnerError(f"unsupported expression in max_build_jobs: {ast.dump(node)}")


def build_jobs(max_build_jobs, nproc: int, mem_gb: int) -> int:
    """min(max_build_jobs, nproc + 1), at least 1. Default max is nproc + 1."""
    default = nproc + 1
    if max_build_jobs is None:
        limit = default
    elif isinstance(max_build_jobs, int):
        limit = max_build_jobs
    else:
        expr = max_build_jobs.replace("{nproc}", str(nproc)).replace("{mem_gb}", str(mem_gb))
        limit = int(_eval_arith(ast.parse(expr, mode="eval")))
    return max(1, min(limit, default))


def fill_placeholders(text: str, values: dict[str, int]) -> str:
    return PLACEHOLDER_NAME_RE.sub(lambda m: str(values.get(m.group(1), m.group(0))), text)


# ---------------------------------------------------------------- sources

def verify_checksum(path: Path, sums: dict) -> None:
    for key, algo in (("sha256sum", "sha256"), ("md5sum", "md5")):
        if key in sums:
            h = hashlib.new(algo)
            with path.open("rb") as f:
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    h.update(chunk)
            if h.hexdigest() != sums[key].lower():
                raise RunnerError(f"{key} mismatch for {path}: expected {sums[key]}, got {h.hexdigest()}")
            return


def check_sources(data: dict, need_optional: bool) -> Path:
    """Verify the downloads exist in SOURCES_DIR and match their checksums. Returns the main tarball."""
    files = []
    for i, item in enumerate(data["download"]):
        path = SOURCES_DIR / Path(item["urls"][0]).name
        if not path.exists():
            if i == 0 or need_optional:
                raise RunnerError(f"missing source file {path} (download from {item['urls'][0]})")
            print(f"note: {path.name} not present (only needed for --optional)")
            continue
        print(f"Checking {path.name} ...")
        verify_checksum(path, item["sums"])
        files.append(path)
    return files[0]


def tarball_top_dir(tarball: Path) -> str:
    with tarfile.open(tarball) as tf:
        member = tf.next()
        if member is None:
            raise RunnerError(f"{tarball} is empty")
        top = member.name.removeprefix("./").split("/")[0]
    if not top or top in (".", ".."):
        raise RunnerError(f"cannot determine top-level directory of {tarball}")
    return top


# ---------------------------------------------------------------- steps

def parse_steps(data: dict, with_optional: bool) -> list[tuple[str, str]]:
    cmds = list(data["installation"])
    if with_optional:
        cmds += data.get("optional_installation", [])
    steps = []
    for cmd in cmds:
        m = ROLE_PREFIX_RE.match(cmd)
        steps.append((m.group(1).lower(), m.group(2)))
    return steps


def write_config_file(body: str, config_files: dict, role: str, user: pwd.struct_passwd) -> None:
    args = [a.strip() for a in CONFIG_FILE_RE.fullmatch(body.strip()).group(1).split(",")]
    key, dest = args[0], Path(args[-1])
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text("\n".join(config_files[key]) + "\n")
    dest.chmod(0o644)
    if role == "user":
        os.chown(dest, user.pw_uid, user.pw_gid)
    print(f"Wrote {dest} ({len(config_files[key])} lines)")


def make_env(role: str, user: pwd.struct_passwd, state_dir: Path) -> dict[str, str]:
    env = {
        "PATH": BASE_PATH,
        "HOME": "/root" if role == "root" else user.pw_dir,
        "USER": "root" if role == "root" else user.pw_name,
        "LOGNAME": "root" if role == "root" else user.pw_name,
        "SHELL": "/bin/bash",
        "__RUNNER_STATE": str(state_dir),
    }
    for k in ("TERM", "LANG", "LC_ALL"):
        if k in os.environ:
            env[k] = os.environ[k]
    return env


def run_shell_step(idx: int, role: str, body: str, user: pwd.struct_passwd,
                   state_dir: Path, log_path: Path) -> int:
    script = state_dir / "step.sh"
    script.write_text(
        "set -eo pipefail\n"
        'cd -- "$(<"$__RUNNER_STATE/cwd")"\n'
        'source "$__RUNNER_STATE/vars.sh"\n'
        f"{body}\n"
        f"{STEP_EPILOGUE}"
    )
    script.chmod(0o644)
    kwargs = {}
    if role == "user":
        kwargs = {"user": user.pw_uid, "group": user.pw_gid, "extra_groups": []}
    with log_path.open("w") as log:
        log.write(f"# step {idx} ({role}): {body}\n")
        log.flush()
        proc = subprocess.Popen(
            ["/bin/bash", str(script)],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            env=make_env(role, user, state_dir), cwd="/", **kwargs,
        )
        for line in iter(proc.stdout.readline, b""):
            sys.stdout.buffer.write(line)
            sys.stdout.flush()
            log.write(line.decode(errors="replace"))
        return proc.wait()


def chown_tree(path: Path, user: pwd.struct_passwd) -> None:
    subprocess.run(["chown", "-R", f"{user.pw_uid}:{user.pw_gid}", str(path)], check=True)


def write_baseline(state_dir: Path, user: pwd.struct_passwd) -> None:
    """Names of the variables a fresh bash has, so they aren't carried between steps."""
    out = subprocess.run(
        ["/bin/bash", "-c", "compgen -v"], env=make_env("root", user, state_dir),
        capture_output=True, text=True, check=True,
    ).stdout.split()
    names = sorted(set(out) - {"PATH"})  # PATH is carried, so steps may extend it
    (state_dir / "baseline").write_text("\n".join(names) + "\n")


# ---------------------------------------------------------------- main

def parse_args(argv: list[str]) -> dict:
    opts = {"optional": False, "resume": False, "keep": False, "dry_run": False,
            "user": DEFAULT_BUILD_USER, "package": None}
    it = iter(argv)
    for a in it:
        if a in ("-h", "--help"):
            print(__doc__)
            sys.exit(0)
        elif a == "--optional":
            opts["optional"] = True
        elif a == "--resume":
            opts["resume"] = True
        elif a == "--keep":
            opts["keep"] = True
        elif a == "--dry-run":
            opts["dry_run"] = True
        elif a == "--user":
            opts["user"] = next(it, None) or sys.exit("--user needs a name")
        elif a.startswith("-"):
            sys.exit(f"unknown option {a}")
        elif opts["package"] is None:
            opts["package"] = a
        else:
            sys.exit("only one package can be given")
    if opts["package"] is None:
        sys.exit(__doc__)
    return opts


def load_package(name: str) -> dict:
    index = load_json(INDEX_PATH)
    if name not in index:
        raise RunnerError(f"package '{name}' is not in index.json")
    errors: list[str] = []
    data = validate_item(name, DB_ROOT / index[name], set(index), errors, [])
    if errors:
        raise RunnerError(f"{name} does not validate:\n  " + "\n  ".join(errors))
    return data


def main() -> int:
    opts = parse_args(sys.argv[1:])
    name = opts["package"]
    data = load_package(name)
    version = data["meta"]["version"]
    full = f"{name}-{version}"

    nproc, mem_gb = system_nproc(), system_mem_gb()
    values = {"nproc": nproc, "mem_gb": mem_gb,
              "build_jobs": build_jobs(data.get("max_build_jobs"), nproc, mem_gb)}
    steps = [(role, fill_placeholders(body, values)) for role, body in parse_steps(data, opts["optional"])]
    config_files = data.get("config_files", {})

    if opts["dry_run"]:
        print(f"{full}: {len(steps)} steps, build_jobs={values['build_jobs']}")
        for i, (role, body) in enumerate(steps):
            print(f"  [{i:2d}] {role:4s}  {body}")
        return 0

    if os.geteuid() != 0:
        raise RunnerError("must run as root (use --dry-run to just list the steps)")
    try:
        user = pwd.getpwnam(opts["user"])
    except KeyError:
        raise RunnerError(f"build user '{opts['user']}' does not exist; create it with: useradd -m {opts['user']}")

    state_dir = STATE_ROOT / full
    log_dir = LOGS_ROOT / full
    progress_path = state_dir / "progress.json"

    if opts["resume"]:
        if not progress_path.exists():
            raise RunnerError(f"nothing to resume for {full} (no {progress_path})")
        progress = json.loads(progress_path.read_text())
        if progress.get("optional") != opts["optional"]:
            raise RunnerError("--optional must match the original run when resuming")
        src_dir = Path(progress["src_dir"])
        start = progress["next_step"]
        print(f"Resuming {full} at step {start}")
    else:
        tarball = check_sources(data, opts["optional"])
        src_dir = SOURCES_DIR / tarball_top_dir(tarball)
        if src_dir.exists():
            print(f"Removing old {src_dir}")
            shutil.rmtree(src_dir)
        if state_dir.exists():
            shutil.rmtree(state_dir)
        print(f"Unpacking {tarball.name}")
        subprocess.run(["tar", "--no-same-owner", "-xf", str(tarball), "-C", str(SOURCES_DIR)], check=True)
        if not src_dir.is_dir():
            raise RunnerError(f"expected {src_dir} after unpacking {tarball.name}")
        state_dir.mkdir(parents=True)
        (state_dir / "cwd").write_text(f"{src_dir}\n")
        (state_dir / "vars.sh").write_text("")
        write_baseline(state_dir, user)
        start = 0
        if log_dir.exists():
            shutil.rmtree(log_dir)

    log_dir.mkdir(parents=True, exist_ok=True)
    chown_tree(src_dir, user)
    chown_tree(state_dir, user)

    def save_progress(next_step: int) -> None:
        progress_path.write_text(json.dumps(
            {"src_dir": str(src_dir), "next_step": next_step, "optional": opts["optional"]}))

    for i in range(start, len(steps)):
        role, body = steps[i]
        print(f"\n==> [{i}/{len(steps) - 1}] {role}: {body}", flush=True)
        save_progress(i)
        if CONFIG_FILE_RE.fullmatch(body.strip()):
            write_config_file(body, config_files, role, user)
            continue
        status = run_shell_step(i, role, body, user, state_dir, log_dir / f"{i:02d}-{role}.log")
        if role == "root":
            chown_tree(src_dir, user)
            chown_tree(state_dir, user)
        if status != 0:
            print(f"\n!! step {i} failed with exit status {status}", file=sys.stderr)
            print(f"   log:    {log_dir / f'{i:02d}-{role}.log'}", file=sys.stderr)
            print(f"   source: {src_dir}", file=sys.stderr)
            print(f"   fix the problem, then: {Path(sys.argv[0]).name} {name}"
                  f"{' --optional' if opts['optional'] else ''} --resume", file=sys.stderr)
            return 1

    shutil.rmtree(state_dir)
    if not opts["keep"]:
        shutil.rmtree(src_dir)
    print(f"\n{full} installed. Logs: {log_dir}")
    for note in data.get("notes", []):
        print(f"note: {note}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except RunnerError as e:
        sys.exit(f"error: {e}")
