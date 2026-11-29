# BLFS package installer

A small database of BLFS packages (sources, checksums, build instructions) and a
runner that builds and installs them one at a time, keeping a record of what was
installed and which files each package owns.

## Layout

```
lib/                        the tool: what install.sh installs, with db/
    sol-pkg                 runs all of the scripts below; see "The sol-pkg command"
    settings.py             paths and machine settings: /etc/sol-pkg/sol-pkg.toml (sol-pkg settings)
    steps.py                the step syntax: role[tags]: command
    packages.py             reading package files and the index (the tools build this index on demand)
    generate_index.py       list every package and its file
    validate_db.py          check every package                  (-v, --strict, --no-optional, --summary, --installed)
    runner.py               build and install one package        (see --help)
    installed_db.py         list, info, files, owner, add, forget, available
    system_config.py        the system's build choices in system.toml (sol-pkg choices)
    options.py              package options: the book's choices for one package (see "Options")
    components.py           loop pages: several tarballs built in one package (see "Loop pages")
    deps.py                 dependencies of packages, in build order (sol-pkg deps)
db/                         the package databases (db_dir)
    install_db/             BLFS and the rest, on top of a finished LFS
        groups.json             named groups of packages (e.g. base-lfs)
        item_example.json       example package, kept valid by validate_db.py
        <category>/<pkg>.json   one package
        <category>/<pkg>/       the package's config files (optional), e.g.
                                security/linux-pam/etc/pam.d/system-auth
    lfs_db/                 LFS chapter 8 (see "LFS chapter 8")
dev/                        for maintaining the databases; not installed (install.sh --with-dev: the scripts)
    blfs_import.py          draft a package from a BLFS or SLFS book page (see below)
    bookdiff.py             compare the databases with the books
    books/                  the books (not in git)
    .book-cache/            unpacked and rendered books (not in git)
    drafts/                 the drafts blfs_import.py writes (not in git)
tests/                      the tools' own tests (sol-pkg test)
install.sh                  install lib/ and db/ (see "Installing")
system.toml.example         the system's choices (optional deps wanted, recommended ones left out,
lfs.toml.example            options, ...); the real ones go in /etc/sol-pkg/
```

### Settings for this machine

Every path below can be changed in `/etc/sol-pkg/sol-pkg.toml` (`sol-pkg help
settings` lists the keys; `SOL_PKG_SETTINGS=FILE` reads another file).
`sol-pkg settings` shows each setting in effect and where it comes from. A
setting is taken from the first of:

1. the environment: `SOL_PKG_DB` (or `--db`), `SOL_PKG_CONFIG`, `SOL_PKG_STATE`;
2. a `[db.NAME]` table in sol-pkg.toml, for that database only;
3. the database's own `settings.json` (lfs_db's `/sources` and root);
4. the top level of sol-pkg.toml, for every database;
5. the defaults: the paths below, `builder`, 3 minutes per SBU.

```toml
# /etc/sol-pkg/sol-pkg.toml on a slower machine, logs kept apart from the sources
sbu_minutes = 5
logs_dir = "/var/log/sol-pkg"
```

A config file given by name (`system.toml`, `lfs.toml`) is read from
`/etc/sol-pkg/` when it's there, and otherwise from the sol-pkg directory (this one).

### Where things are

The runner keeps its working files in `/blfs_sources` (`sources_dir`), which also holds the
source tarballs:

```
/blfs_sources/<tarballs, patches>   downloaded by the runner, or by hand
/blfs_sources/<pkg>-<ver>/          unpacked source tree (removed after install unless --keep)
/blfs_sources/.state/<pkg>-<ver>/   progress for --resume
/blfs_sources/.logs/<pkg>-<ver>/    one log per step: NN-user.log / NN-root.log (logs_dir)
```

Only one install runs at a time, whichever database it is from: the lock is
`/var/lib/sol-pkg/runner.lock`, beside the installed.json they share.

What is installed is recorded on the system itself, not in the repo:

```
/var/lib/sol-pkg/installed.json       what is installed (written by the runner)
/var/lib/sol-pkg/files/<pkg>.list     files each package installed or changed
```

On a new system, create an empty database before the first install:

```
mkdir -p /var/lib/sol-pkg
echo '{"installed_groups": [], "installed_packages": {}}' > /var/lib/sol-pkg/installed.json
```

`state_dir` in sol-pkg.toml, or `SOL_PKG_STATE=DIR`, makes every script use DIR instead, e.g. to look at
the LFS system from the host: `SOL_PKG_STATE=/mnt/lfs/var/lib/sol-pkg`.

Before sol-pkg had its own name this was `/var/lib/lfs-installer` (and
`SOL_PKG_STATE` was `LFS_INSTALLER_STATE`, which still works). If that
directory is there and `/var/lib/sol-pkg` isn't, every command stops and says
to move it: `mv /var/lib/lfs-installer /var/lib/sol-pkg`, with no install
running. Nothing in it depends on where it is.

`sol-pkg deps`, `sol-pkg validate` and `sol-pkg available` also take `--installed FILE`, which reads
the installed packages from FILE instead, e.g. to try a plan against an edited
copy: `sol-pkg deps qt6 --installed /tmp/installed-test.json`.

## The sol-pkg command

`sol-pkg` hands each command to the script that does the work, so it can be run
from any directory.

### Installing

`install.sh` copies the tool (`lib/`) and the databases (`db/`) to
`/usr/lib/sol-pkg/`, about 3 MB, with `/usr/bin/sol-pkg` linked to it; run it
again to update. `PREFIX=/usr/local` installs elsewhere, `DESTDIR=/mnt/lfs`
under another root, and `--with-dev` adds the maintainer scripts and the tests
(not the books). Settings and choices live in `/etc/sol-pkg/` and are left alone.

```
./install.sh                     # as root, from a checkout
sol-pkg settings                 # check where everything is
```

A git checkout can also be used as it is, with `sol-pkg sync` (git pull) to
update it: link `lib/sol-pkg` into the `PATH`, e.g.
`ln -s $PWD/lib/sol-pkg /usr/local/bin/sol-pkg`.

### Commands

```
sol-pkg install zsh [--skip-tests ...]   build and install         (runner.py)
sol-pkg install curl nss brotli          several: just these (installed ones again, e.g. updates), in
                                         the order they need each other, with one plan and summary
sol-pkg steps zsh                        what would run            (runner.py --dry-run)
sol-pkg download zsh                     only fetch the sources    (runner.py --download-only)

sol-pkg list                             installed packages
sol-pkg list py 'lib*'                   ... matching part of the name or a glob, any case
sol-pkg list --outdated                  ... whose version differs from install_db
sol-pkg info zsh wget                    version, dependencies, install date, options, build time
sol-pkg files zsh                        the files zsh installed
sol-pkg owner /usr/bin/zsh               which package installed a file
sol-pkg available                        packages in install_db not installed yet, with
                                         their missing required dependencies
sol-pkg available --ready                ... only those that can be built now
sol-pkg deps git                         what installing git takes, in build order
sol-pkg deps git --no-recommended --with doxygen
sol-pkg choices ffmpeg                   what there is to choose for ffmpeg, with the book's
                                         remarks, and what system.toml decides
sol-pkg choices                          what system.toml sets, checked against install_db
sol-pkg list --needs-rebuild             packages to rebuild since a package listing them in
                                         meta.rebuilds was installed
sol-pkg add pip=25.2                     record a package installed by hand
sol-pkg forget pyyaml                    drop an install record (a mistaken or duplicate add);
                                         files are left alone, --force for runner installs

sol-pkg sync                             git pull --ff-only, in a git checkout
sol-pkg validate                         validate_db.py
sol-pkg validate --summary               ... warnings grouped: missing required deps first
sol-pkg index                            generate_index.py
sol-pkg import wget                      blfs_import.py
sol-pkg bookdiff [PKG...]                how install_db differs from the books (bookdiff.py)
sol-pkg test                             the tools' own tests (tests/)
sol-pkg help install                     the full help of the script behind a command
sol-pkg --db lfs_db deps e2fsprogs       any command on another package database (LFS chapter 8)
```

The examples in the rest of this file call the scripts directly; `sol-pkg`
takes the same arguments.

## Dependencies

`sol-pkg deps PKG` (deps.py) lists what installing PKG takes, in the order to
install it, why each package is there, and roughly how long each takes to
build (from its `sbu`; one SBU is taken as `sbu_minutes` minutes from sol-pkg.toml, 3 if unset, and `--skip-tests`
leaves the time for tests out). `sol-pkg install --with-deps` shows the same list.
The dependencies:

- required dependencies are always pulled in, recommended ones unless
  `--no-recommended`, optional ones only when named with `--with a,b`;
- alternatives (`one_of`, "GTK-3 or GTK-4"): of a required or recommended
  group, one is pulled in. That is the one named with `--with` or `with` in
  system.toml, else one that is installed or already in the plan, or that
  another package in the plan needs anyway (nasm for libjpeg's "NASM or yasm",
  since dav1d needs nasm: the plan is worked out again if the first pass picked
  otherwise), else the first the book lists that is packaged and not left out
  (`--without`, `without`). The plan has a note for each such choice. `sol-pkg available`
  counts a required group as met when any one of it is installed;
- installed packages are skipped and their build dependencies are not looked
  into, but their runtime dependencies are: a missing one is installed (e.g.
  cups-filters, when an earlier run stopped right after cups); a version that
  differs from install_db is reported;
- a dependency also listed under `runtime` is placed after the package that
  needs it, which also resolves the usual runtime cycles. Not for a package
  with `meta.rebuilds`: the rebuild right after it uses it at once, so its
  runtime dependencies come first (glycin's bubblewrap, for the gdk-pixbuf
  rebuild), unless one is the package it rebuilds or that would be a cycle;
- a cycle through build dependencies is broken where `meta.rebuilds` allows
  it (below); other cycles are reported instead of a plan;
- dependencies that are not in install_db are listed: write a package for
  them, or record them with `sol-pkg add NAME=VERSION`.

`sol-pkg install PKG --with-deps` installs that plan:

- it shows the plan and asks once (`--yes` doesn't ask; needed without a
  terminal), and takes `--no-recommended` and `--with` like `deps`;
- it fetches and checks every package's sources before building anything;
- it runs the runner once per package, so `if:` tags see what was installed
  earlier in the same run. `--opt` and `--optional` apply only to PKG; `--skip-tests`,
  `--step`, `--keep`, `--show-output`, `--no-download`, `--insecure-tls` and `--user` to all;
- it stops at the first failure. Fix it, then rerun with `--with-deps
  --resume`: finished packages are installed by then and drop out of the plan,
  and the one that failed continues where it stopped;
- at the end, or when it stops, it prints a summary with one row per build
  (rebuilds get their own row). Each row shows the build time and file count,
  and lists the steps that failed but are marked `may-fail` (with their logs),
  steps skipped with `--step`, and the package's notes. A failed package row
  names the step that failed, and packages that didn't start are listed;
- each install record says why the package was installed: `"reason":
  "requested"` or e.g. `"recommended by git"` (`sol-pkg info` shows it).

### Choices: system.toml

What this system wants differently from the book is kept in one file,
`/etc/sol-pkg/system.toml` (start from [system.toml.example](system.toml.example);
`system.toml` in this directory is read when /etc has none), with the reason for each choice, instead of in the
package files (which stay as the book has them) or in command-line options that
are forgotten after the install:

```toml
[defaults]                  # for every package
with = ["vala"]             # optional dependencies to pull in wherever they are listed
without = ["sphinx"]        # recommended dependencies never to pull in
options = { docs = false }  # package options on or off wherever a package has them
skip_tests = false          # leave out [test] steps

[packages.openssh]          # for one package; overrides [defaults]
options = { service = true }
skip_tests = true
reason = "sshd at boot"
```

- `deps` and `install --with-deps` pull in `with` and leave out `without`, on top
  of `--with`, `--without PKG,...` and `--no-recommended` on the command line. A
  plan names what system.toml pulled in ("optional (system.toml) by ffmpeg") and
  which recommended dependencies were left out. `without` never applies to a
  required dependency.
- `options` switches package options (see [Options](#options)) on or off, also
  inside a `--with-deps` run; `--opt` on the command line overrides it for the
  requested package. `skip_tests` switches on `--skip-tests`. The install record
  keeps what the file decided (`"config"` in installed.json) and every option's
  value (`"options"`); `sol-pkg info` shows both.
- `--no-config` (deps, install) ignores the file; `SOL_PKG_CONFIG=FILE` reads
  another one.
- `sol-pkg choices PKG` shows, before installing, everything there is to decide:
  each dependency with the book's remark on it ("runtime, deprecated", "circular:
  build gdk-pixbuf without glycin first, ..."), whether it is installed or what
  system.toml does with it; each option with its description, whether it is on
  and why; and the package's `[test]` and `if:` steps. `sol-pkg choices` alone
  lists what the file sets and checks it.
- `sol-pkg validate` checks the file too: a `without` naming a required
  dependency is an error; choices that change nothing (a `with` that isn't one of
  the package's optional dependencies, an option a package doesn't have, an
  unknown package) are warnings. A recommended dependency the file leaves out is
  decided, so the validator doesn't warn that it isn't packaged.

### Options

The book offers choices for many packages: steps to run only if you want them
(documentation, extra test suites, starting a daemon at boot, extra components,
configuration files), and build switches to add or change ("Command
Explanations"). Each package lists its choices under `"options"`, with the
book's reason as the description:

```json
"options": {
    "wallpaper": {
        "description": "the wallpaper portal, which is only for GNOME",
        "needs": ["gnome-desktop"],
        "on": "-D wallpaper=enabled",
        "off": "-D wallpaper=disabled"
    },
    "service": {"description": "install and enable sshd.service: to start the SSH server at boot"}
}
```

- A step tagged `[opt:NAME]` runs only when the option is on, `[opt-not:NAME]`
  only when it is off; `{opt:NAME}` in a command is replaced by its `on` or `off`
  text (which may use `{version}`). A download with `"option": NAME` is only
  needed when it is on.
- `docs` (extra documentation) and `tests` (extra test suites: very long ones,
  or ones that fetch data or modules from the network) exist in every package
  that uses them, without being listed. `[opt:tests]` steps also carry `[test]`,
  so `--skip-tests` leaves them out.
- Whether an option is on, first match wins: the command line (`--opt NAME`,
  `--opt NAME=off`, `--optional` for all of them; only for the requested
  package), system.toml (`options` in `[packages.PKG]`, then `[defaults]`), the
  option's `default`, and for an option with `needs`: on when everything it needs
  is installed and not left out (`without`). So `without = ["gnome-desktop"]`
  for xdg-desktop-portal-gtk builds it with `-D wallpaper=disabled`.
- A need can also be a package built with one of its options: plasma-all's
  `discover` needs `"appstream:qt"`, met when appstream's install record says
  it was built with `qt` on. A record without options (an install from before
  options, or `sol-pkg add`) counts as built with it. An option switched on
  anyway (command line, system.toml) says what is missing: "on (system.toml
  [packages.plasma-all]; but appstream built without qt)".
- In a plan, such an option switched on also switches the needed option on for
  that package ("note: appstream is built with its option qt on: plasma-all's
  discover needs it"): what that option needs (qt6) is built before it, its
  build gets `--opt qt`, and an installed copy whose record says it was built
  without the option is rebuilt first.
- In a plan, an option switched on (command line or system.toml) pulls in what it
  needs ("recommended (option wallpaper) by xdg-desktop-portal-gtk"); one
  switched off leaves that out.
- `sol-pkg choices PKG` lists a package's options; `sol-pkg steps PKG` and every
  install print each option's value and why.
- Names shared across packages make one choice in `[defaults]` work everywhere:
  `docs`, `tests`, and `service` (install and enable the package's systemd unit).

### Rebuilds

Some packages add features to ones built before them, and the book says to
rebuild those: Shadow and systemd after Linux-PAM, Mesa after Vulkan-Loader,
cairo after HarfBuzz. List them in the *triggering* package's `meta.rebuilds`:

```
linux-pam.json:   "rebuilds": ["shadow", "systemd"]
harfbuzz.json:    "rebuilds": ["cairo"]
```

- After an install, the runner marks the listed packages that are installed
  as needing a rebuild (`"needs_rebuild": ["linux-pam"]` in installed.json).
  `sol-pkg list --needs-rebuild` shows them; reinstalling one clears its mark.
- `--with-deps` rebuilds a marked package right after the package that
  marked it, if it is part of the plan or one of the installed packages the
  plan depends on, so the rebuilt version is there for what comes next.
  Others are only marked, unless `--rebuilds`, or the triggering package's
  `meta.rebuilds_always` lists them: linux-pam's shadow and systemd, which
  only use PAM once rebuilt, are rebuilt whenever they are installed.
  `sol-pkg deps` shows the rebuilds and marks it expects.
- The resolver uses the same entries to break cycles: cairo recommends
  harfbuzz and harfbuzz recommends cairo, but since harfbuzz rebuilds cairo,
  the plan is cairo (built without harfbuzz), harfbuzz, cairo again. Steps
  tagged `if-not:harfbuzz` / `if:harfbuzz` pick the right options for each
  build.
- The importer can't fill `rebuilds` in, but it adds a `_review` note for
  each sentence in the book about rebuilding a package after another, or
  about a cycle.

A package with `"download": []` has no source: its steps run in an empty
directory. That suits setup pages such as the Xorg build environment
(`xorg-env`), so packages can depend on them.

## Package format

See [db/install_db/item_example.json](db/install_db/item_example.json) for a package that
uses every feature.

| key | required | meaning |
|---|---|---|
| `download` | yes | list of `{"urls": [...], "sums": {...}, "option": NAME}`; the first entry is the source tarball. May be `[]` for a package that only runs steps, e.g. one that installs config files |
| `dl_size`, `inst_size` | yes | sizes in MB, from the book |
| `sbu`, `sbu_tests` | no | the book's estimated build time in SBU, and the extra time for its tests when the book gives that separately ("add 4.1 SBU for tests"); the install plan shows them in minutes, at `sbu_minutes` (3 unless sol-pkg.toml says otherwise), and leaves `sbu_tests` out with `--skip-tests` |
| `meta.version` | yes | the package version; everywhere else, write `{version}` |
| `meta.dependencies` | yes | `required`, `recommended`, `optional`: lists of package names; optionally `runtime`: which of those are only needed to run the package, not to build it, or that the book says to install after it (cups's "Required (Postinstall)" cups-filters); these are installed after the package; optionally `one_of`: groups of alternatives, any one of which will do, e.g. `[["gtk3", "gtk4"]]` (the names are also in one of the kind lists, all in the same one; see [Dependencies](#dependencies)) |
| `meta.license` | no | |
| `meta.dependency_notes` | no | the book's remark on a dependency, by name: `{"libavif": "runtime, deprecated"}`; the importer fills it in, `sol-pkg choices` shows it |
| `meta.book_differences` | no | differences from the book that are on purpose, with the reason, by the key `sol-pkg bookdiff` prints: `{"version": "10.6p2 fixes CVE-...", "dep:linux-pam": "..."}` (see [Comparing with the books](#comparing-with-the-books)) |
| `meta.rebuilds` | no | installed packages to rebuild once this one is installed, e.g. `["shadow", "systemd"]` for linux-pam (see [Dependencies](#dependencies)) |
| `installation` | yes | the build steps, in order (below) |
| `max_build_jobs` | no | number, or an expression like `"{mem_gb} / 2"`; default and upper limit is nproc + 1 |
| `options` | no | the book's choices for the package; see [Options](#options) |
| `components` | no | the tarballs a loop page builds (x7lib, frameworks6, plasma-all); see [Loop pages](#loop-pages) |
| `notes` | no | printed after a successful install |
| `installed_programs`, `installed_libraries`, `installed_directories` | no | from the book's "Contents" section |

**Downloads.** Every download is needed for an install, except those with
`"option": NAME`, which are only needed when that option is on. The local file name
is the last part of the URL (without any `?query`); all mirrors of one download
must have the same file name. Use `md5sum` (what BLFS lists) or `sha256sum`.

**Package names** are the file names: `shells/zsh.json` is `zsh`. Dependencies and
`if:`/`if-not:` tags use these names.

## Steps

Each step is one string, `role[tags]: command`:

```
"user: ./configure --prefix=/usr"
"user[test]: make check"
"root: make install"
```

- `user:` runs as the build user (`builder`), `root:` as root.
- Each step runs in its own `bash -eo pipefail`, but the current directory and
  shell variables carry over to the next step, so `cd build` or
  `export FOO=bar` keep working, also when the next step runs as the other user.
- Each step first sources `/etc/profile` (and so `/etc/profile.d/*.sh`), like a
  login shell. Variables that packages put there, such as `/opt/rustc/bin` in
  `PATH` from rustc or `XORG_PREFIX`, are set without the package listing them.
  Only variables a step changes are carried over; the rest come from the
  profile again, for the step's own user. A carried `PATH` keeps the
  directories the profile adds for that user (`/usr/sbin` for root). The umask
  is always 022, whatever `umask.sh` says.
- The source tarball is unpacked in `/blfs_sources`, and the first step starts in
  the unpacked directory, so the book's `../foo.patch` paths work as written.
  It may also be a `.zip` (the DocBook packages), which needs no extra step.
  A zip with its files at the top instead of in one directory, like
  `docbook-xml-4.5.zip`, is unpacked into `/blfs_sources/<name>-<version>`,
  which is what the book does by hand with `python3 -m zipfile -e`.
- A step may span several lines (`\n` in the JSON), e.g. for a heredoc.
- Don't end a step with `&&`; split it into steps or join the lines.

### Tags

| tag | effect |
|---|---|
| `opt:NAME` | runs only when option NAME is on (`opt:docs`, `opt:tests`, or one of the package's `options`) |
| `opt-not:NAME` | runs only when option NAME is off |
| `test` | skipped with `--skip-tests` |
| `may-fail` | if it fails, the install continues and the failure is recorded |
| `if:PKG` | runs only if PKG is in `installed.json` |
| `if-not:PKG` | runs only if PKG is not in `installed.json` |
| `graphical` | runs only in a graphical session (`DISPLAY` or `WAYLAND_DISPLAY` set when sol-pkg starts), with `DISPLAY`, `WAYLAND_DISPLAY`, `XAUTHORITY` and `XDG_RUNTIME_DIR` passed on; from a text console it's skipped, with a note |
| `session-bus` | runs under `dbus-run-session`, with a D-Bus session bus of its own (the build user can't use the desktop's) |

Tags combine, e.g. `user[test,may-fail]: make check`. A step runs only if
all of its tags allow it, so `[if:doxygen,if:graphviz]` needs both packages.
For tests the book says need "an active graphical session with a bus address"
(NetworkManager, cups, pygobject3) that is `[test,graphical,session-bus]`; the
importer adds both from the book's sentence. A `[graphical]` step runs as the
build user, so that user must be able to reach the display: the same user as
the session, or let in with e.g. `xhost +SI:localuser:builder`.

`if:` and `if-not:` together choose between two versions of a step:

```
"user[if:doxygen]: ./configure --prefix=/usr --enable-docs",
"user[if-not:doxygen]: ./configure --prefix=/usr --disable-docs",
```

### Placeholders

| placeholder | value | allowed in |
|---|---|---|
| `{version}` | `meta.version` | steps, notes, download URLs, `installed_*` |
| `{build_jobs}` | from `max_build_jobs` and the machine | steps, notes |
| `{nproc}`, `{mem_gb}` | CPU count, memory in GB | steps, notes, `max_build_jobs` |
| `{setting:NAME}` | `NAME` in the config file's `[settings]` (a list: space-separated); a step that runs without one is an error | steps |

Shell variables such as `${FOO}` and brace expansions like `zsh.{html,txt}` are left
alone.

### Config files

Config files the book creates with `cat > /etc/... << "EOF"` go in the package's
files directory instead, and the step names them:

```
"root: {config-file:etc/pam.d/system-auth}"                  -> /etc/pam.d/system-auth, mode 644
"root: {config-file:test/other,/etc/pam.d/other}"            -> a different destination
"root: {config-file:etc/foo/secret.conf,/etc/foo/secret.conf,600}"
```

The source path is relative to the files directory (`security/linux-pam/` for
`security/linux-pam.json`). It must be the whole step. The validator warns
about files in the directory that no step uses.

## Running an install

```
python3 lib/runner.py zsh --dry-run          # show which steps run, with placeholders filled in
python3 lib/runner.py zsh                    # as root
python3 lib/runner.py zsh --skip-tests --keep
python3 lib/runner.py zsh --resume           # after fixing a failed step
python3 lib/runner.py zsh --step             # ask before every step: run, skip, run the rest, or stop
python3 lib/runner.py zsh --show-output      # the steps' output in the terminal too, not only in the logs
python3 lib/runner.py git --with-deps        # install git's missing dependencies first, then git
python3 lib/runner.py zsh --download-only    # just fetch the sources (no root needed)
```

The runner checks the package with the validator, makes sure the needed sources
are in `/blfs_sources`, unpacks the source and runs the steps.

- **Missing sources are downloaded.** The runner tries each URL in turn, and a
  file is only kept (renamed from a temporary `.part` name) once its checksum
  matches. A file that is already there with a wrong checksum is an error:
  delete it to download it again. `--no-download` turns downloading off.
- **No CA certificates yet?** Until BLFS's make-ca is installed, HTTPS downloads
  fail with a certificate error. Download the file by hand, or use
  `--insecure-tls`. That skips the certificate check, but the checksum is still
  verified, so a wrong file is still rejected.

- **Step output goes to the logs** (`/blfs_sources/.logs/<pkg>-<ver>/NN-role.log`).
  The terminal shows one status line per running step, redrawn in place: elapsed
  time, lines so far and the latest line (only on a terminal; piped, nothing until
  the step ends), then `done in ...`. `--show-output` shows the output as it comes
  instead, as before.
- **If a step fails,** the runner stops and prints the log's last 30 lines and its path. You can edit the
  step in the JSON, then `--resume` continues from that step with the original
  options and `--skip-tests` choice. Editing steps is fine; adding or
  removing steps means starting over.
- **With `--step`,** the runner shows each step and asks before running it.
  Skipped steps are listed at the end and recorded with the install (`skipped`
  in `installed.json`). Stopping saves the position: `--resume` starts at that
  step, and asks again only if you pass `--step` again.
- **After the last step,** the runner:
  - writes `/var/lib/sol-pkg/files/<pkg>.list`: every file or symlink whose ctime changed
    during the build. It skips `/proc`, `/sys`, `/dev`, `/run`, `/tmp`, `/var/tmp`,
    `/var/log`, `/var/cache`, `/home`, `/root`, `/mnt`, `/media`, `/blfs_sources`,
    `/var/lib/sol-pkg` and this directory. It also leaves out a few shared files such as
    `/etc/ld.so.cache` and the info `dir`. Files the package only modified
    (e.g. `/etc/shells`) are listed too. On a reinstall, files from the previous
    list that are still on disk stay in it.
  - records the package in `installed.json`: its `meta` plus date,
    flags, failed `may-fail` steps, build time (time spent in steps, including
    failed attempts) and the file list.
  - prints the package's notes.

`installed_db.py owner /usr/bin/zsh` shows which package lists a file.

`installed_db.py add` records packages you installed some other way, e.g. by
following the book by hand. They get no file list, but they count as installed
for `if:`/`if-not:` tags and dependencies:

```
python3 lib/installed_db.py add wget                     # in install_db: meta and version from there
python3 lib/installed_db.py add flit-core=3.12.0 pip=25.2 # not in install_db: give the version
```

## Drafting packages from the book

`dev/blfs_import.py` reads the books in `dev/books/` and writes a draft for each page you
name. A page is looked up in BLFS first, then SLFS (`--book blfs|slfs` to pick one):
- `books/blfs-<version>/`: the HTML book, unpacked (`index.html` at the top) or as
  its tarball (unpacked once into `.book-cache/`).
- `books/slfs-<version>/`: SLFS only comes as DocBook XML; it is rendered to HTML
  into `.book-cache/` with the book's own Makefile (needs make, xsltproc, xmllint
  and the DocBook XSL stylesheets), again whenever a source file is newer.
  SLFS pages have no sizes, checksums or build times, and link BLFS dependencies
  by URL; those are recorded by their BLFS page name.

```
python3 dev/blfs_import.py wget                      # -> dev/drafts/networking-programs/wget.json
python3 dev/blfs_import.py make-ca p11-kit libtasn1
python3 dev/blfs_import.py libsoup3 --fetch-sums     # compute md5 sums for patches (the book has none)
python3 dev/blfs_import.py linux-pam --diff --force  # compare with the package in install_db/
python3 dev/blfs_import.py socat --fetch-sums        # from SLFS (not in BLFS)
```

It takes from the page:
- the downloads, sizes, version, dependencies (including which are runtime-only,
  the book's remark on each, such as "(for PDF support)", and alternatives:
  "GTK-3 or GTK-4", "one of Lynx, Links, or W3m" become `one_of` groups) and
  Contents;
- one step per command, splitting `a &&` chains, but keeping each
  `pushd … popd` together in one step (the directory stack isn't kept between
  steps);
- test commands from text like "To test the results, issue: make check";
- `cat > /etc/... << "EOF"` heredocs as config files. A heredoc whose `EOF`
  is not quoted and that uses `$VARIABLES` stays a shell step, since the shell
  fills those in;
- `export FOO=...` blocks from other sections, such as qt6's installation
  prefix, as the first steps;
- the configuration section's commands too, since many are needed;
- the book's choices as options: steps it offers "if you want" become
  `[opt:docs]`, `[opt:tests]` or a new option described by the book's sentence
  (named `extra`, for you to rename); a `make install-<unit>` offered "to start
  the daemon at boot" becomes `[opt:service]`; and each switch Command
  Explanations shows as optional (`<code class="option">`) becomes an option
  with that switch as its `on` text (or `off` text for `--disable-...` and the
  like), with what its explanation links as `needs`. Where its `{opt:NAME}`
  goes in the commands is left for you, in `_review`.

It replaces the spelled-out version with `{version}` and a plain `make` with
`make -j{build_jobs}`. The category is the book's chapter name; use
`--category` to change it.

After each draft it warns if the package is already in install_db (with its
version there), and lists the required and recommended dependencies that are
not in install_db yet, marking those that already have a draft: the next ones
to import when you build a chain one package at a time.

Systemd units from the book's BLFS Systemd Units tarball: the
`blfs-systemd-units` package keeps that tarball's tree in
`/usr/src/blfs-systemd-units`, and the importer turns a page's
`make install-<unit>` into `make -C /usr/src/blfs-systemd-units install-<unit>`
(as root; it also enables the unit) and adds `blfs-systemd-units` to the
required dependencies.

Python test venvs: each step runs in a new shell that only carries variables
over, so `deactivate` (a shell function from `activate`) would fail in a later
step. The importer drops `source testenv/bin/activate` and `deactivate` and
runs `python3`, `pip3` and `pytest` in between from `testenv/bin/` instead
(`testenv/bin/pip3 install ...`, `testenv/bin/python3 /usr/bin/pytest`).

Everything it had to guess is listed in the draft's `_review` key, e.g. why a
step got an option, notes and warnings from the page, or commands
from the configuration section. `validate_db.py` rejects that key, so a draft
has to be reviewed before it can be used. To finish one:
1. Go through `_review`.
2. Fix the steps.
3. Delete the key.
4. Move the draft and its config files into `db/install_db/`. The tools find it
   there by its file name; there is no index file to update.

Some pages have several packages, each in its own section: `x7driver` (the
Xorg input drivers), `python-modules`, `python-dependencies`, `perl-modules`
and `perl-deps`. Each section becomes its own draft, named after its anchor in
the book (`x7driver.html#libinput` -> `libinput`). That is also the name other
pages' dependency lists use for it, so the drafts refer to each other
correctly. To import:
- every package on the page: `sol-pkg import x7driver`;
- one of them: `sol-pkg import x7driver#libinput`, or `sol-pkg import libinput`
  (when no page has that name, the importer looks for a section).

Pages that build a list of tarballs in one bash loop (`x7lib`, `x7app`,
`x7font`, `x7legacy`, `xcb-utilities`, `frameworks6`, `plasma-all`) become one
package with a `components` list (see [Loop pages](#loop-pages)). The importer:
- reads the list from the page's `cat > ….md5 << "EOF"`: each line is a
  component, with its version and checksum; a commented-out line gets
  `"skip": "commented out in the book"` (give the page's reason, or turn it
  into an option);
- turns the loop body into the shared steps (unpacking and cleanup are the
  runner's job). A `case` branch gives the components it matches their own
  steps, or just `args` when it only adds to one shared step (x7lib's libXt,
  libXpm, libXfont2);
- puts a `{components}` step where the loop was;
- takes the version from the title, or, if the title has none ("Building
  Plasma"), from the components when they all share one, else the book's.

## Comparing with the books

`sol-pkg bookdiff` (bookdiff.py) converts each package's book page as the
importer would and lists how the package file differs, one line per
difference, keyed so a difference can be accepted:

| key | difference |
|---|---|
| `version` | the book has another version |
| `dep:NAME` | a dependency's kind differs, only one side lists it, or only one side has it as runtime |
| `one_of:A/B` | a group of alternatives that only the book or only the package has |
| `component:NAME` | a loop page's component: only one side lists it, another version or checksum, or built on one side and commented out on the other (`component:order`: built in another order) |
| `switch:NAME` | a build switch (`-D NAME=…`, `--enable-NAME`, `--with-NAME`, …): the book's commands use it and the package doesn't (and has no option for it), the package uses one the book doesn't, the values differ, or the book offers it as a choice and the package has it written into a command instead of an option |
| `tied:NAME` | both use a switch that the book's explanation makes depend on a dependency that isn't required ("Remove this if you have X installed"): a candidate for an option with `needs` |
| `choice:NAME` | the book offers a switch the package has no option for |

```
sol-pkg bookdiff                 every package in install_db
sol-pkg bookdiff systemd mesa    only these
sol-pkg bookdiff -v              also optional dependencies, choices without an option,
                                 switches tied to unpackaged dependencies and the
                                 packages that aren't in the books
sol-pkg bookdiff -a              also the accepted differences, with their reasons
sol-pkg bookdiff --strict        exit 1 if a difference isn't accepted
```

Differences in optional dependencies, `choice:` lines, and `tied:` lines whose
dependency isn't packaged are only counted unless `-v` is given: package files
often leave out optional dependencies nobody has packaged, and a switch can't be
turned on for something that isn't there.

A difference that is on purpose goes into the package file, with the reason:

```json
"meta": {
    "book_differences": {"version": "10.6p2: security fix, not in the book yet"}
}
```

It is then only shown with `-a` (`--accepted`). An entry that no longer matches a difference
(the book caught up, or the package changed) is reported, so it can be removed.

## Loop pages

Seven pages build a list of tarballs in one loop. Each is one package whose
`components` say what to download and build; a `{components}` step in
`installation` says when (steps before and after it run once). See
[components.py](lib/components.py) for the format:

```json
"components": {
    "url": "https://www.x.org/pub/individual/lib/{file}",
    "steps": ["user: ./configure $XORG_CONFIG {args}", "user: make -j{build_jobs}", "root: make install"],
    "list": [
        {"name": "libXt", "version": "1.3.1", "md5sum": "...", "args": "--with-appdefaultdir=/etc/X11/app-defaults"},
        {"name": "libpciaccess", "version": "0.19", "md5sum": "...", "steps": ["user: meson setup ...", "..."]},
        {"name": "breeze-icons", "md5sum": "...", "skip": "its own package"},
        {"name": "discover", "md5sum": "...", "option": "discover"}
    ]
},
"installation": ["root: {components}", "root: ..."]
```

- A component's `version` defaults to the package's (all of KDE's are the
  same; every Xorg library has its own). In its steps `{version}` and `{name}`
  are the component's.
- `skip` keeps a component the book comments out in the list, with the reason,
  so bookdiff can still compare the list; `option` builds it only when that
  option is on (plasma-all's discover, flatpak-kcm, plasma-sdk).
- The runner unpacks each component in the sources directory, runs its steps
  there, and removes the tree after it (`--keep` keeps them). `--resume`
  continues at the step that failed, inside the component it was building.
  `sol-pkg steps` lists every step, a component whose steps are all skipped on
  one line, and the components that aren't built.
- The install record lists the components built, with their versions
  (`sol-pkg info`). The file list covers the whole set.
- `sol-pkg bookdiff` compares the list with the book's: `component:NAME` for a
  component only one side has, another version or checksum, or one built on one
  side and commented out on the other; `component:order` if the order differs.

## LFS chapter 8 (lfs_db)

`db/lfs_db/` holds the base system: LFS chapter 8, one package per section, built
in the chroot after chapter 7. `sol-pkg --db lfs_db ...` (or `SOL_PKG_DB=lfs_db`)
makes every command use it instead of install_db. Its `settings.json` says what
differs: the LFS book (import, bookdiff), the sources in `/sources`, root as the
build user, `lfs.toml` as the config file instead of system.toml, and
`"parallel_make": true`: every step gets `MAKEFLAGS` and `TESTSUITEFLAGS` set to
`-j{build_jobs}`, as the book's chroot command sets them, so test suites
(`make check`) run in parallel like the builds (`make -j1 check` still wins).

The packages come from the book (`dev/books/lfs-<version>/`, the HTML tarball):

```
sol-pkg --db lfs_db import chapter08     # every package, in the book's order -> dev/drafts/lfs_db/
sol-pkg --db lfs_db bookdiff             # compare with the book
```

- Each package requires the one before it in the book, so a plan for the last
  (`e2fsprogs`) builds the whole chapter in order. Names are the ones base-lfs
  uses (`elfutils` for "Libelf from Elfutils", `flit_core`).
- Sources come from the book's `wget-list-systemd` and `md5sums`: the package's
  tarball, and every listed file its commands use (patches, tzdata, the systemd
  man pages; documentation tarballs only with `docs`).
- Every step is `root:`. Test steps are `may-fail`: the run goes on and the
  summary lists what failed. The test suites the book calls critical (glibc,
  binutils, gcc, gmp, mpfr) always run (no `[test]`, so `--skip-tests` keeps
  them) and are `may-fail` too, with a note to look at their results.
- `passwd root` and `tzselect` ask questions, so they become notes; `exec
  /usr/bin/bash --login` is left out (each step is a new shell anyway).
- The book's choices are options (GRUB's `bios`/`efi64`/`efi32`, glibc's
  `all-locales`, shadow's `no-mail-spool`, ...), and what it leaves to you is a
  setting: `{setting:timezone}`, `{setting:extra_locales}`, `{setting:paper}`.
  `lfs.toml` sets them for this system (in `/etc/sol-pkg/`, from
  [lfs.toml.example](lfs.toml.example)).

To build chapter 8 with it, in the chroot after chapter 7 (its Python runs the
tools; the runner manages without the ssl, zlib, bz2 and lzma modules):

```
# the sources from chapter 3 in /sources; this directory copied into the chroot;
# lfs.toml.example copied to /etc/sol-pkg/lfs.toml, with [settings] filled in
mkdir -p /var/lib/sol-pkg
echo '{"installed_groups": [], "installed_packages": {}}' > /var/lib/sol-pkg/installed.json
./lib/sol-pkg --db lfs_db install e2fsprogs --with-deps --yes --no-download
```

Each package gets its own install record and file list, so BLFS on top of it
(install_db, the same installed.json) starts from a base that the tools know
version by version. After a failure, fix it and continue with
`--with-deps --resume`; at the end, run `passwd root` (and `tzselect` if you
want to choose the timezone interactively) and go on with chapter 9.

## Tests

`sol-pkg test` (or `python3 -m unittest discover -s tests -t .` here) runs the
tools' own tests. They use only the standard library, need no root and touch
nothing outside a temporary directory, so they run on the LFS system and on
the host alike. `sol-pkg test -v` names each test; `sol-pkg test 'test_deps*.py'`
runs one file.

- `test_validate.py`: step syntax, single packages, `--summary`, and that the
  whole install_db validates without errors;
- `test_deps.py`: build order, runtime dependencies and cycles broken through
  `meta.rebuilds`, on a small made-up database, plus gdk-pixbuf's real plan;
- `test_runner.py`: which steps run (tags), build jobs, placeholders, and where
  a source archive unpacks;
- `test_installed_db.py`: `add` and `forget`, against a temporary state directory;
- `test_import.py`: the importer on real book pages (skipped when a book isn't in
  `dev/books/`), one test per page shape or past bug, and that no switch the book
  offers as a choice is written straight into a package's commands;
- `test_system_config.py`: system.toml, options, and how plans and runs use them;
- `test_bookdiff.py`: the comparison with the books, on made-up packages and a
  few real pages;
- `test_components.py`: loop pages: the format, its checks, how the runner
  expands and unpacks components, the importer on the real pages, and bookdiff;
- `test_settings.py`: where each setting comes from, and the checks on sol-pkg.toml
  and settings.json (the tests themselves ignore this machine's sol-pkg.toml);
- `test_lfs.py`: LFS chapter 8: settings, a database's settings.json, the runner
  without compression modules, the importer on the LFS book, bookdiff's chain.

When fixing a bug in the tools, add a test that fails without the fix.

## Not done yet

- File lists do not tell created files apart from modified ones, so they are
  not safe to use for uninstalling.
