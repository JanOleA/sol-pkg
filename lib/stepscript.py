"""A package's steps as a shell script (`sol-pkg steps PKG --script`), for running
by hand what the runner would run, in the style of hand-written LFS notes:

    PACKAGE=glibc-2.44
    time (
        set -eo pipefail
        cd "$LFS/sources"
        rm -rf -- "${PACKAGE:?PACKAGE is not set}"
        tar xvf glibc-2.44.tar.xz
        cd "$PACKAGE"
        ...the steps...
        echo "$PACKAGE OK"
    )
    if [ $? -eq 0 ]; then
        cd "$LFS/sources" &&
        rm -rf -- "${PACKAGE:?PACKAGE is not set}" && echo "sources removed"
    fi
    unset PACKAGE

The steps run in one subshell with `set -eo pipefail`, as each runner step does,
so the first failure stops the build and leaves the tree for a look; an `exit`
in a step ends only the subshell, so the script can be pasted into a shell.
Its `cd` and variables carry from step to step, as the runner carries them.
(Nothing after `time ( ... )` may be joined to it with &&: bash ignores
`set -e` inside a command whose status && or || tests.)

A package whose steps run in the chroot (LFS chapter 7) gets a script for
inside it (sol-pkg lfs chroot): as root, its sources in /sources, and it stops
when it isn't in a chroot.

Otherwise the script runs as one user, the build user or root, as the package's steps
need: a root step in a build user's script runs through `as_root` (sudo bash,
reading the step from a heredoc). Steps the runner would skip (options, tests,
if: tags) are left in as comments. This module only renders: the runner works
out the steps, the options and where the sources are.
"""
import re
from dataclasses import dataclass, field

# a heredoc's start (not a <<< here-string), for its end marker
HEREDOC_RE = re.compile(r"(?<!<)<<-?(?!<)\s*(['\"]?)(\w+)\1")
ROOT_EOF = "SOL_PKG_ROOT"
STEP_EOF = "SOL_PKG_STEP"
FILE_EOF = "SOL_PKG_EOF"

# root steps of a build user's script; dbus-run-session ([session-bus]) goes before bash
# (with the runner's ROOT_VARS: env, since sudo drops the caller's environment)
AS_ROOT = '''as_root() {
    if [ "$EUID" -eq 0 ]; then "$@" env TAR_OPTIONS=--no-same-owner bash -eo pipefail
    else sudo "$@" env TAR_OPTIONS=--no-same-owner bash -eo pipefail; fi
}'''


@dataclass
class ScriptStep:
    idx: int
    role: str                 # user or root
    tags: list[str]
    body: str                 # placeholders filled in
    skip: str | None = None   # why the runner would skip it, or None
    config_file: tuple[str, int, str] | None = None  # (destination, mode, contents) of a {config-file:...}


@dataclass
class ScriptPackage:
    full: str                 # glibc-2.44: the package and version, for messages
    db: str                   # the database, for the header
    user: str                 # who runs the script: the build user, or root
    sources: str              # the sources directory, as shell text ($LFS/sources)
    src_dir: str              # the source tree's name in it: PACKAGE
    unpack: list[str]         # the commands that unpack the sources in there (after the old tree is removed)
    steps: list[ScriptStep]
    keep: bool = False        # keep the source tree after a successful build
    header: list[str] = field(default_factory=list)  # comment lines: options, what decided them
    environment: str | None = None  # a profile to source first, as text (lfs_tools_db's profile.sh)
    jobs: int = 1             # build jobs ($JOBS, unless set when the script runs)
    parallel_make: bool = False  # MAKEFLAGS/TESTSUITEFLAGS=-j$JOBS for every step
    max_jobs: int | None = None  # the package's max_build_jobs (binutils-pass1: 1), also for a JOBS set by hand
    needs_lfs: bool = False   # stop unless LFS is set (lfs_dir)
    chroot: bool = False      # run inside the chroot (sol-pkg lfs chroot), as root


def _indent(text: str, by: str = "    ") -> str:
    """Indent each line, except those inside a heredoc (their text must stay as it is)."""
    out, end = [], None
    for line in text.split("\n"):
        if end is not None:
            out.append(line)
            if line.strip() == end:
                end = None
            continue
        out.append(by + line if line.strip() else line)
        m = None if line.lstrip().startswith("#") else HEREDOC_RE.search(line)
        if m:
            end = m.group(2)
    return "\n".join(out)


def _comment(text: str) -> str:
    return "\n".join("# " + line if line else "#" for line in text.split("\n"))


def _config_file(dest: str, mode: int, contents: str) -> str:
    parent = dest.rsplit("/", 1)[0] or "/"
    if FILE_EOF in contents:
        raise ValueError(f"{dest} contains {FILE_EOF}, the heredoc's end marker")
    body = contents if contents.endswith("\n") else contents + "\n"
    return (f"mkdir -p {parent}\ncat > {dest} << \"{FILE_EOF}\"\n{body}{FILE_EOF}\n"
            f"chmod {mode:o} {dest}")


def _step(step: ScriptStep, user: str) -> str:
    """The step as script text: its body, run as the right user, with its tags."""
    body = _config_file(*step.config_file) if step.config_file else step.body.strip("\n")
    as_root = step.role == "root" and user != "root"
    bus = "session-bus" in step.tags
    if as_root or bus:
        eof = ROOT_EOF if as_root else STEP_EOF
        if eof in body:
            raise ValueError(f"step {step.idx} contains {eof}, the heredoc's end marker")
        run = (("as_root dbus-run-session --" if bus else "as_root") if as_root
               else "dbus-run-session -- bash -eo pipefail")
        body = f"{run} << '{eof}'\n{body}\n{eof}"
    if "matches-fail" in step.tags:
        what = 'echo "!! step %d found matches%s"' % (step.idx, " (may-fail, continuing)" if "may-fail" in step.tags else "")
        body = f"if {{ {body}\n}}; then {what}{'' if 'may-fail' in step.tags else '; exit 1'}; fi"
    elif "may-fail" in step.tags:
        body = f'if ! {{ {body}\n}}; then echo "!! step {step.idx} failed (may-fail, continuing)"; fi'
    return body


def render(pkg: ScriptPackage) -> str:
    run = [s for s in pkg.steps if s.skip is None]
    lines = ["#!/bin/bash",
             f"# {pkg.full} from {pkg.db}: {len(run)} of {len(pkg.steps)} steps "
             "(sol-pkg steps --script)",
             f"# run as: {'root' if pkg.user == 'root' else pkg.user + ' (the build user)'}"
             + (", in the chroot (sol-pkg lfs chroot)" if pkg.chroot else "")]
    if pkg.user != "root" and any(s.role == "root" for s in run):
        lines.append("# its root steps run through as_root (sudo)")
    lines += [f"# {h}" for h in pkg.header]
    lines.append("")
    if pkg.user != "root" and any(s.role == "root" for s in run):
        lines += [AS_ROOT, ""]
    lines += [f"PACKAGE={pkg.src_dir}", "", "time ("]
    inner = ["set -eo pipefail",
             f"JOBS=${{JOBS:-{pkg.jobs}}}  # build jobs (sol-pkg's build_jobs where this was written): JOBS=N to change"]
    if pkg.max_jobs is not None:
        inner.append(f'[ "$JOBS" -le {pkg.max_jobs} ] || JOBS={pkg.max_jobs}  # the package\'s max_build_jobs')
    if pkg.user == "root":
        inner.append('[ "$EUID" -eq 0 ] || { echo "run this as root"; exit 1; }')
        inner.append("export TAR_OPTIONS=--no-same-owner  # tarballs unpacked as root are root's")
    else:
        inner.append(f'[ "$(id -un)" = {pkg.user} ] || {{ echo "run this as {pkg.user}"; exit 1; }}')
    if pkg.chroot:
        # / is the host's own root outside a chroot (/proc/1/root: init's)
        inner.append('[ ! / -ef /proc/1/root/. ] || { echo "run this in the chroot (sol-pkg lfs chroot)"; exit 1; }')
    if pkg.needs_lfs:
        inner.append(': "${LFS:?LFS is not set}"')
    if pkg.environment:
        inner += ["", "# the environment the runner gives each step (its profile)",
                  pkg.environment.strip("\n")]
    if pkg.parallel_make:
        inner.append('export MAKEFLAGS=-j$JOBS TESTSUITEFLAGS=-j$JOBS')
    inner += ["", f'cd "{pkg.sources}"', 'rm -rf -- "${PACKAGE:?PACKAGE is not set}"', *pkg.unpack,
              'cd "$PACKAGE"', ""]
    root_block: list[str] = []  # plain root steps in a row: one as_root for them

    def flush() -> None:
        if root_block:
            body = "\n".join(root_block)
            if ROOT_EOF in body:
                raise ValueError(f"a root step contains {ROOT_EOF}, the heredoc's end marker")
            inner.append(f"as_root << '{ROOT_EOF}'\n{body}\n{ROOT_EOF}")
            root_block.clear()

    for s in pkg.steps:
        tags = f"[{','.join(s.tags)}]" if s.tags else ""
        if s.skip is not None:
            flush()
            shown = (f"{{config-file:...}} -> {s.config_file[0]}" if s.config_file else s.body.strip("\n"))
            inner.append(_comment(f"step {s.idx} skipped ({s.skip}): {s.role}{tags}: {shown}"))
            continue
        if s.role == "root" and pkg.user != "root" and not s.tags:
            root_block += [f"# step {s.idx}: root", _config_file(*s.config_file) if s.config_file
                           else s.body.strip("\n")]
            continue
        flush()
        if s.tags or (s.role == "root" and pkg.user != "root"):
            inner.append(f"# step {s.idx}: {s.role}{tags}")
        inner.append(_step(s, pkg.user))
    flush()
    inner.append('echo "$PACKAGE OK"')
    lines += [_indent("\n".join(inner)), ")"]
    if pkg.keep:
        lines.append(f'[ $? -eq 0 ] && echo "sources kept in {pkg.sources}/$PACKAGE"')
    else:
        lines += ["if [ $? -eq 0 ]; then",
                  f'    cd "{pkg.sources}" &&',
                  '    rm -rf -- "${PACKAGE:?PACKAGE is not set}" && echo "sources removed"',
                  "fi"]
    lines.append("unset PACKAGE")
    return "\n".join(lines) + "\n"
