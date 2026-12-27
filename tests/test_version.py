"""version.py: lib/VERSION plus the git commit; install.sh's stamped copy as it is."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))

import version  # noqa: E402


class Version(unittest.TestCase):
    def setUp(self):
        version.version.cache_clear()
        self.addCleanup(version.version.cache_clear)
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)
        (self.root / "lib").mkdir()
        (self.root / "lib" / "VERSION").write_text("0.1.0\n")

    def no_git_program(self):
        return mock.patch.object(subprocess, "run", side_effect=OSError("no git"))

    def test_this_checkout(self):
        self.assertRegex(version.version(), r"^\d+\.\d+\.\d+ \(git [0-9a-f]{7}(, modified)?\)$")

    def test_no_checkout(self):
        self.assertEqual(version.version(self.root), "0.1.0")

    def test_stamped_by_install_sh(self):
        (self.root / "lib" / "VERSION").write_text("0.1.0 (git c0e7c05)\n")
        self.assertEqual(version.version(self.root), "0.1.0 (git c0e7c05)")

    def test_release_tarball(self):
        # no .git: git archive wrote the commit into VERSION.git (export-subst)
        (self.root / "lib" / "VERSION.git").write_text("5ff08c3\n")
        self.assertEqual(version.version(self.root), "0.1.0 (git 5ff08c3)")
        version.version.cache_clear()
        (self.root / "lib" / "VERSION.git").write_text("$Format:%h$\n")  # not filled in: a plain copy
        self.assertEqual(version.version(self.root), "0.1.0")

    @unittest.skipUnless((ROOT / ".git").exists(), "not a git checkout")
    def test_archive_fills_in_the_commit(self):
        # .gitattributes: lib/VERSION.git export-subst, and the repo's copy is the placeholder.
        # In a release tarball the commit is filled in, and .gitattributes left out.
        self.assertIn("lib/VERSION.git export-subst", (ROOT / ".gitattributes").read_text().splitlines())
        self.assertEqual((ROOT / "lib" / "VERSION.git").read_text().strip(), "$Format:%h$")

    def test_checkout_without_git(self):
        # the LFS chroot has no git: the commit from .git itself
        git = self.root / ".git"
        (git / "refs" / "heads").mkdir(parents=True)
        (git / "HEAD").write_text("ref: refs/heads/main\n")
        (git / "refs" / "heads" / "main").write_text("c0e7c05aaaabbbbccccddddeeeeffff00001111\n")
        with self.no_git_program():
            self.assertEqual(version.version(self.root), "0.1.0 (git c0e7c05)")
        version.version.cache_clear()
        (git / "refs" / "heads" / "main").unlink()  # after git gc: in packed-refs
        (git / "packed-refs").write_text("# pack-refs with: peeled\n"
                                         "0e6941a1111222233334444555566667777888 refs/heads/main\n")
        with self.no_git_program():
            self.assertEqual(version.version(self.root), "0.1.0 (git 0e6941a)")

    def test_recorded_by_the_runner(self):
        import io
        import json
        import runner
        import settings
        with tempfile.TemporaryDirectory() as d:
            installed = Path(d) / "installed.json"
            installed.write_text(json.dumps({"installed_groups": [], "installed_packages": {}}))
            with settings.override(state_dir=Path(d)), \
                    mock.patch("sys.stdout", io.StringIO()):
                record = runner.RunRecord([], skip_tests=False)
                data = {"meta": {"version": "1.0", "dependencies": {}}, "installation": []}
                opts = {"values": {}, "skip_tests": False, "reason": "requested"}
                runner.finish_install("pkg", data, None, opts, [], [], 60)  # None: no file scan
            rec = json.loads(installed.read_text())["installed_packages"]["pkg"]["installed"]
        self.assertEqual(record.data["sol_pkg"], version.version())
        self.assertEqual(rec["sol_pkg"], version.version())


if __name__ == "__main__":
    unittest.main()
