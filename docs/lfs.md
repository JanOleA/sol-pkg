# LFS: lfs_db and lfs_tools_db

For a whole install from a live system, start with the guides:
[step by step](install-lfs.md) or [quickly](install-lfs-quick.md). This page is
the reference behind them.

`db/lfs_db/` holds the base system: LFS chapter 8, one package per section, built
in the chroot after chapter 7. `sol-pkg --db lfs_db ...` (or `SOL_PKG_DB=lfs_db`)
makes every command use it instead of install_db. Chapters 5 to 7 are in
`db/lfs_tools_db/` ([below](#chapters-5-to-7-lfs_tools_db)).

Its `settings.json` says what differs from install_db:

- the LFS book and its chapter (`"chapters": ["chapter08"]`), for import, bookdiff
  and `sol-pkg book`: `glibc` is chapter 8's glibc, not chapter 5's;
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
- The release files of LFS 11.1 come after them, from one of two packages in
  `the-end/`, as you choose (install-lfs.md 8.2):
  - `sol-release`: `/etc/lfs-release` as the book has it, with
    `/etc/lsb-release` and `/etc/os-release` describing Sol instead of LFS
    (config files in `the-end/sol-release/etc/`);
  - `lfs-release`: the book's three files, describing Linux From Scratch, with
    the codename the book leaves to you from the `release_codename` setting.

  Both require e2fsprogs, so a plan for either builds the whole chapter and
  writes these files last; systemd's tests leave a placeholder `/etc/os-release`
  before that. They aren't in the book's chapter 8, so bookdiff lists them as
  such. In install_db, appstream (the system's metainfo) and efibootmgr (its
  folder on the EFI system partition) use Sol's names when sol-release is
  installed, and the book's otherwise.
- Sources come from the book's `wget-list-systemd` and `md5sums`: the package's
  tarball, and every listed file its commands use (patches, tzdata, the systemd
  man pages; documentation tarballs only with `docs`).
- Every step is `root:`. Test steps are `may-fail`: the run goes on and the
  summary lists what failed. The test suites the book calls critical (glibc,
  binutils, gcc, gmp, mpfr) always run (`[critical]`, not `[test]`, so
  `--skip-tests` keeps them) and are `may-fail` too, with a note to look at their
  results. Their failures count as a test's, so an upgrade's stale report and
  rebuild marks work as after a clean build.
- `passwd root` and `tzselect` ask questions, so they become notes; `exec
  /usr/bin/bash --login` is left out (each step is a new shell anyway).
- The book's choices are options (GRUB's `bios`/`efi64`/`efi32`, glibc's
  `all-locales`, shadow's `no-mail-spool`, ...), and what it leaves to you is a
  setting: `{setting:timezone}`, `{setting:extra_locales}`, `{setting:paper}`.
  `lfs.toml` sets them for this system (in `/etc/sol-pkg/`, from
  [lfs.toml.example](../lfs.toml.example)).

## Building chapter 8

In the chroot after chapter 7. Its Python runs the tools; the runner manages
without the ssl, zlib, bz2 and lzma modules. [install-lfs.md
8](install-lfs.md#8-the-base-system-chapter-8) has the commands; in short:

1. The sources from chapter 3 are in `/sources` (`sol-pkg lfs prepare` puts
   them there).
2. From the host, install sol-pkg into the new system
   (`DESTDIR=$LFS $LFS/sources/sol-pkg/install.sh`), and create its empty
   `installed.json` in `$LFS/var/lib/sol-pkg/`, as in
   [First install](../README.md#first-install).
3. `/etc/sol-pkg/lfs.toml`, from `lfs.toml.example`, with its `[settings]`
   filled in.
4. In the chroot (`sol-pkg lfs chroot`), build the chapter:

   ```
   sol-pkg --db lfs_db install sol-release --with-deps --yes --no-download
   ```

   (or `lfs-release`, with `release_codename` in `[settings]`)

Each package gets its own install record and file list, so BLFS on top of it
(install_db, the same installed.json) starts from a base that the tools know
version by version. After a failure, fix it and continue with
`--with-deps --resume`. At the end, run `passwd root` (and `tzselect` if you
want to choose the timezone interactively) and go on with chapter 9.

## Chapters 5 to 7 (lfs_tools_db)

`db/lfs_tools_db/` holds the cross toolchain and the temporary tools, LFS
chapters 5 to 7, as package files like lfs_db's. Its `settings.json` names the
LFS book and `"chapters": ["chapter05", "chapter06", "chapter07"]`, so a page
name means the page in those chapters (`glibc` is chapter 5's, `gcc-pass1`), the
lfs user as the build user and `/mnt/lfs/sources` as the sources.

```
sol-pkg --db lfs_tools_db import chapter05 chapter06 chapter07   # -> dev/drafts/lfs_tools_db/
sol-pkg --db lfs_tools_db bookdiff
```

- binutils-pass1 builds with one job (`"max_build_jobs": 1`, in scripts too): the
  book's SBU is its build time on one core, so `sol-pkg --db lfs_tools_db info
  binutils-pass1` shows this machine's `sbu_minutes`.
- The chain runs across the chapters: m4 (chapter 6) requires gcc-libstdc++
  (chapter 5), and `cleanup` at the end requires everything before it.
- Chapters 5 and 6 are `user:` steps (the lfs user, on the host), chapter 7
  `root:` steps. Chapter 7's packages have `"chroot": true`, apart from
  `changingowner` (on the host: it needs `$LFS`); see [Chapter 7 in the
  chroot](#chapter-7-in-the-chroot). Tests are not
  `may-fail` here; these chapters have none.
- Names are the page names: `binutils-pass1`, `gcc-pass2`, `linux-headers`,
  `gcc-libstdc++`, `Python`. They only need to be unique in this database.
- The pages that set up the chroot are packages without sources, at the book's
  version: `changingowner`, `creatingdirs`, `createfiles` (its `/etc/passwd` and
  `/etc/group` as config files) and `cleanup` (only "Cleaning"). `kernfs` and
  `chroot` (mounting the virtual file systems and entering the chroot), and the
  backup, are not packages: `sol-pkg lfs mount|chroot|umount|backup` does them
  (see [The chroot and the backup](#the-chroot-and-the-backup)).

Its settings (`sol-pkg --db lfs_tools_db settings` shows them):

- `lfs_dir` (`/mnt/lfs`): every step gets it as `LFS`, and the paths below
  follow it. On another partition, set `lfs_dir` in `[db.lfs_tools_db]` of
  sol-pkg.toml.
- `sources_dir`: `$LFS/sources`, as in the book.
- `state_dir`: its own install records in `$LFS/sources/.sol-pkg-tools/`, on the
  LFS partition, so they outlast a live ISO's reboot. They are kept apart from
  chapter 8's records: its glibc, bash and perl are not chapter 8's.
  `sol-pkg lfs prepare` creates the empty `installed.json` there.
- `profile`: [profile.sh](../db/lfs_tools_db/profile.sh), the lfs user's
  `.bashrc` from chapter 4 (`LFS_TGT`, `PATH` with `$LFS/tools/bin` first,
  `CONFIG_SITE`, `LC_ALL=POSIX`), sourced by every step instead of the host's
  `/etc/profile`.
- `file_lists = false`: no file lists. The temporary tools are replaced in
  chapter 8, and a scan from the host would cover the host.
- `config`: `lfs.toml`, as for lfs_db.

The sanity checks after chapter 5's glibc (and chapter 8's gcc) fail the build
when their output differs from what the book shows, instead of leaving you to
compare it by eye.

### Preparing the host

`sol-pkg lfs prepare` (lib/lfs_host.py, as root) does the book's chapters 2 to 4
on the host once `$LFS` is mounted; `sol-pkg lfs check` says what it would do and
changes nothing. Partitioning, mkfs, mounting, `passwd lfs` and the kernel stay
yours. It is meant for the Arch live ISO, and safe to run again after every boot:
each task is skipped when it's done.

1. `$LFS` (lfs_tools_db's `lfs_dir`): a mount point, not `/`, root's with mode 755
   (2.7; it fixes that), not mounted nosuid/nodev/noexec, with room to spare.
2. The live ISO's overlay remounted at `cowspace`, if set.
3. `/etc/bash.bashrc` moved aside (4.4).
4. The book's `version-check.sh` (2.2, kept in db/lfs_tools_db/): if it finds
   errors, pacman installs `host_packages` and it runs again. The live ISO has
   no package databases, so it fetches them (`pacman -Sy`), and updates
   `archlinux-keyring` first: an older ISO's keyring lacks newer packagers' keys.
5. The `lfs` user and group with the fixed `lfs_uid` (4.3), and its
   `.bash_profile` and `.bashrc` (4.4): lfs_tools_db's profile.sh with `LFS` set,
   and `MAKEFLAGS`.
6. `$LFS`'s layout (4.2), owned by lfs (4.3), until chapter 7's `changingowner`
   is recorded: from then on it stays root's.
7. `$LFS/sources`, writable by all and sticky (3.1).
8. The sources of lfs_tools_db and lfs_db, checked against their md5 sums;
   missing or wrong ones are copied from `sources_from` (the right ones only),
   or else downloaded (3.1's `wget --input-file`). Chapter 8 needs them all
   there: the chroot's Python can't download.
9. lfs_tools_db's empty `installed.json`.
10. The BLFS sources for the first boot, if `firstboot` is set (see below).

Its settings are in `lfs-host.toml` (start from
[lfs-host.toml.example](../lfs-host.toml.example)), found like lfs.toml: next to
sol-pkg.toml first. With `--config FILE`, another one.

```
mount /dev/<xxx> /mnt/lfs                  # yours: partition, mkfs, mount (2.4 to 2.7)
mount /dev/disk/by-label/lfsdata /mnt/usb  # the sources (install-lfs.md 1.3)
export SOL_PKG_SETTINGS=/mnt/lfs/etc/sol-pkg/sol-pkg.toml
sol-pkg lfs check                          # what prepare would do
sol-pkg lfs prepare                        # do it
```

After a reboot of the live system: mount, `sol-pkg lfs prepare` again (it brings
back the lfs user, its files and `/etc/bash.bashrc` moved aside, and the
overlay), then go on where you were.

`sol-pkg lfs start` (lib/lfs_start.py) does all of this from the Arch live system
in one go, once the partitions exist: it asks which to use (LFS, the EFI system
partition and its mount point, swap, `/home`) and for the settings files, or takes those in the data
partition's `machine/`; it formats what has no file system (and what you say
to), mounts the LFS partition, copies sol-pkg onto it, writes the settings
(made from examples/) and `etc/sol-pkg/fstab` for chapter 10, puts a
`/usr/local/bin/sol-pkg` that runs the copy with those settings, writes
`/root/lfs-env.sh`, and runs `prepare`. After a reboot it finds the build on
the partition and only mounts, links and prepares again; it replaces the copy
of sol-pkg if the data partition's is newer (a higher version, or files changed
since, as a fix put there), and keeps it otherwise. It also keeps it while an
install runs from it (a runner lock is held), and asks first (no: keep it) when
builds waiting for `--resume` have package files the newer one changes. `--dry-run` asks and
shows what it would do. install-lfs.md 2.2 has more.

### Chapter 7 in the chroot

A package with `"chroot": true` is built by the runner on the host, as for
chapters 5 and 6, but each of its steps runs in the chroot:
`chroot $LFS /bin/bash STEP`, as root, with the book's environment (7.4: `HOME=/root`,
`PATH=/usr/bin:/usr/sbin`, `TERM`, `MAKEFLAGS`/`TESTSUITEFLAGS` with
`parallel_make`; no `LFS`, no profile.sh, no host locale).

- Before the first step it mounts the virtual file systems (7.3) that aren't
  mounted yet, as `sol-pkg lfs mount` does, and they stay mounted. It refuses while
  `$LFS/usr` is still lfs's (`changingowner` first) or `$LFS/usr/bin/bash` is
  missing.
- The runner stays outside: it downloads and unpacks into `$LFS/sources`, keeps
  its build state in `$LFS/sources/.state` and its records and logs where they
  are, and hands the steps the chroot's view of those paths (`/sources/...`).
  `sources_dir` has to be in `lfs_dir`.
- There is no build user in the chroot: the steps, and the source trees, are
  root's. A `user:` step or `$LFS` in such a package is a validation error.
- Config files go into `$LFS` (createfiles' `/etc/passwd` is `$LFS/etc/passwd`).
- No file list, even with `file_lists = true`: the scan would look at the host.

```
sol-pkg --db lfs_tools_db install cleanup --with-deps   # chapter 7 (and the rest of 5 and 6)
```

As scripts (`--script`), they are written for inside the chroot: as root, their
sources in `/sources`, and they stop when run outside a chroot.

### BLFS sources for the first boot

In the chroot after chapter 8, sol-pkg can't download: Python has `ssl` by then,
but there are no CA certificates (make-ca) and no name resolution. Packages built
there before the first boot (wifi, efibootmgr, make-ca itself) need their sources
brought along. `firstboot` in lfs-host.toml names a package list, as for `@FILE`
(relative: next to lfs-host.toml), and `blfs_sources_from` where a copy of its
sources is, if there is one:

```
firstboot = "firstboot.txt"                     # e.g. efibootmgr libnl wpa_supplicant iw make-ca
blfs_sources_from = "/mnt/usb/blfs_sources"
```

`prepare` plans the list as `sol-pkg install @firstboot.txt --with-deps` will in
the chroot: with the finished system's settings (sol-pkg.toml's default
database, system.toml) and its install records in `$LFS`, if there are any yet
(the LFS packages aren't in install_db, so they never enter the plan). The
sources that plan needs go into that database's `sources_dir` inside `$LFS`
(`$LFS/blfs_sources`), copied or downloaded as the LFS sources are. One that
can't be had is only a warning. For a copy on other media, a machine with network
fetches them into its sources directory with:

```
sol-pkg download @firstboot.txt --with-deps     # no install records needed
```

Then, in the chroot after chapter 8:

```
sol-pkg install @/etc/sol-pkg/firstboot.txt --with-deps
```

make-ca's `make-ca -g` downloads Mozilla's certificates itself (over TLS, checked
against a root that comes with make-ca). The chroot has the host's network but no
name resolution: copy the live system's in first (`cp -L /etc/resolv.conf
$LFS/etc/`), or install make-ca on the first boot once there is network; its
sources are there already. Remove the copy again before the first boot: with
systemd-resolved (LFS's default), `/etc/resolv.conf` should be the link
resolved makes when there is none, and a leftover copy takes its place.
Chapter 8's Python has `ssl` (OpenSSL comes before it); with make-ca's
certificates, sol-pkg downloads everything else itself.

### The chroot and the backup

After chapter 7's `changingowner`, as root on the host:

```
sol-pkg lfs chroot                         # mount (7.3) and enter the chroot (7.4)
sol-pkg lfs chroot /bin/bash -c '...'      # or run one command in it
sol-pkg lfs mount                          # only mount (7.3)
sol-pkg lfs umount                         # unmount again (7.15.2)
sol-pkg lfs backup [FILE] [--force]        # unmount and pack $LFS (7.15.2)
```

- `mount` mounts what isn't mounted yet: `dev` (bind), `dev/pts`, `proc`, `sys`,
  `run`, and `dev/shm` as the book says (a tmpfs, or the directory its symlink
  names). It refuses while `$LFS/usr` still belongs to lfs: `changingowner` comes
  first. Running it twice is harmless, and the runner does it by itself before a
  chapter 7 package's steps.
- `chroot` mounts them first, then enters with the book's environment (`env -i`,
  `HOME=/root`, `TERM`, the `(lfs chroot)` prompt, `PATH=/usr/bin:/usr/sbin`,
  `MAKEFLAGS` and `TESTSUITEFLAGS` with the host's core count) and
  `/bin/bash --login`. Leaving the shell leaves the file systems mounted, so
  `chroot` again goes straight back in.
- `umount` unmounts them in the reverse order; if one is busy, a shell (or a
  process) is still in the chroot.
- `backup` writes `lfs-temp-tools-VERSION-systemd.tar.xz` (VERSION is the book's,
  from `cleanup`) into `backup_dir` of lfs-host.toml, or FILE. It unmounts first,
  as the book does, and packs `$LFS` with `tar -cJpf` (xz on every core), into a
  `.part` file that is renamed when tar succeeds. It refuses a FILE inside `$LFS`,
  one that exists (without `--force`) and less than 1 GB free, and warns when
  `cleanup` (7.15.1) isn't recorded yet.

Restoring is left to you, as in the book's 7.15.3, because it starts by deleting
everything in `$LFS`:

```
cd $LFS
rm -rf ./*
tar -xpf /mnt/usb/backup/lfs-temp-tools-13.1-systemd.tar.xz
```

### The settings file

On the host, keep sol-pkg.toml (and lfs.toml and lfs-host.toml) on the LFS
partition, where they outlast a live ISO's reboot and are already in place in the
chroot:

```
export SOL_PKG_SETTINGS=$LFS/etc/sol-pkg/sol-pkg.toml
sol-pkg --db lfs_tools_db install gcc-pass2 --with-deps   # chapters 5 and 6
```

It only needs `sbu_minutes`, and `lfs_dir` in `[db.lfs_tools_db]` if LFS isn't
at `/mnt/lfs`; leave `default_db` alone, so it is right for the finished system too.

The chapters as scripts to run by hand, one per package, in the style of
hand-written notes (see [Steps as a script](using.md#steps-as-a-script)):

```
sol-pkg --db lfs_tools_db steps cleanup --with-deps --script-dir $LFS/scripts
```

Chapters 5 and 6's run on the host as lfs (`changingowner`'s as root, with
`LFS` set); the rest of chapter 7's in `sol-pkg lfs chroot`, where they are
`/scripts/NN-PKG.sh`.
