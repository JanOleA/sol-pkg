#!/usr/bin/env python3
"""Set up the host for LFS chapters 5 to 7 (lfs_tools_db): the book's chapters 2
to 4, after you have partitioned, made the file system and mounted it at $LFS.

Usage:
    lfs_host.py start [--dry-run]         on the Arch live system: asks for the partitions
                                          and the settings, sets all this up and runs
                                          prepare (lfs_start.py)
    lfs_host.py check [--config FILE]     what prepare would do; changes nothing
    lfs_host.py prepare [--config FILE]   do it (as root)
    lfs_host.py mount                     mount the virtual file systems in $LFS (7.3)
    lfs_host.py chroot [COMMAND...]       enter the chroot (7.4), mounting them first;
                                          with COMMAND, run that instead of a login shell
    lfs_host.py umount                    unmount them again (7.15.2)
    lfs_host.py backup [FILE] [--force] [--config FILE]
                                          unmount them and pack $LFS into FILE (7.15.2;
                                          default: backup_dir/lfs-temp-tools-VERSION-systemd.tar.xz)

    --config FILE  the host's settings (default: lfs-host.toml, looked up like
                   lfs.toml: next to sol-pkg.toml, then in /etc/sol-pkg/, then in
                   the sol-pkg directory); every key is optional:

        lfs_uid = 1001                  # the lfs user's uid and gid (4.3), fixed, so files
                                        # on $LFS keep their owner after a reboot
        host_packages = ["base-devel"]  # installed with pacman when version-check.sh fails
        cowspace = "8G"                 # Arch live ISO: the size of its writable overlay
        sources_from = "/mnt/usb/lfs"   # copy the sources from here (chapter 3), not download them
        backup_dir = "/mnt/usb/backup"  # where backup writes (outside $LFS)
        firstboot = "firstboot.txt"     # a package list (@FILE) to install after chapter 8, before
                                        # there is network; relative: next to lfs-host.toml
        blfs_sources_from = "/mnt/usb/blfs_sources"  # copy its plan's sources from here, not download them

prepare is safe to run again, e.g. after the live system rebooted: each task is
skipped when it's done. In order:

  1. $LFS (lfs_dir of lfs_tools_db): a mount point, not /, owned by root with
     mode 755 (2.7), not mounted nosuid/nodev/noexec, with room to spare
  2. the live ISO's overlay (/run/archiso/cowspace) remounted at `cowspace`
  3. /etc/bash.bashrc moved aside (4.4)
  4. the book's version-check.sh (2.2); if it finds errors, pacman fetches its
     package databases, updates archlinux-keyring, installs host_packages, and
     it runs again
  5. the lfs user and group with lfs_uid (4.3), and its .bash_profile and
     .bashrc (4.4: lfs_tools_db's profile.sh, with LFS set, and MAKEFLAGS)
  6. the layout of $LFS (4.2), owned by lfs (4.3) until chapter 7's changingowner
     has given it to root
  7. $LFS/sources, writable by all and sticky (3.1)
  8. the sources of lfs_tools_db and lfs_db: checked against their md5 sums,
     copied from sources_from when missing or wrong, or else downloaded (3.1)
  9. lfs_tools_db's install records: an empty installed.json in its state_dir
 10. the sources the firstboot list's packages and their dependencies will need in
     the chroot after chapter 8 (planned with the finished system's settings and records),
     in its sources_dir inside $LFS: copied from blfs_sources_from, or else
     downloaded; one that can't be had is only a warning

Partitioning, mkfs, mounting, `passwd lfs` and the kernel stay yours.

mount, chroot, umount and backup run as root, after chapter 7's changingowner
(chroot and backup: $LFS must be root's by then). The virtual file systems stay
mounted when the chroot shell exits, for another terminal or the next chroot;
umount (or backup) takes them down. Restoring a backup is left to you (7.15.3:
it starts by deleting everything in $LFS).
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
HOST_KEYS = {"lfs_uid": int, "host_packages": list, "cowspace": str, "sources_from": str, "backup_dir": str,
             "firstboot": str, "blfs_sources_from": str}
DEFAULTS = {"lfs_uid": 1001, "host_packages": ["base-devel"], "cowspace": None, "sources_from": None,
            "backup_dir": None, "firstboot": None, "blfs_sources_from": None}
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
    if isinstance(data.get("firstboot"), str) and path is not None:
        data["firstboot"] = str(path.parent / data["firstboot"])  # a relative one is next to lfs-host.toml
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

    def owner(self, path: Path) -> int:
        return path.stat().st_uid

    def fetch(self, item: dict, dest_dir: Path) -> bool:
        """Download item into dest_dir (its checksum checked); False if no mirror had it."""
        from runner import RunnerError, download
        try:
            download(item, False, dest_dir=dest_dir)
            return True
        except RunnerError as e:
            print(f"  warn  {e}")
            return False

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

    def pacman_commands(self) -> list[list[str]]:
        """What installs host_packages. The live ISO has no package databases until
        -y fetches them; and an older ISO's keyring lacks the keys newer packages are
        signed with, so archlinux-keyring comes first, where it is installed."""
        sync = ["pacman", "-Sy", "--needed", "--noconfirm"]
        keyring = self.run(["pacman", "-Q", "archlinux-keyring"], capture_output=True).returncode == 0
        if keyring:
            return [sync + ["archlinux-keyring"], ["pacman", "-S", "--needed", "--noconfirm",
                                                   *self.cfg["host_packages"]]]
        return [sync + self.cfg["host_packages"]]

    def check_host_tools(self) -> None:
        errors = self.version_check()
        if not errors:
            self.ok("version-check.sh: the host has what the book asks for (2.2)")
            return
        for e in errors:
            print(f"        {e}")
        if not shutil.which("pacman"):
            raise PrepareError("version-check.sh found errors, and there is no pacman to install "
                               "host_packages with: install what it lists yourself")
        cmds = self.pacman_commands()
        if self.todo(" && ".join(" ".join(c) for c in cmds)):
            if any(self.run(c).returncode != 0 for c in cmds):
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
        """Chapter 7's changingowner is done: $LFS is root's from then on. The runner
        records it; done by hand (or by its script), chapter 6's bash, which the lfs
        user installed, is root's now."""
        if recorded("changingowner"):
            return True
        bash = self.lfs / "usr/bin/bash"
        return bash.is_file() and self.owner(bash) == 0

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
        """file name -> (its download item, needed: not only for an option) of the
        sources of lfs_tools_db and lfs_db."""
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
                    out[name] = (item, needed or (old[1] if old else False))
        return out

    def check_sources(self) -> None:
        self.copy_sources(self.wanted_sources(), self.s.sources_dir, "sources_from", missing_is_error=True)

    def copy_sources(self, wanted: dict[str, tuple[dict, bool]], dest_dir: Path, origin_key: str,
                     missing_is_error: bool) -> None:
        """The wanted files (name -> (download item, needed)) in dest_dir with the right
        checksums: copied from the directory origin_key names, or else downloaded
        (3.1's wget, with the md5 sums checked), when they aren't."""
        from runner import ChecksumError, verify_checksum
        origin = Path(self.cfg[origin_key]) if self.cfg[origin_key] else None
        if origin is not None and not origin.is_dir():
            raise PrepareError(f"{origin_key}: {origin} is not a directory (mount the media first)")
        good, to_copy, to_fetch, bad = 0, [], [], []
        print(f"        checking {len(wanted)} sources in {dest_dir} ...", flush=True)
        for name, (item, needed) in sorted(wanted.items()):
            sums = item["sums"]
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
            elif needed or dest.exists():  # missing, or a broken download: fetch it (again)
                to_fetch.append(name)
        self.ok(f"{good} of {len(wanted)} sources there with the right checksums")
        if to_copy and self.todo(f"copy {len(to_copy)} sources from {origin}: {', '.join(to_copy[:5])}"
                                 + (", ..." if len(to_copy) > 5 else "")):
            for name in to_copy:
                shutil.copyfile(origin / name, dest_dir / name)
                self.chown(dest_dir / name, 0, 0)  # 3.1: chown root:root $LFS/sources/*
        if bad:
            raise PrepareError("wrong files:\n  " + "\n  ".join(bad) + "\ndelete them, or put the right ones there")
        missing = []
        if to_fetch and self.todo(f"download {len(to_fetch)} sources" + (f" (not in {origin})" if origin else "")
                                  + f": {', '.join(to_fetch[:5])}" + (", ..." if len(to_fetch) > 5 else "")):
            missing = [n for n in to_fetch if not self.fetch(wanted[n][0], dest_dir)]
        if missing:
            msg = (f"{len(missing)} sources could not be downloaded: " + ", ".join(missing[:8])
                   + (", ..." if len(missing) > 8 else "")
                   + f"\n  is the network up? Or put them in {dest_dir} or {origin_key}")
            if not missing_is_error:
                print(f"  warn  {msg}")
                self.problems.append(msg)
            else:
                raise PrepareError(msg)

    def check_firstboot(self) -> None:
        """The sources of the firstboot list's plan, in the finished system's sources
        directory inside $LFS: for after chapter 8, before there is network."""
        if not self.cfg["firstboot"]:
            self.ok("no firstboot list (lfs-host.toml): no BLFS sources for after chapter 8")
            return
        from packages import read_list
        listed = Path(self.cfg["firstboot"])
        if not listed.is_file():
            raise PrepareError(f"firstboot: {listed} does not exist")
        db, wanted, dest_dir, order = firstboot_sources(read_list(listed), self.lfs)
        self.ok(f"{listed.name}: {len(order)} packages of {db} to install after chapter 8: {', '.join(order)}")
        if not dest_dir.is_dir() and self.todo(f"mkdir -p {dest_dir}"):
            dest_dir.mkdir(parents=True)
        self.copy_sources(wanted, dest_dir, "blfs_sources_from", missing_is_error=False)
        inside = in_lfs(listed, self.lfs)
        print(f"        after chapter 8, in the chroot: sol-pkg install @{inside or listed.name} --with-deps")

    def check_records(self) -> None:
        path = self.s.installed_path
        if path.is_file():
            self.ok(f"{path}")
        elif self.todo(f"create an empty {path}"):
            import installed_db
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(installed_db.EMPTY_TEXT)

    def tasks(self):
        return [("$LFS (2.4 to 2.7)", self.check_lfs), ("live ISO overlay", self.check_cowspace),
                ("/etc/bash.bashrc (4.4)", self.check_bash_bashrc), ("host tools (2.2)", self.check_host_tools),
                ("lfs user (4.3, 4.4)", self.check_user), ("layout (4.2, 4.3)", self.check_layout),
                ("sources directory (3.1)", self.check_sources_dir), ("sources (3)", self.check_sources),
                ("install records", self.check_records), ("sources for the first boot", self.check_firstboot)]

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
        print(f"\nThe host is ready. Next, chapters 5 to 7 (as root: chapters 5 and 6 run as lfs, 7 in the chroot):\n"
              f"  sol-pkg --db {TOOLS_DB} install cleanup --with-deps\n"
              f"or as scripts to run by hand:\n"
              f"  sol-pkg --db {TOOLS_DB} steps cleanup --with-deps --script-dir $LFS/scripts")
        return 0


# ---------------------------------------------------------------- the chroot (7.3, 7.4, 7.15.2)

# 7.3: what is mounted where in $LFS, in this order (dev/shm after them: see mount())
KERNFS = (("dev", ["--bind", "/dev"]), ("dev/pts", ["-t", "devpts", "devpts", "-o", "gid=5,mode=0620"]),
          ("proc", ["-t", "proc", "proc"]), ("sys", ["-t", "sysfs", "sysfs"]), ("run", ["-t", "tmpfs", "tmpfs"]))


class Chroot:
    """mount, umount, chroot and backup, for $LFS."""

    def __init__(self, lfs: Path, config: dict | None = None):
        self.lfs, self.cfg = lfs, config or dict(DEFAULTS)

    # replaced in the tests
    def run(self, argv: list[str], **kw) -> subprocess.CompletedProcess:
        print("  " + " ".join(argv), flush=True)
        return subprocess.run(argv, **kw)

    def ismount(self, path: Path) -> bool:
        return os.path.ismount(path)

    def exec(self, argv: list[str], env: dict) -> None:
        os.execvpe(argv[0], argv, env)

    def owner(self, path: Path) -> int:
        return path.stat().st_uid

    def check_lfs(self, root_owned: bool = True) -> None:
        if str(self.lfs) == "/" or not self.ismount(self.lfs):
            raise PrepareError(f"{self.lfs} is not mounted (2.7)")
        if root_owned and self.owner(self.lfs / "usr") != 0:
            raise PrepareError(f"{self.lfs}/usr is still lfs's: chapter 7's changingowner (7.2) comes first "
                               "(sol-pkg --db lfs_tools_db install changingowner, or its script)")

    def mounted(self) -> list[Path]:
        """What is mounted in $LFS of the virtual file systems, in the order to unmount it."""
        targets = [self.lfs / "dev/shm"] + [self.lfs / t for t, _ in reversed(KERNFS)]
        return [t for t in targets if self.ismount(t)]

    def mount(self) -> None:
        """7.3, leaving out what is mounted already."""
        self.check_lfs()
        for d in ("dev", "proc", "sys", "run"):
            (self.lfs / d).mkdir(exist_ok=True)
        for target, args in KERNFS:
            path = self.lfs / target
            if not self.ismount(path):
                self.run(["mount", "-v", *args, str(path)], check=True)
        shm = self.lfs / "dev/shm"
        if shm.is_symlink():
            # the host's /dev/shm is a link (to /run/shm): the directory it points to, in $LFS
            inside = self.lfs / os.path.realpath("/dev/shm").lstrip("/")
            if not inside.is_dir():
                self.run(["install", "-v", "-d", "-m", "1777", str(inside)], check=True)
        elif not self.ismount(shm):
            self.run(["mount", "-vt", "tmpfs", "-o", "nosuid,nodev", "tmpfs", str(shm)], check=True)

    def umount(self) -> None:
        for path in self.mounted():
            if self.run(["umount", str(path)]).returncode != 0:
                raise PrepareError(f"{path} is busy: is a shell still in the chroot (or in {self.lfs})?")

    def chroot_argv(self, command: list[str]) -> tuple[list[str], dict]:
        """7.4: chroot with a clean environment; a login shell, or the command."""
        jobs = str(os.cpu_count() or 1)
        env = {"HOME": "/root", "TERM": os.environ.get("TERM", "linux"), "PS1": "(lfs chroot) \\u:\\w\\$ ",
               "PATH": "/usr/bin:/usr/sbin", "MAKEFLAGS": f"-j{jobs}", "TESTSUITEFLAGS": f"-j{jobs}"}
        return (["chroot", str(self.lfs), "/usr/bin/env", "-i", *(f"{k}={v}" for k, v in env.items()),
                 *(command or ["/bin/bash", "--login"])], {"PATH": os.environ.get("PATH", "/usr/bin:/usr/sbin")})

    def chroot(self, command: list[str]) -> None:
        if not (self.lfs / "usr/bin/bash").exists() and not command:
            raise PrepareError(f"no {self.lfs}/usr/bin/bash: chapter 6 (bash) comes first")
        self.mount()
        argv, env = self.chroot_argv(command)
        self.exec(argv, env)

    def backup_path(self, file: Path | None, version: str) -> Path:
        if file is None:
            if not self.cfg.get("backup_dir"):
                raise PrepareError("where to? give a FILE, or set backup_dir in lfs-host.toml")
            file = Path(self.cfg["backup_dir"]) / f"lfs-temp-tools-{version}-systemd.tar.xz"
        file = file.absolute()
        real = Path(os.path.realpath(file.parent))
        if real == Path(os.path.realpath(self.lfs)) or Path(os.path.realpath(self.lfs)) in real.parents:
            raise PrepareError(f"{file} is inside {self.lfs}: the backup goes outside it (7.15.2)")
        if not real.is_dir():
            raise PrepareError(f"{file.parent} is not a directory (mount the media first)")
        return file

    def backup(self, file: Path | None, version: str, force: bool, cleaned: bool) -> Path:
        self.check_lfs()
        file = self.backup_path(file, version)
        if file.exists() and not force:
            raise PrepareError(f"{file} exists; --force replaces it")
        if not cleaned:
            print("warning: cleanup (7.15.1) isn't recorded as done; the backup is meant for after it")
        free = shutil.disk_usage(file.parent).free / 1024 ** 3
        if free < 1:
            raise PrepareError(f"{file.parent} has {free:.1f} GB free; the book asks for at least 1 GB")
        self.umount()
        part = file.with_name(file.name + ".part")
        print(f"Packing {self.lfs} into {file} (the sources too, as the book does; xz on every core) ...",
              flush=True)
        status = self.run(["tar", "-cJpf", str(part), "-C", str(self.lfs), "."],
                          env={**os.environ, "XZ_OPT": "-T0"}).returncode
        if status != 0:
            part.unlink(missing_ok=True)
            raise PrepareError(f"tar failed (exit status {status})")
        part.replace(file)
        print(f"Backed up to {file}. To go on with chapter 8: sol-pkg lfs chroot")
        return file


def in_lfs(path: Path, lfs: Path) -> Path | None:
    """path as the chroot sees it, or None if it's outside $LFS."""
    try:
        return Path("/") / path.absolute().relative_to(lfs)
    except ValueError:
        return None


def firstboot_sources(names: list[str], lfs: Path) -> tuple[str, dict[str, tuple[dict, bool]], Path, list[str]]:
    """What `sol-pkg install NAMES --with-deps` in the chroot after chapter 8 would
    build and need, planned with the finished system's settings (its default
    database, system.toml) and records in $LFS: (database, file name -> (checksums,
    True), the sources directory as the host sees it, the plan's order)."""
    import deps
    import options as package_options
    import system_config
    from packages import download_filename, load_index, load_json
    # the settings file, and nothing else of this shell's: its default database, and
    # no SOL_PKG_STATE or SOL_PKG_CONFIG meant for the host
    env = {k: v for k, v in os.environ.items() if k == "SOL_PKG_SETTINGS"}
    try:
        system = settings.load(env)
    except settings.SettingsError as e:
        raise PrepareError(str(e)) from None
    with settings.use(system):
        import runner
        unknown = [n for n in names if n not in load_index()]
        if unknown:
            raise PrepareError(f"firstboot: not in {system.db_label}: {', '.join(unknown)}")
        records = lfs / str(system.installed_path).lstrip("/")
        installed = load_json(records)["installed_packages"] if records.is_file() else {}
        try:
            cfg = system_config.load()
        except system_config.ConfigError as e:
            raise PrepareError(str(e)) from None
        plan = deps.resolve(names, installed, config=cfg)
        if not plan.ok:
            raise PrepareError(f"firstboot: no plan for {', '.join(names)} (sol-pkg deps {' '.join(names)} "
                               "shows why)")
        will_have = set(installed) | set(plan.order)
        wanted: dict[str, tuple[dict, bool]] = {}
        for n in plan.order:
            data, _ = runner.load_package(n)
            values = package_options.decide(data, n, will_have, cfg,
                                            {o: True for o in plan.required_options.get(n, {})})
            for item in runner.needed_downloads(data, values):
                wanted[download_filename(item["urls"][0])] = (item, True)
        return system.db_label, wanted, lfs / str(system.sources_dir).lstrip("/"), plan.order


def tools_version(s: settings.Settings) -> str:
    """The book's version (13.1), as lfs_tools_db's setup packages carry it."""
    from packages import build_index, load_json
    index, _ = build_index(s.db_root)
    if "cleanup" not in index:
        raise PrepareError(f"no cleanup package in {s.db_root}, for the book's version")
    return load_json(s.db_root / index["cleanup"])["meta"]["version"]


def recorded(name: str) -> bool:
    """name is in the install records (lfs_tools_db's)."""
    try:
        import installed_db
        return name in installed_db.load_db().get("installed_packages", {})
    except (OSError, ValueError, SystemExit):
        return False


ACTIONS = ("check", "prepare", "mount", "umount", "chroot", "backup")


def main(argv: list[str]) -> int:
    if argv[:1] == ["start"]:
        import lfs_start
        return lfs_start.main(argv[1:])
    if not argv or argv[0] in ("-h", "--help") or argv[0] not in ACTIONS:
        print(__doc__)
        return 0 if argv and argv[0] in ("-h", "--help") else 2
    action, config, command, file, force = argv[0], None, [], None, False
    if action == "chroot":
        command = argv[1:]  # everything after it: the command, with its own flags
    else:
        it = iter(argv[1:])
        for a in it:
            if a == "--config" and action in ("check", "prepare", "backup"):
                config = Path(next(it, None) or sys.exit("--config needs a file"))
            elif a == "--force" and action == "backup":
                force = True
            elif action == "backup" and not a.startswith("-") and file is None:
                file = Path(a)
            else:
                sys.exit(f"unknown argument {a}")
    if not os.environ.get("SOL_PKG_DB"):
        os.environ["SOL_PKG_DB"] = TOOLS_DB  # its lfs_dir, sources and records
    try:
        cfg, path = load_host_config(config)
        if action != "check" and os.geteuid() != 0:
            raise PrepareError(f"{action} runs as root" + (" ('sol-pkg lfs check' doesn't need to)"
                                                           if action == "prepare" else ""))
        s = settings.get()
        if s.lfs_dir is None:
            raise PrepareError(f"lfs_dir is not set for {s.db_label} (lfs_tools_db's settings.json sets it)")
        if action in ("check", "prepare"):
            print(f"settings: {path or 'lfs-host.toml not found: the defaults'}; LFS={s.lfs_dir}\n")
            return Host(cfg, s, dry=action == "check").prepare()
        c = Chroot(s.lfs_dir, cfg)
        if action == "mount":
            c.mount()
        elif action == "umount":
            c.check_lfs(root_owned=False)
            c.umount()
        elif action == "chroot":
            c.chroot(command)
        else:
            c.backup(file, tools_version(s), force, recorded("cleanup"))
        return 0
    except PrepareError as e:
        sys.stdout.flush()
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
