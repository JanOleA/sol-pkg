"""lfs_host.py (sol-pkg lfs check|prepare): the host for LFS chapters 5 to 7, on a
temporary $LFS, with the commands that need root (useradd, chown, pacman, mount)
recorded instead of run."""
import hashlib
import io
import json
import os
import pwd
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "lib")]

import lfs_host as lh  # noqa: E402
import settings  # noqa: E402


def item(name: str, contents: bytes) -> dict:
    """A download item for name, whose file has these contents."""
    return {"urls": [f"https://example.org/{name}"], "sums": {"md5sum": hashlib.md5(contents).hexdigest()}}


class FakeHost(lh.Host):
    def __init__(self, *a, home: Path, uid: int, **kw):
        super().__init__(*a, **kw)
        self.commands, self.chowned = [], []
        self.home, self.uid, self.user = home, uid, None
        self.errors = []  # what version-check.sh reports, in turn
        self.owners = {}  # path -> uid, where it isn't the file's own (root's)
        self.remote, self.fetched = {}, []  # what the mirrors have (name -> contents); what was downloaded
        self.not_installed = set()  # for pacman -Q

    def run(self, argv, **kw):
        self.commands.append(argv)
        if argv[:2] == ["pacman", "-Q"] and argv[2] in self.not_installed:
            return subprocess.CompletedProcess(argv, 1, "", "")
        if argv[0] == "useradd":
            self.user = pwd.struct_passwd(("lfs", "x", self.uid, self.uid, "", str(self.home), "/bin/bash"))
            self.home.mkdir(exist_ok=True)
        return subprocess.CompletedProcess(argv, 0, "", "")

    def chown(self, path, uid, gid):
        self.chowned.append((Path(path), uid))

    def lfs_user(self):
        return self.user

    def owner(self, path):
        return self.owners.get(Path(path), Path(path).stat().st_uid)

    def fetch(self, item, dest_dir):
        name = Path(item["urls"][0]).name
        if name not in self.remote:
            return False
        (dest_dir / name).write_bytes(self.remote[name])
        self.fetched.append(name)
        return True

    def version_check(self):
        return self.errors.pop(0) if self.errors else []


class Prepare(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.lfs = d / "lfs"
        self.lfs.mkdir(mode=0o755)
        self.origin = d / "usb"
        self.origin.mkdir()
        (d / "profile.sh").write_text("LFS_TGT=x\nexport LFS LFS_TGT\n")
        self.override = settings.override(lfs_dir=self.lfs, sources_dir=self.lfs / "sources",
                                          state_dir=self.lfs / "sources" / ".tools", profile=d / "profile.sh")
        self.override.__enter__()
        self.bashrc = d / "bash.bashrc"
        self.bashrc.write_text("# arch\n")
        self.home = d / "home-lfs"
        self.mounted = mock.patch.object(lh.os.path, "ismount", lambda p: Path(p) == self.lfs)
        self.mounted.start()
        self.sources = {}  # name -> (contents, needed)

    def tearDown(self):
        self.mounted.stop()
        self.override.__exit__(None, None, None)
        self.tmp.cleanup()

    def host(self, dry=False, **cfg):
        h = FakeHost({**lh.DEFAULTS, "lfs_uid": os.getuid(), "sources_from": str(self.origin), **cfg},
                     settings.get(), dry, home=self.home, uid=cfg.get("lfs_uid", os.getuid()))
        h.bash_bashrc = self.bashrc
        h.wanted_sources = lambda: {n: (item(n, c), needed) for n, (c, needed) in self.sources.items()}
        return h

    def go(self, h) -> tuple[int, str]:
        out = io.StringIO()
        with redirect_stdout(out), mock.patch.object(lh.Host, "check_lfs", lambda self: None):
            status = h.prepare()
        return status, out.getvalue()

    def test_check_changes_nothing(self):
        self.sources = {"a-1.tar.xz": (b"a", True)}
        (self.origin / "a-1.tar.xz").write_bytes(b"a")
        h = self.host(dry=True)
        status, out = self.go(h)
        self.assertEqual(status, 1)
        self.assertIn("would mv", out)
        self.assertTrue(any("useradd" in p for p in h.problems))
        self.assertTrue(any("copy 1 sources" in p for p in h.problems))
        self.assertEqual((h.commands, h.chowned), ([], []))
        self.assertEqual(sorted(p.name for p in self.lfs.iterdir()), [])
        self.assertTrue(self.bashrc.exists())

    def test_prepare_then_again(self):
        self.sources = {"a-1.tar.xz": (b"a", True), "a-doc.tar.xz": (b"d", False)}
        (self.origin / "a-1.tar.xz").write_bytes(b"a")
        h = self.host()
        status, out = self.go(h)
        self.assertEqual(status, 0, out)
        self.assertFalse(self.bashrc.exists())
        self.assertTrue(self.bashrc.with_name("bash.bashrc.NOUSE").exists())
        uid = str(os.getuid())
        self.assertIn(["groupadd", "-g", uid, "lfs"], h.commands)
        self.assertIn(["useradd", "-s", "/bin/bash", "-g", "lfs", "-u", uid, "-m", "-k", "/dev/null", "lfs"],
                      h.commands)
        bashrc = (self.home / ".bashrc").read_text()
        self.assertIn(f"LFS={self.lfs}\nLFS_TGT=x\nexport LFS LFS_TGT\nexport MAKEFLAGS=-j$(nproc)\n", bashrc)
        self.assertTrue((self.home / ".bash_profile").read_text().startswith("exec env -i HOME=$HOME"))
        for d in ("etc", "var", "usr/bin", "usr/lib", "usr/sbin", "tools"):
            self.assertTrue((self.lfs / d).is_dir(), d)
        self.assertEqual(os.readlink(self.lfs / "bin"), "usr/bin")
        self.assertEqual((self.lfs / "sources").stat().st_mode & 0o1777, 0o1777)
        self.assertEqual((self.lfs / "sources" / "a-1.tar.xz").read_bytes(), b"a")
        self.assertFalse((self.lfs / "sources" / "a-doc.tar.xz").exists())  # only for an option: not needed
        self.assertEqual(json.loads((self.lfs / "sources" / ".tools" / "installed.json").read_text()),
                         {"installed_groups": [], "installed_packages": {}})
        # after a reboot of the live ISO: only what was lost is done again
        self.bashrc.write_text("# arch\n")
        h = self.host()
        h.user = pwd.struct_passwd(("lfs", "x", os.getuid(), os.getuid(), "", str(self.home), "/bin/bash"))
        status, out = self.go(h)
        self.assertEqual(status, 0)
        self.assertEqual([line for line in out.splitlines() if line.startswith("  do")],
                         [f"  do    mv {self.bashrc} {self.bashrc}.NOUSE (4.4)"])
        self.assertEqual(h.commands, [])

    def test_ownership_until_changingowner(self):
        h = self.host(lfs_uid=4242)
        self.go(h)
        owned = {p.relative_to(self.lfs).as_posix() for p, uid in h.chowned if uid == 4242 and p.is_dir()}
        self.assertTrue({"usr", "usr/bin", "var", "etc", "tools"} <= owned, owned)
        self.assertNotIn("sources", owned)
        # files of another uid (lfs before a reboot, with another uid): say so
        h = self.host(lfs_uid=4343)
        h.user = pwd.struct_passwd(("lfs", "x", 4343, 4343, "", str(self.home), "/bin/bash"))
        if os.getuid() != 0:
            with self.assertRaisesRegex(lh.PrepareError, f"belongs to uid {os.getuid()}"):
                self.go(h)
        # chapter 7 gave $LFS to root: prepare leaves it
        state = self.lfs / "sources" / ".tools" / "installed.json"
        state.write_text(json.dumps({"installed_groups": [], "installed_packages": {
            "changingowner": {"version": "13.1"}}}))
        h = self.host(lfs_uid=4343)
        h.user = pwd.struct_passwd(("lfs", "x", 4343, 4343, "", str(self.home), "/bin/bash"))
        status, out = self.go(h)
        self.assertIn("changingowner (chapter 7) gave $LFS to root", out)
        self.assertEqual([c for c in h.chowned if c[1] == 4343 and c[0].is_dir()], [])

    def test_changingowner_by_hand(self):
        # its script (or the book's command) leaves no record: chapter 6's bash is root's then
        bash = self.lfs / "usr/bin/bash"
        bash.parent.mkdir(parents=True)
        bash.write_text("")
        h = self.host()
        h.owners[bash] = os.getuid()  # still lfs's: chapters 5 and 6
        status, out = self.go(h)
        self.assertNotIn("gave $LFS to root", out)
        self.assertIn("chown lfs", out)
        h = self.host()
        h.owners[bash] = 0
        status, out = self.go(h)
        self.assertIn("changingowner (chapter 7) gave $LFS to root", out)

    def test_sources(self):
        self.sources = {"a-1.tar.xz": (b"a", True), "b-2.patch": (b"b", True)}
        (self.lfs / "sources").mkdir(mode=0o1777)
        (self.lfs / "sources").chmod(0o1777)
        (self.lfs / "sources" / "a-1.tar.xz").write_bytes(b"truncated")  # a broken download
        (self.origin / "a-1.tar.xz").write_bytes(b"a")
        h = self.host()
        with self.assertRaisesRegex(lh.PrepareError, "1 sources could not be downloaded: b-2.patch"):
            self.go(h)
        # neither here nor on the media: downloaded (3.1's wget)
        h = self.host()
        h.remote = {"b-2.patch": b"b"}
        status, out = self.go(h)
        self.assertEqual(status, 0, out)
        self.assertEqual(h.fetched, ["b-2.patch"])
        self.assertEqual((self.lfs / "sources" / "a-1.tar.xz").read_bytes(), b"a")
        # a broken download with no copy on the media: downloaded again
        (self.lfs / "sources" / "b-2.patch").write_bytes(b"trunc")
        h = self.host(sources_from=None)
        h.remote = {"b-2.patch": b"b"}
        self.go(h)
        self.assertEqual((self.lfs / "sources" / "b-2.patch").read_bytes(), b"b")
        # check only says so
        (self.lfs / "sources" / "b-2.patch").unlink()
        h = self.host(dry=True)
        h.remote = {"b-2.patch": b"b"}
        status, out = self.go(h)
        self.assertIn("would download 1 sources", out)
        self.assertEqual(h.fetched, [])
        # a wrong file on the media is not copied
        self.sources["c-3.tar.xz"] = (b"c", True)
        (self.origin / "c-3.tar.xz").write_bytes(b"not c")
        with self.assertRaisesRegex(lh.PrepareError, "c-3.tar.xz.*checksum"):
            self.go(self.host())

    def test_host_tools(self):
        h = self.host()
        h.errors = [["ERROR: Cannot find bison (Bison)"], []]
        with mock.patch.object(lh.shutil, "which", return_value="/usr/bin/pacman"):
            status, out = self.go(h)
        self.assertEqual(status, 0, out)
        # the live ISO has no package databases: -y fetches them first; and the keyring
        # comes before the packages signed with keys an older ISO lacks
        installs = [c for c in h.commands if c[0] == "pacman" and c[1].startswith("-S")]
        self.assertEqual(installs, [["pacman", "-Sy", "--needed", "--noconfirm", "archlinux-keyring"],
                                    ["pacman", "-S", "--needed", "--noconfirm", "base-devel"]])
        h = self.host()
        h.errors, h.not_installed = [["ERROR: Cannot find bison (Bison)"], []], {"archlinux-keyring"}
        with mock.patch.object(lh.shutil, "which", return_value="/usr/bin/pacman"):
            self.go(h)
        self.assertEqual([c for c in h.commands if c[0] == "pacman" and c[1].startswith("-S")],
                         [["pacman", "-Sy", "--needed", "--noconfirm", "base-devel"]])
        h = self.host(host_packages=["base-devel", "python"])
        h.errors = [["ERROR: Cannot find bison (Bison)"], ["ERROR: Cannot find bison (Bison)"]]
        with mock.patch.object(lh.shutil, "which", return_value="/usr/bin/pacman"), \
                self.assertRaisesRegex(lh.PrepareError, "still finds errors"):
            self.go(h)

    def test_the_lfs_directory(self):
        h = self.host()
        with redirect_stdout(io.StringIO()):
            h.check_lfs()  # mounted (faked), but not root's: chown and chmod
        self.assertIn((self.lfs, 0), h.chowned)
        with mock.patch.object(lh, "mount_options", return_value={"rw", "nosuid"}), redirect_stdout(io.StringIO()), \
                self.assertRaisesRegex(lh.PrepareError, "nosuid"):
            h.check_lfs()
        h.lfs = self.lfs / "etc"
        with self.assertRaisesRegex(lh.PrepareError, "not a mount point"), redirect_stdout(io.StringIO()):
            h.check_lfs()

    def test_cowspace(self):
        h = self.host(cowspace="8G")
        h.cowspace = self.lfs  # "mounted"
        small = mock.Mock(f_blocks=256, f_frsize=1024 ** 2)  # the live ISO's 256 MB
        with mock.patch.object(lh.os, "statvfs", return_value=small), redirect_stdout(io.StringIO()):
            h.check_cowspace()
        self.assertEqual(h.commands, [["mount", "-o", "remount,size=8G", str(self.lfs)]])
        h = self.host(cowspace="8G")
        h.cowspace = self.lfs
        with mock.patch.object(lh.os, "statvfs", return_value=mock.Mock(f_blocks=8 * 1024, f_frsize=1024 ** 2)), \
                redirect_stdout(io.StringIO()):
            h.check_cowspace()
        self.assertEqual(h.commands, [])
        h = self.host()  # no cowspace set, or not the live ISO: nothing
        h.cowspace = self.lfs
        with redirect_stdout(io.StringIO()):
            h.check_cowspace()
        self.assertEqual(h.commands, [])

    def test_config(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "lfs-host.toml"
            p.write_text('lfs_uid = 2000\ncowspace = "6G"\n')
            cfg, path = lh.load_host_config(p)
            self.assertEqual((cfg["lfs_uid"], cfg["cowspace"], cfg["host_packages"], path),
                             (2000, "6G", ["base-devel"], p))
            for text, msg in (('lfs = 1\n', "unknown key 'lfs'"), ('lfs_uid = "x"\n', "'lfs_uid' must be"),
                              ('cowspace = "6 GB"\n', "cowspace must look like")):
                p.write_text(text)
                with self.subTest(text=text), self.assertRaisesRegex(lh.PrepareError, msg):
                    lh.load_host_config(p)
        self.assertEqual(lh.size_bytes("6G"), 6 * 1024 ** 3)

    def test_the_databases_sources(self):
        # the real lfs_tools_db and lfs_db: the book's tarballs and patches, once each
        with settings.override(db_dir=ROOT / "db"):
            wanted = lh.Host({**lh.DEFAULTS}, settings.get(), True).wanted_sources()
        self.assertIn("glibc-2.44.tar.xz", wanted)
        self.assertTrue(any(n.startswith("binutils-") for n in wanted))
        self.assertTrue(any(n.endswith(".patch") for n in wanted))
        self.assertTrue(all(item["sums"].get("md5sum") and item["urls"] for item, _ in wanted.values()))


    def test_firstboot(self):
        # the BLFS sources for after chapter 8, in the finished system's sources_dir in $LFS
        d = Path(self.tmp.name)
        listed = d / "firstboot.txt"
        listed.write_text("iw  # wifi\n")
        blfs, dest = d / "usb-blfs", self.lfs / "blfs_sources"
        blfs.mkdir()
        (blfs / "iw-6.tar.xz").write_bytes(b"iw")
        wanted = {n: (item(n, c), True) for n, c in
                  (("iw-6.tar.xz", b"iw"), ("libnl-3.tar.gz", b"nl"))}
        planned = []
        def plan(names, lfs):
            planned.append((names, lfs))
            return "install_db", wanted, dest, ["libnl", "iw"]
        with mock.patch.object(lh, "firstboot_sources", plan):
            status, out = self.go(self.host(firstboot=str(listed), blfs_sources_from=str(blfs)))
        self.assertEqual(status, 0, out)  # a missing one is only a warning: it isn't needed for a while
        self.assertEqual(planned, [(["iw"], self.lfs)])
        self.assertEqual((dest / "iw-6.tar.xz").read_bytes(), b"iw")
        self.assertIn("1 sources could not be downloaded: libnl-3.tar.gz", out)
        self.assertIn("2 packages of install_db", out)
        status, out = self.go(self.host())
        self.assertIn("no firstboot list", out)
        with self.assertRaisesRegex(lh.PrepareError, "does not exist"):
            self.go(self.host(firstboot=str(d / "nothing.txt")))

    def test_firstboot_next_to_the_config(self):
        conf = Path(self.tmp.name) / "lfs-host.toml"
        conf.write_text('firstboot = "firstboot.txt"\n')
        self.assertEqual(lh.load_host_config(conf)[0]["firstboot"], str(Path(self.tmp.name) / "firstboot.txt"))
        self.assertEqual(lh.in_lfs(self.lfs / "etc/sol-pkg/firstboot.txt", self.lfs),
                         Path("/etc/sol-pkg/firstboot.txt"))
        self.assertIsNone(lh.in_lfs(conf, self.lfs))


class FirstbootPlan(unittest.TestCase):
    """firstboot_sources: planned as the finished system will plan it, with its own
    settings (the default database) and the install records in $LFS."""

    def setUp(self):
        from tests.test_deps import pkg
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        d = Path(self.tmp.name)
        self.lfs = d / "lfs"
        conf = self.lfs / "etc/sol-pkg"
        conf.mkdir(parents=True)
        (conf / "sol-pkg.toml").write_text(f'db_dir = "{d / "dbs"}"\nsources_dir = "/blfs_sources"\n')
        (conf / "system.toml").write_text("")
        cat = d / "dbs/install_db/net"
        cat.mkdir(parents=True)
        def write(name, data, url, docs=None):
            data["download"] = [{"urls": [url], "sums": {"md5sum": "0" * 32}}]
            if docs:
                data["download"].append({"urls": [docs], "sums": {"md5sum": "1" * 32}, "option": "docs"})
                data["options"] = {"docs": {"description": "docs", "default": False}}
            (cat / f"{name}.json").write_text(json.dumps(data))
        write("iw", pkg(required=["libnl"]), "https://example.org/iw-{version}.tar.xz",
              docs="https://example.org/iw-docs-{version}.tar.xz")
        write("libnl", pkg(version="3"), "https://example.org/libnl-{version}.tar.gz")
        env = mock.patch.dict(os.environ, {"SOL_PKG_SETTINGS": str(conf / "sol-pkg.toml"),
                                           "SOL_PKG_DB": "lfs_tools_db"})
        env.start()
        self.addCleanup(env.stop)

    def test_plan(self):
        db, wanted, dest, order = lh.firstboot_sources(["iw"], self.lfs)
        self.assertEqual((db, order, dest), ("install_db", ["libnl", "iw"], self.lfs / "blfs_sources"))
        self.assertEqual(sorted(wanted), ["iw-1.0.tar.xz", "libnl-3.tar.gz"])  # not the docs: off

    def test_what_is_installed_in_lfs(self):
        records = self.lfs / "var/lib/sol-pkg/installed.json"
        records.parent.mkdir(parents=True)
        records.write_text(json.dumps({"installed_groups": [], "installed_packages": {
            "libnl": {"version": "3", "installed": {"date": "2026-01-01"}}}}))
        self.assertEqual(lh.firstboot_sources(["iw"], self.lfs)[3], ["iw"])

    def test_unknown(self):
        with self.assertRaisesRegex(lh.PrepareError, "not in install_db: wifi"):
            lh.firstboot_sources(["iw", "wifi"], self.lfs)


class FakeChroot(lh.Chroot):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.mounts, self.commands, self.execd, self.usr_owner, self.busy = set(), [], None, 0, set()
        self.lfs_mounted = True

    def run(self, argv, **kw):
        self.commands.append(argv)
        if argv[0] == "mount":
            self.mounts.add(Path(argv[-1]))
        if argv[0] == "umount":
            if Path(argv[1]) in self.busy:
                return subprocess.CompletedProcess(argv, 32)
            self.mounts.discard(Path(argv[1]))
        if argv[0] == "tar":
            Path(argv[2]).write_bytes(b"xz")
        return subprocess.CompletedProcess(argv, 0)

    def ismount(self, path):
        return (Path(path) == self.lfs and self.lfs_mounted) or Path(path) in self.mounts

    def exec(self, argv, env):
        self.execd = argv

    def owner(self, path):
        return self.usr_owner


class TheChroot(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        self.lfs = self.d / "lfs"
        (self.lfs / "usr/bin").mkdir(parents=True)
        (self.lfs / "usr/bin/bash").write_text("")
        (self.lfs / "dev").mkdir()
        self.c = FakeChroot(self.lfs, {**lh.DEFAULTS, "backup_dir": str(self.d)})

    def tearDown(self):
        self.tmp.cleanup()

    def test_mount_and_umount(self):
        with redirect_stdout(io.StringIO()):
            self.c.mount()
        lfs = str(self.lfs)
        self.assertEqual(self.c.commands, [
            ["mount", "-v", "--bind", "/dev", f"{lfs}/dev"],
            ["mount", "-v", "-t", "devpts", "devpts", "-o", "gid=5,mode=0620", f"{lfs}/dev/pts"],
            ["mount", "-v", "-t", "proc", "proc", f"{lfs}/proc"],
            ["mount", "-v", "-t", "sysfs", "sysfs", f"{lfs}/sys"],
            ["mount", "-v", "-t", "tmpfs", "tmpfs", f"{lfs}/run"],
            ["mount", "-vt", "tmpfs", "-o", "nosuid,nodev", "tmpfs", f"{lfs}/dev/shm"]])
        self.assertTrue(all((self.lfs / d).is_dir() for d in ("proc", "sys", "run")))
        self.c.commands.clear()
        with redirect_stdout(io.StringIO()):
            self.c.mount()  # again: all there
        self.assertEqual(self.c.commands, [])
        self.c.busy = {self.lfs / "dev"}
        with self.assertRaisesRegex(lh.PrepareError, "busy"):
            self.c.umount()
        self.c.busy = set()
        self.c.umount()
        undone = [Path(a[1]).relative_to(self.lfs).as_posix() for a in self.c.commands if a[0] == "umount"]
        self.assertEqual(undone[0], "dev/shm")
        self.assertEqual(undone[-1], "dev")  # after dev/pts
        self.assertEqual(self.c.mounts, set())

    def test_only_after_changingowner(self):
        self.c.usr_owner = 1001
        with self.assertRaisesRegex(lh.PrepareError, "changingowner"):
            self.c.mount()
        self.c.check_lfs(root_owned=False)  # umount doesn't mind
        self.c.lfs_mounted = False
        with self.assertRaisesRegex(lh.PrepareError, "not mounted"):
            self.c.check_lfs()

    def test_chroot(self):
        with redirect_stdout(io.StringIO()):
            self.c.chroot([])
        argv = self.c.execd
        self.assertEqual(argv[:4], ["chroot", str(self.lfs), "/usr/bin/env", "-i"])
        self.assertIn("HOME=/root", argv)
        self.assertIn("PATH=/usr/bin:/usr/sbin", argv)
        self.assertIn("PS1=(lfs chroot) \\u:\\w\\$ ", argv)
        self.assertEqual(argv[-2:], ["/bin/bash", "--login"])
        self.assertIn(self.lfs / "proc", self.c.mounts)  # mounted first
        with redirect_stdout(io.StringIO()):
            self.c.chroot(["/sources/sol-pkg/lib/sol-pkg", "--db", "lfs_db", "deps", "e2fsprogs"])
        self.assertEqual(self.c.execd[-5:], ["/sources/sol-pkg/lib/sol-pkg", "--db", "lfs_db", "deps", "e2fsprogs"])
        (self.lfs / "usr/bin/bash").unlink()
        with self.assertRaisesRegex(lh.PrepareError, "chapter 6"):
            self.c.chroot([])

    def test_backup(self):
        with redirect_stdout(io.StringIO()):
            self.c.mount()
            path = self.c.backup(None, "13.1", force=False, cleaned=True)
        self.assertEqual(path, self.d / "lfs-temp-tools-13.1-systemd.tar.xz")
        self.assertEqual(path.read_bytes(), b"xz")
        self.assertFalse(path.with_name(path.name + ".part").exists())
        self.assertEqual(self.c.mounts, set())  # unmounted first (7.15.2)
        tar = next(a for a in self.c.commands if a[0] == "tar")
        self.assertEqual(tar, ["tar", "-cJpf", f"{path}.part", "-C", str(self.lfs), "."])
        with self.assertRaisesRegex(lh.PrepareError, "exists"):
            self.c.backup(None, "13.1", force=False, cleaned=True)
        with redirect_stdout(io.StringIO()):
            self.c.backup(None, "13.1", force=True, cleaned=True)
        with self.assertRaisesRegex(lh.PrepareError, "inside"):
            self.c.backup(self.lfs / "sources" / "b.tar.xz", "13.1", force=False, cleaned=True)
        with self.assertRaisesRegex(lh.PrepareError, "backup_dir"):
            FakeChroot(self.lfs).backup(None, "13.1", force=False, cleaned=True)
        out = io.StringIO()
        with redirect_stdout(out):
            self.c.backup(self.d / "early.tar.xz", "13.1", force=False, cleaned=False)
        self.assertIn("cleanup (7.15.1) isn't recorded", out.getvalue())

    def test_the_books_version(self):
        with settings.override(db_root=ROOT / "db" / "lfs_tools_db"):
            # 13.1, or r13.1-53 from a checkout
            self.assertRegex(lh.tools_version(settings.get()), r"^r?\d+\.\d+(-[\w.]+)*$")


if __name__ == "__main__":
    unittest.main()
