"""examples/: the config files for a whole install stay usable as the database
changes. Every package they name exists, every choice does something, and each
desktop's plan works out."""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "lib")]

import deps  # noqa: E402
import lfs_host  # noqa: E402
import settings  # noqa: E402
import system_config  # noqa: E402
from packages import load_index, read_list  # noqa: E402

EXAMPLES = ROOT / "examples"
DESKTOPS = sorted(p for p in EXAMPLES.iterdir() if (p / "system.toml").is_file())


def packages_of(db_root: Path) -> dict[str, dict]:
    return {n: json.loads((db_root / f).read_text()) for n, f in load_index(db_root).items()}


class Examples(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.install_db = packages_of(ROOT / "db" / "install_db")

    def test_there_is_one_for_each_desktop(self):
        self.assertEqual([p.name for p in DESKTOPS], ["gnome", "lxqt", "plasma", "xfce"])
        for d in DESKTOPS:
            self.assertTrue((d / "packages.txt").is_file(), d)

    def test_the_package_lists_name_packages(self):
        for path in [EXAMPLES / "common" / "firstboot.txt"] + [d / "packages.txt" for d in DESKTOPS]:
            with self.subTest(path.relative_to(ROOT)):
                names = read_list(path)
                self.assertTrue(names)
                self.assertEqual([n for n in names if n not in self.install_db], [])

    def test_the_choices_all_do_something(self):
        for d in DESKTOPS:
            with self.subTest(d.name):
                cfg = system_config.load(d / "system.toml")
                self.assertEqual(system_config.check(cfg, self.install_db), ([], []))

    def test_each_desktop_has_a_plan(self):
        for d in DESKTOPS:
            with self.subTest(d.name):
                cfg = system_config.load(d / "system.toml")
                plan = deps.resolve(read_list(d / "packages.txt"), {}, config=cfg)
                self.assertTrue(plan.ok, (plan.missing, plan.cycle))
                # what system.toml leaves out stays out
                for name, table in cfg.packages.items():
                    for left_out in table.get("without", []):
                        if name in plan.order:
                            self.assertIn(left_out, plan.left_out.get(name, []), name)

    def test_lfs_toml(self):
        cfg = system_config.load(EXAMPLES / "common" / "lfs.toml")
        self.assertEqual(system_config.check(cfg, packages_of(ROOT / "db" / "lfs_db")), ([], []))
        # glibc's timezone has no default: an example without it would stop chapter 8
        self.assertIn("timezone", cfg.settings)

    def test_machine_and_host_settings(self):
        settings.load_machine(EXAMPLES / "common" / "sol-pkg.toml")  # SettingsError if not
        config, _ = lfs_host.load_host_config(EXAMPLES / "common" / "lfs-host.toml")
        self.assertEqual(Path(config["firstboot"]), EXAMPLES / "common" / "firstboot.txt")


if __name__ == "__main__":
    unittest.main()
