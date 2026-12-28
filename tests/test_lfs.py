"""LFS chapter 8 (lfs_db) and chapters 5 to 7 (lfs_tools_db): {setting:NAME} values, a package database's
settings.json, the runner without Python's compression modules, the importer on
the LFS book (skipped when it isn't in books/), and bookdiff's chain."""
import io
import json
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "lib"), str(ROOT / "dev")]

import blfs_import as b  # noqa: E402
import bookdiff as bd  # noqa: E402
import settings  # noqa: E402
import runner  # noqa: E402
import system_config as sc  # noqa: E402
from tests.test_import import book  # noqa: E402


class Settings(unittest.TestCase):
    def test_fill(self):
        settings = {"timezone": "Europe/Oslo", "extra_locales": ["nb_NO.UTF-8", "sv_SE.UTF-8"]}
        self.assertEqual(runner.fill_settings("ln -sfv /usr/share/zoneinfo/{setting:timezone} /etc/localtime",
                                              settings, "step 1"),
                         "ln -sfv /usr/share/zoneinfo/Europe/Oslo /etc/localtime")
        self.assertEqual(runner.fill_settings("for l in {setting:extra_locales}; do :; done", settings, "s"),
                         "for l in nb_NO.UTF-8 sv_SE.UTF-8; do :; done")
        self.assertEqual(runner.fill_settings("echo ${setting}", settings, "s"), "echo ${setting}")
        with self.assertRaises(runner.RunnerError) as cm:
            runner.fill_settings("PAGE={setting:paper}", settings, "step 3")
        self.assertIn("'paper'", str(cm.exception))

    def test_not_needed_when_the_option_is_off(self):
        data = {"meta": {"version": "1", "dependencies": {}}, "download": [],
                "installation": ["root[opt:tz]: ln -sfv {setting:timezone} /etc/localtime", "root: true"],
                "options": {"tz": {"description": "t"}}}
        _, steps = runner.filled_steps(data, {"tz": (False, "default")}, {})
        self.assertIn("{setting:timezone}", steps[0].body)  # left as it is: it won't run
        with self.assertRaises(runner.RunnerError):
            runner.filled_steps(data, {"tz": (True, "x")}, {})

    def test_config_settings_table(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "lfs.toml"
            p.write_text('[settings]\ntimezone = "UTC"\nextra_locales = ["nb_NO.UTF-8"]\n')
            self.assertEqual(sc.load(p).settings, {"timezone": "UTC", "extra_locales": ["nb_NO.UTF-8"]})
            p.write_text('[settings]\ntimezone = 3\n')
            with self.assertRaises(sc.ConfigError):
                sc.load(p)

    def test_database_settings(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(settings.db_settings(Path(d)), {})
            Path(d, "settings.json").write_text('{"book": "lfs", "sources_dir": "/sources", "chapters": ["chapter08"]}')
            self.assertEqual(settings.db_settings(Path(d))["sources_dir"], "/sources")
            Path(d, "settings.json").write_text('{"chapters": "chapter08"}')
            with self.assertRaises(settings.SettingsError):
                settings.db_settings(Path(d))
        self.assertNotIn("chapters", settings.PER_DB_KEYS)  # it describes the database

    def test_parallel_make(self):
        import pwd
        user = pwd.getpwuid(0)
        env = runner.make_env("root", user, Path("/tmp"), 6)
        self.assertEqual((env["MAKEFLAGS"], env["TESTSUITEFLAGS"]), ("-j6", "-j6"))
        self.assertNotIn("MAKEFLAGS", runner.make_env("root", user, Path("/tmp")))

    def test_lfs_and_the_profile(self):
        import pwd
        user = pwd.getpwuid(0)
        with tempfile.TemporaryDirectory() as d, \
                settings.override(lfs_dir=Path("/mnt/lfs"), profile=Path(d) / "profile.sh"):
            env = runner.make_env("user", user, Path("/tmp"))
            self.assertEqual((env["LFS"], env["__RUNNER_PROFILE"]), ("/mnt/lfs", str(Path(d) / "profile.sh")))
        with settings.override(lfs_dir=None, profile=Path("/etc/profile")):
            env = runner.make_env("user", user, Path("/tmp"))
            self.assertNotIn("LFS", env)
            self.assertEqual(env["__RUNNER_PROFILE"], "/etc/profile")

    def test_tools_profile(self):
        # the lfs user's environment from chapter 4, with LFS from lfs_dir
        profile = ROOT / "db" / "lfs_tools_db" / "profile.sh"
        import subprocess
        out = subprocess.run(["bash", "-c", f'source "{profile}"; echo "$LFS_TGT|$PATH|$CONFIG_SITE|$LC_ALL"'],
                             env={"LFS": "/mnt/lfs"}, capture_output=True, text=True)
        tgt, path, site, lc = out.stdout.strip().split("|")
        self.assertTrue(tgt.endswith("-lfs-linux-gnu"))
        self.assertTrue(path.startswith("/mnt/lfs/tools/bin:"))
        self.assertEqual((site, lc), ("/mnt/lfs/usr/share/config.site", "POSIX"))
        out = subprocess.run(["bash", "-c", f'source "{profile}"; echo reached'], env={}, capture_output=True, text=True)
        self.assertNotIn("reached", out.stdout)  # without LFS it stops

    def test_no_file_lists(self):
        # lfs_tools_db: its temporary tools are replaced in chapter 8, and the host isn't scanned
        import io
        with tempfile.TemporaryDirectory() as d:
            installed = Path(d) / "installed.json"
            installed.write_text(json.dumps({"installed_groups": [], "installed_packages": {}}))
            data = {"meta": {"version": "1.0", "dependencies": {}}, "installation": []}
            opts = {"values": {}, "skip_tests": False, "reason": "requested"}
            with settings.override(state_dir=Path(d), file_lists=False), mock.patch("sys.stdout", io.StringIO()), \
                    mock.patch.object(runner.installed_db, "scan_changed_during") as scan:
                runner.finish_install("pkg", data, [[0, None]], opts, [], [], 60)
            scan.assert_not_called()
            rec = json.loads(installed.read_text())["installed_packages"]["pkg"]["installed"]
            self.assertIsNone(rec["files"])

    def test_root_build_user_keeps_ownership(self):
        # chapter 8 runs `chown -R tester .` before su tester -c "make check"
        import pwd
        with tempfile.TemporaryDirectory() as d, mock.patch.object(runner.os, "lchown") as lchown:
            runner.chown_tree(Path(d), pwd.getpwuid(0))
            lchown.assert_not_called()
            runner.chown_tree(Path(d), pwd.struct_passwd(("builder", "x", 1000, 1000, "", "/home/b", "/bin/bash")))
            lchown.assert_called_once_with(Path(d), 1000, 1000)


# chroot DIR COMMAND...: records what it was given, as the chroot saw it, and moves
# the step to a subdirectory, as a `cd build` would (bash -c: just runs it)
FAKE_CHROOT = r'''#!/bin/bash
root=$1; shift
if [ "$2" = -c ]; then exec "$@"; fi
printf '%s\n' "$@" > "$root/argv"
env > "$root/env"
cp "$root$__RUNNER_STATE/cwd" "$root/cwd-seen"
echo /sources/demo-1.0/build > "$root$__RUNNER_STATE/cwd"
'''


class ChrootMode(unittest.TestCase):
    """"chroot": true (LFS chapter 7 after changingowner): the runner stays on the
    host and runs each step in lfs_dir's chroot, as root."""

    def setUp(self):
        import pwd
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "lfs"
        self.state = self.root / "sources/.state/demo-1.0"
        self.state.mkdir(parents=True)
        fake = Path(self.tmp.name) / "chroot"
        fake.write_text(FAKE_CHROOT)
        fake.chmod(0o755)
        patch = mock.patch.object(runner, "CHROOT", str(fake))
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(self.tmp.cleanup)
        self.root_user = pwd.getpwuid(0)

    def test_paths(self):
        self.assertEqual(runner.in_chroot(self.state, self.root), Path("/sources/.state/demo-1.0"))
        self.assertEqual(runner.in_chroot(self.root, self.root), Path("/"))
        self.assertEqual(runner.on_host("/sources/x", self.root), self.root / "sources/x")
        with self.assertRaisesRegex(runner.RunnerError, "can't see it"):
            runner.in_chroot(Path("/var/tmp"), self.root)

    def test_which_packages(self):
        self.assertIsNone(runner.chroot_root({"installation": []}))
        with settings.override(lfs_dir=self.root):
            self.assertEqual(runner.chroot_root({"chroot": True}), self.root)
        for lfs in (None, Path("/")):
            with settings.override(lfs_dir=lfs), self.assertRaisesRegex(runner.RunnerError, "lfs_dir"):
                runner.chroot_root({"chroot": True})

    def test_the_books_environment(self):
        # 7.4: env -i, HOME=/root, PATH=/usr/bin:/usr/sbin; nothing of the host's profile
        with settings.override(lfs_dir=self.root, profile=ROOT / "db/lfs_tools_db/profile.sh"), \
                mock.patch.dict("os.environ", {"LANG": "nb_NO.UTF-8", "TERM": "xterm"}):
            env = runner.make_env("root", self.root_user, self.state, 4, chroot=self.root)
        self.assertEqual(env["__RUNNER_STATE"], "/sources/.state/demo-1.0")
        self.assertEqual(env["__RUNNER_PROFILE"], "/etc/profile")
        self.assertEqual((env["HOME"], env["PATH"], env["TERM"], env["MAKEFLAGS"]),
                         ("/root", "/usr/bin:/usr/sbin", "xterm", "-j4"))
        self.assertNotIn("LFS", env)
        self.assertNotIn("LANG", env)

    def test_config_files_go_in_the_chroot(self):
        # createfiles' /etc/passwd: $LFS/etc/passwd, not the host's
        files = Path(self.tmp.name) / "createfiles"
        (files / "etc").mkdir(parents=True)
        (files / "etc/passwd").write_text("root:x:0:0:root:/root:/bin/bash\n")
        with mock.patch("sys.stdout", io.StringIO()):
            runner.install_config_file("{config-file:etc/passwd}", files, "root", self.root_user, self.root)
        self.assertEqual((self.root / "etc/passwd").read_text(), "root:x:0:0:root:/root:/bin/bash\n")

    def run_step(self, role="root", tags=()) -> int:
        import os
        import pwd
        (self.state / "vars.sh").write_text("")
        with settings.override(lfs_dir=self.root), mock.patch("sys.stdout", io.StringIO()):
            return runner.run_shell_step(2, role, "make", pwd.getpwuid(os.getuid()), self.state,
                                         Path(self.tmp.name) / "02-root.log", tags=tags, chroot=self.root)

    def test_a_step(self):
        (self.state / "cwd").write_text(f"{self.root}/sources/demo-1.0\n")
        self.assertEqual(self.run_step(), 0)
        self.assertEqual((self.root / "argv").read_text().split(),
                         ["/bin/bash", "/sources/.state/demo-1.0/step.sh"])
        # the step sees the chroot's paths; the runner gets the host's back
        self.assertEqual((self.root / "cwd-seen").read_text(), "/sources/demo-1.0\n")
        self.assertEqual((self.state / "cwd").read_text(), f"{self.root}/sources/demo-1.0/build\n")
        self.assertNotIn("LFS=", (self.root / "env").read_text())

    def test_resumed_after_a_stop_during_a_step(self):
        # the cwd file still has the chroot's view
        (self.state / "cwd").write_text("/sources/demo-1.0\n")
        self.assertEqual(self.run_step(), 0)
        self.assertEqual((self.root / "cwd-seen").read_text(), "/sources/demo-1.0\n")
        self.assertEqual((self.state / "cwd").read_text(), f"{self.root}/sources/demo-1.0/build\n")

    def test_only_root_steps(self):
        (self.state / "cwd").write_text(f"{self.root}/sources/demo-1.0\n")
        with self.assertRaisesRegex(runner.RunnerError, "as root"):
            self.run_step(role="user")
        with self.assertRaisesRegex(runner.RunnerError, "session-bus"):
            self.run_step(tags=["session-bus"])

    def test_baseline_from_the_chroots_bash(self):
        with settings.override(lfs_dir=self.root):
            runner.write_baseline(self.state, self.root_user, self.root)
        self.assertIn("BASH_VERSION", (self.state / "baseline").read_text().split())

    def test_no_file_list(self):
        # the scan would look at the host's files
        installed = Path(self.tmp.name) / "installed.json"
        installed.write_text(json.dumps({"installed_groups": [], "installed_packages": {}}))
        data = {"meta": {"version": "1.0", "dependencies": {}}, "installation": [], "chroot": True}
        opts = {"values": {}, "skip_tests": False, "reason": "requested"}
        with settings.override(state_dir=Path(self.tmp.name), file_lists=True), \
                mock.patch("sys.stdout", io.StringIO()), \
                mock.patch.object(runner.installed_db, "scan_changed_during") as scan:
            runner.finish_install("demo", data, [[0, None]], opts, [], [], 60)
        scan.assert_not_called()

    def test_kernfs_first(self):
        with self.assertRaisesRegex(runner.RunnerError, "bash"):
            runner.mount_kernfs(self.root)
        (self.root / "usr/bin").mkdir(parents=True)
        (self.root / "usr/bin/bash").touch()
        import lfs_host
        with mock.patch.object(lfs_host.Chroot, "mount", side_effect=lfs_host.PrepareError("not mounted")), \
                self.assertRaisesRegex(runner.RunnerError, "not mounted"):
            runner.mount_kernfs(self.root)


class WithoutCompressionModules(unittest.TestCase):
    def test_source_layout_asks_tar(self):
        # chapter 7's Python, which runs chapter 8, may lack zlib/bz2/lzma
        with tempfile.TemporaryDirectory() as d:
            src = Path(d, "src"); (src / "foo-1.0").mkdir(parents=True)
            (src / "foo-1.0" / "configure").write_text("x")
            archive = Path(d, "foo-1.0.tar.gz")
            with tarfile.open(archive, "w:gz") as tf:
                tf.add(src / "foo-1.0", arcname="foo-1.0")
            with settings.override(sources_dir=Path(d)), \
                    mock.patch.object(runner.tarfile, "open", side_effect=tarfile.CompressionError("no zlib")):
                self.assertEqual(runner.source_layout(archive, "foo-1.0"), (Path(d) / "foo-1.0", Path(d)))
            # Python 3.14: a missing module is a ReadError that lists each method tried
            with settings.override(sources_dir=Path(d)), \
                    mock.patch.object(runner.tarfile, "open", side_effect=tarfile.ReadError("no bz2")):
                self.assertEqual(runner.source_layout(archive, "foo-1.0"), (Path(d) / "foo-1.0", Path(d)))
            bad = Path(d, "bad.tar.bz2"); bad.write_bytes(b"not an archive")
            with settings.override(sources_dir=Path(d)), self.assertRaises(runner.RunnerError):
                runner.source_layout(bad, "bad")


class LfsBook(unittest.TestCase):
    def convert(self, page: str) -> dict:
        root = book("lfs")
        path, _ = b.find_page(root, page)
        self.assertEqual(path.parent.name, "chapter08")  # zlib.html is also in chapter 7
        conv = b.converters(path, root, b.parse_html(path.read_text()), [])[0]
        self.assertIsInstance(conv, b.LfsConverter)
        return conv.name, conv.convert()[1]

    def test_book_version(self):
        # a release book says 13.1-systemd; one rendered from a git checkout says what
        # git-version.sh made of `git describe`: r13.1-50-systemd, -wip with local changes
        cases = {"13.1-systemd": "13.1", "13.1": "13.1", "13.1-rc1-systemd": "13.1-rc1",
                 "r13.1-50-systemd": "r13.1-50", "r13.1-50-systemd-wip": "r13.1-50-wip"}
        with tempfile.TemporaryDirectory() as d:
            index = Path(d) / "index.html"
            for shown, version in cases.items():
                index.write_text(f'<h2 class="subtitle">\n      Version {shown}\n    </h2>')
                self.assertEqual(b.lfs_book_version(Path(d)), version, shown)
            index.write_text('<h2 class="subtitle">Version unknown-systemd</h2>')  # rendered without git
            with self.assertRaisesRegex(SystemExit, "git"):
                b.lfs_book_version(Path(d))

    def test_downloads_from_the_books_lists(self):
        _, d = self.convert("zlib")
        self.assertTrue(d["download"][0]["urls"][0].endswith("zlib-{version}.tar.gz"))
        self.assertRegex(d["download"][0]["sums"]["md5sum"], r"^[0-9a-f]{32}$")
        _, d = self.convert("glibc")
        files = [Path(i["urls"][0]).name for i in d["download"]]
        self.assertTrue(any(f.startswith("tzdata") for f in files), files)  # used by a step
        self.assertTrue(any(f.endswith(".patch") for f in files), files)

    def test_critical_test_suites_always_run(self):
        """The test suites LFS calls critical ("considered critical", GCC's "considered
        important") are [critical], not [test], so --skip-tests keeps them, and are
        may-fail (docs/lfs.md); the steps checking their results after them are
        ordinary [test] steps."""
        for page, cmd in (("glibc", "make check"), ("binutils", "make -k check"), ("gmp", "make check"),
                          ("mpfr", "make check"), ("gcc", 'su tester -c "PATH=$PATH make -k check"')):
            with self.subTest(page=page):
                _, d = self.convert(page)
                self.assertIn(f"root[critical,may-fail]: {cmd}", d["installation"])
        _, d = self.convert("glibc")
        self.assertIn('root[test,may-fail]: grep "Timed out" $(find -name \\*.out)', d["installation"])
        _, d = self.convert("gcc")
        self.assertIn("root: chown -R tester .", d["installation"])
        self.assertIn("root[test,may-fail]: ../contrib/test_summary -t", d["installation"])

    def test_steps(self):
        _, d = self.convert("gmp")
        steps = d["installation"]
        self.assertTrue(all(s.startswith("root") for s in steps))  # chapter 8 runs as root
        self.assertIn("root: make install", steps)                 # not [opt:docs] with make install-html
        self.assertIn("root[opt:docs]: make install-html", steps)
        self.assertTrue(all("may-fail" in s for s in steps if "[test" in s))
        _, d = self.convert("bash")
        self.assertFalse([s for s in d["installation"] if "exec /usr/bin/bash" in s])
        _, d = self.convert("shadow")
        self.assertFalse([s for s in d["installation"] if s.endswith(": passwd root")])
        self.assertTrue(any("passwd root" in n for n in d["notes"]))

    def test_rerunnable(self):
        # a reinstall of the same version (gawk's ln -sv stopped one)
        self.assertEqual(b.rerunnable("root: ln -sv gawk.1 /usr/share/man/man1/awk.1"),
                         "root: ln -sfnv gawk.1 /usr/share/man/man1/awk.1")
        self.assertEqual(b.rerunnable("root: ln -sfvr x /usr/lib/bfd-plugins/"), "root: ln -sfvr x /usr/lib/bfd-plugins/")
        self.assertEqual(b.rerunnable("root: mv /usr/share/doc/pkgconf{,-{version}}"),
                         "root: rm -rf /usr/share/doc/pkgconf-{version}\nmv /usr/share/doc/pkgconf{,-{version}}")
        self.assertEqual(b.rerunnable("root: mv -v /usr/bin/chroot /usr/sbin"), "root: mv -v /usr/bin/chroot /usr/sbin")
        # polkit's useradd stopped a rerun: the user was there from the first try
        self.assertEqual(b.rerunnable("root: useradd -c \"Owner\" -d /etc/polkit-1 -u 27 -g polkitd -s /bin/false polkitd"),
                         "root: getent passwd polkitd > /dev/null || useradd -c \"Owner\" -d /etc/polkit-1 -u 27 "
                         "-g polkitd -s /bin/false polkitd")
        self.assertEqual(b.rerunnable("root: groupadd -g 19 lpadmin"),
                         "root: getent group lpadmin > /dev/null || groupadd -g 19 lpadmin")
        for same in ("root: groupadd -g 102 dummy -U tester", "root: useradd -D --gid 999",
                     "root: getent group flatpak > /dev/null || groupadd -g 67 flatpak"):
            self.assertEqual(b.rerunnable(same), same)

    def test_rerunnable_twice(self):
        # LFS pages go through it twice (convert, then lfs_steps): pkgconf's doc mv
        # (and openssl's, before the book gave it DOCDIR) got two rm -rf lines
        for step in ("root[opt:docs]: mv -v /usr/share/doc/openssl /usr/share/doc/openssl-{version}",
                     "root: mv /usr/share/doc/pkgconf{,-{version}}", "root: ln -sv gawk.1 /usr/share/man/man1/awk.1",
                     "root: groupadd -g 19 lpadmin"):
            once = b.rerunnable(step)
            self.assertEqual(b.rerunnable(once), once)
        _, d = self.convert("pkgconf")
        docs = next(s for s in d["installation"] if "mv /usr/share/doc/pkgconf" in s)
        self.assertEqual(docs.count("rm -rf"), 1, docs)

    def test_doc_download_follows_its_steps(self):
        _, d = self.convert("tcl")
        html = next(i for i in d["download"] if "html" in i["urls"][0])
        self.assertEqual(html.get("option"), "docs")

    def test_names_and_order(self):
        name, _ = self.convert("libelf")
        self.assertEqual(name, "elfutils")  # as base-lfs calls it
        chain = [n for _, n in b.lfs_chapter8(book("lfs"))]
        self.assertEqual((chain[0], chain[2], chain[-1]), ("man-pages", "glibc", "e2fsprogs"))
        self.assertIn("flit_core", chain)
        self.assertEqual(len(chain), len(set(chain)))

    def test_bookdiff_adds_the_chain(self):
        _, _, draft, _ = bd.book_draft("zlib", {"lfs": book("lfs")})
        self.assertEqual(draft["meta"]["dependencies"]["required"][:1], ["glibc"])


class ManPages(unittest.TestCase):
    def test_scripts_are_installed_over_older_ones(self):
        """Its make install skips a script that is newer in /usr/bin than in the
        source, as the version before's is after an upgrade: the source's get a new
        date first. (Its pages are made during the install, so they are newer.)"""
        path, = (ROOT / "db" / "lfs_db").glob("*/man-pages.json")
        steps = json.loads(path.read_text())["installation"]
        install = next(i for i, s in enumerate(steps) if s.endswith("prefix=/usr install"))
        self.assertIn("root: touch src/bin/*", steps[:install])


class ReleaseFiles(unittest.TestCase):
    """The End (11.1): sol-release or lfs-release, one of them. Both name base-lfs's
    LFS book, so a move to a new book can't leave one behind; and appstream's
    operating system metainfo follows them."""
    END = ROOT / "db" / "lfs_db" / "the-end"

    def test_the_book_they_name(self):
        version = json.loads((ROOT / "db" / "install_db" / "groups.json").read_text())["base-lfs"]["version"]
        self.assertEqual((self.END / "sol-release" / "etc" / "lfs-release").read_text().strip(), version)
        self.assertIn(f'SOL_LFS_VERSION="{version}"', (self.END / "sol-release" / "etc" / "os-release").read_text())
        lfs = json.loads((self.END / "lfs-release.json").read_text())
        steps = "\n".join(lfs["installation"]).replace("{version}", lfs["meta"]["version"])
        for line in (f"echo {version} > /etc/lfs-release", f'DISTRIB_RELEASE="{version}"', f'VERSION="{version}"',
                     f'PRETTY_NAME="Linux From Scratch {version}"'):
            self.assertIn(line, steps)
        for name in ("sol-release", "lfs-release"):
            meta = json.loads((self.END / f"{name}.json").read_text())["meta"]
            self.assertEqual((meta["version"], meta["dependencies"]["required"]),
                             (version.split("-")[0], ["e2fsprogs"]))   # after the whole chapter

    def test_the_codename_is_yours(self):
        data = json.loads((self.END / "lfs-release.json").read_text())
        steps = "\n".join(data["installation"])
        self.assertNotIn("<your name here>", steps)
        self.assertEqual(steps.count('CODENAME="{setting:release_codename}"'), 2)
        self.assertNotIn("default", data["settings"]["release_codename"])   # the plan stops without it

    def test_appstreams_metainfo(self):
        import xml.dom.minidom
        app = ROOT / "db" / "install_db" / "general-libraries" / "appstream"
        steps = json.loads(app.with_suffix(".json").read_text())["installation"]
        sol = [s for s in steps if "no.akerholm.sol.xml" in s]
        lfs = [s for s in steps if "org.linuxfromscratch.lfs.xml" in s]
        self.assertEqual([s.split(":")[0] for s in sol + lfs], ["root[if", "root[if-not"])
        self.assertTrue(sol[0].startswith("root[if:sol-release]:") and lfs[0].startswith("root[if-not:sol-release]:"))
        for text in ((app / "usr" / "share" / "metainfo" / "no.akerholm.sol.xml").read_text(),
                     lfs[0].split("<< EOF\n", 1)[1].rsplit("EOF", 1)[0]):
            xml.dom.minidom.parseString(text.encode())   # the book's has a <releases> too many

    def test_efibootmgrs_folder(self):
        """The book's EFIDIR=LFS, Sol with sol-release."""
        steps = json.loads((ROOT / "db" / "install_db" / "file-systems-and-disk-management" /
                            "efibootmgr.json").read_text())["installation"]
        for s in steps:
            self.assertIn("EFIDIR=Sol" if "[if:sol-release]" in s else "EFIDIR=LFS", s)
        self.assertEqual(len(steps), 4)


TOOLS_DB = {"book": "lfs", "chapters": ["chapter05", "chapter06", "chapter07"]}


class LfsTemporaryTools(unittest.TestCase):
    """Chapters 5 to 7 (lfs_tools_db): the cross toolchain and the temporary tools."""

    def convert(self, page: str) -> tuple[str, dict]:
        root = book("lfs")
        with settings.override(db_settings=TOOLS_DB):
            path, _ = b.find_page(root, page, b.db_chapters("lfs"))
        conv = b.converters(path, root, b.parse_html(path.read_text()), [])[0]
        return conv, conv.convert()[1]

    def test_pages_of_the_databases_chapters(self):
        root = book("lfs")
        self.assertEqual(b.find_page(root, "glibc", ["chapter05"])[0].parent.name, "chapter05")
        self.assertEqual(b.find_page(root, "glibc")[0].parent.name, "chapter08")  # lfs_db's
        with self.assertRaises(LookupError):
            b.find_page(root, "shadow", TOOLS_DB["chapters"])
        with settings.override(db_settings={"book": "blfs", "chapters": ["chapter05"]}):
            self.assertIsNone(b.db_chapters("lfs"))  # only for the database's book

    def test_chain_across_the_chapters(self):
        root = book("lfs")
        chain = [n for _, n in b.lfs_chain(root, TOOLS_DB["chapters"])]
        self.assertEqual((chain[0], chain[-1]), ("binutils-pass1", "cleanup"))
        for page in ("introduction", "kernfs", "chroot", "chapter07"):
            self.assertNotIn(page, chain)
        self.assertLess(chain.index("changingowner"), chain.index("creatingdirs"))
        self.assertEqual(len(chain), len(set(chain)))
        m4 = root / "chapter06" / "m4.html"
        self.assertEqual(b.lfs_previous(root, m4, TOOLS_DB["chapters"]), "gcc-libstdc++")
        self.assertIsNone(b.lfs_previous(root, m4, ["chapter08"]))  # its own chapter's chain: the first
        self.assertEqual(b.lfs_previous(root, root / "chapter08" / "zlib.html", None), "glibc")
        with settings.override(db_settings=TOOLS_DB):
            _, _, draft, _ = bd.book_draft("m4", {"lfs": root})
        self.assertEqual(draft["meta"]["dependencies"]["required"][:1], ["gcc-libstdc++"])

    def test_user_steps_in_chapters_5_and_6(self):
        conv, d = self.convert("gcc-pass1")
        self.assertIsInstance(conv, b.LfsConverter)
        self.assertTrue(all(s.startswith("user: ") for s in d["installation"]), d["installation"])
        files = [Path(i["urls"][0]).name for i in d["download"]]
        self.assertTrue(any(f.startswith("mpfr") for f in files), files)
        _, d = self.convert("gcc-pass2")
        # "If you are building on x86_64, ..." is about the machine, not a choice
        self.assertNotIn("options", d)
        self.assertTrue(any("lib64" in s and s.startswith("user: ") for s in d["installation"]))
        self.assertNotIn("chroot", d)
        _, d = self.convert("perl")
        self.assertTrue(all(s.startswith("root: ") for s in d["installation"]))
        self.assertIs(d["chroot"], True)  # chapter 7: the runner enters the chroot

    def test_setup_pages(self):
        conv, d = self.convert("cleanup")
        self.assertIsInstance(conv, b.LfsSetupConverter)
        self.assertEqual(d["download"], [])
        self.assertRegex(d["meta"]["version"], r"^r?\d+\.\d+(-[\w.]+)*$")  # 13.1, or r13.1-50 from a checkout
        steps = d["installation"]
        self.assertIn("root: rm -rf /tools", steps)
        # "remove the documentation" is no choice; leaving the chroot and the backup are yours
        self.assertFalse([s for s in steps if "[" in s.partition(":")[0]], steps)
        self.assertFalse([s for s in steps if "umount" in s or "tar -c" in s or s == "root: exit"], steps)
        conv, d = self.convert("createfiles")
        self.assertFalse([s for s in d["installation"] if "exec /usr/bin/bash" in s])
        self.assertIn("root: {config-file:etc/passwd}", d["installation"])
        self.assertIn("etc/group", conv.files)
        _, d = self.convert("creatingdirs")  # its FHS section is a note, not the commands
        self.assertTrue(any(s.startswith("root: mkdir -pv /{boot") for s in d["installation"]))
        self.assertIs(d["chroot"], True)
        _, d = self.convert("changingowner")
        self.assertTrue(d["installation"][0].startswith("root: chown --from lfs"))
        self.assertNotIn("chroot", d)  # on the host: it needs $LFS


if __name__ == "__main__":
    unittest.main()
