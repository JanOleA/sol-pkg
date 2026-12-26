"""lfs_start.py (sol-pkg lfs start): the partitions it offers, the questions, the
settings files it makes from examples/ (which sol-pkg has to accept), the fstab,
and what it runs, in order. Nothing here formats, mounts or runs anything."""
import fcntl
import io
import json
import os
import sys
import tempfile
import tomllib
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "lib")]

import lfs_start as L  # noqa: E402
import system_config  # noqa: E402
from packages import load_index, read_list  # noqa: E402

EXAMPLES = ROOT / "examples"
DESKTOPS = sorted(p.name for p in EXAMPLES.iterdir() if (p / "system.toml").is_file())
G = 1024 ** 3
ESP, SWAP = "c12a7328-f81f-11d2-ba4b-00a0c93ec93b", "0657fd6d-a4ab-43c4-84e5-0933c84b4f4f"


def devices() -> list[L.Dev]:
    return [
        L.Dev("/dev/sda", "sda", 500 * G, "disk"),
        L.Dev("/dev/sda1", "sda1", G // 2, "part", "vfat", parttype=ESP, pkname="sda", uuid="AAAA-BBBB"),
        L.Dev("/dev/sda2", "sda2", 8 * G, "part", "swap", parttype=SWAP, pkname="sda", uuid="swap-uuid"),
        L.Dev("/dev/sda3", "sda3", 100 * G, "part", None, pkname="sda"),
        L.Dev("/dev/sda4", "sda4", 300 * G, "part", "ext4", pkname="sda", uuid="home-uuid"),
        L.Dev("/dev/sdb", "sdb", 32 * G, "disk"),   # the live USB drive
        L.Dev("/dev/sdb1", "sdb1", 4 * G, "part", "exfat", "Ventoy", pkname="sdb"),
        L.Dev("/dev/sdb3", "sdb3", 28 * G, "part", "ext4", L.DATA_LABEL, pkname="sdb", mountpoint="/mnt/usb"),
        L.Dev("/dev/loop0", "loop0", G, "loop", "squashfs"),
        L.Dev("/dev/zram0", "zram0", 4 * G, "disk", "swap", mountpoint="[SWAP]"),
    ]


def host(usb: Path | None = None, **kw) -> L.Host:
    nowhere = Path("/nonexistent")   # no zoneinfo etc.: the names aren't looked up
    return L.Host(**{"boot": "efi64", "usb": usb, "probe": lambda dev: False, "zoneinfo": nowhere,
                     "keymaps": nowhere, "i18n": nowhere, **kw})


def scripted(answers: list[str]) -> tuple[L.Prompter, list[str]]:
    said, it = [], iter(answers)

    def inp(prompt):
        said.append(prompt)
        try:
            return next(it)
        except StopIteration:
            raise EOFError from None
    return L.Prompter(inp, said.append), said


class TomlEdits(unittest.TestCase):
    TEXT = ('# top\n# cowspace = "8G"\n\n[settings]\ntimezone = "UTC"          # set this: the zone\n'
            '# desktop_user = "me"   # set this: your login\n\n[packages.grub]\noptions = { bios = false }\n')

    def test_in_place(self):
        t = L.set_key(self.TEXT, "settings", "timezone", "Europe/Oslo")
        self.assertIn('timezone = "Europe/Oslo"  # the zone\n', t)   # its comment stays, where it was
        t = L.set_key(t, "settings", "desktop_user", "tester")           # a commented-out one
        self.assertIn('desktop_user = "tester"   # your login\n', t)
        self.assertNotIn("set this", t)
        t = L.set_key(t, None, "cowspace", "8G")
        self.assertTrue(t.startswith('# top\ncowspace = "8G"\n'))

    def test_added(self):
        t = L.set_key(self.TEXT, "settings", "keymap", "no")         # at the end of its table
        self.assertIn('# desktop_user = "me"   # set this: your login\nkeymap = "no"\n\n[packages.grub]', t)
        t = L.set_key(t, "packages.system-setup", "options", {"dhcp-wlan": True})
        self.assertTrue(t.endswith('\n\n[packages.system-setup]\noptions = { dhcp-wlan = true }\n'))
        self.assertEqual(tomllib.loads(t)["packages"]["system-setup"]["options"], {"dhcp-wlan": True})

    def test_values_and_drop(self):
        self.assertEqual(L.toml_value(["a", 'b"c']), '["a", "b\\"c"]')
        self.assertEqual(L.toml_value({"bios": False, "efi64": True}), "{ bios = false, efi64 = true }")
        t = L.drop_table(self.TEXT, "packages.grub")
        self.assertNotIn("grub", t)
        self.assertEqual(tomllib.loads(t)["settings"], {"timezone": "UTC"})


class Files(unittest.TestCase):
    """What make_files writes, from the real examples/, has to work with sol-pkg."""

    @classmethod
    def setUpClass(cls):
        cls.install_db = {n: json.loads((ROOT / "db" / "install_db" / f).read_text())
                          for n, f in load_index(ROOT / "db" / "install_db").items()}
        cls.lfs_db = {n: json.loads((ROOT / "db" / "lfs_db" / f).read_text())
                      for n, f in load_index(ROOT / "db" / "lfs_db").items()}
        cls.locales = L.book_locales()

    def make(self, **kw) -> dict[str, str]:
        a = L.Answers(root=L.Choice(L.Dev("/dev/sda3")), **{"user": "tester", **kw})
        return L.make_files(a, EXAMPLES, self.locales, {}, None)

    def test_every_desktop_and_boot(self):
        for desktop in [None] + DESKTOPS:
            for boot in ("bios", "efi64", "efi32"):
                for wireless in (False, True):
                    with self.subTest(desktop=desktop, boot=boot, wireless=wireless):
                        files = self.make(desktop=desktop, boot=boot, wireless=wireless, skip_tests=True,
                                          locale="nb_NO.UTF-8", timezone="Europe/Oslo")
                        self.assertEqual(sorted(files), sorted(L.FILES))
                        self.assertEqual(L.check_files(files), [])
                        self.check(files, desktop, boot, wireless)

    def check(self, files, desktop, boot, wireless):
        with tempfile.TemporaryDirectory() as d:
            for name, text in files.items():
                (Path(d) / name).write_text(text)
            system = system_config.load(Path(d) / "system.toml")
            self.assertEqual(system_config.check(system, self.install_db)[0], [])
            lfs = system_config.load(Path(d) / "lfs.toml")
            self.assertEqual(system_config.check(lfs, self.lfs_db)[0], [])
            for name in ("firstboot.txt", "packages.txt"):
                self.assertEqual([n for n in read_list(Path(d) / name) if n not in self.install_db], [])
            firstboot = read_list(Path(d) / "firstboot.txt")
        self.assertEqual(system.settings["hostname"], "lfs")
        self.assertEqual(system.settings["locale"], "nb_NO.UTF-8")
        self.assertEqual(system.settings.get("desktop_user"), "tester" if desktop else None)
        self.assertTrue(system.defaults["skip_tests"])
        self.assertEqual(lfs.settings["timezone"], "Europe/Oslo")
        self.assertEqual(lfs.settings["extra_locales"], ["nb_NO.UTF-8"])   # not in the book's set
        grub = lfs.packages.get("grub", {}).get("options", {})
        self.assertEqual(grub, {} if boot == "bios" else {"bios": False, boot: True})
        self.assertEqual("efibootmgr" in firstboot, boot != "bios")
        self.assertEqual(set(L.WIFI_PACKAGES) <= set(firstboot), wireless)
        self.assertEqual(system.packages.get("system-setup", {}).get("options"),
                         {"dhcp-wlan": True} if wireless else None)
        self.assertEqual(L.grub_mismatch(files["lfs.toml"], boot), None)

    def test_a_locale_the_book_makes_isnt_extra(self):
        lfs = tomllib.loads(self.make(locale="de_DE.UTF-8")["lfs.toml"])
        self.assertNotIn("extra_locales", lfs["settings"])

    def test_host_settings(self):
        a = L.Answers(root=L.Choice(L.Dev("/dev/sda3")))
        found = {"sources_from": Path("/mnt/usb/sources"), "backup_dir": Path("/mnt/usb/backup")}
        host_toml = tomllib.loads(L.make_files(a, EXAMPLES, self.locales, found, "8G")["lfs-host.toml"])
        self.assertEqual((host_toml["cowspace"], host_toml["sources_from"], host_toml["backup_dir"]),
                         ("8G", "/mnt/usb/sources", "/mnt/usb/backup"))
        self.assertNotIn("blfs_sources_from", host_toml)

    def test_data_copies(self):
        with tempfile.TemporaryDirectory() as d:
            usb = Path(d)
            (usb / "sources").mkdir()        # empty: nothing to copy from
            (usb / "lfs-sources").mkdir()
            (usb / "lfs-sources" / "x.tar.xz").touch()
            (usb / "backup").mkdir()
            self.assertEqual(L.data_copies(usb), {"sources_from": usb / "lfs-sources", "backup_dir": usb / "backup"})

    def test_grub_mismatch(self):
        self.assertIn("builds GRUB for bios, but this machine booted with 64-bit UEFI",
                      L.grub_mismatch("[settings]\n", "efi64"))
        self.assertIsNone(L.grub_mismatch("[settings]\n", "bios"))


class Fstab(unittest.TestCase):
    def test_lfs_10_2(self):
        d = {x.path: x for x in devices()}
        parts = [("/", L.Choice(d["/dev/sda3"], "ext4")), ("/boot/efi", L.Choice(d["/dev/sda1"])),
                 ("/home", L.Choice(d["/dev/sda4"])), ("swap", L.Choice(d["/dev/sda2"]))]
        text = L.make_fstab(parts, {"/dev/sda3": "root-uuid", "/dev/sda1": "AAAA-BBBB", "/dev/sda4": "home-uuid",
                                    "/dev/sda2": None})
        rows = [ln.split() for ln in text.splitlines() if ln and not ln.startswith("#")]
        self.assertEqual(rows, [
            ["UUID=root-uuid", "/", "ext4", "defaults", "1", "1"],
            ["UUID=AAAA-BBBB", "/boot/efi", "vfat", "rw,relatime,codepage=437,iocharset=iso8859-1", "0", "2"],
            ["UUID=home-uuid", "/home", "ext4", "defaults", "1", "2"],
            ["/dev/sda2", "swap", "swap", "pri=1", "0", "0"]])   # no UUID known: the device
        text2 = L.make_fstab([("/boot", L.Choice(d["/dev/sda1"]))], {})   # vfat's options there too
        self.assertIn("rw,relatime,codepage=437,iocharset=iso8859-1  0     2", text2)
        self.assertTrue(text.startswith("# Begin /etc/fstab") and text.endswith("# End /etc/fstab\n"))


class Partitions(unittest.TestCase):
    def test_not_the_live_drive(self):
        self.assertEqual([d.path for d in L.candidates(devices())],
                         ["/dev/sda1", "/dev/sda2", "/dev/sda3", "/dev/sda4"])
        iso = [L.Dev("/dev/sdc", "sdc", type="disk"),
               L.Dev("/dev/sdc1", "sdc1", fstype="iso9660", label="ARCH_202612", pkname="sdc"),
               L.Dev("/dev/sdc2", "sdc2", pkname="sdc")]
        self.assertEqual(L.candidates(iso), [])

    def test_read_devices(self):
        text = json.dumps({"blockdevices": [{"name": "sda1", "path": "/dev/sda1", "size": 512, "type": "part",
                                             "fstype": None, "label": None, "pkname": "sda", "mountpoint": None}]})
        self.assertEqual(L.read_devices(text), [L.Dev("/dev/sda1", "sda1", 512, "part", pkname="sda")])


class Questions(unittest.TestCase):
    def test_a_new_build(self):
        with tempfile.TemporaryDirectory() as d:
            p, said = scripted([
                "sdb3",        # the data partition: not offered
                "sda3",        # no file system: formatted
                "", "",        # the EFI system partition: the one there is, at /boot/efi
                "",            # swap: the one there is
                "sda4", "",    # /home: has ext4, not formatted
                "xfce", "tester", "", "", "", "", "", "", "",
                "",            # saved to machine/ (empty)
                ""])           # prepare
            a = L.gather(p, host(Path(d)), devices(), EXAMPLES)
        self.assertIn("  sdb3 isn't one of the partitions above", said)
        self.assertIn("  /dev/sda3 has no file system: it will be formatted as ext4", said)
        self.assertEqual((a.root.dev.path, a.root.format_as), ("/dev/sda3", "ext4"))
        self.assertEqual((a.esp.dev.path, a.esp.format_as, a.esp_mount), ("/dev/sda1", None, "/boot/efi"))
        self.assertEqual((a.swap.dev.path, a.swap.format_as), ("/dev/sda2", None))
        self.assertEqual((a.home.dev.path, a.home.format_as), ("/dev/sda4", None))
        self.assertEqual((a.desktop, a.user, a.hostname, a.timezone, a.paper), ("xfce", "tester", "lfs", "UTC", "A4"))
        self.assertEqual((a.wireless, a.skip_tests, a.save, a.prepare, a.resume), (False, False, True, True, False))
        saving = said.index(f"Your answers make the settings files for {L.LFS}/etc/sol-pkg/: "
                            + ", ".join(L.FILES) + ".")   # what the next question saves
        self.assertTrue(said[saving + 1].startswith(f"Also save a copy of them in {d}/machine,"))

    def esp(self, answer: str, devs=None, **kw) -> tuple[L.Answers, list[str]]:
        a = L.Answers(root=L.Choice(L.Dev("/dev/sda3")), esp=L.Choice((devs or devices())[1], kw.pop("fmt", None)))
        p, said = scripted([answer, "/boot"])
        L.ask_esp_mount(p, host(None, **kw), a)
        return a, said

    def test_where_the_efi_partition_goes(self):
        """Another system's /boot (its kernels are on it) is suggested as /boot here too."""
        a, said = self.esp("", is_boot=lambda dev: dev == "/dev/sda1")
        self.assertEqual((a.esp_mount, a.esp_shared), ("/boot", True))
        self.assertEqual([m for m, _ in a.partitions()], ["/", "/boot"])
        a, _ = self.esp("/boot/efi", is_boot=lambda dev: True)       # the suggestion can be changed
        self.assertEqual((a.esp_mount, a.esp_shared), ("/boot/efi", True))
        a, _ = self.esp("", is_boot=lambda dev: False)               # only EFI/ on it
        self.assertEqual((a.esp_mount, a.esp_shared), ("/boot/efi", False))
        a, _ = self.esp("", is_boot=lambda dev: True, fmt="vfat")    # formatted: nothing stays on it
        self.assertEqual((a.esp_mount, a.esp_shared), ("/boot/efi", False))
        a, said = self.esp("/boot/EFI")                              # asked again
        self.assertIn("  one of: /boot/efi, /boot, /efi", said)
        self.assertEqual(a.esp_mount, "/boot")

    def test_an_efi_partition_mounted_already(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(L, "LFS", Path(d)):
            (Path(d) / "boot").mkdir()
            devs = devices()
            devs[1].mountpoint = f"{d}/boot"
            a, _ = self.esp("", devs)
            self.assertEqual((a.esp_mount, a.esp_shared), ("/boot", False))
            (Path(d) / "boot" / "vmlinuz-linux").touch()
            a, _ = self.esp("", devs)
            self.assertEqual((a.esp_mount, a.esp_shared), ("/boot", True))

    def test_boot_files(self):
        for name, shared in (("EFI", False), ("loader", False), ("vmlinuz-linux-zen", True),
                             ("initramfs-linux.img", True), ("grub", True), ("grubx64.efi", False)):
            with tempfile.TemporaryDirectory() as d:
                (Path(d) / name).mkdir()
                self.assertEqual(L.has_boot_files(Path(d)), shared, name)

    def test_checks(self):
        p, said = scripted(["sda3",            # BIOS: no EFI system partition asked for
                            "sda3", "none",    # swap
                            "none",            # /home
                            "none", "Bad_Name", "x", "", "", "en_US", "en_US.UTF-8", "A5", "letter",
                            "", "", ""])
        a = L.gather(p, host(None, boot="bios"), devices(), EXAMPLES)
        self.assertEqual(said.count("  lower case letters, digits, - and _"), 0)   # no desktop: no login asked
        self.assertIn("  /dev/sda3 is already the LFS partition", said)
        self.assertIn("  letters, digits and -, up to 63, not starting or ending with -", said)  # "Bad_Name"
        self.assertIn("  NAME.CHARSET, such as en_US.UTF-8 or nb_NO.UTF-8", said)
        self.assertIn("  A4 or letter", said)
        self.assertEqual((a.esp, a.swap, a.home, a.hostname, a.paper), (None, None, None, "x", "letter"))

    def test_zones_keymaps_and_locales_are_looked_up(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "zoneinfo" / "Europe").mkdir(parents=True)
            (d / "zoneinfo" / "Europe" / "Oslo").touch()
            (d / "keymaps" / "i386" / "qwerty").mkdir(parents=True)
            (d / "keymaps" / "i386" / "qwerty" / "no.map.gz").touch()
            (d / "locales").mkdir()
            (d / "locales" / "nb_NO").touch()
            p, said = scripted(["sda3", "none", "none", "none", "", "", "Europe/Nowhere", "Europe/Oslo",
                                "xx", "no", "nb_XX.UTF-8", "nb_NO.UTF-8", "", "", "", ""])
            a = L.gather(p, host(None, boot="bios", zoneinfo=d / "zoneinfo", keymaps=d / "keymaps",
                                 i18n=d / "locales"), devices(), EXAMPLES)
        self.assertIn(f"  no Europe/Nowhere under {d / 'zoneinfo'}", said)
        self.assertIn(f"  no keymap xx under {d / 'keymaps'}", said)
        self.assertIn(f"  glibc has no locale nb_XX ({d / 'locales'})", said)
        self.assertEqual((a.timezone, a.keymap, a.locale), ("Europe/Oslo", "no", "nb_NO.UTF-8"))

    def test_not_over_another_mounted_at_mnt_lfs(self):
        devs = devices()
        devs[4].mountpoint = str(L.LFS)   # sda4
        p, said = scripted(["sda3"])
        with self.assertRaises(L.Stop):
            L.gather(p, host(None, lfs_dev="/dev/sda4"), devs, EXAMPLES)
        self.assertIn(f"  /dev/sda4 is mounted at {L.LFS}: choose it, or unmount it first", said)
        self.assertEqual(said[-1], "The partition for LFS (/) [/dev/sda4]: ")   # asked again

    def test_not_the_partition_it_runs_from(self):
        """/usr/local/bin/sol-pkg runs the copy on the LFS partition: formatting
        that would erase the sol-pkg that runs."""
        devs = devices()
        p, said = scripted(["", "y"])      # sda4 (ext4), the one at $LFS; format it
        with tempfile.TemporaryDirectory() as d:   # not the machine's /mnt/lfs, which may hold a build
            lfs = Path(d)
            devs[4].mountpoint = str(lfs)
            with mock.patch.multiple(L, LFS=lfs, ROOT=lfs / "sources" / "sol-pkg"):
                with self.assertRaisesRegex(L.StartError, "run the one on the data partition"):
                    L.gather(p, host(None, lfs_dev="/dev/sda4"), devs, EXAMPLES)

    def test_a_build_to_go_on_with(self):
        p, said = scripted(["sda4", ""])
        a = L.gather(p, host(None, probe=lambda dev: dev == "/dev/sda4"), devices(), EXAMPLES)
        self.assertTrue(a.resume)
        self.assertEqual(a.root.format_as, None)

    def test_the_machine_files(self):
        with tempfile.TemporaryDirectory() as d:
            machine = Path(d) / L.MACHINE
            machine.mkdir()
            for f in L.NEEDED:
                (machine / f).write_text("")
            p, said = scripted(["sda3", "", "", "", "none", "", "", ""])
            a = L.gather(p, host(Path(d)), devices(), EXAMPLES)
        self.assertEqual(a.machine, machine)
        self.assertIsNone(a.desktop)   # nothing more asked

    def test_end_of_input_stops(self):
        p, _ = scripted(["sda3"])
        with self.assertRaises(L.Stop):
            L.gather(p, host(None), devices(), EXAMPLES)


class Recorder(L.Executor):
    def __init__(self, prepare_status=0):
        super().__init__(dry=True, say=lambda s: None)
        self.done, self.prepare_status = [], prepare_status

    def run(self, argv, env=None, check=True):
        argv = [str(a) for a in argv]
        self.done.append(argv)
        return self.prepare_status if argv[1:] == ["lfs", "prepare"] else 0

    def output(self, argv):
        return f"uuid-of-{argv[-1]}"

    def write(self, path, text, mode=0o644):
        self.done.append(["write", str(path), text])

    def add_line(self, path, line):
        self.done.append(["add", str(path), line])


class Execute(unittest.TestCase):
    def answers(self, **kw) -> L.Answers:
        d = {x.path: x for x in devices()}
        return L.Answers(root=L.Choice(d["/dev/sda3"], "ext4"), esp=L.Choice(d["/dev/sda1"]),
                         swap=L.Choice(d["/dev/sda2"], "swap"), **kw)

    def test_in_order(self):
        with tempfile.TemporaryDirectory() as d:
            usb = Path(d)
            (usb / "firmware").mkdir()
            (usb / "firmware" / "fw.bin").touch()
            ex = Recorder()
            a = self.answers(save=True)
            files = {"lfs.toml": "x"}
            self.assertEqual(L.execute(a, host(usb), ex, EXAMPLES, files), 0)
        cmds = [c[0] if c[0] not in ("write", "add") else f"{c[0]} {c[1]}" for c in ex.done]
        self.assertEqual(cmds[:6], ["mkfs.ext4", "mkswap", "mkdir", "mount", "rm", "mkdir"])
        self.assertEqual(ex.done[0], ["mkfs.ext4", "-F", "/dev/sda3"])
        self.assertEqual(ex.done[3], ["mount", "-v", "/dev/sda3", str(L.LFS)])
        self.assertIn(f"write {L.LFS}/etc/sol-pkg/lfs.toml", cmds)
        self.assertIn(f"write {usb}/machine/lfs.toml", cmds)
        fstab = next(c[2] for c in ex.done if c[:2] == ["write", f"{L.LFS}/etc/sol-pkg/fstab"])
        self.assertIn("UUID=uuid-of-/dev/sda3", fstab)
        self.assertIn(f"write {L.WRAPPER}", cmds)
        self.assertEqual(cmds.index(f"write {L.WRAPPER}") < cmds.index(f"{L.LFS}/sources/sol-pkg/lib/sol-pkg"),
                         True)
        self.assertEqual(ex.done[-1][0:2], ["cp", "-r"])   # the firmware, after prepare

    def mounted(self, root_format: str | None) -> L.Answers:
        root = L.Dev("/dev/sda3", "sda3", 100 * G, "part", "ext4", pkname="sda", mountpoint=str(L.LFS))
        home = L.Dev("/dev/sda4", "sda4", 300 * G, "part", "ext4", pkname="sda", mountpoint=f"{L.LFS}/home")
        return L.Answers(root=L.Choice(root, root_format), home=L.Choice(home, "ext4"), prepare=False)

    def test_formats_what_is_mounted(self):
        """mkfs refuses a mounted file system, and the partition at /mnt/lfs is the
        one it suggests: unmounted first (with what is under it), mounted again after."""
        ex, a = Recorder(), self.mounted("ext4")
        L.execute(a, host(None, lfs_dev="/dev/sda3"), ex, EXAMPLES, {})
        self.assertEqual(ex.done[:5], [["umount", "-Rv", str(L.LFS)], ["mkfs.ext4", "-F", "/dev/sda3"],
                                       ["mkfs.ext4", "-F", "/dev/sda4"], ["mkdir", "-pv", str(L.LFS)],
                                       ["mount", "-v", "/dev/sda3", str(L.LFS)]])
        plan = L.plan_lines(a, host(None, lfs_dev="/dev/sda3"), EXAMPLES)
        self.assertEqual(plan[0], f"unmount {L.LFS}, and what is mounted under it, to format it")
        self.assertIn(f"mount /dev/sda3 at {L.LFS}", plan)

    def test_unmounts_only_what_it_formats(self):
        ex = Recorder()
        L.execute(self.mounted(None), host(None, lfs_dev="/dev/sda3"), ex, EXAMPLES, {})
        self.assertEqual(ex.done[:2], [["umount", "-Rv", f"{L.LFS}/home"], ["mkfs.ext4", "-F", "/dev/sda4"]])
        self.assertNotIn("mount", [c[0] for c in ex.done])   # / stays mounted

    def test_going_on(self):
        ex = Recorder(prepare_status=1)
        a = L.Answers(root=L.Choice(devices()[3]), resume=True)
        self.assertEqual(L.execute(a, host(None), ex, EXAMPLES, None), 1)   # prepare failed: it says so
        cmds = [c[0] for c in ex.done]
        self.assertNotIn("mkfs.ext4", cmds)
        self.assertFalse(any(c[0] == "write" and "/etc/sol-pkg/" in c[1] for c in ex.done))  # settings kept
        self.assertEqual(ex.done[-1], [f"{L.LFS}/sources/sol-pkg/lib/sol-pkg", "lfs", "prepare"])

    def test_writes_no_file_through_a_link(self):
        """/usr/local/bin/sol-pkg may be the docs' link to a checkout's lib/sol-pkg."""
        with tempfile.TemporaryDirectory() as d:
            target, link = Path(d) / "sol-pkg", Path(d) / "link"
            target.write_text("the real one")
            link.symlink_to(target)
            L.Executor(dry=False, say=lambda s: None).write(link, "wrapper", 0o755)
            self.assertEqual((target.read_text(), link.read_text(), link.is_symlink()),
                             ("the real one", "wrapper", False))

    def test_next_steps(self):
        text = "\n".join(L.next_steps(self.answers(user="tester")))
        self.assertIn("sol-pkg --db lfs_tools_db install cleanup --with-deps", text)
        self.assertIn("mount -v /dev/sda1 $LFS/boot/efi", text)
        self.assertIn("useradd -m tester", text)
        self.assertNotIn("another system's boot files", text)
        text = "\n".join(L.next_steps(self.answers(esp_mount="/boot", esp_shared=True)))
        self.assertIn("before the kernel and GRUB (chapter 10): mkdir -pv $LFS/boot && "
                      "mount -v /dev/sda1 $LFS/boot\n", text)
        self.assertIn("/dev/sda1 has another system's boot files", text)


class CopyOnRerun(unittest.TestCase):
    """A rerun replaces $LFS/sources/sol-pkg when the data partition's sol-pkg is
    newer (a release, or a fix put there since), and otherwise keeps it."""

    def make(self, root: Path, version: str, when: int) -> Path:
        for name in ("lib/sol-pkg", "lib/VERSION", "db/install_db/a/x.json"):
            self.touch(root / name, when, version if name == "lib/VERSION" else "")
        return root

    def touch(self, path: Path, when: int, text: str = "") -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        os.utime(path, (when, when))

    def test_none_there(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(L.copy_is_older(self.make(Path(d) / "src", "0.5.2", 1000), Path(d) / "dest"),
                             "there is none")

    def test_the_higher_version_wins(self):
        with tempfile.TemporaryDirectory() as d:
            src, dest = Path(d) / "src", Path(d) / "dest"
            self.make(src, "0.5.3", 1000)
            self.make(dest, "0.5.2 (git c0e7c05)", 2000)   # an installed copy's VERSION; later files
            self.assertEqual(L.copy_is_older(src, dest), "it is 0.5.2")
            self.make(dest, "0.10.0", 500)
            self.assertIsNone(L.copy_is_older(src, dest))

    def test_the_same_version_changed_since(self):
        with tempfile.TemporaryDirectory() as d:
            src, dest = self.make(Path(d) / "src", "0.5.2", 1000), self.make(Path(d) / "dest", "0.5.2", 1000)
            self.assertIsNone(L.copy_is_older(src, dest))
            self.touch(src / "lib" / "__pycache__" / "x.pyc", 5000)   # running it writes these
            self.touch(src / "dev" / "x.py", 5000)
            self.assertIsNone(L.copy_is_older(src, dest))
            self.touch(src / "lib" / "lfs_host.py", 2000)              # a fix
            self.assertEqual(L.copy_is_older(src, dest), "this one has changes it hasn't")
            self.touch(dest / "lib" / "lfs_host.py", 3000)             # edited in the copy: kept
            self.assertIsNone(L.copy_is_older(src, dest))

    def run_rerun(self, d: Path, dest_version: str) -> tuple[list, list]:
        src = self.make(d / "src", "0.5.2", 1000)
        self.make(d / "lfs" / "sources" / "sol-pkg", dest_version, 1000)
        ex, said = Recorder(), []
        ex.say = said.append
        a = L.Answers(root=L.Choice(devices()[3]), resume=True)
        with mock.patch.multiple(L, LFS=d / "lfs", ROOT=src, LIB=src / "lib"):
            L.execute(a, host(None, lfs_dev="/dev/sda3"), ex, EXAMPLES, None)
        return [c[0] for c in ex.done], said

    def test_a_rerun_replaces_an_older_copy(self):
        with tempfile.TemporaryDirectory() as d:
            cmds, said = self.run_rerun(Path(d), "0.5.1")
        self.assertEqual(cmds[:3], ["rm", "mkdir", "cp"])
        self.assertIn("with 0.5.2: it is 0.5.1", said[0])

    def test_a_rerun_keeps_a_copy_as_new(self):
        with tempfile.TemporaryDirectory() as d:
            cmds, said = self.run_rerun(Path(d), "0.5.2")
        self.assertNotIn("cp", cmds)
        self.assertIn("Keeping the sol-pkg", said[0])


class RerunWithBuildsWaiting(unittest.TestCase):
    """A rerun doesn't replace the copy under an install running from it, and asks
    first when builds are waiting for --resume whose package files the newer
    sol-pkg changes (plasma-all: new steps, so --resume refused and it started over)."""

    def package(self, root: Path, steps: list[str], version: str) -> None:
        (root / "lib").mkdir(parents=True, exist_ok=True)
        (root / "lib" / "sol-pkg").write_text("")
        (root / "lib" / "VERSION").write_text(version)
        path = root / "db" / "install_db" / "kde-plasma" / "plasma-all.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"meta": {"version": "6.7.4"}, "installation": steps}))

    def setup(self, d: Path, paused: bool = True) -> tuple[Path, Path, Path]:
        src, lfs = d / "src", d / "lfs"
        dest = lfs / "sources" / "sol-pkg"
        self.package(src, ["user: make", "user: sed -i x y", "root: make install"], "0.5.3")
        self.package(dest, ["user: make", "root: make install"], "0.5.2")
        if paused:
            state = lfs / "blfs_sources" / ".state" / "plasma-all-6.7.4"
            state.mkdir(parents=True)
            (state / "progress.json").write_text("{}")
        return src, dest, lfs

    def rerun(self, src: Path, lfs: Path, answer: bool) -> tuple[list, list, list]:
        ex, said, asked = Recorder(), [], []
        ex.say = said.append
        ex.yes = lambda q, default: asked.append((q, default)) or answer
        a = L.Answers(root=L.Choice(devices()[3]), resume=True)
        with mock.patch.multiple(L, LFS=lfs, ROOT=src, LIB=src / "lib"):
            L.execute(a, host(None, lfs_dev="/dev/sda3"), ex, EXAMPLES, None)
        return [c[0] for c in ex.done], said, asked

    def test_paused_builds_changed(self):
        with tempfile.TemporaryDirectory() as d:
            src, dest, lfs = self.setup(Path(d))
            self.assertEqual(L.paused_builds_changed(src, dest, lfs), ["plasma-all-6.7.4"])
            self.package(src, ["user: make", "root: make install"], "0.5.3")   # the same file
            self.assertEqual(L.paused_builds_changed(src, dest, lfs), [])

    def test_asks_and_keeps_the_copy(self):
        with tempfile.TemporaryDirectory() as d:
            src, _, lfs = self.setup(Path(d))
            cmds, said, asked = self.rerun(src, lfs, answer=False)
        self.assertNotIn("cp", cmds)
        self.assertEqual(len(asked), 1)
        self.assertFalse(asked[0][1])   # the default: keep it
        self.assertIn("waiting for --resume: plasma-all-6.7.4", said[0])

    def test_replaces_it_if_you_say_so(self):
        with tempfile.TemporaryDirectory() as d:
            src, _, lfs = self.setup(Path(d))
            cmds, _, _ = self.rerun(src, lfs, answer=True)
        self.assertEqual(cmds[:3], ["rm", "mkdir", "cp"])

    def test_nothing_waiting_nothing_asked(self):
        with tempfile.TemporaryDirectory() as d:
            src, _, lfs = self.setup(Path(d), paused=False)
            cmds, _, asked = self.rerun(src, lfs, answer=False)
        self.assertEqual((cmds[:3], asked), (["rm", "mkdir", "cp"], []))

    def test_not_under_a_running_install(self):
        with tempfile.TemporaryDirectory() as d:
            src, _, lfs = self.setup(Path(d))
            lock = lfs / "var" / "lib" / "sol-pkg" / "runner.lock"
            lock.parent.mkdir(parents=True)
            lock.write_text("pid 123: install plasma-all\n")
            self.assertIsNone(L.install_running(lfs))   # nobody holds it
            with lock.open() as held:
                fcntl.flock(held, fcntl.LOCK_EX)
                self.assertEqual(L.install_running(lfs), "pid 123: install plasma-all")
                cmds, said, asked = self.rerun(src, lfs, answer=True)
        self.assertNotIn("rm", cmds)
        self.assertEqual(asked, [])
        self.assertIn("an install is running from it (pid 123: install plasma-all)", said[0])


class Command(unittest.TestCase):
    def run_(self, *args):
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(out):
            return L.main(list(args)), out.getvalue()

    def test_usage(self):
        self.assertEqual(self.run_("--help")[0], 0)
        self.assertEqual(self.run_("--nope")[0], 2)
        with mock.patch.object(L.os, "geteuid", return_value=1000):
            code, out = self.run_()
        self.assertEqual(code, 1)
        self.assertIn("runs as root", out)


if __name__ == "__main__":
    unittest.main()
