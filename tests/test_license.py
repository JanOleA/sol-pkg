"""LICENSE and NOTICE.md: sol-pkg's license, and the books' notices, in the repo and in an install."""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "lib"), str(ROOT / "dev")]

import blfs_import  # noqa: E402

TITLES = {
    "lfs": "Linux From Scratch (LFS)",
    "blfs": "Beyond Linux From Scratch (BLFS)",
    "slfs": "Supplemental Linux From Scratch (SLFS)",
}


class Notices(unittest.TestCase):
    def setUp(self):
        self.notice = (ROOT / "NOTICE.md").read_text()

    def test_mit(self):
        text = (ROOT / "LICENSE").read_text()
        self.assertTrue(text.startswith("MIT License\n"))
        self.assertIn("The above copyright notice and this permission notice shall be included", text)

    def test_every_book_the_importer_reads(self):
        # a new book (GLFS, say) needs its title, copyright and license in NOTICE.md
        for name in blfs_import.BOOK_NAMES:
            self.assertIn(name, TITLES, f"{name}: add it to NOTICE.md and to TITLES here")
            self.assertIn(f"| {TITLES[name]} |", self.notice)

    def test_the_books_version(self):
        # the books' version moves with the databases': NOTICE.md's table and years with it
        version = json.loads((ROOT / "db" / "install_db" / "groups.json").read_text())["base-lfs"]["version"]
        self.assertIn(f"| {version} |", self.notice)
        year = re.search(r"Copyright © 1999-(\d{4}) Gerard Beekmans", self.notice).group(1)
        for holder in ("The BLFS Development Team", "The GLFS Development Team"):
            self.assertRegex(self.notice, rf"Copyright © \d{{4}}-{year} {holder}")

    def test_both_licenses(self):
        self.assertIn("Attribution-NonCommercial-ShareAlike 2.0", self.notice)
        self.assertIn("https://creativecommons.org/licenses/by-nc-sa/2.0/legalcode", self.notice)
        self.assertIn("The above copyright notice and this permission notice shall be included", self.notice)

    def test_installed(self):
        with tempfile.TemporaryDirectory() as d:
            env = {**os.environ, "DESTDIR": d, "PREFIX": "/usr"}
            subprocess.run(["sh", str(ROOT / "install.sh")], env=env, check=True, capture_output=True)
            dest = Path(d, "usr", "lib", "sol-pkg")
            for name in ("LICENSE", "NOTICE.md"):
                self.assertEqual((dest / name).read_text(), (ROOT / name).read_text())


if __name__ == "__main__":
    unittest.main()
