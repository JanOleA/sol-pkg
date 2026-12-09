"""settings.py: where each setting comes from (environment, /etc/sol-pkg/sol-pkg.toml,
the database's settings.json, defaults) and the checks on those files."""
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "lib"), str(ROOT / "dev")]

import settings as st  # noqa: E402


class Lookup(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        for db in ("install_db", "lfs_db"):
            (self.dir / db).mkdir()
        (self.dir / "lfs_db" / "settings.json").write_text(
            '{"book": "lfs", "sources_dir": "/sources", "build_user": "root", "parallel_make": true}')
        self.toml = self.dir / "sol-pkg.toml"

    def tearDown(self):
        self.tmp.cleanup()

    def load(self, toml: str = "", **env) -> st.Settings:
        self.toml.write_text(f'db_dir = "{self.dir}"\n' + toml)
        return st.load(env, self.toml)

    def test_defaults(self):
        s = st.load({}, self.dir / "none.toml")
        self.assertEqual((s.db_name, s.sources_dir, s.build_user, s.state_dir, s.sbu_minutes),
                         ("install_db", Path("/blfs_sources"), "builder", Path("/var/lib/sol-pkg"), 3))
        self.assertEqual(s.logs_dir, Path("/blfs_sources/.logs"))
        self.assertEqual(s.db_root, st.ROOT / "db" / "install_db")

    def test_machine_file(self):
        s = self.load('sources_dir = "/var/cache/src"\nlogs_dir = "/var/log/sol-pkg"\nsbu_minutes = 5\n'
                      'state_dir = "/var/lib/sol-pkg"\n')
        self.assertEqual((s.sources_dir, s.logs_dir, s.sbu_minutes, s.state_dir),
                         (Path("/var/cache/src"), Path("/var/log/sol-pkg"), 5, Path("/var/lib/sol-pkg")))
        self.assertEqual(s.db_root, self.dir / "install_db")
        self.assertEqual(s.origin["sources_dir"], str(self.toml))

    def test_database_settings_beat_the_top_level(self):
        s = self.load('sources_dir = "/var/cache/src"\nbuild_user = "builder"\n', SOL_PKG_DB="lfs_db")
        self.assertEqual((s.sources_dir, s.build_user, s.parallel_make), (Path("/sources"), "root", True))
        self.assertTrue(s.origin["sources_dir"].endswith("settings.json"))

    def test_db_table_beats_the_database(self):
        s = self.load('default_db = "lfs_db"\n[db.lfs_db]\nsources_dir = "/mnt/sources"\n')
        self.assertEqual((s.db_name, s.sources_dir, s.build_user), ("lfs_db", Path("/mnt/sources"), "root"))
        self.assertEqual(s.origin["sources_dir"], f"{self.toml} [db.lfs_db]")

    def test_environment_wins(self):
        s = self.load('default_db = "lfs_db"\nstate_dir = "/a"\nconfig = "/etc/x.toml"\n',
                      SOL_PKG_DB="install_db", SOL_PKG_STATE="/mnt/lfs/state", SOL_PKG_CONFIG="/tmp/c.toml")
        self.assertEqual((s.db_name, s.state_dir, s.config_path),
                         ("install_db", Path("/mnt/lfs/state"), Path("/tmp/c.toml")))

    def test_config_name(self):
        self.assertEqual(st.config_path("/abs/x.toml"), Path("/abs/x.toml"))
        expected = st.ETC_DIR / "no-such.toml" if (st.ETC_DIR / "no-such.toml").is_file() else st.ROOT / "no-such.toml"
        self.assertEqual(st.config_path("no-such.toml"), expected)

    def test_config_next_to_the_settings_file(self):
        # SOL_PKG_SETTINGS=$LFS/etc/sol-pkg/sol-pkg.toml on the host: lfs.toml is found beside it
        (self.dir / "lfs.toml").write_text("")
        s = self.load('config = "lfs.toml"\n')
        self.assertEqual(s.config_path, self.dir / "lfs.toml")
        s = self.load('config = "other.toml"\n')  # not there: as before
        expected = st.ETC_DIR / "other.toml" if (st.ETC_DIR / "other.toml").is_file() else st.ROOT / "other.toml"
        self.assertEqual(s.config_path, expected)
        s = self.load(SOL_PKG_CONFIG="lfs.toml")
        self.assertEqual(s.config_path, self.dir / "lfs.toml")

    def test_bad_files(self):
        for toml, msg in (('sbu_minutes = "five"\n', "'sbu_minutes' must be"),
                          ('build_user = true\n', "'build_user' must be"),
                          ('sources = "/x"\n', "unknown setting 'sources'"),
                          ('[db.lfs_db]\nbook = "lfs"\n', "unknown setting 'book'"),
                          ('db = "lfs_db"\n', "default_db"),
                          ('x = [\n', "")):
            with self.subTest(toml=toml), self.assertRaises(st.SettingsError) as cm:
                self.load(toml)
            self.assertIn(msg, str(cm.exception))
        (self.dir / "install_db" / "settings.json").write_text('{"sources": "/x"}')
        with self.assertRaises(st.SettingsError):
            self.load()

    def test_old_state_directory(self):
        old = self.dir / "lfs-installer"
        old.mkdir()
        with mock.patch.object(st, "OLD_STATE_DIR", old):
            s = self.load(f'state_dir = "{self.dir / "sol-pkg"}"\n')
            self.assertIsNone(st.moved_state_hint(s))  # set on purpose: no hint
            s = st.load({}, self.dir / "none.toml")
            s.state_dir = self.dir / "sol-pkg"  # the default, as if on the box
            hint = st.moved_state_hint(s)
            self.assertIn(f"mv {old} {self.dir / 'sol-pkg'}", hint)
            s.state_dir.mkdir()
            self.assertIsNone(st.moved_state_hint(s))  # moved

    def test_old_state_variable(self):
        s = self.load(LFS_INSTALLER_STATE="/old")
        self.assertEqual(s.state_dir, Path("/old"))
        s = self.load(LFS_INSTALLER_STATE="/old", SOL_PKG_STATE="/new")
        self.assertEqual(s.state_dir, Path("/new"))

    def test_records_per_database(self):
        # lfs_tools_db keeps its own installed.json: its glibc is not chapter 8's
        (self.dir / "lfs_db" / "settings.json").write_text('{"state_dir": "/mnt/lfs/tools-state"}')
        s = self.load('state_dir = "/var/lib/x"\n', SOL_PKG_DB="lfs_db")
        self.assertEqual(s.state_dir, Path("/mnt/lfs/tools-state"))
        self.assertEqual(s.installed_path, Path("/mnt/lfs/tools-state/installed.json"))
        s = self.load('state_dir = "/var/lib/x"\n[db.lfs_db]\nstate_dir = "/srv/s"\n', SOL_PKG_DB="lfs_db")
        self.assertEqual(s.state_dir, Path("/srv/s"))
        s = self.load('[db.lfs_db]\nstate_dir = "/srv/s"\n', SOL_PKG_DB="lfs_db", SOL_PKG_STATE="/e")
        self.assertEqual(s.state_dir, Path("/e"))
        self.assertEqual(self.load('state_dir = "/var/lib/x"\n').state_dir, Path("/var/lib/x"))

    def test_lfs_dir(self):
        (self.dir / "lfs_db" / "settings.json").write_text(
            '{"lfs_dir": "/mnt/lfs", "sources_dir": "{lfs_dir}/sources", "state_dir": "{lfs_dir}/sources/.st",'
            ' "profile": "profile.sh", "file_lists": false}')
        s = self.load(SOL_PKG_DB="lfs_db")
        self.assertEqual((s.lfs_dir, s.sources_dir, s.state_dir, s.logs_dir),
                         (Path("/mnt/lfs"), Path("/mnt/lfs/sources"), Path("/mnt/lfs/sources/.st"),
                          Path("/mnt/lfs/sources/.logs")))
        self.assertEqual(s.profile, self.dir / "lfs_db" / "profile.sh")  # in the database's directory
        self.assertFalse(s.file_lists)
        # another partition: the paths follow
        s = self.load('[db.lfs_db]\nlfs_dir = "/media/lfs"\n', SOL_PKG_DB="lfs_db")
        self.assertEqual((s.sources_dir, s.state_dir), (Path("/media/lfs/sources"), Path("/media/lfs/sources/.st")))
        # and the defaults for everyone else
        s = self.load()
        self.assertEqual((s.lfs_dir, s.profile, s.file_lists), (None, Path("/etc/profile"), True))
        with self.assertRaises(st.SettingsError) as cm:
            self.load('sources_dir = "{lfs_dir}/sources"\n')
        self.assertIn("lfs_dir is not set", str(cm.exception))

    def test_rows(self):
        rows = {k: (v, o) for k, v, o in self.load('sbu_minutes = 4.5\n').rows()}
        self.assertEqual(rows["sbu_minutes"], ("4.5", str(self.toml)))
        self.assertEqual(rows["build_user"], ("builder", "default"))
        self.assertEqual((rows["lfs_dir"][0], rows["file_lists"][0]), ("-", "true"))


class InEffect(unittest.TestCase):
    """settings.get(): read the first time a tool needs a setting, not when a module
    is imported; override() changes a setting and everything that follows from it."""

    def test_importing_reads_no_settings(self):
        with tempfile.TemporaryDirectory() as d:
            bad = Path(d, "sol-pkg.toml")
            bad.write_text("sbu_minutes = 'five'\n")
            env = {**os.environ, "SOL_PKG_SETTINGS": str(bad)}
            modules = "packages, deps, options, installed_db, runner, validate_db, system_config, status, completion"
            code = f"import sys; sys.path[:0] = {[str(ROOT / 'lib'), str(ROOT / 'dev')]!r}; import {modules}"
            imported = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True)
            self.assertEqual((imported.returncode, imported.stderr), (0, ""))
            used = subprocess.run([sys.executable, "-c", code + "; import settings; settings.get()"],
                                  env=env, capture_output=True, text=True)
        self.assertEqual(used.returncode, 1)
        self.assertIn("'sbu_minutes' must be", used.stderr)

    def test_override(self):
        before = st.get()
        with tempfile.TemporaryDirectory() as d, st.override(state_dir=Path(d), sbu_minutes=5) as s:
            self.assertIs(st.get(), s)
            self.assertEqual((s.installed_path, s.files_dir, s.lock_path, s.run_path),
                             (Path(d, "installed.json"), Path(d, "files"), Path(d, "runner.lock"), Path(d, "run.json")))
            self.assertEqual(s.sbu_minutes, 5)
            self.assertEqual(s.db_root, before.db_root)  # the others as they were
        self.assertIs(st.get(), before)
        self.assertEqual(before.state_dir, Path("/nonexistent/sol-pkg-tests"))  # tests/__init__.py

    def test_override_checks_names(self):
        with self.assertRaises(AttributeError), st.override(sbu_minute=5):
            pass
        with self.assertRaises(AttributeError), st.override(installed_path=Path("/x")):  # follows state_dir
            pass

    def test_a_package_database_given_by_override(self):
        import packages
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "cat").mkdir()
            (Path(d) / "cat" / "only.json").write_text("{}")
            with st.override(db_root=Path(d)):
                self.assertEqual(packages.load_index(), {"only": "cat/only.json"})
        self.assertIn("zsh", packages.load_index())


if __name__ == "__main__":
    unittest.main()
