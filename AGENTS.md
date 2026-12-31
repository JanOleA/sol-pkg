# sol-pkg

A package installer for a BLFS system built on LFS: a database of packages
(sources, checksums, build steps taken from the BLFS/SLFS/LFS books) and a
runner that builds and installs them, recording what was installed and which
files each package owns. The documentation is in docs/: using.md (settings,
system.toml, options, plans, how an install runs, upgrades), internals.md (how
plans, rebuilds, install records and stale files work), packages.md (the package
format, steps, tags, options, loop pages), maintaining.md (import, bookdiff,
layout, tests) and lfs.md (lfs_db, lfs_tools_db). Read the relevant section before
changing a package or the tools.

## Layout

docs/maintaining.md "Layout" says what every file is for. Read it to find where
something lives, and add new files there, not here. In short: `lib/` is the tool
(`lib/sol-pkg` is the command, which runs the other scripts), `db/` the package
databases, `dev/` the maintainer tools (not installed by default), `docs/` the
documentation and `tests/` the tests (unittest, standard library only).

- A new flag goes in the script's usage text and in `lib/completion.py`: a test
  checks that completion knows every flag the usage texts name.
- `dev/kernel_menus.py KERNEL_TREE` needs a kernel tree's Kconfig; the dev
  machine's `/usr/lib/modules/*-arch*/build` has them.
- `dev/books/`, `dev/.book-cache/` and `dev/drafts/` are not in git.
- A new book or book version means updating NOTICE.md.

The runtime uses only Python's standard library (3.11+, for tomllib). It also
has to work in the LFS chroot, where Python has no ssl, zlib, bz2 or lzma
modules, so don't add imports that would break that.

## Commands

```
./lib/sol-pkg test                       # all tests (or: python3 -m unittest discover -s tests -t .)
./lib/sol-pkg validate [--summary]       # check the database
./lib/sol-pkg bookdiff [PKG...] [-a]     # differences from the books
./lib/sol-pkg book PKG -s explanations   # a part of the package's book page, as text
./lib/sol-pkg import PAGE...             # draft from the book -> dev/drafts/
./lib/sol-pkg deps PKG --installed FILE  # a plan against a copy of installed.json
./lib/sol-pkg settings                   # the settings in effect and where they come from
```

Run the tests and `validate` after every change. When fixing a bug in the
tools, add a test that fails without the fix.

## Working on packages

- Drafts stay in `dev/drafts/` until the user says to move them into `db/install_db/`.
- Package files follow the book. A deliberate difference goes in
  `meta.book_differences`, keyed as bookdiff prints it (`version`, `dep:NAME`, ...),
  with the reason, e.g. the advisory behind a version bump.
- A choice the book offers (a configure switch, an extra step) becomes an option
  (`options` plus `opt:NAME`/`opt-not:NAME` tags), and is never written straight
  into a command; a test checks this. The shared option names are `docs`,
  `tests` and `service`.
- Step tags: `test`, `critical`, `may-fail`, `matches-fail`, `graphical`, `session-bus`,
  `if:PKG`/`if-not:PKG` and `opt:`/`opt-not:`. docs/packages.md "Tags" covers them.
- Kernel options a package needs (the book's Kernel Configuration section, and
  CONFIG_ names in its text) go in its `kernel` list, with what for, never in a
  note; docs/packages.md "Kernel options".
- Keep the validator's warnings about `if:`/`if-not:` tags naming packages not in
  the database. The user uses them as a to-do list.
- For packages BLFS doesn't have, check SLFS (`dev/books/slfs-*`) for
  dependencies and build steps.
- The book's plain `make` becomes `make -j{build_jobs}` in package files (the
  importer does this; the KF6/Plasma loop pages have it too). The runner gives each
  step a fresh environment, so a plain `make` left in a step only builds in parallel
  with the `parallel_make` setting.

## Where things are outside this repo

- On a system: settings and package choices are in `/etc/sol-pkg/`
  (`sol-pkg.toml`, `system.toml`, `lfs.toml`). The install records are in
  `/var/lib/sol-pkg/`, before the rename `/var/lib/lfs-installer/`.
- The user's notes repo, `~/Projects/linux-from-scratch`:
  - `machines/<name>/` holds each machine's `system.toml` and `lfs.toml`.
  - `logs/<pkg>-<ver>/` holds build logs the user copies there from a failed
    build.
  - `lfs-installed-*.json` are copies of installed.json, for trying plans
    with `--installed`.
- The dev machine, where this repo is worked on, is not an LFS system. It has no
  install records and no `/etc/sol-pkg/`, so real installs can't be tried here;
  use `--dry-run`/`sol-pkg steps`, `deps --installed FILE` and the tests. It is
  much faster than the build machines.
- LFS is built on two other machines, each with its own `sbu_minutes` in
  `/etc/sol-pkg/sol-pkg.toml`: one at about 3 minutes per SBU (the built-in
  default) and one at about 5.5.

## Rules

- Don't commit unless the user asks.
- Edits the user makes on disk are deliberate; don't revert them.
- Shell quirks on the dev machine:
  - `cat` is bat, so use `command cat`.
  - `grep` is ugrep, so use Python for complex regexes.
  - `rm` is verbose, so use `command rm`.
  - `mv` and `cp` are verbose and interactive. Keep it in mind and be careful.