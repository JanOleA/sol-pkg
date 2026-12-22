#!/usr/bin/env python3
"""Run the installation steps of one package from install_db/.

Usage:
    runner.py PACKAGE... [--opt NAME[=off],...] [--optional] [--set NAME=VALUE] [--skip-tests] [--resume] [--step]
                      [--keep] [--dry-run]
                      [--script | --script-dir DIR] [--show-output] [--only COMPONENT,...]
                      [--user NAME] [--download-only | --no-download] [--insecure-tls]
                      [--with-deps [--yes] [--no-recommended] [--with PKG,...] [--without PKG,...]
                                   [--rebuilds] [--upgrade]] [--no-config] [--downgrade]

    PACKAGE...   one package, or several: those are built one after another (an
                 installed one again), in the order their dependencies on each
                 other need, with one plan to confirm (--yes: don't ask) and one
                 summary; with --with-deps, what they need too
    --opt NAME[=off],...
                 switch the package's options on (or off): steps tagged
                 [opt:NAME] run, {opt:NAME} switches get their "on" text, and
                 what an option needs is pulled in by --with-deps (see
                 options.py; `sol-pkg choices PACKAGE` lists them)
    --optional   switch every option of the package on
    --set NAME=VALUE
                 a value for the steps' {setting:NAME}, for every package of the
                 run; it overrides [settings] in system.toml and the package's
                 default (see step_settings.py). Give it once per setting
    --skip-tests skip steps tagged [test]
    --resume     continue from the step that failed last time (uses the step
                 selection of the original run)
    --step       ask before every step: run it, skip it, run the rest without
                 asking, or stop (continue later with --resume)
    --keep       keep the unpacked source tree after a successful install
    --downgrade  install a package although install_db has an older version than
                 the one installed (e.g. sol-pkg installed from a newer release
                 tarball than its database knows); without it, such an install
                 stops before it starts, and a rebuild a package's meta.rebuilds
                 asks for is left out
    --only COMPONENT,...
                 a loop page (x7lib, frameworks6, plasma-all): build only these
                 components again, e.g. discover after installing flatpak. The
                 package must be installed at the version in install_db; its
                 record keeps its date, options and build time, and gets the
                 new files and the components' versions
    --show-output  show the steps' output in the terminal as it comes; by default it
                 only goes to the logs, and the terminal shows a status line (time,
                 lines so far, the latest line) and, if a step fails, the last
                 lines of its log
    --with-deps  first install the dependencies that are not installed yet, in
                 build order (see deps.py): required, recommended (unless
                 --no-recommended or left out with --without) and the optional
                 ones named with --with; plus system.toml's choices.
                 Shows the plan and asks first (--yes: don't ask). All sources
                 are fetched before anything is built. --opt and --optional apply
                 only to PACKAGE; the other options to every package. If a package
                 fails, fix it and rerun with --with-deps --resume.
                 Packages that an installed package lists in meta.rebuilds
                 are rebuilt right after it if they are part of this plan or
                 its installed dependencies; others are only marked
                 (--rebuilds: rebuild those too). A requested package that
                 is installed isn't built again, unless it is marked for a
                 rebuild, or --upgrade and it is installed with an older
                 version than install_db's (`sol-pkg upgrade`).
    --dry-run    print the steps (with placeholders filled in) and exit
    --script     print the steps as a shell script to run by hand instead (see
                 stepscript.py), with the options and placeholders filled in as
                 for an install here; with --with-deps or several packages, one
                 after another, in build order (the plan goes to stderr)
    --script-dir DIR
                 the same, one script per package in DIR: 01-NAME.sh, 02-...
    --no-config  ignore system.toml (system_config.py): its with/without for
                 the plan, and its optional/skip_tests, which otherwise switch
                 on --optional / --skip-tests for the packages it names
    --user NAME  unprivileged user for 'user:' steps (default: builder)
    --download-only  fetch the missing sources and exit (needs write access to
                 SOURCES_DIR, not root)
    --no-download    fail instead of downloading missing sources
    --insecure-tls   don't verify HTTPS certificates when downloading (for a
                 system without CA certificates yet); checksums are still checked

Must run as root (except --dry-run and --download-only). Missing sources are
downloaded to SOURCES_DIR, trying each mirror in turn, and kept only if the
checksum matches. Downloads with "option": NAME are only fetched and needed
when that option is on. Only one install can run at a time
(/var/lib/sol-pkg/runner.lock, shared by every database). See docs/packages.md for the package format.

Loop pages (x7lib, frameworks6, plasma-all; see components.py): the
{components} step is replaced by each component's steps, after the runner
unpacks the component's tarball in SOURCES_DIR and makes it the working
directory; the tree is removed again after its last step (unless --keep).
--resume and --step work per step as usual, inside the components too.
--only builds just the named components: only their sources are needed, and
the package's other steps don't run.

How steps run:
  * Every step is a separate `bash -eo pipefail` process with stdin from
    /dev/null. 'root:' steps run as root, 'user:' steps as the build user.
    It starts from a fresh environment and sources the profile setting
    (/etc/profile); with lfs_dir set, LFS is that directory.
  * The working directory and shell variables are saved after each step and
    restored before the next, so `cd build` or `export FOO=...` carry over
    regardless of which user runs the next step.
  * The source tree is unpacked in SOURCES_DIR (like /sources in LFS), so the
    book's relative paths such as ../foo-docs.tar.xz work unchanged.
  * Steps may carry tags: role[tag,...]: command
      opt:NAME   run only when option NAME is on (opt-not:NAME: when it's off)
      test       skipped with --skip-tests
      critical   a test suite the book says not to skip: runs even with
                 --skip-tests, and its failure counts as a test's
      may-fail   a failure is reported, but the install continues
      if:PKG     run only if PKG is in /var/lib/sol-pkg/installed.json
      if-not:PKG run only if PKG is not in it
      graphical  run only in a graphical session (DISPLAY or WAYLAND_DISPLAY set);
                 the step gets DISPLAY, WAYLAND_DISPLAY, XAUTHORITY and
                 XDG_RUNTIME_DIR, which the build user must be able to use
      session-bus
                 run under dbus-run-session, with a D-Bus session bus of its own
      matches-fail
                 a check like grep "Timed out" ...: finding nothing (exit 1) passes,
                 finding something (exit 0) fails
    A step runs only if all of its tags allow it.
  * {config-file:SRC[,DEST[,MODE]]} steps are done by the runner itself: it
    copies SRC from the package's files directory (security/linux-pam/ for
    security/linux-pam.json) to DEST (default /SRC) with MODE (default 644).
  * Root steps get TAR_OPTIONS (ROOT_VARS), so tar run as root doesn't keep a
    tarball's owners: a tarball unpacked into the system is root's.
  * After each root step the source tree is chowned back to the build user,
    except files hard-linked from outside it (rust's install links /usr/bin/llc).
  * A [test] or [may-fail] step that writes its output to a file (`&> vim-test.log`,
    `| tee check.log`) gets that file copied next to its log as NN-NAME, since
    the source tree is removed after the install.
  * Each step's output is shown and logged to LOGS_DIR/<pkg>-<ver>/; the logs of
    the 3 builds before are kept in <pkg>-<ver>.prev-1 (the last) to .prev-3.
  * After the last step (unless file_lists = false), every file whose ctime changed
    while the steps ran (not while a failed build waited for --resume) is written to
    /var/lib/sol-pkg/files/<pkg>.list, those of them that were there before the
    build (from a snapshot taken when it started) to <pkg>.modified, the directories
    it created to <pkg>.dirs, the sonames its ELF files provide and need to
    <pkg>.sonames, and the package is recorded in /var/lib/sol-pkg/installed.json
    with the database it came from (see installed_db.py).
  * After an upgrade, the files the version before created that this one didn't
    install again are sorted into files/<pkg>.stale (stale_report), and the
    installed packages it leaves without what they were built against are marked
    for a rebuild (abi_rebuilds).
"""
import ast
import codecs
import csv
import fcntl
import hashlib
import json
import operator
import os
import pwd
import re
import select
import shutil
import subprocess
import sys
import stat
import tarfile
import zipfile
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import NamedTuple

import components
import deps
import elf
import installed_db
import kernel
import sbu
import system_config
import version
import options as package_options
import stepscript
from deps import parse_opt_arg
from packages import compare_versions, download_filename, expand_version, load_index, load_installed_names, load_json, package_files_dir
import settings
import step_settings
from settings import ROOT, how_to_run
from steps import CONFIG_FILE_RE, PLACEHOLDER_NAME_RE, conditional_tag, parse_config_file_args, parse_step
from validate_db import validate_item  # each package is checked before it's built

DOWNLOAD_TIMEOUT = 60  # seconds without data before a mirror is given up on
USER_AGENT = "blfs-package-runner/1"
BASE_PATH = "/usr/bin:/usr/sbin"  # until /etc/profile sets its own
# Every step starts by sourcing the profile setting: /etc/profile, so steps see
# the same environment as a login shell; lfs_tools_db's profile.sh, the lfs
# user's environment from LFS chapter 4.
# parallel_make = true (lfs_db's settings.json) gives every step these, set to
# -j{build_jobs}, as LFS's chroot command does: its make check and autotest
# suites then run in parallel too. A -j1 on a command line still wins.
JOB_VARS = ("MAKEFLAGS", "TESTSUITEFLAGS")
# Root steps get these. GNU tar run as root keeps a tarball's owners, so a step
# unpacking into the system (alsa-lib's UCM files, Linux-PAM's docs into /) would
# leave files owned by whoever made the tarball (alsa-ucm-conf's uid 50501).
ROOT_VARS = {"TAR_OPTIONS": "--no-same-owner"}
# A package with "chroot": true (LFS chapter 7 after changingowner) runs its steps
# in lfs_dir with this, as root, in the book's chroot environment (7.4): no host
# profile, LFS or locale. The runner stays on the host: its sources, records and
# logs are where they are, and a path it hands a step is the chroot's view of it.
CHROOT = "chroot"

# Run before every step's command.
#  - /etc/profile may fail harmlessly (a last `[ ... ] && ...`), so it's sourced
#    before `set -e`, and its variables are saved to $__RUNNER_STATE/profile-vars:
#    the epilogue only carries variables a step changed, so e.g. XDG_RUNTIME_DIR
#    (per user) is not passed from a user step to a root step.
#  - umask 022: BLFS's umask.sh sets 002 for the build user, which would make
#    files copied from the build tree by `make install` group-writable.
#  - A PATH carried from an earlier step keeps it as it was, plus any directory
#    this role's profile adds (e.g. /usr/sbin for root after a user step).
STEP_PROLOGUE = r'''
if [ -r "$__RUNNER_PROFILE" ]; then source "$__RUNNER_PROFILE"; fi
umask 022
declare -p > "$__RUNNER_STATE/profile-vars"
__runner_profile_path=$PATH
set -eo pipefail
cd -- "$(<"$__RUNNER_STATE/cwd")"
source "$__RUNNER_STATE/vars.sh"
if [ "$PATH" != "$__runner_profile_path" ]; then
    __runner_ifs=$IFS; IFS=:
    for __runner_d in $__runner_profile_path; do
        case ":$PATH:" in *":$__runner_d:"*) ;; *) PATH=$PATH:$__runner_d ;; esac
    done
    IFS=$__runner_ifs
fi
'''

# Appended to every step. Saves cwd and every shell variable that a fresh bash
# doesn't already have (listed in $__RUNNER_STATE/baseline), unless it still has
# the value /etc/profile gave it.
STEP_EPILOGUE = r'''
__runner_status=$?
if [ "$__runner_status" -ne 0 ]; then exit "$__runner_status"; fi
pwd > "$__RUNNER_STATE/cwd"
{
    for __runner_v in $(compgen -v); do
        case "$__runner_v" in __runner_*|__RUNNER_*|_|BASH_*|FUNCNAME|PIPESTATUS) continue ;; esac
        grep -qxF -- "$__runner_v" "$__RUNNER_STATE/baseline" && continue
        grep -qxF -- "$(declare -p -- "$__runner_v" 2>/dev/null)" "$__RUNNER_STATE/profile-vars" && continue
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


def fill_placeholders(text: str, values: dict[str, int | str]) -> str:
    return PLACEHOLDER_NAME_RE.sub(lambda m: str(values.get(m.group(1), m.group(0))), text)


# ---------------------------------------------------------------- sources

class ChecksumError(RunnerError):
    pass


def verify_checksum(path: Path, sums: dict, label: str | None = None) -> None:
    """Check path against sums' sha256sum (or else its md5sum). Sums with neither
    are an error, never a pass (the validator doesn't let a package have them)."""
    for key, algo in (("sha256sum", "sha256"), ("md5sum", "md5")):
        if key in sums:
            h = hashlib.new(algo)
            with path.open("rb") as f:
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    h.update(chunk)
            if h.hexdigest() != sums[key].lower():
                raise ChecksumError(f"{key} mismatch for {label or path.name}: expected {sums[key]}, got {h.hexdigest()}")
            return
    raise RunnerError(f"no sha256sum or md5sum to check {label or path.name} against")


def source_path(item: dict) -> Path:
    return settings.get().sources_dir / download_filename(item["urls"][0])


def _fetch(url: str, dest: Path, ctx) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=DOWNLOAD_TIMEOUT, context=ctx) as resp, dest.open("wb") as out:
        total = int(resp.headers.get("Content-Length") or 0)
        done, last = 0, 0.0
        show = sys.stdout.isatty()
        while chunk := resp.read(1 << 16):
            out.write(chunk)
            done += len(chunk)
            if show and time.monotonic() - last > 0.2:
                last = time.monotonic()
                size = f" / {total / 1e6:.1f} MB" if total else " MB"
                print(f"\r    {done / 1e6:.1f}{size}", end="", flush=True)
        if show:
            print(f"\r    {done / 1e6:.1f} MB" + " " * 20)
        if total and done != total:
            raise OSError(f"connection closed after {done} of {total} bytes")


def _html_hint(path: Path) -> str:
    """A web page where the file should be: a bot check (linuxtv.org) or an error page served with 200 OK."""
    try:
        with path.open("rb") as f:
            head = f.read(512).lstrip().lower()
    except OSError:
        return ""
    if head.startswith((b"<!doctype html", b"<html")):
        return " (the server sent a web page instead of the file, e.g. a bot check)"
    return ""


def download(item: dict, insecure_tls: bool, dest_dir: Path | None = None) -> Path:
    """Fetch item into SOURCES_DIR (or dest_dir), trying each mirror until one gives
    a file with the right checksum."""
    import ssl  # here: chapter 7's Python, which runs LFS chapter 8, has no ssl module yet
    path = dest_dir / download_filename(item["urls"][0]) if dest_dir else source_path(item)
    tmp = path.with_name(f".{path.name}.part{os.getpid()}")
    ctx = ssl.create_default_context()
    if insecure_tls:  # integrity still comes from the checksum
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    cert_problem = False
    try:
        for url in item["urls"]:
            print(f"Downloading {url}", flush=True)
            try:
                _fetch(url, tmp, ctx)
                verify_checksum(tmp, item["sums"], label=path.name)
            except ChecksumError as e:
                print(f"    {e}{_html_hint(tmp)}; trying the next mirror", file=sys.stderr)
                continue
            except (urllib.error.URLError, OSError, ValueError) as e:
                reason = getattr(e, "reason", e)
                if isinstance(reason, ssl.SSLCertVerificationError):
                    cert_problem = True
                print(f"    failed: {reason}", file=sys.stderr)
                continue
            os.replace(tmp, path)
            return path
    finally:
        tmp.unlink(missing_ok=True)
    hint = ""
    if cert_problem:
        hint = ("\n  HTTPS certificates could not be verified; probably no CA certificates are installed "
                "(BLFS: make-ca). Either download the file by hand, or use --insecure-tls: the "
                "checksum is still verified.")
    raise RunnerError(f"could not download {path.name} from any mirror{hint}")


def option_on(values: dict, name: str) -> bool:
    return values.get(name, (False, ""))[0]


def all_downloads(data: dict) -> list[dict]:
    """The package's downloads and, for a package with components, theirs."""
    return data["download"] + components.downloads(data)


def needed_downloads(data: dict, values: dict) -> list[dict]:
    """The downloads this build needs: all but those for options that are off."""
    return [item for item in all_downloads(data) if not item.get("option") or option_on(values, item["option"])]


def check_sources(data: dict, values: dict, fetch: bool, insecure_tls: bool) -> Path | None:
    """Make sure the needed downloads are in SOURCES_DIR with the right checksums,
    downloading missing ones if fetch is set. Returns the source tarball, or None
    for a package without downloads (e.g. one that only installs config files)."""
    needed_items = needed_downloads(data, values)
    for item in all_downloads(data):
        path = source_path(item)
        needed = item in needed_items
        if path.exists():
            print(f"Checking {path.name} ...")
            try:
                verify_checksum(path, item["sums"])
            except ChecksumError as e:
                raise RunnerError(f"{e}\n  {path} is not the expected file; delete it to download it again")
        elif not needed:
            print(f"note: {path.name} not present (only needed with option {item['option']})")
        elif fetch:
            download(item, insecure_tls)
        else:
            raise RunnerError(f"missing source file {path} (download from {item['urls'][0]})")
    return source_path(data["download"][0]) if data["download"] else None


def source_layout(archive: Path, full: str) -> tuple[Path, Path]:
    """(the source tree, the directory to unpack into) for the package's source archive.
    An archive with one top-level directory unpacks into SOURCES_DIR as that
    directory. One without (docbook-xml-4.5.zip has its files at the top, kitty's
    binary tarball has bin/, lib/ and share/) unpacks into SOURCES_DIR/<name>-<version>,
    as the book does with `python3 -m zipfile -e <name>.zip <name>`."""
    if zipfile.is_zipfile(archive):
        with zipfile.ZipFile(archive) as zf:
            names = zf.namelist()
    else:
        try:
            with tarfile.open(archive) as tf:
                names = [m.name + "/" if m.isdir() else m.name for m in tf]
        except (tarfile.CompressionError, tarfile.ReadError):
            # a Python without that compression module (chapter 7's, in the LFS chroot): ask tar.
            # Python 3.14 reports a missing module as a ReadError listing every method it
            # tried, the same error as for a broken archive, so tar decides which it is
            out = subprocess.run(["tar", "-tf", str(archive)], capture_output=True, text=True)
            if out.returncode != 0:
                raise RunnerError(f"cannot list {archive.name}: {out.stderr.strip() or 'tar failed'}")
            names = out.stdout.splitlines()
    names = [n.removeprefix("./") for n in names]
    names = [n for n in names if n not in ("", ".", "./")]
    if not names:
        raise RunnerError(f"{archive} is empty")
    tops = {n.split("/")[0] for n in names}
    top = tops.pop() if len(tops) == 1 else ""
    sources = settings.get().sources_dir
    if top and top != ".." and all(n.startswith(top + "/") or n == top for n in names):
        return sources / top, sources
    return sources / full, sources / full


def unpack(archive: Path, dest: Path) -> None:
    print(f"Unpacking {archive.name}")
    if not zipfile.is_zipfile(archive):
        dest.mkdir(exist_ok=True)
        subprocess.run(["tar", "--no-same-owner", "-xf", str(archive), "-C", str(dest)], check=True)
        return
    dest.mkdir(exist_ok=True)
    with zipfile.ZipFile(archive) as zf:  # extract() drops absolute paths and ".." itself
        for info in zf.infolist():
            mode = info.external_attr >> 16  # Unix mode, if the zip was made on Unix
            if stat.S_ISLNK(mode):
                target = dest / info.filename
                if info.filename.startswith("/") or not target.resolve().is_relative_to(dest.resolve()):
                    raise RunnerError(f"{archive.name}: '{info.filename}' would be unpacked outside {dest}")
                target.parent.mkdir(parents=True, exist_ok=True)
                os.symlink(zf.read(info).decode(), target)
                continue
            path = zf.extract(info, dest)
            if mode & 0o777 and not info.is_dir():
                os.chmod(path, mode & 0o777)


# ---------------------------------------------------------------- steps

class Step(NamedTuple):
    idx: int          # position in the package's steps ({components} expanded)
    role: str         # "user" or "root"
    tags: list[str]
    body: str
    component: str = ""  # the component the step builds (see components.py), or ""


def parse_steps(data: dict) -> list[Step]:
    """The package's steps, with {components} replaced by each component's (the
    runner's unpack step, its steps, the runner's cleanup step)."""
    steps = components.expand([parse_step(cmd) for cmd in data["installation"]], data)
    return [Step(i, *s) for i, s in enumerate(steps)]


def step_label(step: Step) -> str:
    tags = f"[{','.join(step.tags)}]" if step.tags else ""
    return f"{step.component + ' ' if step.component else ''}{step.role}{tags}: {step.body}"


def component_step(step: Step, data: dict, src_dir: Path, state_dir: Path, user: pwd.struct_passwd,
                   keep: bool) -> Path | None:
    """Do the runner's own step around a component: unpack its tarball and make its
    tree the working directory ({component-start}), or remove the tree and go back
    to the package's directory ({component-end}). Returns the component's tree
    after a start, None after an end; raises RunnerError if it isn't one."""
    kind, name = components.INTERNAL_RE.fullmatch(step.body.strip()).groups()
    comp = next(c for c in components.built(data) if c.name == name)
    archive = source_path({"urls": [comp.url]})
    tree, into = source_layout(archive, comp.full)
    if kind == "start":
        if tree.exists():
            print(f"Removing old {tree}")
            shutil.rmtree(tree)
        unpack(archive, into)
        if not tree.is_dir():
            raise RunnerError(f"expected {tree} after unpacking {archive.name}")
        chown_tree(tree, user)
        (state_dir / "cwd").write_text(f"{tree}\n")
        return tree
    (state_dir / "cwd").write_text(f"{src_dir}\n")
    if not keep and tree.exists():
        shutil.rmtree(tree)
    print(f"{comp.full} done")
    return None


GRAPHICAL_VARS = ("DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY", "XDG_RUNTIME_DIR")


def graphical_session() -> bool:
    """Whether the runner was started in a graphical session ([graphical] steps)."""
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def skip_reason(step: Step, values: dict, skip_tests: bool, installed: set[str]) -> str | None:
    """Why this step is skipped, or None if it runs. values: the package's options."""
    if "test" in step.tags and skip_tests:
        return "test"
    for tag in step.tags:
        ot = package_options.option_tag(tag)
        if ot and option_on(values, ot[1]) != ot[0]:
            return "option " + ot[1] + (" off" if ot[0] else " on")
        cond = conditional_tag(tag)
        if cond and cond[0] and cond[1] not in installed:
            return f"{cond[1]} not installed"
        if cond and not cond[0] and cond[1] in installed:
            return f"{cond[1]} installed"
    if "graphical" in step.tags and not graphical_session():
        return "no graphical session"
    return None


def select_steps(steps: list[Step], values: dict, skip_tests: bool, installed: set[str]) -> list[Step]:
    return [s for s in steps if skip_reason(s, values, skip_tests, installed) is None]


def install_config_file(body: str, files_dir: Path, role: str, user: pwd.struct_passwd,
                        chroot: Path | None = None) -> None:
    """chroot: the destination is in there (createfiles' /etc/passwd is $LFS/etc/passwd)."""
    src, dest, mode = parse_config_file_args(CONFIG_FILE_RE.fullmatch(body.strip()).group(1))
    src_path, dest_path = files_dir / src, on_host(dest, chroot) if chroot else Path(dest)
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src_path, dest_path)
    dest_path.chmod(mode)
    if role == "user":
        os.chown(dest_path, user.pw_uid, user.pw_gid)
    print(f"Installed {files_dir.name}/{src} -> {dest_path} (mode {mode:o})")


# how far a file's ctime can lag the clock: the kernel stamps it from its coarse clock,
# which is a tick (1 to 10 ms) behind at most
COARSE_CLOCK_NS = 20_000_000


def new_window(snapshot_start: int | None) -> list:
    """[start_ns, None]: a build's window of changes, from now, 1 s back for the
    kernel's coarse clock, but not before the snapshot of the files already there
    began (snapshot_start, None if none was taken): what changed before it is not
    this build's. On a small system the scans take under a second, and the second
    before reached into the last step of the package built before (make's
    /usr/bin/make got into patch's list, inetutils' hostname into less's)."""
    start = time.time_ns() - 1_000_000_000
    if snapshot_start is not None:
        start = max(start, snapshot_start - COARSE_CLOCK_NS)
    return [start, None]


def chroot_root(data: dict) -> Path | None:
    """lfs_dir, for a package whose steps run in the chroot ("chroot": true); else None."""
    if not data.get("chroot"):
        return None
    lfs = settings.get().lfs_dir
    if lfs is None or lfs == Path("/"):
        raise RunnerError(f"its steps run in the chroot, but lfs_dir is "
                          f"{'/' if lfs else 'not set'} for {settings.get().db_label}")
    return lfs


def in_chroot(path: Path, root: Path) -> Path:
    """A path on the host, in root, as the chroot sees it."""
    try:
        return Path("/") / Path(path).relative_to(root)
    except ValueError:
        raise RunnerError(f"{path} is outside {root}, where the chroot can't see it "
                          "(sources_dir and the build state go in lfs_dir)") from None


def on_host(path: Path | str, root: Path) -> Path:
    """A path in the chroot, as the host sees it."""
    return root / str(path).lstrip("/")


def mount_kernfs(root: Path) -> None:
    """The virtual file systems in root (7.3), for the steps in the chroot; they stay
    mounted (sol-pkg lfs umount)."""
    import lfs_host
    if not (root / "usr/bin/bash").exists():
        raise RunnerError(f"no {root}/usr/bin/bash: chapter 6 (bash) comes first")
    try:
        lfs_host.Chroot(root).mount()
    except lfs_host.PrepareError as e:
        raise RunnerError(str(e)) from None
    except subprocess.CalledProcessError as e:
        raise RunnerError(f"{' '.join(e.cmd)} failed (exit status {e.returncode})") from None


def make_env(role: str, user: pwd.struct_passwd, state_dir: Path, jobs: int | None = None,
             graphical: bool = False, chroot: Path | None = None) -> dict[str, str]:
    """chroot: the steps run in there (lfs_dir), as root, with the chroot's own
    /etc/profile (none yet in chapter 7) and only TERM from outside."""
    root = role == "root" or chroot is not None
    env = {
        "PATH": BASE_PATH,
        "HOME": "/root" if root else user.pw_dir,
        "USER": "root" if root else user.pw_name,
        "LOGNAME": "root" if root else user.pw_name,
        "SHELL": "/bin/bash",
        "__RUNNER_STATE": str(in_chroot(state_dir, chroot) if chroot else state_dir),
        "__RUNNER_PROFILE": "/etc/profile" if chroot else str(settings.get().profile),
    }
    if settings.get().lfs_dir and chroot is None:
        env["LFS"] = str(settings.get().lfs_dir)
    passed = ("TERM",) if chroot else ("TERM", "LANG", "LC_ALL") + (GRAPHICAL_VARS if graphical else ())
    for k in passed:
        if k in os.environ:
            env[k] = os.environ[k]
    if jobs is not None:
        env.update({k: f"-j{jobs}" for k in JOB_VARS})
    if root:
        env.update(ROOT_VARS)
    return env


FAILED_TAIL_LINES = 30  # of a failed step's log, shown when its output wasn't
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07]*\x07|[\x00-\x08\x0b-\x1f\x7f]")


# a build's own progress counter in a line of its output, as (done, total)
PROGRESS_RES = (
    re.compile(r"^\[\s*(\d+)/(\d+)\]"),                # ninja: [12/345] Compiling ...
    re.compile(r"^\[\s*(\d+)%\]"),                     # cmake's makefiles: [ 45%] Building ...
    re.compile(r"^\s*(\d+)/(\d+) "),                   # meson test, ctest: 12/345 name   OK
    re.compile(r"\[(\d+)/(\d+)(?:/\d+)?\]"),           # Python's test suite: 0:02:10 load avg: 4.17 [347/538/2]
    re.compile(r"\b(\d+) out of (\d+)\b"),             # ... 12 out of 345
)
STATUS_SECONDS = 2     # how often a running step's status file is rewritten
ESTIMATE_AFTER = 0.02  # a remaining-time estimate once a counter has moved this far ...
ESTIMATE_SECONDS = 10  # ... and for this long
COUNTER_LINES = 3      # lines with the same counter before it counts as one (gcc's
                       # "Shared 89374 out of 157067 states" once is no progress)


def parse_progress(line: str) -> tuple[int, int] | None:
    """(done, total) from a progress counter at a line's start, a percentage as
    (N, 100); None if there is none (or it makes no sense: done > total)."""
    for rx in PROGRESS_RES:
        m = rx.search(line)
        if m:
            done, total = (int(m[1]), int(m[2])) if rx.groups == 2 else (int(m[1]), 100)
            if 0 < total and done <= total:
                return done, total
    return None


class StepProgress:
    """The one status line shown while a step runs with its output going only to
    the log: elapsed time, lines so far and the latest line, redrawn in place.
    Only on a terminal; elsewhere (output piped to a file) nothing until the end.
    When the output has a progress counter ([12/345], [ 45%]), also the share done
    and an estimate of the time left, from how fast the counter has moved since it
    first showed up (a new counter, e.g. the tests' after the build's, starts over)."""

    def __init__(self, clock=time.monotonic, status_path: Path | None = None, step: int | None = None,
                 label: str = ""):
        self.clock = clock
        self.tty = sys.stdout.isatty()
        self.start = clock()
        # for sol-pkg status: the same, in a file of the build's state directory
        self.status_path, self.step, self.label = status_path, step, label
        self.wall_start = time.time()
        self.saved = 0.0
        self.lines = 0
        self.last = ""
        self.partial = ""
        self.drawn = 0.0
        self.counter: tuple[int, float, float] | None = None  # total, its first share, when
        self.seen = 0     # lines with the current counter
        self.share = 0.0  # of the current counter, 0..1

    def feed(self, text: str) -> None:
        # \r too: progress meters (wget, curl) redraw their line with it
        parts = re.split(r"\r\n?|\n", self.partial + text)
        self.partial = parts.pop()
        self.lines += text.count("\n")
        last = None
        for p in parts:
            p = ANSI_RE.sub("", p).strip()
            if p:
                last = p
                self.note_progress(p)
        if last is not None:
            self.last = last

    def note_progress(self, line: str) -> None:
        found = parse_progress(line)
        if found is None:
            return
        done, total = found
        share = done / total
        # another total, or far back (a second ninja run): a new counter. Otherwise
        # the highest so far, since parallel tests report out of order.
        if self.counter is None or self.counter[0] != total or share < self.share - 0.5:
            self.counter = (total, share, self.clock())
            self.share, self.seen = share, 1
        else:
            self.share, self.seen = max(self.share, share), self.seen + 1

    def estimate(self) -> str:
        """'45%, ~2m 10s left', or '45%' while too early to say; '' without a counter."""
        if self.counter is None or self.share >= 1 or self.seen < COUNTER_LINES:
            return ""
        _, first, since = self.counter
        pct = f"{int(self.share * 100)}%"
        moved, took = self.share - first, self.clock() - since
        if moved < ESTIMATE_AFTER or took < ESTIMATE_SECONDS:
            return pct
        return f"{pct}, ~{format_duration(took * (1 - self.share) / moved)} left"

    def save(self, force: bool = False, ended: bool = False) -> None:
        """Write the status to status_path (step.json), at most every STATUS_SECONDS."""
        now = time.monotonic()
        if self.status_path is None or (not force and now - self.saved < STATUS_SECONDS):
            return
        self.saved = now
        write_json_atomic(self.status_path, {
            "step": self.step, "label": self.label, "started": self.wall_start, "lines": self.lines,
            "last": self.last, "estimate": self.estimate(), "updated": time.time(),
            "ended": time.time() if ended else None})

    def draw(self, force: bool = False) -> None:
        now = time.monotonic()
        if not self.tty or (not force and now - self.drawn < 0.25):
            return
        self.drawn = now
        width = shutil.get_terminal_size((80, 24)).columns
        head = f"   {format_duration(now - self.start)} | {plural(self.lines, 'line')}"
        est = self.estimate()
        if est:
            head += f" | {est}"
        line = f"{head} | {self.last}" if self.last else head
        if len(line) >= width:
            line = line[:max(width - 2, 0)] + "…"
        sys.stdout.write(f"\r\x1b[K{line}")
        sys.stdout.flush()

    def clear(self) -> None:
        if self.tty:
            sys.stdout.write("\r\x1b[K")
            sys.stdout.flush()


def plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def log_tail(log_path: Path, n: int) -> list[str]:
    with log_path.open(errors="replace") as f:
        lines = f.read().splitlines()[1:]  # not the "# step" header
    return lines[-n:]


# a file a step writes its output to, given as a relative path: `&> vim-test.log`,
# `> out`, `>> out`, `| tee [-a] check.log` (not 2>&1, /dev/null or $VAR)
OUTPUT_FILE_RE = re.compile(r"(?:&>>?|>>?|\btee(?:\s+-a)?\s)\s*([\w.+-]+(?:/[\w.+-]+)*)(?=[\s;|&)]|$)")


def keep_output_files(body: str, cwd: Path | None, log_path: Path, log) -> list[Path]:
    """Copy the files a test step wrote its output to (vim: make test &> vim-test.log)
    next to the step's log as NN-NAME, since the source tree is removed after the
    install. Relative to the directory the step started in; returns the copies."""
    kept = []
    if cwd is None:
        return kept
    for name in dict.fromkeys(OUTPUT_FILE_RE.findall(body)):
        src = cwd / name
        dest = log_path.with_name(f"{log_path.name.split('-', 1)[0]}-{Path(name).name}")
        if src.is_file() and dest != log_path:
            shutil.copyfile(src, dest)
            log.write(f"# {name} kept as {dest}\n")
            kept.append(dest)
    return kept


def run_shell_step(idx: int, role: str, body: str, user: pwd.struct_passwd,
                   state_dir: Path, log_path: Path, jobs: int | None = None,
                   show_output: bool = False, tags: list[str] | tuple = (),
                   chroot: Path | None = None) -> int:
    """Run one step, its output into log_path. show_output: also to the terminal,
    as it comes; else a status line, and the log's last lines if the step fails.
    tags: [graphical] passes the session's display variables on, [session-bus]
    runs the step under dbus-run-session. chroot: run it in there, as root (the
    working directory in $__RUNNER_STATE/cwd is the chroot's view while it runs)."""
    script = state_dir / "step.sh"
    cwd_file = state_dir / "cwd"
    try:
        start_cwd = Path(cwd_file.read_text().strip())
    except OSError:
        start_cwd = None
    if chroot is not None:
        if role != "root":
            raise RunnerError(f"step {idx} is a {role} step, but the steps in the chroot run as root")
        if "session-bus" in tags:
            raise RunnerError(f"step {idx} is [session-bus], which the chroot doesn't have")
        if start_cwd is not None:
            if start_cwd == chroot or chroot in start_cwd.parents:
                cwd_file.write_text(f"{in_chroot(start_cwd, chroot)}\n")
            else:  # left in the chroot's view by a run that was stopped during a step
                start_cwd = on_host(start_cwd, chroot)
    script.write_text(f"{STEP_PROLOGUE}\n{body}\n{STEP_EPILOGUE}")
    script.chmod(0o644)
    kwargs = {}
    if role == "user":
        kwargs = {"user": user.pw_uid, "group": user.pw_gid, "extra_groups": []}
    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
    progress = StepProgress(status_path=state_dir / "step.json", step=idx, label=body.strip().splitlines()[0]
                            if body.strip() else "")
    quiet = not show_output  # the status line instead of the output
    with log_path.open("w") as log:
        log.write(f"# step {idx} ({role}): {body}\n")
        log.flush()
        argv = ["/bin/bash", str(script)]
        if chroot is not None:
            argv = [CHROOT, str(chroot), "/bin/bash", str(in_chroot(script, chroot))]
        elif "session-bus" in tags:
            # a bus of the step's own: the build user can't use the desktop user's
            dbus_run = shutil.which("dbus-run-session", path=BASE_PATH)
            if dbus_run is None:
                raise RunnerError(f"step {idx} is [session-bus], but dbus-run-session (D-Bus) isn't installed")
            argv = [dbus_run, "--"] + argv
        proc = subprocess.Popen(
            argv,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            env=make_env(role, user, state_dir, jobs, "graphical" in tags, chroot), cwd="/", **kwargs,
        )
        fd = proc.stdout.fileno()
        try:
            while True:
                # a timeout, so the elapsed time keeps moving through a quiet stretch
                ready, _, _ = select.select([fd], [], [], 0.5)
                if ready:
                    chunk = os.read(fd, 65536)
                    if not chunk:
                        break
                    text = decoder.decode(chunk)
                    log.write(text)
                    progress.feed(text)
                    if not quiet:
                        sys.stdout.buffer.write(chunk)
                        sys.stdout.flush()
                if quiet:
                    progress.draw()
                progress.save()
            log.write(decoder.decode(b"", final=True))
            status = proc.wait()
            if chroot is not None:
                cwd_file.write_text(f"{on_host(cwd_file.read_text().strip(), chroot)}\n")
        finally:
            proc.stdout.close()  # our end of the pipe; left open, it lingers until garbage collection
            progress.save(force=True, ended=True)
            if quiet:
                progress.clear()
        if "matches-fail" in tags and status in (0, 1):
            # a check like grep "Timed out" ...: finding nothing (1) is the good outcome
            log.write(f"\n# [matches-fail]: {'matches found, a failure' if status == 0 else 'no matches, passed'}\n")
            status = 1 - status
        if "test" in tags or "may-fail" in tags:
            keep_output_files(body, start_cwd, log_path, log)
    if quiet:
        took = format_duration(time.monotonic() - progress.start)
        print(f"   {'done' if status == 0 else 'failed'} in {took} ({plural(progress.lines, 'line')}; log: {log_path.name})")
        if status != 0:
            tail = log_tail(log_path, FAILED_TAIL_LINES)
            if tail:
                print(f"   last {len(tail)} lines of {log_path}:")
                for line in tail:
                    print(f"   | {line}")
        sys.stdout.flush()
    return status


STEP_PROMPT = "   run this step? [Y]es / [s]kip / run the [r]est without asking / [q]uit: "


def ask_step() -> str:
    """For --step: 'run', 'skip', 'rest' or 'quit'. Ctrl-C or Ctrl-D also quit."""
    while True:
        try:
            answer = input(STEP_PROMPT).strip().lower()
        except (EOFError, KeyboardInterrupt):
            print()
            return "quit"
        if answer in ("", "y", "yes"):
            return "run"
        if answer in ("s", "skip"):
            return "skip"
        if answer in ("r", "rest"):
            return "rest"
        if answer in ("q", "quit"):
            return "quit"
        print("   please answer y, s, r or q")


def under_with_deps() -> bool:
    """Whether this run is one of a --with-deps run's packages: started by that
    runner, which holds the lock and reports for the whole run. The variable has
    to name the parent process, so one left in the environment by accident (or
    inherited by something a build starts) doesn't skip the lock."""
    return os.environ.get("__RUNNER_PARENT_LOCK") == str(os.getppid())


def take_lock():
    """Allow only one install at a time: file tracking assigns every file changed
    during a build to that build. The lock is released when the process exits."""
    s = settings.get()
    if not s.sources_dir.is_dir():
        raise RunnerError(f"{s.sources_dir} does not exist; create it and put the source tarballs there")
    s.lock_path.parent.mkdir(parents=True, exist_ok=True)
    f = s.lock_path.open("a+")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        f.seek(0)
        raise RunnerError(f"another install is running ({f.read().strip() or 'unknown'}); "
                          f"wait for it to finish (lock: {s.lock_path})")
    f.seek(0)
    f.truncate()
    f.write(f"pid {os.getpid()}: {' '.join(sys.argv[1:])}\n")
    f.flush()
    return f


def replace_file(path: Path, text: str) -> None:
    """Write path by renaming a new file over it, so whoever reads it (sol-pkg
    status, a --resume after the runner was killed) finds the old version or the
    new one, never half of one."""
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(text)
    tmp.chmod(0o644)
    os.replace(tmp, path)


def write_json_atomic(path: Path, data) -> None:
    """replace_file() for the files only sol-pkg status reads: a failure to write
    them is ignored."""
    try:
        replace_file(path, json.dumps(data))
    except OSError:
        pass


class RunRecord:
    """run.json (settings.get().run_path): what an install runs, in order, and how far it is, for sol-pkg
    status. packages: {"name", "full", "reason", "rebuild", "minutes" (the book's
    estimate), "state": waiting/running/done/failed, "started", "seconds"}."""

    def __init__(self, entries: list[dict], skip_tests: bool):
        how = "sol-pkg install" if os.environ.get("SOL_PKG") else "runner.py"
        self.data = {"pid": os.getpid(), "command": " ".join([how, *sys.argv[1:]]), "db": settings.get().db_root.name,
                     "sol_pkg": version.version(),
                     "started": time.time(), "skip_tests": skip_tests, "phase": "starting",
                     "finished": None, "status": None, "packages": entries}
        self.save()

    @staticmethod
    def entry(name: str, full: str, reason: str, rebuild: bool, minutes: float | None) -> dict:
        return {"name": name, "full": full, "reason": reason, "rebuild": rebuild, "minutes": minutes,
                "state": "waiting", "started": None, "seconds": None}

    def save(self) -> None:
        write_json_atomic(settings.get().run_path, self.data)

    def phase(self, what: str) -> None:
        self.data["phase"] = what
        self.save()

    def start(self, entry: dict) -> None:
        entry.update(state="running", started=time.time())
        self.data["phase"] = "building"
        self.save()

    def end(self, entry: dict, ok: bool, seconds: float | None) -> None:
        entry.update(state="done" if ok else "failed",
                     seconds=seconds if seconds is not None else time.time() - entry["started"])
        self.save()

    def finish(self, status: str) -> None:
        self.data.update(finished=time.time(), status=status, phase="finished")
        self.save()


def book_minutes(data: dict, skip_tests: bool, values: dict) -> float | None:
    """The book's build time of a package in minutes on this machine (sbu_minutes),
    with its tests if a test step runs (not skip_tests, and its opt: tags match the
    option values); None if the package has no SBU figure."""
    if data.get("sbu") is None:
        return None
    runs = deps.tests_run(deps.test_gates(data), lambda o: option_on(values, o))
    tests = 0 if skip_tests or not runs else (data.get("sbu_tests") or 0)
    return (data["sbu"] + tests) * settings.get().sbu_minutes


def built_sbu(data: dict, steps: list, selected: list[int], skipped: list[int], only: list[str]) -> float | None:
    """The book's SBU for what a build ran: the package's, plus its tests' if a test
    step ran. None for a partial build (--only, or steps skipped at --step's
    prompt), whose time is not the package's."""
    if only or skipped:
        return None
    tests_ran = any("test" in steps[i].tags for i in selected)
    return sbu.run_sbu(data, tests_ran)


def format_duration(seconds: float) -> str:
    seconds = int(round(seconds))
    h, rest = divmod(seconds, 3600)
    m, s = divmod(rest, 60)
    return f"{h}h {m:02d}m {s:02d}s" if h else f"{m}m {s:02d}s" if m else f"{s}s"


def chown_tree(path: Path, user: pwd.struct_passwd) -> None:
    """Give the tree to the build user (after a root step, so user steps can write
    in it). Not when that is root (lfs_db): root owns it anyway, and LFS's own
    `chown -R tester .` before a test suite must stay as it is."""
    if user.pw_uid == 0:
        return
    uid, gid = user.pw_uid, user.pw_gid
    # a file with links outside the tree is another file, not the build's: rust's
    # install hard-links /usr/bin/llc and the other LLVM tools into its tree, and
    # chown -R gave them to the build user. Hard links all in the tree are chowned.
    linked: dict[tuple[int, int], list] = {}  # (dev, ino) -> [path, links in the tree, st_nlink]
    os.lchown(path, uid, gid)
    for root, dirs, files in os.walk(path):
        for n in dirs + files:
            p = os.path.join(root, n)
            st = os.lstat(p)
            if st.st_nlink > 1 and not stat.S_ISDIR(st.st_mode):
                linked.setdefault((st.st_dev, st.st_ino), [p, 0, st.st_nlink])[1] += 1
            else:
                os.lchown(p, uid, gid)
    for p, found, nlink in linked.values():
        if found >= nlink:
            os.lchown(p, uid, gid)


def write_baseline(state_dir: Path, user: pwd.struct_passwd, chroot: Path | None = None) -> None:
    """Names of the variables a fresh bash has, so they aren't carried between steps
    (chroot: the chroot's bash)."""
    argv = ["/bin/bash", "-c", "compgen -v"]
    out = subprocess.run(
        [CHROOT, str(chroot)] + argv if chroot else argv, env=make_env("root", user, state_dir, chroot=chroot),
        capture_output=True, text=True, check=True,
    ).stdout.split()
    # PATH is carried, so steps may extend it; JOB_VARS come with every step, ROOT_VARS
    # with every root step (not carried to a user step after it)
    names = sorted((set(out) | set(JOB_VARS) | set(ROOT_VARS)) - {"PATH"})
    (state_dir / "baseline").write_text("\n".join(names) + "\n")


# ---------------------------------------------------------------- main

def parse_args(argv: list[str]) -> dict:
    opts = {"optional": False, "opt": {}, "set": {}, "skip_tests": False, "resume": False, "step": False, "keep": False,
            "dry_run": False, "show_output": False, "script": False, "script_dir": None,
            "download_only": False, "no_download": False, "insecure_tls": False,
            "user": settings.get().build_user, "package": None, "packages": [],
            "with_deps": False, "yes": False, "no_recommended": False, "with": set(), "rebuilds": False,
            "upgrade": False,
            "without": set(), "no_config": False, "config": {}, "only": [],
            "downgrade": False, "reason": "requested"}
    it = iter(argv)
    for a in it:
        if a in ("-h", "--help"):
            print(__doc__)
            sys.exit(0)
        elif a == "--optional":
            opts["optional"] = True
        elif a == "--opt":
            try:
                opts["opt"].update(parse_opt_arg(next(it, None) or ""))
            except ValueError as e:
                sys.exit(str(e))
        elif a == "--set":
            try:
                name, value = step_settings.parse_set_arg(next(it, None) or "")
            except ValueError as e:
                sys.exit(str(e))
            opts["set"][name] = value
        elif a == "--skip-tests":
            opts["skip_tests"] = True
        elif a == "--resume":
            opts["resume"] = True
        elif a == "--step":
            opts["step"] = True
        elif a == "--downgrade":
            opts["downgrade"] = True
        elif a == "--keep":
            opts["keep"] = True
        elif a == "--show-output":
            opts["show_output"] = True
        elif a == "--dry-run":
            opts["dry_run"] = True
        elif a == "--script":
            opts["script"] = opts["dry_run"] = True
        elif a == "--script-dir":
            opts["script_dir"] = Path(next(it, None) or sys.exit("--script-dir needs a directory"))
            opts["script"] = opts["dry_run"] = True
        elif a == "--download-only":
            opts["download_only"] = True
        elif a == "--no-download":
            opts["no_download"] = True
        elif a == "--insecure-tls":
            opts["insecure_tls"] = True
        elif a == "--user":
            opts["user"] = next(it, None) or sys.exit("--user needs a name")
        elif a == "--with-deps":
            opts["with_deps"] = True
        elif a == "--yes":
            opts["yes"] = True
        elif a == "--no-recommended":
            opts["no_recommended"] = True
        elif a == "--rebuilds":
            opts["rebuilds"] = True
        elif a == "--upgrade":
            opts["upgrade"] = True
        elif a == "--with":
            value = next(it, None) or sys.exit("--with needs package names, e.g. --with doxygen,graphviz")
            opts["with"] |= {v.strip() for v in value.split(",") if v.strip()}
        elif a == "--without":
            value = next(it, None) or sys.exit("--without needs package names, e.g. --without sphinx")
            opts["without"] |= {v.strip() for v in value.split(",") if v.strip()}
        elif a == "--no-config":
            opts["no_config"] = True
        elif a == "--only":
            value = next(it, None) or sys.exit("--only needs component names, e.g. --only discover")
            opts["only"] += [v.strip() for v in value.split(",") if v.strip() and v.strip() not in opts["only"]]
        elif a == "--reason":  # set by --with-deps for each dependency it installs
            opts["reason"] = next(it, None) or sys.exit("--reason needs a text")
        elif a.startswith("-"):
            sys.exit(f"unknown option {a}")
        elif a not in opts["packages"]:
            opts["packages"].append(a)
    if not opts["packages"]:
        sys.exit(__doc__)
    opts["package"] = opts["packages"][0]
    if opts["download_only"] and opts["no_download"]:
        sys.exit("--download-only and --no-download contradict each other")
    if not opts["with_deps"] and (opts["no_recommended"] or opts["with"] or opts["rebuilds"] or opts["upgrade"]):
        sys.exit("--no-recommended, --with, --rebuilds and --upgrade only work with --with-deps")
    if opts["only"] and (opts["with_deps"] or len(opts["packages"]) > 1):
        sys.exit("--only builds components of one package; it doesn't work with --with-deps or several packages")
    if opts["yes"] and not (opts["with_deps"] or len(opts["packages"]) > 1):
        sys.exit("--yes only works with --with-deps or several packages")
    return opts


def load_config(opts: dict) -> system_config.SystemConfig:
    """system.toml, with --set's values in its settings (they win over the file's)."""
    try:
        cfg = system_config.load(enabled=not opts["no_config"])
    except system_config.ConfigError as e:
        raise RunnerError(str(e)) from None
    cfg.settings = {**cfg.settings, **opts.get("set", {})}
    return cfg


def apply_config(opts: dict, cfg: system_config.SystemConfig, name: str, data: dict,
                 installed: set[str]) -> tuple[dict, list[str]]:
    """The package's options (name -> (on, why)) from the command line, system.toml,
    their defaults and what is installed; --skip-tests where system.toml asks for
    it (the command line can only add to that); and what the file decides, for
    the install record. Returns (option values, lines to show)."""
    shown = []
    if not opts["skip_tests"] and cfg.skip_tests(name):
        opts["skip_tests"] = True
        shown.append(f"[test] steps skipped ({cfg.where(name, 'skip_tests')} in system.toml)")
    opts["config"] = cfg.record(name)
    # the install records, not just the names: an option may need a package built with one of its own
    records = installed_db.load_db().get("installed_packages", {}) if settings.get().installed_path.exists() else {}
    values = package_options.decide(data, name, {n: records.get(n, {}) for n in installed}, cfg,
                                    opts["opt"], opts["optional"], frozenset(opts["without"]))
    unknown = sorted(set(opts["opt"]) - set(values))
    if unknown:
        raise RunnerError(f"{name} has no option {', '.join(unknown)} (its options: "
                          f"{', '.join(sorted(values)) or 'none'}; see 'sol-pkg choices {name}')")
    for o, (on, why) in sorted(values.items()):
        shown.append(f"option {o}: {'on' if on else 'off'} ({why})")
    return values, shown


def load_package(name: str) -> tuple[dict, Path]:
    """Returns (package data, package files directory)."""
    index = load_index()
    if name not in index:
        raise RunnerError(f"package '{name}' is not in {settings.get().db_label}")
    errors: list[str] = []
    path = settings.get().db_root / index[name]
    data = validate_item(name, path, set(index), errors, [])
    if errors:
        raise RunnerError(f"{name} does not validate:\n  " + "\n  ".join(errors))
    return expand_version(data), package_files_dir(path)


def scan_excludes() -> set[str]:
    """Not scanned besides installed_db.SCAN_EXCLUDE: the build area, logs, this tool."""
    s = settings.get()
    return {str(s.sources_dir), str(s.logs_dir), str(ROOT), str(s.db_dir), str(s.state_dir)}


def split_modified(name: str, files: list[str], existing: set[str] | None,
                   taken: set[str] = frozenset()) -> tuple[list[str], list[str] | None]:
    """(the file list, the files in it the package modified rather than created)
    from this build's changed files and the snapshot of what existed before it.

    Files of the previous list that this build didn't touch and are still on disk
    stay in it, unless they are in taken: another package's since (see
    installed_db.taken_by_later), or in a directory the scans leave out (a core
    dump a list got before it was left out). A file that existed before counts as modified, unless the previous
    install created it (a reinstall rewrites its own files). The modified ones are
    None when the snapshot or the previous split isn't known."""
    old_path = installed_db.list_path(name)
    old = set(installed_db.read_list(old_path)) if old_path.exists() else set()
    old_mod = installed_db.read_modified(name) if old else set()
    kept = {f for f in old - set(files) - set(taken) if os.path.lexists(f)
            and not f.startswith(installed_db.DROPPED_FROM_LISTS)}
    all_files = sorted(set(files) | kept)
    if existing is None:
        return all_files, None
    if old_mod is None:  # the previous list doesn't say: count its files as created, as they were taken to be
        old_mod = set()
    old_created = old - old_mod
    modified = {f for f in files if f in existing and f not in old_created} | (old_mod & kept)
    return all_files, sorted(modified)


def split_dirs(name: str, changed: list[str], existing: set[str] | None) -> list[str] | None:
    """The directories the package created: those changed while it was built that
    weren't there before it, and those of the previous install's that are still
    there. None when that isn't known: no snapshot of the directories (a build
    started by an older runner), or a previous install from before directories
    were recorded, which may have created some of those there now."""
    if existing is None:
        return None
    old = installed_db.read_dirs(name)
    if old is None and installed_db.list_path(name).exists():
        return None
    kept = {d for d in old or [] if os.path.isdir(d) and not os.path.islink(d)}
    return sorted({d for d in changed if d not in existing} | kept)


UP_TO_DATE = "-- Up-to-date: /"
PIP_SATISFIED = "Requirement already satisfied: "
# pip's "Requirement already satisfied: packaging>=19 in /usr/lib/python3.15/site-packages
# (from meson-python==0.18.0) (25.0)": the name, where it is, and its version (the last brackets)
PIP_SATISFIED_RE = re.compile(r"Requirement already satisfied: ([A-Za-z0-9][A-Za-z0-9._-]*)\S* in (/\S+) .*\(([^()\s]+)\)$")


def pip_name(name: str) -> str:
    """A distribution's name as pip compares them: Charset_Normalizer -> charset-normalizer."""
    return re.sub(r"[-_.]+", "-", name).lower()


def pip_record_files(name: str, site: str, version: str) -> set[str]:
    """The files of the distribution name-version installed in site, from its
    dist-info's RECORD (its scripts too: ../../../bin/pip3)."""
    infos = [d for d in Path(site).glob("*.dist-info") if pip_name(d.name[:-len(".dist-info")].partition("-")[0]) == pip_name(name)]
    infos = [d for d in infos if d.name[:-len(".dist-info")].partition("-")[2] == version] or infos
    files: set[str] = set()
    for info in infos:
        try:
            with open(info / "RECORD", newline="", errors="replace") as f:
                files.update(os.path.normpath(os.path.join(site, row[0])) for row in csv.reader(f) if row and row[0])
        except OSError:
            continue
    return files


# a .packlist line: the path, then what ExtUtils::Packlist knows of it, if anything
# ("/usr/bin/perl type=link from=/usr/bin/perl5.44.0")
PACKLIST_DATA_RE = re.compile(r" \w+=.*$")


def packlist_files(changed: list[str]) -> set[str]:
    """The files named in the .packlist files among changed (this build wrote them)
    that it didn't change itself: Perl's installperl, and ExtUtils::Install for a
    module, leave a file alone when it is the same as the one they would install,
    and say nothing about it, so chapter 8's perl keeps most of chapter 7's (the same
    version), and a reinstall all of its own. The .packlist names every file the
    install placed, those too. Both add the entries of the .packlist they find, so
    it can name files an earlier install placed and this one didn't: those count as
    installed again, kept rather than taken for stale."""
    changed_set = set(changed)
    found: set[str] = set()
    for packlist in changed:
        if os.path.basename(packlist) != ".packlist":
            continue
        try:
            with open(packlist, errors="replace") as f:
                lines = f.read().splitlines()
        except OSError:
            continue
        for line in lines:
            path = PACKLIST_DATA_RE.sub("", line).replace("/./", "/")
            if not path.startswith("/"):
                continue
            path = os.path.normpath(path)
            try:
                if stat.S_ISDIR(os.lstat(path).st_mode):
                    continue
            except OSError:  # not there (any more)
                continue
            if path not in changed_set:
                found.add(path)
    return found


def up_to_date_files(log_dir: Path) -> set[str]:
    """The files the build's install left as they were because they hadn't changed,
    so their ctime doesn't show that this version installs them too: CMake's
    install prints '-- Up-to-date: PATH' for those and doesn't touch them, and pip
    (ensurepip in Python's make install, or a module's pip3 install) prints
    'Requirement already satisfied: NAME in SITE (VERSION)' and writes nothing of
    that distribution (its files are in the dist-info's RECORD)."""
    found: set[str] = set()
    satisfied: set[tuple[str, str, str]] = set()
    if log_dir.is_dir():
        for log in log_dir.glob("*.log"):
            with open(log, errors="replace") as f:  # line by line: a build's log can be large
                for line in f:
                    if line.startswith(UP_TO_DATE):
                        found.add(line[len(UP_TO_DATE) - 1:].rstrip())
                    elif line.startswith(PIP_SATISFIED) and (m := PIP_SATISFIED_RE.match(line.rstrip())):
                        satisfied.add(m.groups())
    for name, site, version in satisfied:
        found |= pip_record_files(name, site, version)
    return found


def other_options(prev: dict, installed: dict) -> list[str]:
    """['built with other options than 1.0 (docs off)'] when this build's options
    (installed, its record) differ from the previous install's (prev); else []."""
    old_opts = ((prev.get("installed") or {}).get("options")) or {}
    new_opts = installed["options"]
    changed = [o for o in sorted(set(old_opts) & set(new_opts)) if old_opts[o] != new_opts[o]]
    if not changed:
        return []
    return [f"built with other options than {prev['version']} ("
            + ", ".join(f"{o} {'on' if new_opts[o] else 'off'}" for o in changed) + ")"]


def other_database(prev: dict) -> list[str]:
    """['the version before was lfs_db's build'] when the previous install came from
    another database than this one: install_db's systemd over lfs_db's is another
    build of it, which may leave what the first installed on purpose (systemd's man
    pages from LFS's tarball, with its man option off). [] when it is this
    database's, or its record doesn't say."""
    old_db = (prev.get("installed") or {}).get("db")
    if not old_db or old_db == settings.get().db_label:
        return []
    return [f"the version before was {old_db}'s build"]


def incomplete(data: dict, installed: dict) -> list[str]:
    """Why this build may not have installed everything: steps skipped with --step,
    or a step other than a test that failed (may-fail); a [critical] test suite counts as
    a test (glibc's make check, which always has failures). [] when it ran them all."""
    why = []
    if installed["skipped"]:
        why.append(f"step {', '.join(map(str, installed['skipped']))} skipped (--step)")
    steps = parse_steps(data)
    failed = [i for i in installed["may_failed"] if i >= len(steps) or not {"test", "critical"} & set(steps[i].tags)]
    if failed:
        why.append(f"step {', '.join(map(str, failed))} failed (may-fail)")
    return why


def abi_rebuilds(name: str, data: dict, prev: dict, installed: dict, old_dirs: list[str] | None,
                 old_sonames: dict | None, old_files: list[str], kept: list[str], new_files: set[str],
                 sonames: dict) -> list[str]:
    """Mark the installed packages this upgrade leaves without what they were built
    against, and say so; returns those marked:
      * those with files in a directory the previous version created and this one
        installs nothing into: Python 3.15 leaves /usr/lib/python3.14 and the
        modules in it, which python3 no longer finds. Only one where the previous
        version left files of its own that haven't changed since (stale ones):
        not glib2's /usr/lib/gio/modules, which it creates empty, nor
        frameworks6's /opt/kf6/share/mime/application, whose files
        update-mime-database rewrites for other packages. Not when the options
        changed: a shared directory such as /usr/share/gtk-doc is left by
        turning docs off; nor when the version before was another database's
        build (other_database).
      * those with extension modules built for an ABI tag the previous version's
        had and this one's don't, wherever they are: cpython-314 after Python
        3.15, gobject-introspection's _giscanner (in glib2) outside python3.14.
      * those that need a soname the previous version provided, and this one (or
        another package) doesn't: libfoo.so.1 after an upgrade to libfoo.so.2.
    old_dirs, old_sonames: the previous install's (None: not recorded); old_files:
    the files the previous install created; kept: those of its files this build
    didn't install again; new_files: what this build installed; sonames:
    elf.sonames of the new list. A record without directories (from before they
    were recorded) has the directories of its files named after its version
    instead (versioned_dirs); one without sonames, those of the libraries kept.
    Nothing when the build may not have installed everything (incomplete)."""
    if incomplete(data, installed) or not (prev.get("installed") or {}).get("date"):
        return []
    to = f"{name} {data['meta']['version']}"
    targets: set[str] = set()
    notes = []
    if old_dirs is None:
        old_dirs = installed_db.versioned_dirs(old_files, prev["version"])
    if not other_options(prev, installed) and not other_database(prev):
        since = installed_db.since_ns(prev["installed"]["date"])
        left_behind = [f for f in kept if os.path.lexists(f) and os.lstat(f).st_ctime_ns <= since]
        left = [d for d in installed_db.abandoned_dirs(old_dirs, new_files)
                if any(f.startswith(d + "/") for f in left_behind)]
        users = installed_db.files_in(left, skip=name)
        hit = sorted({d for files in users.values() for d in left for f in files if f.startswith(d + "/")})
        targets.update(users)
        if users:
            notes.append(f"{plural(len(users), 'installed package')} {'has' if len(users) == 1 else 'have'} files in "
                         f"{', '.join(hit)}, which {to} installs nothing into")
    tags = installed_db.abi_tags(set(old_files) | set(kept)) - installed_db.abi_tags(new_files)
    modules = installed_db.modules_tagged(tags, skip=name)
    targets.update(modules)
    if modules:
        notes.append(f"{plural(len(modules), 'installed package')} {'has' if len(modules) == 1 else 'have'} "
                     f"modules built for {', '.join(sorted(tags))}, which {to} doesn't load: "
                     f"{', '.join(f'{p} ({min(fs)})' for p, fs in sorted(modules.items())[:3])}")
    kept_set = set(kept)
    had = set((old_sonames or {}).get("provides", {}).values()) \
        | {so for f, so in sonames["provides"].items() if f in kept_set}
    if had:
        now = {so for f, so in sonames["provides"].items() if f in new_files}
        dropped = had - now - installed_db.soname_providers(skip=name, exclude=set(old_files) | kept_set | new_files)
        needers = installed_db.soname_needers(skip=name)
        lost: dict[str, list[str]] = {}
        for so in sorted(dropped):
            for pkg in needers.get(so, []):
                lost.setdefault(pkg, []).append(so)
        targets.update(lost)
        if lost:
            notes.append(f"{plural(len(lost), 'installed package')} {'needs' if len(lost) == 1 else 'need'} "
                         f"{', '.join(sorted(dropped & {so for sos in lost.values() for so in sos}))}, "
                         f"which {to} no longer provides")
    marked = installed_db.mark_rebuilds(name, sorted(targets))
    if marked:
        for note in notes:
            print(f"note: {note}")
        shown = ", ".join(marked[:8]) + (f" and {len(marked) - 8} more" if len(marked) > 8 else "")
        print(f"      marked for a rebuild: {shown}; "
              f"'{how_to_run('sol-pkg list --needs-rebuild', 'installed_db.py list --needs-rebuild')}' lists them")
    return marked


def stale_report(name: str, data: dict, prev: dict, installed: dict, kept: list[str], old_modified: set[str] | None,
                 sonames: dict, up_to_date: set[str]) -> dict | None:
    """For files/<pkg>.stale: the files the previous install (prev, its record)
    created that this one didn't install again, sorted into those to remove and
    those to leave alone (installed_db.sort_stale). kept: the previous list's files
    this build didn't change; sonames: elf.sonames of the new list. Everything is
    left alone when this build may simply not have run the steps that install them:
    other options than the previous one, the previous one from another database
    (lfs_db's systemd, whose man pages install_db's leaves on purpose), steps
    skipped, or a step other than a test that failed. Made once this install's rebuild marks are, since its files are
    left alone while those are still marked. None when not known: the previous
    record has no date, or its list doesn't tell the files it created from those it
    modified."""
    rec = prev.get("installed") or {}
    if old_modified is None or not rec.get("date"):
        return None
    candidates = {f for f in kept if f not in old_modified and f not in up_to_date}
    if settings.get().db_label == "lfs_db":
        # chapter 8 installs over the temporary tools of chapters 6 and 7, so a
        # package's files there were "modified" by its first install (Python's
        # /usr/lib/python3.14, gawk's /usr/bin/gawk-5.4.1): its own, unless another
        # package created them
        over = {f for f in kept if f in old_modified and f not in up_to_date}
        candidates |= over - installed_db.created_by_others(over, skip=name)
    # one it only modified that another package lists too isn't known to be its own
    shared = installed_db.listed_by_others(name, candidates & old_modified)
    why_all = other_options(prev, installed) + other_database(prev) + incomplete(data, installed)
    provides = {f: so for f, so in sonames["provides"].items() if f in candidates}
    still = {so for f, so in sonames["provides"].items() if f not in candidates}
    remove, held = installed_db.sort_stale(candidates, installed_db.since_ns(rec["date"]), prev["version"],
                                           provides, still, installed_db.soname_needers(name),
                                           "; ".join(why_all) or None, installed_db.rebuilds_waiting(name), shared)
    return {"from": prev["version"], "to": data["meta"]["version"], "date": installed["date"],
            "since": rec["date"], "held_all": "; ".join(why_all) or None, "files": remove, "held": held}


def print_stale(name: str, report: dict) -> None:
    """The install's note on its stale report."""
    remove, held = report["files"], report["held"]
    if remove:
        print(f"note: of the files not reinstalled, {len(remove)} {'looks' if len(remove) == 1 else 'look'} stale: "
              f"{report['from']} created {'it' if len(remove) == 1 else 'them'} and {report['to']} didn't "
              f"install {'it' if len(remove) == 1 else 'them'}; "
              f"'{how_to_run(f'sol-pkg stale {name}', f'installed_db.py stale {name}')}' lists them, "
              "with --remove it removes them")
    if held:
        print(f"{'      ' if remove else 'note: of the files not reinstalled, '}{len(held)} "
              f"{'is' if len(held) == 1 else 'are'} left alone ({installed_db.summarize_reasons(held)})"
              + ("" if remove else f"; '{how_to_run(f'sol-pkg stale {name}', f'installed_db.py stale {name}')}' "
                 "lists them"))


def finish_install(name: str, data: dict, windows: list | None, opts: dict, may_failed: list[int],
                   skipped: list[int], build_seconds: float, existing: set[str] | None = None,
                   sbu: float | None = None, existing_dirs: set[str] | None = None) -> None:
    """Write the package's file list and record it in the installed-packages database.
    windows: when the steps ran ([start_ns, end_ns] pairs); existing, existing_dirs: the
    files and directories there before the build, or None if there was no snapshot (a
    build started by an older runner); sbu: the book's SBU for what the build ran
    (built_sbu), for sbu_minutes = "auto"."""
    installed = {
        "date": datetime.now().isoformat(timespec="seconds"),
        "options": {o: v[0] for o, v in sorted(opts.get("values", {}).items())},
        "skip_tests": opts["skip_tests"], "may_failed": may_failed,
        "skipped": skipped,
        "reason": opts["reason"],
        **({"config": opts["config"]} if opts.get("config") else {}),
        "build_seconds": int(round(build_seconds)),
        "sbu": sbu,
        "sol_pkg": version.version(),  # the tool and database that built it
        "db": settings.get().db_label,
        "files": None,
    }
    built = [c for c in components.built(data) if not c.option or option_on(opts.get("values", {}), c.option)]
    if built:
        installed["components"] = {c.name: c.version for c in built}
    if not settings.get().file_lists:
        print(f"No file list (file_lists = false for {settings.get().db_name})")
    elif data.get("chroot"):
        print("No file list (built in the chroot; the scan looks at the host's files)")
    elif windows is None:
        print("warning: this build was started by an older runner without a start time; no file list written")
    else:
        print("\nScanning for installed files ...", flush=True)
        changed_dirs = []
        changed = installed_db.scan_changed_during(windows, scan_excludes(), dirs=changed_dirs)
        taken = {}
        prev = (installed_db.load_db()["installed_packages"].get(name) or {}) \
            if settings.get().installed_path.exists() else {}
        old_date = (prev.get("installed") or {}).get("date")
        has_list = installed_db.list_path(name).exists()
        if old_date and has_list:
            old = set(installed_db.read_list(installed_db.list_path(name)))
            taken = installed_db.taken_by_later(name, old - set(changed), old_date)
        if taken:
            others = sorted(set(taken.values()))
            print(f"note: {len(taken)} files of the previous list belong to {', '.join(others)}, installed "
                  f"after it; dropped from the list, e.g. {min(taken)} ({taken[min(taken)]})")
        old_modified = installed_db.read_modified(name) if has_list else None
        old_dirs = installed_db.read_dirs(name) if has_list else None
        old_sonames = installed_db.read_sonames(name) if has_list else None
        old_created = [f for f in installed_db.read_list(installed_db.list_path(name))
                       if f not in (old_modified or set())] if has_list else []
        packed = packlist_files(changed) - set(taken)
        if packed:
            print(f"note: {len(packed)} files in the .packlist the install wrote were already there as it would "
                  f"install them, so it left them alone; recorded too, e.g. {min(packed)}")
        files, modified = split_modified(name, changed + sorted(packed), existing, set(taken))
        up_to_date = up_to_date_files(settings.get().logs_dir / f"{name}-{data['meta']['version']}") | packed
        kept = sorted(set(files) - set(changed) - up_to_date)
        if kept and modified is not None and other_database(prev):
            # another database's build of it left them, not this one: as modified, so
            # its next upgrade here doesn't take them for stale (install_db's systemd
            # keeps the man pages lfs_db's installed)
            modified = sorted(set(modified) | set(kept))
        if kept:
            print(f"note: {len(kept)} files from the previous install were not reinstalled; they stay "
                  f"on disk and in the list, e.g. {kept[0]}")
        dirs = split_dirs(name, changed_dirs, existing_dirs)
        sonames = installed_db.package_sonames(name, files, set(modified) if modified is not None else None)
        path = installed_db.write_list(name, files)
        installed_db.write_modified(name, modified)
        installed_db.write_dirs(name, dirs)
        installed_db.write_sonames(name, sonames)
        installed["files"] = str(path.relative_to(settings.get().state_dir))  # files/<pkg>.list
        installed["file_count"] = len(files)
        if modified is not None:
            installed["modified_count"] = len(modified)
        if dirs is not None:
            installed["dir_count"] = len(dirs)
        print(f"{len(files)} files recorded in {path}"
              + (f", {len(modified)} of them there before (modified, not created)" if modified
                 else "" if modified is not None else " (no snapshot from before the build: created and modified "
                 "files aren't told apart)")
              + (f"; {len(dirs)} directories created" if dirs else ""))
        for other, shared in installed_db.other_owners(name, files).items():
            print(f"note: {len(shared)} of these files are also listed by {other} "
                  f"(overwritten or modified), e.g. {shared[0]}")
    if opts.get("only"):
        record_components(name, installed, built)
        return
    installed_db.record_install(name, data["meta"], installed)
    print(f"Recorded {name}-{data['meta']['version']} in {settings.get().installed_path}")
    if installed["files"]:  # what this upgrade took away from other packages
        abi_rebuilds(name, data, prev, installed, old_dirs, old_sonames, old_created, kept,
                     set(changed) | up_to_date, sonames)
    marked = installed_db.mark_rebuilds(name, data["meta"].get("rebuilds", []))
    if marked and not under_with_deps():  # --with-deps reports these itself
        print(f"note: {', '.join(marked)} should be rebuilt now that {name} is installed; "
              f"'{how_to_run('sol-pkg list --needs-rebuild', 'installed_db.py list --needs-rebuild')}' lists them, "
              f"'{how_to_run('sol-pkg unmark PKG', 'installed_db.py unmark PKG')}' drops a mark you don't need")
    if installed["files"]:  # not for --only (returned above): a component's build leaves the others' files alone
        stale = stale_report(name, data, prev, installed, kept, old_modified, sonames, up_to_date) \
            if kept else None
        report = stale if stale and (stale["files"] or stale["held"]) else None
        installed_db.write_stale(name, report)
        if report:
            print_stale(name, report)


def record_components(name: str, new: dict, built: list) -> None:
    """--only: add what this build did to the package's install record, which keeps
    its date, reason, options and build time: the file list (new holds the old
    files plus this build's), the components' versions, their options on, and
    when each was rebuilt."""
    with installed_db.updating() as db:  # read and written as one change
        entry = db["installed_packages"][name]
        rec = dict(entry.get("installed") or {})
        rec["components"] = {**rec.get("components", {}), **{c.name: c.version for c in built}}
        rec["components_rebuilt"] = {**rec.get("components_rebuilt", {}), **{c.name: new["date"] for c in built}}
        if "options" in rec:  # a record without options counts as built with all of them
            rec["options"] = {**rec["options"], **{c.option: True for c in built if c.option}}
        rec["db"] = new["db"]
        if new.get("files") is not None:
            for key in ("files", "file_count", "modified_count", "dir_count"):
                if key in new:
                    rec[key] = new[key]
                else:
                    rec.pop(key, None)
        installed_db.record_install(name, {k: v for k, v in entry.items() if k != "installed"}, rec)
    print(f"Updated {name}'s record in {settings.get().installed_path}: rebuilt {', '.join(c.full for c in built)}")


def fetch_sources(full: str, data: dict, values: dict, insecure_tls: bool) -> None:
    """--download-only: fetch what is missing, then check every needed file."""
    sources = settings.get().sources_dir
    if not sources.is_dir():
        raise RunnerError(f"{sources} does not exist; create it first")
    for item in needed_downloads(data, values):
        if not source_path(item).exists():
            download(item, insecure_tls)
    check_sources(data, values, fetch=False, insecure_tls=False)
    print(f"All sources for {full} are in {sources}")


def narrow_to_components(name: str, data: dict, opts: dict) -> dict:
    """--only: the package with just those components. Naming one that has an
    option switches the option on (unless --opt says otherwise)."""
    try:
        data = components.only(name, data, opts["only"])
    except ValueError as e:
        raise RunnerError(str(e))
    for c in components.built(data):
        if c.option:
            opts["opt"].setdefault(c.option, True)
    return data


def check_installed_version(name: str, version: str) -> None:
    """--only adds to an install, so that install has to be of this version."""
    entry = installed_db.load_db().get("installed_packages", {}).get(name)
    if not entry:
        raise RunnerError(f"--only rebuilds components of an installed {name}, and {name} is not installed; "
                          f"install all of it first")
    if entry.get("version") != version:
        raise RunnerError(f"{name} {entry.get('version')} is installed and {settings.get().db_label} has {version}; "
                          f"--only would mix the two, so install all of {name} instead")


def check_downgrade(name: str, version: str, opts: dict) -> None:
    """An install of an older version than the installed one needs --downgrade."""
    if opts["downgrade"] or not settings.get().installed_path.exists():
        return
    have = installed_db.load_db().get("installed_packages", {}).get(name, {}).get("version")
    if have and compare_versions(version, have) < 0:
        raise RunnerError(f"{name} {have} is installed, and {settings.get().db_label} has the older {version}; "
                          f"add --downgrade to install {version} over it")


OLD_LOGS = 3  # earlier builds' logs kept: <pkg>-<ver>.prev-1 (the last one) to .prev-3


def keep_old_logs(log_dir: Path, keep: int = OLD_LOGS) -> None:
    """A build starting over: the last build's logs become <pkg>-<ver>.prev-1, the
    one before .prev-2, ..., up to keep; older ones are removed. (A rebuild with
    --only, or of a package that failed, no longer loses the logs of the build
    that came before.)"""
    if not log_dir.exists():
        return
    old = lambda n: log_dir.with_name(f"{log_dir.name}.prev-{n}")  # noqa: E731
    if old(keep).exists():
        shutil.rmtree(old(keep))
    for n in range(keep - 1, 0, -1):
        if old(n).exists():
            old(n).rename(old(n + 1))
    log_dir.rename(old(1))


def check_can_install(opts: dict, name: str) -> None:
    if opts["step"] and not sys.stdin.isatty():
        raise RunnerError("--step asks before each step, so it needs a terminal")
    if os.geteuid() != 0:
        raise RunnerError(f"must run as root (use {how_to_run(f'sol-pkg steps {name}', '--dry-run')} "
                          "to just list the steps)")
    s = settings.get()
    if not s.installed_path.exists():
        raise RunnerError(f"{s.installed_path} does not exist. Move the existing database "
                          "there (see docs/using.md), or create an empty one:\n"
                          f"  mkdir -p {s.state_dir}\n"
                          f"  echo '{{\"installed_groups\": [], \"installed_packages\": {{}}}}' > {s.installed_path}")


SETTING_RE = step_settings.SETTING_RE


def fill_settings(body: str, config_settings: dict, needed_by: str) -> str:
    """{setting:NAME} -> its value (a list: space-separated). config_settings: the
    package's defaults, the config's [settings] and --set together."""
    def value(m: re.Match) -> str:
        if m.group(1) not in config_settings:
            raise RunnerError(f"{needed_by} needs a value for '{m.group(1)}': set it in [settings] of "
                              f"{settings.get().config_path.name}, or with --set {m.group(1)}=VALUE")
        v = config_settings[m.group(1)]
        return " ".join(v) if isinstance(v, list) else v
    return SETTING_RE.sub(value, body)


def filled_steps(data: dict, options: dict | None = None, config_settings: dict | None = None,
                 jobs_text: str | None = None) -> tuple[dict[str, int | str], list[Step]]:
    """The placeholder values for this machine, and the steps with them filled in:
    {opt:NAME} switches first (their text may hold {version}), {setting:NAME} from
    --set, the config's [settings] or the package's default, then the rest. jobs_text: {build_jobs} becomes this
    instead of the number (--script: $JOBS)."""
    nproc, mem_gb = system_nproc(), system_mem_gb()
    values = {"nproc": nproc, "mem_gb": mem_gb, "version": data["meta"]["version"],
              "build_jobs": build_jobs(data.get("max_build_jobs"), nproc, mem_gb)}
    fill = {**values, "build_jobs": jobs_text} if jobs_text else values
    defs = package_options.definitions(data)
    out = []
    for s in parse_steps(data):
        body = package_options.fill(s.body, options or {}, defs)
        if config_settings is not None and SETTING_RE.search(body) and skip_reason_for_settings(s, options) is None:
            body = fill_settings(body, step_settings.values(data, config_settings), f"step {s.idx}")
        out.append(s._replace(body=fill_placeholders(body, fill)))
    return values, out


def missing_settings(order: list[str], packages: dict[str, dict], values: dict[str, dict],
                     config_settings: dict) -> list[str]:
    """For a plan: "PKG: step N needs a value for 'NAME' ..." for each package with a
    step to run that uses a setting [settings] doesn't have (values: its options)."""
    out = []
    for n in order:
        try:
            filled_steps(packages[n], values[n], config_settings)
        except RunnerError as e:
            out.append(f"{n}: {e}")
    return out


def skip_reason_for_settings(step: "Step", options: dict | None) -> str | None:
    """A step that won't run for its option needs no setting (its option is off)."""
    for tag in step.tags:
        ot = package_options.option_tag(tag)
        if ot and option_on(options or {}, ot[1]) != ot[0]:
            return "option"
    return None


def print_summary(runs: list[dict], not_started: list[str], seconds: float, skip_tests: bool) -> None:
    """--with-deps: one block per package run, so warnings don't scroll away.
    runs: {"name", "rebuild": why or None, "record": its installed record, or None
    if it failed}, in the order they ran (a package can run twice: build, rebuild)."""
    print(f"\n{'=' * 70}\nSummary{' (tests skipped: --skip-tests)' if skip_tests else ''}\n{'=' * 70}")
    rows = []
    for run in runs:
        n = run["name"]
        data = load_package(n)[0]
        full = f"{n}-{data['meta']['version']}"
        values, steps = filled_steps(data)
        log_dir = settings.get().logs_dir / full
        # the package file may have changed since the step ran
        body = lambda idx: steps[idx].body if idx < len(steps) else "(no longer in the package file)"  # noqa: E731
        log = lambda idx: log_dir / f"{idx:02d}-{steps[idx].role if idx < len(steps) else '*'}.log"  # noqa: E731
        lines = []
        rec = run["record"]
        if rec is not None:
            files = f"{rec['file_count']} files" if "file_count" in rec else "no file list"
            what = f"{format_duration(rec.get('build_seconds', 0))}, {files}"
            for idx in rec.get("may_failed", []):
                lines.append(f"! step {idx} failed (may-fail): {body(idx)}")
                lines.append(f"    log: {log(idx)}")
            for idx in rec.get("skipped", []):
                lines.append(f"! step {idx} skipped (--step): {body(idx)}")
            lines += [f"note: {fill_placeholders(note, values)}" for note in data.get("notes", [])]
        else:
            what = "FAILED"
            progress_path = settings.get().build_state_dir / full / "progress.json"
            try:
                progress = json.loads(progress_path.read_text())
                idx = progress["selected"][progress["pos"]]
                lines.append(f"! step {idx} failed: {body(idx)}")
                lines.append(f"    log: {log(idx)}")
            except (OSError, ValueError, KeyError, IndexError):
                lines.append("! failed before or outside the build steps; see the output above")
        if run["rebuild"]:
            what += f"; {run['rebuild']}"
        rows.append((full, what, lines, rec is not None))
    width = max((len(row[0]) for row in rows), default=0)
    for full, what, lines, _ in rows:
        print(f"  {full:<{width}}  {what}")
        for line in lines:
            print(f"  {'':<{width}}    {line}")
    if not_started:
        print(f"\nNot started: {', '.join(not_started)}")
    warnings = sum(1 for _, _, lines, ok in rows if ok for line in lines if line.startswith("!"))
    print(f"\nTotal: {format_duration(seconds)}"
          f"{f'; {warnings} warning' + ('' if warnings == 1 else 's') if warnings else ''}")


def order_targets(targets: list[str]) -> list[str]:
    """The named packages in an order that builds each after those of them it
    depends on (to build: required, recommended or optional; runtime ones don't
    count). Otherwise as named; a cycle keeps the order given."""
    index = load_index()
    needs = {}
    for t in targets:
        d = load_json(settings.get().db_root / index[t])["meta"]["dependencies"]
        runtime = set(d.get("runtime", []))
        needs[t] = [x for k in ("required", "recommended", "optional") for x in d.get(k, [])
                    if x in targets and x not in runtime and x != t]
    out, state = [], {}

    def visit(t: str) -> None:
        if state.get(t):
            return
        state[t] = "visiting"
        for x in needs[t]:
            if not state.get(x):
                visit(x)
        state[t] = "done"
        out.append(t)
    for t in targets:
        visit(t)
    return out


def install_with_deps(opts: dict) -> int:
    """--with-deps, or several packages: plan, confirm, fetch every source, then run
    this script once per package (so each sees what the previous ones installed,
    e.g. for if: tags). Without --with-deps only the named packages are built (an
    installed one again), in the order their dependencies on each other need."""
    targets = opts["packages"]
    name = " ".join(targets)  # for messages
    if settings.get().installed_path.exists():
        installed = installed_db.load_db()["installed_packages"]
    elif opts["download_only"]:  # fetching needs neither root nor install records
        installed = {}
    elif opts["dry_run"]:  # nor does a plan, its steps or scripts (before `sol-pkg lfs prepare`)
        print(f"note: no {settings.get().installed_path}: planned as if nothing is installed")
        installed = {}
    else:
        check_can_install(opts, targets[0])  # explains how to create it
    unknown = [t for t in targets if t not in load_index()]
    if unknown:
        raise RunnerError(f"not in {settings.get().db_root.name}: {', '.join(unknown)}")
    defined = {t: package_options.definitions(load_package(t)[0]) for t in targets}
    nowhere = sorted(o for o in opts["opt"] if not any(o in d for d in defined.values()))
    if nowhere:
        raise RunnerError(f"none of {', '.join(targets)} has the option {', '.join(nowhere)}")
    cfg = load_config(opts)
    if opts["with_deps"]:
        plan = deps.resolve(targets, installed, recommended=not opts["no_recommended"],
                            with_optional=frozenset(opts["with"]), rebuild_installed=opts["rebuilds"],
                            without=frozenset(opts["without"]), config=cfg, options=opts["opt"],
                            all_options=opts["optional"], upgrade=opts["upgrade"])
    else:
        # just these, installed or not (an update rebuilds what is installed)
        plan = deps.Plan()
        plan.order = order_targets(targets)
        for t in plan.order:
            plan.versions[t] = load_package(t)[0]["meta"]["version"]
            have = installed.get(t, {}).get("version")
            plan.reason[t] = "requested" + (f", replacing {have}" if have else "")
        deps.find_downgrades(plan, installed)
    kernel_notes = kernel.notes(
        kernel.plan_sources(plan, targets, installed, cfg, opts["opt"], opts["optional"], opts["skip_tests"],
                            frozenset(opts["without"])),
        kernel.hint_args(opts["skip_tests"], not opts["no_config"], opts["without"], opts["opt"], opts["optional"]),
        targets) if plan.ok else []
    deps.print_plan(targets, plan, skip_tests=opts["skip_tests"], kernel_notes=kernel_notes)
    if not plan.ok:
        print("\nNothing was installed.")
        return 1
    if not plan.order:
        return 0

    packages = {n: load_package(n)[0] for n in plan.order}
    full = {n: f"{n}-{d['meta']['version']}" for n, d in packages.items()}
    # the options each package will be built with, as far as can be told before the
    # earlier ones are built (what is installed now plus what the plan installs), for
    # the downloads they need; each run decides them again itself
    will_have = set(installed) | set(plan.order)
    # options the plan switches on because another package's option needs them (appstream's qt)
    required = {n: {o: True for o in plan.required_options.get(n, {})} for n in plan.order}
    def cli_options(n: str) -> dict[str, bool]:
        """--opt for a named package (those of its options), plus options another package's option needs."""
        mine = {o: v for o, v in opts["opt"].items() if o in defined.get(n, {})} if n in targets else {}
        return {**required.get(n, {}), **mine}
    wants_optional = {n: package_options.decide(packages[n], n, will_have, cfg, cli_options(n),
                                                opts["optional"] and n in targets, frozenset(opts["without"]))
                      for n in plan.order}
    # a step that uses {setting:NAME} without a value would stop the run when that
    # package's turn comes, maybe hours in: say so before anything starts
    unset = missing_settings(plan.order, packages, wants_optional, cfg.settings)
    if opts["script"]:
        return write_scripts(plan.order, opts, cfg, will_have, wants_optional)
    if opts["dry_run"]:
        for line in unset:
            print(f"note: {line}")
        return 0
    if unset and not opts["download_only"]:
        raise RunnerError("a setting the plan needs isn't set:\n  " + "\n  ".join(unset))

    if opts["download_only"]:
        for n in plan.order:
            fetch_sources(full[n], packages[n], wants_optional[n], opts["insecure_tls"])
        return 0

    check_can_install(opts, targets[0])
    if plan.downgrades and not opts["downgrade"]:
        raise RunnerError(f"the plan would downgrade {', '.join(sorted(plan.downgrades))} (DOWNGRADE above); "
                          "add --downgrade if that is what you want")
    resumable = [n for n in plan.order if (settings.get().build_state_dir / full[n] / "progress.json").exists()]
    if opts["resume"]:
        if resumable:
            print(f"\nResuming {', '.join(full[n] for n in resumable)} where it stopped.")
        else:
            print("\nnote: nothing to resume; starting each package from the beginning")
    elif resumable:
        print(f"\nnote: {', '.join(full[n] for n in resumable)} stopped partway last time; it starts "
              "over (use --resume to continue it instead)")

    if not opts["yes"]:
        if not sys.stdin.isatty():
            raise RunnerError("this asks before it starts; without a terminal, add --yes")
        try:
            answer = input(f"\nInstall {'these ' + str(len(plan.order)) + ' packages' if len(plan.order) > 1 else 'it'}? "
                           "[y/N] ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            answer = ""
        if answer not in ("y", "yes"):
            print("Nothing was installed.")
            return 1

    lock = take_lock()  # noqa: F841 (held until exit; the runs below skip taking it)
    record = RunRecord([RunRecord.entry(n, full[n], plan.reason[n], False,
                                        book_minutes(packages[n], opts["skip_tests"] or cfg.skip_tests(n),
                                                     wants_optional[n]))
                        for n in plan.order], opts["skip_tests"])
    if not opts["no_download"]:
        record.phase("fetching sources")
        print("\nFetching sources ...")
        for n in plan.order:
            fetch_sources(full[n], packages[n], wants_optional[n], opts["insecure_tls"])

    common = [flag for flag, key in (("--skip-tests", "skip_tests"), ("--step", "step"), ("--keep", "keep"),
                                     ("--show-output", "show_output"),
                                     ("--no-download", "no_download"), ("--insecure-tls", "insecure_tls"),
                                     ("--no-config", "no_config"), ("--downgrade", "downgrade"))
              if opts[key]] + ["--user", opts["user"]]
    env = dict(os.environ, __RUNNER_PARENT_LOCK=str(os.getpid()))
    index = load_index()
    walk = plan.walk
    # (package, the package that triggered it): each rebuild runs at most once per
    # trigger, so two packages that list each other in meta.rebuilds can't loop
    rebuilt: set[tuple[str, str]] = set()
    queue = [(n, plan.reason[n], False, e) for n, e in zip(plan.order, record.data["packages"])]
    done: list[str] = []
    runs: list[dict] = []
    start = time.monotonic()
    while queue:
        n, why, is_rebuild, entry = queue.pop(0)
        label = "rebuild" if is_rebuild else f"{plan.order.index(n) + 1}/{len(plan.order)}"
        print(f"\n{'=' * 70}\n[{label}] {n}  ({why})\n{'=' * 70}", flush=True)
        args = [sys.executable, str(Path(__file__).resolve()), n, *common, "--reason",
                installed.get(n, {}).get("installed", {}).get("reason", why) if is_rebuild else why]
        # system.toml's choices are applied by each run itself; the command line's are for
        # the requested package, plus options another package's option needs (appstream's qt)
        cli = cli_options(n)
        if n in targets and opts["optional"]:
            args.append("--optional")
        if cli:
            args += ["--opt", ",".join(f"{o}={'on' if v else 'off'}" for o, v in cli.items())]
        for k, v in opts["set"].items():
            args += ["--set", f"{k}={v}"]
        if opts["without"]:
            args += ["--without", ",".join(sorted(opts["without"]))]
        if opts["resume"] and n in resumable and not is_rebuild:
            args.append("--resume")
            resumable.remove(n)
        record.start(entry)
        status = subprocess.run(args, env=env).returncode
        run = {"name": n, "rebuild": why if is_rebuild else None, "record": None}
        runs.append(run)
        if status != 0:
            record.end(entry, False, None)
            record.finish("failed")
            print_summary(runs, [q[0] + (" (rebuild)" if q[2] else "") for q in queue],
                          time.monotonic() - start, opts["skip_tests"])
            print(f"\n!! {n} did not {'rebuild' if is_rebuild else 'install'} "
                  f"({len(done)} done{': ' + ', '.join(done) if done else ''}).", file=sys.stderr)
            again = f"{name}{' --with-deps' if opts['with_deps'] else ''} --resume"
            print(f"   fix the problem, then: {how_to_run(f'sol-pkg install {again}', f'runner.py {again}')}",
                  file=sys.stderr)
            if is_rebuild:
                print(f"   ({n} stays marked as needing a rebuild until it is reinstalled)", file=sys.stderr)
            return status
        done.append(f"{n} (rebuilt)" if is_rebuild else n)
        # what installing n marked for a rebuild: do those now, before anything
        # that might need the rebuilt version
        now = installed_db.load_db()["installed_packages"]
        run["record"] = now.get(n, {}).get("installed", {})
        record.end(entry, True, run["record"].get("build_seconds"))
        always = (packages[n] if n in packages else load_package(n)[0])["meta"].get("rebuilds_always", [])
        triggered = [p for p, e in now.items()
                     if n in e.get("needs_rebuild", []) and (p, n) not in rebuilt and p in index
                     and (p in walk or opts["rebuilds"] or p in always)]
        older = {p: load_package(p)[0]["meta"]["version"] for p in triggered}
        older = {p: v for p, v in older.items()
                 if not opts["downgrade"] and compare_versions(v, now[p].get("version", v)) < 0}
        for p, v in older.items():
            print(f"note: {p} is not rebuilt after {n}: {now[p]['version']} is installed and {settings.get().db_label} has "
                  f"the older {v} (--downgrade); it stays marked as needing a rebuild")
        triggered = [p for p in triggered if p not in older]
        new = []
        for p in triggered:
            pdata = load_package(p)[0]
            values = package_options.decide(pdata, p, now, cfg)
            new.append(RunRecord.entry(p, f"{p}-{pdata['meta']['version']}", f"rebuild after {n}", True,
                                       book_minutes(pdata, opts["skip_tests"] or cfg.skip_tests(p), values)))
        at = record.data["packages"].index(entry) + 1
        record.data["packages"][at:at] = new
        record.save()
        for p, e in reversed(list(zip(triggered, new))):
            rebuilt.add((p, n))
            queue.insert(0, (p, f"rebuild after {n}", True, e))
        left = [p for p, e in now.items() if n in e.get("needs_rebuild", []) and p not in triggered]
        if left:
            print(f"note: {', '.join(left)} marked as needing a rebuild now that {n} is installed "
                  f"('{how_to_run('sol-pkg list --needs-rebuild', 'installed_db.py list --needs-rebuild')}'; "
                  f"'{how_to_run('sol-pkg unmark PKG', 'installed_db.py unmark PKG')}' drops a mark you don't need)")
        installed = now
    record.finish("done")
    print_summary(runs, [], time.monotonic() - start, opts["skip_tests"])
    count = f"{len(done)} package{'' if len(done) == 1 else 's'}"
    what = f" for {name}" if opts["with_deps"] else ""
    print(f"\nInstalled {count}{what} in {format_duration(time.monotonic() - start)}: {', '.join(done)}")
    return 0


# ---------------------------------------------------------------- --script

SCRIPT_OUT = sys.stdout  # where --script writes (stdout; everything else goes to stderr then)


def script_sources_text() -> str:
    """SOURCES_DIR for a script: $LFS/sources when it is in lfs_dir."""
    s = settings.get()
    sources = str(s.sources_dir)
    if s.lfs_dir and (sources == str(s.lfs_dir) or sources.startswith(str(s.lfs_dir) + "/")):
        return "$LFS" + sources[len(str(s.lfs_dir)):]
    return sources


ARCHIVE_EXT_RE = re.compile(r"\.(tar(\.\w+)?|tgz|tbz2?|txz|zip)$")


def script_package(name: str, data: dict, files_dir: Path, option_values: dict, shown: list[str],
                   skip_tests: bool, installed: set[str], cfg: system_config.SystemConfig,
                   user: str, keep: bool) -> str:
    """The package's steps as a script (stepscript.py), as this machine's runner would run them."""
    if components.components(data):
        raise RunnerError(f"{name} builds components (a loop page); --script doesn't do those")
    s = settings.get()
    full = f"{name}-{data['meta']['version']}"
    chroot = chroot_root(data)
    values, steps = filled_steps(data, option_values, cfg.settings, jobs_text="$JOBS")
    header = list(shown)
    if skip_tests:
        header.append("[test] steps skipped")
    if any(conditional_tag(t) for st in steps for t in st.tags):
        header.append(f"if:/if-not: steps chosen by what {s.installed_path} lists")
    script_steps = []
    for st in steps:
        config = None
        m = CONFIG_FILE_RE.fullmatch(st.body.strip())
        if m:
            src, dest, mode = parse_config_file_args(m.group(1))
            config = (dest, mode, (files_dir / src).read_text())
        script_steps.append(stepscript.ScriptStep(st.idx, st.role, st.tags, st.body,
                                                  skip_reason(st, option_values, skip_tests, installed), config))
    downloads = all_downloads(data)
    if not downloads:
        src_dir, unpack_cmds = full, ['mkdir -v "$PACKAGE"']
    else:
        archive = source_path(downloads[0])
        tool = "python3 -m zipfile -e {f} {d}" if archive.name.endswith(".zip") else "tar xvf {f}{d}"
        if archive.exists():
            tree, into = source_layout(archive, full)
            own_dir = into != s.sources_dir  # no top directory: unpacked into NAME-VERSION
        else:
            stem = ARCHIVE_EXT_RE.sub("", archive.name)
            # cups-2.4.19-source.tar.gz unpacks to cups-2.4.19
            tree, own_dir = s.sources_dir / (full if stem.startswith(full + "-") else stem), False
            header.append(f"{archive.name} isn't in {s.sources_dir} yet: "
                          "the name of the directory it unpacks to is a guess")
        src_dir = tree.name
        if own_dir:
            dest = ' "$PACKAGE"' if archive.name.endswith(".zip") else ' -C "$PACKAGE"'
            unpack_cmds = ['mkdir -v "$PACKAGE"', tool.format(f=archive.name, d=dest)]
        else:
            unpack_cmds = [tool.format(f=archive.name, d=" ." if archive.name.endswith(".zip") else "")]
    environment = None
    if s.profile != Path("/etc/profile") and not chroot:
        if s.profile.is_file():
            environment = s.profile.read_text()
        else:
            header.append(f"the runner would source {s.profile} first, which isn't here")
    run = [st for st in script_steps if st.skip is None]
    other = next((st.role for st in run if st.role != "root"), None)
    if chroot and other:
        raise RunnerError(f"{name}'s steps run in the chroot, as root, but it has {other} steps")
    return stepscript.render(stepscript.ScriptPackage(
        full=full, db=s.db_label, user=user if any(st.role == "user" for st in run) else "root",
        sources=str(in_chroot(s.sources_dir, chroot)) if chroot else script_sources_text(),
        src_dir=src_dir, unpack=unpack_cmds, steps=script_steps, keep=keep,
        header=header, environment=environment, jobs=values["build_jobs"], parallel_make=s.parallel_make,
        max_jobs=values["build_jobs"] if data.get("max_build_jobs") is not None else None,
        needs_lfs=s.lfs_dir is not None and not chroot, chroot=chroot is not None))


def write_scripts(order: list[str], opts: dict, cfg: system_config.SystemConfig, installed: set[str],
                  decided: dict[str, dict] | None = None) -> int:
    """--script / --script-dir: each package's script, in this order. decided: the
    options a --with-deps plan worked out for each; else they are decided here, as
    for an install of that package alone."""
    texts = []
    for name in order:
        data, files_dir = load_package(name)
        o = dict(opts)  # apply_config may switch --skip-tests on for one package
        if decided is not None:
            values = decided[name]
            o["skip_tests"] = opts["skip_tests"] or cfg.skip_tests(name)
            shown = [f"option {k}: {'on' if on else 'off'} ({why})" for k, (on, why) in sorted(values.items())]
        else:
            values, shown = apply_config(o, cfg, name, data, installed)
        texts.append((name, script_package(name, data, files_dir, values, shown, o["skip_tests"], installed,
                                           cfg, opts["user"], opts["keep"])))
    if opts["script_dir"]:
        opts["script_dir"].mkdir(parents=True, exist_ok=True)
        width = max(2, len(str(len(texts))))
        for i, (name, text) in enumerate(texts, 1):
            path = opts["script_dir"] / f"{i:0{width}d}-{name}.sh"
            path.write_text(text)
            path.chmod(0o755)
            print(path)
    else:
        SCRIPT_OUT.write("\n".join(text for _, text in texts))
        SCRIPT_OUT.flush()
    return 0


def main() -> int:
    opts = parse_args(sys.argv[1:])
    if opts["script"] and not opts["script_dir"]:
        # the script on stdout; the plan and notes to stderr
        global SCRIPT_OUT
        SCRIPT_OUT, sys.stdout = sys.stdout, sys.stderr
    if opts["script"] and not opts["with_deps"]:
        return write_scripts(order_targets(opts["packages"]), opts, load_config(opts), load_installed_names([]))
    if len(opts["packages"]) > 1 and opts["dry_run"] and not opts["with_deps"]:
        # `sol-pkg steps a b`: each one's steps
        status = 0
        for n in opts["packages"]:
            args = [a for a in sys.argv[1:] if a not in opts["packages"]] + [n]
            print(f"{'=' * 70}\n{n}\n{'=' * 70}", flush=True)
            status |= subprocess.run([sys.executable, str(Path(__file__).resolve()), *args]).returncode
        return status
    if opts["with_deps"] or len(opts["packages"]) > 1:
        return install_with_deps(opts)
    name = opts["package"]
    data, files_dir = load_package(name)
    version = data["meta"]["version"]
    full = f"{name}-{version}"
    installed = load_installed_names([])
    state_dir = settings.get().build_state_dir / full
    if opts["resume"] and (state_dir / "progress.json").exists():
        saved_only = json.loads((state_dir / "progress.json").read_text()).get("only", [])
        if saved_only != opts["only"]:
            print(f"note: resuming the original run, which built "
                  f"{'only ' + ', '.join(saved_only) if saved_only else 'every component'}")
        opts["only"] = saved_only
    if opts["only"]:
        data = narrow_to_components(name, data, opts)
    cfg = load_config(opts)
    option_values, shown = apply_config(opts, cfg, name, data, installed)
    opts["values"] = option_values
    for line in shown:
        print(f"{name}: {line}")

    values, steps = filled_steps(data, option_values, cfg.settings)
    chroot = chroot_root(data)
    file_lists = settings.get().file_lists and chroot is None
    # on its own (a --with-deps run's plan had them), and not again when resuming
    if data.get("kernel") and not under_with_deps() and not opts["resume"]:
        ctx = kernel.Context(
            tests=any("test" in s.tags for s in select_steps(steps, option_values, opts["skip_tests"], installed)),
            options={o: on for o, (on, _) in option_values.items()}, present=set(installed) | {name})
        args = kernel.hint_args(opts["skip_tests"], not opts["no_config"], opts["without"], opts["opt"],
                                opts["optional"])
        for line in kernel.notes([(name, data["kernel"], ctx)], args, [name]):
            print(line)

    if opts["dry_run"]:
        if not opts["only"]:
            try:
                check_downgrade(name, version, opts)
            except RunnerError as e:
                print(f"DOWNGRADE: {e}")
        selected = select_steps(steps, option_values, opts["skip_tests"], installed)
        print(f"{full}: {len(selected)} of {len(steps)} steps selected, build_jobs={values['build_jobs']}"
              + (f" (also MAKEFLAGS, TESTSUITEFLAGS=-j{values['build_jobs']})" if settings.get().parallel_make else ""))
        if chroot:
            print(f"In the chroot: the steps run in {chroot}, as root (it mounts the virtual file systems first)")
        reasons = [skip_reason(s, option_values, opts["skip_tests"], installed) for s in steps]
        shown = set()
        for step, reason in zip(steps, reasons):
            if step.component and step.component not in shown:
                # a component none of whose steps run: one line instead of each step
                mine = [i for i, s in enumerate(steps) if s.component == step.component]
                why = {reasons[i] for i in mine}
                if len(why) == 1 and None not in why:
                    shown.add(step.component)
                    print(f"  [{mine[0]:2d}-{mine[-1]}] skip ({why.pop()}) component {step.component}")
                    continue
            if step.component in shown:
                continue
            mark = f"skip ({reason})" if reason else "run"
            print(f"  [{step.idx:2d}] {mark:22s} {step_label(step)}")
        for c in components.components(data):
            if c.skip:
                print(f"  not built: {c.full} ({c.skip})")
        needed = needed_downloads(data, option_values)
        print("Sources:" if all_downloads(data) else "Sources: none (the steps run in an empty directory)")
        for item in all_downloads(data):
            path = source_path(item)
            state = "present" if path.exists() else "missing" if item in needed else "missing (not needed)"
            print(f"  {state:22s} {path}")
        return 0

    if opts["download_only"]:
        fetch_sources(full, data, option_values, opts["insecure_tls"])
        return 0

    check_can_install(opts, name)
    if opts["only"]:
        check_installed_version(name, version)
    else:
        check_downgrade(name, version, opts)
    # with --with-deps, the parent runner holds the lock for the whole run
    lock = None if under_with_deps() else take_lock()  # noqa: F841
    # on its own (not one of a --with-deps run's packages): a plan of one
    record = None if lock is None else RunRecord(
        [RunRecord.entry(name, full, opts["reason"], False, book_minutes(data, opts["skip_tests"], option_values))], opts["skip_tests"])
    if record:
        record.start(record.data["packages"][0])
    try:
        # in the chroot everything is root's (changingowner): no build user
        user = pwd.getpwuid(0) if chroot else pwd.getpwnam(opts["user"])
    except KeyError:
        raise RunnerError(f"build user '{opts['user']}' does not exist; create it with: useradd -m {opts['user']}")
    if chroot:
        in_chroot(settings.get().sources_dir, chroot)
        in_chroot(state_dir, chroot)
        mount_kernfs(chroot)

    log_dir = settings.get().logs_dir / full
    progress_path = state_dir / "progress.json"
    existing_path = state_dir / "existing"  # the snapshot of the files there before the build
    existing_dirs_path = state_dir / "existing-dirs"  # and of the directories

    if opts["resume"]:
        if not progress_path.exists():
            raise RunnerError(f"nothing to resume for {full} (no {progress_path})")
        progress = json.loads(progress_path.read_text())
        if progress["total_steps"] != len(steps):
            raise RunnerError(
                f"{name} now has {len(steps)} steps but had {progress['total_steps']} when this build started; "
                "--resume works with edited steps, but not with a different number of steps. "
                "Start over without --resume.")
        saved = {o: (on, "as when this build started") for o, on in progress.get("options", {}).items()}
        if ({o: v[0] for o, v in option_values.items()}, opts["skip_tests"]) != (
                progress.get("options", {}), progress["skip_tests"]):
            print("note: resuming with the options and --skip-tests choice of the original run")
        opts["skip_tests"] = progress["skip_tests"]
        option_values = opts["values"] = saved
        values, steps = filled_steps(data, option_values, cfg.settings)
        src_dir = Path(progress["src_dir"])
        selected = progress["selected"]
        pos = progress["pos"]
        may_failed = progress.get("may_failed", [])
        skipped = progress.get("skipped", [])
        # older runners saved only the start: everything since counts
        windows = progress.get("windows") or ([[progress["start_ns"], None]] if progress.get("start_ns") else None)
        build_seconds = progress.get("build_seconds", 0.0)
        if windows and windows[-1][1] is not None:
            # Files changed while the build waited (e.g. a dependency installed to fix it)
            # aren't this build's, but they were there before it touched them.
            paused = windows[-1][1] + 1
            gap_start = None
            if existing_path.exists() and file_lists:
                gap_start = time.time_ns()
                print("Noting the files changed while the build was paused ...", flush=True)
                gap_dirs = []
                gap = installed_db.scan_changed_during([[paused, None]], scan_excludes(), dirs=gap_dirs)
                with existing_path.open("a") as f:
                    f.write("".join(p + "\n" for p in gap))
                if existing_dirs_path.exists():  # a build started by an older runner has none
                    with existing_dirs_path.open("a") as f:
                        f.write("".join(p + "\n" for p in gap_dirs))
            windows.append(new_window(gap_start))
        if pos < len(selected):
            print(f"Resuming {full} at step {selected[pos]}")
        else:
            print(f"Resuming {full} after its last step")
    else:
        selected = [s.idx for s in select_steps(steps, option_values, opts["skip_tests"], installed)]
        if not graphical_session():
            for s in steps:
                if "graphical" in s.tags and skip_reason(s, option_values, opts["skip_tests"], installed) \
                        == "no graphical session":
                    print(f"note: step {s.idx} skipped, no graphical session (DISPLAY/WAYLAND_DISPLAY): "
                          f"{step_label(s)}")
        pos = 0
        may_failed = []
        skipped = []
        tarball = check_sources(data, option_values, fetch=not opts["no_download"],
                                insecure_tls=opts["insecure_tls"])
        # no downloads: the steps run in an empty directory, removed like a source tree
        src_dir, unpack_into = source_layout(tarball, full) if tarball else (settings.get().sources_dir / full, None)
        if src_dir.exists():
            print(f"Removing old {src_dir}")
            shutil.rmtree(src_dir)
        if state_dir.exists():
            shutil.rmtree(state_dir)
        if tarball is None:
            src_dir.mkdir()
        else:
            unpack(tarball, unpack_into)
            if not src_dir.is_dir():
                raise RunnerError(f"expected {src_dir} after unpacking {tarball.name}")
        state_dir.mkdir(parents=True)
        (state_dir / "cwd").write_text(f"{src_dir}\n")
        (state_dir / "vars.sh").write_text("")
        write_baseline(state_dir, user, chroot)
        keep_old_logs(log_dir)
        snapshot_start = None
        if file_lists:
            print("Noting the files already installed ...", flush=True)
            snapshot_start = time.time_ns()
            dirs = []
            existing_path.write_text("".join(p + "\n" for p in installed_db.scan_existing(scan_excludes(), dirs=dirs)))
            existing_dirs_path.write_text("".join(p + "\n" for p in dirs))
        windows = [new_window(snapshot_start)]
        build_seconds = 0.0

    log_dir.mkdir(parents=True, exist_ok=True)
    chown_tree(src_dir, user)
    chown_tree(state_dir, user)

    # the tree of the component being built (chowned back after root steps like src_dir)
    comp_dir = Path(progress["component_dir"]) if opts["resume"] and progress.get("component_dir") else None

    def save_progress(pos: int, running: bool = False) -> None:
        """running: a step is about to run, so the current window stays open; if the
        runner is killed during it, its files still count (they are rewritten when
        the step runs again on --resume). Otherwise the window ends now."""
        if windows:
            windows[-1][1] = None if running else time.time_ns()
        replace_file(progress_path, json.dumps({
            "src_dir": str(src_dir), "total_steps": len(steps), "selected": selected, "pos": pos,
            "component_dir": str(comp_dir) if comp_dir else None,
            "options": {o: v[0] for o, v in option_values.items()},
            "skip_tests": opts["skip_tests"], "may_failed": may_failed,
            "skipped": skipped, "windows": windows, "build_seconds": build_seconds,
            "only": opts["only"],
        }))

    asking = opts["step"]
    for pos in range(pos, len(selected)):
        step = steps[selected[pos]]
        print(f"\n==> [{step.idx}/{len(steps) - 1}] {step_label(step)}", flush=True)
        save_progress(pos)
        if asking:
            answer = ask_step()
            if answer == "quit":
                print(f"\nStopped before step {step.idx}. Continue with: "
                      f"{how_to_run(f'sol-pkg install {name} --resume', f'runner.py {name} --resume')}"
                      " (add --step to keep asking)")
                return 1
            if answer == "skip":
                skipped.append(step.idx)
                save_progress(pos + 1)
                print(f"   skipped step {step.idx}")
                continue
            if answer == "rest":
                asking = False
        save_progress(pos, running=True)
        if CONFIG_FILE_RE.fullmatch(step.body.strip()):
            install_config_file(step.body, files_dir, step.role, user, chroot)
            continue
        if components.INTERNAL_RE.fullmatch(step.body.strip()):
            comp_dir = component_step(step, data, src_dir, state_dir, user, opts["keep"])
            save_progress(pos + 1)
            continue
        log_path = log_dir / f"{step.idx:02d}-{step.role}.log"
        t0 = time.monotonic()
        status = run_shell_step(step.idx, step.role, step.body, user, state_dir, log_path,
                                values["build_jobs"] if settings.get().parallel_make else None, opts["show_output"],
                                step.tags, chroot)
        # time spent in steps only, so a pause before --resume isn't counted
        build_seconds += time.monotonic() - t0
        save_progress(pos)
        if step.role == "root":
            chown_tree(src_dir, user)
            chown_tree(state_dir, user)
            if comp_dir and comp_dir.exists():
                chown_tree(comp_dir, user)
        if status != 0 and "may-fail" in step.tags:
            how = "found matches" if "matches-fail" in step.tags and status == 1 else f"exit status {status}"
            print(f"\n!! step {step.idx} failed with {how} (may-fail, continuing)", file=sys.stderr)
            may_failed.append(step.idx)
        elif status != 0:
            print(f"\n!! step {step.idx} failed with exit status {status}", file=sys.stderr)
            print(f"   log:    {log_path}", file=sys.stderr)
            print(f"   source: {comp_dir or src_dir}", file=sys.stderr)
            if record:
                record.end(record.data["packages"][0], False, build_seconds)
                record.finish("failed")
            if not under_with_deps():  # --with-deps prints its own hint
                print(f"   fix the problem, then: "
                      f"{how_to_run(f'sol-pkg install {name} --resume', f'runner.py {name} --resume')}",
                      file=sys.stderr)
            return 1

    save_progress(len(selected))  # a --resume from here only redoes the bookkeeping below
    existing = set(installed_db.read_list(existing_path)) if existing_path.exists() else None
    existing_dirs = set(installed_db.read_list(existing_dirs_path)) if existing_dirs_path.exists() else None
    finish_install(name, data, windows, opts, may_failed, skipped, build_seconds, existing,
                   built_sbu(data, steps, selected, skipped, opts["only"]), existing_dirs)

    shutil.rmtree(state_dir)
    if not opts["keep"]:
        shutil.rmtree(src_dir)
    if record:
        record.end(record.data["packages"][0], True, build_seconds)
        record.finish("done")
    print(f"\n{full} installed in {format_duration(build_seconds)}. Logs: {log_dir}")
    for idx in skipped:
        print(f"warning: step {idx} was skipped (--step): {step_label(steps[idx])}")
    for idx in may_failed:
        print(f"warning: step {idx} failed but is marked may-fail; see {log_dir / f'{idx:02d}-{steps[idx].role}.log'}")
    for note in data.get("notes", []):
        print(f"note: {fill_placeholders(note, values)}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except RunnerError as e:
        sys.exit(f"error: {e}")
