"""step_settings.py: a package's settings, their defaults, --set, and the system-setup package."""
import contextlib
import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))

import completion  # noqa: E402
import packages  # noqa: E402
import runner  # noqa: E402
import step_settings  # noqa: E402
import system_config as sc  # noqa: E402

DATA = {"meta": {"version": "1", "dependencies": {}}, "download": [],
        "settings": {"hostname": {"description": "the name", "default": "lfs"},
                     "locales": {"description": "a list", "default": ["C.UTF-8", "en_US.UTF-8"]}},
        "installation": ["root: echo {setting:hostname} > /etc/hostname",
                         "root: for l in {setting:locales}; do :; done",
                         "root: ln -sfv {setting:timezone} /etc/localtime"]}


def bodies(data, config_settings):
    return [s.body for s in runner.filled_steps(data, {}, config_settings)[1]]


class Values(unittest.TestCase):
    def test_the_package_default(self):
        out = bodies(DATA, {"timezone": "UTC"})
        self.assertEqual(out[0], "echo lfs > /etc/hostname")
        self.assertEqual(out[1], "for l in C.UTF-8 en_US.UTF-8; do :; done")

    def test_the_config_wins_over_the_default(self):
        self.assertEqual(bodies(DATA, {"timezone": "UTC", "hostname": "vegalfs"})[0], "echo vegalfs > /etc/hostname")

    def test_set_wins_over_the_config(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "system.toml"
            p.write_text('[settings]\nhostname = "fromfile"\ntimezone = "UTC"\n')
            opts = runner.parse_args(["system-setup", "--set", "hostname=fromcli", "--set", "domain="])
            self.assertEqual(opts["set"], {"hostname": "fromcli", "domain": ""})
            with mock.patch.object(sc.settings.get(), "config_path", p):
                cfg = runner.load_config(opts)
            self.assertEqual(cfg.settings, {"hostname": "fromcli", "timezone": "UTC", "domain": ""})
            # --no-config: the file is ignored, --set isn't
            cfg = runner.load_config({**opts, "no_config": True})
            self.assertEqual(cfg.settings, {"hostname": "fromcli", "domain": ""})

    def test_no_value_anywhere(self):
        # timezone: used, but neither defined with a default nor set
        with self.assertRaises(runner.RunnerError) as cm:
            bodies(DATA, {})
        self.assertIn("--set timezone=VALUE", str(cm.exception))

    def test_parse_set_arg(self):
        self.assertEqual(step_settings.parse_set_arg("timezone=Europe/Oslo"), ("timezone", "Europe/Oslo"))
        self.assertEqual(step_settings.parse_set_arg("a=b=c"), ("a", "b=c"))
        for bad in ("timezone", "Bad=x", "=x", ""):
            with self.assertRaises(ValueError):
                step_settings.parse_set_arg(bad)


class Validate(unittest.TestCase):
    def check(self, settings_def):
        errors, warnings = [], []
        step_settings.check("p", {**DATA, "settings": settings_def}, errors, warnings)
        return errors, warnings

    def test_good(self):
        self.assertEqual(self.check(DATA["settings"]), ([], []))

    def test_bad(self):
        errors, warnings = self.check({"hostname": {"default": 3}, "unused": {"description": "u"},
                                       "Bad": {"description": "b", "extra": 1}})
        self.assertTrue(any("hostname: needs a description" in e for e in errors))
        self.assertTrue(any("hostname.default must be" in e for e in errors))
        self.assertTrue(any("Bad: setting names" in e for e in errors))
        self.assertTrue(any("unknown key 'extra'" in e for e in errors))
        self.assertTrue(any("settings.unused is not used" in w for w in warnings))


class Shown(unittest.TestCase):
    def test_choices(self):
        cfg = sc.SystemConfig(settings={"timezone": "Europe/Oslo"}, path=Path("system.toml"))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            sc.show_settings(DATA, cfg)
        text = out.getvalue()
        self.assertRegex(text, r"hostname\s+'lfs' \(default\)\s+the name")
        self.assertRegex(text, r"timezone\s+'Europe/Oslo' \(system.toml \[settings\]\)")

    def test_completion(self):
        from tests.test_deps import FakeDB
        with FakeDB({"app": DATA}):
            self.assertEqual(completion.candidates(["install", "app", "--set", "h"])[1], ["hostname="])
            self.assertEqual(completion.candidates(["install", "app", "--set", ""])[1],
                             ["hostname=", "locales=", "timezone="])


class SystemSetup(unittest.TestCase):
    """The system-setup package's steps, run with /etc somewhere else."""

    def setUp(self):
        index = packages.load_index(ROOT / "db" / "install_db")
        self.data = packages.load_json(ROOT / "db" / "install_db" / index["system-setup"])
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.etc = Path(d.name)

    def run_step(self, number: int, **settings):
        step = runner.filled_steps(self.data, {}, settings)[1][number]
        body = step.body.replace("> /etc/", f"> {self.etc}/")  # where it writes, not what
        subprocess.run(["bash", "-eo", "pipefail", "-c", body], check=True, capture_output=True)

    def test_hosts(self):
        self.run_step(1)  # DHCP: no line for the computer
        hosts = (self.etc / "hosts").read_text()
        self.assertTrue(hosts.startswith("# Begin /etc/hosts\n\n127.0.0.1 localhost\n::1       localhost ip6-localhost"))
        self.run_step(1, hostname="vegalfs", host_address="192.168.1.20")
        self.assertIn("\n127.0.0.1 localhost\n192.168.1.20 vegalfs.localdomain vegalfs\n::1 ", (self.etc / "hosts").read_text())

    def test_hostname_and_console(self):
        self.run_step(0, hostname="vegalfs")
        self.assertEqual((self.etc / "hostname").read_text(), "vegalfs\n")
        self.run_step(2, keymap="no-latin1")
        self.assertEqual((self.etc / "vconsole.conf").read_text(), "KEYMAP=no-latin1\nFONT=Lat2-Terminus16\n")

    def test_every_setting_has_a_default(self):
        # nothing to set before it installs: --dry-run fills every step
        self.assertEqual(step_settings.used_names(self.data), set(self.data["settings"]))
        runner.filled_steps(self.data, {}, {})


if __name__ == "__main__":
    unittest.main()
