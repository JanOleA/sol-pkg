#!/usr/bin/env python3
"""Where sol-pkg keeps things, and the settings for this machine.

Every path and machine setting the tools use comes from here. They are looked
up in this order, and the first place that sets one wins:

  1. the environment: SOL_PKG_DB (also `sol-pkg --db NAME`), SOL_PKG_CONFIG,
     SOL_PKG_STATE (LFS_INSTALLER_STATE, its old name, still works)
  2. [db.NAME] in /etc/sol-pkg/sol-pkg.toml: for one package database
  3. the database's own settings.json, e.g. lfs_db's /sources and root
  4. the top level of /etc/sol-pkg/sol-pkg.toml: for every database
  5. the built-in defaults below

SOL_PKG_SETTINGS=FILE reads FILE instead of /etc/sol-pkg/sol-pkg.toml
(SOL_PKG_SETTINGS=/dev/null: none at all).

/etc/sol-pkg/sol-pkg.toml, every key optional:

    default_db = "install_db" # the database used without --db
    db_dir = "/srv/sol-pkg"   # where databases given by name are (default: db/ in the sol-pkg directory)
    state_dir = "/var/lib/sol-pkg"   # installed.json, the file lists and the lock
    sbu_minutes = 5           # how long one SBU takes on this machine
    # these can also be set by a database's settings.json:
    sources_dir = "/blfs_sources"    # downloads and build trees
    logs_dir = "/var/log/sol-pkg"    # default: .logs in sources_dir
    build_user = "builder"           # who runs the user: steps
    config = "system.toml"           # the package choices (see system_config.py);
                                     # a relative name is looked for in /etc/sol-pkg/, then in the sol-pkg directory
    parallel_make = false            # MAKEFLAGS etc. for every step (lfs_db)

    [db.lfs_db]               # only for lfs_db
    sources_dir = "/sources"

Usage:
    settings.py               show each setting, its value and where it came from
"""
import json
import os
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent  # the sol-pkg directory: lib/ (this, and the sol-pkg command), db/, dev/
LIB_DIR = ROOT / "lib"
ETC_DIR = Path("/etc/sol-pkg")
SETTINGS_PATH = Path(os.environ.get("SOL_PKG_SETTINGS") or ETC_DIR / "sol-pkg.toml")

# keys a database's settings.json may have
SETTINGS_KEYS = {"description": str, "book": str, "sources_dir": str, "logs_dir": str, "build_user": str,
                 "config": str, "parallel_make": bool}
# of those, the ones sol-pkg.toml may set too (the others describe the database)
PER_DB_KEYS = {k: t for k, t in SETTINGS_KEYS.items() if k not in ("description", "book")}
MACHINE_KEYS = {"default_db": str, "db_dir": str, "state_dir": str, "sbu_minutes": (int, float)}

DEFAULTS = {
    "default_db": "install_db",
    "db_dir": str(ROOT / "db"),
    "state_dir": "/var/lib/sol-pkg",
    "sbu_minutes": 3,  # 2.96 on the Ryzen 3 3200G (93 recorded builds)
    "sources_dir": "/blfs_sources",
    "build_user": "builder",
    "config": "system.toml",
    "parallel_make": False,
}


# where the install records were kept before sol-pkg had its own name
OLD_STATE_DIR = Path("/var/lib/lfs-installer")


class SettingsError(Exception):
    pass


def _check(table: dict, keys: dict, where: str) -> list[str]:
    errors = []
    for k, v in table.items():
        if k not in keys:
            errors.append(f"{where}: unknown setting '{k}' (known: {', '.join(sorted(keys))})")
        elif isinstance(v, bool) and keys[k] is not bool or not isinstance(v, keys[k]):
            t = keys[k]
            name = " or ".join(x.__name__ for x in t) if isinstance(t, tuple) else t.__name__
            errors.append(f"{where}: '{k}' must be a {name}")
    return errors


def load_machine(path: Path = SETTINGS_PATH) -> dict:
    """sol-pkg.toml, checked: {} if there is none."""
    if not path.is_file():
        return {}
    try:
        with open(path, "rb") as f:
            data = tomllib.load(f)
    except tomllib.TOMLDecodeError as e:
        raise SettingsError(f"{path}: {e}")
    except OSError as e:
        raise SettingsError(f"{path}: {e.strerror}")
    top = {k: v for k, v in data.items() if k != "db"}
    errors = _check(top, MACHINE_KEYS | PER_DB_KEYS, str(path))
    per_db = data.get("db", {})
    if not isinstance(per_db, dict):
        errors.append(f"{path}: 'db' is for [db.NAME] tables; the default database is default_db")
        per_db = {}
    for name, table in per_db.items():
        if not isinstance(table, dict):
            errors.append(f"{path}: [db.{name}] must be a table")
        else:
            errors += _check(table, PER_DB_KEYS, f"{path} [db.{name}]")
    if errors:
        raise SettingsError("\n".join(errors))
    return {"top": top, "per_db": per_db}


def db_settings(db_root: Path) -> dict:
    """A database's settings.json: {} if it has none."""
    path = db_root / "settings.json"
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text())
    except json.JSONDecodeError as e:
        raise SettingsError(f"{path}: {e}")
    if not isinstance(data, dict):
        raise SettingsError(f"{path} must be a JSON object")
    errors = _check(data, SETTINGS_KEYS, str(path))
    if errors:
        raise SettingsError("\n".join(errors))
    return data


class Settings:
    """The settings in effect, and where each came from (`origin`)."""

    def __init__(self, machine: dict, env: dict):
        top, per_db = machine.get("top", {}), machine.get("per_db", {})
        self.path = machine.get("path")
        self.origin: dict[str, str] = {}
        where = str(self.path or SETTINGS_PATH)

        def pick(key, layers):
            for label, table in layers:
                if table is not None and key in table:
                    self.origin[key] = label
                    return table[key]
            self.origin[key] = "default"
            return DEFAULTS.get(key)

        self.db_dir = Path(pick("db_dir", [(where, top)]))
        self.db_name = pick("default_db", [("SOL_PKG_DB", {"default_db": env["SOL_PKG_DB"]}
                                            if env.get("SOL_PKG_DB") else None), (where, top)])
        self.db_root = db_path(self.db_name, self.db_dir)
        self.db_settings = db_settings(self.db_root)
        db_key = Path(self.db_name).name
        layers = [(f"{where} [db.{db_key}]", per_db.get(db_key)),
                  (f"{self.db_root.name}/settings.json", self.db_settings),
                  (where, top)]
        self.sources_dir = Path(pick("sources_dir", layers))
        logs = pick("logs_dir", layers)
        self.logs_dir = Path(logs) if logs else self.sources_dir / ".logs"
        if not logs:
            self.origin["logs_dir"] = "default: .logs in sources_dir"
        self.build_user = pick("build_user", layers)
        self.parallel_make = bool(pick("parallel_make", layers))
        config = pick("config", [("SOL_PKG_CONFIG", {"config": env["SOL_PKG_CONFIG"]}
                                  if env.get("SOL_PKG_CONFIG") else None)] + layers)
        self.config_path = config_path(config)
        self.state_dir = Path(pick("state_dir", [(var, {"state_dir": env[var]} if env.get(var) else None)
                                                 for var in ("SOL_PKG_STATE", "LFS_INSTALLER_STATE")]
                                   + [(where, top)]))
        self.sbu_minutes = pick("sbu_minutes", [(where, top)])

    def rows(self) -> list[tuple[str, str, str]]:
        """(setting, value, where it came from), for `sol-pkg settings`."""
        values = {"default_db": self.db_name, "db_dir": self.db_dir, "sources_dir": self.sources_dir,
                  "logs_dir": self.logs_dir, "build_user": self.build_user, "config": self.config_path,
                  "parallel_make": str(self.parallel_make).lower(), "state_dir": self.state_dir,
                  "sbu_minutes": f"{self.sbu_minutes:g}"}
        return [(k, str(v), self.origin.get(k, "default")) for k, v in values.items()]


def db_path(name: str, db_dir: Path) -> Path:
    """A database by name (a directory in db_dir) or by path."""
    return Path(name) if os.path.isabs(name) else db_dir / name


def config_path(config: str) -> Path:
    """An absolute path as it is; a name: /etc/sol-pkg/NAME if it exists, else in the sol-pkg directory."""
    p = Path(config)
    if p.is_absolute():
        return p
    return ETC_DIR / p if (ETC_DIR / p).is_file() else ROOT / p


def load(env=os.environ, path: Path = SETTINGS_PATH) -> Settings:
    machine = load_machine(path)
    machine["path"] = path
    return Settings(machine, env)


def moved_state_hint(s: Settings) -> str | None:
    """When the install records are still in the old directory and nothing says to
    use it: how to move them. Without this, the tools would find no installed.json
    and see a system with nothing installed."""
    if s.origin.get("state_dir") == "default" and not s.state_dir.exists() and OLD_STATE_DIR.is_dir():
        return (f"the install records are in {OLD_STATE_DIR}, whose new place is {s.state_dir}. "
                f"Move them (with no install running):\n  mv {OLD_STATE_DIR} {s.state_dir}\n"
                f"or keep them where they are with state_dir = \"{OLD_STATE_DIR}\" in {SETTINGS_PATH}")
    return None


try:
    SETTINGS = load()
except SettingsError as e:
    sys.exit(f"error: {e}")
if __name__ != "__main__" and moved_state_hint(SETTINGS):  # `sol-pkg settings` shows it as a note
    sys.exit(f"error: {moved_state_hint(SETTINGS)}")

DB_NAME = SETTINGS.db_name
DB_ROOT = SETTINGS.db_root
DB_SETTINGS = SETTINGS.db_settings
STATE_DIR = SETTINGS.state_dir
INSTALLED_PATH = STATE_DIR / "installed.json"
SOURCES_DIR = SETTINGS.sources_dir
LOGS_DIR = SETTINGS.logs_dir
CONFIG_PATH = SETTINGS.config_path
BUILD_USER = SETTINGS.build_user
PARALLEL_MAKE = SETTINGS.parallel_make
SBU_MINUTES = SETTINGS.sbu_minutes

# sol-pkg sets this when it starts one of the scripts, so messages can suggest
# sol-pkg commands instead of the script names.
VIA_SOL_PKG = os.environ.get("SOL_PKG") == "1"


def how_to_run(sol_pkg: str, direct: str) -> str:
    """The command to suggest in a message: the sol-pkg form when run through sol-pkg."""
    return sol_pkg if VIA_SOL_PKG else direct


def main() -> int:
    if sys.argv[1:]:
        print(__doc__.rstrip())
        return 0 if sys.argv[1] in ("-h", "--help") else 2
    import version
    print(f"sol-pkg {version.version()} in {ROOT}")
    print(f"settings file: {SETTINGS_PATH}" + ("" if SETTINGS_PATH.is_file() else " (none)"))
    rows = SETTINGS.rows()
    w1 = max(len(r[0]) for r in rows)
    w2 = max(len(r[1]) for r in rows)
    for k, v, origin in rows:
        print(f"  {k:<{w1}}  {v:<{w2}}  ({origin})")
    hint = moved_state_hint(SETTINGS)
    if hint:
        print(f"\nnote: {hint}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
