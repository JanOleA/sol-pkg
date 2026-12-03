"""update.py: sol-pkg sync in an installed copy (no .git): the latest release."""
import hashlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))

import update  # noqa: E402

RELEASE = {"tag_name": "v0.2.0", "assets": [
    {"name": "sol-pkg-0.2.0.tar.xz.sha256", "browser_download_url": "https://x/sol-pkg-0.2.0.tar.xz.sha256"},
    {"name": "sol-pkg-0.2.0.tar.xz", "browser_download_url": "https://x/sol-pkg-0.2.0.tar.xz"},
]}


class Pieces(unittest.TestCase):
    def test_assets(self):
        self.assertEqual(update.pick_assets(RELEASE),
                         ("0.2.0", "https://x/sol-pkg-0.2.0.tar.xz", "https://x/sol-pkg-0.2.0.tar.xz.sha256"))
        with self.assertRaisesRegex(update.UpdateError, "no sol-pkg-VERSION.tar.xz"):
            update.pick_assets({"tag_name": "v0.2.0", "assets": []})

    def test_prefix(self):
        self.assertEqual(update.install_prefix(Path("/usr/lib/sol-pkg")), Path("/usr"))
        self.assertEqual(update.install_prefix(Path("/opt/x/lib/sol-pkg")), Path("/opt/x"))
        with self.assertRaisesRegex(update.UpdateError, "isn't PREFIX/lib/sol-pkg"):
            update.install_prefix(Path("/home/me/sol-pkg"))

    def test_sha256(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "a"
            f.write_bytes(b"x")
            update.check_sha256(f, hashlib.sha256(b"x").hexdigest() + "  a\n")
            with self.assertRaisesRegex(update.UpdateError, "doesn't match"):
                update.check_sha256(f, "0" * 64)


class Main(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)
        self.root = self.dir / "usr" / "lib" / "sol-pkg"  # an installed copy, at 0.1.0
        (self.root / "lib").mkdir(parents=True)
        (self.root / "lib" / "VERSION").write_text("0.1.0 (git 5ff08c3)\n")
        p = mock.patch.object(update, "take_lock", lambda: None)
        p.start()
        self.addCleanup(p.stop)
        update.sol_version.version.cache_clear()
        self.addCleanup(update.sol_version.version.cache_clear)

    def run_main(self, *args, fetched=None) -> tuple[int, str]:
        out = io.StringIO()
        fetch = mock.patch.object(update, "fetch", lambda url: json.dumps(fetched).encode())
        with fetch, redirect_stdout(out), redirect_stderr(out):
            status = update.main(list(args), root=self.root)
        return status, out.getvalue()

    def tarball(self, version: str) -> Path:
        """A release tarball whose install.sh only writes down how it was run."""
        src = self.dir / "build" / f"sol-pkg-{version}"
        src.mkdir(parents=True)
        (src / "install.sh").write_text(f'echo "$PREFIX $*" > {self.dir}/ran\n')
        tarball = self.dir / f"sol-pkg-{version}.tar.xz"
        subprocess.run(["tar", "-cJf", str(tarball), "-C", str(src.parent), src.name], check=True)
        return tarball

    def test_check(self):
        newer = {**RELEASE}
        self.assertIn("0.2.0 is out; this is 0.1.0", self.run_main("--check", fetched=newer)[1])
        same = {"tag_name": "v0.1.0", "assets": [{"name": "sol-pkg-0.1.0.tar.xz", "browser_download_url": "u"}]}
        status, out = self.run_main("--check", fetched=same)
        self.assertEqual((status, "up to date" in out), (0, True))
        status, out = self.run_main(fetched=same)  # nothing newer: nothing installed
        self.assertIn("up to date", out)
        self.assertFalse((self.dir / "ran").exists())

    def test_from_a_tarball(self):
        # e.g. in the chroot: no network, the release tarball copied in
        tarball = self.tarball("0.2.0")
        status, out = self.run_main("--from", str(tarball), "--yes")
        self.assertEqual(status, 0, out)
        self.assertEqual((self.dir / "ran").read_text().strip(), str(self.dir / "usr"))
        (self.root / "dev").mkdir()  # installed with --with-dev: kept
        self.run_main("--from", str(tarball), "--yes")
        self.assertEqual((self.dir / "ran").read_text().split(), [str(self.dir / "usr"), "--with-dev"])

    def test_a_wrong_checksum_installs_nothing(self):
        tarball = self.tarball("0.2.0")
        Path(f"{tarball}.sha256").write_text("0" * 64 + f"  {tarball.name}\n")
        status, out = self.run_main("--from", str(tarball), "--yes")
        self.assertEqual(status, 1)
        self.assertIn("doesn't match", out)
        self.assertFalse((self.dir / "ran").exists())

    def test_asks_first(self):
        tarball = self.tarball("0.2.0")
        with mock.patch("sys.stdin", io.StringIO()):
            status, out = self.run_main("--from", str(tarball))
        self.assertEqual(status, 1)
        self.assertIn("add --yes", out)
        self.assertFalse((self.dir / "ran").exists())


if __name__ == "__main__":
    unittest.main()
