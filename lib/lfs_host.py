#!/usr/bin/env python3
"""Set up the host for LFS chapters 5 to 7 (lfs_tools_db): the book's chapters 2
to 4, after you have partitioned, made the file system and mounted it at $LFS.

Usage:
    lfs_host.py check [--config FILE]     what prepare would do; changes nothing
    lfs_host.py prepare [--config FILE]   do it (as root)

    --config FILE  the host's settings (default: lfs-host.toml, looked up like
                   lfs.toml: next to sol-pkg.toml, then in /etc/sol-pkg/, then in
                   the sol-pkg directory); every key is optional:

        lfs_uid = 1001                  # the lfs user's uid and gid (4.3), fixed, so files
                                        # on $LFS keep their owner after a reboot
        host_packages = ["base-devel"]  # installed with pacman when version-check.sh fails
        cowspace = "8G"                 # Arch live ISO: the size of its writable overlay
        sources_from = "/mnt/usb/lfs"   # copy the sources from here (chapter 3)

prepare is safe to run again, e.g. after the live system rebooted: each task is
skipped when it's done. In order:

  1. $LFS (lfs_dir of lfs_tools_db): a mount point, not /, owned by root with
     mode 755 (2.7), not mounted nosuid/nodev/noexec, with room to spare
  2. the live ISO's overlay (/run/archiso/cowspace) remounted at `cowspace`
  3. /etc/bash.bashrc moved aside (4.4)
  4. the book's version-check.sh (2.2); if it finds errors, pacman installs
     host_packages and it runs again
  5. the lfs user and group with lfs_uid (4.3), and its .bash_profile and
     .bashrc (4.4: lfs_tools_db's profile.sh, with LFS set, and MAKEFLAGS)
  6. the layout of $LFS (4.2), owned by lfs (4.3) until chapter 7's changingowner
     has given it to root
  7. $LFS/sources, writable by all and sticky (3.1)
  8. the sources of lfs_tools_db and lfs_db: checked against their md5 sums,
     copied from sources_from when missing or wrong (3.1)
  9. lfs_tools_db's install records: an empty installed.json in its state_dir

Partitioning, mkfs, mounting, `passwd lfs` and the kernel stay yours.
"""
import os
import platform
import pwd
import grp
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

LIB = Path(__file__).resolve().parent
sys.path.insert(0, str(LIB))

import settings  # noqa: E402

TOOLS_DB = "lfs_tools_db"
SOURCE_DBS = ("lfs_tools_db", "lfs_db")  # whose sources go to $LFS/sources
HOST_KEYS = {"lfs_uid": int, "host_packages": list, "cowspace": str, "sources_from": str}
DEFAULTS = {"lfs_uid": 1001, "host_packages": ["base-devel"], "cowspace": None, "sources_from": None}
MIN_FREE_GB = 10  # the book (2.2) asks for at least 10 GB, 30 GB to be comfortable
COWSPACE = Path("/run/archiso/cowspace")
BASH_BASHRC = Path("/etc/bash.bashrc")
# 4.4: a login shell for lfs that starts clean
BASH_PROFILE = "exec env -i HOME=$HOME TERM=$TERM PS1='\\u:\\w\\$ ' /bin/bash\n"


class PrepareError(Exception):
    pass


def load_host_config(path: Path | None) -> tuple[dict, Path | None]:
    """lfs-host.toml, checked, with the defaults filled in; (config, its path or None)."""
    if path is None:
        s = settings.get()
        found = settings.config_path("lfs-host.toml", Path(s.path).parent if s.path else None)
        path = found if found.is_file() else None
    elif not path.is_file():
        raise PrepareError(f"{path} does not exist")
    data = {}
    if path is not None:
        try:
            with path.open("rb") as f:
                data = tomllib.load(f)
        except tomllib.TOMLDecodeError as e:
            raise PrepareError(f"{path}: {e}") from None
    errors = [f"{path}: unknown key '{k}' (known: {', '.join(HOST_KEYS)})" for k in data if k not in HOST_KEYS]
    errors += [f"{path}: '{k}' must be a {HOST_KEYS[k].__name__}" for k, v in data.items()
               if k in HOST_KEYS and (not isinstance(v, HOST_KEYS[k]) or isinstance(v, bool))]
    if isinstance(data.get("cowspace"), str) and not re.fullmatch(r"\d+[KMG]", data["cowspace"]):
        errors.append(f"{path}: cowspace must look like 8G (a number and K, M or G)")
    if errors:
        raise PrepareError("\n".join(errors))
    return {**DEFAULTS, **data}, path


def size_bytes(text: str) -> int:
    return int(text[:-1]) * 1024 ** " KMG".index(text[-1])


def mount_options(path: Path) -> set[str]:
    try:
        for line in Path("/proc/mounts").read_text().splitlines():
            parts = line.split()
            if len(parts) >= 4 and parts[1] == str(path):
                return set(parts[3].split(","))
    except OSError:
        pass
    return set()


class Host:
    """The tasks of prepare. dry: only say what would be done (check)."""

    def __init__(self, config: dict, s: settings.Settings, dry: bool):
        if s.lfs_dir is None:
            raise PrepareError(f"lfs_dir is not set for {s.db_label} (lfs_tools_db's settings.json sets it)")
        self.cfg, self.s, self.dry = config, s, dry
        self.lfs = s.lfs_dir
        self.problems: list[str] = []  # things check found that prepare would change
        self.cowspace, self.bash_bashrc = COWSPACE, BASH_BASHRC  # elsewhere in the tests

    # -- helpers, replaced in the tests
    def run(self, argv: list[str], **kw) -> subprocess.CompletedProcess:
        return subprocess.run(argv, **kw)

    def chown(self, path: Path, uid: int, gid: int) -> None:
        os.chown(path, uid, gid, follow_symlinks=False)

    def lfs_user(self) -> pwd.struct_passwd | None:
        try:
            return pwd.getpwnam("lfs")
        except KeyError:
            return None

    # -- reporting
    def ok(self, msg: str) -> None:
        print(f"  ok    {msg}")

    def todo(self, msg: str) -> bool:
        """A change: said, and in check mode only noted. True if it should be made now."""
        print(f"  {'would' if self.dry else 'do':5} {msg}")
        if self.dry:
            self.problems.append(msg)
        return not self.dry

    # -- the tasks
    def check_lfs(self) -> None:
        lfs = self.lfs
        if str(lfs) == "/" or not lfs.is_absolute():
            raise PrepareError(f"lfs_dir is {lfs}: it must be the LFS partition's mount point, not /")
        if not lfs.is_dir() or not os.path.ismount(lfs):
            raise PrepareError(f"{lfs} is not a mount point: partition, mkfs and mount it first (2.4 to 2.7)")
        st = lfs.stat()
        if (st.st_uid, st.st_gid, st.st_mode & 0o7777) != (0, 0, 0o755):
            if self.todo(f"chown root:root {lfs}; chmod 755 {lfs} (2.7; it is "
                         f"{st.st_uid}:{st.st_gid}, {st.st_mode & 0o7777:o})"):
                self.chown(lfs, 0, 0)
                lfs.chmod(0o755)
        else:
            self.ok(f"{lfs} is mounted, root's, mode 755")
        bad = mount_options(lfs) & {"nosuid", "nodev", "noexec"}
        if bad:
            raise PrepareError(f"{lfs} is mounted {','.join(sorted(bad))}: remount it without (2.7)")
        free = shutil.disk_usage(lfs).free / 1024 ** 3
        if free < MIN_FREE_GB:
            print(f"  warn  {lfs} has {free:.1f} GB free; the book asks for at least {MIN_FREE_GB} GB")
        else:
            self.ok(f"{free:.0f} GB free on {lfs}")

    def check_cowspace(self) -> None:
        want = self.cfg["cowspace"]
        if not os.path.ismount(self.cowspace):
            self.ok("not the Arch live ISO")
            return
        if not want:
            self.ok(f"{self.cowspace} as it is (cowspace isn't set)")
            return
        st = os.statvfs(self.cowspace)
        have = st.f_blocks * st.f_frsize
        if have >= size_bytes(want) * 0.99:
            self.ok(f"{self.cowspace} is {have / 1024 ** 3:.1f} GB")
        elif self.todo(f"mount -o remount,size={want} {self.cowspace} (it is {have / 1024 ** 3:.1f} GB)"):
            self.run(["mount", "-o", f"remount,size={want}", str(self.cowspace)], check=True)

    def check_bash_bashrc(self) -> None:
        if not self.bash_bashrc.exists():
            self.ok(f"no {self.bash_bashrc}")
        elif self.todo(f"mv {self.bash_bashrc} {self.bash_bashrc}.NOUSE (4.4)"):
            self.bash_bashrc.rename(self.bash_bashrc.with_name(self.bash_bashrc.name + ".NOUSE"))

    def version_check(self) -> list[str]:
        script = self.s.db_root / "version-check.sh"
        if not script.is_file():
            raise PrepareError(f"no {script}")
        out = self.run(["bash", str(script)], capture_output=True, text=True)
        return [line for line in (out.stdout + out.stderr).splitlines() if re.match(r"(ERROR|FATAL)\b", line)]

    def check_host_tools(self) -> None:
        errors = self.version_check()
        if not errors:
            self.ok("version-check.sh: the host has what the book asks for (2.2)")
            return
        for e in errors:
            print(f"        {e}")
        cmd = ["pacman", "-S", "--needed", "--noconfirm", *self.cfg["host_packages"]]
        if not shutil.which("pacman"):
            raise PrepareError("version-check.sh found errors, and there is no pacman to install "
                               "host_packages with: install what it lists yourself")
        if self.todo(" ".join(cmd)):
            if self.run(cmd).returncode != 0:
                raise PrepareError("pacman failed (is the network up? iwctl on the live ISO)")
            errors = self.version_check()
            if errors:
                raise PrepareError("version-check.sh still finds errors after pacman:\n  " + "\n  ".join(errors)
                                   + "\nadd the packages they need to host_packages in lfs-host.toml")
            self.ok("version-check.sh: no errors now")

    def check_user(self) -> None:
        uid = self.cfg["lfs_uid"]
        user = self.lfs_user()
        if user is None:
            if self.todo(f"groupadd -g {uid} lfs; useradd -s /bin/bash -g lfs -u {uid} -m -k /dev/null lfs (4.3)"):
                try:
                    grp.getgrnam("lfs")
                except KeyError:
                    self.run(["groupadd", "-g", str(uid), "lfs"], check=True)
                self.run(["useradd", "-s", "/bin/bash", "-g", "lfs", "-u", str(uid), "-m", "-k", "/dev/null", "lfs"],
                         check=True)
                user = self.lfs_user()
            if user is None:
                return
        elif user.pw_uid != uid:
            print(f"  warn  the lfs user has uid {user.pw_uid}, not lfs_uid {uid}; its uid is used")
        else:
            self.ok(f"the lfs user (uid {uid})")
        home = Path(user.pw_dir)
        bashrc = (f"# written by sol-pkg lfs prepare: LFS 4.4, from {TOOLS_DB}'s profile.sh\n"
                  f"LFS={self.lfs}\n" + self.profile_text() + "export MAKEFLAGS=-j$(nproc)\n")
        for name, text in ((".bash_profile", BASH_PROFILE), (".bashrc", bashrc)):
            path = home / name
            if path.is_file() and path.read_text() == text:
                self.ok(f"{path}")
            elif self.todo(f"write {path} (4.4)"):
                path.write_text(text)
                self.chown(path, user.pw_uid, user.pw_gid)

    def profile_text(self) -> str:
        text = self.s.profile.read_text() if self.s.profile.is_file() else ""
        return text if text.endswith("\n") or not text else text + "\n"

    def changed_owner(self) -> bool:
        """Chapter 7's changingowner is done: $LFS is root's from then on."""
        try:
            import installed_db
            return "changingowner" in installed_db.load_db().get("installed_packages", {})
        except (OSError, ValueError, SystemExit):
            return False

    def check_layout(self) -> None:
        lfs = self.lfs
        dirs = ["etc", "var", "usr", "usr/bin", "usr/lib", "usr/sbin", "tools"]
        if platform.machine() == "x86_64":
            dirs.append("lib64")
        missing = [d for d in dirs if not (lfs / d).is_dir()]
        links = [n for n in ("bin", "lib", "sbin") if not (lfs / n).is_symlink()]
        for n in links:
            if (lfs / n).exists():
                raise PrepareError(f"{lfs / n} is there, but not as the link to usr/{n} (4.2)")
        if missing or links:
            if self.todo(f"mkdir {' '.join(missing)}; ln -s usr/X for {' '.join(links) or 'none'} in {lfs} (4.2)"):
                for d in missing:
                    (lfs / d).mkdir(parents=True, exist_ok=True)
                for n in links:
                    (lfs / n).symlink_to(f"usr/{n}")
        else:
            self.ok(f"the layout of {lfs} (4.2)")
        if self.changed_owner():
            self.ok("changingowner (chapter 7) gave $LFS to root: its owner stays")
            return
        user = self.lfs_user()
        uid = user.pw_uid if user else self.cfg["lfs_uid"]
        wrong = []
        for p in (lfs / d for d in dirs):  # 4.3: usr, usr/*, var, etc, tools, lib64
            if p.relative_to(lfs).as_posix() in missing:
                wrong.append(p)  # made just now (root's), or would be
            elif p.is_dir():
                st = p.stat()
                if st.st_uid not in (0, uid):
                    raise PrepareError(f"{p} belongs to uid {st.st_uid}, not lfs (uid {uid}): if that was the "
                                       f"lfs user before a reboot, set lfs_uid = {st.st_uid} in lfs-host.toml")
                if st.st_uid != uid:
                    wrong.append(p)
        if wrong:
            if self.todo(f"chown lfs {' '.join(str(p.relative_to(lfs)) for p in wrong)} (4.3)"):
                gid = user.pw_gid if user else uid
                for p in wrong:
                    self.chown(p, uid, gid)
        else:
            self.ok(f"{lfs}/{{usr,var,etc,tools,...}} are lfs's (4.3)")

    def check_sources_dir(self) -> None:
        src = self.s.sources_dir
        if src.is_dir() and src.stat().st_mode & 0o1777 == 0o1777:
            self.ok(f"{src}, writable by all and sticky (3.1)")
        elif self.todo(f"mkdir -p {src}; chmod a+wt {src} (3.1)"):
            src.mkdir(parents=True, exist_ok=True)
            src.chmod(src.stat().st_mode | 0o1777)

    def wanted_sources(self) -> dict[str, tuple[dict, bool]]:
        """file name -> (checksums, needed: not only for an option) of the sources
        of lfs_tools_db and lfs_db."""
        from packages import build_index, download_filename, expand_version, load_json
        out: dict[str, tuple[dict, bool]] = {}
        for db in SOURCE_DBS:
            root = settings.db_path(db, self.s.db_dir)
            index, _ = build_index(root)
            for rel in index.values():
                data = expand_version(load_json(root / rel))
                for item in data.get("download", []):
                    name = download_filename(item["urls"][0])
                    needed = not item.get("option")
                    old = out.get(name)
                    out[name] = (item["sums"], needed or (old[1] if old else False))
        return out

    def check_sources(self) -> None:
        from runner import ChecksumError, verify_checksum
        dest_dir = self.s.sources_dir
        origin = Path(self.cfg["sources_from"]) if self.cfg["sources_from"] else None
        if origin is not None and not origin.is_dir():
            raise PrepareError(f"sources_from: {origin} is not a directory (mount the media first)")
        wanted = self.wanted_sources()
        good, to_copy, missing, bad = 0, [], [], []
        print(f"        checking {len(wanted)} sources in {dest_dir} ...", flush=True)
        for name, (sums, needed) in sorted(wanted.items()):
            dest = dest_dir / name
            if dest.is_file():
                try:
                    verify_checksum(dest, sums)
                    good += 1
                    continue
                except ChecksumError:
                    pass
            src = origin / name if origin else None
            if src is not None and src.is_file():
                try:
                    verify_checksum(src, sums)
                except ChecksumError:
                    bad.append(f"{src} (its checksum doesn't match)")
                    continue
                to_copy.append(name)
            elif dest.exists():
                bad.append(f"{dest} (its checksum doesn't match)")
            elif needed:
                missing.append(name)
        self.ok(f"{good} of {len(wanted)} sources there with the right checksums")
        if to_copy and self.todo(f"copy {len(to_copy)} sources from {origin}: {', '.join(to_copy[:5])}"
                                 + (", ..." if len(to_copy) > 5 else "")):
            for name in to_copy:
                shutil.copyfile(origin / name, dest_dir / name)
                self.chown(dest_dir / name, 0, 0)  # 3.1: chown root:root $LFS/sources/*
        if bad:
            raise PrepareError("wrong files:\n  " + "\n  ".join(bad) + "\ndelete them, or put the right ones there")
        if missing:
            msg = (f"{len(missing)} sources are missing" + (f" (not in {origin} either)" if origin else "")
                   + ": " + ", ".join(missing[:8]) + (", ..." if len(missing) > 8 else "")
                   + f"\n  with network: sol-pkg --db lfs_tools_db download PKG (and --db lfs_db)")
            if self.dry:
                print(f"  warn  {msg}")
                self.problems.append(msg)
            else:
                raise PrepareError(msg)

    def check_records(self) -> None:
        path = self.s.installed_path
        if path.is_file():
            self.ok(f"{path}")
        elif self.todo(f"create an empty {path}"):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('{"installed_groups": [], "installed_packages": {}}\n')

    def tasks(self):
        return [("$LFS (2.4 to 2.7)", self.check_lfs), ("live ISO overlay", self.check_cowspace),
                ("/etc/bash.bashrc (4.4)", self.check_bash_bashrc), ("host tools (2.2)", self.check_host_tools),
                ("lfs user (4.3, 4.4)", self.check_user), ("layout (4.2, 4.3)", self.check_layout),
                ("sources directory (3.1)", self.check_sources_dir), ("sources (3)", self.check_sources),
                ("install records", self.check_records)]

    def prepare(self) -> int:
        for title, task in self.tasks():
            print(title)
            task()
        if self.dry:
            if self.problems:
                print(f"\n{len(self.problems)} things to do; 'sol-pkg lfs prepare' (as root) does them")
                return 1
            print("\nThe host is ready.")
            return 0
        print(f"\nThe host is ready. Next, chapters 5 and 6, as the lfs user (su - lfs) or as scripts:\n"
              f"  sol-pkg --db {TOOLS_DB} steps gcc-pass2 --with-deps --script-dir $LFS/scripts")
        return 0


def main(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help") or argv[0] not in ("check", "prepare"):
        print(__doc__)
        return 0 if argv and argv[0] in ("-h", "--help") else 2
    action, config = argv[0], None
    it = iter(argv[1:])
    for a in it:
        if a == "--config":
            config = Path(next(it, None) or sys.exit("--config needs a file"))
        else:
            sys.exit(f"unknown argument {a}")
    if not os.environ.get("SOL_PKG_DB"):
        os.environ["SOL_PKG_DB"] = TOOLS_DB  # its lfs_dir, sources and records
    try:
        cfg, path = load_host_config(config)
        if action == "prepare" and os.geteuid() != 0:
            raise PrepareError("prepare runs as root ('sol-pkg lfs check' doesn't need to)")
        print(f"settings: {path or 'lfs-host.toml not found: the defaults'}; LFS={settings.get().lfs_dir}\n")
        return Host(cfg, settings.get(), dry=action == "check").prepare()
    except PrepareError as e:
        sys.stdout.flush()
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
