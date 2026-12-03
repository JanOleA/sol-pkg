#!/usr/bin/env python3
"""sol-pkg's version: lib/VERSION, plus the git commit in a git checkout.

    0.1.0 (git c0e7c05)             a checkout at that commit
    0.1.0 (git c0e7c05, modified)   ... with uncommitted changes (needs git to tell)

A release tarball (dev/release.sh) has no .git: git archive writes the commit
into lib/VERSION.git instead (export-subst in .gitattributes; in the repo it
holds the placeholder $Format:%h$). install.sh writes the full version into the
installed copy's lib/VERSION, so a copy without either still says which commit
it came from. Install records and
run.json keep the version that built a package (sol-pkg info PKG shows it).

Usage:
    version.py                print it
"""
import functools
import subprocess
import sys
from pathlib import Path

LIB_DIR = Path(__file__).resolve().parent
ROOT = LIB_DIR.parent
VERSION_PATH = LIB_DIR / "VERSION"
PLACEHOLDER = "$Format:"  # VERSION.git before git archive fills it in


def _archive_commit(root: Path) -> str | None:
    """The commit git archive wrote into lib/VERSION.git, in a release tarball."""
    try:
        commit = (root / "lib" / "VERSION.git").read_text().strip()
    except OSError:
        return None
    return commit if commit and not commit.startswith(PLACEHOLDER) else None


def _git_commit(root: Path) -> str | None:
    """'c0e7c05' or 'c0e7c05, modified'; from .git itself where git isn't
    installed (the LFS chroot), without the modified check; in a release
    tarball, from lib/VERSION.git."""
    git_dir = root / ".git"
    if not git_dir.exists():
        return _archive_commit(root)
    try:
        out = subprocess.run(["git", "-C", str(root), "describe", "--always", "--dirty=, modified",
                              "--abbrev=7", "--exclude=*"], capture_output=True, text=True, timeout=10)
        if out.returncode == 0 and out.stdout.strip():
            return out.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    try:  # no git: HEAD -> ref -> commit
        head = (git_dir / "HEAD").read_text().strip()
        if not head.startswith("ref: "):
            return head[:7]
        ref = head[5:]
        if (git_dir / ref).is_file():
            return (git_dir / ref).read_text().strip()[:7]
        for line in (git_dir / "packed-refs").read_text().splitlines():
            if line.endswith(" " + ref):
                return line[:7]
    except OSError:
        pass
    return None


@functools.cache
def version(root: Path = ROOT) -> str:
    try:
        base = (root / "lib" / "VERSION").read_text().strip() or "unknown"
    except OSError:
        base = "unknown"
    if "(" in base:  # stamped by install.sh
        return base
    commit = _git_commit(root)
    return f"{base} (git {commit})" if commit else base


if __name__ == "__main__":
    if sys.argv[1:]:
        print(__doc__.rstrip())
        sys.exit(0 if sys.argv[1] in ("-h", "--help") else 2)
    print(version())
