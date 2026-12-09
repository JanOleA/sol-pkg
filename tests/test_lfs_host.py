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


class FakeHost(lh.Host):
    def __init__(self, *a, home: Path, uid: int, **kw):
        super().__init__(*a, **kw)
        self.commands, self.chowned = [], []
        self.home, self.uid, self.user = home, uid, None
        self.errors = []  # what version-check.sh reports, in turn

    def run(self, argv, **kw):
        self.commands.append(argv)
        if argv[0] == "useradd":
            self.user = pwd.struct_passwd(("lfs", "x", self.uid, self.uid, "", str(self.home), "/bin/bash"))
            self.home.mkdir(exist_ok=True)
        return subprocess.CompletedProcess(argv, 0, "", "")

    def chown(self, path, uid, gid):
        self.chowned.append((Path(path), uid))

    def lfs_user(self):
        return self.user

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
        h.wanted_sources = lambda: {n: ({"md5sum": hashlib.md5(c).hexdigest()}, needed)
                                    for n, (c, needed) in self.sources.items()}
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

    def test_sources(self):
        self.sources = {"a-1.tar.xz": (b"a", True), "b-2.patch": (b"b", True)}
        (self.lfs / "sources").mkdir(mode=0o1777)
        (self.lfs / "sources").chmod(0o1777)
        (self.lfs / "sources" / "a-1.tar.xz").write_bytes(b"truncated")  # a broken download
        (self.origin / "a-1.tar.xz").write_bytes(b"a")
        h = self.host()
        with self.assertRaisesRegex(lh.PrepareError, "1 sources are missing.*b-2.patch"):
            self.go(h)
        (self.origin / "b-2.patch").write_bytes(b"b")
        status, out = self.go(self.host())
        self.assertEqual(status, 0, out)
        self.assertEqual((self.lfs / "sources" / "a-1.tar.xz").read_bytes(), b"a")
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
        self.assertIn(["pacman", "-S", "--needed", "--noconfirm", "base-devel"], h.commands)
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
        self.assertTrue(all(sums.get("md5sum") for sums, _ in wanted.values()))


if __name__ == "__main__":
    unittest.main()
