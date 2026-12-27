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
    sbu_minutes = 5           # how long one SBU takes on this machine, or "auto":
                              # learned from its builds, with one value for what the
                              # book times with 8 jobs and one for the rest (see sbu.py)
    sbu_auto_default = 3      # "auto" before it has learned enough
    sbu_auto_min_sbu = 1      # "auto" counts only builds of at least this many SBU
    # these can also be set by a database's settings.json:
    state_dir = "/var/lib/sol-pkg"   # installed.json, the file lists and the lock
    sources_dir = "/blfs_sources"    # downloads and build trees
    logs_dir = "/var/log/sol-pkg"    # default: .logs in sources_dir
    build_user = "builder"           # who runs the user: steps
    config = "system.toml"           # the package choices (see system_config.py);
                                     # a relative name is looked for next to this file, then in
                                     # /etc/sol-pkg/, then in the sol-pkg directory
    parallel_make = false            # MAKEFLAGS etc. for every step (lfs_db)
    profile = "/etc/profile"         # sourced at the start of every step; a relative
                                     # path is in the database's directory
    file_lists = true                # record the files each package installs
    lfs_dir = "/mnt/lfs"             # the LFS partition: $LFS in every step, and
                                     # {lfs_dir} in the paths above (lfs_tools_db)

    [db.lfs_db]               # only for lfs_db
    sources_dir = "/sources"

The tools read them with get(), the first time they need one, not when they
are imported: get().db_root, get().installed_path, ... Every path that follows
from a setting (installed.json, the file lists, the runner's lock) is a
property of Settings, so changing a setting (override(), in the tests) changes
everything that depends on it.

Usage:
    settings.py               show each setting, its value and where it came from
"""
import copy
import json
import os
import sys
import tomllib
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent  # the sol-pkg directory: lib/ (this, and the sol-pkg command), db/, dev/
LIB_DIR = ROOT / "lib"
ETC_DIR = Path("/etc/sol-pkg")


def settings_path(env=None) -> Path:
    """sol-pkg.toml: /etc/sol-pkg/sol-pkg.toml, or SOL_PKG_SETTINGS."""
    env = os.environ if env is None else env
    return Path(env.get("SOL_PKG_SETTINGS") or ETC_DIR / "sol-pkg.toml")

# keys a database's settings.json may have
SETTINGS_KEYS = {"description": str, "book": str, "sources_dir": str, "logs_dir": str, "build_user": str,
                 "config": str, "parallel_make": bool, "chapters": list, "state_dir": str,
                 "profile": str, "file_lists": bool, "lfs_dir": str}
# of those, the ones sol-pkg.toml may set too (the others describe the database)
PER_DB_KEYS = {k: t for k, t in SETTINGS_KEYS.items() if k not in ("description", "book", "chapters")}
MACHINE_KEYS = {"default_db": str, "db_dir": str, "sbu_minutes": (int, float, str),
                "sbu_auto_default": (int, float), "sbu_auto_min_sbu": (int, float)}

DEFAULTS = {
    "default_db": "install_db",
    "db_dir": str(ROOT / "db"),
    "state_dir": "/var/lib/sol-pkg",
    "sbu_minutes": 3,  # 2.96 on the Ryzen 3 3200G (93 recorded builds)
    "sbu_auto_default": 3,
    "sbu_auto_min_sbu": 1,
    "sources_dir": "/blfs_sources",
    "build_user": "builder",
    "config": "system.toml",
    "parallel_make": False,
    # BLFS's /etc/profile and /etc/profile.d/*.sh: steps see the same environment
    # as a login shell (/opt/rustc/bin in PATH from rustc.sh, XORG_PREFIX, JAVA_HOME)
    "profile": "/etc/profile",
    "file_lists": True,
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


def load_machine(path: Path | None = None) -> dict:
    """sol-pkg.toml, checked: {} if there is none."""
    path = path or settings_path()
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
    if isinstance(top.get("sbu_minutes"), str) and top["sbu_minutes"] != "auto":
        errors.append(f"{path}: 'sbu_minutes' must be a number or \"auto\"")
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
        where = str(self.path or settings_path(env))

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
        lfs_dir = pick("lfs_dir", layers)
        self.lfs_dir = Path(lfs_dir) if lfs_dir else None
        def path(key, layers=layers):
            value = pick(key, layers)
            if value and "{lfs_dir}" in value:
                if self.lfs_dir is None:
                    raise SettingsError(f"{key} = \"{value}\" ({self.origin[key]}) uses {{lfs_dir}}, "
                                        "but lfs_dir is not set")
                value = value.replace("{lfs_dir}", str(self.lfs_dir))
            return value
        self.sources_dir = Path(path("sources_dir"))
        logs = path("logs_dir")
        self.logs_dir = Path(logs) if logs else self.sources_dir / ".logs"
        if not logs:
            self.origin["logs_dir"] = "default: .logs in sources_dir"
        self.build_user = pick("build_user", layers)
        self.parallel_make = bool(pick("parallel_make", layers))
        self.file_lists = bool(pick("file_lists", layers))
        self.profile = self.db_root / path("profile")  # a relative path: in the database's directory
        config = pick("config", [("SOL_PKG_CONFIG", {"config": env["SOL_PKG_CONFIG"]}
                                  if env.get("SOL_PKG_CONFIG") else None)] + layers)
        self.config_path = config_path(config, Path(where).parent)
        self.state_dir = Path(path("state_dir", [(var, {"state_dir": env[var]} if env.get(var) else None)
                                                 for var in ("SOL_PKG_STATE", "LFS_INSTALLER_STATE")]
                                   + layers))
        sbu_minutes = pick("sbu_minutes", [(where, top)])
        self.sbu_auto = sbu_minutes == "auto"
        self.sbu_auto_default = pick("sbu_auto_default", [(where, top)])
        self.sbu_auto_min_sbu = pick("sbu_auto_min_sbu", [(where, top)])
        if not self.sbu_auto:
            self.sbu_minutes = sbu_minutes
        # with "auto", sbu_minutes is worked out the first time it's used (__getattr__):
        # it reads installed.json and package files, which most commands don't need.
        # So is sbu_minutes_wide, the same for what the book times with 8 jobs

    def __getattr__(self, name):
        # only called for attributes not set: these two with "auto", before their first use
        if name in ("sbu_minutes", "sbu_minutes_wide") and self.__dict__.get("sbu_auto"):
            import sbu  # here: it imports packages, which imports this module
            rate, wide, origin = sbu.minutes_per_sbu(self)
            self.__dict__.setdefault("sbu_minutes", rate)  # not over an override()
            self.sbu_minutes_wide = wide
            self.origin["sbu_minutes"] = origin
            return getattr(self, name)
        if name == "sbu_minutes_wide" and "sbu_minutes" in self.__dict__:
            return self.sbu_minutes  # a number: for every package
        raise AttributeError(name)

    def relearn_sbu(self) -> None:
        """With "auto", work the minutes per SBU out again at their next use: the runner
        does after each package, whose build may have changed them."""
        if self.sbu_auto:
            self.__dict__.pop("sbu_minutes", None)
            self.__dict__.pop("sbu_minutes_wide", None)

    @property
    def db_label(self) -> str:
        """The database's name for messages: install_db, lfs_db, lfs_tools_db."""
        return self.db_root.name

    # where things are, from the settings above
    @property
    def installed_path(self) -> Path:
        """What is installed (installed_db.py)."""
        return self.state_dir / "installed.json"

    @property
    def installed_lock_path(self) -> Path:
        """Held while installed.json is changed (installed_db.updating())."""
        return self.state_dir / "installed.json.lock"

    @property
    def files_dir(self) -> Path:
        """The file lists: <pkg>.list, with <pkg>.modified, .dirs and .sonames."""
        return self.state_dir / "files"

    @property
    def lock_path(self) -> Path:
        """Only one install at a time, whichever database it is from (that keeps
        its records here: lfs_tools_db has its own)."""
        return self.state_dir / "runner.lock"

    @property
    def run_path(self) -> Path:
        """The plan of the install running now, or the last one (sol-pkg status)."""
        return self.state_dir / "run.json"

    @property
    def build_state_dir(self) -> Path:
        """Each build's progress, for --resume: <pkg>-<ver>/ in here."""
        return self.sources_dir / ".state"

    def rows(self) -> list[tuple[str, str, str]]:
        """(setting, value, where it came from), for `sol-pkg settings`."""
        values = {"default_db": self.db_name, "db_dir": self.db_dir, "sources_dir": self.sources_dir,
                  "logs_dir": self.logs_dir, "build_user": self.build_user, "config": self.config_path,
                  "parallel_make": str(self.parallel_make).lower(), "state_dir": self.state_dir,
                  "sbu_minutes": f"{self.sbu_minutes:g}", "profile": self.profile,
                  "sbu_auto_default": f"{self.sbu_auto_default:g}",
                  "sbu_auto_min_sbu": f"{self.sbu_auto_min_sbu:g}",
                  "file_lists": str(self.file_lists).lower(), "lfs_dir": self.lfs_dir or "-"}
        return [(k, str(v), self.origin.get(k, "default")) for k, v in values.items()]


def db_path(name: str, db_dir: Path) -> Path:
    """A database by name (a directory in db_dir) or by path."""
    return Path(name) if os.path.isabs(name) else db_dir / name


def config_path(config: str, settings_dir: Path | None = None) -> Path:
    """An absolute path as it is; a name: NAME next to sol-pkg.toml (the LFS
    partition's etc/sol-pkg/, when SOL_PKG_SETTINGS points there from the host),
    else in /etc/sol-pkg/, else in the sol-pkg directory."""
    p = Path(config)
    if p.is_absolute():
        return p
    for d in (settings_dir, ETC_DIR):
        if d is not None and (d / p).is_file():
            return d / p
    return ROOT / p


def load(env=None, path: Path | None = None) -> Settings:
    """The settings from env (default: the environment) and sol-pkg.toml at path."""
    env = os.environ if env is None else env
    path = path or settings_path(env)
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
                f"or keep them where they are with state_dir = \"{OLD_STATE_DIR}\" in {s.path or settings_path()}")
    return None


_current: Settings | None = None


def get() -> Settings:
    """The settings in effect, read the first time they are needed. Stops the tool
    with the error if sol-pkg.toml or the database's settings.json can't be used,
    or if the install records are still in their old place (moved_state_hint)."""
    global _current
    if _current is None:
        try:
            s = load()
        except SettingsError as e:
            sys.exit(f"error: {e}")
        hint = moved_state_hint(s)
        if hint:
            sys.exit(f"error: {hint}")
        _current = s
    return _current


@contextmanager
def override(**values):
    """Use other values for some settings while in the with block (the tests:
    override(state_dir=tmp), override(db_root=fake_db)). What follows from them,
    such as installed_path, follows."""
    global _current
    before = get()
    changed = copy.copy(before)
    for k, v in values.items():
        if not hasattr(changed, k) or isinstance(getattr(type(changed), k, None), property):
            raise AttributeError(f"no setting '{k}'")
        setattr(changed, k, v)
    _current = changed
    try:
        yield changed
    finally:
        _current = before


@contextmanager
def use(s: Settings):
    """Other settings altogether while in the with block: another database's
    (sol-pkg lfs prepare plans install_db's first packages from lfs_tools_db's)."""
    global _current
    before = get()
    _current = s
    try:
        yield s
    finally:
        _current = before


def how_to_run(sol_pkg: str, direct: str) -> str:
    """The command to suggest in a message: the sol-pkg form when run through
    sol-pkg (which sets SOL_PKG=1 for the scripts it starts), else the script's."""
    return sol_pkg if os.environ.get("SOL_PKG") == "1" else direct


def main() -> int:
    if sys.argv[1:]:
        print(__doc__.rstrip())
        return 0 if sys.argv[1] in ("-h", "--help") else 2
    import version
    try:
        s = load()  # not get(): moved_state_hint is a note here, not an error
    except SettingsError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(f"sol-pkg {version.version()} in {ROOT}")
    print(f"settings file: {s.path}" + ("" if s.path.is_file() else " (none)"))
    rows = s.rows()
    w1 = max(len(r[0]) for r in rows)
    w2 = max(len(r[1]) for r in rows)
    for k, v, origin in rows:
        print(f"  {k:<{w1}}  {v:<{w2}}  ({origin})")
    hint = moved_state_hint(s)
    if hint:
        print(f"\nnote: {hint}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
