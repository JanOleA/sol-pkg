#!/usr/bin/env python3
"""Update an installed copy of sol-pkg (one install.sh made, without .git) to
the latest release. `sol-pkg sync` runs this when sol-pkg isn't a git checkout;
in a checkout it runs git pull --ff-only instead.

Usage:
    update.py [--check] [--yes]
    update.py --from FILE.tar.xz [--yes]

It asks GitHub for the latest release, and if that is newer than this copy
(lib/VERSION), downloads its tarball, checks it against the .sha256 published
with it, unpacks it and runs its install.sh with this copy's prefix (e.g. /usr
for /usr/lib/sol-pkg), with --with-dev if this copy has dev/. Run it as root.

    --check      only say whether a newer release is out
    --yes        don't ask before installing it
    --from FILE  install that release tarball instead (no network: e.g. in the
                 LFS chroot, whose Python has no ssl); checked against
                 FILE.sha256 when that is next to it

It doesn't run while an install does (the runner's lock).
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

import version as sol_version
from packages import compare_versions

REPO = "JanOleA/sol-pkg"
LATEST_URL = f"https://api.github.com/repos/{REPO}/releases/latest"
TARBALL_RE = re.compile(r"^sol-pkg-(\d+\.\d+\.\d+)\.tar\.xz$")


class UpdateError(Exception):
    pass


def fetch(url: str) -> bytes:
    try:
        import ssl  # noqa: F401  (the LFS chroot's Python has none)
    except ImportError:
        raise UpdateError("this Python has no ssl module (the LFS chroot?): download the release tarball "
                          "elsewhere and use --from FILE") from None
    req = urllib.request.Request(url, headers={"User-Agent": "sol-pkg", "Accept": "application/json, */*"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.read()
    except OSError as e:  # URLError, HTTPError, timeouts
        raise UpdateError(f"couldn't fetch {url}: {getattr(e, 'reason', e)}") from None


def pick_assets(release: dict) -> tuple[str, str, str | None]:
    """(version, tarball URL, its .sha256 URL or None) of a GitHub release."""
    assets = {a.get("name"): a.get("browser_download_url") for a in release.get("assets", [])}
    for name, url in assets.items():
        m = TARBALL_RE.match(name or "")
        if m:
            return m[1], url, assets.get(f"{name}.sha256")
    raise UpdateError(f"release {release.get('tag_name', '?')} has no sol-pkg-VERSION.tar.xz")


def this_version(root: Path) -> str:
    """The plain version of this copy (0.1.0), without the commit."""
    return sol_version.version(root).split()[0]


def install_prefix(root: Path) -> Path:
    """/usr for /usr/lib/sol-pkg: the PREFIX install.sh put this copy under."""
    if root.name != "sol-pkg" or root.parent.name != "lib":
        raise UpdateError(f"{root} isn't PREFIX/lib/sol-pkg, as install.sh makes it; update it by hand")
    return root.parent.parent


def check_sha256(path: Path, sha_text: str) -> None:
    want = sha_text.split()[0].lower() if sha_text.split() else ""
    have = hashlib.sha256(path.read_bytes()).hexdigest()
    if have != want:
        raise UpdateError(f"{path.name}: sha256 {have} doesn't match the published {want or '(empty)'}")


def install_tarball(tarball: Path, root: Path) -> None:
    """Unpack the release tarball and run its install.sh for this copy's prefix."""
    m = TARBALL_RE.match(tarball.name)
    if not m:
        raise UpdateError(f"{tarball.name} isn't named sol-pkg-VERSION.tar.xz")
    prefix = install_prefix(root)
    with tempfile.TemporaryDirectory(prefix="sol-pkg-update.") as tmp:
        subprocess.run(["tar", "-xf", str(tarball), "-C", tmp], check=True)
        src = Path(tmp) / f"sol-pkg-{m[1]}"
        if not (src / "install.sh").is_file():
            raise UpdateError(f"{tarball.name} has no sol-pkg-{m[1]}/install.sh")
        args = ["sh", str(src / "install.sh")] + (["--with-dev"] if (root / "dev").is_dir() else [])
        env = {k: v for k, v in os.environ.items() if k != "DESTDIR"}
        subprocess.run(args, check=True, env={**env, "PREFIX": str(prefix)})


def confirm(question: str, yes: bool) -> bool:
    if yes:
        return True
    if not sys.stdin.isatty():
        raise UpdateError("this asks before it installs; without a terminal, add --yes")
    try:
        return input(f"{question} [y/N] ").strip().lower() in ("y", "yes")
    except (EOFError, KeyboardInterrupt):
        print()
        return False


def take_lock():
    """The runner's lock, so an update doesn't replace the files of a running install."""
    import runner
    try:
        return runner.take_lock()
    except runner.RunnerError as e:
        raise UpdateError(str(e)) from None


def main(argv: list[str], root: Path = sol_version.ROOT) -> int:
    if argv[:1] in (["-h"], ["--help"]):
        print(__doc__.rstrip())
        return 0
    check, yes, local = False, False, None
    it = iter(argv)
    for a in it:
        if a == "--check":
            check = True
        elif a == "--yes":
            yes = True
        elif a == "--from":
            local = next(it, None)
            if not local:
                print("update: --from needs a file", file=sys.stderr)
                return 2
        else:
            print(f"update: unknown argument {a} (sol-pkg help sync)", file=sys.stderr)
            return 2
    if check and local:
        print("update: --check and --from don't go together", file=sys.stderr)
        return 2
    try:
        have = this_version(root)
        if local:
            tarball = Path(local).resolve()
            m = TARBALL_RE.match(tarball.name)
            if not tarball.is_file() or not m:
                raise UpdateError(f"{local}: not a sol-pkg-VERSION.tar.xz file")
            sha = tarball.with_name(tarball.name + ".sha256")
            if sha.is_file():
                check_sha256(tarball, sha.read_text())
            new = m[1]
        else:
            release = json.loads(fetch(LATEST_URL))
            new, url, sha_url = pick_assets(release)
            if compare_versions(new, have) <= 0:
                print(f"sol-pkg {have} is up to date (the latest release is {new}).")
                return 0
            if check:
                print(f"sol-pkg {new} is out; this is {have}. Update with: sol-pkg sync")
                return 0
        how = {-1: "downgrade", 0: "reinstall", 1: "update"}[compare_versions(new, have)]
        what = f"{how} sol-pkg {have} in {root} to {new}" if how != "reinstall" else f"reinstall sol-pkg {new} in {root}"
        if not os.access(root, os.W_OK):
            raise UpdateError(f"can't write to {root}: run it as root to {what}")
        install_prefix(root)  # before downloading: says so if this copy can't be updated
        if not confirm(f"{what[0].upper()}{what[1:]}?", yes):
            print("Nothing was changed.")
            return 1
        lock = take_lock()  # noqa: F841 (held until exit)
        with tempfile.TemporaryDirectory(prefix="sol-pkg-download.") as tmp:
            if not local:
                tarball = Path(tmp) / Path(url).name
                print(f"Downloading {url} ...")
                tarball.write_bytes(fetch(url))
                if sha_url:
                    check_sha256(tarball, fetch(sha_url).decode())
                else:
                    print(f"note: release {new} has no .sha256; the tarball isn't checked")
            install_tarball(tarball, root)
    except UpdateError as e:
        print(f"update: {e}", file=sys.stderr)
        return 1
    except subprocess.CalledProcessError as e:
        print(f"update: {' '.join(map(str, e.cmd))} failed (exit status {e.returncode})", file=sys.stderr)
        return 1
    out = subprocess.run([sys.executable, str(root / "lib" / "version.py")], capture_output=True, text=True)
    print(f"sol-pkg is now {out.stdout.strip() or new}.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
