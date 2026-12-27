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

- **By kind.** Required dependencies are always pulled in. Recommended ones are,
  unless `--no-recommended` is given, and optional ones only when named with
  `--with a,b` or `with` in system.toml.
- **Alternatives** (`one_of`, "GTK-3 or GTK-4"). Of a required or recommended
  group, one is pulled in, the first of these that there is:
  1. the one named with `--with`, or `with` in system.toml;
  2. one picked for another of the package's groups. Scenefx needs "GBM (libgbm or
     Mesa)" and "OpenGL (libglvnd or Mesa)": Mesa once, for both;
  3. one that is installed or already in the plan, or that another package in the
     plan needs anyway: nasm for libjpeg's "NASM or yasm", since dav1d needs nasm.
     The plan is worked out again if the first pass picked otherwise;
  4. the first the book lists that is packaged and not left out (`--without`,
     `without`).

  The plan has a note for each such choice. `sol-pkg available` counts a required
  group as met when any one of it is installed.
- **Installed packages** are skipped, and their build dependencies aren't looked
  into. Their runtime dependencies are: a missing one is installed, such as
  cups-filters when an earlier run stopped right after cups. A version that
  differs from install_db is reported.
- **Packages another one builds too** (`meta.provides`) count as installed when
  that one is installed, or placed earlier in the plan: plasma-all builds
  plasma-activities and plasma-activities-stats, which kio-extras requires.
  `sol-pkg available` counts them too.
- **Optional dependencies that are in the plan anyway**, for another package, are
  placed before the package that can use them, so it is built with them and needs
  no rebuild later. The same goes for recommended ones with `--no-recommended`.
  Xorg-server comes before xdotool, whose tests need its Xvfb, and the plan says
  so: "required by xorg-evdev-driver; before xdotool, which can use it". This
  leaves out:
  - documentation tools (doxygen, gi-docgen, ...): the docs options decide those;
  - dependencies left out with `--without`;
  - those where it would be a cycle: they stay after.
- **Runtime dependencies** (also listed under `runtime`) are placed after the
  package that needs them, which also resolves the usual runtime cycles. A package
  with `meta.rebuilds` is different: the rebuild right after it uses it at once,
  so its runtime dependencies come first (glycin's bubblewrap, for the gdk-pixbuf
  rebuild), unless one is the package it rebuilds or that would be a cycle.
- **Cycles** through build dependencies are broken where `meta.rebuilds` allows it
  (see [Breaking cycles](#breaking-cycles)). Others are reported instead of a plan.
- **Dependencies that are not in install_db** are listed: write a package for
  them, or record them with `sol-pkg add NAME=VERSION`.

## Options that need other packages

How an option is switched on is in [using.md](using.md#options). In a plan:

- An option switched on (command line or system.toml) pulls in what it needs
  ("recommended (option wallpaper) by xdg-desktop-portal-gtk"); one switched off
  leaves that out.
- A need can also be a package built with one of its options. Plasma-all's
  `discover` needs `"appstream:qt"`, which is met when appstream's install record
  says it was built with `qt` on.
- An option with such a need, switched on, also switches the needed option on for
  that package. The plan says so: "note: appstream is built with its option qt on:
  plasma-all's discover needs it". What that option needs (qt6) is built before it,
  its build gets `--opt qt`, and an installed copy whose record says it was built
  without the option is rebuilt first.
- An option that is on anyway, without what it needs, says what is missing: "on
  (system.toml [packages.plasma-all]; but appstream built without qt)".
- A package's `meta.dependency_options` works the same way. Notification-daemon
  lists `{"libcanberra": ["gtk3"]}`, so a plan that pulls libcanberra in for it
  builds libcanberra with `gtk3` on (GTK-3 first, even with `--no-recommended`),
  and rebuilds an installed libcanberra whose record says `gtk3` was off.
  `sol-pkg choices notification-daemon` shows it next to the dependency.

## Rebuilds in a plan

A package is marked for a rebuild by the package that triggers it: one that lists
it in `meta.rebuilds` ([packages.md](packages.md#rebuilds)), or an upgrade that
leaves it without what it was built against
([below](#what-an-upgrade-marks-for-a-rebuild)). `sol-pkg deps` shows the rebuilds
and marks a plan expects.

**Marked during the run.** `--with-deps` rebuilds a marked package right after the
package that marked it, if it is part of the plan or one of the installed packages
the plan depends on, so the rebuilt version is there for what comes next.

- One that is built with packages still to come in the plan waits for those: after
  Python 3.15, wheel is rebuilt once flit_core and packaging are upgraded.
- Other packages are only marked, unless `--rebuilds` is given or the triggering
  package's `meta.rebuilds_always` lists them. Linux-pam's shadow and systemd,
  which only use PAM once rebuilt, are rebuilt whenever they are installed.

**Marked already.** A plan also rebuilds the installed packages it needs that an
earlier run only marked, or whose rebuild failed, before the first package that
uses them: gdk-pixbuf, marked by glycin, loads no images until it is rebuilt.
`sol-pkg deps` shows them as `rebuilt, marked since ... was installed`.

The same goes for a marked one that a planned package can use without pulling it in
(an optional dependency, or a recommended one with `--no-recommended`), since its
build finds it installed. After Python, markdown and Mako come before glib2, whose
gobject-introspection only builds `g-ir-doc-tool` when they load. Left as they are:

- one left out (`--without`, system.toml's `without`, an option switched off);
- one only needed at runtime, and documentation tools;
- one that would close a cycle (gjs, which needs glib2, after glib2).

**Other databases.** A plan only rebuilds packages of its own database. It names the
marked packages of another one in a note, with the command that rebuilds them
(`sol-pkg --db lfs_db install --with-deps flit_core meson ...`). After Python,
rebuild the marked lfs_db packages before the install_db ones, since those are built
with meson, setuptools and the rest; `sol-pkg rebuild` goes in that order.

**`sol-pkg rebuild`** runs one `sol-pkg --db DB install --with-deps PKG...` for each
database with marked packages, lfs_db's first. It reads the marks again before each
database, and stops when one fails. A package is rebuilt from the database its
record names. A loop page is rebuilt whole.

### Breaking cycles

`meta.rebuilds` also breaks cycles. Cairo recommends harfbuzz and harfbuzz
recommends cairo, but harfbuzz rebuilds cairo, so the plan is cairo (built without
harfbuzz), harfbuzz, cairo again.

The package built after comes right after, unless it needs the package that pulled
the first one in. Librsvg recommends gdk-pixbuf, built without glycin, and glycin
recommends librsvg, so glycin (and the gdk-pixbuf rebuild) wait until librsvg is
built. They wait only for that package (or one further up that glycin also needs),
not for the rest of the plan: what is built in between gets gdk-pixbuf without
glycin, which loads no images (appstream-glib's tests fail with it).

If the run stops before glycin comes, gdk-pixbuf's install record says what it was
built without (`sol-pkg info gdk-pixbuf`). The next plan that uses it installs
glycin and rebuilds it, as the first would have. That isn't done with glycin left
out (`--without`, `--no-recommended`), or after a build whose plan left it out.

## How sol-pkg upgrade works

`sol-pkg upgrade` goes database by database, lfs_db's first, since install_db's
packages are built with its tools. Each database's outdated and marked packages go
to one `sol-pkg --db DB install --with-deps --upgrade PKG...`.

- Without `--upgrade`, a requested package that is installed isn't built again
  unless it is marked. With it, the ones with a newer version are built, in
  dependency order. The plan goes through the installed packages they require, so
  lfs_db's come in the book's order (each requires the one before it): zlib before
  openssl, though gzip, between them, is up to date.
- What an upgrade marks is rebuilt right after it when the plan has it: Tcl 9 drops
  `libtcl8.6.so`, and expect, which needs it, is rebuilt next.
- The records are read again before each run. Packages a run marked that its plan
  didn't have get a run of their own before the next database's, and lfs_db's marks
  in install_db (Python's modules) come with install_db's.

## What an upgrade marks for a rebuild

After an upgrade, the packages it leaves without what they were built against are
marked, from the install records (file lists, directories and sonames). They are of
four kinds.

**Files in a directory only the old version used:** one the version before created
and the new one installs nothing into. Python 3.15 installs nothing into
`/usr/lib/python3.14`, so python3 no longer finds the modules other packages have
there, and every one of them (meson, kmod's bindings, pygobject3, ...) is marked. A
package that only modified a file there (compiled a module) isn't. To count, the
directory has to be:

- below a `lib` directory, or named after the version: not shared data such as
  `/usr/share/icons`, where vim leaves its icons alone when they are there;
- from the version just before, not a still earlier one, so building Python 3.15
  again marks nothing;
- one where the version before left files of its own that haven't changed since. Not
  one it creates empty (glib2's `/usr/lib/gio/modules`, for the other packages'
  modules), nor one whose files other packages rewrote (the MIME database in
  `/opt/kf6/share/mime`).

This kind is left out when the package was built with other options than the version
before, since turning `docs` off can leave a shared directory such as
`/usr/share/gtk-doc`, and when the version before was another database's build.

**Extension modules built for an ABI tag** a new Python no longer has, wherever they
are. Glib2's gobject-introspection has
`/usr/lib/gobject-introspection/giscanner/_giscanner.cpython-314-x86_64-linux-gnu.so`,
so after Python 3.15 `g-ir-scanner` fails until glib2 is rebuilt. A module built for
the stable ABI (`.abi3.so`) loads in any Python 3 and doesn't count.

**Programs and libraries that need a lost soname:** one the version before provided,
and neither the new version nor another package provides in the same directory
(`libfoo.so.1` after an upgrade to `libfoo.so.2`), as the book's Upgrade Issues ask.
A copy kitty keeps for itself in `/opt/kitty` doesn't help gdb. The old library stays
on disk until they are rebuilt (see [Stale files](#stale-files)).

**Programs run by an interpreter named after the old version** that the new one
doesn't install: `#!/usr/bin/python3.14` in Plasma's firewall helper. The install
names the file. When it is one component of a loop page, rebuilding that is enough:
`sol-pkg install plasma-all --only plasma-firewall`, then `sol-pkg unmark
plasma-all`.

Nothing is marked after a build that skipped steps (`--step`), or in which a step
other than a test failed.

## What an install records

After the last step, the runner writes these files in `/var/lib/sol-pkg/`
(`state_dir`):

**`files/<pkg>.list`**: every file or symlink whose ctime changed while the build's
steps ran.

- For a resumed build, the time it waited doesn't count, so a dependency you
  installed to fix the failure stays out of the list.
- The scan stays on the filesystems of `/`, `/usr`, `/usr/local`, `/opt`, `/etc`,
  `/var`, `/srv`, `/boot`, `/boot/efi` and `/efi`, so a data disk or network share
  mounted elsewhere isn't scanned.
- It skips `/proc`, `/sys`, `/dev`, `/run`, `/tmp`, `/var/tmp`, `/var/log`,
  `/var/cache`, `/home`, `/root`, `/mnt`, `/media`, `/blfs_sources`,
  `/var/lib/sol-pkg` and the sol-pkg directory; `/var/lib/systemd/coredump` (a
  program that crashed while a package was built) and `/var/lib/flatpak` (an
  application installed meanwhile); and a few shared files such as
  `/etc/ld.so.cache` and the info `dir`.
- Files the package only modified (e.g. `/etc/shells`) are listed too.
- On a reinstall, files from the previous list that are still on disk stay in it,
  unless a package installed since lists them as its own (created, not modified).

**`files/<pkg>.modified`**: the files in the list that were there before the build.
The runner takes a snapshot of the files that exist before the first step, which
takes a few seconds. A file that a previous install of the same package created still
counts as created.

**`files/<pkg>.dirs`**: the directories the package created, which the list leaves
out. The snapshot has the directories too.

**`files/<pkg>.sonames`**: the shared libraries in the list with the soname each
provides, and the sonames its programs and libraries need from other packages, read
from the ELF files. A library without a soname (Tcl's `libtcl8.6.so`) provides its
file name, which is what the programs linking it look for. Only the files the package
created provide: not one it only modified that another package created (expect's build
touches `libtcl8.6.so`).

**`files/<pkg>.stale`**: after an upgrade or reinstall, the files the install before
left behind (see [Stale files](#stale-files)).

**`installed.json`** gets the package's record: its `meta` plus the date, the
options and flags, the steps that were skipped, the `may-fail` steps that failed, the
build time (time spent in steps, including failed attempts), the sol-pkg version, the
database it came from (`db`) and the file list.

### Files an installer leaves as they are

Some installers don't touch a file that hasn't changed, so its ctime doesn't show
that the build installed it. These count as installed again too:

- **CMake** prints `-- Up-to-date: PATH` for such a file, which is read from the
  build's logs.
- **pip** does it with a whole distribution when that version is installed already
  (`Requirement already satisfied: pip in /usr/lib/python3.15/site-packages (26.3)`
  from Python's ensurepip, or a module's `pip3 install` on a reinstall). That is read
  from the logs as well, and the files are those its dist-info's `RECORD` lists.
- **Perl's install** (and a Perl module's `make install`) says nothing, but lists
  every file it placed in the `.packlist` it writes, so the files there are recorded.
  Chapter 8's perl keeps most of chapter 7's files, the same version, and they are in
  its list as modified. A `.packlist` keeps the entries it had, so a file an earlier
  version placed and this one didn't counts as installed again, not as stale.
- **Others** say nothing and leave no list. There a file counts when:
  - the build tree has one of that name with the same contents (openssl doesn't copy a
    header that hasn't changed);
  - it is a link to a file the build installed (openssl's and vim's manual page
    aliases);
  - the log shows the install testing for it (`! -f
    /usr/share/icons/hicolor/48x48/apps/gvim.png`, vim's icons).

  The first two don't count in a directory named after a version that the build
  installed nothing in (`python3.14`).

## Stale files

An upgrade installs over the version before and removes nothing. The files of the
previous list that it didn't install again stay in the package's list, and the
install says how many there are. Those the old version created (not ones it only
modified) are in the report, `files/<pkg>.stale`, in two groups: those to remove, and
those left alone, with why.

A file stays in the report until a build installs it again or it is removed. It is
compared with the install it is from, not only with the one before: after glibc is
upgraded with `running-system` on, the timezone data is left alone by the upgrades
after that too. A build that ran every step ends what skipped or failed steps held.
A reinstall writes a new report; a component's build (`--only`) leaves it as it is.

### Which ones are left alone

All of them:

- when the build may just not have run the steps that install them: other options than
  the version before had (glibc's `running-system` leaves out the timezone data),
  steps skipped with `--step`, or a step that failed that isn't a test;
- when the version before was another database's build of the package. Install_db's
  systemd over lfs_db's builds with its `man` option off, and leaves the man pages LFS
  installed from its tarball on purpose. They stay in its list as modified, not
  created, so its later upgrades leave them too.

Otherwise, these:

- those the same version installed, when it is built again: its installer has more
  likely left them as they were than dropped them;
- files in `/etc`, and in `/var`: state made once, which a new version doesn't write
  again (flatpak's remotes, colord's databases, the mailboxes `useradd` makes);
- files changed after the old version was installed, by another package or by hand.
  Being stripped (LFS 8.83) doesn't count: programs and libraries of ten or more
  packages, changed after those were installed and within a minute of each other, that
  no other package lists. The times found are kept in `stripped.json` in the state
  directory;
- a library whose soname another installed package needs and the new version doesn't
  provide (`libfoo.so.1` after an upgrade to `libfoo.so.2`), and links to it. The
  book's [Upgrade
  Issues](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter08/pkgmgt.html)
  say to keep an old library until everything linked to it has been rebuilt. Once none
  of the packages that needed it does (by their `.sonames`), it moves to the files to
  remove;
- the rest, while packages marked for a rebuild after this one are still marked. After
  Python 3.15, meson's script still runs with `/usr/bin/python3.14` and the modules in
  `/usr/lib/python3.14` until meson is rebuilt. Once `sol-pkg list --needs-rebuild` no
  longer shows any (rebuilt with `sol-pkg rebuild`, or `sol-pkg unmark`ed), they move
  to the files to remove.

In lfs_db, a package's files that the temporary tools of chapters 6 and 7 installed
first are in its `.modified` (Python's `/usr/lib/python3.14`, gawk's
`/usr/bin/gawk-5.4.1`), since they were there before its first build. There they count
as the package's own, unless another package's list has them as created. One that
another package's list has too is left alone ("also in make's list").

### What removing them does

`sol-pkg stale PKG --remove` checks each file again first (one changed since is left
alone). Then it takes the removed files out of the package's list, its directories and
sonames, and runs `ldconfig` if a library went.

It also removes directories that are empty afterwards: those the package created, and
those named after the version before and what is in them. That covers
`/usr/lib/python3.14`, which lfs_db's Python doesn't record as its own (chapter 7's
temporary Python created it). A file no list has keeps its directory, e.g. one from a
build that recorded no files (in the chroot).

`sol-pkg stale --remove` without packages removes only the files that the list it
shows counts, checking each package's again when it comes to it. Removing one
package's files can make another's removable: once newt's module for Python 3.14 is
gone, nothing needs `libpython3.14.so` any more. It says so at the end, and running it
again removes those.

## Older records

Records keep what the sol-pkg that wrote them knew. What is different for older ones:

| The record | What it means |
|---|---|
| is in `/var/lib/lfs-installer/` | It is from before sol-pkg had its own name. If that directory is there and `/var/lib/sol-pkg` isn't, every command stops and says to move it, with no install running: `mv /var/lib/lfs-installer /var/lib/sol-pkg`. Nothing in it depends on where it is. `LFS_INSTALLER_STATE`, the old name of `SOL_PKG_STATE`, still works |
| has no SBU figure (before 0.5.1) | `sbu_minutes = "auto"` counts it when the package file's is certain to apply: the installed version, and tests skipped or none to run |
| has no options | It counts as built with an option another package needs. `list --options-changed` leaves it out. The same goes for `sol-pkg add` |
| doesn't name its database | `sol-pkg rebuild` takes the database that has the package. If two have it (dbus, shadow and systemd are in lfs_db and install_db), it takes the one with the record's version, else it leaves the package out with a note |
| has no `.modified` | Its list doesn't tell created files from modified ones. A reinstall adds it |
| has no `.dirs` (`sol-pkg info` shows no "directories" line) | A reinstall doesn't add it: the first install may have created some of the directories there now. For what an upgrade marks, the directories of its files named after its version count instead: `python3.14` for 3.14.7 (the whole version: jinja2 3.1.6's `3.1` isn't in `python3.14`) |
| has no `.sonames`, or an older sol-pkg's | It is worked out from the list when it is needed |
| is of a build that was resumed, before resumes were handled | Its list can hold other packages' files. A reinstall drops those, and says so |
| is from before 0.6.0 | Its list can have a file that the package built just before it changed in its last second, such as make's `/usr/bin/make` in patch's list. It can also have files in `/var/lib/systemd/coredump` and `/var/lib/flatpak`; the package's next install drops those |
