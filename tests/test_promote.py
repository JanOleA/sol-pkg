"""promote.py: moving finished drafts, with their config files, into a database."""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "lib"), str(ROOT / "dev")]

import promote  # noqa: E402


class Promote(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.drafts = Path(tmp.name) / "drafts"
        self.db = Path(tmp.name) / "install_db"
        self.db.mkdir()

    def write(self, path: Path, data) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data) if not isinstance(data, str) else data)
        return path

    def run_promote(self, *names, **kw) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = promote.promote(list(names), self.drafts, self.db, **kw)
        return code, out.getvalue()

    def test_moves_draft_and_config_files_into_its_category(self):
        self.write(self.drafts / "security" / "sudo.json", {"meta": {}})
        self.write(self.drafts / "security" / "sudo" / "etc" / "sudoers", "root ALL=(ALL) ALL\n")
        code, out = self.run_promote("sudo")
        self.assertEqual(code, 0, out)
        self.assertTrue((self.db / "security" / "sudo.json").is_file())
        self.assertEqual((self.db / "security" / "sudo" / "etc" / "sudoers").read_text(), "root ALL=(ALL) ALL\n")
        self.assertFalse((self.drafts / "security").exists())  # emptied, so removed

    def test_draft_under_review_stays(self):
        self.write(self.drafts / "printing" / "gs.json", {"meta": {}, "_review": ["check this"]})
        code, out = self.run_promote("gs")
        self.assertEqual(code, 1)
        self.assertIn("_review", out)
        self.assertTrue((self.drafts / "printing" / "gs.json").is_file())
        self.assertFalse((self.db / "printing").exists())

    def test_all_moves_only_the_finished_ones(self):
        self.write(self.drafts / "printing" / "gs.json", {"meta": {}, "_review": ["check this"]})
        self.write(self.drafts / "networking-libraries" / "curl.json", {"meta": {}})
        code, out = self.run_promote(all_ready=True)
        self.assertEqual(code, 0, out)
        self.assertIn("left: gs", out)
        self.assertTrue((self.db / "networking-libraries" / "curl.json").is_file())
        self.assertTrue((self.drafts / "printing" / "gs.json").is_file())

    def test_existing_package_needs_force_and_keeps_its_place(self):
        self.write(self.db / "general-utilities" / "curl.json", {"meta": {"version": "1"}})
        self.write(self.db / "general-utilities" / "curl" / "kept.conf", "old\n")
        self.write(self.db / "general-utilities" / "curl" / "curlrc", "old\n")
        self.write(self.drafts / "networking-libraries" / "curl.json", {"meta": {"version": "2"}})
        self.write(self.drafts / "networking-libraries" / "curl" / "curlrc", "new\n")
        code, out = self.run_promote("curl")
        self.assertEqual(code, 1)
        self.assertIn("--force", out)
        self.assertEqual(json.loads((self.db / "general-utilities" / "curl.json").read_text())["meta"]["version"], "1")

        code, out = self.run_promote("curl", force=True)
        self.assertEqual(code, 0, out)
        target = self.db / "general-utilities"
        self.assertEqual(json.loads((target / "curl.json").read_text())["meta"]["version"], "2")
        self.assertEqual((target / "curl" / "curlrc").read_text(), "new\n")
        self.assertEqual((target / "curl" / "kept.conf").read_text(), "old\n")
        self.assertFalse((self.db / "networking-libraries").exists())

    def test_dry_run_moves_nothing(self):
        self.write(self.drafts / "networking-libraries" / "curl.json", {"meta": {}})
        code, out = self.run_promote("curl", dry_run=True)
        self.assertEqual(code, 0)
        self.assertIn("would move curl", out)
        self.assertTrue((self.drafts / "networking-libraries" / "curl.json").is_file())
        self.assertFalse((self.db / "networking-libraries").exists())

    def test_by_path_and_unknown_name(self):
        path = self.write(self.drafts / "networking-libraries" / "curl.json", {"meta": {}})
        code, out = self.run_promote(str(path), "nosuch")
        self.assertEqual(code, 1)
        self.assertIn("nosuch", out)
        self.assertTrue((self.db / "networking-libraries" / "curl.json").is_file())

    def test_another_databases_drafts_are_not_install_dbs(self):
        # drafts/lfs_db/<category>/<name>.json is one level deeper: not an install_db draft
        self.write(self.drafts / "lfs_db" / "chapter08" / "bash.json", {"meta": {}})
        code, out = self.run_promote(all_ready=True)
        self.assertIn("no drafts to move", out)
        self.assertTrue((self.drafts / "lfs_db" / "chapter08" / "bash.json").is_file())


if __name__ == "__main__":
    unittest.main()
