# LFS chapter 8 (lfs_db)

`db/lfs_db/` holds the base system: LFS chapter 8, one package per section, built
in the chroot after chapter 7. `sol-pkg --db lfs_db ...` (or `SOL_PKG_DB=lfs_db`)
makes every command use it instead of install_db.

Its `settings.json` says what differs from install_db:

- the LFS book (for import and bookdiff);
- the sources in `/sources`, and root as the build user;
- `lfs.toml` as the config file instead of system.toml;
- `"parallel_make": true`: every step gets `MAKEFLAGS` and `TESTSUITEFLAGS` set to
  `-j{build_jobs}`, as the book's chroot command sets them, so test suites
  (`make check`) run in parallel like the builds (`make -j1 check` still wins).

## The packages

They come from the book (`dev/books/lfs-<version>/`, the HTML tarball):

```
sol-pkg --db lfs_db import chapter08     # every package, in the book's order -> dev/drafts/lfs_db/
sol-pkg --db lfs_db bookdiff             # compare with the book
```

- Each package requires the one before it in the book, so a plan for the last
  (`e2fsprogs`) builds the whole chapter in order. Names are the ones base-lfs
  uses (`elfutils` for "Libelf from Elfutils", `flit_core`).
- `sollinux-release` (in `the-end/`) comes after them: LFS 11.1's
  `/etc/lfs-release`, with `/etc/lsb-release` and `/etc/os-release` describing
  SolLinux instead of LFS (config files in `the-end/sollinux-release/etc/`). It
  requires e2fsprogs, so a plan for it builds the whole chapter and writes these
  files last; systemd's tests leave a placeholder `/etc/os-release` before that.
  It isn't in the book, so bookdiff lists it as such.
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
  [lfs.toml.example](../lfs.toml.example)).

## Building chapter 8

In the chroot after chapter 7. Its Python runs the tools; the runner manages
without the ssl, zlib, bz2 and lzma modules.

1. Put the sources from chapter 3 in `/sources`.
2. Copy the sol-pkg directory into the chroot.
3. Copy `lfs.toml.example` to `/etc/sol-pkg/lfs.toml` and fill in `[settings]`.
4. Create the empty `installed.json`, as in
   [First install](../README.md#first-install).
5. Build the chapter:

   ```
   ./lib/sol-pkg --db lfs_db install sollinux-release --with-deps --yes --no-download
   ```

Each package gets its own install record and file list, so BLFS on top of it
(install_db, the same installed.json) starts from a base that the tools know
version by version. After a failure, fix it and continue with
`--with-deps --resume`. At the end, run `passwd root` (and `tzselect` if you
want to choose the timezone interactively) and go on with chapter 9.
