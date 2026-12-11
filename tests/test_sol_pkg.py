"""lib/sol-pkg: @FILE package lists."""
import importlib.machinery
import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_loader = importlib.machinery.SourceFileLoader("sol_pkg", str(ROOT / "lib" / "sol-pkg"))
_spec = importlib.util.spec_from_loader("sol_pkg", _loader)
sol_pkg = importlib.util.module_from_spec(_spec)
_loader.exec_module(sol_pkg)


class PackageLists(unittest.TestCase):
    def test_comments_blank_lines_and_several_on_a_line(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "packages.txt"
            f.write_text("# vegalfs\n#   sol-pkg install efibootmgr libnl --with-deps\n\n"
                         "linux-pam   # first, for the rebuilds\nopenssh\n  dolphin konsole\t# KDE\n\n")
            self.assertEqual(sol_pkg.expand_lists(["--no-recommended", f"@{f}", "ark"]),
                             ["--no-recommended", "linux-pam", "openssh", "dolphin", "konsole", "ark"])

    def test_missing_file(self):
        with self.assertRaises(SystemExit) as e:
            sol_pkg.expand_lists(["@/nonexistent/packages.txt"])
        self.assertIn("@/nonexistent/packages.txt", str(e.exception.code))

    def test_a_lone_at_is_left(self):
        self.assertEqual(sol_pkg.expand_lists(["@", "zsh"]), ["@", "zsh"])


    def test_not_in_a_command_for_the_chroot(self):
        """sol-pkg lfs chroot sol-pkg install @/etc/sol-pkg/firstboot.txt: the list is
        the chroot's, read by the sol-pkg in there."""
        from unittest import mock
        ran = []
        with mock.patch.object(sol_pkg, "run", lambda script, args: ran.append(args) or sys.exit(0)):
            with self.assertRaises(SystemExit):
                sol_pkg.main(["lfs", "chroot", "sol-pkg", "install", "@/nonexistent/firstboot.txt"])
        self.assertEqual(ran, [["chroot", "sol-pkg", "install", "@/nonexistent/firstboot.txt"]])


if __name__ == "__main__":
    unittest.main()
