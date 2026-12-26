#!/usr/bin/env python3
"""Start building LFS from an Arch Linux live system: sol-pkg lfs start.

Usage:
    lfs_start.py [--dry-run]

    --dry-run   ask the questions and show what it would do; change nothing

As root on the live system, with the USB drive's data partition (labelled
lfsdata) holding sol-pkg:

    # mount --mkdir LABEL=lfsdata /mnt/usb
    # /mnt/usb/sol-pkg/lib/sol-pkg lfs start

Partitioning stays yours (fdisk, cfdisk). It asks which partitions to use: the
one for LFS, the EFI system partition (UEFI) and where to mount it (/boot/efi,
or /boot if another system shares it), and optionally swap and a separate
/home. Then it asks for the settings files: the desktop for after the first
boot (examples/), your login, the host name, time zone, keymap, locale, paper
size, wifi and the BLFS tests; or it uses the files in the data partition's
machine/ directory as they are. After one last look at what it will do:

  1. it formats the partitions that have no file system, and the ones you said
     to;
  2. it mounts the LFS partition at /mnt/lfs;
  3. it copies sol-pkg onto it ($LFS/sources/sol-pkg); /usr/local/bin/sol-pkg
     runs that copy, with its settings;
  4. it writes the settings files into $LFS/etc/sol-pkg/ (and, if you like,
     into machine/ on the data partition, for the next time), with an fstab
     for chapter 10 (copy it to /etc/fstab then);
  5. it writes /root/lfs-env.sh (LFS, SOL_PKG_SETTINGS, umask 022), which new
     shells source;
  6. it runs `sol-pkg lfs prepare` (the build tools, the lfs user, $LFS's layout,
     the sources), and copies the data partition's firmware/ into $LFS.

Then chapter 5 can start. After the live system reboots, run it again: it finds
the build on the partition and does 2, 3, 5 and 6 again; 3 only if this
sol-pkg is newer than the copy (a higher version, or a fix put on the data
partition since), so a fixed sol-pkg can take over. Not while an install is
running from the copy; and if builds are waiting for --resume whose package
files the newer one changes, it names them and asks first (no: keep the copy,
so they finish as they began; --resume refuses a build whose number of steps
changed).
"""
import fcntl
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import tomllib
from dataclasses import dataclass
from pathlib import Path

LIB = Path(__file__).resolve().parent
ROOT = LIB.parent
sys.path.insert(0, str(LIB))

LFS = Path("/mnt/lfs")
DATA_LABEL = "lfsdata"
MACHINE = "machine"           # the machine's files, on the data partition
FILES = ("sol-pkg.toml", "lfs.toml", "lfs-host.toml", "system.toml", "firstboot.txt", "packages.txt")
NEEDED = FILES[:4]            # without these, machine/ isn't used as it is
WRAPPER = Path("/usr/local/bin/sol-pkg")
ENV_FILE = Path("/root/lfs-env.sh")
RC_FILES = (Path("/root/.zshrc"), Path("/root/.bashrc"))
RC_LINE = f"[ -f {ENV_FILE} ] && . {ENV_FILE}   # sol-pkg lfs start"
LSBLK = ["lsblk", "-J", "-l", "-b", "-o", "NAME,PATH,SIZE,TYPE,FSTYPE,LABEL,UUID,PARTTYPE,PARTTYPENAME,"
         "PKNAME,MOUNTPOINT"]
ESP_TYPES = {"c12a7328-f81f-11d2-ba4b-00a0c93ec93b", "0xef"}
# where LFS can mount the EFI system partition: the book's, or a /boot shared with another system
ESP_MOUNTS = ("/boot/efi", "/boot", "/efi")
BOOT_FILE_RE = re.compile(r"^(vmlinu[xz]|bzImage|initramfs|initrd|grub$)", re.I)
SWAP_TYPES = {"0657fd6d-a4ab-43c4-84e5-0933c84b4f4f", "0x82"}
LIVE_LABELS = (DATA_LABEL, "Ventoy", "VTOYEFI")   # and the ISO's ARCH_YYYYMM
MKFS = {"ext4": ["mkfs.ext4", "-F"], "vfat": ["mkfs.fat", "-F", "32"], "swap": ["mkswap"]}
WIFI_PACKAGES = ("libnl", "wpa_supplicant", "iw")
SMALL_ROOT = 30 * 1024 ** 3   # LFS asks for 10 GB, 30 GB for growth; a desktop needs more
COWSPACE = Path("/run/archiso/cowspace")
LETTER_ZONES = ("America/", "US/", "Canada/")
HOSTNAME_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")
USER_RE = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")
LOCALE_RE = re.compile(r"^([A-Za-z]{2,3}_[A-Za-z]{2})\.[A-Za-z0-9-]+$")


class StartError(Exception):
    pass


class Stop(Exception):
    """The user stopped it (end of input)."""


# ---- the machine --------------------------------------------------------------------

@dataclass
class Dev:
    path: str
    name: str = ""
    size: int = 0
    type: str = "part"
    fstype: str | None = None
    label: str | None = None
    uuid: str | None = None
    parttype: str | None = None
    parttypename: str | None = None
    pkname: str | None = None
    mountpoint: str | None = None


def read_devices(text: str) -> list[Dev]:
    """lsblk -J -l's block devices."""
    keys = Dev.__dataclass_fields__
    return [Dev(**{k: d.get(k) for k in keys if d.get(k) is not None})
            for d in json.loads(text).get("blockdevices", [])]


def disk_of(d: Dev, by_name: dict[str, Dev]) -> str:
    seen = set()
    while d.pkname and d.pkname in by_name and d.name not in seen:
        seen.add(d.name)
        d = by_name[d.pkname]
    return d.name


def candidates(devs: list[Dev]) -> list[Dev]:
    """The partitions LFS can use: not the live system's drive (the ISO, Ventoy,
    the data partition), nor loop, rom or zram devices."""
    by_name = {d.name: d for d in devs}
    live = {disk_of(d, by_name) for d in devs
            if d.label in LIVE_LABELS or (d.label or "").startswith("ARCH_") or d.fstype == "iso9660"}
    return [d for d in devs if d.type not in ("disk", "loop", "rom") and not d.name.startswith("zram")
            and disk_of(d, by_name) not in live]


def human(n: int) -> str:
    for unit in "BKMGT":
        if n < 1024 or unit == "T":
            return f"{n:.0f}{unit}" if unit == "B" else f"{n:.1f}{unit}"
        n /= 1024
    return str(n)


@dataclass
class Host:
    """The live system, as far as the questions need it."""
    boot: str = "bios"                 # bios, efi64 or efi32: how it booted
    live: bool = False                 # the Arch live ISO
    usb: Path | None = None            # where the data partition is mounted
    wifi: bool = False                 # it has a wireless interface
    network: bool = True               # a default route
    lfs_dev: str | None = None         # what is mounted at /mnt/lfs
    cowspace: int | None = None        # the live ISO's overlay, bytes
    zoneinfo: Path = Path("/usr/share/zoneinfo")
    keymaps: Path = Path("/usr/share/kbd/keymaps")
    i18n: Path = Path("/usr/share/i18n/locales")
    probe: object = None               # dev -> whether sol-pkg's settings are on it
    is_boot: object = None             # dev -> whether another system has it as its /boot


def detect_host(devs: list[Dev]) -> Host:
    h = Host()
    efi = Path("/sys/firmware/efi")
    if efi.is_dir():
        size = efi / "fw_platform_size"
        h.boot = "efi32" if size.is_file() and size.read_text().strip() == "32" else "efi64"
    h.live = Path("/run/archiso").is_dir()
    data = [d for d in devs if d.label == DATA_LABEL and d.mountpoint]
    h.usb = Path(data[0].mountpoint) if data else None
    net = Path("/sys/class/net")
    h.wifi = net.is_dir() and any((i / "wireless").exists() or (i / "phy80211").exists() for i in net.iterdir())
    try:
        routes = Path("/proc/net/route").read_text().splitlines()[1:]
        h.network = any(r.split()[1] == "00000000" for r in routes if len(r.split()) > 1)
    except OSError:
        pass
    h.lfs_dev = next((d.path for d in devs if d.mountpoint == str(LFS)), None)
    if os.path.ismount(COWSPACE):
        st = os.statvfs(COWSPACE)
        h.cowspace = st.f_blocks * st.f_frsize
    h.probe = probe_build
    h.is_boot = probe_boot
    return h


def probe_build(dev: str) -> bool:
    """Whether dev has sol-pkg's settings (an LFS build started by this script, or
    by hand)."""
    return look_in(dev, lambda d: (d / "etc" / "sol-pkg" / "sol-pkg.toml").is_file())


def probe_boot(dev: str) -> bool:
    return look_in(dev, has_boot_files)


def has_boot_files(d: Path) -> bool:
    """Whether d, an EFI system partition, is a system's whole /boot: kernels, their
    initramfs or GRUB's directory at its top, not only EFI/."""
    return any(BOOT_FILE_RE.match(f.name) for f in d.iterdir())


def look_in(dev: str, test) -> bool:
    """test(where dev is mounted), read-only and only for that; False if it can't be."""
    if os.geteuid() != 0:
        return False
    with tempfile.TemporaryDirectory(dir="/run") as d:
        if subprocess.run(["mount", "-o", "ro", dev, d], capture_output=True).returncode:
            return False
        try:
            return test(Path(d))
        finally:
            subprocess.run(["umount", d], capture_output=True)


def book_locales() -> set[str]:
    """The locales lfs_db's glibc makes (the book's minimal set), normalized."""
    out = set()
    for path in (ROOT / "db" / "lfs_db").glob("*/glibc.json"):
        for step in json.loads(path.read_text()).get("installation", []):
            if isinstance(step, str) and (m := re.search(r"localedef -i \S+ -f \S+ (\S+)$", step)):
                out.add(norm_locale(m.group(1)))
    return out


def norm_locale(name: str) -> str:
    """As system-setup compares them with `locale -a`: case and dashes don't matter."""
    return name.replace("-", "").lower()


# ---- the settings files -------------------------------------------------------------

HEADER_RE = re.compile(r"^\s*\[\s*([A-Za-z0-9_.-]+)\s*\]\s*(#.*)?$")


def toml_value(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, str):
        return json.dumps(v, ensure_ascii=False)
    if isinstance(v, list):
        return "[" + ", ".join(map(toml_value, v)) + "]"
    if isinstance(v, dict):
        return "{ " + ", ".join(f"{k} = {toml_value(x)}" for k, x in v.items()) + " }"
    raise TypeError(v)


def sections(lines: list[str]) -> list[tuple[str | None, int, int]]:
    """(table, first line, end) of the top level (None) and of each [table]."""
    out, cur, start = [], None, 0
    for i, ln in enumerate(lines):
        if (m := HEADER_RE.match(ln)):
            out.append((cur, start, i))
            cur, start = m.group(1), i
    out.append((cur, start, len(lines)))
    return out


def split_comment(rest: str) -> tuple[str, int, str]:
    """A line's text after `key =`: (the value, how far the comment is from it, the
    comment), the comment without the examples' "set this:"."""
    for m in re.finditer(r"\s+#", rest):
        value = rest[:m.start()].strip()
        try:
            tomllib.loads(f"x = {value}")
        except tomllib.TOMLDecodeError:
            continue
        comment = re.sub(r"^#\s*set this[:;,]?\s*", "# ", rest[m.start():].strip(), flags=re.I)
        return value, m.end() - 1 - m.start(), comment
    return rest.strip(), 0, ""


def set_key(text: str, table: str | None, key: str, value) -> str:
    """text with key = value in table (None: the top level): in place of the key's
    line, or of a commented-out one (`# key = ...`, as the examples have them),
    or else at the end of the table; a table it lacks is added."""
    lines = text.splitlines()
    line = f"{key} = {toml_value(value)}"
    for name, start, end in sections(lines):
        if name != table:
            continue
        for pattern in (rf"^\s*{re.escape(key)}\s*=(.*)$", rf"^\s*#\s*{re.escape(key)}\s*=(.*)$"):
            for i in range(start, end):
                if (m := re.match(pattern, lines[i])):
                    old, gap, comment = split_comment(m.group(1))
                    if comment:  # where it was, if the new value leaves room
                        column = len(f"{key} = {old}") + gap
                        line = line.ljust(column) if len(line) + 2 <= column else line + "   "
                        line += comment
                    lines[i] = line
                    return "\n".join(lines) + "\n"
        last = max([i for i in range(start, end) if lines[i].strip()], default=start - 1)
        lines.insert(last + 1, line)
        return "\n".join(lines) + "\n"
    return "\n".join(lines).rstrip("\n") + f"\n\n[{table}]\n{line}\n"


def drop_table(text: str, table: str) -> str:
    lines = text.splitlines()
    for name, start, end in sections(lines):
        if name == table:
            del lines[start:end]
            break
    return "\n".join(lines).rstrip("\n") + "\n"


@dataclass
class Choice:
    """A partition, and what it is to be formatted as (None: used as it is)."""
    dev: Dev
    format_as: str | None = None

    @property
    def fstype(self) -> str | None:
        return self.format_as or self.dev.fstype


@dataclass
class Answers:
    root: Choice
    esp: Choice | None = None
    esp_mount: str = ESP_MOUNTS[0]     # where LFS mounts it
    esp_shared: bool = False           # another system's kernels or GRUB are on it
    swap: Choice | None = None
    home: Choice | None = None
    resume: bool = False               # a build set up before: mount, link, prepare again
    machine: Path | None = None        # use the files there as they are
    boot: str = "bios"
    desktop: str | None = None
    user: str = ""
    hostname: str = "lfs"
    timezone: str = "UTC"
    keymap: str = "us"
    locale: str = "en_US.UTF-8"
    paper: str = "A4"
    wireless: bool = False
    skip_tests: bool = False
    save: bool = False                 # copy the files made to the data partition's machine/
    prepare: bool = True

    def partitions(self) -> list[tuple[str, Choice]]:
        return [(m, c) for m, c in (("/", self.root), (self.esp_mount, self.esp), ("/home", self.home),
                                    ("swap", self.swap)) if c]


MINIMAL_SYSTEM = """\
# The build choices for BLFS (install_db): /etc/sol-pkg/system.toml. The format
# is in system.toml.example in sol-pkg; `sol-pkg choices PKG` shows what there is
# to choose for PKG.

[defaults]
# skip_tests = true   # leave out the [test] steps: about half of the build time

[settings]
# system-setup (LFS chapter 9's files)
"""

MINIMAL_PACKAGES = """\
# What to install after the first boot, one or more names to a line:
#
#   sol-pkg deps @/etc/sol-pkg/packages.txt                 # check the plan
#   sol-pkg install @/etc/sol-pkg/packages.txt --with-deps
#
# examples/ in sol-pkg has lists for a desktop (GNOME, Plasma, Xfce, LXQt).
"""


def extra_locales(locale: str, known: set[str]) -> list[str]:
    return [] if norm_locale(locale) in known else [locale]


def make_files(a: Answers, examples: Path, known_locales: set[str], found: dict[str, Path],
               cowspace: str | None) -> dict[str, str]:
    """The settings files, from examples/ and the answers. found: the data
    partition's copies (sources_from, blfs_sources_from, backup_dir)."""
    common = examples / "common"
    out = {"sol-pkg.toml": (common / "sol-pkg.toml").read_text()}

    t = (common / "lfs.toml").read_text()
    t = set_key(t, "settings", "timezone", a.timezone)
    t = set_key(t, "settings", "paper", a.paper)
    if (extra := extra_locales(a.locale, known_locales)):
        t = set_key(t, "settings", "extra_locales", extra)
    if a.boot == "bios":
        t = drop_table(t, "packages.grub")
    else:
        t = set_key(t, "packages.grub", "options", {"bios": False, a.boot: True})
        t = set_key(t, "packages.grub", "reason", f"boots with {a.boot[3:]}-bit UEFI")
    out["lfs.toml"] = t

    t = (common / "lfs-host.toml").read_text()
    if cowspace:
        t = set_key(t, None, "cowspace", cowspace)
    for key in ("sources_from", "blfs_sources_from", "backup_dir"):
        if key in found:
            t = set_key(t, None, key, str(found[key]))
    out["lfs-host.toml"] = t

    desktop = examples / a.desktop if a.desktop else None
    t = (desktop / "system.toml").read_text() if desktop else MINIMAL_SYSTEM
    if a.skip_tests:
        t = set_key(t, "defaults", "skip_tests", True)
    if desktop:
        t = set_key(t, "settings", "desktop_user", a.user)
    for key in ("hostname", "timezone", "keymap", "locale"):
        t = set_key(t, "settings", key, getattr(a, key))
    if a.wireless:
        t = set_key(t, "packages.system-setup", "options", {"dhcp-wlan": True})
        t = set_key(t, "packages.system-setup", "reason", "wifi: systemd-networkd's DHCP on the wireless interface")
    out["system.toml"] = t

    lines = (common / "firstboot.txt").read_text().splitlines()
    if a.boot == "bios":
        lines = [ln for ln in lines if not re.match(r"efibootmgr\b", ln)]
    if a.wireless:
        lines += ["", "# wifi (system.toml switches system-setup's dhcp-wlan on)", *WIFI_PACKAGES]
    out["firstboot.txt"] = "\n".join(lines) + "\n"

    out["packages.txt"] = (desktop / "packages.txt").read_text() if desktop else MINIMAL_PACKAGES
    return out


def check_files(files: dict[str, str]) -> list[str]:
    """What sol-pkg would refuse in them."""
    import lfs_host
    import settings
    import system_config
    errors = []
    with tempfile.TemporaryDirectory() as d:
        for name, text in files.items():
            (Path(d) / name).write_text(text)
        checks = {"sol-pkg.toml": settings.load_machine, "lfs.toml": system_config.load,
                  "system.toml": system_config.load, "lfs-host.toml": lfs_host.load_host_config}
        for name, load in checks.items():
            if name in files:
                try:
                    load(Path(d) / name)
                except Exception as e:  # each loader's own error, with the file in it
                    errors.append(str(e).replace(d, "machine"))
    return errors


def make_fstab(parts: list[tuple[str, Choice]], uuids: dict[str, str | None]) -> str:
    """LFS 10.2's /etc/fstab for the partitions, by UUID."""
    rows = []
    for mount, c in parts:
        fs = c.fstype or "auto"
        if mount == "swap":
            opts, dump, order = "pri=1", 0, 0
        elif mount in ESP_MOUNTS:
            opts, dump, order = "rw,relatime,codepage=437,iocharset=iso8859-1", 0, 2
        else:
            opts, dump, order = "defaults", 1 if fs.startswith("ext") else 0, 1 if mount == "/" else 2
        uuid = uuids.get(c.dev.path)
        rows.append((f"UUID={uuid}" if uuid else c.dev.path, mount, fs, opts, str(dump), str(order)))
    head = ("# file system", "mount-point", "type", "options", "dump", "fsck")
    width = [max(len(r[i]) for r in rows + [head]) for i in range(5)]

    def line(r):
        return "  ".join(f"{x:<{width[i]}}" for i, x in enumerate(r[:5])) + "  " + r[5]
    return "\n".join(["# Begin /etc/fstab", "", line(head), "#" + " " * (len(line(head)) - 5) + "order", "",
                      *map(line, rows), "", "# End /etc/fstab"]) + "\n"


def env_text() -> str:
    return ("# The LFS build's environment on the live system (sol-pkg lfs start)\n"
            f"export LFS={LFS}\nexport SOL_PKG_SETTINGS={LFS}/etc/sol-pkg/sol-pkg.toml\numask 022\n")


def wrapper_text() -> str:
    return ("#!/bin/sh\n"
            "# sol-pkg on the live system: the copy on the LFS partition, with its settings\n"
            "# (sol-pkg lfs start wrote this)\n"
            f': "${{SOL_PKG_SETTINGS:={LFS}/etc/sol-pkg/sol-pkg.toml}}"\n'
            "export SOL_PKG_SETTINGS\n"
            f'exec {LFS}/sources/sol-pkg/lib/sol-pkg "$@"\n')


def data_copies(usb: Path | None) -> dict[str, Path]:
    """The data partition's copies of the sources and the backup directory."""
    if usb is None:
        return {}
    out = {}
    for name in ("sources", "lfs-sources"):
        if (usb / name).is_dir() and any((usb / name).iterdir()):
            out["sources_from"] = usb / name
            break
    if (usb / "blfs_sources").is_dir():
        out["blfs_sources_from"] = usb / "blfs_sources"
    if (usb / "backup").is_dir():
        out["backup_dir"] = usb / "backup"
    return out


def grub_mismatch(lfs_toml: str, boot: str) -> str | None:
    """Whether lfs.toml's GRUB isn't for how this machine boots."""
    options = tomllib.loads(lfs_toml).get("packages", {}).get("grub", {}).get("options", {})
    built = [b for b in ("bios", "efi64", "efi32") if options.get(b, b == "bios")]
    if boot in built:
        return None
    return (f"lfs.toml builds GRUB for {' and '.join(built) or 'nothing'}, but this machine booted with "
            f"{'BIOS' if boot == 'bios' else boot[3:] + '-bit UEFI'}")


# ---- the questions ------------------------------------------------------------------

class Prompter:
    def __init__(self, inp=input, out=print):
        self.inp, self.out = inp, out

    def say(self, text: str = "") -> None:
        self.out(text)

    def ask(self, question: str, default: str = "", check=None) -> str:
        while True:
            try:
                ans = self.inp(f"{question}{f' [{default}]' if default else ''}: ").strip()
            except EOFError:
                raise Stop from None
            ans = ans or default
            err = check(ans) if check else None
            if err is None:
                return ans
            self.say(f"  {err}")

    def yes(self, question: str, default: bool) -> bool:
        while True:
            try:
                ans = self.inp(f"{question} [{'Y/n' if default else 'y/N'}]: ").strip().lower()
            except EOFError:
                raise Stop from None
            if not ans:
                return default
            if ans in ("y", "yes", "n", "no"):
                return ans.startswith("y")
            self.say("  y or n")


def dev_path(ans: str) -> str:
    path = ans if ans.startswith("/") else f"/dev/{ans}"
    return os.path.realpath(path) if path.startswith("/dev/disk/") and os.path.exists(path) else path


def ask_partition(p: Prompter, devs: list[Dev], question: str, default: str | None, taken: dict[str, str],
                  optional: bool, *may_be_mounted_at: str) -> Dev | None:
    by_path = {d.path: d for d in devs}

    def check(ans):
        if optional and ans in ("none", "-"):
            return None
        if not ans:
            return "this one is needed"
        d = by_path.get(dev_path(ans))
        if d is None:
            return f"{ans} isn't one of the partitions above"
        if d.path in taken:
            return f"{d.path} is already the {taken[d.path]} partition"
        if d.mountpoint and d.mountpoint not in may_be_mounted_at:
            return f"{d.path} is mounted at {d.mountpoint}: unmount it first"
        return None
    ans = p.ask(question, default or ("none" if optional else ""), check)
    return None if optional and ans in ("none", "-") else by_path[dev_path(ans)]


def ask_format(p: Prompter, d: Dev, want: str, keep_other: bool) -> Choice | None:
    """How to use d for a want (ext4, vfat, swap) file system: formatted if it has
    none; if it has another, as you say (None: choose another partition)."""
    shown = {"vfat": "FAT32", "swap": "swap"}.get(want, want)
    if not d.fstype:
        p.say(f"  {d.path} has no file system: it will be formatted as {shown}")
        return Choice(d, want)
    if d.fstype == want and want in ("vfat", "swap"):
        p.say(f"  {d.path} has {d.fstype}: used as it is")
        return Choice(d)
    what = f"{d.fstype}{f' ({d.label})' if d.label else ''}"
    if p.yes(f"  {d.path} has {what} on it. Format it as {shown}? That erases it", False):
        return Choice(d, want)
    if d.fstype == want or keep_other:
        return Choice(d)
    p.say(f"  It has to be {shown}: choose another partition, or let it be formatted")
    return None


def ask_esp_mount(p: Prompter, host: Host, a: Answers) -> None:
    """Where LFS mounts the EFI system partition: suggests where it is mounted under
    $LFS already, or /boot if it is another system's /boot."""
    dev = a.esp.dev
    default = next((m for m in ESP_MOUNTS if dev.mountpoint == f"{LFS}{m}"), None)
    if not a.esp.format_as:
        a.esp_shared = (has_boot_files(Path(dev.mountpoint)) if default else
                        bool(host.is_boot and host.is_boot(dev.path)))
        if a.esp_shared:
            p.say(f"  {dev.path} has a system's kernels or GRUB on it, as its /boot")
    a.esp_mount = p.ask(f"Where LFS mounts it ({', '.join(ESP_MOUNTS)})",
                        default or ("/boot" if a.esp_shared else ESP_MOUNTS[0]),
                        lambda x: None if x in ESP_MOUNTS else f"one of: {', '.join(ESP_MOUNTS)}")


def gather(p: Prompter, host: Host, devs: list[Dev], examples: Path) -> Answers:
    usable = candidates(devs)
    p.say("Partitions (make them first, with fdisk or cfdisk; this doesn't partition):")
    if not usable:
        raise StartError("no partitions to use (the live system's own drive doesn't count): make them first")
    for d in usable:
        p.say(f"  {d.path:<18} {human(d.size):>7}  {d.fstype or '-':<8} {d.label or '':<12} "
              f"{d.parttypename or ''}{f'  (mounted at {d.mountpoint})' if d.mountpoint else ''}")
    p.say()
    taken: dict[str, str] = {}
    while True:
        root = ask_partition(p, usable, "The partition for LFS (/)", host.lfs_dev, taken, False, str(LFS))
        if host.lfs_dev and root.path != host.lfs_dev:
            p.say(f"  {host.lfs_dev} is mounted at {LFS}: choose it, or unmount it first")
            continue
        if root.size and root.size < SMALL_ROOT:
            p.say(f"  {human(root.size)} is small: LFS needs 10 GB, and a desktop 40 GB or more")
        if ((LFS / "etc" / "sol-pkg" / "sol-pkg.toml").is_file() if host.lfs_dev == root.path
                else bool(host.probe and host.probe(root.path))):
            if p.yes(f"  {root.path} has an LFS build set up by sol-pkg. Go on with it (the live system "
                     "rebooted)?", True):
                return Answers(root=Choice(root), resume=True, boot=host.boot)
        c = ask_format(p, root, "ext4", keep_other=True)
        if c and c.format_as and host.lfs_dev == root.path and ROOT.resolve().is_relative_to(LFS):
            raise StartError(f"this sol-pkg runs from {root.path} ({ROOT}), which formatting erases: "
                             "run the one on the data partition to format it")
        if c:
            break
    a = Answers(root=c, boot=host.boot)
    taken[root.path] = "LFS"

    if host.boot != "bios":
        esps = [d for d in usable if d.parttype in ESP_TYPES and d.path not in taken]
        while a.esp is None:
            d = ask_partition(p, usable, "The EFI system partition (this machine booted with UEFI)",
                              esps[0].path if len(esps) == 1 else None, taken, False, *(f"{LFS}{m}" for m in ESP_MOUNTS))
            a.esp = ask_format(p, d, "vfat", keep_other=False)
        taken[a.esp.dev.path] = "EFI system"
        ask_esp_mount(p, host, a)
    swaps = [d for d in usable if (d.parttype in SWAP_TYPES or d.fstype == "swap") and d.path not in taken]
    while True:
        d = ask_partition(p, usable, "A swap partition (optional)", swaps[0].path if len(swaps) == 1 else None,
                          taken, True, "[SWAP]")
        a.swap = ask_format(p, d, "swap", keep_other=False) if d else None
        if d is None or a.swap:
            break
    if a.swap:
        taken[a.swap.dev.path] = "swap"
    d = ask_partition(p, usable, "A separate /home partition (optional)", None, taken, True, str(LFS / "home"))
    if d:
        a.home = ask_format(p, d, "ext4", keep_other=True)

    p.say()
    machine = host.usb / MACHINE if host.usb else None
    if machine and all((machine / f).is_file() for f in NEEDED):
        have = ", ".join(f for f in FILES if (machine / f).is_file())
        if p.yes(f"Use the settings files in {machine} as they are ({have})?", True):
            a.machine = machine
    if a.machine is None:
        ask_settings(p, host, a, examples)
        if machine:
            there = [f for f in FILES if (machine / f).exists()]
            p.say(f"Your answers make the settings files for {LFS}/etc/sol-pkg/: {', '.join(FILES)}.")
            a.save = p.yes(f"Also save a copy of them in {machine}, so the next `sol-pkg lfs start` can use "
                           f"them as they are{f' (replacing the {len(there)} files there)' if there else ''}?",
                           not there)
    a.prepare = p.yes("At the end, run `sol-pkg lfs prepare`: the build tools (pacman), the lfs user, "
                      "the sources (the network, unless the data partition has them)", True)
    return a


def ask_settings(p: Prompter, host: Host, a: Answers, examples: Path) -> None:
    desktops = sorted(d.name for d in examples.iterdir() if (d / "system.toml").is_file())
    a.desktop = p.ask(f"The desktop, for after the first boot ({', '.join(['none'] + desktops)})", "none",
                      lambda x: None if x in desktops + ["none"] else f"one of: none, {', '.join(desktops)}")
    a.desktop = None if a.desktop == "none" else a.desktop
    if a.desktop:
        a.user = p.ask("Your login (desktop_user; create it after the first boot)", "",
                       lambda x: None if USER_RE.match(x) else "lower case letters, digits, - and _")
    a.hostname = p.ask("The host name", "lfs", lambda x: None if HOSTNAME_RE.match(x) else
                       "letters, digits and -, up to 63, not starting or ending with -")

    def zone(x):
        if ".." in x or x.startswith("/") or not re.fullmatch(r"[A-Za-z0-9_+/-]+", x):
            return "a name such as Europe/Oslo"
        if host.zoneinfo.is_dir() and not (host.zoneinfo / x).is_file():
            return f"no {x} under {host.zoneinfo}"
        return None
    a.timezone = p.ask("The time zone", "UTC", zone)

    def keymap(x):
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", x):
            return "a keymap name such as us, no or de-latin1"
        if host.keymaps.is_dir() and not any(host.keymaps.rglob(f"{x}.map*")):
            return f"no keymap {x} under {host.keymaps}"
        return None
    a.keymap = p.ask("The console keymap", "us", keymap)

    def locale(x):
        if x == "C.UTF-8":
            return None
        m = LOCALE_RE.match(x)
        if not m:
            return "NAME.CHARSET, such as en_US.UTF-8 or nb_NO.UTF-8"
        if host.i18n.is_dir() and not (host.i18n / m.group(1)).is_file():
            return f"glibc has no locale {m.group(1)} ({host.i18n})"
        return None
    a.locale = p.ask("The locale", "en_US.UTF-8", locale)
    a.paper = p.ask("The paper size (A4 or letter)", "letter" if a.timezone.startswith(LETTER_ZONES) else "A4",
                    lambda x: None if x.lower() in ("a4", "letter") else "A4 or letter")
    a.paper = "A4" if a.paper.lower() == "a4" else "letter"
    a.wireless = p.yes("Wifi on the LFS system (wpa_supplicant, iw and libnl before the first boot)", host.wifi)
    a.skip_tests = p.yes("Leave out the BLFS packages' test suites (about a third to half of the build time)",
                         False)


# ---- doing it -----------------------------------------------------------------------

class Executor:
    """Runs and writes, or with dry only says what it would."""

    def __init__(self, dry: bool, say=print, yes=None):
        self.dry, self.say, self._yes = dry, say, yes

    def yes(self, question: str, default: bool) -> bool:
        """A question while it runs; a dry run only says it would ask (and the default)."""
        if self.dry or self._yes is None:
            self.say(f"+ (would ask: {question} default: {'yes' if default else 'no'})")
            return default
        try:
            return self._yes(question, default)
        except Stop:   # things have changed by now (mounts): go on with the default
            return default

    def run(self, argv: list, env: dict | None = None, check: bool = True) -> int:
        argv = [str(a) for a in argv]
        self.say(f"+ {shlex.join(argv)}")
        if self.dry:
            return 0
        rc = subprocess.run(argv, env=env).returncode
        if rc and check:
            raise StartError(f"{shlex.join(argv)} failed (exit status {rc})")
        return rc

    def output(self, argv: list) -> str | None:
        if self.dry:
            return None
        r = subprocess.run([str(a) for a in argv], capture_output=True, text=True)
        return r.stdout.strip() or None if r.returncode == 0 else None

    def write(self, path: Path, text: str, mode: int = 0o644) -> None:
        self.say(f"+ write {path}")
        if self.dry:  # what it would write, to look at
            self.say("\n".join(f"    {ln}" for ln in text.splitlines()))
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.is_symlink():  # never through a link (/usr/local/bin/sol-pkg -> the checkout's)
            path.unlink()
        path.write_text(text)
        path.chmod(mode)

    def add_line(self, path: Path, line: str) -> None:
        if path.is_file() and line in path.read_text().splitlines():
            return
        self.say(f"+ add to {path}: {line}")
        if not self.dry:
            with path.open("a") as f:
                f.write(f"{line}\n")


def to_unmount(a: Answers) -> list[str]:
    """Where the partitions to format are mounted (only under /mnt/lfs, as
    ask_partition allows): mkfs refuses a mounted file system. umount -R takes
    what is mounted under one too, so that isn't named again."""
    out: list[str] = []
    for mp in sorted({c.dev.mountpoint for _, c in a.partitions()
                      if c.format_as and c.dev.mountpoint and c.dev.mountpoint.startswith("/")}):
        if not any(mp.startswith(o.rstrip("/") + "/") for o in out):
            out.append(mp)
    return out


def stays_mounted(a: Answers, host: Host) -> bool:
    """Whether the LFS partition is at /mnt/lfs already and stays there (it isn't
    formatted, which unmounts it)."""
    return host.lfs_dev == a.root.dev.path and not a.root.format_as


def plan_lines(a: Answers, host: Host, examples: Path) -> list[str]:
    """What it will do, for the last look."""
    out = [f"unmount {mp}, and what is mounted under it, to format it" for mp in to_unmount(a)]
    for mount, c in a.partitions():
        if c.format_as:
            out.append(f"FORMAT {c.dev.path} as {c.format_as} (ERASES everything on it), for {mount}")
    if not stays_mounted(a, host):
        out.append(f"mount {a.root.dev.path} at {LFS}")
    out.append(f"copy sol-pkg {version()} to {LFS}/sources/sol-pkg{' (if it is newer than the copy there)' * a.resume}; "
               f"{WRAPPER} runs it")
    if not a.resume:
        where = (f"copied from {a.machine}" if a.machine else
                 f"made from {examples.name}/{a.desktop or 'common'} and the answers"
                 + (f", and saved in {host.usb / MACHINE}" if a.save else ""))
        out.append(f"write the settings to {LFS}/etc/sol-pkg/ ({where}), and an fstab for chapter 10: "
                   + ", ".join(f"{m} {c.dev.path}" for m, c in a.partitions()))
    out.append(f"write {ENV_FILE} (LFS, SOL_PKG_SETTINGS, umask 022); new shells source it")
    if a.prepare:
        out.append("run sol-pkg lfs prepare")
        if host.usb and (host.usb / "firmware").is_dir():
            out.append(f"copy {host.usb / 'firmware'} into {LFS}/usr/lib/firmware")
    return out


def version() -> str:
    try:
        return (LIB / "VERSION").read_text().strip()
    except OSError:
        return "(no VERSION)"


OWN_FILES = ("lib", "db", "examples", "install.sh")   # what the build uses; not dev/, docs/ or .git


def version_key(root: Path) -> tuple[int, ...] | None:
    """root's lib/VERSION as numbers: 0.5.2, or 0.5.2 (git c0e7c05) in an installed copy."""
    try:
        m = re.match(r"\d+(\.\d+)*", (root / "lib" / "VERSION").read_text().strip())
    except OSError:
        return None
    return tuple(int(x) for x in m.group().split(".")) if m else None


def newest_change(root: Path) -> int:
    """When a file of sol-pkg's own in root last changed; not __pycache__, which
    running it writes."""
    times = [0]
    for name in OWN_FILES:
        p = root / name
        for f in [p] if p.is_file() else p.rglob("*") if p.is_dir() else []:
            if f.is_file() and "__pycache__" not in f.relative_to(root).parts:
                times.append(f.stat().st_mtime_ns)
    return max(times)


def copy_is_older(src: Path, dest: Path) -> str | None:
    """Why dest's copy of sol-pkg gives way to src's on a rerun, or None to keep
    it: a higher version wins; at the same version, files changed later (a fix
    put on the data partition before a release has it; an edit made to the copy
    itself keeps the copy). cp -a keeps the times, so a fresh copy is as new."""
    if not (dest / "lib" / "sol-pkg").is_file():
        return "there is none"
    new, old = version_key(src), version_key(dest)
    if new and old and new != old:
        return f"it is {'.'.join(map(str, old))}" if new > old else None
    return "this one has changes it hasn't" if newest_change(src) > newest_change(dest) else None


# Where the builds on the LFS partition keep their runner locks and their --resume
# state, seen from the live system: lfs_tools_db's (db/lfs_tools_db/settings.json),
# and those of lfs_db and install_db, which run in the chroot (/var/lib/sol-pkg,
# /sources and /blfs_sources there)
LOCKS = ("sources/.sol-pkg-tools/runner.lock", "var/lib/sol-pkg/runner.lock")
BUILD_STATES = ("sources/.state", "blfs_sources/.state")


def install_running(lfs: Path) -> str | None:
    """What install is running on the LFS partition (its runner holds a lock), if any."""
    for rel in LOCKS:
        lock = lfs / rel
        if not lock.is_file():
            continue
        with lock.open() as f:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return f.read().strip() or str(lock)
            fcntl.flock(f, fcntl.LOCK_UN)
    return None


def package_files(root: Path) -> dict[str, Path]:
    """NAME-VERSION (as a build's state directory is named) -> its package file in
    root's databases."""
    out = {}
    for path in (root / "db").glob("*/*/*.json"):
        try:
            version = json.loads(path.read_text())["meta"]["version"]
        except (OSError, ValueError, KeyError, TypeError):
            continue
        out.setdefault(f"{path.stem}-{version}", path)
    return out


def paused_builds_changed(src: Path, dest: Path, lfs: Path) -> list[str]:
    """The builds waiting for --resume (a progress.json) whose package file src's
    sol-pkg changes from dest's: with it, --resume refuses one whose number of
    steps changed, and runs the changed steps in the others."""
    paused = sorted(p.parent.name for rel in BUILD_STATES for p in (lfs / rel).glob("*/progress.json"))
    if not paused:
        return []
    have = package_files(dest)
    out = []
    for build in paused:
        old = have.get(build)
        if old is None:
            continue   # not dest's (a package added by hand): nothing to compare
        new = src / old.relative_to(dest)
        if not new.is_file() or new.read_bytes() != old.read_bytes():
            out.append(build)
    return out


def execute(a: Answers, host: Host, ex: Executor, examples: Path, files: dict[str, str] | None) -> int:
    for mp in to_unmount(a):
        if ex.run(["umount", "-Rv", mp], check=False):
            raise StartError(f"couldn't unmount {mp} to format it: is a shell or a program in it "
                             f"(cd out of it), or a chroot still running?")
    for mount, c in a.partitions():
        if c.format_as:
            ex.run(MKFS[c.format_as] + [c.dev.path])
    if not stays_mounted(a, host):
        ex.run(["mkdir", "-pv", LFS])
        ex.run(["mount", "-v", a.root.dev.path, LFS])

    dest = LFS / "sources" / "sol-pkg"
    older = "a new build" if not a.resume else copy_is_older(ROOT, dest)
    if older and a.resume and ROOT.resolve() != dest.resolve() and not (ex.dry and not stays_mounted(a, host)):
        if (running := install_running(LFS)):
            ex.say(f"Keeping the sol-pkg in {dest}, though this one ({version()}) is newer ({older}): an install "
                   f"is running from it ({running}). Run this again when it is done to replace it.")
            older = None
        elif (changed := paused_builds_changed(ROOT, dest, LFS)):
            ex.say(f"This sol-pkg ({version()}) is newer than the one in {dest} ({older}), but it changes the "
                   f"package files of builds that stopped and are waiting for --resume: {', '.join(changed)}. "
                   "With it, --resume refuses a build whose number of steps changed (it has to start over), "
                   "and runs the changed steps in the others. Keeping the copy lets them finish as they began.")
            if not ex.yes(f"Replace the sol-pkg in {dest} anyway?", False):
                older = None
    if ROOT.resolve() == dest.resolve():
        pass
    elif a.resume and ex.dry and not stays_mounted(a, host):   # not mounted: can't look
        ex.say(f"+ (replace {dest} if this sol-pkg is newer than it, no install is running from it, and "
               "it changes no package file of a build waiting for --resume, or you say so)")
    elif older:
        if a.resume:
            ex.say(f"Replacing the sol-pkg in {dest} with {version()}: {older}")
        ex.run(["rm", "-rf", dest])
        ex.run(["mkdir", "-pv", dest])
        ex.run(["cp", "-a", "--no-preserve=ownership", f"{ROOT}/.", dest])
    else:
        ex.say(f"Keeping the sol-pkg in {dest}: it is as new as this one ({version()})")

    etc = LFS / "etc" / "sol-pkg"
    if not a.resume:
        if a.machine:
            files = {f: (a.machine / f).read_text() for f in FILES if (a.machine / f).is_file()}
        for name, text in files.items():
            ex.write(etc / name, text)
            if a.save and host.usb:
                ex.write(host.usb / MACHINE / name, text)
        uuids = {c.dev.path: ex.output(["blkid", "-p", "-s", "UUID", "-o", "value", c.dev.path])
                 or (None if c.format_as else c.dev.uuid) for _, c in a.partitions()}
        ex.write(etc / "fstab", make_fstab(a.partitions(), uuids))

    ex.write(WRAPPER, wrapper_text(), 0o755)
    ex.write(ENV_FILE, env_text())
    for rc in RC_FILES:
        ex.add_line(rc, RC_LINE)
    if not a.prepare:
        return 0
    env = {**os.environ, "LFS": str(LFS), "SOL_PKG_SETTINGS": str(etc / "sol-pkg.toml")}
    if ex.run([dest / "lib" / "sol-pkg", "lfs", "prepare"], env=env, check=False):
        ex.say("\nsol-pkg lfs prepare stopped: see above. Fix it, then run `sol-pkg lfs prepare` again "
               "(or this again).")
        return 1
    fw = host.usb / "firmware" if host.usb else None
    if fw and fw.is_dir() and any(fw.iterdir()):
        ex.run(["mkdir", "-pv", LFS / "usr" / "lib" / "firmware"])
        ex.run(["cp", "-r", f"{fw}/.", LFS / "usr" / "lib" / "firmware"])
    return 0


def next_steps(a: Answers) -> list[str]:
    out = ["", "Ready for chapter 5. In this shell, first (new shells have it):", f"  . {ENV_FILE}",
           "Then chapters 5 to 7, about 18 SBU:", "  sol-pkg --db lfs_tools_db install cleanup --with-deps",
           "and on, from chapter 8, as docs/install-lfs-quick.md (3) or docs/install-lfs.md (8) has it."]
    later = []
    if not a.resume:
        later.append("chapter 10: in the chroot, check /etc/sol-pkg/fstab and copy it to /etc/fstab")
    if a.esp:
        # the kernel goes in /boot too, so a partition there has to be mounted before it
        before = "the kernel and GRUB" if a.esp_mount == "/boot" else "GRUB"
        later.append(f"before {before} (chapter 10): mkdir -pv $LFS{a.esp_mount} && "
                     f"mount -v {a.esp.dev.path} $LFS{a.esp_mount}")
        if a.esp_shared:
            later.append(f"{a.esp.dev.path} has another system's boot files: keep its kernels and its boot "
                         "loader's configuration, and add LFS to that rather than writing a new one")
    if a.user:
        later.append(f"after the first boot, before the desktop: useradd -m {a.user} && passwd {a.user}")
    if later:
        out += ["Later:"] + [f"  - {x}" for x in later]
    out.append("If the live system reboots: mount the data partition, and run `sol-pkg lfs start` again.")
    return out


def main(argv: list[str]) -> int:
    if any(x in ("-h", "--help") for x in argv):
        print(__doc__.rstrip())
        return 0
    unknown = [x for x in argv if x != "--dry-run"]
    if unknown:
        print(f"error: unknown argument {unknown[0]}\n\n{__doc__.rstrip()}", file=sys.stderr)
        return 2
    dry = "--dry-run" in argv
    if not dry and os.geteuid() != 0:
        print("error: sol-pkg lfs start runs as root (--dry-run doesn't need to)", file=sys.stderr)
        return 1
    p = Prompter()
    examples = ROOT / "examples"
    try:
        r = subprocess.run(LSBLK, capture_output=True, text=True)
        if r.returncode:
            raise StartError(f"lsblk failed: {r.stderr.strip()}")
        devs = read_devices(r.stdout)
        host = detect_host(devs)
        p.say(f"sol-pkg {version()}: starting LFS{' (a dry run: nothing is changed)' if dry else ''}")
        p.say(f"  booted with {'BIOS' if host.boot == 'bios' else host.boot[3:] + '-bit UEFI'}; "
              f"data partition: {host.usb or 'not found (no ' + DATA_LABEL + ' partition mounted)'}")
        if not host.live:
            p.say("  this isn't the Arch live system: prepare installs the build tools with pacman")
        if not host.network:
            p.say("  no network (no default route): prepare needs it for pacman and the sources "
                  "(iwctl connects wifi)")
        p.say()
        a = gather(p, host, devs, examples)
        files = None
        if not a.resume and not a.machine:
            cow = "8G" if host.cowspace is not None and host.cowspace < 8 * 1024 ** 3 else None
            files = make_files(a, examples, book_locales(), data_copies(host.usb), cow)
        elif a.machine:
            files = {f: (a.machine / f).read_text() for f in FILES if (a.machine / f).is_file()}
            if (why := grub_mismatch(files["lfs.toml"], host.boot)):
                p.say(f"Note: {why}; change it in lfs.toml before chapter 8")
        if files and (errors := check_files(files)):
            raise StartError("the settings files wouldn't work:\n  " + "\n  ".join(errors))
        p.say("\nThis will:")
        for ln in plan_lines(a, host, examples):
            p.say(f"  - {ln}")
        if not p.yes("Go ahead", False):
            p.say("Nothing was changed.")
            return 1
        os.umask(0o022)
        status = execute(a, host, Executor(dry, p.say, p.yes), examples, None if a.machine else files)
    except Stop:
        p.say("\nStopped: nothing was changed.")
        return 1
    except StartError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    if status == 0:
        for ln in next_steps(a):
            p.say(ln)
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
