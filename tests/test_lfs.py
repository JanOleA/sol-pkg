"""LFS chapter 8 (lfs_db): {setting:NAME} values, a package database's
settings.json, the runner without Python's compression modules, the importer on
the LFS book (skipped when it isn't in books/), and bookdiff's chain."""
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
            Path(d, "settings.json").write_text('{"book": "lfs", "sources_dir": "/sources"}')
            self.assertEqual(settings.db_settings(Path(d))["sources_dir"], "/sources")

    def test_parallel_make(self):
        import pwd
        user = pwd.getpwuid(0)
        env = runner.make_env("root", user, Path("/tmp"), 6)
        self.assertEqual((env["MAKEFLAGS"], env["TESTSUITEFLAGS"]), ("-j6", "-j6"))
        self.assertNotIn("MAKEFLAGS", runner.make_env("root", user, Path("/tmp")))

    def test_root_build_user_keeps_ownership(self):
        # chapter 8 runs `chown -R tester .` before su tester -c "make check"
        import pwd
        with mock.patch.object(runner.subprocess, "run") as run:
            runner.chown_tree(Path("/tmp"), pwd.getpwuid(0))
            run.assert_not_called()
            runner.chown_tree(Path("/tmp"), pwd.struct_passwd(("builder", "x", 1000, 1000, "", "/home/b", "/bin/bash")))
            run.assert_called_once()


class WithoutCompressionModules(unittest.TestCase):
    def test_source_layout_asks_tar(self):
        # chapter 7's Python, which runs chapter 8, may lack zlib/bz2/lzma
        with tempfile.TemporaryDirectory() as d:
            src = Path(d, "src"); (src / "foo-1.0").mkdir(parents=True)
            (src / "foo-1.0" / "configure").write_text("x")
            archive = Path(d, "foo-1.0.tar.gz")
            with tarfile.open(archive, "w:gz") as tf:
                tf.add(src / "foo-1.0", arcname="foo-1.0")
            with mock.patch.object(runner, "SOURCES_DIR", Path(d)), \
                    mock.patch.object(runner.tarfile, "open", side_effect=tarfile.CompressionError("no zlib")):
                self.assertEqual(runner.source_layout(archive, "foo-1.0"), (Path(d) / "foo-1.0", Path(d)))
            # Python 3.14: a missing module is a ReadError that lists each method tried
            with mock.patch.object(runner, "SOURCES_DIR", Path(d)), \
                    mock.patch.object(runner.tarfile, "open", side_effect=tarfile.ReadError("no bz2")):
                self.assertEqual(runner.source_layout(archive, "foo-1.0"), (Path(d) / "foo-1.0", Path(d)))
            bad = Path(d, "bad.tar.bz2"); bad.write_bytes(b"not an archive")
            with mock.patch.object(runner, "SOURCES_DIR", Path(d)), self.assertRaises(runner.RunnerError):
                runner.source_layout(bad, "bad")


class LfsBook(unittest.TestCase):
    def convert(self, page: str) -> dict:
        root = book("lfs")
        path, _ = b.find_page(root, page)
        self.assertEqual(path.parent.name, "chapter08")  # zlib.html is also in chapter 7
        conv = b.converters(path, root, b.parse_html(path.read_text()), [])[0]
        self.assertIsInstance(conv, b.LfsConverter)
        return conv.name, conv.convert()[1]

    def test_downloads_from_the_books_lists(self):
        _, d = self.convert("zlib")
        self.assertTrue(d["download"][0]["urls"][0].endswith("zlib-{version}.tar.gz"))
        self.assertRegex(d["download"][0]["sums"]["md5sum"], r"^[0-9a-f]{32}$")
        _, d = self.convert("glibc")
        files = [Path(i["urls"][0]).name for i in d["download"]]
        self.assertTrue(any(f.startswith("tzdata") for f in files), files)  # used by a step
        self.assertTrue(any(f.endswith(".patch") for f in files), files)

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


if __name__ == "__main__":
    unittest.main()
