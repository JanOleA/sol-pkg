# Using sol-pkg

How to install packages with sol-pkg and keep them up to date, and where it keeps
what it knows. How plans, rebuilds and records work inside is in
[internals.md](internals.md), and how to write a package file in
[packages.md](packages.md).

- [Settings](#settings)
- [Where things are](#where-things-are)
- [Choices: system.toml](#choices-systemtoml)
- [Options](#options)
- [Plans: dependencies](#plans-dependencies)
- [Installing a plan](#installing-a-plan)
- [Running an install](#running-an-install)
  - [Steps as a script](#steps-as-a-script)
- [Keeping the system up to date](#keeping-the-system-up-to-date)
  - [New versions](#new-versions)
  - [Packages to rebuild](#packages-to-rebuild)
  - [Files an upgrade leaves behind](#files-an-upgrade-leaves-behind)
- [Rebuilding some components of a loop page](#rebuilding-some-components-of-a-loop-page)
- [Kernel options](#kernel-options)
- [Install records](#install-records)
- [Shell completion](#shell-completion)

## Settings

Every path below can be changed in `/etc/sol-pkg/sol-pkg.toml` (`sol-pkg help
settings` lists the keys; `SOL_PKG_SETTINGS=FILE` reads another file).
`sol-pkg settings` shows each setting in effect and where it comes from. A
setting is taken from the first of:

1. the environment: `SOL_PKG_DB` (or `--db`), `SOL_PKG_CONFIG`, `SOL_PKG_STATE`;
2. a `[db.NAME]` table in sol-pkg.toml, for that database only;
3. the database's own `settings.json` (lfs_db's `/sources` and root; its
   `description`, `book` and `chapters` describe the database and are only set there);
4. the top level of sol-pkg.toml, for every database;
5. the defaults: the paths below, `builder`, 3 minutes per SBU.

```toml
# /etc/sol-pkg/sol-pkg.toml on a slower machine, logs kept apart from the sources
sbu_minutes = 5
logs_dir = "/var/log/sol-pkg"
parallel_make = true
```

`sbu_minutes` is how long one SBU takes on this machine. Plans use it to turn
each package's `sbu` (and `sbu_tests`, unless `--skip-tests`) into minutes.

`sbu_minutes = "auto"` learns it from this machine's own builds, in its install
records:

- Each build records the book's SBU for what it ran: the package's `sbu`, plus
  its `sbu_tests` if a test step ran.
- The value is the builds' total time divided by their total SBU, so long
  builds weigh more than short ones.
- Only builds of at least `sbu_auto_min_sbu` SBU count (default 1). Small builds
  are mostly configure and other fixed costs, which don't scale with SBUs.
- Until the builds counted add up to 10 SBU, `sbu_auto_default` (default 3) is
  used.

`sol-pkg settings` shows the value and how many builds it comes from. A build
with steps skipped at `--step`'s prompt, or with `--only`, isn't counted.

```toml
sbu_minutes = "auto"
sbu_auto_default = 5.5   # until it has learned enough
sbu_auto_min_sbu = 2     # only builds of 2 SBU or more
```

`parallel_make = true` sets `MAKEFLAGS` and `TESTSUITEFLAGS` to
`-j{build_jobs}` for every step, as the book assumes (its "Using Multiple
Processors"). Most package files already run `make -j{build_jobs}`, but some
steps still run a plain `make`, and each step starts with a fresh environment,
so a `MAKEFLAGS` set in your shell doesn't reach them. `max_build_jobs` still
caps the number of jobs, and a step's own `make -j1` wins.

A config file given by name (`system.toml`, `lfs.toml`) is read from the
directory of sol-pkg.toml, then from `/etc/sol-pkg/`, and otherwise from the
sol-pkg directory (above `lib/`). So on the LFS host,
`SOL_PKG_SETTINGS=$LFS/etc/sol-pkg/sol-pkg.toml` finds the `lfs.toml` beside it,
and the same files are `/etc/sol-pkg/` once you are in the chroot.

`profile` is the file every step sources first (`/etc/profile`). A relative path
is in the database's directory: lfs_tools_db's `profile.sh` gives its steps the
lfs user's environment from LFS chapter 4.

`file_lists = false` skips the scans before and after each build, so no file list
is recorded (lfs_tools_db: the temporary tools are replaced in chapter 8, and a
scan from the host would cover the host).

`lfs_dir` is the LFS partition (lfs_tools_db: `/mnt/lfs`). Every step gets it as
`LFS`, and `sources_dir`, `logs_dir`, `state_dir` and `profile` may use
`{lfs_dir}`, so one line moves them all:

```toml
[db.lfs_tools_db]
lfs_dir = "/media/lfs"
```

## Where things are

The runner keeps its working files in `/blfs_sources` (`sources_dir`), which also
holds the source tarballs:

```
/blfs_sources/<tarballs, patches>   downloaded by the runner, or by hand
/blfs_sources/<pkg>-<ver>/          unpacked source tree (removed after install unless --keep)
/blfs_sources/.state/<pkg>-<ver>/   progress for --resume; step.json: the running step's status
/blfs_sources/.logs/<pkg>-<ver>/    one log per step: NN-user.log / NN-root.log (logs_dir)
/blfs_sources/.logs/<pkg>-<ver>.prev-1/  the build before (a rebuild, --only, a failed
                                    build started over); .prev-2 and .prev-3 before that
```

What is installed is recorded on the system itself (`state_dir`), not in the repo:

```
/var/lib/sol-pkg/installed.json       what is installed (written by the runner)
/var/lib/sol-pkg/files/<pkg>.list     files each package installed or changed
/var/lib/sol-pkg/files/<pkg>.modified ... those of them that were there before it
/var/lib/sol-pkg/files/<pkg>.dirs     the directories it created
/var/lib/sol-pkg/files/<pkg>.sonames  the sonames its libraries provide and its files need
/var/lib/sol-pkg/files/<pkg>.stale    files an upgrade left behind
/var/lib/sol-pkg/runner.lock          only one install runs at a time, whichever database it is from
/var/lib/sol-pkg/installed.json.lock  held while installed.json is changed
/var/lib/sol-pkg/run.json             the plan of the install running now, or the last one (sol-pkg status)
```

The first `sol-pkg install` or `add` on a new system creates `installed.json`. It
stops instead when the file is missing for another reason: there are file lists of
installed packages without it, or its partition isn't mounted. [What an install
records](internals.md#what-an-install-records) has more on each file.

`state_dir` in sol-pkg.toml, or `SOL_PKG_STATE=DIR`, makes every command use DIR
instead, e.g. to look at the LFS system from the host:
`SOL_PKG_STATE=/mnt/lfs/var/lib/sol-pkg`. A database can keep its own records
(`state_dir` in its settings.json or `[db.NAME]`): lfs_tools_db keeps them in
`$LFS/sources/.sol-pkg-tools/`, since its glibc and bash are not chapter 8's. The
runner's lock is in `state_dir` too, so it only keeps out installs that use the
same records.

`sol-pkg deps`, `sol-pkg validate` and `sol-pkg available` also take
`--installed FILE`, which reads the installed packages from FILE instead, e.g.
to try a plan against an edited copy:
`sol-pkg deps qt6 --installed /tmp/installed-test.json`.

## Choices: system.toml

What this system wants differently from the book is kept in one file,
`/etc/sol-pkg/system.toml` (start from [system.toml.example](../system.toml.example);
`system.toml` in the sol-pkg directory is read when /etc has none), with the
reason for each choice, instead of in the package files (which stay as the book
has them) or in command-line options that are forgotten after the install:

```toml
[defaults]                  # for every package
with = ["vala"]             # optional dependencies to pull in wherever they are listed
without = ["sphinx"]        # recommended dependencies never to pull in
options = { docs = false }  # package options on or off wherever a package has them
skip_tests = false          # leave out [test] steps

[settings]                  # values the steps use: {setting:NAME}
desktop_user = "me"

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
- `[settings]` holds what the book leaves to you, such as a user name. A step
  uses it as `{setting:NAME}` (a list goes in space-separated). `desktop_user`,
  the user (or users) of the desktop: networkmanager adds them to the netdev
  group, and the dotfiles package sets up their home directory. system-setup
  (LFS chapter 9's files) takes `hostname`, `domain`, `host_address`, `keymap`,
  `console_font`, `locale` and `timezone`. `--set NAME=VALUE` on the command line
  (install, steps) overrides the file, for every package of the run, and a
  package may have a default of its own (its `settings`); `sol-pkg choices PKG`
  shows each setting's value and where it comes from. A step that needs a
  setting none of these gives is an error; `install --with-deps` checks the
  whole plan for that before it starts, and `--dry-run` notes it.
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

## Options

Options are the book's choices for a package: steps to run only if you want them
(documentation, extra test suites, starting a daemon at boot, extra components,
configuration files), and build switches to add or change. `sol-pkg choices PKG`
lists a package's options; `sol-pkg steps PKG` and every install print each option's
value and why.

Whether an option is on is decided by the first of these that says:

1. the command line: `--opt NAME`, `--opt NAME=off`, or `--optional` for all of
   them; only for the requested package;
2. system.toml: `options` in `[packages.PKG]`, then in `[defaults]`;
3. the option's own `default`;
4. for an option with `needs`: on when everything it needs is installed and not
   left out (`without`). So `without = ["gnome-desktop"]` for
   xdg-desktop-portal-gtk builds it with `-D wallpaper=disabled`.

`docs`, `tests` and `service` mean the same in every package, so one choice in
`[defaults]` works everywhere ([packages.md](packages.md#options) says what each
covers).

In a plan, an option that is switched on pulls in what it needs. Where it needs
another package built with one of its options, that one is switched on too (see
[Options that need other packages](internals.md#options-that-need-other-packages)).

## Plans: dependencies

`sol-pkg deps PKG` lists what installing PKG takes, in the order to install it,
why each package is there, and roughly how long each takes to build (see
`sbu_minutes` in [Settings](#settings); `--skip-tests` leaves the time for tests
out). `sol-pkg install PKG --with-deps` shows the same list. Its notes include
the kernel options the packages need that the running kernel lacks (see
[Kernel options](#kernel-options)).

- Required dependencies are always pulled in, recommended ones unless
  `--no-recommended`, and optional ones only when named with `--with a,b`.
  `--without a,b` leaves out recommended ones.
- Of alternatives ("GTK-3 or GTK-4"), one is pulled in: the one you name with
  `--with`, else one that is installed or in the plan anyway, else the first the
  book lists. The plan has a note for each such choice.
- Installed packages are skipped. A version that differs from install_db is
  reported.
- Installed packages that are marked for a rebuild, and that the plan needs, are
  rebuilt (see [Packages to rebuild](#packages-to-rebuild)).
- Dependencies that are not in install_db are listed: write a package for them, or
  record them with `sol-pkg add NAME=VERSION`.

[Which dependencies a plan has](internals.md#which-dependencies-a-plan-has) has
every rule, also for the order.

A machine's package list can live in a file: `@FILE` in place of package names
reads them from FILE, any number to a line, with `#` comments and blank lines
left out. It works wherever a command takes package names:

```
sol-pkg deps @packages.txt                    # the plan for everything in the list
sol-pkg install @packages.txt --with-deps
sol-pkg deps @packages.txt --installed FILE   # against a copy of installed.json
```

## Installing a plan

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
  "requested"` or e.g. `"recommended by git"` (`sol-pkg info` shows it);
- it doesn't downgrade: when install_db has an older version of a package than
  the one installed (a database older than the package, e.g. sol-pkg installed
  from a newer release tarball than its database knows), the plan shows it as
  `DOWNGRADE` and the install stops before it starts, unless `--downgrade` is
  given. A rebuild that a package's `meta.rebuilds` asks for during the run is
  left out instead, with a note, and stays marked. `list --outdated` shows such
  a version as `(older)`.

## Running an install

```
sol-pkg steps zsh                        # show which steps run, with placeholders filled in
sol-pkg install zsh                      # as root
sol-pkg install zsh --skip-tests --keep
sol-pkg install zsh --resume             # after fixing a failed step
sol-pkg install zsh --step               # ask before every step: run, skip, run the rest, or stop
sol-pkg install zsh --show-output        # the steps' output in the terminal too, not only in the logs
sol-pkg download zsh                     # just fetch the sources (no root needed)
sol-pkg status                           # from another terminal: the install running now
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
  the step ends), then `done in ...`. When the output has a progress counter
  (ninja's `[12/345]`, cmake's `[ 45%]`, meson test's and ctest's `12/345`,
  Python's test suite, `N out of M`), the line also shows the share done and,
  once the counter has moved for a while, the time left at its pace so far
  (`45%, ~2m 10s left`). A new counter, such as the tests' after the build's,
  starts the estimate over. `--show-output` shows the output as it comes
  instead. When a package is built again (a rebuild, `--only`, or starting over
  after a failure), the earlier logs move to `<pkg>-<ver>.prev-1`; the logs of
  the last 3 builds are kept. `--resume` adds to the current logs.
- **`sol-pkg status` shows a running install from another terminal** (or over
  ssh; no root needed). It lists the command, each package of the plan in order
  (the last few done with how long they took, `--all` for every one), the running
  package's step with the same status line as the install's terminal (lines,
  share done, time left), and the packages still to come with the book's
  estimate and their total. Rebuilds the run adds (`meta.rebuilds`) show up as
  they're queued. After the install it shows how the last one ended; a run whose
  process is gone shows as stopped.
- **If a step fails,** the runner stops and prints the log's last 30 lines and its
  path. You can edit the step in the JSON, then `--resume` continues from that
  step with the original options and `--skip-tests` choice. Editing steps is
  fine; adding or removing steps means starting over.
- **With `--step`,** the runner shows each step and asks before running it.
  Skipped steps are listed at the end and recorded with the install (`skipped`
  in `installed.json`). Stopping saves the position: `--resume` starts at that
  step, and asks again only if you pass `--step` again.
- **A `[graphical]` step** (tests that need a display) runs only when sol-pkg was
  started in a graphical session, and as the build user, so that user must be
  able to reach the display: the same user as the session, or let in with e.g.
  `xhost +SI:localuser:builder`. From a text console it's skipped, with a note.
- **After the last step,** the runner scans for the files the build installed,
  writes the package's file lists and its record in `installed.json`, and prints
  the package's notes. [What an install
  records](internals.md#what-an-install-records) says what each has.

### Steps as a script

`sol-pkg steps PKG --script` prints what the runner would run as a shell script
to run by hand (or to read), with the options, `{setting:...}` values and
placeholders filled in as for an install on this machine. `--script-dir DIR`
writes one file per package instead, numbered in build order (`01-NAME.sh`, ...),
and `--with-deps` gives the whole plan (the plan itself goes to stderr):

```
sol-pkg steps zsh --script > zsh.sh
sol-pkg --db lfs_tools_db steps gcc-pass2 --with-deps --script-dir /mnt/lfs/scripts
```

Each script looks like hand-written LFS notes:

```
PACKAGE=glibc-2.44
time (
    set -eo pipefail
    JOBS=${JOBS:-8}
    [ "$(id -un)" = lfs ] || { echo "run this as lfs"; exit 1; }
    cd "$LFS/sources"
    rm -rf -- "${PACKAGE:?PACKAGE is not set}"
    tar xvf glibc-2.44.tar.xz
    cd "$PACKAGE"
    ...the steps...
    echo "$PACKAGE OK"
)
if [ $? -eq 0 ]; then
    cd "$LFS/sources" &&
    rm -rf -- "${PACKAGE:?PACKAGE is not set}" && echo "sources removed"
fi
unset PACKAGE
```

- The steps run in one subshell with `set -eo pipefail`, as each runner step does:
  the first failure stops the build and leaves the source tree. An `exit` in a step
  ends only the subshell, so a script can be run (`bash glibc.sh`) or pasted into a
  shell. `cd` and variables carry from step to step, as in the runner.
- It runs as the build user, or as root when every step is a root step. In a build
  user's script the root steps run through `as_root` (sudo), which reads them from a
  heredoc; root steps in a row share one. Root steps get `TAR_OPTIONS=--no-same-owner`,
  as in the runner.
- `make -j$JOBS`: `JOBS` is this machine's `build_jobs` unless set when the script
  runs (`JOBS=4 bash glibc.sh` on a smaller machine). With `parallel_make`,
  `MAKEFLAGS` and `TESTSUITEFLAGS` too.
- Steps the runner would skip (options off, `--skip-tests`, `if:` tags against
  this machine's `installed.json`) are left in as comments. `[may-fail]` steps
  report a failure and go on; `[matches-fail]` and `[session-bus]` work as in the
  runner. Config files are written with a heredoc.
- A profile other than `/etc/profile` (lfs_tools_db's `profile.sh`) is copied in
  at the top, and with `lfs_dir` set the script stops unless `LFS` is set and
  `SOURCES_DIR` is written as `$LFS/sources`.
- The directory a tarball unpacks to comes from the tarball when it is in
  `/blfs_sources`; when it isn't, it is a guess, and the script's header says so.
- Loop pages (x7lib, frameworks6, plasma-all) aren't written as scripts.

## Keeping the system up to date

In this order:

```
sol-pkg sync                     # the latest sol-pkg and package database
sol-pkg list --outdated          # installed packages it has newer versions of
sol-pkg upgrade --dry-run        # what an upgrade would build
sol-pkg upgrade                  # install them, and rebuild what they affect
sol-pkg list --needs-rebuild     # anything still marked for a rebuild?
sol-pkg rebuild                  # ... rebuild it
sol-pkg stale                    # the files the old versions left behind
```

All but `list`, `stale` and the dry run are run as root.

### New versions

`sol-pkg upgrade` installs the newer versions `list --outdated` shows, and rebuilds
the packages that are marked for it:

```
sol-pkg upgrade --dry-run                            # each database's plan
sol-pkg upgrade --dry-run --installed copy.json      # ... for another system's records
sol-pkg upgrade --yes --skip-tests                   # install's options go to each run
```

- It goes database by database, lfs_db's packages first, since the others are built
  with them (see [How sol-pkg upgrade works](internals.md#how-sol-pkg-upgrade-works)).
- A failed run stops the rest. Fix it, then run `sol-pkg upgrade` again (or
  `install --with-deps --resume` for the run that stopped).
- Left out, with a note: packages recorded by hand (`sol-pkg add`; sol-pkg didn't
  build them), and those whose database has an older version than the installed one.
  Packages no database has aren't looked at.

### Packages to rebuild

A package is marked for a rebuild when:

- one it can use is installed after it, and the book says to rebuild it then: Shadow
  and systemd after Linux-PAM, Mesa after Vulkan-Loader, cairo after HarfBuzz;
- an upgrade leaves it without what it was built against: Python modules in the old
  version's directory, or a library whose soname changed (see [What an upgrade marks
  for a rebuild](internals.md#what-an-upgrade-marks-for-a-rebuild)).

```
sol-pkg list --needs-rebuild     # the marked packages, and after what
sol-pkg rebuild --dry-run        # the plans to rebuild them (--installed FILE: another system's)
sol-pkg rebuild                  # rebuild them all, lfs_db's first; takes install's options
sol-pkg unmark PKG               # not needed here: clear the mark without rebuilding
```

- `install --with-deps` and `upgrade` rebuild the marked packages their plan needs as
  they go (see [Rebuilds in a plan](internals.md#rebuilds-in-a-plan)). `--rebuilds`
  has them rebuild every package the run marks.
- Installing a marked package again clears its mark. `unmark` is for when this system
  doesn't use the feature the rebuild would add; installing the triggering package
  again marks it again.

Marks only cover what the book and the install records say to rebuild. Two checks
find more:

- `sol-pkg list --options-changed`: installed packages that a build today would give
  other options than their record has. Usually a dependency an option needs was
  installed after it (libcanberra's `gtk3`), or system.toml or the package file
  changed. `sol-pkg install PKG` rebuilds one with today's options.
- `sol-pkg logcheck --rebuilds` (sol-pkg installed with `--with-dev`): what the
  configure steps in the build logs didn't find, and that is installed now, by the
  package to rebuild. That covers features a package picks up on its own, without an
  option, like Discover's flatpak backend. Documentation tools (doxygen, gi-docgen)
  show up too; those only matter with `docs`. See
  [maintaining.md](maintaining.md#checking-a-machines-build-logs).

### Files an upgrade leaves behind

An upgrade installs over the version before and removes nothing, so a file the old
version installed and the new one doesn't stays: `/usr/bin/gawk-5.4.1` after gawk
5.4.2, the old version's doc directory, a library whose name changed. The install
says how many there are, and `sol-pkg stale` lists them:

```
sol-pkg stale                # the packages with stale files, how many to remove and left alone
sol-pkg stale gawk           # each file, and why the others are left alone
sol-pkg stale gawk --remove  # remove the files to remove, and the package's directories they leave empty
sol-pkg stale --remove       # every package's, after showing how many and asking (--yes: without asking)
```

- An install never removes them itself. Look at the reports for a while before
  trusting them.
- Files that may still be needed or are yours are left alone, with the reason: those
  in `/etc` and `/var`, those changed since, a library another package still needs,
  and all of them until the packages marked for a rebuild are rebuilt ([Which ones are
  left alone](internals.md#which-ones-are-left-alone) has the full list).
- So run `sol-pkg rebuild` first. Removing some files can also make others removable;
  `stale --remove` then says to run it again.

## Rebuilding some components of a loop page

A loop page (x7lib, frameworks6, plasma-all; see
[packages.md](packages.md#loop-pages)) is one package, but a component of it
can be built again on its own, e.g. Discover after installing flatpak, which
it only uses if flatpak was there when it was built:

```
sol-pkg steps plasma-all --only discover          # what would run
sol-pkg install plasma-all --only discover        # as root
sol-pkg install plasma-all --only discover,flatpak-kcm
```

- The package has to be installed already, at the version in install_db:
  `--only` adds to that install, it doesn't upgrade it.
- Only the named components are unpacked and built, and only their sources are
  needed. The package's own steps before and after the loop (plasma-all's
  symlinks and PAM files, frameworks6's moving of `/opt/kf6`) don't run.
- Naming a component that has an option (discover, flatpak-kcm) switches that
  option on; `--opt` can still switch it off.
- The install record keeps its date, reason, options and build time. It gets the
  new files added to the file list, the components' versions, their options on,
  and `components_rebuilt` with the date of each (`sol-pkg info` shows them).
  Other packages' `meta.rebuilds` marks are not set, and its own stay.
- `--resume` continues such a run, also without `--only`.

## Kernel options

Some packages need options in the kernel: FUSE to mount anything, user
namespaces for bubblewrap's sandboxes, a DRM driver for Mesa, more for their
tests. Package files record them, with what each is for (from the book's
Kernel Configuration sections and its text: see
[packages.md](packages.md#kernel-options)); `sol-pkg kernel` lists them and
checks them against a kernel configuration:

```
sol-pkg kernel fuse bubblewrap            what these need, checked against the running kernel
sol-pkg kernel @packages.txt --with-deps  ... for their whole plan (takes deps' options)
sol-pkg kernel --system --lfs             everything installed, and what LFS 10.3 asks for
sol-pkg kernel --all --no-check           everything the database records
sol-pkg kernel ... --missing              only what the configuration doesn't have
sol-pkg kernel ... --config FILE          check FILE: a .config, a kernel tree, a config.gz
sol-pkg kernel ... --fragment             a fragment to merge into a .config (--missing: what it lacks)
```

The options are shown as `make menuconfig` shows them, under their menus, as
the books draw them: `<*/M>` built in or a module, `<*>` or `[*]` built in,
`<M>` a module, `[ ]` off, `(text)` a string; `< /*/M>` is one of several, or
optional. Each has its symbol, whether the configuration has it (`ok`,
`MISSING`, `SET` for one that should be off, `-` for one that is optional or
one of several), and the packages that need it. Then comes what each package
needs them for:

```
File systems --->
  <*/M> FUSE (Filesystem in Userspace) support   [FUSE_FS]  ok (y)            fuse
    <*/M> Character device in Userspace support  [CUSE]     MISSING (absent)  fuse (tests)

What for:
  fuse: mounting FUSE file systems
      FUSE_FS ok
  fuse, tests: test_cuse fails without CUSE
      FUSE_FS ok, CUSE MISSING

Missing: CUSE (fuse, tests)
In make menuconfig, / searches for a symbol (without CONFIG_); the number by a result jumps to it.
```

What applies depends on the build, as for its steps: what only the tests need
counts when a test step would run (not with `--skip-tests`, nor when they are
behind an option that is off), and what an option needs when the option is on
(as `deps` and `install` decide it, from `--opt`, system.toml and what is
installed). For installed packages (`--system`, and the installed part of a
`--with-deps` plan) the options their install record has count, and their tests
don't. What is left out is listed under "Not needed here". `--all` shows
everything.

The running kernel's configuration is `/proc/config.gz` (with
`CONFIG_IKCONFIG_PROC`) or `/boot/config-RELEASE`, as LFS 10.3 installs it. The
exit status is 1 when something that isn't optional is missing.

Plans and installs check it too. The plan that `deps` and `install` print has a
note for each package that will be built and needs something the running
kernel lacks, by the same rules (its tests only when they run, an option only
when it is on). Optional features are counted on one line. A last note gives the
`sol-pkg kernel` command that shows where they are in menuconfig. A single
`install PKG` (and `steps PKG`) prints the same notes before it starts:

```
note: the running kernel lacks NET_SCH_SFQ=y, NET_SCH_TBF=y, NET_SCH_INGRESS=y (networkmanager, tests)
note: the running kernel lacks 1 optional kernel feature (gtk4)
note: `sol-pkg kernel networkmanager gtk4 --opt tests --missing` shows where they are in menuconfig
```

They only warn; the install goes ahead (many are for tests, or for hardware the
machine may not have). There are none when the running kernel's configuration
isn't there, nor for `deps --installed FILE`, a plan for another system.

For a new kernel, before building it, check its `.config` against what the
system will need; in the LFS chroot (10.3), with the packages planned for later:

```
(lfs chroot) # sol-pkg kernel @packages.txt --with-deps --lfs --config /sources/linux-<version>
```

`--fragment` prints the same as a kernel configuration fragment, to merge into
a kernel tree's `.config` rather than set each option in menuconfig:

```
sol-pkg kernel @packages.txt --with-deps --lfs --config . --fragment --missing > needs.config
scripts/kconfig/merge_config.sh -m .config needs.config && make olddefconfig
sol-pkg kernel @packages.txt --with-deps --lfs --config . --missing   # what didn't take
```

It has a line for each option to set (with `--missing`, only those the
configuration lacks), and for the menus above it, under comments that say who
needs it:

- one that may be built in or a module keeps what the configuration has, or
  else is a module; built in when something under it has to be, or when the
  configuration has no `CONFIG_MODULES`;
- a list such as `LSM` gets the word added to what the configuration has;
- what is a choice is left to you, as comments at the end: one of several (your
  GPU's driver), what is optional, and, without a configuration (`--no-check`),
  what applies only when the configuration has an option (`kernel:SYMBOL`), and
  the lists.

`make olddefconfig` drops a value whose dependencies aren't met (one that isn't
under the menus the fragment sets), so check again after it. The exit status is
0, whatever is missing.

`sol-pkg --db lfs_tools_db kernel --system` checks the host for what LFS asks
of its kernel (2.2).

## Install records

Each install record keeps the sol-pkg version that built the package, with its
git commit (`sol_pkg`; `sol-pkg info PKG` shows it as "built by"), so a package
can be traced to the tool and package file that built it. `sol-pkg --version`
shows the version in use: `lib/VERSION`, plus the commit in a git checkout
(`, modified` with uncommitted changes); `install.sh` writes the full version
into the installed copy, which has no `.git`.

`sol-pkg owner /usr/bin/zsh` shows which package lists a file, with
`(modified)` after a package that modified it rather than created it.
`sol-pkg files PKG --created` lists only the files the package created,
`--modified` only the ones that were there before it, and `--dirs` the
directories it created. `sol-pkg info PKG` also counts the sonames the package
provides and needs.

`sol-pkg add` records packages you installed some other way, e.g. by following
the book by hand. They get no file list, but they count as installed for
`if:`/`if-not:` tags and dependencies:

```
sol-pkg add wget                         # in install_db: meta and version from there
sol-pkg add flit-core=3.12.0 pip=25.2    # not in install_db: give the version
```

`sol-pkg forget PKG` drops a record (a mistaken or duplicate `add`); the files
are left alone, and `--force` is needed for a package the runner installed.
`sol-pkg unmark PKG` drops a rebuild mark (see [Packages to rebuild](#packages-to-rebuild)).

## Shell completion

Tab completes sol-pkg's commands, their flags, package names (installed ones for
`info`, `files`, `stale`, `forget`, `unmark` and `list`), a package's options after
`--opt` (`NAME` and `NAME=off`, also in a comma list), a loop page's components
after `--only`, and the databases after `--db`. sol-pkg itself works out what to
offer (`sol-pkg __complete`, in `lib/completion.py`); the shell scripts in
`lib/completion/` only ask it.

`install.sh` puts them in place:

- bash: `/etc/bash_completion.d/sol-pkg`. Without the bash-completion package
  (not in the books), bash doesn't read that directory by itself:
  bash-startup-files' `completions` option (on by default) adds the lines to
  `/etc/bashrc` that source it. Open a new shell after installing.
- zsh: `$PREFIX/share/zsh/site-functions/_sol-pkg`, which zsh finds once
  `compinit` runs in `~/.zshrc`.

In a git checkout used as it is, source `lib/completion/sol-pkg.bash` from
`~/.bashrc`, or for zsh put `fpath=(/path/to/sol-pkg/lib/completion $fpath)`
before `compinit`.
