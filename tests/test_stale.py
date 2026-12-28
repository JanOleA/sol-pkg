"""Stale files: what an upgrade's install leaves of the version before
(runner.stale_report, files/<pkg>.stale), and `sol-pkg stale` (installed_db.py)."""
import io
import json
import os
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))

import installed_db as idb  # noqa: E402
import runner  # noqa: E402
import settings  # noqa: E402
from tests import test_elf  # noqa: E402

# nothing changed since. Not by quarters of an hour, which is how a date in another
# time zone looks (installed_db.installed_ns); EARLIER: everything changed since
LATER = (datetime.now() + timedelta(minutes=7)).isoformat(timespec="seconds")
EARLIER = (datetime.now() - timedelta(minutes=55)).isoformat(timespec="seconds")


class Base(unittest.TestCase):
    """A temporary state directory and a tree of files (fs) to install into."""
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "files").mkdir()
        self.fs = self.root / "fs"
        for d in ("usr/bin", "usr/lib", "usr/include", "usr/share/doc", "etc"):
            (self.fs / d).mkdir(parents=True)
        # origin: these records are this system's (other_system), though tests run with SOL_PKG_STATE
        self.enterContext(settings.override(state_dir=self.root, logs_dir=self.root / "logs", origin={}))
        self.enterContext(mock.patch.object(idb, "ETC", str(self.fs / "etc") + "/"))
        self.write_db({})

    def write_db(self, pkgs: dict) -> None:
        (self.root / "installed.json").write_text(json.dumps({"installed_groups": [], "installed_packages": pkgs}))

    def touch(self, rel: str) -> str:
        path = self.fs / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(rel)
        return str(path)

    def link(self, rel: str, target: str) -> str:
        path = self.fs / rel
        path.symlink_to(target)
        return str(path)

    def old_install(self, name: str, version: str, files: list[str], modified=(), options=None, date=LATER):
        idb.write_list(name, sorted(files))
        idb.write_modified(name, sorted(modified))
        idb.write_sonames(name, runner.elf.sonames(files))
        self.write_db({name: {"version": version, "installed": {
            "date": date, "options": options or {}, "files": f"files/{name}.list"}}})

    def install(self, name: str, version: str, new: list[str], existing: set[str], start: int, options=None,
                only=None, skipped=(), src_dir=None) -> str:
        """finish_install for name-version, which wrote new (created after start)."""
        data = {"meta": {"version": version, "dependencies": {}}, "installation": ["root: make install"]}
        opts = {"values": {o: (v, "") for o, v in (options or {}).items()}, "skip_tests": False,
                "reason": "requested", "only": only}
        real = runner.installed_db.scan_changed_during
        with mock.patch.object(runner.installed_db, "scan_changed_during",
                               lambda w, ex, dirs=None: real(w, ex, top=str(self.fs), dirs=dirs)), \
                mock.patch("sys.stdout", io.StringIO()) as out:
            runner.finish_install(name, data, [[start, None]], opts, [], list(skipped), 60, existing, None, None,
                                  src_dir)
        return out.getvalue()


class Stale(Base):
    def test_upgrade(self):
        gawk_old, info = self.touch("usr/bin/gawk-5.4.1"), self.touch("usr/share/info/dir2")
        header = self.touch("usr/include/foo.h")  # CMake: "Up-to-date", not touched
        conf = self.touch("etc/foo.conf")
        lib_old = test_elf.make_elf(self.fs / "usr/lib/libold.so.1.0", "libold.so.1")
        lib_link = self.link("usr/lib/libold.so.1", "libold.so.1.0")
        same_old = test_elf.make_elf(self.fs / "usr/lib/libsame.so.1.0", "libsame.so.1")
        old = [gawk_old, info, header, conf, lib_old, lib_link, same_old]
        self.old_install("foo", "1.0", old, modified=[info])
        idb.write_sonames("other", {"provides": {}, "needs": ["libold.so.1", "libsame.so.1"]})
        (self.root / "logs/foo-2.0").mkdir(parents=True)
        (self.root / "logs/foo-2.0/05-root.log").write_text(f"-- Installing: /x\n-- Up-to-date: {header}\n")
        start = time.time_ns()
        time.sleep(0.05)
        gawk = self.touch("usr/bin/gawk")
        same_new = test_elf.make_elf(self.fs / "usr/lib/libsame.so.1.1", "libsame.so.1")  # the same soname
        out = self.install("foo", "2.0", [gawk, same_new], set(old), start)

        report = idb.read_stale("foo")
        # the old libsame can go: the new version provides libsame.so.1 too
        self.assertEqual(report["files"], sorted([gawk_old, same_old]))
        self.assertEqual(report["held"], {
            conf: "in /etc", lib_old: "libold.so.1 is still needed by other",
            lib_link: f"a link to {lib_old}, which is left alone"})
        self.assertEqual((report["from"], report["to"]), ("1.0", "2.0"))
        self.assertIn("note: 6 files from the previous install were not reinstalled", out)  # not foo.h
        self.assertIn("note: of the files not reinstalled, 2 look stale: 1.0 created them and 2.0 didn't install them",
                      out)
        self.assertIn("3 are left alone (1: in /etc;", out)
        # they stay in the list until removed
        self.assertIn(gawk_old, idb.read_list(idb.list_path("foo")))

    def test_left_alone_without_a_word(self):
        """openssl 4.1 doesn't copy a header that is the same as the one there, nor
        make a manual page link again; vim's install only copies its icons when they
        aren't there: this version's files, not stale ones (stale --remove would have
        deleted openssl's aes.h)."""
        aes, gone = self.touch("usr/include/openssl/aes.h"), self.touch("usr/include/openssl/engine.h")
        changed = self.touch("usr/include/openssl/rc4.h")  # another one is in the build tree
        icon = self.touch("usr/share/icons/gvim.png")
        page = self.touch("usr/share/man/man1/openssl-ca.1ssl")
        alias = self.link("usr/share/man/man1/ca.1ssl", "openssl-ca.1ssl")
        alias2 = self.link("usr/share/man/man1/CA.1ssl", "ca.1ssl")
        # the same as a file of the new version, but in a directory it doesn't use
        moved = self.touch("usr/lib/ossl-4.0/aes.h")
        Path(moved).write_text(Path(aes).read_text())
        moved_link = self.link("usr/lib/ossl-4.0/ssl.h", "../../include/openssl/ssl.h")
        old = [aes, gone, changed, icon, page, alias, alias2, moved, moved_link]
        self.old_install("openssl", "4.0.3", old)
        tree = self.root / "openssl-4.1.1"
        (tree / "include/openssl").mkdir(parents=True)
        (tree / "include/openssl/aes.h").write_text(Path(aes).read_text())
        (tree / "include/openssl/rc4.h").write_text("changed")
        logs = self.root / "logs/openssl-4.1.1"
        logs.mkdir(parents=True)
        (logs / "06-root.log").write_text(f"if test -d {self.fs}/usr/share/icons \\\n\t-a ! -f {icon}; then \\\n")
        start = time.time_ns()
        time.sleep(0.05)
        new = [self.touch("usr/include/openssl/ssl.h"), self.touch("usr/share/man/man1/openssl-ca.1ssl")]
        out = self.install("openssl", "4.1.1", new, set(old), start, src_dir=tree)
        self.assertIn("note: 4 files of the previous install are this version's too, which left them as they were", out)
        report = idb.read_stale("openssl")
        self.assertEqual(report["files"], sorted([gone, changed, moved]))
        self.assertEqual(report["held"], {moved_link: "a link to a file that is installed"})
        self.assertLessEqual({aes, icon, alias, alias2}, set(idb.read_list(idb.list_path("openssl"))))

    def test_the_same_version_again(self):
        """Installing openssl 4.1.1 again writes none of its headers and pages: they
        aren't stale, nor are those an older report (from before silently_kept) lists.
        What 4.0 left still is, and 4.1.2 can tell what 4.1.1 left."""
        aes, evp = self.touch("usr/include/openssl/aes.h"), self.touch("usr/include/openssl/evp.h")
        page, alias = self.touch("usr/share/man/ca.1ssl"), self.link("usr/share/man/CA.1ssl", "ca.1ssl")
        gone, module = self.touch("usr/include/openssl/engine.h"), self.touch("usr/lib/ossl-4.0/aes.h")
        lib = self.touch("usr/lib/libssl.so.4")
        Path(module).write_text(Path(aes).read_text())
        old = [aes, evp, page, alias, gone, module, lib]
        self.old_install("openssl", "4.1.1", old)
        idb.write_stale("openssl", {"from": "4.0.3", "to": "4.1.1", "date": LATER, "since": LATER, "options": {},
                                    "db": None, "held_all": None, "files": sorted([aes, alias, gone, module]), "held": {}})
        tree = self.root / "openssl-4.1.1"
        tree.mkdir()
        for f in (aes, evp):
            (tree / Path(f).name).write_text(Path(f).read_text())
        start = time.time_ns()
        time.sleep(0.05)
        self.install("openssl", "4.1.1", [self.touch("usr/lib/libssl.so.4")], set(old), start, src_dir=tree)
        report = idb.read_stale("openssl")
        self.assertEqual(report["files"], sorted([gone, module]))
        self.assertEqual(report["held"], {page: "4.1.1 is the version that installed them"})  # not named so in the tree
        start = time.time_ns()
        time.sleep(0.05)
        self.write_db({"openssl": {"version": "4.1.1", "installed": {"date": LATER, "options": {}}}})
        self.install("openssl", "4.1.2", [self.touch("usr/lib/libssl.so.4"), self.touch("usr/include/openssl/aes.h")],
                     set(old), start, src_dir=tree)
        self.assertIn(page, idb.read_stale("openssl")["files"])

    def test_link_to_an_installed_file_in_an_older_report(self):
        # a report from before the check above: vim's da/man1/ex.1 to vim.1
        page, gone = self.touch("usr/share/man/vim.1"), self.touch("usr/share/man/old.1")
        alias, dead = self.link("usr/share/man/ex.1", "vim.1"), self.link("usr/share/man/older.1", "old.1")
        self.old_install("vim", "9.2.1434", [page, gone, alias, dead])
        idb.write_stale("vim", {"from": "9.2.1025", "to": "9.2.1434", "date": LATER, "since": LATER,
                                "files": sorted([alias, dead, gone]), "held": {}})
        _, remove, held = idb.stale_now("vim")
        self.assertEqual(remove, sorted([dead, gone]))
        self.assertEqual(held, {alias: "a link to a file that is installed"})

    def test_core_dumps_leave_the_list(self):
        # ibus-compose crashed while ibus was built, before core dumps were left
        # out of the scans: the next install drops it from the list
        core = self.touch("var/lib/systemd/coredump/core.ibus-compose.1001.zst")
        bus = self.touch("usr/bin/ibus")
        self.old_install("ibus", "1.5.34", [bus, core])
        start = time.time_ns()
        time.sleep(0.05)
        with mock.patch.object(idb, "DROPPED_FROM_LISTS", (str(self.fs / "var/lib/systemd/coredump") + "/",)):
            self.install("ibus", "1.5.34", [self.touch("usr/bin/ibus")], {bus, core}, start)
        self.assertEqual(idb.read_list(idb.list_path("ibus")), [bus])
        self.assertIsNone(idb.read_stale("ibus"))

    def test_flatpaks_own_files_leave_the_list(self):
        # LibreWolf, installed with flatpak while frameworks6 was built: not
        # frameworks6's, neither the files nor the directories
        self.assertIn("/var/lib/flatpak", idb.SCAN_EXCLUDE)
        for d in idb.DROPPED_FROM_LISTS:  # or the next scan would find them again
            self.assertIn(d.rstrip("/"), idb.SCAN_EXCLUDE)
        app = self.touch("var/lib/flatpak/app/librewolf/files/bin/librewolf")
        lib = self.touch("opt/kf6/lib/libKF6Archive.so.6")
        store = self.fs / "var/lib/flatpak"
        self.old_install("frameworks6", "6.29.0", [lib, app])
        idb.write_dirs("frameworks6", [str(self.fs / "opt/kf6"), str(store), str(store / "app")])
        with mock.patch.object(idb, "DROPPED_FROM_LISTS", (f"{store}/",)):
            start = time.time_ns()
            time.sleep(0.05)
            self.install("frameworks6", "6.32.0", [self.touch("opt/kf6/lib/libKF6Archive.so.6")], {lib, app}, start)
            self.assertEqual(idb.read_list(idb.list_path("frameworks6")), [lib])
            idb.write_dirs("frameworks6", [str(self.fs / "opt/kf6"), str(store), str(store / "app")])
            self.assertEqual(runner.split_dirs("frameworks6", [], set()), [str(self.fs / "opt/kf6")])

    def test_pip_already_satisfied(self):
        """A reinstall's ensurepip (or a module's pip3 install) finds the same version
        installed and writes nothing: its files, from the dist-info's RECORD, are
        installed again, not stale."""
        site = "usr/lib/python3.15/site-packages"
        pip = [self.touch(f"{site}/pip/__init__.py"), self.touch(f"{site}/pip/__pycache__/__init__.cpython-315.pyc"),
               self.touch("usr/bin/pip3")]
        dep = self.touch(f"{site}/charset_normalizer/__init__.py")
        records = {"pip-26.3": "pip/__init__.py,sha256=x,1\npip/__pycache__/__init__.cpython-315.pyc,,\n"
                               "../../../bin/pip3,sha256=y,170\npip-26.3.dist-info/RECORD,,\n",
                   "charset_normalizer-3.4.0": "charset_normalizer/__init__.py,sha256=z,1\n"
                                               "charset_normalizer-3.4.0.dist-info/RECORD,,\n"}
        for info, record in records.items():
            pip.append(self.touch(f"{site}/{info}.dist-info/RECORD"))
            Path(pip[-1]).write_text(record)
        old_lib = self.touch("usr/lib/python3.14/os.py")
        old = pip + [dep, old_lib]
        self.old_install("Python", "3.15.3", old)
        idb.write_stale("Python", {"from": "3.14.10", "to": "3.15.3", "date": LATER, "since": LATER, "options": {},
                                   "db": None, "held_all": None, "files": [old_lib], "held": {}})
        (self.root / "logs/Python-3.15.3").mkdir(parents=True)
        (self.root / "logs/Python-3.15.3/03-root.log").write_text(
            f"Requirement already satisfied: pip in {self.fs / site} (26.3)\n"
            f"Requirement already satisfied: Charset-Normalizer>=3 in {self.fs / site} (from requests) (3.4.0)\n")
        start = time.time_ns()
        time.sleep(0.05)
        new = [self.touch("usr/bin/python3.15")]
        self.install("Python", "3.15.3", new, set(old), start)
        self.assertEqual(idb.read_stale("Python")["files"], [old_lib])

    def test_perl_packlist(self):
        """installperl leaves a file alone when it is the same as the one it would
        install, without saying so, and names it in the .packlist: chapter 8's perl
        over chapter 7's records it (as modified), and a reinstall keeps it."""
        lib = "usr/lib/perl5/5.44/core_perl"
        same = self.touch(f"{lib}/Fcntl.pm")  # chapter 7's, the same as chapter 8's
        perl_link = self.link("usr/bin/perl", "perl5.44.0")
        gone = str(self.fs / lib / "Gone.pm")  # in chapter 7's .packlist, not there any more
        old_list = self.touch(f"{lib}/.packlist")

        def write_packlist():
            Path(old_list).write_text(f"{same}\n{perl_link} type=link from={self.fs}/usr/bin/perl5.44.0\n"
                                      f"{self.fs}/./{lib}/Env.pm\n{gone}\n{self.fs / lib}\n")
            return [old_list, self.touch(f"{lib}/Env.pm"), self.touch("usr/bin/perl5.44.0")]

        start = time.time_ns()
        time.sleep(0.05)
        new = write_packlist()
        out = self.install("perl", "5.44.0", new, {same, perl_link, old_list}, start)
        self.assertEqual(idb.read_list(idb.list_path("perl")), sorted(new + [same, perl_link]))
        self.assertEqual(idb.read_modified("perl"), {old_list, same, perl_link})
        self.assertIn("note: 2 files in the .packlist the install wrote were already there", out)
        # a reinstall: only the .packlist and the binary change, nothing is stale
        start = time.time_ns()
        time.sleep(0.05)
        Path(old_list).write_text(Path(old_list).read_text())
        changed = [old_list, self.touch("usr/bin/perl5.44.0")]
        self.install("perl", "5.44.0", changed, set(idb.read_list(idb.list_path("perl"))), start)
        self.assertEqual(idb.read_list(idb.list_path("perl")), sorted(new + [same, perl_link]))
        self.assertIsNone(idb.read_stale("perl"))  # none of its files was left out

    def test_lfs_files_over_the_temporary_tools(self):
        """lfs_db: chapter 8 installs over chapters 6 and 7, so the first install
        "modified" the package's files; they are its own unless another package
        created them. Elsewhere a modified file stays another's."""
        for db, stale in (("lfs_db", True), ("install_db", False)):
            with self.subTest(db=db), settings.override(db_root=self.root / db):
                link_old = self.touch("usr/bin/gawk-5.4.1")  # from chapter 6's gawk
                info = self.touch("usr/share/info/other.info")  # another package's, gawk touched it
                old = [self.touch("usr/bin/gawk"), link_old, info]
                self.old_install("gawk", "5.4.1", old, modified=[link_old, info])
                idb.write_list("other", [info])
                idb.write_modified("other", [])
                start = time.time_ns()
                time.sleep(0.05)
                new = [self.touch("usr/bin/gawk"), self.touch("usr/bin/gawk-5.4.2")]
                self.install("gawk", "5.4.2", new, set(old), start)
                report = idb.read_stale("gawk")
                self.assertEqual(report["files"] if report else [], [link_old] if stale else [])
                idb.remove_lists("other")

    def test_window_starts_with_the_snapshot(self):
        """A build's window of changes reaches back 1 s for the kernel's coarse
        clock, but not to before the snapshot of the files already there began: on
        a small system the scans take under a second, and make's last step was in
        patch's window."""
        make = self.touch("usr/bin/make")  # make's last step
        time.sleep(0.1)
        snapshot_start = time.time_ns()
        time.sleep(0.05)  # the snapshot
        window = runner.new_window(snapshot_start)
        patch = self.touch("usr/bin/patch")
        self.assertEqual(idb.scan_changed_during([window], top=str(self.fs)), [patch])
        # without a snapshot (no file lists): the whole second
        self.assertIn(make, idb.scan_changed_during([runner.new_window(None)], top=str(self.fs)))

    def test_modified_files_another_package_lists(self):
        """lfs_db: patch's list got make's /usr/bin/make (its build's scan began in
        make's last second). Both modified chapter 6's and neither created it, so it
        isn't known to be patch's: left alone, also where an older report has it to
        remove."""
        with settings.override(db_root=self.root / "lfs_db"):
            make = self.touch("usr/bin/make")
            doc = self.touch("usr/share/doc/patch-2.8/README")
            self.old_install("patch", "2.8", [make, doc], modified=[make])
            idb.write_list("make", [make])
            idb.write_modified("make", [make])
            start = time.time_ns()
            time.sleep(0.05)
            self.install("patch", "2.8.1", [self.touch("usr/bin/patch")], {make, doc}, start)
            report = idb.read_stale("patch")
            self.assertEqual((report["files"], report["held"]), ([doc], {make: "also in make's list"}))
            idb.write_stale("patch", {**report, "files": [make, doc], "held": {}})  # by 0.6.0 before this
            _, remove, held = idb.stale_now("patch")
            self.assertEqual((remove, held), ([doc], {make: "also in make's list"}))

    def test_another_databases_build_before(self):
        """install_db's systemd over lfs_db's: another build of it, whose man option
        off leaves the man pages LFS installed from its tarball on purpose, so
        nothing of lfs_db's is stale. The same upgrade within one database is."""
        for old_db, stale in (("lfs_db", False), ("install_db", True)):
            with self.subTest(old_db=old_db), settings.override(db_root=self.root / "install_db"):
                page = self.touch("usr/share/man/man8/systemd-udevd.8")
                self.old_install("systemd", "261.1", [page, self.touch("usr/bin/udevadm")])
                rec = json.loads((self.root / "installed.json").read_text())
                rec["installed_packages"]["systemd"]["installed"]["db"] = old_db
                (self.root / "installed.json").write_text(json.dumps(rec))
                start = time.time_ns()
                time.sleep(0.05)
                self.install("systemd", "261.2", [self.touch("usr/bin/udevadm")], {page}, start,
                             options={"man": False})
                report = idb.read_stale("systemd")
                if stale:
                    self.assertEqual((report["files"], report["held_all"]), ([page], None))
                else:
                    self.assertEqual(report["files"], [])
                    self.assertEqual(report["held"], {page: "the version before was lfs_db's build"})
                    _, remove, held = idb.stale_now("systemd")  # re-sorted later: still left alone
                    self.assertEqual((remove, list(held)), ([], [page]))
                    # install_db's own next upgrade: the page is lfs_db's, which it only kept
                    self.assertIn(page, idb.read_modified("systemd"))
                    start = time.time_ns()
                    time.sleep(0.05)
                    self.install("systemd", "262.2", [self.touch("usr/bin/udevadm")], {page}, start,
                                 options={"man": False})
                    report = idb.read_stale("systemd")
                    self.assertNotIn(page, (report or {}).get("files", []))

    def test_changed_since_the_install(self):
        a = self.touch("usr/bin/a")
        time.sleep(0.05)
        since = time.time_ns()
        time.sleep(0.05)
        b = self.touch("usr/bin/b")
        gone = str(self.fs / "usr/bin/gone")
        remove, held = idb.sort_stale([a, b, gone], since, "1.0", {}, set(), {})
        self.assertEqual((remove, held), ([a], {b: "changed since 1.0 was installed"}))

    def test_other_options_hold_everything(self):
        doc = self.touch("usr/share/doc/foo-1.0/index.html")
        self.old_install("foo", "1.0", [doc], options={"docs": True})
        start = time.time_ns()
        time.sleep(0.05)
        self.install("foo", "2.0", [], {doc}, start, options={"docs": False})
        self.assertEqual(idb.read_stale("foo")["held"], {doc: "built with other options than 1.0 (docs off)"})
        self.assertEqual(idb.read_stale("foo")["files"], [])

    def again(self, version: str, options=None, skipped=()) -> tuple[list[str], dict[str, str]]:
        """Another install of foo, which writes only usr/bin/foo: its report's files and held."""
        existing = set(idb.read_list(idb.list_path("foo")))
        start = time.time_ns()
        time.sleep(0.05)
        self.install("foo", version, [self.touch("usr/bin/foo")], existing, start, options=options, skipped=skipped)
        report = idb.read_stale("foo") or {"files": [], "held": {}}
        _, remove, held = idb.stale_now("foo") or (None, [], {})
        self.assertEqual((remove, held), (report["files"], report["held"]))  # the same when looked at later
        return report["files"], report["held"]

    def test_other_options_still_hold_at_the_next_upgrade(self):
        """glibc built with running-system on leaves out the timezone data: the next
        upgrade, with the same options as this one, doesn't install it either."""
        tz = self.touch("usr/share/zoneinfo/Europe/Oslo")
        self.old_install("foo", "1.0", [tz], options={"running-system": False})
        held = {tz: "built with other options than 1.0 (running-system on)"}
        for v in ("2.0", "3.0", "4.0"):
            self.assertEqual(self.again(v, {"running-system": True}), ([], held), v)
        # the options of the install it is from, and still not installed: stale
        self.assertEqual(self.again("5.0", {"running-system": False}), ([tz], {}))

    def test_old_report_still_holds(self):
        # one written before reports had the options of the version before
        tz = self.touch("usr/share/zoneinfo/Europe/Oslo")
        self.old_install("foo", "2.0", [tz], options={"running-system": True})
        why = "built with other options than 1.0 (running-system on)"
        idb.write_stale("foo", {"from": "1.0", "to": "2.0", "date": LATER, "since": LATER, "held_all": why,
                                "files": [], "held": {tz: why}})
        self.assertEqual(self.again("3.0", {"running-system": True}), ([], {tz: why}))

    def test_changed_file_still_held_at_the_next_upgrade(self):
        date = EARLIER
        edited = self.touch("usr/share/foo/edited")  # some time after the install
        self.old_install("foo", "1.0", [edited], date=date)
        for v in ("2.0", "3.0"):
            self.assertEqual(self.again(v), ([], {edited: "changed since 1.0 was installed"}), v)

    def test_skipped_steps_hold_until_a_full_build(self):
        data = self.touch("usr/share/foo/data")
        self.old_install("foo", "1.0", [data])
        for v in ("2.0", "3.0"):
            self.assertEqual(self.again(v, skipped=[0]), ([], {data: "step 0 skipped (--step)"}), v)
        self.assertEqual(self.again("4.0"), ([data], {}))  # every step ran, without it

    def test_var_is_left_alone(self):
        config = self.touch("var/lib/flatpak/repo/config")  # remote-add makes it once
        self.old_install("foo", "1.0", [config])
        with mock.patch.object(idb, "VAR", str(self.fs / "var") + "/"):
            for v in ("2.0", "3.0"):
                self.assertEqual(self.again(v), ([], {config: "in /var"}))

    def test_stripped_programs(self):
        """LFS 8.83 strips every program after chapter 8's installs: that change
        doesn't hold gawk-5.4.1, nor once the other packages are upgraded. One
        another package lists, a script, or a program changed on its own is held."""
        date = EARLIER
        exe = {n: test_elf.make_elf(self.fs / f"usr/bin/{n}", None, ["libc.so.6"], e_type=runner.elf.ET_EXEC)
               for n in ("foo-1.0", "shared", *(f"p{i}" for i in range(10)))}
        script = self.touch("usr/bin/foo.sh")
        old = [exe["foo-1.0"], exe["shared"], script]
        self.old_install("foo", "1.0", old, date=date)
        for i in range(10):
            idb.write_list(f"p{i}", [exe[f"p{i}"]] + ([exe["shared"]] if i == 0 else []))
            idb.write_modified(f"p{i}", [exe["shared"]] if i == 0 else [])
        rec = {"version": "1.0", "installed": {"date": date, "options": {}, "files": "x"}}
        held = {f: "changed since 1.0 was installed" for f in (exe["shared"], script)}
        with self.subTest("too few packages for a strip"):
            self.write_db({n: rec for n in ("foo", *(f"p{i}" for i in range(8)))})
            self.assertEqual(idb.stripped_since("foo", old, lambda f: idb.since_ns(date)), set())
        self.write_db({n: rec for n in ("foo", *(f"p{i}" for i in range(10)))})
        self.assertEqual(self.again("2.0"), ([exe["foo-1.0"]], held))
        self.write_db({n: {**rec, "installed": {**rec["installed"], "date": LATER}}
                       for n in ("foo", *(f"p{i}" for i in range(10)))})
        self.assertEqual(idb.stale_now("foo")[1:], ([exe["foo-1.0"]], held))

    def test_date_in_another_time_zone(self):
        """glibc's record is from before /etc/localtime: its date is UTC's, an hour
        (or, west of it, some hours the other way) off from the files' ctimes. Its
        list, written right after, tells. A record has the time itself now."""
        f = self.touch("usr/bin/a")
        now = int(time.time())
        for hours in (-1, 5):
            with self.subTest(hours=hours):
                date = (datetime.fromtimestamp(now) + timedelta(hours=hours)).isoformat(timespec="seconds")
                self.old_install("foo", "1.0", [f], date=date)
                self.assertEqual(idb.installed_ns("foo", {"date": date}), (now + 1) * 10**9)
                self.assertEqual(self.again("2.0"), ([f], {}))
        with self.subTest("the list written again later"):  # the files didn't change since the date
            date = (datetime.fromtimestamp(now) - timedelta(hours=1)).isoformat(timespec="seconds")
            old = self.touch("usr/bin/old")
            with mock.patch.object(idb, "_ctime_ns", lambda p: (now - 3700) * 10**9):
                self.old_install("foo", "1.0", [old], date=date)
                self.assertEqual(idb.installed_ns("foo", {"date": date}), idb.since_ns(date))
        with self.subTest("the time"):
            self.assertEqual(idb.installed_ns("foo", {"date": "2020-01-01T00:00:00", "time": now}), (now + 1) * 10**9)

    def test_no_report(self):
        old = self.touch("usr/bin/old")
        # a component's build: the others' files aren't stale, the report stays as it is
        self.old_install("foo", "1.0", [old])
        idb.write_stale("foo", {"kept": "as it is"})
        start = time.time_ns()
        time.sleep(0.05)
        self.install("foo", "1.0", [], {old}, start, only=["bar"])
        self.assertEqual(idb.read_stale("foo"), {"kept": "as it is"})
        # a list that doesn't tell created files from modified ones: no report
        self.old_install("foo", "1.0", [old])
        idb.write_modified("foo", None)
        self.install("foo", "2.0", [], {old}, start)
        self.assertIsNone(idb.read_stale("foo"))

    def test_removed_files_leave_the_modified_list_too(self):
        """lfs_db's stale files can be ones its first install modified."""
        gone, kept = self.touch("usr/bin/gawk-5.4.1"), self.touch("usr/bin/gawk")
        self.old_install("gawk", "5.4.2", [gone, kept], modified=[gone, kept])
        idb.write_stale("gawk", {"from": "5.4.1", "to": "5.4.2", "date": LATER, "since": LATER, "held_all": None,
                                 "files": [gone], "held": {}})
        with mock.patch("sys.stdout", io.StringIO()):
            self.assertEqual(idb.cmd_stale(["gawk", "--remove"]), 0)
        self.assertEqual(idb.read_modified("gawk"), {kept})
        rec = idb.load_db()["installed_packages"]["gawk"]["installed"]
        self.assertEqual((rec["file_count"], rec["modified_count"]), (1, 1))

    def test_remove(self):
        doc_dir = self.fs / "usr/share/doc/foo-1.0/html"
        doc_dir.mkdir(parents=True)
        doc = self.touch("usr/share/doc/foo-1.0/html/index.html")
        gawk_old, gawk = self.touch("usr/bin/gawk-5.4.1"), self.touch("usr/bin/gawk")
        lib = test_elf.make_elf(self.fs / "usr/lib/libold.so.1.0", "libold.so.1")
        files = [doc, gawk_old, gawk, lib]
        self.old_install("foo", "2.0", files)
        dirs = [str(doc_dir.parent), str(doc_dir)]
        idb.write_dirs("foo", dirs)
        idb.write_sonames("other", {"provides": {}, "needs": ["libold.so.1"]})
        idb.write_stale("foo", {"from": "1.0", "to": "2.0", "date": LATER, "since": LATER, "held_all": None,
                                "files": [doc, gawk_old], "held": {lib: "libold.so.1 is still needed by other"}})
        with mock.patch("sys.stdout", io.StringIO()) as out:
            self.assertEqual(idb.cmd_stale(["foo"]), 0)
        self.assertIn(f"    {gawk_old}\n", out.getvalue())
        self.assertIn(f"    {lib}  (libold.so.1 is still needed by other)", out.getvalue())

        with mock.patch("sys.stdout", io.StringIO()) as out:
            self.assertEqual(idb.cmd_stale(["foo", "--remove"]), 0)
        self.assertIn("foo: 2 files and 2 directories removed", out.getvalue())
        self.assertFalse(os.path.lexists(gawk_old))
        self.assertFalse(doc_dir.parent.exists())  # foo's directories, left empty
        self.assertTrue((self.fs / "usr/share/doc").is_dir())  # not foo's
        self.assertEqual(idb.read_list(idb.list_path("foo")), sorted([gawk, lib]))
        self.assertEqual(idb.read_dirs("foo"), [])
        rec = json.loads((self.root / "installed.json").read_text())["installed_packages"]["foo"]["installed"]
        self.assertEqual((rec["file_count"], rec["dir_count"]), (2, 0))
        self.assertEqual(idb.read_stale("foo")["files"], [])  # the library stays in the report

        # once nothing needs it, the library can go
        idb.write_sonames("other", {"provides": {}, "needs": []})
        self.assertEqual(idb.stale_now("foo")[1:], ([lib], {}))
        with mock.patch("sys.stdout", io.StringIO()):
            self.assertEqual(idb.cmd_stale(["foo", "--remove"]), 0)
        self.assertFalse(os.path.lexists(lib))
        self.assertIsNone(idb.read_stale("foo"))
        self.assertEqual(idb.read_sonames("foo")["provides"], {})

    def test_remove_versioned_directories(self):
        # Python's record has no directories (and lfs_db's Python didn't create
        # python3.14: chapter 7's did): those named after 3.14.10, and what is in
        # them, go once empty; /usr/lib doesn't, nor python3.14/test with a file no
        # list has
        stdlib = self.touch("usr/lib/python3.14/asyncio/__pycache__/base.cpython-314.pyc")
        header = self.touch("usr/include/python3.14/Python.h")
        test = self.touch("usr/lib/python3.14/test/regrtest.py")
        orphan = self.touch("usr/lib/python3.14/test/test_cppext/setup.py")
        lib = self.touch("usr/lib/libz.so.1")
        self.old_install("Python", "3.15.3", [stdlib, header, test])
        idb.write_dirs("Python", None)
        idb.write_stale("Python", {"from": "3.14.10", "to": "3.15.3", "date": LATER, "since": LATER,
                                   "held_all": None, "files": [stdlib, header, test], "held": {}})
        with mock.patch("sys.stdout", io.StringIO()) as out:
            self.assertEqual(idb.cmd_stale(["Python", "--remove"]), 0)
        self.assertIn("Python: 3 files and 3 directories removed", out.getvalue())
        self.assertFalse((self.fs / "usr/lib/python3.14/asyncio").exists())
        self.assertFalse((self.fs / "usr/include/python3.14").exists())
        self.assertTrue(os.path.exists(orphan) and os.path.exists(lib))

    def test_summary(self):
        old = self.touch("usr/bin/gawk-5.4.1")
        self.old_install("gawk", "5.4.2", [old])
        with mock.patch("sys.stdout", io.StringIO()) as out:
            self.assertEqual(idb.cmd_stale([]), 1)
        self.assertIn("no stale files", out.getvalue())
        idb.write_stale("gawk", {"from": "5.4.1", "to": "5.4.2", "date": LATER, "since": LATER,
                                 "held_all": None, "files": [old], "held": {}})
        with mock.patch("sys.stdout", io.StringIO()) as out:
            self.assertEqual(idb.cmd_stale([]), 0)
        self.assertRegex(out.getvalue(), r"gawk\s+5\.4\.1 -> 5\.4\.2\s+1\s+0")
        # every package's: it asks first, and without a terminal it needs --yes
        with mock.patch("sys.stdout", io.StringIO()), mock.patch("sys.stderr", io.StringIO()) as err, \
                mock.patch("sys.stdin", io.StringIO()):
            self.assertEqual(idb.cmd_stale(["--remove"]), 2)
        self.assertIn("add --yes", err.getvalue())
        with mock.patch("sys.stdout", io.StringIO()) as out, mock.patch("sys.stdin.isatty", return_value=True), \
                mock.patch("builtins.input", return_value="n"):
            self.assertEqual(idb.cmd_stale(["--remove"]), 1)
        self.assertIn("Nothing was removed.", out.getvalue())
        self.assertTrue(os.path.lexists(old))

    def test_remove_all(self):
        # newt's module for Python 3.14 needs its libpython, which Python's report
        # leaves alone until newt's is removed: a second run takes it
        stdlib = self.touch("usr/lib/python3.14/os.py")
        libpy = test_elf.make_elf(self.fs / "usr/lib/libpython3.14.so.1.0", "libpython3.14.so.1.0")
        (self.fs / "usr/lib/python3.14/site-packages").mkdir(parents=True)
        snack = test_elf.make_elf(self.fs / "usr/lib/python3.14/site-packages/_snack.so", None,
                                  ["libpython3.14.so.1.0"])
        newt = self.touch("usr/lib/libnewt.so.0.52")
        idb.write_list("Python", [stdlib, libpy])
        idb.write_sonames("Python", runner.elf.sonames([stdlib, libpy]))
        idb.write_list("newt", [snack, newt])
        report = {"date": LATER, "since": LATER, "held_all": None, "held": {}}
        idb.write_stale("Python", {**report, "from": "3.14.10", "to": "3.15.3", "files": [stdlib, libpy]})
        idb.write_stale("newt", {**report, "from": "0.52.25", "to": "0.52.25", "files": [snack]})
        self.write_db({n: {"version": v, "installed": {"date": LATER, "files": f"files/{n}.list"}}
                       for n, v in (("Python", "3.15.3"), ("newt", "0.52.25"))})
        with mock.patch("sys.stdout", io.StringIO()) as out:
            self.assertEqual(idb.cmd_stale(["--remove", "--yes"]), 0)
        self.assertRegex(out.getvalue(), r"Python\s+3\.14\.10 -> 3\.15\.3\s+1\s+1")
        self.assertIn("Python: 1 file and 0 directories removed\nnewt: 1 file and 0 directories removed\n",
                      out.getvalue())
        self.assertNotIn("removed /", out.getvalue())  # not each file
        self.assertIn("note: 1 file of Python can go now that these are removed", out.getvalue())
        self.assertFalse(os.path.lexists(stdlib) or os.path.lexists(snack))
        self.assertTrue(os.path.lexists(libpy))
        self.assertIsNone(idb.read_stale("newt"))
        with mock.patch("sys.stdout", io.StringIO()) as out:
            self.assertEqual(idb.cmd_stale(["--remove", "--yes"]), 0)
        self.assertFalse(os.path.lexists(libpy))
        self.assertIsNone(idb.read_stale("Python"))
        with mock.patch("sys.stdout", io.StringIO()) as out:
            self.assertEqual(idb.cmd_stale(["--remove", "--yes"]), 0)
        self.assertIn("no stale files to remove", out.getvalue())


class SameVersionRebuilt(Base):
    """A package rebuilt at the same version after an interpreter or a library it
    uses was upgraded: what its build before made for the old one is stale."""
    def setUp(self):
        super().setUp()
        self.site = "usr/lib/python3.14/site-packages"
        self.new_site = "usr/lib/python3.15/site-packages"

    def records(self, **versions) -> None:
        self.write_db({n: {"version": v, "installed": {"date": LATER, "options": {}, "files": f"files/{n}.list"}}
                       for n, v in versions.items()})

    def old_report(self, name: str, version: str, held: list[str]) -> None:
        """A report as it was written before outdated_files."""
        why = f"{version} is the version that installed them"
        idb.write_stale(name, {"from": version, "to": version, "date": LATER, "since": LATER, "options": {}, "db": None,
                               "held_all": why, "files": [], "held": {f: why for f in held}})

    def test_modules_for_the_old_python(self):
        module, pyc = self.touch(f"{self.site}/six.py"), self.touch(f"{self.site}/__pycache__/six.cpython-314.pyc")
        doc = self.touch("usr/share/doc/six/README")
        old = [module, pyc, doc]
        self.old_install("six", "1.17.0", old)
        self.records(Python="3.15.3", six="1.17.0")
        tree = self.root / "six-1.17.0"
        tree.mkdir()
        (tree / "six.py").write_text(Path(module).read_text())  # the same file in the build tree
        start = time.time_ns()
        time.sleep(0.05)
        new = [self.touch(f"{self.new_site}/six.py"), self.touch(f"{self.new_site}/__pycache__/six.cpython-315.pyc")]
        self.install("six", "1.17.0", new, set(old), start, src_dir=tree)
        report = idb.read_stale("six")
        self.assertEqual(report["files"], sorted([module, pyc]))
        self.assertEqual(report["held"], {doc: "1.17.0 is the version that installed them"})
        # not while something is still to be rebuilt after six
        self.assertEqual(idb.stale_now("six")[1], sorted([module, pyc]))

    def test_older_reports(self):
        """One from before: six.py isn't in it (it took it for this version's), the
        rest is left alone. The last one out removes python3.14, which Python left."""
        module, pyc = self.touch(f"{self.site}/six.py"), self.touch(f"{self.site}/__pycache__/six.cpython-314.pyc")
        page = self.touch("usr/share/man/six.1")
        now = [self.touch(f"{self.new_site}/six.py"), self.touch(f"{self.new_site}/__pycache__/six.cpython-315.pyc")]
        self.old_install("six", "1.17.0", [module, pyc, page, *now])
        idb.write_dirs("six", [])
        self.records(Python="3.15.3", six="1.17.0")
        self.old_report("six", "1.17.0", [pyc, page])
        _, remove, held = idb.stale_now("six")
        self.assertEqual(remove, sorted([module, pyc]))
        self.assertEqual(list(held), [page])
        with mock.patch("sys.stdout", io.StringIO()):
            self.assertEqual(idb.cmd_stale(["six", "--remove"]), 0)
        self.assertFalse((self.fs / "usr/lib/python3.14").exists())
        self.assertTrue((self.fs / "usr/lib").is_dir() and all(map(os.path.exists, [page, *now])))
        self.assertEqual(idb.read_list(idb.list_path("six")), sorted([page, *now]))

    def test_python_tags_outside_its_directory(self):
        # Plasma's drkonqi has Python files of its own
        base = "opt/kf6/share/drkonqi/__pycache__"
        old, new = self.touch(f"{base}/core.cpython-314.pyc"), self.touch(f"{base}/core.cpython-315.pyc")
        only_old = self.touch(f"{base}/gone.cpython-314.pyc")  # nothing shows it was replaced
        self.old_install("plasma-all", "6.7.4", [old, new, only_old])
        self.records(**{"Python": "3.15.3", "plasma-all": "6.7.4"})
        self.old_report("plasma-all", "6.7.4", [old, only_old])
        _, remove, held = idb.stale_now("plasma-all")
        self.assertEqual((remove, list(held)), ([old], [only_old]))

    def test_directories_that_are_not_an_interpreters(self):
        """Two versions beside each other mean nothing by themselves; nor does
        python3.14 when that is the Python installed, or the package has no files for
        the new one."""
        files = [self.touch(f) for f in ("usr/include/gtk-3.0/a.h", "usr/include/gtk-4.0/a.h",
                                         "opt/kitty/lib/python3.14/os.py")]
        perl = [self.touch(f) for f in ("usr/lib/perl5/5.42/Foo.pm", "usr/lib/perl5/5.44/Foo.pm")]
        self.records(Python="3.15.3", perl="5.44.0", foo="1.0")
        self.assertEqual(idb.outgrown_files("foo", files + perl), {perl[0]})
        self.records(foo="1.0")
        self.assertEqual(idb.outgrown_files("foo", files + perl), set())
        both = [self.touch(f"{self.site}/a.py"), self.touch(f"{self.new_site}/a.py")]
        self.records(Python="3.14.10", foo="1.0")
        self.assertEqual(idb.outgrown_files("foo", both), {both[1]})
        # its own version isn't an interpreter's
        self.records(perl="5.44.0")
        self.assertEqual(idb.outgrown_files("perl", perl), set())

    def test_built_for_a_library_that_was_replaced(self):
        """newt's whiptcl.so needs Tcl 8.6, and newt was built again without it: it
        can go, and then so can libtcl8.6.so. openssl's own rebuild leaves its library
        alone, so what needs that isn't stale."""
        tcl_old = test_elf.make_elf(self.fs / "usr/lib/libtcl8.6.so", "libtcl8.6.so")
        tcl = test_elf.make_elf(self.fs / "usr/lib/libtcl9.0.so", "libtcl9.0.so")
        ssl = test_elf.make_elf(self.fs / "usr/lib/libssl.so.4", "libssl.so.4")
        whip = test_elf.make_elf(self.fs / "usr/lib/whiptcl.so", None, ["libtcl8.6.so"])
        tool = test_elf.make_elf(self.fs / "usr/bin/newt-ssl", None, ["libssl.so.4"])
        for name, files in (("tcl", [tcl_old, tcl]), ("openssl", [ssl]), ("newt", [whip, tool])):
            idb.write_list(name, files)
            idb.write_modified(name, [])
            idb.write_sonames(name, runner.elf.sonames(files))
        self.records(tcl="9.0.4", openssl="4.1.1", newt="0.52.25")
        self.old_report("openssl", "4.1.1", [ssl])
        self.old_report("newt", "0.52.25", [whip, tool])
        idb.write_stale("tcl", {"from": "8.6.18", "to": "9.0.4", "date": LATER, "since": LATER, "held_all": None,
                                "files": [], "held": {tcl_old: "libtcl8.6.so is still needed by newt"}})
        _, remove, held = idb.stale_now("newt")
        self.assertEqual((remove, list(held)), ([whip], [tool]))
        self.assertEqual(idb.stale_now("tcl")[1], [])
        with mock.patch("sys.stdout", io.StringIO()) as out:
            self.assertEqual(idb.cmd_stale(["--remove", "--yes"]), 0)
        self.assertIn("1 file of tcl can go now", out.getvalue())
        self.assertEqual(idb.stale_now("tcl")[1], [tcl_old])


class AnotherSystemsRecords(Base):
    """stale looks the files up on this system: with another's records, the list can
    be wrong, and --remove would remove this one's files."""
    def setUp(self):
        super().setUp()
        self.old = self.touch("usr/bin/gawk-5.4.1")
        self.old_install("gawk", "5.4.2", [self.old])
        idb.write_stale("gawk", {"from": "5.4.1", "to": "5.4.2", "date": LATER, "since": LATER, "held_all": None,
                                 "files": [self.old], "held": {}})

    def stale(self, *args) -> tuple[int, str]:
        with mock.patch("sys.stdout", io.StringIO()), mock.patch("sys.stderr", io.StringIO()) as err:
            return idb.cmd_stale(list(args)), err.getvalue()

    def test_refused(self):
        with settings.override(origin={"state_dir": "SOL_PKG_STATE"}):
            for args in (["--remove", "--yes"], ["gawk", "--remove"]):
                status, err = self.stale(*args)
                self.assertEqual(status, 2)
                self.assertIn("are not this system's", err)
                self.assertTrue(os.path.lexists(self.old))
            status, err = self.stale("gawk")
            self.assertEqual(status, 0)
            self.assertIn("warning:", err)
        self.assertEqual(self.stale("gawk", "--remove"), (0, ""))
        self.assertFalse(os.path.lexists(self.old))

    def test_which_records(self):
        env, setting = {"state_dir": "SOL_PKG_STATE"}, {"state_dir": "/etc/sol-pkg/sol-pkg.toml"}
        for state, origin, other in (("/var/lib/sol-pkg", env, False), ("/var/lib/lfs-installer", setting, False),
                                     ("/mnt/lfs/var/lib/sol-pkg", env, True), ("/tmp/copy", env, True),
                                     ("/mnt/lfs/var/lib/sol-pkg", setting, True), ("/srv/sol-pkg", setting, False)):
            with self.subTest(state=state, origin=origin), settings.override(state_dir=Path(state), origin=origin):
                self.assertEqual(idb.other_system(), state if other else None)


class AbiRebuilds(Base):
    """The packages an upgrade leaves without what they were built against are
    marked for a rebuild (runner.abi_rebuilds)."""
    def records(self, **pkgs) -> None:
        """installed.json with these packages: name=(version, options)."""
        self.write_db({n: {"version": v, "installed": {"date": LATER, "options": o, "files": f"files/{n}.list"}}
                       for n, (v, o) in pkgs.items()})

    def marks(self) -> dict:
        pkgs = json.loads((self.root / "installed.json").read_text())["installed_packages"]
        return {n: e["needs_rebuild"] for n, e in pkgs.items() if e.get("needs_rebuild")}

    def python_314(self) -> tuple[str, set[str]]:
        """Python 3.14, with meson's module in its site-packages and a file of its
        own there that zsh's build only modified (compiled)."""
        stdlib = self.touch("usr/lib/python3.14/os.py")
        meson = self.touch("usr/lib/python3.14/site-packages/mesonbuild/mesonmain.py")
        self.touch("usr/bin/zsh")
        idb.write_list("Python", [stdlib])
        idb.write_modified("Python", [])
        idb.write_dirs("Python", [str(self.fs / "usr/lib/python3.14"),
                                  str(self.fs / "usr/lib/python3.14/site-packages")])
        idb.write_sonames("Python", {"provides": {}, "needs": []})
        idb.write_list("meson", [meson])
        idb.write_list("zsh", [str(self.fs / "usr/bin/zsh"), stdlib])
        idb.write_modified("zsh", [stdlib])
        return stdlib, {stdlib, meson}

    def test_python_minor_upgrade(self):
        _, existing = self.python_314()
        self.records(Python=("3.14.7", {}), meson=("1.12.0", {}), zsh=("5.9", {}))
        start = time.time_ns()
        time.sleep(0.05)
        new = self.touch("usr/lib/python3.15/os.py")
        out = self.install("Python", "3.15.3", [new], existing, start)
        self.assertEqual(self.marks(), {"meson": ["Python"]})  # not zsh, which only modified a file there
        self.assertIn(f"note: 1 installed package has files in {self.fs}/usr/lib/python3.14, "
                      "which Python 3.15.3 installs nothing into", out)
        self.assertIn("marked for a rebuild: meson;", out)

    def test_directory_of_the_temporary_tools(self):
        """lfs_db: chapter 7's Python made /usr/lib/python3.14 and site-packages, so
        chapter 8's .dirs only has what it added there, such as pip's."""
        stdlib, existing = self.python_314()
        pip = self.touch("usr/lib/python3.14/site-packages/pip/__init__.py")
        idb.write_list("Python", [stdlib, pip])
        idb.write_modified("Python", [stdlib])
        idb.write_dirs("Python", [os.path.dirname(pip)])
        self.records(Python=("3.14.10", {}), meson=("1.12.0", {}), zsh=("5.9", {}))
        with self.subTest("another package's directory"):
            idb.write_dirs("other", [str(self.fs / "usr/lib/python3.14")])
            self.assertEqual(idb.dirs_of_others("Python"), {str(self.fs / "usr/lib/python3.14")})
            idb.write_dirs("other", None)
        start = time.time_ns()
        time.sleep(0.05)
        self.install("Python", "3.15.3", [self.touch("usr/lib/python3.15/os.py")], existing | {pip}, start)
        self.assertEqual(self.marks(), {"meson": ["Python"]})

    def test_extension_modules_elsewhere(self):
        # gobject-introspection's _giscanner (glib2) is built for cpython-314 outside
        # python3.14; psutil's abi3 module in drkonqi loads in any Python 3
        _, existing = self.python_314()
        dynload = self.touch("usr/lib/python3.14/lib-dynload/_ssl.cpython-314-x86_64-linux-gnu.so")
        idb.write_list("Python", idb.read_list(idb.list_path("Python")) + [dynload])
        giscanner = self.touch("usr/lib/gobject-introspection/giscanner/_giscanner.cpython-314-x86_64-linux-gnu.so")
        idb.write_list("glib2", [giscanner])
        idb.write_list("plasma-all", [self.touch("opt/kf6/share/drkonqi/gdb/python/psutil/_psutil_linux.abi3.so")])
        self.records(Python=("3.14.7", {}), meson=("1.12.0", {}), zsh=("5.9", {}), glib2=("2.88.1", {}),
                     **{"plasma-all": ("6.6.5", {})})
        start = time.time_ns()
        time.sleep(0.05)
        new = [self.touch("usr/lib/python3.15/os.py"),
               self.touch("usr/lib/python3.15/lib-dynload/_ssl.cpython-315-x86_64-linux-gnu.so")]
        out = self.install("Python", "3.15.3", new, existing | {dynload, giscanner}, start)
        self.assertEqual(self.marks(), {"meson": ["Python"], "glib2": ["Python"]})
        self.assertIn(f"note: 1 installed package has modules built for cpython-314, which Python 3.15.3 "
                      f"doesn't load: glib2 ({giscanner})", out)

    def test_built_again_after_the_upgrade(self):
        """Python 3.15 and a module rebuilt for it still list 3.14's files (they stay
        until removed): installing either again marks nothing, or each would mark the
        other for ever (Python and markupsafe, cython and glib2)."""
        stdlib, existing = self.python_314()
        dynload = self.touch("usr/lib/python3.14/lib-dynload/_ssl.cpython-314-x86_64-linux-gnu.so")
        lib = test_elf.make_elf(self.fs / "usr/lib/libpython3.14.so.1.0", "libpython3.14.so.1.0")
        idb.write_list("Python", [stdlib, dynload, lib])
        idb.write_sonames("Python", runner.elf.sonames([lib]))
        site = "lib/python3.{}/site-packages/{}.cpython-3{}-x86_64-linux-gnu.so"
        for n in ("markupsafe", "cython"):
            idb.write_list(n, [self.touch("usr/" + site.format(14, n, 14))])
            idb.write_modified(n, [])
            idb.write_dirs(n, [])
            existing |= set(idb.read_list(idb.list_path(n)))
        idb.write_sonames("gdb", {"provides": {}, "needs": ["libpython3.14.so.1.0"]})
        # its own copy, which gdb doesn't find
        idb.write_sonames("kitty", {"provides": {"/opt/kitty/lib/libpython3.14.so.1.0": "libpython3.14.so.1.0"}, "needs": []})
        self.records(Python=("3.14.10", {}), markupsafe=("3.0.3", {}), cython=("3.2.9", {}), meson=("1.12.0", {}),
                     gdb=("17.2", {}), kitty=("0.51.1", {}))

        def build(name, version, *rels):
            start = time.time_ns()
            time.sleep(0.05)
            old = set(idb.read_list(idb.list_path(name)))
            self.install(name, version, [self.touch(r) for r in rels], existing | old, start)
            time.sleep(0.05)
        python = ("usr/lib/python3.15/os.py", "usr/lib/python3.15/lib-dynload/_ssl.cpython-315-x86_64-linux-gnu.so")
        build("Python", "3.15.3", *python)
        self.assertEqual(self.marks(), {n: ["Python"] for n in ("markupsafe", "cython", "meson", "gdb")})
        build("markupsafe", "3.0.4", "usr/" + site.format(15, "markupsafe", 15))
        self.assertEqual(self.marks(), {n: ["Python"] for n in ("cython", "meson", "gdb")})  # nor marked by markupsafe
        build("cython", "3.3.2", "usr/" + site.format(15, "cython", 15))
        idb.cmd_unmark(["meson", "gdb"])
        for name, version, rels in (("Python", "3.15.3", python),
                                    ("cython", "3.3.2", ["usr/" + site.format(15, "cython", 15)]),
                                    ("Python", "3.15.3", python)):
            build(name, version, *rels)
            self.assertEqual(self.marks(), {}, name)

    def test_scripts_of_the_old_interpreter(self):
        """Plasma's firewall helper starts with #!/usr/bin/python3.14, outside
        python3.14: marked too, or removing Python 3.14's files would break it."""
        stdlib, existing = self.python_314()
        old = self.touch("usr/bin/python3.14")
        idb.write_list("Python", [stdlib, old])

        def script(rel, first, mode=0o755):
            path = Path(self.touch(rel))
            path.write_text(f"{first}\nimport sys\n")
            path.chmod(mode)
            return str(path)
        helper = script("opt/kf6/libexec/helper.py", f"#!{old}")
        idb.write_list("plasma-all", [helper])
        idb.write_list("flatpak", [script("var/lib/flatpak/runtime/files/bin/pydoc3.14", f"#!{old}")])
        idb.write_list("env", [script("usr/bin/a", "#!/usr/bin/env -S python3.14 -u")])
        idb.write_list("any", [script("usr/bin/b", "#!/usr/bin/env python3"), script("usr/bin/c", f"#!{old}", 0o644)])
        idb.write_list("rebuilt", [left := script("usr/bin/d-1.0", f"#!{old}")])
        idb.write_stale("rebuilt", {"files": [], "held": {left: "x"}})
        self.records(Python=("3.14.10", {}), meson=("1.12.0", {}), env=("1", {}), any=("1", {}), rebuilt=("1", {}),
                     flatpak=("1.18.1", {}), **{"plasma-all": ("6.7.4", {})})
        self.enterContext(mock.patch.object(idb, "VAR", str(self.fs / "var") + "/"))
        start = time.time_ns()
        time.sleep(0.05)
        out = self.install("Python", "3.15.3", [self.touch("usr/lib/python3.15/os.py"), self.touch("usr/bin/python3.15")],
                           existing | {old}, start)
        self.assertEqual(self.marks(), {n: ["Python"] for n in ("meson", "env", "plasma-all")})
        self.assertIn(f"note: 2 installed packages have programs run by {old}, which Python 3.15.3 doesn't install: "
                      f"env ({self.fs}/usr/bin/a), plasma-all ({helper})", out)

    def test_shared_data_is_not_built_against(self):
        # vim's install leaves its icons alone when they are there: nothing of the
        # new version is in /usr/share/icons, which it created, but Dolphin's icon
        # there isn't lost
        icon = self.touch("usr/share/icons/hicolor/48x48/apps/gvim.png")
        idb.write_list("vim", [icon])
        idb.write_modified("vim", [])
        idb.write_dirs("vim", [str(self.fs / "usr/share/icons"), str(self.fs / "usr/share/icons/hicolor/48x48/apps")])
        idb.write_list("dolphin", [self.touch("usr/share/icons/hicolor/scalable/apps/dolphin.svg")])
        self.records(vim=("9.2.1025", {}), dolphin=("26.04.3", {}))
        start = time.time_ns()
        time.sleep(0.05)
        self.install("vim", "9.2.1434", [self.touch("usr/bin/vim")], {icon}, start)
        self.assertEqual(self.marks(), {})
        self.assertEqual(idb.built_against_dirs(["/usr/share/icons", "/usr/lib/python3.14", "/usr/share/vala-0.56",
                                                 "/usr/lib/ruby/gems/4.0.0", "/usr/lib"], "0.56.19"),
                         {"/usr/lib/python3.14", "/usr/share/vala-0.56", "/usr/lib/ruby/gems/4.0.0"})

    def test_no_files_left_behind_there(self):
        # a reinstall writes nothing into glib2's /usr/lib/gio/modules, which it
        # creates empty, nor into frameworks6's mime/application, whose files
        # update-mime-database rewrote since: neither is abandoned
        gio, mime = self.fs / "usr/lib/gio/modules", self.fs / "opt/kf6/share/mime/application"
        schema = self.touch("usr/share/glib-2.0/schemas/gschema.dtd")
        xml = self.touch("opt/kf6/share/mime/application/x-kde.xml")
        idb.write_list("glib2", [schema])
        idb.write_dirs("glib2", [str(gio.parent), str(gio)])
        idb.write_list("frameworks6", [xml])
        idb.write_dirs("frameworks6", [str(mime)])
        idb.write_list("gvfs", [self.touch("usr/lib/gio/modules/libgvfsdbus.so")])
        idb.write_list("plasma-all", [self.touch("opt/kf6/share/mime/application/x-smb.xml")])
        date = (datetime.now() - timedelta(seconds=10)).isoformat(timespec="seconds")
        self.write_db({n: {"version": v, "installed": {"date": date, "options": {}, "files": f"files/{n}.list"}}
                       for n, v in (("glib2", "2.88.3"), ("frameworks6", "6.29.0"), ("gvfs", "1.58"),
                                    ("plasma-all", "6.6.5"))})
        Path(xml).write_text("rewritten")  # by update-mime-database, for plasma-all, after the install
        start = time.time_ns()
        time.sleep(0.05)
        self.install("glib2", "2.88.3", [self.touch("usr/share/glib-2.0/schemas/gschema.dtd")], {schema}, start)
        start = time.time_ns()
        time.sleep(0.05)
        self.install("frameworks6", "6.29.0", [self.touch("opt/kf6/bin/kf6")], {xml}, start)
        self.assertEqual(self.marks(), {})

    def test_stale_files_wait_for_the_rebuilds(self):
        # Python 3.14's files are what meson's script still runs with: left alone
        # until meson, marked for a rebuild after Python, is rebuilt (or unmarked)
        stdlib, existing = self.python_314()
        self.records(Python=("3.14.7", {}), meson=("1.12.0", {}), zsh=("5.9", {}))
        start = time.time_ns()
        time.sleep(0.05)
        out = self.install("Python", "3.15.3", [self.touch("usr/lib/python3.15/os.py")], existing, start)
        why = "meson is still marked for a rebuild after Python"
        self.assertIn(f"note: of the files not reinstalled, 1 is left alone (1: {why});", out)
        self.assertEqual(idb.read_stale("Python")["held"], {stdlib: why})
        self.assertEqual(idb.stale_now("Python")[1:], ([], {stdlib: why}))
        with mock.patch("sys.stdout", io.StringIO()):
            idb.cmd_unmark(["meson"])
        self.assertEqual(idb.stale_now("Python")[1:], ([stdlib], {}))

    def test_record_without_directories(self):
        # Python installed before directories were recorded: those named after
        # its version count (versioned_dirs), not /usr/lib
        _, existing = self.python_314()
        idb.write_dirs("Python", None)
        self.records(Python=("3.14.7", {}), meson=("1.12.0", {}), zsh=("5.9", {}))
        start = time.time_ns()
        time.sleep(0.05)
        out = self.install("Python", "3.15.3", [self.touch("usr/lib/python3.15/os.py")], existing, start)
        self.assertEqual(self.marks(), {"meson": ["Python"]})
        self.assertIn(f"files in {self.fs}/usr/lib/python3.14,", out)
        self.assertEqual(idb.versioned_dirs(["/usr/lib/python3.14/os.py", "/usr/lib/libpython3.14.so"], "3.14.7"),
                         {"/usr/lib/python3.14"})
        self.assertEqual(idb.versioned_dirs(["/usr/lib/perl5/5.44/core_perl/x.pm"], "5.44.0"), {"/usr/lib/perl5/5.44"})

    def test_versioned_dirs_whole_versions(self):
        # jinja2 3.1.6's modules in python3.14 (3.1 is a part of 3.14): only its
        # dist-info is named after it; nor is 3.1.7's directory 3.1.6's
        site = "/usr/lib/python3.14/site-packages"
        self.assertEqual(idb.versioned_dirs([f"{site}/jinja2/__init__.py", f"{site}/jinja2-3.1.6.dist-info/RECORD",
                                             "/usr/share/doc/x-3.1.7/a", "/usr/share/doc/y-13.1/a"], "3.1.6"),
                         {f"{site}/jinja2-3.1.6.dist-info"})

    def test_not_with_other_options(self):
        # docs off can leave a shared directory (/usr/share/gtk-doc) without the package's files
        _, existing = self.python_314()
        self.records(Python=("3.14.7", {"docs": True}), meson=("1.12.0", {}))
        start = time.time_ns()
        time.sleep(0.05)
        self.install("Python", "3.15.3", [self.touch("usr/lib/python3.15/os.py")], existing, start,
                     options={"docs": False})
        self.assertEqual(self.marks(), {})

    def test_soname_gone(self):
        old = test_elf.make_elf(self.fs / "usr/lib/libfoo.so.1.0", "libfoo.so.1")
        compat = test_elf.make_elf(self.fs / "usr/lib/libfoo-compat.so.0.0", "libfoo-compat.so.0")
        idb.write_list("foo", [old, compat])
        idb.write_modified("foo", [])
        idb.write_sonames("foo", runner.elf.sonames([old, compat]))
        idb.write_sonames("bar", {"provides": {}, "needs": ["libfoo.so.1"]})
        idb.write_sonames("baz", {"provides": {}, "needs": ["libfoo-compat.so.0"]})
        idb.write_sonames("compat", {"provides": {str(self.fs / "usr/lib/libfoo-compat.so.0"): "libfoo-compat.so.0"},
                                     "needs": []})
        self.records(foo=("1.0", {}), bar=("1", {}), baz=("1", {}), compat=("1", {}))
        start = time.time_ns()
        time.sleep(0.05)
        new = test_elf.make_elf(self.fs / "usr/lib/libfoo.so.2.0", "libfoo.so.2")
        out = self.install("foo", "2.0", [new], {old, compat}, start)
        # baz's libfoo-compat.so.0 is still there, from compat
        self.assertEqual(self.marks(), {"bar": ["foo"]})
        self.assertIn("note: 1 installed package needs libfoo.so.1, which foo 2.0 no longer provides", out)
        # the old library stays until bar is rebuilt
        self.assertEqual(idb.read_stale("foo")["held"][old], "libfoo.so.1 is still needed by bar")

    def test_soname_gone_without_sonames(self):
        """Packages installed before .sonames were recorded (lfs_db's chapter 8, by
        0.5.x) get them from their lists: tcl 9 marks expect, which needs
        libtcl8.6.so, and the old library stays until it is rebuilt."""
        old = test_elf.make_elf(self.fs / "usr/lib/libtcl8.6.so", "libtcl8.6.so")
        expect = test_elf.make_elf(self.fs / "usr/bin/expect", needed=["libtcl8.6.so", "libc.so.6"],
                                   e_type=runner.elf.ET_EXEC)
        idb.write_list("tcl", [old])
        idb.write_modified("tcl", [])
        idb.write_list("expect", [expect])
        idb.write_modified("expect", [])
        self.records(tcl=("8.6.18", {}), expect=("5.45.4", {}))
        start = time.time_ns()
        time.sleep(0.05)
        new = test_elf.make_elf(self.fs / "usr/lib/libtcl9.0.so", "libtcl9.0.so")
        self.install("tcl", "9.0.4", [new], {old, expect}, start)
        self.assertEqual(self.marks(), {"expect": ["tcl"]})
        self.assertEqual(idb.read_stale("tcl")["held"][old], "libtcl8.6.so is still needed by expect")
        self.assertEqual(idb.read_sonames("expect")["needs"], ["libc.so.6", "libtcl8.6.so"])  # saved

    def test_libraries_without_a_soname(self):
        """vegalfs's tcl 9: Tcl's libraries have no soname, so what links
        libtcl8.6.so needs that file name; expect's build touched it, which doesn't
        make it expect's; and graphviz's .sonames, written before libraries without a
        soname counted, is worked out again. All three are marked, and the old
        library stays until they are rebuilt."""
        old = test_elf.make_elf(self.fs / "usr/lib/libtcl8.6.so", None, ["libc.so.6"])
        expect = test_elf.make_elf(self.fs / "usr/bin/expect", None, ["libtcl8.6.so"], e_type=runner.elf.ET_EXEC)
        dot = test_elf.make_elf(self.fs / "usr/lib/libtcldot.so.0", "libtcldot.so.0", ["libtcl8.6.so"])
        idb.write_list("tcl", [old])
        idb.write_modified("tcl", [])
        idb.write_list("expect", [expect, old])
        idb.write_modified("expect", [old])
        idb.write_list("graphviz", [dot])
        idb.write_modified("graphviz", [])
        idb.write_sonames("graphviz", {"provides": {dot: "libtcldot.so.0"}, "needs": []})  # by 0.5.x's elf
        self.records(tcl=("8.6.18", {}), expect=("5.45.4", {}), graphviz=("14.1.2", {}))
        start = time.time_ns()
        time.sleep(0.05)
        new = test_elf.make_elf(self.fs / "usr/lib/libtcl9.0.so", None, ["libc.so.6"])
        out = self.install("tcl", "9.0.4", [new], {old, expect, dot}, start)
        self.assertEqual(idb.read_sonames("tcl")["provides"], {old: "libtcl8.6.so", new: "libtcl9.0.so"})
        self.assertEqual(self.marks(), {"expect": ["tcl"], "graphviz": ["tcl"]})
        self.assertIn("note: 2 installed packages need libtcl8.6.so, which tcl 9.0.4 no longer provides", out)
        self.assertEqual(idb.read_stale("tcl")["held"][old], "libtcl8.6.so is still needed by expect, graphviz")
        self.assertEqual(idb.read_sonames("expect")["provides"], {})
        self.assertEqual(idb.read_sonames("graphviz")["needs"], ["libtcl8.6.so"])
        # the report of a tcl installed before this: re-sorted with what is known now
        report = idb.read_stale("tcl")
        idb.write_stale("tcl", {**report, "files": [old], "held": {}})
        idb.write_sonames("tcl", {"provides": {}, "needs": ["libc.so.6"]})
        _, remove, held = idb.stale_now("tcl")
        self.assertEqual((remove, list(held)), ([], [old]))

    def test_not_after_an_incomplete_build(self):
        _, existing = self.python_314()
        self.records(Python=("3.14.7", {}), meson=("1.12.0", {}))
        start = time.time_ns()
        time.sleep(0.05)
        self.install("Python", "3.15.3", [self.touch("usr/lib/python3.15/os.py")], existing, start, skipped=[0])
        self.assertEqual(self.marks(), {})

    def test_abandoned_dirs(self):
        old = ["/usr/lib/python3.14", "/usr/lib/python3.14/site-packages", "/usr/include/python3.14",
               "/usr/share/doc/foo"]
        self.assertEqual(idb.abandoned_dirs(old, ["/usr/share/doc/foo/index.html", "/usr/lib/python3.15/os.py"]),
                         ["/usr/include/python3.14", "/usr/lib/python3.14"])


if __name__ == "__main__":
    unittest.main()
