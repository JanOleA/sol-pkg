# LFS: lfs_tools_db and lfs_db

For a whole install from a live system, start with the guides:
[step by step](install-lfs.md) or [quickly](install-lfs-quick.md). This page is
the reference behind them, in the order of an install.

- [The two databases](#the-two-databases)
- [Chapters 5 to 7 (lfs_tools_db)](#chapters-5-to-7-lfs_tools_db)
  - [The settings files](#the-settings-files)
  - [Preparing the host](#preparing-the-host)
  - [sol-pkg lfs start](#sol-pkg-lfs-start)
  - [Chapter 7 in the chroot](#chapter-7-in-the-chroot)
  - [The chroot and the backup](#the-chroot-and-the-backup)
  - [As scripts](#as-scripts)
- [Chapter 8 (lfs_db)](#chapter-8-lfs_db)
  - [The packages](#the-packages)
  - [Building the chapter](#building-the-chapter)
- [BLFS sources for the first boot](#blfs-sources-for-the-first-boot)

## The two databases

LFS is in two package databases of its own, one package per section of the book:

| | `db/lfs_tools_db/` | `db/lfs_db/` |
|---|---|---|
| Holds | the cross toolchain and the temporary tools, chapters 5 to 7 | the base system, chapter 8, and the release files of 11.1 |
| Runs | on the host; chapter 7's steps through `chroot $LFS` | in the chroot, by the sol-pkg installed there |
| Build user | lfs (chapters 5 and 6), root (chapter 7) | root |
| Sources | `$LFS/sources` | `/sources`, the same directory seen from the chroot |
| Install records | `$LFS/sources/.sol-pkg-tools/` | `/var/lib/sol-pkg/`, the finished system's |
| File lists | no | yes |

`sol-pkg --db lfs_db ...` (or `SOL_PKG_DB=lfs_db`) makes every command use that
database instead of install_db. Each one's `settings.json` says what differs from
install_db:

- the LFS book and its chapters (`"chapters": ["chapter08"]`), for import,
  bookdiff and `sol-pkg book`: `glibc` is chapter 8's in lfs_db, and chapter 5's
  in lfs_tools_db;
- the sources directory and the build user, as in the table;
- `lfs.toml` as the config file instead of system.toml;
- `"parallel_make": true`: every step gets `MAKEFLAGS` and `TESTSUITEFLAGS` set to
  `-j{build_jobs}`, as the book's chroot command sets them, so test suites
  (`make check`) run in parallel like the builds (`make -j1 check` still wins).

## Chapters 5 to 7 (lfs_tools_db)

The packages come from the book's chapters 5, 6 and 7:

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
  chroot](#chapter-7-in-the-chroot). These chapters have no tests.
- Names are the page names: `binutils-pass1`, `gcc-pass2`, `linux-headers`,
  `gcc-libstdc++`, `Python`. They only need to be unique in this database.
- The pages that set up the chroot are packages without sources, at the book's
  version: `changingowner`, `creatingdirs`, `createfiles` (its `/etc/passwd` and
  `/etc/group` as config files) and `cleanup` (only "Cleaning"). `kernfs` and
  `chroot` (mounting the virtual file systems and entering the chroot), and the
  backup, are not packages: `sol-pkg lfs mount|chroot|umount|backup` does them
  (see [The chroot and the backup](#the-chroot-and-the-backup)).

The settings only this database has (`sol-pkg --db lfs_tools_db settings` shows
them all):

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

The sanity checks after chapter 5's glibc (and chapter 8's gcc) fail the build
when their output differs from what the book shows, instead of leaving you to
compare it by eye.

### The settings files

On the host, keep sol-pkg.toml, lfs.toml and lfs-host.toml on the LFS partition,
in `$LFS/etc/sol-pkg/`. There they outlast a live ISO's reboot, and are already
in place in the chroot:

```
export SOL_PKG_SETTINGS=$LFS/etc/sol-pkg/sol-pkg.toml
sol-pkg --db lfs_tools_db install gcc-pass2 --with-deps   # chapters 5 and 6
```

- `sol-pkg.toml` only needs `sbu_minutes`, and `lfs_dir` in `[db.lfs_tools_db]`
  if LFS isn't at `/mnt/lfs`. Leave `default_db` alone, so it is right for the
  finished system too.
- `lfs.toml` has the choices and `[settings]` for chapter 8 (start from
  [lfs.toml.example](../lfs.toml.example)).
- `lfs-host.toml` has the settings of `sol-pkg lfs` (start from
  [lfs-host.toml.example](../lfs-host.toml.example)). It is found like lfs.toml:
  next to sol-pkg.toml first. `--config FILE` uses another one.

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
10. The BLFS sources for the first boot, if `firstboot` is set (see
    [below](#blfs-sources-for-the-first-boot)).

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

### sol-pkg lfs start

`sol-pkg lfs start` (lib/lfs_start.py) does everything up to chapter 5 from the
Arch live system, once the partitions exist. `--dry-run` asks the same questions
and only shows what it would do, and the files it would write.

First it asks:

- which partitions to use: the one for LFS, the EFI system partition (UEFI) and
  where to mount it, and optionally swap and a separate `/home`. For the EFI
  partition it suggests the book's `/boot/efi`, or `/boot` if it has another
  system's kernels on it (a dual boot that shares it);
- what the settings files need: the desktop for later, your login, the host name,
  time zone, keymap, locale, paper size, wifi and the BLFS tests. If the data
  partition has the files in `machine/`, it can use those as they are.

Then, after one last look at what it will do, it:

1. formats the partitions that have no file system, and those you said to;
2. mounts the LFS partition;
3. copies sol-pkg to `$LFS/sources/sol-pkg`, and writes a
   `/usr/local/bin/sol-pkg` that runs that copy with the settings below;
4. writes the settings files, made from [examples/](../examples/README.md), to
   `$LFS/etc/sol-pkg/` (and, if you like, to `machine/` for the next time), with
   an `fstab` for chapter 10;
5. writes `/root/lfs-env.sh` (`LFS`, `SOL_PKG_SETTINGS` and the umask), which new
   shells source;
6. runs `sol-pkg lfs prepare`, and copies the data partition's `firmware/`, if
   there is one, to `$LFS/usr/lib/firmware`.

After a reboot of the live system, run it again. It finds the build on the
partition, and only mounts, links and prepares again; the settings stay as they
are. The copy of sol-pkg is replaced if the data partition's is newer: a higher
version, or files changed since, such as a fix you put there. There are two
exceptions:

- while an install runs from the copy (a runner lock is held), it is kept;
- if builds are waiting for `--resume` and the newer sol-pkg changes their package
  files, it names them and asks first. `--resume` refuses a build whose number of
  steps changed, so that build would have to start over. Answer no to keep the
  copy until they are finished, then run `lfs start` again.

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
everything in `$LFS`. The commands, and what to unmount first, are in
[install-lfs.md 7.4](install-lfs.md#74-cleaning-up-and-saving-the-temporary-system).

### As scripts

The chapters can also be written as scripts to run by hand, one per package, in
the style of hand-written notes (see
[Steps as a script](using.md#steps-as-a-script)):

```
sol-pkg --db lfs_tools_db steps cleanup --with-deps --script-dir $LFS/scripts
```

Those of chapters 5 and 6 run on the host as lfs, and `changingowner`'s as root
with `LFS` set. The rest of chapter 7's are for inside the chroot
(`sol-pkg lfs chroot`), where they are `/scripts/NN-PKG.sh`: they run as root,
with their sources in `/sources`, and stop when run outside a chroot.

## Chapter 8 (lfs_db)

### The packages

They come from the book (`dev/books/lfs-<version>/`, the HTML tarball):

```
sol-pkg --db lfs_db import chapter08     # every package, in the book's order -> dev/drafts/lfs_db/
sol-pkg --db lfs_db bookdiff             # compare with the book
```

- Each package requires the one before it in the book, so a plan for the last
  (`e2fsprogs`) builds the whole chapter in order. Names are the ones base-lfs
  uses (`elfutils` for "Libelf from Elfutils", `flit_core`).
- The release files of 11.1 come after them, from `sol-release` or `lfs-release`
  in `the-end/`; [install-lfs.md 8.2](install-lfs.md#82-build-the-chapter)
  compares the two. Both require e2fsprogs, so a plan for either builds the whole
  chapter and writes these files last; systemd's tests leave a placeholder
  `/etc/os-release` before that. They aren't in the book's chapter 8, so bookdiff
  lists them as such.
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

### Building the chapter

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

## BLFS sources for the first boot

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
name resolution, so copy the live system's `/etc/resolv.conf` in first, and
remove it again before the first boot
([install-lfs.md 9](install-lfs.md#9-the-first-blfs-packages) says why). Or
install make-ca on the first boot, once there is network; its sources are there
already. With make-ca's certificates, sol-pkg downloads everything else itself.
