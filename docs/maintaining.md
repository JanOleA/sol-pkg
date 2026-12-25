# Maintaining the databases

How the repository is laid out, how packages are drafted from the books and
compared with them, and the tools' own tests. The package format itself is in
[packages.md](packages.md).

- [Layout](#layout)
- [Drafting packages from the book](#drafting-packages-from-the-book)
- [Comparing with the books](#comparing-with-the-books)
- [Checking a machine's build logs](#checking-a-machines-build-logs)
- [Versions](#versions)
- [Tests](#tests)

## Layout

```
lib/                        the tool: what install.sh installs, with db/
    sol-pkg                 the command; runs the scripts below
    settings.py             paths and machine settings: /etc/sol-pkg/sol-pkg.toml (sol-pkg settings)
    sbu.py                  sbu_minutes = "auto": minutes per SBU learned from the install records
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

The package files are adapted from the books, so they carry the books'
licenses: their commands and config files the MIT License, their text and data
CC BY-NC-SA 2.0. [NOTICE.md](../NOTICE.md) says which is which. Keep it in step
with the books: a new book version changes its version and copyright years, and
a new book (one the importer reads) needs its own row and copyright line. The
tests check both.

## Drafting packages from the book

`sol-pkg import` (dev/blfs_import.py) reads the books in `dev/books/` and writes
a draft for each page you name. A page is looked up in BLFS first, then SLFS
(`--book blfs|slfs` to pick one):

- `books/blfs-<version>/` (and `books/lfs-<version>/`): the HTML book, unpacked
  (`index.html` at the top) or as its tarball (unpacked once into `.book-cache/`).
- `books/slfs-<version>/`: SLFS only comes as DocBook XML; it is rendered to HTML
  into `.book-cache/` with the book's own Makefile (needs make, xsltproc, xmllint
  and the DocBook XSL stylesheets), again whenever a source file is newer.
  SLFS pages have no sizes, checksums or build times, and link BLFS dependencies
  by URL; those are recorded by their BLFS page name.
- Any of the three can also be a git checkout of the book's XML sources
  (`books/lfs-git/`, say), rendered the same way: the systemd edition
  (`REV=systemd`), with the Makefile's `html` target (`book` in LFS), and its
  intermediate files in a temporary directory instead of `~/tmp`. SLFS is
  rendered as its release book (`STAB=release`) at a release tag, and as the
  development book past one, so its links and patch URLs are the development
  books'. Tarballs the Makefile leaves in the checkout (LFS's
  `lfs-bootscripts-*.tar.xz`) are ignored. A git fetch alone doesn't render it
  again; changed sources do. Its version is
  `git describe`'s, e.g. `r13.1-50` (50 commits after r13.1), which the
  chapter 7 setup pages get as their version, and `sol-pkg book` links to the
  development book on the website (`/lfs/view/systemd/`, `/blfs/view/systemd/`,
  `/slfs/view/dev/`). Only one directory per book: two `lfs-*` is an error.

```
sol-pkg import wget                      # -> dev/drafts/networking-programs/wget.json
sol-pkg import make-ca p11-kit libtasn1
sol-pkg import libsoup3 --fetch-sums     # compute md5 sums for patches (the book has none)
sol-pkg import linux-pam --diff --force  # compare with the package in install_db/
sol-pkg import socat --fetch-sums        # from SLFS (not in BLFS)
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

**Systemd units** from the book's BLFS Systemd Units tarball: the
`blfs-systemd-units` package keeps that tarball's tree in
`/usr/src/blfs-systemd-units`, and the importer turns a page's
`make install-<unit>` into `make -C /usr/src/blfs-systemd-units install-<unit>`
(as root; it also enables the unit) and adds `blfs-systemd-units` to the
required dependencies.

**Python test venvs:** each step runs in a new shell that only carries variables
over, so `deactivate` (a shell function from `activate`) would fail in a later
step. The importer drops `source testenv/bin/activate` and `deactivate` and
runs `python3`, `pip3` and `pytest` in between from `testenv/bin/` instead
(`testenv/bin/pip3 install ...`, `testenv/bin/python3 /usr/bin/pytest`).

### Finishing a draft

Everything the importer had to guess is listed in the draft's `_review` key, e.g.
why a step got an option, notes and warnings from the page, or commands from the
configuration section. The validator rejects that key, so a draft has to be
reviewed before it can be used. To finish one:

1. Go through `_review`.
2. Fix the steps.
3. If the page has a kernel configuration section, the draft has a `kernel`
   list, one group per menuconfig tree with the text before it as `for`: say
   what each is for, and check `when`, `any` and `optional` (see
   [packages.md](packages.md#kernel-options)). Add what the page's text names
   ("fails if the kernel does not have CONFIG_X").
4. Delete the key.
5. Move the draft and its config files into `db/install_db/`:
   `sol-pkg promote NAME` puts it in the category directory the draft is in. The
   tools find it there by its file name; there is no index file to update.
6. If it has kernel options kernel.json doesn't have yet, run
   `dev/kernel_menus.py` ([Kernel options](#kernel-options)).

```
sol-pkg promote wget                     # dev/drafts/networking-programs/wget.json (and wget/)
sol-pkg promote wget --dry-run           # where it would go, and what validate would then find
sol-pkg promote --all --dry-run          # the same for every finished draft
sol-pkg promote linux-pam --force        # replace the package (an import --force draft)
sol-pkg --db lfs_db promote --all        # dev/drafts/lfs_db/ -> db/lfs_db/
```

It won't move a draft that still has `_review`, or replace a package the database
already has without `--force`; with it, the package stays in its category
directory and keeps any config files the draft doesn't have. Empty category
directories in `dev/drafts/` are removed.

`--dry-run` also validates the database as it would be with the drafts in it,
and lists the errors and warnings that are new (the draft's own, and those
between packages, such as an option's `needs`), and how many warnings would go
away (another package's optional dependency that the draft packages). It exits
1 if there is a new error. A draft that still has `_review` isn't checked.

### Pages with several packages

Some pages have several packages, each in its own section: `x7driver` (the
Xorg input drivers), `python-modules`, `python-dependencies`, `perl-modules`
and `perl-deps`. Each section becomes its own draft, named after its anchor in
the book (`x7driver.html#libinput` -> `libinput`). That is also the name other
pages' dependency lists use for it, so the drafts refer to each other
correctly. To import:

- every package on the page: `sol-pkg import x7driver`;
- one of them: `sol-pkg import x7driver#libinput`, or `sol-pkg import libinput`
  (when no page has that name, the importer looks for a section).

### Loop pages

Pages that build a list of tarballs in one bash loop become one package with a
`components` list (see [packages.md](packages.md#loop-pages)). The importer:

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

`sol-pkg bookdiff` converts each package's book page as the importer would and
lists how the package file differs, one line per difference, keyed so a
difference can be accepted (for moving to a new release of the books, and what
bookdiff doesn't compare, see [new-book-version.md](new-book-version.md)):

| key | difference |
|---|---|
| `version` | the book has another version |
| `dep:NAME` | a dependency's kind differs, only one side lists it, or only one side has it as runtime |
| `one_of:A/B` | a group of alternatives that only the book or only the package has |
| `component:NAME` | a loop page's component: only one side lists it, another version or checksum, or built on one side and commented out on the other |
| `component:order` | a loop page's components are built in another order |
| `switch:NAME` | a build switch (`-D NAME=…`, `--enable-NAME`, `--with-NAME`, …): the book's commands use it and the package doesn't (and has no option for it), the package uses one the book doesn't, the values differ, or the book offers it as a choice and the package has it written into a command instead of an option |
| `tied:NAME` | both use a switch that the book's explanation makes depend on a dependency that isn't required ("Remove this if you have X installed"): a candidate for an option with `needs` |
| `choice:NAME` | the book offers a switch the package has no option for |
| `kernel:SYMBOL` | the book's kernel configuration section names an option the package's `kernel` list doesn't (one only the package has isn't a difference: it may come from the page's text, or upstream) |

```
sol-pkg bookdiff                 every package in install_db
sol-pkg bookdiff systemd mesa    only these
sol-pkg bookdiff -v              also optional dependencies, choices without an option,
                                 switches tied to unpackaged dependencies and the
                                 packages that aren't in the books
sol-pkg bookdiff -a              also the accepted differences, with their reasons
sol-pkg bookdiff --strict        exit 1 if a difference isn't accepted
sol-pkg bookdiff --outside       the packages to follow upstream (below)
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

It is then only shown with `-a` (`--accepted`). An entry that no longer matches a
difference (the book caught up, or the package changed) is reported, so it can
be removed. An accepted `version` covers only a newer version here: once the
book has a newer one than the package, the difference is shown again.

### Kernel options

Where `make menuconfig` has each kernel option the packages name (its prompt,
its type, the menus above it) is in each database's `kernel.json`, under
`menus`. `dev/kernel_menus.py` writes it from a kernel tree's Kconfig files,
for every symbol the database's packages and its `system` list name, and the
symbols above them:

```
dev/kernel_menus.py /usr/src/linux-<version>      # a kernel source tree
dev/kernel_menus.py /usr/lib/modules/$(uname -r)/build   # or a distribution's headers
dev/kernel_menus.py TREE --check                  # exit 1 if a kernel.json would change
```

A distribution's kernel headers often have the Kconfig files (Arch's do);
the script says which of the files it reads are missing. It parses them as
the books' own script does (kernel-config.py in the SLFS sources): an entry that
depends on the one above it is shown under it. An option that is only shown
with another (`bool "Enable timerfd() system call" if EXPERT`, on by default)
gets `visible_if`, so `sol-pkg kernel` doesn't count that one as needed.
`sol-pkg validate` reports a symbol that isn't in kernel.json, and a symbol the
tree doesn't have stops the script: newer kernels rename and remove options
(CRYPTO_AES_TI is gone in 7.3). The menus can change a little between kernel
versions; `kernel` in kernel.json says which tree they are from.

### Packages outside the books

A few packages come from a book page that isn't a package page: The Bash Shell
Startup Files, Which, the Xorg build environment, the KF6 and TeX Live
prefixes, blfs-systemd-units, LXQt's final instructions. There is nothing on
the page to convert, so the package names the page:

```json
"meta": {"book_page": "BLFS general/which.html"}
```

bookdiff then counts it as from the books, and if it has a download, checks
that the download's file name at the package's version (`which-2.25.tar.gz`) is
on the page; when a new book has another version, that's a `version`
difference. Of its `book_differences`, only `version` is checked. A test
checks that every `book_page` is a page of the book in `dev/books/`.

Everything else bookdiff can't find a page for is outside the books: its new
versions come from upstream. So do those of a package with an accepted
`version` difference (a security fix), until the book catches up. `sol-pkg
bookdiff --outside` lists both, for going through them before an upgrade:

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

The address is where releases are announced, worked out from the first
download URL: a GitHub, GitLab or Forgejo project's releases, the PyPI or
crates.io page, or else the download directory above the first part with the
version in it. When that's not the right place (Go's tags on GitHub, NSS's
directory named after the version), `meta.upstream` gives it:

```json
"meta": {"upstream": "https://go.dev/dl/"}
```

### Looking at a book page

In a terminal, each package's `== NAME (...; BLFS x/libdrm.html)` line in
bookdiff's output is a link to that page in `dev/books/` (most terminals open it
with Ctrl+click; piped output is plain text). `sol-pkg book` finds the page the
same way, for a package or any page name:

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

The page is the one in `dev/books/`, the version bookdiff compares with, not the
current one on the website.

## Checking a machine's build logs

The book doesn't always list what a package looks for while it is configured:
plasma-desktop needs the Xorg libinput driver, accountsservice json-c, Discover
finds flatpak only if it is installed first. `sol-pkg logcheck` reads what the
configure steps of a machine's builds reported (meson's `Dependency X found:
NO`, CMake's `Could NOT find X` and feature summary, pkg-config's misses), finds
which package provides each name on that machine now, and compares that with
the package files. On the machine itself (sol-pkg installed with `--with-dev`)
it reads that machine's logs, file lists and installed.json; elsewhere it needs
copies of them:

```
sol-pkg logcheck                         # on the machine
sol-pkg logcheck --rebuilds              # only what a rebuild would change, by package

# on the machine, to check elsewhere
tar czf logs.tgz -C /blfs_sources .logs
tar czf files.tgz -C /var/lib/sol-pkg files

sol-pkg logcheck logs/ --files files/ --installed installed.json
sol-pkg logcheck logs/ --files files/ --installed installed.json plasma-all -v
```

Not every miss matters: systemd looks for `polkit-gobject-1` only to install
the rules files of old polkit versions, and has polkit support without it.
Such names, once checked against a build log, go in `IGNORE` in
`dev/logcheck.py` (the package, or `package/component`, and the name), with the
reason, and are left out of the report.

Documentation tools (gi-docgen, doxygen, xmlto, scdoc, gtk-doc, docutils and a
few more: `DOC_TOOLS` in lib/packages.py, which plans also use) are left out
too, with a count at the end: a build that didn't find one only lacks
documentation, which the package's `docs` (or `man`) option decides, and
`sol-pkg list --options-changed` follows. `--docs` shows them.

It reports, by the package that provides the name:

1. not found when built, installed later, though the package needs it (a
   required or recommended dependency, or through those): a build order problem
2. not found when built, installed later, and not a dependency at all: one the
   package file may be missing (or an optional one the book lists and the file
   leaves out; `sol-pkg bookdiff -v` shows those)
3. not found when built: an optional dependency, installed later; the feature
   is missing until the package is rebuilt
4. not found, though installed before: a version, prefix or detection problem
5. not found, not installed, but a package of that name is in install_db (a
   guess by name)
6. found, but not a dependency, directly or through what it builds on: a plan on
   another machine may build it later

`--rebuilds` shows only categories 1 to 3, by the package (or a loop page's
component) to rebuild: what it didn't find when it was built and is installed
now, so a rebuild would find it.

`-v` lists the names looked for. Packages of the base LFS system are never
reported. A file in several file lists counts for the package installed first:
a build stopped and resumed later also lists what was installed in between.
Only a package's last build is checked; the runner keeps the logs of the builds
before it in `<pkg>-<ver>.prev-1` to `.prev-3`, which logcheck skips.

## Versions

`lib/VERSION` holds the version (`0.5.4`, say); `lib/version.py` adds the git
commit, and install records and `run.json` keep it. Make a release when one is
worth marking, e.g. after a whole system built from scratch with it:

1. Write its release notes in `dev/release_notes/VERSION.md` (the earlier
   ones show the form: what's new, fixes, the package database, upgrading).
2. Set `lib/VERSION` to the new version and commit both.
3. `dev/release.sh 0.6.0`: checks that nothing is uncommitted and that the tests
   and validate pass, tags HEAD `v0.6.0`, and writes `dist/sol-pkg-0.6.0.tar.xz`
   (unpacks into `sol-pkg-0.6.0/`) with its `.sha256` and `.md5`.
4. Push the tag and publish the tarball; the script prints the commands
   (`git push origin v0.6.0`, `gh release create ...`). Give `gh release create`
   the notes with `--notes-file dev/release_notes/0.6.0.md`.

Installed copies update to the newest release with `sol-pkg sync`
(`lib/update.py`), which finds it through GitHub's "latest release" and needs
both the tarball and its `.sha256` uploaded.

The tarball is `git archive` of the tag, so it holds what git holds there.
`.gitattributes` leaves out the repo-only files (`CLAUDE.md`, `.gitignore`,
`.gitattributes`) and has git archive write the commit into `lib/VERSION.git`
(`$Format:%h$` in the repo), so the unpacked copy, which has no `.git`, still
reports `0.6.0 (git COMMIT)`; the script checks that it does. `dist/` is not in
git.

## Tests

`sol-pkg test` (or `python3 -m unittest discover -s tests -t .` here) runs the
tools' own tests. They use only the standard library, need no root and touch
nothing outside a temporary directory, so they run on the LFS system and on
the host alike. They ignore this machine's sol-pkg.toml. `sol-pkg test -v` names
each test; `sol-pkg test 'test_deps*.py'` runs one file. There is one test file per tool (`test_runner.py`,
`test_deps.py`, ...); those that need a book (the importer, bookdiff) skip
their tests on book pages when the book isn't in `dev/books/`.

The tools read their settings with `settings.get()` when they need them, not
when they are imported, so a test points every module at a temporary place with
`settings.override(...)`: `state_dir=tmp` for installed.json and the file lists,
`sources_dir=tmp` for the build area, `db_root=tmp` for a small package database
(`FakeDB` in `test_deps.py` builds one). In a `TestCase`,
`self.enterContext(settings.override(...))` keeps it for the whole test.

Run the tests and `sol-pkg validate` after every change. When fixing a bug in
the tools, add a test that fails without the fix.
