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

`sol-pkg --db lfs_db ...` (or `SOL_PKG_DB=lfs_db`) makes every command use that database
instead of install_db. Each one's `settings.json` sets what differs from install_db: the
sources directory and build user above, and

- the LFS book and its chapters, for import, bookdiff and `sol-pkg book`. `glibc` is
  chapter 8's in lfs_db, and chapter 5's in lfs_tools_db;
- `lfs.toml` as the config file instead of system.toml;
- `parallel_make`, so test suites run in parallel like the builds.

## Chapters 5 to 7 (lfs_tools_db)

One package per page, under the page's name: `binutils-pass1`, `gcc-pass2`,
`linux-headers`. They form one chain across the chapters, so a plan for the last one,
`cleanup`, builds everything. These chapters have no tests.

- Chapters 5 and 6 are `user:` steps (the lfs user, on the host). Chapter 7's are `root:`
  steps, run in the chroot, except `changingowner`'s.
- The pages that set up the chroot are packages without sources: `changingowner`,
  `creatingdirs`, `createfiles` (with `/etc/passwd` and `/etc/group` as config files) and
  `cleanup`. Mounting the virtual file systems, entering the chroot and the backup are
  commands instead: `sol-pkg lfs mount|chroot|umount|backup`
  ([below](#the-chroot-and-the-backup)).
- binutils-pass1 builds with one job, since the book's SBU is its build time on one core:
  the time it takes is this machine's `sbu_minutes`.
- The sanity checks after chapter 5's glibc (and chapter 8's gcc) fail the build when their
  output isn't what the book shows.

The settings of this database (`sol-pkg --db lfs_tools_db settings`):

| setting | value | why |
|---|---|---|
| `lfs_dir` | `/mnt/lfs` | every step gets it as `LFS`, and the paths below follow it |
| `sources_dir` | `$LFS/sources` | as in the book |
| `state_dir` | `$LFS/sources/.sol-pkg-tools/` | its own install records, since its glibc, bash and perl are not chapter 8's; on the LFS partition, so they outlast a live ISO's reboot |
| `profile` | [profile.sh](../db/lfs_tools_db/profile.sh) | the lfs user's `.bashrc` from chapter 4, instead of the host's `/etc/profile` |
| `file_lists` | off | the temporary tools are replaced in chapter 8, and a scan would cover the host |

To draft these packages from the book, or compare them with it:

```
sol-pkg --db lfs_tools_db import chapter05 chapter06 chapter07   # -> dev/drafts/lfs_tools_db/
sol-pkg --db lfs_tools_db bookdiff
```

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

`sol-pkg lfs prepare`, as root, does the book's chapters 2 to 4 on the Arch live system,
once `$LFS` is mounted. `sol-pkg lfs check` says what it would do and changes nothing.
Partitioning, mkfs, mounting, `passwd lfs` and the kernel stay yours. Each task is
skipped when it's done, so run it again after every reboot of the live system. The
tasks:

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

### sol-pkg lfs start

`sol-pkg lfs start` does everything up to chapter 5 from the Arch live system, once the
partitions exist. `--dry-run` asks the same questions, and only shows what it would do
and the files it would write.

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

After a reboot of the live system, run it again. It finds the build on the partition,
and only mounts, links and prepares again; the settings stay as they are.

If the data partition has a newer sol-pkg by then (a higher version, or files changed since,
such as a fix you put there), that replaces the copy on the LFS partition. Not always:

- while an install runs from the copy, it is kept;
- if the newer one changes the package files of builds waiting for `--resume`, it names
  them and asks first, since a build whose number of steps changed has to start over.
  Answer no to keep the copy until they are finished, then run `lfs start` again.

### Chapter 7 in the chroot

A package with `"chroot": true` is built by the runner on the host, but each of its
steps runs in the chroot, as root, with the book's environment (7.4): `chroot $LFS
/bin/bash STEP`.

- The runner mounts the virtual file systems (7.3) before the first step, as `sol-pkg
  lfs mount` does, and they stay mounted. It refuses while `$LFS/usr` is still lfs's
  (`changingowner` first), or if `$LFS/usr/bin/bash` is missing.
- The runner itself stays outside: it downloads and unpacks into `$LFS/sources`, keeps its
  state, records and logs there, and gives the steps the chroot's view of those paths
  (`/sources/...`). So `sources_dir` has to be in `lfs_dir`.
- There is no build user in the chroot: a `user:` step in such a package is a validation
  error, and so is `$LFS`.
- Config files go into `$LFS` (createfiles' `/etc/passwd` is `$LFS/etc/passwd`).
- There is never a file list, whatever `file_lists` says: the scan would look at the host.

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

- **`mount`** mounts what isn't mounted yet of `dev`, `dev/pts`, `proc`, `sys`, `run`
  and `dev/shm`. Running it twice is harmless.
- **`chroot`** mounts them first, then enters with the book's environment, and
  `MAKEFLAGS` and `TESTSUITEFLAGS` for the host's core count. They stay mounted when you
  leave the shell.
- **`umount`** unmounts them in the reverse order. If one is busy, a shell or another
  process is still in the chroot.
- **`backup`** unmounts them too, and packs `$LFS` into FILE, or
  `lfs-temp-tools-VERSION-systemd.tar.xz` in `backup_dir` of lfs-host.toml (VERSION is
  the book's). It refuses a FILE inside `$LFS`, one that exists (without `--force`), and
  less than 1 GB free. It warns if `cleanup` (7.15.1) hasn't run yet.

Restoring is left to you, as in the book's 7.15.3, because it starts by deleting
everything in `$LFS`. The commands, and what to unmount first, are in
[install-lfs.md 7.4](install-lfs.md#74-cleaning-up-and-saving-the-temporary-system).

### As scripts

The chapters can also be written as scripts to run by hand, one per package (see
[Steps as a script](using.md#steps-as-a-script)):

```
sol-pkg --db lfs_tools_db steps cleanup --with-deps --script-dir $LFS/scripts
```

Run chapters 5 and 6's on the host as lfs, and `changingowner`'s as root with `LFS` set.
The rest are for inside the chroot (`sol-pkg lfs chroot`), where they are
`/scripts/NN-PKG.sh`; they stop when run outside one.

## Chapter 8 (lfs_db)

### The packages

- **Order:** each package requires the one before it in the book, so a plan for the last
  (`e2fsprogs`) builds the whole chapter in order.
- **The release files** of 11.1 come after them, from `sol-release` or `lfs-release`,
  which both require e2fsprogs. [install-lfs.md
  8.2](install-lfs.md#82-build-the-chapter) compares the two. They aren't in the book's
  chapter 8, so bookdiff lists them as such.
- **Sources** come from the book's `wget-list-systemd` and `md5sums`: the tarball, and
  every listed file the package's commands use (patches, tzdata; documentation tarballs
  only with `docs`).
- **Tests** are `may-fail`: the run goes on, and the summary lists what failed. The
  suites the book calls critical (glibc, binutils, gcc, gmp, mpfr) are also
  `[critical]`: they run even with `--skip-tests`, and a note says to look at their
  results.
- **Choices:** the book's are options (GRUB's `bios`/`efi64`/`efi32`, glibc's
  `all-locales`, shadow's `no-mail-spool`), and what it leaves to you is a setting
  (`timezone`, `extra_locales`, `paper`). `/etc/sol-pkg/lfs.toml` sets both; start from
  [lfs.toml.example](../lfs.toml.example).
- **Left to you:** `passwd root` and `tzselect` ask questions, so they are notes.

To draft the packages from the book, or compare them with it:

```
sol-pkg --db lfs_db import chapter08     # every package, in the book's order -> dev/drafts/lfs_db/
sol-pkg --db lfs_db bookdiff
```

### Building the chapter

After chapter 7. [install-lfs.md 8](install-lfs.md#8-the-base-system-chapter-8) has each
step; in short:

1. From the host, install sol-pkg into the new system: `DESTDIR=$LFS
   $LFS/sources/sol-pkg/install.sh`.
2. Fill in the `[settings]` of `$LFS/etc/sol-pkg/lfs.toml`.
3. In the chroot (`sol-pkg lfs chroot`), build the chapter. The sources are in
   `/sources` already, from `sol-pkg lfs prepare`:

   ```
   sol-pkg --db lfs_db install sol-release --with-deps --yes --no-download
   ```

   (or `lfs-release`, with `release_codename` in `[settings]`)
4. Run `passwd root`, and go on with chapter 9.

After a failure, fix it and continue with `--with-deps --resume`. Each package gets its
own install record and file list, in the same `installed.json` BLFS uses later.

## BLFS sources for the first boot

In the chroot after chapter 8, sol-pkg can't download: there are no CA certificates
(make-ca) and no name resolution. Packages built there before the first boot (wifi,
efibootmgr, make-ca itself) need their sources brought along. `sol-pkg lfs prepare` does
that, with two keys in lfs-host.toml: `firstboot`, a package list as for `@FILE`
(relative: next to lfs-host.toml), and `blfs_sources_from`, where a copy of its sources
is, if there is one:

```
firstboot = "firstboot.txt"                     # e.g. efibootmgr libnl wpa_supplicant iw make-ca
blfs_sources_from = "/mnt/usb/blfs_sources"
```

It plans the list with the finished system's settings and records, as the install in the
chroot will, and puts the sources the plan needs in `$LFS/blfs_sources`, copied or
downloaded. One that can't be had is only a warning. To make such a copy, on a machine
with network:

```
sol-pkg download @firstboot.txt --with-deps     # no install records needed
```

Then, in the chroot after chapter 8:

```
sol-pkg install @/etc/sol-pkg/firstboot.txt --with-deps
```

make-ca downloads Mozilla's certificates itself, so it needs name resolution: copy the
live system's `/etc/resolv.conf` in first, and remove it again before the first boot
([install-lfs.md 9](install-lfs.md#9-the-first-blfs-packages) says why). Or install
make-ca on the first boot, once there is network. With its certificates, sol-pkg
downloads everything else itself.
