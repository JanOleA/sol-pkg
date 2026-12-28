# Plans, rebuilds and records in detail

How sol-pkg decides what a plan builds and in which order, what it records about
an install, and what it does with those records at an upgrade. You don't need
this page to use sol-pkg: [using.md](using.md) has the commands. It is for when a
plan, a rebuild mark or a stale-file report isn't what you expected.

- [Which dependencies a plan has](#which-dependencies-a-plan-has)
- [Options that need other packages](#options-that-need-other-packages)
- [Rebuilds in a plan](#rebuilds-in-a-plan)
  - [Breaking cycles](#breaking-cycles)
- [How sol-pkg upgrade works](#how-sol-pkg-upgrade-works)
- [What an upgrade marks for a rebuild](#what-an-upgrade-marks-for-a-rebuild)
- [What an install records](#what-an-install-records)
  - [Files an installer leaves as they are](#files-an-installer-leaves-as-they-are)
- [Stale files](#stale-files)
  - [Which ones are left alone](#which-ones-are-left-alone)
  - [What removing them does](#what-removing-them-does)
- [Older records](#older-records)

## Which dependencies a plan has

**Which packages:**

- **Required** dependencies always, **recommended** ones unless `--no-recommended` is
  given or they are left out, and **optional** ones only when named with `--with` or
  `with` in system.toml.
- **Alternatives** (`one_of`, "GTK-3 or GTK-4"). Of a required or recommended group, one
  is pulled in, the first of these that there is:
  1. the one named with `--with`, or `with` in system.toml;
  2. one picked for another of the package's groups. Scenefx needs "GBM (libgbm or
     Mesa)" and "OpenGL (libglvnd or Mesa)": Mesa once, for both;
  3. one that is installed, in the plan already, or needed anyway by another package in
     the plan: nasm for libjpeg's "NASM or yasm", since dav1d needs nasm;
  4. the first the book lists that is packaged and not left out.
- **Installed packages** are skipped, and their build dependencies aren't looked into.
  Their runtime dependencies are: a missing one is installed, such as cups-filters when
  an earlier run stopped right after cups.
- **Packages another one builds too** (`meta.provides`) count as installed when that one
  is installed, or earlier in the plan: plasma-all builds plasma-activities, which
  kio-extras requires.

**In which order:**

- **Build dependencies** come before the package that needs them.
- **Runtime dependencies** (also listed under `runtime`) come after it, which also
  resolves the usual runtime cycles. A package with `meta.rebuilds` is an exception: the
  rebuild right after it uses it at once, so its runtime dependencies come first
  (glycin's bubblewrap, for the gdk-pixbuf rebuild). That doesn't apply to one that is
  the package it rebuilds, or that would make a cycle.
- **Optional dependencies that are in the plan anyway**, for another package, come before
  the package that can use them, so it needs no rebuild later. The same goes for
  recommended ones with `--no-recommended`. The plan says so: "required by
  xorg-evdev-driver; before xdotool, which can use it". Not moved are those left out with
  `--without`, those where it would make a cycle, and documentation tools (doxygen,
  gi-docgen, ...), which the docs options decide.
- **Cycles** through build dependencies are broken where `meta.rebuilds` allows it (see
  [Breaking cycles](#breaking-cycles)). Others are reported instead of a plan.

## Options that need other packages

An option that is switched on pulls in what it needs; one switched off leaves that out.
([using.md](using.md#options) has how an option is switched on.)

A need can also be a package built with one of its options. Plasma-all's `discover` needs
`"appstream:qt"`: appstream, with its option `qt` on. When `discover` is switched on, a
plan makes sure of that:

- it builds appstream with `--opt qt`, after what `qt` needs (qt6), and says so:
  "note: appstream is built with its option qt on: plasma-all's discover needs it";
- if appstream is installed and its record says `qt` was off, it is rebuilt first.

A package's `meta.dependency_options` works the same way for a dependency.
Notification-daemon lists `{"libcanberra": ["gtk3"]}`, so its plan builds libcanberra with
`gtk3` on (and GTK-3 first, even with `--no-recommended`), or rebuilds it.

An option that is on without what it needs says what is missing: "on (system.toml
[packages.plasma-all]; but appstream built without qt)".

## Rebuilds in a plan

A package is marked for a rebuild by the package that triggers it: one that lists it in
`meta.rebuilds` ([packages.md](packages.md#rebuilds)), or an upgrade that leaves it
without what it was built against ([below](#what-an-upgrade-marks-for-a-rebuild)).
`sol-pkg deps` shows the rebuilds and marks a plan expects.

**Marked during the run.** The plan rebuilds a marked package right after the one that
marked it, so the rebuilt version is there for what comes next. That is, if it is part of
the plan, or an installed package the plan depends on.

- It waits for packages it is built with that are still to come: after Python 3.15, wheel
  is rebuilt once flit_core and packaging are upgraded.
- Packages outside the plan are only marked. They are rebuilt too with `--rebuilds`, or if
  the triggering package lists them in `meta.rebuilds_always` (Linux-PAM's shadow and
  systemd, which only use PAM once rebuilt).

**Marked before the run.** The plan also rebuilds the packages it needs that an earlier
run only marked, or failed to rebuild, before the first package that uses them:
gdk-pixbuf, marked by glycin, loads no images until it is rebuilt. `sol-pkg deps` shows
them as `rebuilt, marked since ... was installed`.

A marked package that a planned one can use without pulling it in (an optional
dependency) is rebuilt first too, since the build finds it installed: markdown and Mako
before glib2, whose `g-ir-doc-tool` is only built when they load. Not rebuilt are:

- one left out (`--without`, system.toml's `without`, an option switched off);
- one only needed at runtime, and documentation tools;
- one that would close a cycle (gjs, which needs glib2, after glib2).

**In other databases.** A plan only rebuilds packages of its own database. It names the
marked ones of another in a note, with the command that rebuilds them. After Python,
rebuild lfs_db's before install_db's, which are built with its meson and setuptools;
`sol-pkg rebuild` does.

**`sol-pkg rebuild`** runs one `sol-pkg --db DB install --with-deps PKG...` for each
database with marked packages, lfs_db's first. It reads the marks again before each, and
stops when one fails. A package is rebuilt from the database its record names, and a loop
page is rebuilt whole.

### Breaking cycles

`meta.rebuilds` also breaks cycles. Cairo recommends harfbuzz and harfbuzz recommends
cairo, but harfbuzz rebuilds cairo. So the plan is cairo (built without harfbuzz),
harfbuzz, cairo again.

The second package normally comes right after the first. It waits only if it needs the
package that pulled the first one in: librsvg recommends gdk-pixbuf, and glycin, which
completes gdk-pixbuf, recommends librsvg. The order is then gdk-pixbuf (without glycin),
librsvg, glycin, gdk-pixbuf again. What is built in between gets a gdk-pixbuf that loads
no images, so the wait is no longer than it has to be.

If the run stops in between, the install record says what the package was built without
(`sol-pkg info gdk-pixbuf`). The next plan that uses it finishes the job: it installs
glycin and rebuilds gdk-pixbuf. That isn't done when glycin is left out (`--without`,
`--no-recommended`), or was left out of the plan that built gdk-pixbuf.

## How sol-pkg upgrade works

`sol-pkg upgrade` goes database by database, lfs_db's first, since install_db's packages
are built with its tools. Each database's outdated and marked packages go to one
`sol-pkg --db DB install --with-deps --upgrade PKG...`.

- `--upgrade` builds the requested packages that have a newer version. (Without it, an
  installed package isn't built again unless it is marked.)
- They are built in dependency order, also through installed packages in between. So
  lfs_db's come in the book's order: zlib before openssl, though gzip, between them, is up
  to date.
- What an upgrade marks is rebuilt right after it if the plan has it: Tcl 9 drops
  `libtcl8.6.so`, so expect, which needs it, comes next.
- Packages a run marked that its plan didn't have get a run of their own, before the next
  database's. Lfs_db's marks in install_db (Python's modules) come with install_db's.

## What an upgrade marks for a rebuild

An upgrade marks the packages it leaves without what they were built against. It finds
them in the install records (file lists, directories and sonames). There are four kinds:

1. **Files in a directory only the old version used.** Python 3.15 installs nothing into
   `/usr/lib/python3.14`, so python3 no longer finds the modules other packages have
   there: meson, kmod's bindings, pygobject3 and the rest are marked.
2. **Extension modules built for the old version**, wherever they are. Glib2 has a
   `_giscanner.cpython-314-x86_64-linux-gnu.so` in `/usr/lib/gobject-introspection`, so
   `g-ir-scanner` fails after Python 3.15 until glib2 is rebuilt. A module for the stable
   ABI (`.abi3.so`) loads in any Python 3 and doesn't count.
3. **Programs and libraries that need a lost soname:** one the old version provided, and
   neither the new version nor another package provides in the same directory
   (`libfoo.so.1` after an upgrade to `libfoo.so.2`), as the book's Upgrade Issues ask. A
   copy kitty keeps for itself in `/opt/kitty` doesn't help gdb. The old library stays on
   disk until they are rebuilt (see [Stale files](#stale-files)).
4. **Programs run by an interpreter named after the old version**, which the new one
   doesn't install: `#!/usr/bin/python3.14` in Plasma's firewall helper. The install names
   the file. If it is one component of a loop page, rebuilding that is enough: `sol-pkg
   install plasma-all --only plasma-firewall`, then `sol-pkg unmark plasma-all`.

Nothing is marked after a build that skipped steps (`--step`), or in which a step other
than a test failed.

**Which directories count** for the first kind. All of these have to be true:

- It is below a `lib` directory, or named after the version. Shared data such as
  `/usr/share/icons` doesn't count.
- The version just before created it, not a still earlier one. So building Python 3.15
  again marks nothing.
- That version left files of its own there, which haven't changed since. This rules out
  directories it creates empty for other packages (glib2's `/usr/lib/gio/modules`), and
  those whose files other packages rewrite (the MIME database in `/opt/kf6/share/mime`).
- The package was built with the same options as before (turning `docs` off can leave
  `/usr/share/gtk-doc`), and from the same database.

A package that only modified a file in such a directory (compiled a module) isn't marked.

## What an install records

After the last step, the runner writes these in `/var/lib/sol-pkg/` (`state_dir`).

**`files/<pkg>.list`**: every file or symlink whose ctime changed while the build's steps
ran, also those the package only modified (e.g. `/etc/shells`).

- **Scanned:** the filesystems of `/`, `/usr`, `/usr/local`, `/opt`, `/etc`, `/var`,
  `/srv`, `/boot`, `/boot/efi` and `/efi`. A data disk or network share mounted elsewhere
  isn't.
- **Skipped:** `/proc`, `/sys`, `/dev`, `/run`, `/tmp`, `/var/tmp`, `/var/log`,
  `/var/cache`, `/home`, `/root`, `/mnt`, `/media`, `/blfs_sources`, `/var/lib/sol-pkg`
  and the sol-pkg directory; `/var/lib/systemd/coredump` and `/var/lib/flatpak`, which
  other programs may write to during a build; and a few shared files such as
  `/etc/ld.so.cache` and the info `dir`.
- **After `--resume`:** the time the build waited doesn't count, so a dependency you
  installed to fix the failure stays out of the list.
- **On a reinstall:** files of the previous list that are still on disk stay in it, unless
  a package installed since lists them as created.

**`files/<pkg>.modified`**: the files in the list that were there before the build, from a
snapshot the runner takes before the first step. A file that an earlier install of the
same package created still counts as created.

**`files/<pkg>.dirs`**: the directories the package created.

**`files/<pkg>.sonames`**: the sonames the package's libraries provide, and those its
programs and libraries need from other packages, read from the ELF files. A library
without a soname (Tcl's `libtcl8.6.so`) provides its file name, which is what programs
linking it look for. Only files the package created provide: expect's build touches
`libtcl8.6.so`, but doesn't provide it.

**`files/<pkg>.stale`**: the files the install before left behind (see
[Stale files](#stale-files)).

**`installed.json`** gets the package's record: its `meta`, the date, the options and
flags, the steps that were skipped, the `may-fail` steps that failed, the build time
(including failed attempts), the sol-pkg version, and the database it came from (`db`).

### Files an installer leaves as they are

Some installers don't touch a file that hasn't changed, so its ctime doesn't show that the
build installed it. Such files are found in other ways:

- **CMake** prints `-- Up-to-date: PATH`, which is read from the build's logs.
- **pip** leaves a whole distribution when that version is installed already
  (`Requirement already satisfied: pip in /usr/lib/python3.15/site-packages (26.3)`).
  That is read from the logs too, and the files from the distribution's `RECORD`.
- **Perl** and its modules list every file they placed in a `.packlist`. It keeps the
  entries it had, so a file only an earlier version placed counts as installed again, not
  as stale. Most of chapter 7's perl files stay in place in chapter 8, and are in its
  perl's list as modified.
- **Others** leave no trace. There, a file counts as installed when:
  - the build tree has one of that name with the same contents (openssl's headers);
  - it is a link to a file the build installed (openssl's and vim's manual page aliases);
  - the log shows the install testing for it (`! -f
    /usr/share/icons/hicolor/48x48/apps/gvim.png`, vim's icons).

  The first two don't apply in a directory named after a version that the build installed
  nothing in (`python3.14`).

## Stale files

The files of the previous list that an upgrade didn't install again stay in the package's
list. Those the old version created, not only modified, also go in the report,
`files/<pkg>.stale`, in two groups: those to remove, and those left alone, with why.

- A file stays in the report until a build installs it again or it is removed, also over
  several upgrades. It is always compared with the install it is from.
- A reinstall writes a new report. Building a component (`--only`) doesn't change it.
- Files left alone because of skipped or failed steps are looked at again after a build
  that ran every step.

### Which ones are left alone

**All of them:**

- when the build may just not have run the steps that install them: it had other options
  than the version before (glibc's `running-system` leaves out the timezone data), steps
  were skipped with `--step`, or a step other than a test failed;
- when the version before was another database's build. Install_db's systemd, over
  lfs_db's, leaves the man pages LFS installed on purpose. They stay in its list as
  modified, so its later upgrades leave them too;
- while packages this one marked for a rebuild are still marked. After Python 3.15, meson
  runs with `/usr/bin/python3.14` until it is rebuilt. Once `sol-pkg list
  --needs-rebuild` shows none, they move to the files to remove.

**Otherwise, these:**

- **files in `/etc` and `/var`:** state made once, which a new version doesn't write again
  (flatpak's remotes, colord's databases, the mailboxes `useradd` makes);
- **files changed after the old version was installed**, by another package or by hand.
  Being stripped (LFS 8.83) doesn't count as a change. Sol-pkg recognizes it by programs
  and libraries of ten or more packages changing within a minute of each other, after
  those packages were installed, and keeps the times in `stripped.json`;
- **a library another installed package still needs**, if the new version doesn't provide
  its soname. The book's [Upgrade
  Issues](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter08/pkgmgt.html)
  say to keep an old library until everything linked to it has been rebuilt. Once no
  package needs it (by their `.sonames`), it can be removed;
- **files of the same version**, when that is built again: its installer has more likely
  left them as they were than dropped them. Not those the rebuild replaced, which can go:
  - files for an older interpreter, when the package has files for the installed one too:
    six's in `/usr/lib/python3.14` beside those in `python3.15`, or `core.cpython-314.pyc`
    beside `core.cpython-315.pyc`;
  - programs and libraries that need a library only another package's old version had:
    newt's `whiptcl.so`, which needs Tcl 8.6's;
- **files this package only modified that another package's list has too** ("also in
  make's list"), in lfs_db;
- **links** to a file that is left alone, or that the new version installed.

In lfs_db, chapters 6 and 7's temporary tools installed some files first, so a package's
own files can be in its `.modified` (Python's `/usr/lib/python3.14`). They count as
created by it, unless another package's list has them as created.

### What removing them does

`sol-pkg stale PKG --remove`:

1. checks each file again, and leaves alone one that changed since;
2. removes the files, and directories that are empty afterwards: those the package
   created, and those named after the old version and what is in them
   (`/usr/lib/python3.14`, which chapter 7's temporary Python created). The last package
   with modules in an older Python's directory removes that too. A directory with a file no
   list has stays;
3. takes them out of the package's list, directories and sonames, and runs `ldconfig` if a
   library went.

`sol-pkg stale --remove`, without packages, removes the files that the list it shows
counts, and no others. That can make more removable: once newt's module for Python 3.14 is
gone, nothing needs `libpython3.14.so` any more. It says so at the end; run it again.

`--remove` refuses another system's records (`SOL_PKG_STATE=/mnt/lfs/var/lib/sol-pkg`, or
any other place `SOL_PKG_STATE` names): the paths would be this system's files. Listing
them gives a warning, since it looks the files up on this system too. To keep a system's own
records in another place, set `state_dir` in its sol-pkg.toml.

## Older records

Records keep what the sol-pkg that wrote them knew. What is different for older ones:

| The record | What it means |
|---|---|
| is in `/var/lib/lfs-installer/` | It is from before sol-pkg had its own name. If that directory is there and `/var/lib/sol-pkg` isn't, every command stops and says to move it, with no install running: `mv /var/lib/lfs-installer /var/lib/sol-pkg`. Nothing in it depends on where it is. `LFS_INSTALLER_STATE`, the old name of `SOL_PKG_STATE`, still works |
| has no SBU figure (before 0.5.1) | `sbu_minutes = "auto"` counts it when the package file's is certain to apply: the installed version, and tests skipped or none to run |
| doesn't say whether the book timed it with 8 jobs (before 0.6.0) | The package file's `sbu_jobs` counts |
| has no options | It counts as built with an option another package needs. `list --options-changed` leaves it out. The same goes for `sol-pkg add` |
| doesn't name its database | `sol-pkg rebuild` takes the database that has the package. If two have it (dbus, shadow and systemd are in lfs_db and install_db), it takes the one with the record's version, else it leaves the package out with a note |
| has no `.modified` | Its list doesn't tell created files from modified ones. A reinstall adds it |
| has no `.dirs` (`sol-pkg info` shows no "directories" line) | A reinstall doesn't add it: the first install may have created some of the directories there now. For what an upgrade marks, the directories of its files named after its version count instead: `python3.14` for 3.14.7 (the whole version: jinja2 3.1.6's `3.1` isn't in `python3.14`) |
| has no `.sonames`, or an older sol-pkg's | It is worked out from the list when it is needed |
| is of a build that was resumed, before resumes were handled | Its list can hold other packages' files. A reinstall drops those, and says so |
| is from before 0.6.0 | Its list can have a file that the package built just before it changed in its last second, such as make's `/usr/bin/make` in patch's list. It can also have files in `/var/lib/systemd/coredump` and `/var/lib/flatpak`; the package's next install drops those |
