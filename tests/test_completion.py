"""completion.py: what sol-pkg's shell completion offers, and that it knows every
command and every flag the scripts' usage texts name."""
import ast
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lib"))

import completion  # noqa: E402
import settings  # noqa: E402

# words in usage texts that look like flags but aren't flags of that script
NOT_FLAGS = {
    "lib/runner.py": {"--download-only", "--dry-run", "-eo"},  # set by sol-pkg download/steps; set -eo
    "lib/deps.py": {"--needs-rebuild"},                       # names `list --needs-rebuild`
    "lib/system_config.py": {"--no-config", "--no-recommended", "--opt", "--optional", "--skip-tests",
                             "--with", "--without"},           # describes install's and deps' flags
    "dev/bookdiff.py": {"--enable-NAME", "--with-NAME", "-D"},  # configure switches it compares
    "dev/blfs_import.py": {"-C"},                              # make -C in a step
    "dev/logcheck.py": {"--with-dev"},                         # install.sh --with-dev
    "lib/settings.py": {"--db"},                               # sol-pkg --db
    "dev/promote.py": {"--db"},                                # sol-pkg --db
    "lib/rebuild.py": {"--db", "--with-deps", "--needs-rebuild"},  # the commands it runs, and list's
}


def sol_pkg_commands() -> dict[str, tuple[str, list[str]]]:
    tree = ast.parse((ROOT / "lib" / "sol-pkg").read_text())
    for node in tree.body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", None) == "COMMANDS":
            return ast.literal_eval(node.value)
    raise AssertionError("no COMMANDS in lib/sol-pkg")


class Table(unittest.TestCase):
    def test_every_command(self):
        # sync, test and help are handled by sol-pkg itself
        self.assertEqual(set(completion.COMMANDS), set(sol_pkg_commands()) | {"sync", "test", "help"})

    def test_every_flag_of_the_usage_texts(self):
        by_script: dict[str, set[str]] = {}
        for cmd, (script, _) in sol_pkg_commands().items():
            by_script.setdefault(script, set()).update(completion.COMMANDS[cmd][1])
        for script, flags in by_script.items():
            doc = ast.get_docstring(ast.parse((ROOT / script).read_text())) or ""
            named = set(re.findall(r"(?<![\w-])(--?[a-zA-Z][\w-]*)", doc)) - NOT_FLAGS.get(script, set())
            self.assertEqual(named - flags, set(), f"{script}: flags its usage names, missing in completion.py")


class BrokenSettings(unittest.TestCase):
    def test_quiet(self):
        """With a sol-pkg.toml that can't be used, completion prints no error in the
        middle of the line being typed; what needs no settings still completes."""
        with tempfile.TemporaryDirectory() as d:
            bad = Path(d, "sol-pkg.toml")
            bad.write_text("sbu_minutes = 'five'\n")
            env = {**os.environ, "SOL_PKG_SETTINGS": str(bad)}

            def complete(*words):
                return subprocess.run([sys.executable, str(ROOT / "lib" / "sol-pkg"), "__complete", *words],
                                      env=env, capture_output=True, text=True)
            commands, package = complete("inst"), complete("install", "zs")
        self.assertEqual((commands.returncode, commands.stderr), (0, ""))
        self.assertEqual(commands.stdout.split("\n")[1].split("\t")[0], "install")
        self.assertEqual((package.stdout, package.stderr), ("", ""))


class Candidates(unittest.TestCase):
    def words(self, line: str) -> list[str]:
        return completion.candidates(completion._split(line))[1]

    def test_commands_and_flags(self):
        self.assertEqual(completion.candidates(["ins"]), ("described", ["install\tbuild and install packages"]))
        self.assertEqual(self.words("files zsh --"), ["--created", "--dirs", "--modified"])
        self.assertEqual(self.words("help se"), ["settings"])

    def test_packages_and_options(self):
        from tests.test_deps import FakeDB, pkg
        app = pkg()
        app["options"] = {o: {"description": o} for o in ("config", "lua", "colour")}
        loop = pkg()
        loop["components"] = {"url": "https://example.org/{file}", "steps": ["user: make"], "list": [
            {"name": "discover", "md5sum": "a" * 32}, {"name": "discord", "md5sum": "b" * 32},
            {"name": "disc-icons", "md5sum": "c" * 32, "skip": "a package of its own"}]}
        with FakeDB({"app": app, "loop": loop, "gtk3": pkg(), "gtk-doc": pkg(), "git": pkg()}):
            self.assertEqual(self.words("install ap"), ["app"])
            self.assertEqual(self.words("install app --opt con"), ["config", "config=off"])
            # a list: the names before the last comma stay, and aren't offered again
            found = self.words("install app --opt config=off,")
            self.assertIn("config=off,lua", found)
            self.assertFalse(any(f.endswith((",config", ",config=off")) for f in found))
            self.assertEqual(self.words("install loop --only disc"), ["discord", "discover"])  # not a skipped one
            self.assertEqual(self.words("deps git --with gtk3,gtk"), ["gtk3,gtk-doc"])

    def test_paths_and_users_left_to_the_shell(self):
        self.assertEqual(completion.candidates(["owner", "/us"]), ("files", []))
        # @FILE, a package list, where packages go
        self.assertEqual(completion.candidates(["install", "@pack"]), ("atfiles", []))
        self.assertEqual(completion.candidates(["deps", "zsh", "@"]), ("atfiles", []))
        self.assertEqual(completion.candidates(["install", "zsh", "--user", ""]), ("users", []))
        self.assertEqual(completion.candidates(["logcheck", "--files", ""]), ("dirs", []))

    def test_installed(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "installed.json"
            path.write_text(json.dumps({"installed_groups": [], "installed_packages": {"zsh": {}, "zlib": {}}}))
            with settings.override(state_dir=Path(d)):
                self.assertEqual(self.words("unmark z"), ["zlib", "zsh"])

    def test_other_database(self):
        self.assertIn("lfs_db", self.words("--db "))
        self.assertIn("glibc", self.words("--db lfs_db install gl"))

    def test_bash_cuts_at_its_word_breaks(self):
        import io
        from contextlib import redirect_stdout
        out = io.StringIO()
        with redirect_stdout(out):
            completion.main(["--bash", "sol-pkg install fastfetch --opt lua,config=o"])
        self.assertEqual(out.getvalue().split(), ["words", "off"])


if __name__ == "__main__":
    unittest.main()
