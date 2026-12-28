# Using sol-pkg

How to install packages with sol-pkg and keep them up to date.
[internals.md](internals.md) explains how plans, rebuilds and records work, and
[packages.md](packages.md) how to write a package file.

Installing:

- [Plans: dependencies](#plans-dependencies)
- [Installing a plan](#installing-a-plan)
- [Running an install](#running-an-install)
  - [When a step fails](#when-a-step-fails)
  - [Steps as a script](#steps-as-a-script)
- [Rebuilding some components of a loop page](#rebuilding-some-components-of-a-loop-page)

Choosing what to build:

- [Choices: system.toml](#choices-systemtoml)
- [Options](#options)
- [Kernel options](#kernel-options)
  - [Configuring a new kernel](#configuring-a-new-kernel)

Afterwards:

- [Keeping the system up to date](#keeping-the-system-up-to-date)
  - [New versions](#new-versions)
  - [Packages to rebuild](#packages-to-rebuild)
  - [Files an upgrade leaves behind](#files-an-upgrade-leaves-behind)
- [Install records](#install-records)

Setting it up:

- [Settings](#settings)
  - [Learning the SBU](#learning-the-sbu)
  - [Parallel make](#parallel-make)
- [Where things are](#where-things-are)
- [Shell completion](#shell-completion)

## Plans: dependencies

`sol-pkg deps PKG` lists what installing PKG takes, in build order: each package, why
it is there, and roughly how long it takes to build.

- **Required** dependencies are always pulled in.
- **Recommended** ones are too, unless left out with `--without a,b` or
  `--no-recommended`.
- **Optional** ones only when named with `--with a,b`.
- Of **alternatives** ("GTK-3 or GTK-4"), one is pulled in: the one named with
  `--with`, else one that is installed or in the plan anyway, else the book's first.
- **Installed** packages are skipped, unless they are
  [marked for a rebuild](#packages-to-rebuild).
- Those **not in install_db** are listed: write a package for them, or record them with
  `sol-pkg add NAME=VERSION`.

Notes under the plan name each choice made, installed versions that differ from
install_db's, and [kernel options](#kernel-options) the running kernel lacks.
`--skip-tests` leaves the time for tests out. The full rules, also for the order, are in
[Which dependencies a plan has](internals.md#which-dependencies-a-plan-has).

`@FILE` in place of package names reads them from a file, in every command: any number
to a line, with `#` comments. A relative path is from the current directory. A machine's
whole package list can live in one:

```
sol-pkg deps @packages.txt
sol-pkg install @packages.txt --with-deps
```

## Installing a plan

`sol-pkg install PKG --with-deps`, as root, installs that plan:

1. It shows the plan and asks once (`--yes` doesn't ask).
2. It fetches and checks every package's sources before building anything.
3. It builds one package after the other, and stops at the first failure.
4. It prints a summary: each build with its time and file count, `may-fail` steps that
   failed (with their logs), steps you skipped, and the packages' notes.

After a failure, fix the cause and run it again with `--with-deps --resume`. The
finished packages drop out of the plan, and the failed one continues at the step where
it stopped.

- `--no-recommended`, `--with` and `--without` work as for `deps`.
- `--opt` and `--optional` apply only to PKG. The other options (`--skip-tests`,
  `--step`, `--keep`, `--show-output`, `--no-download`, `--insecure-tls`, `--user`)
  apply to every package.
- Each record says why the package was installed: `requested`, or e.g. `recommended by
  git` (`sol-pkg info` shows it).
- **Downgrades** need `--downgrade`. Without it, the install stops before it starts if
  install_db has an older version than the one installed; the plan shows those as
  `DOWNGRADE`, and `list --outdated` as `(older)`. A rebuild that would be a downgrade
  is left out with a note, and the package stays marked.

## Running an install

```
sol-pkg steps zsh                        # show which steps run, with placeholders filled in
sol-pkg install zsh                      # as root
sol-pkg install zsh --skip-tests --keep  # no tests; keep the source tree
sol-pkg install zsh --resume             # after fixing a failed step
sol-pkg install zsh --step               # ask before every step: run, skip, run the rest, or stop
sol-pkg install zsh --show-output        # the steps' output in the terminal too
sol-pkg download zsh                     # just fetch the sources (no root needed)
sol-pkg status                           # from another terminal: the install running now
```

The runner checks the package file, downloads missing sources, unpacks the source,
runs the steps, and records what was installed
([what it records](internals.md#what-an-install-records)).

**Downloads.** Each URL is tried in turn, and a file is kept only if its checksum
matches. A file already there with a wrong checksum is an error: delete it to download
it again. Until BLFS's make-ca is installed there are no CA certificates, so HTTPS
downloads fail. Then download by hand, or use `--insecure-tls`: it skips the
certificate check, but not the checksum.

**Output.** Each step's output goes to its log. The terminal shows one status line for
the running step: the time so far, the number of lines and the latest one. If the output
has a progress counter (ninja's `[12/345]`, cmake's `[ 45%]`, a test suite's
`12/345`), it also shows the share done and the time left at that pace
(`45%, ~2m 10s left`); the estimate starts over when a new counter does.

**From another terminal,** `sol-pkg status` shows the running install, without root:
the finished packages (the last few, or all with `--all`), the current step with the
same status line, and what is still to come with its
[estimated time](#learning-the-sbu). Afterwards it shows how the last install ended.

**Tests that need a display** (`[graphical]` steps) run only when sol-pkg was started in
a graphical session, and are skipped with a note otherwise. They run as the build user,
who must be able to reach the display, e.g. after
`xhost +SI:localuser:builder`.

### When a step fails

The runner stops, and prints the last 30 lines of the log and its path. Fix the cause,
then continue at that step with `--resume`, which keeps the original options and
`--skip-tests` choice.

- You can edit the step in the package file first. After adding or removing steps, the
  build has to start over.
- With `--step`, stopping saves the position too, and `--resume` starts there (pass
  `--step` again to be asked again). Steps you skip are recorded with the install.
- A build that starts over keeps the logs of the last 3 builds, in
  `<pkg>-<ver>.prev-1` to `.prev-3`. `--resume` adds to the current logs.

### Steps as a script

`sol-pkg steps PKG --script` prints what the runner would run on this machine as a
shell script, to read or to run by hand. `--script-dir DIR` writes one file per package
instead, numbered in build order, and `--with-deps` covers the whole plan:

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

- **Running it:** as a file (`bash glibc.sh`) or pasted into a shell. The first failure
  stops the build and leaves the source tree; the subshell keeps your shell open.
- **User:** run it as the build user, or as root if every step is a root step. In a
  build user's script, root steps go through `as_root` (sudo).
- **Jobs:** `JOBS` is this machine's `build_jobs`; `JOBS=4 bash glibc.sh` sets another
  number.
- **Tags:** steps the runner would skip here are left in as comments. `[may-fail]`,
  `[matches-fail]` and `[session-bus]` work as in the runner.
- **Profile:** a profile other than `/etc/profile` (lfs_tools_db's) is copied in at the
  top. With `lfs_dir` set, the script stops unless `LFS` is.
- **Source directory:** read from the tarball if it is in `/blfs_sources`. Otherwise it
  is a guess, and the script's header says so.
- Loop pages (x7lib, frameworks6, plasma-all) can't be written as scripts.

## Rebuilding some components of a loop page

A [loop page](packages.md#loop-pages) (x7lib, frameworks6, plasma-all) is one package
made of many components. One of them can be built again on its own, e.g. Discover after
installing flatpak, which it only uses if flatpak was there when it was built:

```
sol-pkg steps plasma-all --only discover          # what would run
sol-pkg install plasma-all --only discover        # as root
sol-pkg install plasma-all --only discover,flatpak-kcm
```

- The package has to be installed already, at install_db's version: `--only` doesn't
  upgrade it.
- Only the named components are unpacked and built. The package's own steps before and
  after the loop (plasma-all's symlinks and PAM files) don't run.
- Naming a component that has an option (discover, flatpak-kcm) switches it on.
- The record keeps its date, reason and build time, and gets the new files, the
  components' versions and when they were rebuilt (`sol-pkg info` shows them). Rebuild
  marks don't change.
- `--resume` continues such a run, also without `--only`.

## Choices: system.toml

What this system wants differently from the book goes in one file,
`/etc/sol-pkg/system.toml` (start from
[system.toml.example](../system.toml.example)). The package files stay as the book
has them, and the choices are kept, with their reasons, for the next install:

```toml
[defaults]                  # for every package
with = ["vala"]             # optional dependencies to pull in wherever they are listed
without = ["sphinx"]        # recommended dependencies never to pull in
options = { docs = false }  # package options on or off wherever a package has them
skip_tests = false          # leave out [test] steps

[settings]                  # values the steps use
desktop_user = "me"

[packages.openssh]          # for one package; overrides [defaults]
options = { service = true }
skip_tests = true
reason = "sshd at boot"
```

Before installing, see what there is to decide, and what the file decides:

```
sol-pkg choices PKG   PKG's dependencies with the book's remarks, its options (on or off,
                      and why), its settings, and its [test] and if: steps
sol-pkg choices       what the file sets, checked against the database
```

- **Dependencies:** `with` and `without` add to `--with` and `--without` on the
  command line. The plan names what the file pulled in or left out. A required
  dependency can't be left out.
- **Options:** see [Options](#options). `--opt` on the command line overrides the file
  for the requested package.
- **`[settings]`** holds what the book leaves to you, such as a user name or the time
  zone:
  - `desktop_user`: the user (or a list of them) of the desktop. networkmanager adds
    them to the netdev group, and the dotfiles package sets up their home directory.
  - `hostname`, `domain`, `host_address`, `keymap`, `console_font`, `locale`,
    `timezone`: for system-setup (LFS chapter 9's files).

  `--set NAME=VALUE` overrides one for a run. A package may have a default of its own;
  a setting without any value is an error, which `install --with-deps` checks for
  before it starts.
- **Mistakes in the file:** `sol-pkg validate` reports a `without` naming a required
  dependency as an error, and choices that change nothing as warnings.
- **Another file:** `SOL_PKG_CONFIG=FILE` reads FILE instead, and `--no-config` (deps,
  install) reads none.

The install record keeps what the file decided; `sol-pkg info PKG` shows it.

## Options

Options are the book's choices for a package: steps to run only if you want them
(documentation, long test suites, starting a daemon at boot), and build switches to
add or change. `sol-pkg choices PKG` lists them. `sol-pkg steps PKG` and every install
print each option's value and why.

The first of these that says decides:

1. the command line: `--opt NAME`, `--opt NAME=off`, or `--optional` for all of them;
   only for the requested package;
2. system.toml: `options` in `[packages.PKG]`, then in `[defaults]`;
3. the option's own `default`;
4. what the option `needs`: it is on when all of that is installed and not left out.
   So `without = ["gnome-desktop"]` builds xdg-desktop-portal-gtk with
   `-D wallpaper=disabled`.

`docs`, `tests` and `service` mean the same in every package, so one choice in
`[defaults]` works everywhere ([packages.md](packages.md#options) says what each
covers).

An option switched on pulls what it needs into the plan. If it needs another package
built with one of its options, that one is switched on too (see
[Options that need other packages](internals.md#options-that-need-other-packages)).

## Kernel options

Some packages need options in the kernel: FUSE to mount anything, user namespaces for
bubblewrap's sandboxes, a DRM driver for Mesa, more for their tests. The package files
record them, from the book. `sol-pkg kernel` lists them and checks a kernel
configuration:

```
sol-pkg kernel fuse bubblewrap            what these need, checked against the running kernel
sol-pkg kernel @packages.txt --with-deps  ... for their whole plan (takes deps' options)
sol-pkg kernel --system --lfs             everything installed, and what LFS 10.3 asks for
sol-pkg kernel --all --no-check           everything the database records
sol-pkg kernel ... --missing              only what the configuration doesn't have
sol-pkg kernel ... --config FILE          check FILE: a .config, a kernel tree, a config.gz
sol-pkg kernel ... --fragment             a fragment to merge into a .config (--missing: what it lacks)
```

The options are shown under their menus, as in `make menuconfig` and the books:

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

| shown | meaning |
|---|---|
| `<*>` or `[*]`, `<M>`, `<*/M>` | built in, a module, either |
| `[ ]`, `(text)` | off, a string |
| `< /*/M>` | one of several, or optional |
| `ok`, `MISSING` | the configuration has it, or doesn't |
| `SET` | it is on and should be off |
| `-` | optional, or one of several |

**What is counted** depends on the build. What only the tests need counts when the tests
would run, and what an option needs when the option is on. For installed packages, the
options in their record count, and their tests don't. The rest is listed under "Not
needed here". `--all` shows everything.

**The running kernel's configuration** is `/proc/config.gz` (with `CONFIG_IKCONFIG_PROC`)
or `/boot/config-RELEASE`, where LFS 10.3 installs it. The exit status is 1 if something
that isn't optional is missing.

**Plans and installs** check the running kernel too, for the packages they will build:

```
note: the running kernel lacks NET_SCH_SFQ=y, NET_SCH_TBF=y, NET_SCH_INGRESS=y (networkmanager, tests)
note: the running kernel lacks 1 optional kernel feature (gtk4)
note: `sol-pkg kernel networkmanager gtk4 --opt tests --missing` shows where they are in menuconfig
```

These are only warnings: many options are for tests, or for hardware the machine may not
have. There are none if the kernel's configuration can't be found, or with
`--installed FILE`.

### Configuring a new kernel

Check its `.config` against what the system will need before building it. In the LFS
chroot (10.3), with the packages planned for later:

```
(lfs chroot) # sol-pkg kernel @/etc/sol-pkg/packages.txt --with-deps --lfs --config /sources/linux-<version>
```

Rather than set each option in menuconfig, let `--fragment` write what is missing, and
merge that. In the kernel tree:

```
sol-pkg kernel @/etc/sol-pkg/packages.txt --with-deps --lfs --config . --fragment --missing > needs.config
scripts/kconfig/merge_config.sh -m .config needs.config && make olddefconfig
sol-pkg kernel @/etc/sol-pkg/packages.txt --with-deps --lfs --config . --missing   # what didn't take
```

Check again as above, since `make olddefconfig` drops an option whose dependencies aren't
met. The fragment has a comment on who needs each option, and:

- what may be built in or a module keeps the configuration's value, or else becomes a
  module (built in if something under it has to be, or without `CONFIG_MODULES`);
- a list such as `LSM` gets the word added to what is there;
- what is a choice is left to you, as comments at the end: one of several (your GPU's
  driver) and what is optional. Without a configuration (`--no-check`), so are the lists,
  and what applies only when the configuration has another option.

`sol-pkg --db lfs_tools_db kernel --system` checks the host for what LFS asks of its
kernel (2.2).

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

- It does lfs_db's packages first, since the others are built with them
  ([How sol-pkg upgrade works](internals.md#how-sol-pkg-upgrade-works)).
- If a run fails, the rest don't start. Fix it, then run `sol-pkg upgrade` again, or
  `install --with-deps --resume` for the run that stopped.
- Packages recorded by hand (`sol-pkg add`) are left out, with a note, and so are those
  whose database has an older version than the installed one. Packages no database has
  aren't looked at.

### Packages to rebuild

Some installs leave other packages in need of a rebuild, and mark them:

- the book says to rebuild one package after another: Shadow and systemd after
  Linux-PAM, Mesa after Vulkan-Loader, cairo after HarfBuzz;
- an upgrade takes away what a package was built against: Python modules in the old
  version's directory, or a library whose soname changed ([What an upgrade marks for a
  rebuild](internals.md#what-an-upgrade-marks-for-a-rebuild)).

```
sol-pkg list --needs-rebuild     # the marked packages, and after what
sol-pkg rebuild --dry-run        # the plans to rebuild them (--installed FILE: another system's)
sol-pkg rebuild                  # rebuild them all, lfs_db's first; takes install's options
sol-pkg unmark PKG               # not needed here: clear the mark without rebuilding
```

`install --with-deps` and `upgrade` already rebuild the marked packages their plan needs
(see [Rebuilds in a plan](internals.md#rebuilds-in-a-plan)); with `--rebuilds`, also
every package the run marks. Installing a marked package again clears its mark. `unmark`
is for when this system doesn't use what the rebuild would add; the mark comes back when
the package that set it is installed again.

Two checks find rebuilds that are useful but not marked:

- `sol-pkg list --options-changed`: installed packages that would get other options if
  built today. Usually a dependency an option needs was installed later (libcanberra's
  `gtk3`), or system.toml or the package file changed. `sol-pkg install PKG` rebuilds
  one with today's options.
- `sol-pkg logcheck --rebuilds` (sol-pkg installed with `--with-dev`): what the
  configure steps didn't find when a package was built, and is installed now. It covers
  what a package picks up by itself, without an option, like Discover's flatpak backend.
  See [maintaining.md](maintaining.md#checking-a-machines-build-logs).

### Files an upgrade leaves behind

An upgrade installs over the version before and removes nothing. A file the old version
installed and the new one doesn't stays: `/usr/bin/gawk-5.4.1` after gawk 5.4.2, the old
doc directory, a library whose name changed. The install says how many there are, and
`sol-pkg stale` lists them:

```
sol-pkg stale                # the packages with stale files: how many to remove, how many left alone
sol-pkg stale gawk           # each file, and why the others are left alone
sol-pkg stale gawk --remove  # remove the files to remove, and the package's directories they leave empty
sol-pkg stale --remove       # every package's, after showing how many and asking (--yes: without asking)
```

- **Run `sol-pkg rebuild` first.** All of a package's stale files are left alone while
  packages it marked are still to be rebuilt.
- Files that may still be needed, or are yours, are left alone too: those in `/etc` and
  `/var`, those changed since, and a library another package still needs ([the full
  list](internals.md#which-ones-are-left-alone)).
- Removing some files can make others removable. `stale --remove` then says to run it
  again.
- An install never removes them by itself. Look at the reports for a while before
  trusting them.

## Install records

```
sol-pkg info zsh                         # version, options, why installed, build time, files, ...
sol-pkg owner /usr/bin/zsh               # which package lists a file: "(modified)" if it only changed it
sol-pkg files zsh                        # its files (--created or --modified: only those)
sol-pkg files zsh --dirs                 # the directories it created
```

**Packages you installed some other way,** e.g. by hand from the book, can be recorded.
They have no file list, but count as installed for dependencies and `if:` tags:

```
sol-pkg add wget                         # in install_db: meta and version from there
sol-pkg add flit-core=3.12.0 pip=25.2    # not in install_db: give the version
sol-pkg forget wget                      # drop a mistaken record; the files are left alone
```

`forget` needs `--force` for a package the runner installed.

**The sol-pkg version** that built a package is in its record, with the git commit
(`info` shows it as "built by"). `sol-pkg --version` shows the version in use, with the
commit, and `, modified` in a checkout with uncommitted changes.

## Settings

The machine's settings are in `/etc/sol-pkg/sol-pkg.toml`. Every key is optional:

```toml
# a slower machine, with the logs kept apart from the sources
sbu_minutes = 5
logs_dir = "/var/log/sol-pkg"
parallel_make = true
```

| key | default | meaning |
|---|---|---|
| `sbu_minutes` | 3 | how long one SBU takes on this machine, for the times in plans; or `"auto"` ([below](#learning-the-sbu)) |
| `parallel_make` | off | run a plain `make` in parallel too ([below](#parallel-make)) |
| `sources_dir` | `/blfs_sources` | downloads and build trees |
| `logs_dir` | `.logs` in `sources_dir` | build logs |
| `state_dir` | `/var/lib/sol-pkg` | the install records |
| `build_user` | `builder` | who runs the steps that don't need root |
| `config` | `system.toml` | the file with the [choices](#choices-systemtoml) |
| `profile` | `/etc/profile` | the file every step sources first; a relative path is in the database's directory |
| `file_lists` | on | record which files each package installs |
| `lfs_dir` | | the LFS partition: every step gets it as `LFS`, and the directories above and `profile` may use `{lfs_dir}` |
| `default_db`, `db_dir` | `install_db`, `db/` in the sol-pkg directory | the database used without `--db`, and where the databases are |

`sol-pkg settings` shows each setting in effect and where it comes from: the first
of these that sets it.

1. The environment: `SOL_PKG_DB` (or `--db`), `SOL_PKG_CONFIG`, `SOL_PKG_STATE`.
2. A `[db.NAME]` table in sol-pkg.toml, for that database only:

   ```toml
   [db.lfs_tools_db]
   lfs_dir = "/media/lfs"
   ```

3. The database's own `settings.json`, such as lfs_db's `/sources` and root.
4. The top level of sol-pkg.toml, for every database.
5. The default.

`SOL_PKG_SETTINGS=FILE` reads another sol-pkg.toml. A config file given by name
(`system.toml`, `lfs.toml`) is looked for next to sol-pkg.toml, then in
`/etc/sol-pkg/`, then in the sol-pkg directory (above `lib/`). So on the LFS host,
`SOL_PKG_SETTINGS=$LFS/etc/sol-pkg/sol-pkg.toml` finds the `lfs.toml` beside it, and
in the chroot the same files are `/etc/sol-pkg/`.

### Learning the SBU

A package built on this machine before is expected to take as long as its last build,
scaled if the book's SBU has changed or its tests run this time and didn't then. Any
other takes the book's SBU times `sbu_minutes`.

With `sbu_minutes = "auto"`, sol-pkg works that out from this machine's own builds:
their total time divided by their total SBU in the book (tests included, if they ran).

```toml
sbu_minutes = "auto"
sbu_auto_default = 5.5   # used until the builds counted add up to 10 SBU (default 3)
sbu_auto_min_sbu = 2     # count only builds of 2 SBU or more (default 1)
```

Small builds aren't counted because they are mostly configure and other fixed costs.
Nor are builds with steps skipped at `--step`'s prompt, or with `--only`.

The book times its largest packages with 8 jobs (LLVM, Qt 6, frameworks6, plasma-all).
On a machine with fewer cores those take longer per SBU than the rest, so they get a
value of their own once 10 SBU of them are built, and the general one until then. A
number in `sbu_minutes` is used for every package.

`sol-pkg settings` shows both values and how many builds they come from. During an
install they are worked out again after each package, and `sol-pkg status` shows the new
estimates for the packages still to come.

### Parallel make

Most package files run `make -j{build_jobs}`, but some steps run a plain `make`. A
`MAKEFLAGS` set in your shell doesn't reach them, since each step starts with a fresh
environment. `parallel_make = true` sets `MAKEFLAGS` and `TESTSUITEFLAGS` to
`-j{build_jobs}` for every step, as the book assumes ("Using Multiple Processors").
A package's `max_build_jobs` still caps the jobs, and a step's own `make -j1` wins.

## Where things are

The sources and working files are in `/blfs_sources` (`sources_dir`):

```
/blfs_sources/<tarballs, patches>   downloaded by the runner, or by hand
/blfs_sources/<pkg>-<ver>/          unpacked source tree (removed after install unless --keep)
/blfs_sources/.state/<pkg>-<ver>/   progress, for --resume
/blfs_sources/.logs/<pkg>-<ver>/    one log per step: NN-user.log / NN-root.log (logs_dir)
/blfs_sources/.logs/<pkg>-<ver>.prev-1/  the build before; .prev-2 and .prev-3 before that
```

What is installed is recorded in `/var/lib/sol-pkg` (`state_dir`):

```
installed.json          what is installed
installed.json.lock     held while installed.json is changed
files/<pkg>.list        the files each package installed or changed
files/<pkg>.modified    ... those of them that were there before it
files/<pkg>.dirs        the directories it created
files/<pkg>.sonames     the sonames its libraries provide and its files need
files/<pkg>.stale       files an upgrade left behind
runner.lock             only one install runs at a time, whichever database it is from
run.json                the plan of the install running now, or the last one (sol-pkg status)
```

[What an install records](internals.md#what-an-install-records) has more on each file.

The first `sol-pkg install` or `add` on a new system creates `installed.json`. It
stops instead if the records seem to be lost: there are file lists but no
`installed.json`, or the partition it is on isn't mounted.

To look at another system's records:

- `SOL_PKG_STATE=DIR` makes any command use the records in DIR, e.g. the LFS system's
  from the host: `SOL_PKG_STATE=/mnt/lfs/var/lib/sol-pkg`. Not `stale`, which looks at the
  files themselves: run it on that system or in a chroot there. `stale --remove` refuses
  such records.
- `--installed FILE` (deps, validate, available, and the dry runs of upgrade and
  rebuild) reads only the installed packages from FILE, e.g. an edited copy:
  `sol-pkg deps qt6 --installed /tmp/installed-test.json`.

lfs_tools_db keeps its own records, in `$LFS/sources/.sol-pkg-tools/`, since its
glibc and bash are not chapter 8's. The lock is there too, so it only keeps out
installs that use the same records.

## Shell completion

Tab completes commands, their flags, package names, a package's options after `--opt`,
a loop page's components after `--only`, and databases after `--db`.

`install.sh` puts the scripts for bash and zsh in place:

- bash: `/etc/bash_completion.d/sol-pkg`. Without the bash-completion package
  (not in the books), bash doesn't read that directory by itself:
  bash-startup-files' `completions` option (on by default) adds the lines to
  `/etc/bashrc` that source it. Open a new shell after installing.
- zsh: `$PREFIX/share/zsh/site-functions/_sol-pkg`, which zsh finds once
  `compinit` runs in `~/.zshrc`.

In a git checkout used as it is, source `lib/completion/sol-pkg.bash` from
`~/.bashrc`, or for zsh put `fpath=(/path/to/sol-pkg/lib/completion $fpath)`
before `compinit`.
