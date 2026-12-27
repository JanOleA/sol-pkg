# Maintaining the databases

How the repository is laid out, how packages are drafted from the books and
compared with them, and the tools' own tests. The package format itself is in
[packages.md](packages.md).

- [Layout](#layout)
- [Drafting packages from the book](#drafting-packages-from-the-book)
  - [The books](#the-books)
  - [What the importer does](#what-the-importer-does)
  - [Finishing a draft](#finishing-a-draft)
  - [Pages with several packages](#pages-with-several-packages)
  - [Loop pages](#loop-pages)
- [Comparing with the books](#comparing-with-the-books)
  - [Kernel options](#kernel-options)
  - [Packages outside the books](#packages-outside-the-books)
  - [Looking at a book page](#looking-at-a-book-page)
- [Checking a machine's build logs](#checking-a-machines-build-logs)
- [Versions](#versions)
- [Tests](#tests)

## Layout

```
lib/                        the tool: what install.sh installs, with db/
    sol-pkg                 the command; runs the scripts below
    settings.py             paths and machine settings: /etc/sol-pkg/sol-pkg.toml (sol-pkg settings)
    sbu.py                  how long builds take: their last build's time, or minutes per SBU ("auto": learned)
    steps.py                the step syntax: role[tags]: command
    packages.py             reading package files and the index (built on demand)
    text.py                 what the tools share for printing (plurals, durations) and asking
    generate_index.py       list every package and its file (sol-pkg index)
    validate_db.py          check every package (sol-pkg validate)
    runner.py               build and install one package (sol-pkg install, steps, download)
    stepscript.py           a package's steps as a script to run by hand (sol-pkg steps --script)
    lfs_host.py             the host for LFS chapters 5 to 7 (sol-pkg lfs prepare, chroot, backup)
    lfs_start.py            from the Arch live system to chapter 5: questions, then all of it (sol-pkg lfs start)
    installed_db.py         list, info, files, owner, stale, add, forget, unmark, available
    rebuild.py              rebuild every marked package, or upgrade every outdated one, lfs_db's first (sol-pkg rebuild, upgrade)
    elf.py                  the sonames an ELF file provides and needs, for the install records
    system_config.py        the system's build choices in system.toml (sol-pkg choices)
    options.py              package options: the book's choices for one package
    step_settings.py        {setting:NAME} values: --set, [settings], the package's defaults
    components.py           loop pages: several tarballs built in one package
    deps.py                 dependencies of packages, in build order (sol-pkg deps)
    kernel.py               the kernel options packages need, checked against a configuration (sol-pkg kernel)
    status.py               the install running now, or the last one (sol-pkg status)
    version.py              the version: VERSION, plus the commit (git, or VERSION.git in a tarball)
    update.py               sol-pkg sync in an installed copy: install the latest release
    completion.py           what shell completion offers: every command's flags and arguments
    completion/             the bash and zsh scripts, which ask sol-pkg __complete
db/                         the package databases (db_dir)
    install_db/             BLFS and the rest, on top of a finished LFS
        groups.json             named groups of packages (e.g. base-lfs)
        kernel.json             where menuconfig has the kernel options the packages need (kernel_menus.py)
        item_example.json       example package, kept valid by the validator
        <category>/<pkg>.json   one package
        <category>/<pkg>/       the package's config files (optional), e.g.
                                security/linux-pam/etc/pam.d/system-auth
    lfs_db/                 LFS chapter 8 (see lfs.md); its kernel.json: also LFS 10.3's kernel options
    lfs_tools_db/           LFS chapters 5 to 7 (see lfs.md); its kernel.json: also what 2.2 asks of the host
dev/                        for maintaining the databases; not installed (install.sh --with-dev: the scripts)
    blfs_import.py          draft a package from a BLFS, SLFS or LFS book page (sol-pkg import)
    promote.py              move finished drafts into the database (sol-pkg promote)
    bookdiff.py             compare the databases with the books (sol-pkg bookdiff)
    book.py                 a package's book page: in the browser, as text, its URL (sol-pkg book)
    logcheck.py             check a machine's build logs against the database (sol-pkg logcheck)
    kernel_menus.py         write the databases' kernel.json from a kernel tree's Kconfig
    release.sh              tag a version and make its tarball in dist/ (see Versions)
    release_notes/          one VERSION.md per release, the text of its GitHub release
    books/                  the books (not in git)
    .book-cache/            unpacked and rendered books (not in git)
    drafts/                 the drafts blfs_import.py writes (not in git)
docs/                       this documentation
examples/                   config files for a whole install, one set per desktop (examples/README.md);
                            tests/test_examples.py checks them against the databases
tests/                      the tools' own tests (sol-pkg test)
install.sh                  install lib/, db/, docs/ and examples/
LICENSE                     sol-pkg's license (MIT)
NOTICE.md                   the books' copyright and licenses, and what in db/ comes from them
system.toml.example         the system's choices for BLFS (optional deps wanted, recommended ones
                            left out, options, ...); the real one goes in /etc/sol-pkg/
lfs.toml.example            the same for LFS chapter 8 (lfs_db): timezone, locales, GRUB, ...
lfs-host.toml.example       the host for LFS chapters 5 to 7 (sol-pkg lfs prepare, backup)
```

The package files are adapted from the books, so they carry the books' licenses;
[NOTICE.md](../NOTICE.md) says which is which. A new book version changes its version and
copyright years there, and a new book needs its own row and copyright line. The tests check
both.

## Drafting packages from the book

`sol-pkg import` writes a draft to `dev/drafts/` for each book page you name:

```
sol-pkg import wget                      # -> dev/drafts/networking-programs/wget.json
sol-pkg import make-ca p11-kit libtasn1
sol-pkg import libsoup3 --fetch-sums     # compute md5 sums for patches (the book has none)
sol-pkg import linux-pam --diff --force  # compare with the package in install_db/
sol-pkg import socat --fetch-sums        # from SLFS (not in BLFS)
```

A page is looked up in BLFS first, then SLFS (`--book blfs|slfs` picks one). The
category is the book's chapter (`--category` changes it). After each draft it warns if
the package is already in install_db, and lists the required and recommended
dependencies that aren't there yet: the next ones to import.

### The books

They are in `dev/books/`, one directory per book (two `lfs-*` is an error):

| | what | version |
|---|---|---|
| `blfs-<version>/`, `lfs-<version>/` | the HTML book, unpacked or as its tarball | the directory's |
| `slfs-<version>/` | the book's DocBook XML, the only form SLFS comes in | the directory's |
| `lfs-git/`, `blfs-git/`, `slfs-git/` | a git checkout of the book's XML | `git describe`'s: `r13.1-50` is 50 commits after r13.1 |

XML is rendered to HTML into `.book-cache/` with the book's own Makefile, again whenever
a source file changes. That needs make, xsltproc, xmllint and the DocBook XSL
stylesheets. LFS and BLFS are rendered as the systemd edition. SLFS is rendered as its
release book at a release tag, and as the development book past one. `sol-pkg book`
links a checkout's pages to the development books on the website.

SLFS pages have no sizes, checksums or build times, and link BLFS dependencies by URL;
those are recorded by their BLFS page name.

### What the importer does

It takes from the page:

- **the package's data:** downloads, sizes, version, Contents, and dependencies, with
  which are runtime-only, the book's remarks ("(for PDF support)"), and alternatives
  ("GTK-3 or GTK-4") as `one_of` groups;
- **the steps:** one per command, with `a &&` chains split and `pushd … popd` kept
  together. Test commands come from text like "To test the results, issue: make check".
  `export FOO=...` blocks from other sections (qt6's installation prefix) come first,
  and the configuration section's commands are included, since many are needed;
- **config files,** from `cat > /etc/... << "EOF"`. One whose `EOF` isn't quoted and
  that uses `$VARIABLES` stays a shell step;
- **options:**
  - steps offered "if you want" become `[opt:docs]`, `[opt:tests]`, or a new option
    named `extra`, for you to rename;
  - `make install-<unit>` "to start the daemon at boot" becomes `[opt:service]`;
  - an optional switch in Command Explanations becomes an option with it as the `on`
    text (or `off`, for `--disable-...`), and what its explanation links as `needs`.
    Where its `{opt:NAME}` goes in the commands is left to you, in `_review`.

And it changes some things for the runner:

- the spelled-out version becomes `{version}`, and a plain `make` becomes `make
  -j{build_jobs}`;
- **systemd units:** `make install-<unit>`, from the BLFS Systemd Units tarball, becomes
  `make -C /usr/src/blfs-systemd-units install-<unit>`, and `blfs-systemd-units`, which
  keeps that tarball's tree there, a required dependency;
- **Python test venvs:** `source testenv/bin/activate` and `deactivate` are dropped,
  since shell functions don't carry over between steps. What is between them runs from
  `testenv/bin/` instead (`testenv/bin/pip3 install ...`).

### Finishing a draft

What the importer had to guess is listed in the draft's `_review` key: why a step got an
option, notes and warnings from the page, commands from the configuration section. The
validator rejects that key, so a draft can't be used before it is reviewed:

1. Go through `_review`, and fix the steps.
2. If the page has a kernel configuration section, the draft has a `kernel` list. Say
   what each group is `for`, check `when`, `any` and `optional`, and add what the page's
   text names ("fails if the kernel does not have CONFIG_X"); see
   [packages.md](packages.md#kernel-options).
3. Delete the `_review` key.
4. Move the draft and its config files into `db/install_db/` with `sol-pkg promote NAME`.
5. If it has kernel options `kernel.json` doesn't have yet, run `dev/kernel_menus.py`
   ([Kernel options](#kernel-options)).

```
sol-pkg promote wget                     # dev/drafts/networking-programs/wget.json (and wget/)
sol-pkg promote wget --dry-run           # where it would go, and what validate would then find
sol-pkg promote --all --dry-run          # the same for every finished draft
sol-pkg promote linux-pam --force        # replace the package (an import --force draft)
sol-pkg --db lfs_db promote --all        # dev/drafts/lfs_db/ -> db/lfs_db/
```

- It won't move a draft that still has `_review`, or replace a package without
  `--force`. A replaced package stays in its category, and keeps config files the draft
  doesn't have.
- `--dry-run` also validates the database as it would be with the drafts in it. It lists
  the new errors and warnings, and how many warnings would go away, and exits 1 if there
  is a new error.

### Pages with several packages

Some pages have several packages, each in its own section: `x7driver`, `python-modules`,
`python-dependencies`, `perl-modules` and `perl-deps`. Each section becomes its own
draft, named after its anchor in the book (`x7driver.html#libinput` -> `libinput`),
which is also what other pages' dependency lists call it.

```
sol-pkg import x7driver                  # every package on the page
sol-pkg import libinput                  # one of them (or x7driver#libinput)
```

### Loop pages

Pages that build a list of tarballs in one bash loop become one package with a
`components` list (see [packages.md](packages.md#loop-pages)). The importer:

- reads the list from the page's `cat > ….md5 << "EOF"`: each line is a component, with
  its version and checksum. A commented-out line gets `"skip": "commented out in the
  book"`; give the page's reason, or turn it into an option;
- turns the loop body into the shared steps. A `case` branch gives the components it
  matches their own steps, or just `args` when it only adds to a shared one (x7lib's
  libXt);
- puts a `{components}` step where the loop was;
- takes the version from the title, else from the components when they all share one,
  else the book's.

## Comparing with the books

`sol-pkg bookdiff` converts each package's book page as the importer would, and lists
how the package file differs. [new-book-version.md](new-book-version.md) has how to move
to a new release of the books, and what bookdiff doesn't compare.

```
sol-pkg bookdiff                 every package in install_db
sol-pkg bookdiff systemd mesa    only these
sol-pkg bookdiff -v              also what is only counted otherwise (below)
sol-pkg bookdiff -a              also the accepted differences, with their reasons
sol-pkg bookdiff --strict        exit 1 if a difference isn't accepted
sol-pkg bookdiff --outside       the packages to follow upstream (below)
```

| key | difference |
|---|---|
| `version` | the book has another version |
| `dep:NAME` | a dependency's kind differs, only one side lists it, or only one side has it as runtime |
| `one_of:A/B` | a group of alternatives that only the book or only the package has |
| `component:NAME` | a loop page's component: only one side lists it, another version or checksum, or built on one side and commented out on the other |
| `component:order` | a loop page's components are built in another order |
| `switch:NAME` | a build switch (`-D NAME=…`, `--enable-NAME`, …) that only one side uses or whose value differs, or that the book offers as a choice and the package has written into a command |
| `tied:NAME` | both use a switch that the book's explanation makes depend on a dependency that isn't required ("Remove this if you have X installed"): a candidate for an option with `needs` |
| `choice:NAME` | the book offers a switch the package has no option for |
| `kernel:SYMBOL` | the book's kernel configuration section names an option the package's `kernel` list doesn't (one only the package has isn't a difference: it may come from the page's text, or upstream) |

Only counted, unless `-v` is given: differences in optional dependencies, `choice:`
lines, `tied:` lines whose dependency isn't packaged, and the packages that aren't in
the books.

A difference that is on purpose goes into the package file, with the reason:

```json
"meta": {
    "book_differences": {"version": "10.6p2: security fix, not in the book yet"}
}
```

It is then only shown with `-a` (`--accepted`). An entry that no longer matches a
difference is reported, so it can be removed. An accepted `version` covers only a newer
version here: once the book has a newer one than the package, the difference is shown
again.

### Kernel options

Each database's `kernel.json` says where `make menuconfig` has the kernel options its
packages name: the prompt, the type, and the menus above it. `dev/kernel_menus.py`
writes it from a kernel tree's Kconfig files:

```
dev/kernel_menus.py /usr/src/linux-<version>             # a kernel source tree
dev/kernel_menus.py /usr/lib/modules/$(uname -r)/build   # or a distribution's headers (Arch's have the Kconfig files)
dev/kernel_menus.py TREE --check                         # exit 1 if a kernel.json would change
```

- Run it when a package names a new option (`sol-pkg validate` reports one that isn't in
  `kernel.json`), and for a new kernel version. `kernel` in `kernel.json` says which
  tree it is from.
- An option the tree doesn't have stops the script: newer kernels rename and remove them
  (CRYPTO_AES_TI is gone in 7.3).
- An option that is on by default and only shown with another (`bool "Enable timerfd()
  system call" if EXPERT`) gets `visible_if`, so `sol-pkg kernel` doesn't count that one
  as needed.

### Packages outside the books

A few packages come from a book page that isn't a package page: The Bash Shell Startup
Files, Which, the Xorg build environment, the KF6 and TeX Live prefixes. There is
nothing on the page to convert, so the package names the page:

```json
"meta": {"book_page": "BLFS general/which.html"}
```

bookdiff then counts it as from the books. If it has a download, bookdiff checks that
its file name (`which-2.25.tar.gz`) is on the page, and reports a `version` difference
if not.

For everything else without a page, new versions come from upstream. So do those of a
package with an accepted `version` difference (a security fix), until the book catches
up. `sol-pkg bookdiff --outside` lists both, for going through them before an upgrade:

```
Not in the books: new versions come from upstream (22):
  bat           0.26.1  general-utilities     https://github.com/sharkdp/bat/releases
  ...
Newer than the book (an accepted version difference): upstream until the book catches up (13):
  curl          8.23.0  networking-libraries  book 8.21.0  https://curl.se/download/
                8.23.0: sa-13.1-070 (...), not in the book yet
  ...
Written here, no download (3):
  dotfiles      2       wayland-compositors
```

The address is worked out from the first download URL. When that isn't the right place
(Go's tags on GitHub, NSS's directory named after the version), `meta.upstream` gives
it:

```json
"meta": {"upstream": "https://go.dev/dl/"}
```

### Looking at a book page

`sol-pkg book` opens a package's page, or any page by name. It is the one in
`dev/books/`, which bookdiff compares with, not the current one on the website. In a
terminal, each package's `== NAME` line in bookdiff's output links to it too (Ctrl+click
in most terminals).

```
sol-pkg book libdrm                      open the page in the browser ($BROWSER, or xdg-open)
sol-pkg book libinput                    x7driver.html, at libinput's section
sol-pkg book libdrm -s explanations      the Command Explanations as text
sol-pkg book mesa -s deps -s install     several parts: intro, kernel, deps, install,
                                         explanations, config, contents, or a heading's words
sol-pkg book wget --text | less          the whole page (only the package's section on a
                                         page of several)
sol-pkg book scenefx --url               its address on linuxfromscratch.org (SLFS here)
```

## Checking a machine's build logs

The book doesn't always list what a package looks for while it is configured: Discover
finds flatpak only if it is installed first, plasma-desktop needs the Xorg libinput
driver. `sol-pkg logcheck` reads what the configure steps of a machine's builds didn't
find (from meson, CMake and pkg-config), finds which package provides it there now, and
compares that with the package files.

It runs on the machine itself (sol-pkg installed with `--with-dev`), or elsewhere on copies:

```
sol-pkg logcheck                         # on the machine
sol-pkg logcheck --rebuilds              # only what a rebuild would change, by package

# on the machine, to check elsewhere
tar czf logs.tgz -C /blfs_sources .logs
tar czf files.tgz -C /var/lib/sol-pkg files

sol-pkg logcheck logs/ --files files/ --installed installed.json
sol-pkg logcheck logs/ --files files/ --installed installed.json plasma-all -v
```

It reports, by the package that provides the name:

| | when built | now | what it means |
|---|---|---|---|
| 1 | not found | installed; the package needs it | a build order problem |
| 2 | not found | installed; not a dependency | the package file may be missing one (`sol-pkg bookdiff -v` shows optional ones it leaves out) |
| 3 | not found | installed; an optional dependency | the feature is missing until a rebuild |
| 4 | not found, though installed before | | a version, prefix or detection problem |
| 5 | not found | not installed, but install_db has a package of that name | a guess by name |
| 6 | found | not a dependency, directly or through what it builds on | a plan on another machine may build it later |

`--rebuilds` shows only 1 to 3, by the package (or loop page component) to rebuild. `-v`
lists the names looked for.

Left out of the report:

- packages of the base LFS system, and builds before a package's last;
- documentation tools (`DOC_TOOLS` in lib/packages.py), with a count at the end;
  `--docs` shows them. The package's `docs` or `man` option decides those, and `sol-pkg
  list --options-changed` follows them;
- names that were checked against a build log and don't matter: systemd looks for
  `polkit-gobject-1` only to install the rules of old polkit versions. They go in
  `IGNORE` in `dev/logcheck.py`, with the reason.

A file in several file lists counts for the package installed first.

## Versions

`lib/VERSION` holds the version, and `lib/version.py` adds the git commit; install
records keep both. Make a release when one is worth marking, e.g. after a whole system
built from scratch with it:

1. Write its release notes in `dev/release_notes/VERSION.md` (the earlier
   ones show the form: what's new, fixes, the package database, upgrading).
2. Set `lib/VERSION` to the new version and commit both.
3. `dev/release.sh 0.6.0`: checks that nothing is uncommitted and that the tests
   and validate pass, tags HEAD `v0.6.0`, and writes `dist/sol-pkg-0.6.0.tar.xz`
   (unpacks into `sol-pkg-0.6.0/`) with its `.sha256` and `.md5`.
4. Push the tag and publish the tarball; the script prints the commands
   (`git push origin v0.6.0`, `gh release create ...`). Give `gh release create`
   the notes with `--notes-file dev/release_notes/0.6.0.md`.

Installed copies update to it with `sol-pkg sync`, which finds it through GitHub's
"latest release" and needs both the tarball and its `.sha256` uploaded.

The tarball is `git archive` of the tag. `.gitattributes` leaves out the repo-only
files, and has git write the commit into `lib/VERSION.git`, so an unpacked copy still
reports `0.6.0 (git COMMIT)`. `dist/` is not in git.

## Tests

```
sol-pkg test                             # all; -v names each test
sol-pkg test 'test_deps*.py'             # one file
python3 -m unittest discover -s tests -t .
```

Run them and `sol-pkg validate` after every change. When fixing a bug in the tools, add
a test that fails without the fix.

- They use only the standard library, need no root, touch nothing outside a temporary
  directory and ignore this machine's sol-pkg.toml, so they run on the LFS system and on
  the host alike.
- There is one test file per tool. Those that need a book skip their tests on book pages
  when it isn't in `dev/books/`.
- The tools read their settings with `settings.get()` when they need them, not when they
  are imported. So a test points them at a temporary place with
  `settings.override(...)`: `state_dir=tmp` for the records, `sources_dir=tmp` for the
  build area, `db_root=tmp` for a small package database (`FakeDB` in `test_deps.py`
  builds one). In a `TestCase`, `self.enterContext(settings.override(...))` keeps it for
  the whole test.
