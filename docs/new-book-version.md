# Moving to a new book version

A checklist for moving the databases from one release of the books (LFS, BLFS,
SLFS) to the next, e.g. 13.1 to 14.0. It covers what bookdiff can't report;
bookdiff itself is in [maintaining.md](maintaining.md#comparing-with-the-books).

## Before you start

- Make sure bookdiff is clean against the old books, so everything it reports
  afterwards comes from the new books:

  ```
  ./lib/sol-pkg bookdiff
  ./lib/sol-pkg --db lfs_db bookdiff
  ./lib/sol-pkg --db lfs_tools_db bookdiff
  ```

- Keep the old books, outside `dev/books/` (which may hold only one of each), to
  compare old and new pages. In a git checkout of a book, `git diff` between the
  release tags shows every change.

## Put the new books in place

- Replace `dev/books/lfs-*`, `blfs-*` and `slfs-*` (a tarball, an unpacked HTML book, or
  a git checkout; [maintaining.md](maintaining.md#drafting-packages-from-the-book)).
- Replace `dev/books/security-advisories/` with the new version's advisories
  page.
- Update the book versions in `NOTICE.md`. Its license text also needs
  checking, in case the books changed theirs.

## Run the tools

- bookdiff, `-a` included, on all three databases (the commands above). `-a`
  also reports accepted differences that no longer match anything, such as a
  version bump the new book has caught up with. Remove those entries.
- `./lib/sol-pkg test`. Several tests convert real book pages
  (`tests/test_import.py`, `test_lfs.py`, `test_book.py`). When one fails, the page
  probably changed: fix the importer, and update what the test expects only once you
  know the new behavior is right.
- `./lib/sol-pkg validate` with each `--db`.

## What bookdiff doesn't compare

All of the following can change without bookdiff saying anything.

### Commands

Changes to `sed` fixes, patches applied, install commands, test commands and
post-install steps aren't compared. Two ways to see them:

- In git checkouts of the books: `git diff r13.1 r14.0 -- chapter08/` (LFS),
  or the BLFS directories for the packages you have. Use the books' actual
  tag names (`git tag`).
- Per package: `./lib/sol-pkg import PAGE --diff --force` shows the package file
  against a fresh draft; copy over only the book's changes. `--force` overwrites a
  draft already in `dev/drafts/`, so move your own aside first. For LFS pages, add
  `--db lfs_db` (or `lfs_tools_db`) before `import`.

Then check the book's changes against the deliberate changes in our files,
which bookdiff doesn't list either:
- steps split into `if:`/`if-not:` variants (linux-pam's `-D docs=disabled`);
- options made from a fixed value in the book (systemd's `-D man`);
- steps with a comment explaining a change (vim's tests, LLVM's tests);
- `[test]`/`may-fail` tags on steps the book doesn't call tests.

When the book changes such a command, redo the change on the new command.

### Downloads

- Patch URLs have the book version in the path
  (`/patches/blfs/13.1/...`, `/patches/lfs/13.1/...`). New patches live under
  the new version, and a patch may get a new revision (`-1` to `-2`), be
  dropped, or be new.
- A version bump that bookdiff reports means a new URL and checksum: take
  both from the book's page, not only the version.
- "Additional downloads" (docs tarballs, test data) change with the book too.

### Config files

Files under `db/<db>/<category>/<pkg>/` come from the book's `cat > /etc/...`
blocks (pam.d files, profile scripts, units). Compare them with the new page
by hand.

### Rebuilds and tests

- `meta.rebuilds` / `rebuilds_always`: the book's "reinstall X after
  installing Y" sentences. The importer adds a `_review` note for each, but
  bookdiff doesn't compare them.
- Test steps: check what the book now says to run, and what it expects to
  fail. LFS's critical test suites (glibc, binutils, gcc, gmp, mpfr) are
  `[critical]` and run even with `--skip-tests`: check whether the book's list changed.
- A step that one package's tests need from another (LLVM's FileCheck for
  Rust) has to run even with `--skip-tests`.

### Kernel options

bookdiff reports kernel options the book names that a package's `kernel` list
doesn't have, but not ones the book dropped. When the kernel version changes,
regenerate each database's `kernel.json` with `dev/kernel_menus.py
KERNEL_TREE` ([maintaining.md](maintaining.md)).

### Pages that moved, split or disappeared

- `meta.book_page` names a page. bookdiff and a test (`test_book_pages_exist`) report one
  that is gone.
- A package the book no longer has shows up with `bookdiff -v` as not in the
  books. Decide whether to keep it (as from SLFS, or upstream) or drop it.
- Loop pages (x7lib, frameworks6, plasma-all): bookdiff compares the
  components, but not the loop's own commands.

## The version written out

The validator only warns when a package's own version is written into its
commands. These hold the book's version as plain text:

| Where | What |
|---|---|
| `"version": "13.1"` in lfs_tools_db's setup packages (changingowner, creatingdirs, createfiles, cleanup) | the book's version, as `lfs prepare`/`backup` use it (`lfs-temp-tools-13.1-systemd.tar.xz`) |
| the same in install_db's book-versioned packages (x7app, x7font, x7legacy, x7lib, xcb-utilities, xorg-env, kf6-intro, bash-startup-files, system-setup, lxqt-post-install) | |
| lfs_db's lfs-release and sol-release (`meta.version`) | |
| `db/install_db/groups.json` | base-lfs's `"version": "13.1-systemd"` |
| `db/lfs_db/the-end/sol-release/etc/lfs-release` and `etc/os-release` (`SOL_LFS_VERSION`) | config files, so `{version}` doesn't reach them |
| appstream: `no.akerholm.sol.xml`, and the book's `org.linuxfromscratch.lfs.xml` written in a step | `<release version="13.1" date="...">` |
| rust's `bootstrap.toml` (a heredoc in a step) | `description = "for BLFS 13.1"` and `change-id`; copy the new block from the book |
| notes such as "From SLFS 13.1" (scdoc, grim, slurp, go) | |
| `meta.book_differences` reasons naming advisories (`sa-13.1-070`) | |

To find them all:

```
command grep -rn -E '(^|[^0-9.])13\.1([^0-9]|$)' db   # GNU grep: ugrep reads this pattern differently
```

## Versions of Python, Perl and others in paths

When the new books move to a new minor version of Python or Perl, paths that
contain it change:

- `python3.14` is in dozens of install_db's files (`installed_directories`,
  site-packages paths in commands, `kf6-intro`'s profile script);
- `perl5/5.44` is in lfs_db's and lfs_tools_db's perl, and in git.

```
command grep -rln -E 'python3\.[0-9]+|perl5/(site_perl/|vendor_perl/)?5\.[0-9]+' db
```

## LFS's own

- **Chapter 8's order.** lfs_db builds chapter 8 as a chain: each package
  requires the one before it. bookdiff checks that order. Our own changes to
  it:
  - nano is inserted between Vim and MarkupSafe (its `book_differences`);
  - lfs-release and sol-release require e2fsprogs, the last package of the
    chapter, so a plan for them builds the whole chapter.

  If the chapter ends with another package, change both, and `docs/lfs.md`.
  `test_names_and_order` in `tests/test_lfs.py` expects e2fsprogs last, so it
  fails then too; update it with the rest.
- **Host requirements (2.2).** `db/lfs_tools_db/version-check.sh` is the
  book's script, copied. Copy the new one. Also check `host_packages` (Arch's
  `base-devel`) and the free space (`MIN_FREE_GB`) in `lib/lfs_host.py`.
- **Chapter 7's setup pages** (changingowner, creatingdirs, createfiles,
  cleanup): their commands, and the version above.
- **base-lfs in `groups.json`**: its members are chapter 8's packages. The
  validator reports members that don't exist, but nothing adds new ones.
- **Kernel:** the options in `db/lfs_db/kernel.json` (LFS 10.3) and
  `db/lfs_tools_db/kernel.json` (2.2, for the host), and linux-headers'
  version in lfs_tools_db.

## The documentation

- `docs/install-lfs.md` links the book's sections by number
  (`grep -n /lfs/view/13.1-systemd/ docs/install-lfs.md` lists them). Check the
  numbers as well as the version: sections get renumbered.
- `docs/install-lfs-quick.md`, `docs/lfs.md`, `docs/internals.md`, `README.md`.
- The release notes: the move to the new books, and the packages whose
  commands changed.

## Last

```
./lib/sol-pkg test
./lib/sol-pkg validate
./lib/sol-pkg --db lfs_db validate
./lib/sol-pkg --db lfs_tools_db validate
```

`tests/test_examples.py` checks that the example configurations (`examples/`)
still name packages and options that exist, and that each desktop's plan works
out. After that, plan a whole system against a copy of an installed.json
(`./lib/sol-pkg deps PKG --installed FILE`), to see that the new dependencies
still give a plan.

## Testing an upgrade from the old book

To test installing a fresh system on the old book (with the latest tool code)
and then immediately running `sol-pkg upgrade` to the new book, without
maintaining a second branch or cherry-picking fixes:

- Keep all development (code, docs, new packages, release notes) on the upgrade
  branch.
- Tag a commit that holds the old book's `db/` snapshot, e.g. `test-db-13.1`:

  ```
  git tag -a test-db-13.1 <commit> -m "13.1 package databases snapshot for upgrade testing"
  git push origin test-db-13.1
  ```

- Whenever you want a disposable test branch (`test-13.1`) with the latest code
  and the old book's `db/`, rebuild it from the upgrade branch:

  ```
  git checkout -B test-13.1 <upgrade-branch>
  git rm -rf --quiet db/
  git checkout test-db-13.1 -- db/
  git commit -m "Use 13.1 package databases for upgrade testing"
  git push --force-with-lease origin test-13.1
  git checkout <upgrade-branch>
  ```

  `git rm -rf --quiet db/` is needed so packages added on the upgrade branch
  don't stay behind in `db/`.

- On a build machine, install from `test-13.1` (`git clone -b test-13.1 ...`;
  to update an existing `test-13.1` checkout after a rebuild, use
  `git fetch origin && git reset --hard origin/test-13.1` instead of
  `sol-pkg sync`). Once the old system is built, switch to the upgrade branch
  and upgrade:

  ```
  git fetch origin <upgrade-branch>
  git checkout <upgrade-branch>
  sol-pkg upgrade --dry-run
  sol-pkg upgrade
  ```

- If a test turns up a fix needed only in the old book's `db/`, edit `db/` on
  `test-13.1`, amend its single commit, and move the tag:

  ```
  git add db/
  git commit --amend --no-edit
  git tag -fa test-db-13.1 -m "13.1 package databases snapshot for upgrade testing"
  git push --force-with-lease origin test-13.1
  git push --force origin test-db-13.1
  ```

- Once the upgrade branch is merged into `main` and released, delete `test-13.1`
  (and `test-db-13.1` if no longer needed).
