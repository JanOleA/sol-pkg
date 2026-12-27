# Installing LFS with sol-pkg, step by step

This guide installs a complete Linux From Scratch system (13.1-systemd) with
sol-pkg, from an Arch Linux live system, and gets it far enough to boot and to
install the rest from BLFS. Up to chapter 8 it follows
[the book](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/) section by
section: one command per section, so you can stop, look and read the book's
page between them. From chapter 8 on, it builds whole chapters at once.

For the shortest way through, see [the quick guide](install-lfs-quick.md). The
details behind the commands are in [lfs.md](lfs.md).

> **Note:** In the commands, `#` is a root shell on the live system and
> `(lfs chroot) #` a root shell in the chroot. Anything in `<angle brackets>`,
> and every path under `/mnt/usb`, is yours to fill in; see
> [Paths to adjust](#12-paths-to-adjust). Where the way depends on the machine
> (wired or wireless network, UEFI or BIOS), the guide says so; take the parts
> that fit yours.

## Contents

1. [Before you start](#1-before-you-start)
2. [Preparing the live system (chapter 2)](#2-preparing-the-live-system-chapter-2)
3. [sol-pkg on the live system](#3-sol-pkg-on-the-live-system)
4. [The host, the sources and the lfs user (chapters 2 to
   4)](#4-the-host-the-sources-and-the-lfs-user-chapters-2-to-4)
5. [The cross toolchain (chapter 5)](#5-the-cross-toolchain-chapter-5)
6. [Temporary tools (chapter 6)](#6-temporary-tools-chapter-6)
7. [The chroot and more temporary tools (chapter
   7)](#7-the-chroot-and-more-temporary-tools-chapter-7)
8. [The base system (chapter 8)](#8-the-base-system-chapter-8)
9. [The first BLFS packages](#9-the-first-blfs-packages)
10. [System configuration (chapter 9)](#10-system-configuration-chapter-9)
11. [Making the system bootable (chapter 10)](#11-making-the-system-bootable-chapter-10)
12. [Rebooting (chapter 11)](#12-rebooting-chapter-11)
13. [After the first boot](#13-after-the-first-boot)
14. [When something goes wrong](#14-when-something-goes-wrong)

## 1 Before you start

### 1.1 What you need

- **A USB drive** of 8 GB or more, prepared as in
  [1.3](#13-preparing-the-usb-drive). It boots the Arch Linux live system on the
  machine LFS goes on (or on another, with the target disk attached), and has a data
  partition, `lfsdata`, with:
  - `sol-pkg/`: a checkout or an unpacked release of sol-pkg;
  - `machine/`: the machine's settings files ([3.2](#32-the-machines-settings)). You
    can leave it empty: `sol-pkg lfs start` ([2.3](#23-the-short-way-sol-pkg-lfs-start))
    makes them from the questions it asks, and can save them here for the next time;
  - optionally, copies of the sources, to save downloading them on every install:
    `sources/` for LFS (the book's
    [wget-list-systemd](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/wget-list-systemd)),
    and `blfs_sources/` for [the first BLFS packages](#9-the-first-blfs-packages);
  - optionally, room for the backup after chapter 7 (about 1 GB).

  Two separate media (the Arch ISO written to one, the files on another) work
  just as well: mount the one with the files at `/mnt/usb`.
- **Network on the live system**, wired or wireless: for the build tools
  (pacman) and the sources.
- **A partition for LFS**, and an EFI system partition if the machine boots with
  UEFI.
- **Time.** At 3 minutes per SBU: about 1 hour for chapters 5 to 7, and 5 to 6
  hours for chapter 8.

> **Note:** You don't need any sources beforehand: `sol-pkg lfs prepare` downloads
> what isn't on the drive, and checks every file. It fetches everything up front, for
> chapters 5 to 8 and [9](#9-the-first-blfs-packages), since the chroot can't download
> (no CA certificates, no name resolution).

### 1.2 Paths to adjust

| What | Where it's set | In this guide |
|---|---|---|
| The LFS partition | your commands | `/dev/<xxx>`, mounted at `/mnt/lfs` |
| Its mount point, if not `/mnt/lfs` | `lfs_dir` in `[db.lfs_tools_db]` of sol-pkg.toml, and `LFS` | `/mnt/lfs` |
| The USB drive, while you prepare it | your commands in [1.3](#13-preparing-the-usb-drive) | `/dev/<sdX>` |
| Its data partition | its label, given in [1.3](#13-preparing-the-usb-drive) | `/dev/disk/by-label/lfsdata`, mounted at `/mnt/usb` |
| sol-pkg and the machine's files on it | your commands | `/mnt/usb/sol-pkg`, `/mnt/usb/machine` |
| The copy of the LFS sources, if any | `sources_from` in lfs-host.toml | `/mnt/usb/sources` |
| The copy of the first BLFS sources, if any | `blfs_sources_from` in lfs-host.toml | `/mnt/usb/blfs_sources` |
| Where the backup goes, if anywhere | `backup_dir` in lfs-host.toml | `/mnt/usb/backup` |
| The EFI system partition (UEFI) | your commands, `/etc/fstab` | `/dev/<esp>` |
| Firmware the kernel needs, if any | your commands | `/mnt/usb/firmware` |
| The network interface | wired: a `.network` file; wireless: wpa_supplicant's | `<iface>` |

### 1.3 Preparing the USB drive

One drive can both boot the live system and hold the files.
[Ventoy](https://www.ventoy.net/) boots the Arch ISO as a plain file from its own
partition, on legacy BIOS and on UEFI alike, and leaves space at the end of the
drive for a data partition of your own. That partition is ext4, so permissions
and symlinks survive (a git checkout of sol-pkg works as it is), and there's no
4 GB limit on the backup.

Do this as root on any Linux computer. **It erases the whole drive.**

Find the drive, and work out how much to leave for the data partition: all of it
but 4 GiB, which is room for Ventoy and the ISO:

```
# lsblk -o NAME,SIZE,MODEL,TRAN               # the USB drive: TRAN is usb
# echo $(( $(lsblk -bdno SIZE /dev/<sdX>) / 1048576 - 4096 ))
```

That's the size in MiB to reserve: about 26400 for a 32 GB drive, 3500 for an 8 GB
one. The data partition needs about 3 GB for the sources and the backup, and more if
you keep firmware there. Leave Ventoy more than 4 GiB if you want other ISOs too.

Download `ventoy-<version>-linux.tar.gz` from
[Ventoy's releases](https://github.com/ventoy/Ventoy/releases), unpack it, and
install Ventoy with that much space left free at the end (it asks twice before it
erases the drive):

```
# tar -xf ventoy-<version>-linux.tar.gz
# cd ventoy-<version>
# sh Ventoy2Disk.sh -i -r <MiB> /dev/<sdX>
```

Ventoy makes two partitions: 1, labelled `Ventoy`, for the ISOs, and 2, its own
boot partition. Make the data partition in the free space after them, and format
it with the label `lfsdata`:

```
# fdisk /dev/<sdX>                            # n, p, 3, Enter, Enter, w
# mkfs -v -t ext4 -L lfsdata /dev/<sdX>3
```

Copy the Arch ISO onto Ventoy's partition, and sol-pkg and the machine's files
onto the data partition:

```
# mkdir -pv /mnt/ventoy /mnt/usb
# mount -v /dev/disk/by-label/Ventoy /mnt/ventoy
# cp -v archlinux-<YYYY.MM.DD>-x86_64.iso /mnt/ventoy/
# umount -v /mnt/ventoy
# mount -v /dev/disk/by-label/lfsdata /mnt/usb
# mkdir -pv /mnt/usb/{machine,sources,blfs_sources,backup,firmware}
# git clone <sol-pkg repository> /mnt/usb/sol-pkg    # or unpack a release there
# cp -v <the machine's files> /mnt/usb/machine/
# cp -rv <the machine's firmware>/. /mnt/usb/firmware/  # if any, laid out as under /lib/firmware
```

Optionally, put the LFS sources there too, as the book's
[3.1](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter03/introduction.html)
downloads them; otherwise `sol-pkg lfs prepare` downloads them on the live system
([4](#4-the-host-the-sources-and-the-lfs-user-chapters-2-to-4)):

```
# wget --input-file=https://www.linuxfromscratch.org/lfs/view/13.1-systemd/wget-list-systemd \
       --continue --directory-prefix=/mnt/usb/sources
# umount -v /mnt/usb
```

> **Note:** Turn Secure Boot off in the firmware settings: the Arch ISO doesn't
> support it. To update Ventoy later, use `Ventoy2Disk.sh -u`, which leaves the
> data partition alone; `-i` again would erase it. A newer Arch ISO only needs
> copying onto the `Ventoy` partition (delete the old one).

## 2 Preparing the live system (chapter 2)

Boot the live system ([2.1](#21-boot-the-live-system)) and partition the disk
([2.2](#22-partition-the-disk)). From there, there are two ways to chapter 5:

- **The short way:** `sol-pkg lfs start`
  ([2.3](#23-the-short-way-sol-pkg-lfs-start)) asks a few questions and does the
  rest of this section, and 3 and 4.
- **By hand:** skip 2.3, and go through [2.4](#24-format-and-mount-the-partition)
  to [4](#4-the-host-the-sources-and-the-lfs-user-chapters-2-to-4) one command at
  a time.

### 2.1 Boot the live system

Boot from the USB drive and pick the Arch ISO in Ventoy's menu (in normal mode,
if it asks). Its writable overlay is only 256 MB, which is too
small for the build tools that come later. Either boot it with
`cow_spacesize=8G` added to the kernel command line, or set `cowspace = "8G"` in
lfs-host.toml and let sol-pkg enlarge it.

Connect to the network, as the [Arch installation
guide](https://wiki.archlinux.org/title/Installation_guide#Connect_to_the_internet)
describes. A wired connection works by itself; for wireless, use `iwctl`:

```
# iwctl station <wlan0> connect <SSID>
# ping -c 3 archlinux.org
```

### 2.2 Partition the disk

Partitioning is left to you
([2.4](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter02/creatingpartition.html)):
a partition for LFS, the EFI system partition if the machine boots with UEFI, and swap
and a separate `/home` if you like.

```
# fdisk /dev/<disk>
```

### 2.3 The short way: sol-pkg lfs start

```
# mount --mkdir LABEL=lfsdata /mnt/usb
# /mnt/usb/sol-pkg/lib/sol-pkg lfs start
```

It asks which partitions to use, and what the settings files need (or uses those in
`/mnt/usb/machine/` as they are), and shows what it will do before it changes anything.
Then it:

- formats the partitions that have no file system yet, and those you said to;
- mounts the LFS partition, and copies sol-pkg and the settings onto it;
- writes an fstab for [11.1](#111-fstab);
- runs `sol-pkg lfs prepare`
  ([4](#4-the-host-the-sources-and-the-lfs-user-chapters-2-to-4)).

`--dry-run` asks the same and only shows what it would do.
[lfs.md](lfs.md#sol-pkg-lfs-start) has the details.

When it's done, set this shell up for chapters 5 to 7:

```
# . /root/lfs-env.sh                     # LFS, SOL_PKG_SETTINGS, umask: new shells have them
# export SOL_PKG_DB=lfs_tools_db         # chapters 5 to 7's packages: new shells don't
```

Then go on with [5](#5-the-cross-toolchain-chapter-5).

### 2.4 Format and mount the partition

Make the file system
([2.5](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter02/creatingfilesystem.html)),
set `LFS` and the umask, and mount the partition
([2.6](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter02/aboutlfs.html),
[2.7](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter02/mounting.html)):

```
# mkfs -v -t ext4 /dev/<xxx>
# export LFS=/mnt/lfs
# umask 022
# mkdir -pv $LFS
# mount -v -t ext4 /dev/<xxx> $LFS
```

> **Note:** Leave the ownership and mode of `$LFS` to sol-pkg: `sol-pkg lfs
> prepare` makes it root's with mode 755, as 2.7 asks.

### 2.5 Mount the data partition

The label saves working out which `/dev/sdX` the drive is on this machine:

```
# mkdir -pv /mnt/usb
# mount -v /dev/disk/by-label/lfsdata /mnt/usb
```

## 3 sol-pkg on the live system

### 3.1 The tool

Copy sol-pkg onto the LFS partition, where it outlasts a reboot of the live
system and is at `/sources/sol-pkg` in the chroot later, and put it in the
`PATH`. The copy is root's, whoever owned the files on the drive:

```
# mkdir -pv $LFS/sources
# cp -a --no-preserve=ownership /mnt/usb/sol-pkg $LFS/sources/
# ln -sfv $LFS/sources/sol-pkg/lib/sol-pkg /usr/local/bin/sol-pkg
```

The live system's Python runs it; it needs nothing else.

### 3.2 The machine's settings

The settings go on the LFS partition too, in `$LFS/etc/sol-pkg/`, which is
`/etc/sol-pkg/` in the chroot and on the finished system:

```
# mkdir -pv $LFS/etc/sol-pkg
# cp -v /mnt/usb/machine/{sol-pkg.toml,lfs.toml,system.toml,lfs-host.toml,firstboot.txt,packages.txt} $LFS/etc/sol-pkg/
# export SOL_PKG_SETTINGS=$LFS/etc/sol-pkg/sol-pkg.toml
```

| File | Used by | For |
|---|---|---|
| `sol-pkg.toml` | everything | `sbu_minutes`, `parallel_make`, and `lfs_dir` if `$LFS` isn't `/mnt/lfs` |
| `lfs-host.toml` | `sol-pkg lfs` | the live system: lfs's uid, host packages, the overlay, where copies of the sources are, where the backup goes |
| `lfs.toml` | chapter 8 (lfs_db) | the book's choices and settings: timezone, locales, GRUB for UEFI or BIOS |
| `system.toml` | BLFS (install_db) | which optional dependencies and options to build with |
| `firstboot.txt` | `sol-pkg lfs prepare`, then you | the BLFS packages to build in the chroot (see [9](#9-the-first-blfs-packages)) |
| `packages.txt` | you | everything else, after the first boot |

See [lfs-host.toml.example](../lfs-host.toml.example) and
[lfs.toml.example](../lfs.toml.example) for what they can hold.
[examples/](../examples/README.md) has a complete set of these files for a
minimal GNOME, Plasma, Xfce or LXQt desktop, to start from.

### 3.3 Check the settings

Chapters 5 to 7 are in their own package database, `lfs_tools_db`. Set it for
this shell, so the commands below are short:

```
# export SOL_PKG_DB=lfs_tools_db
# sol-pkg settings
```

`settings` shows each setting and where it comes from. Check that `lfs_dir` is
`/mnt/lfs`, `sources_dir` `/mnt/lfs/sources`, and `config` the `lfs.toml` in
`$LFS/etc/sol-pkg/`.

> **Tip:** Each new shell needs these settings again. Put them in a file on the
> medium, and `source` it there:
>
> ```
> export LFS=/mnt/lfs
> export SOL_PKG_SETTINGS=$LFS/etc/sol-pkg/sol-pkg.toml
> export SOL_PKG_DB=lfs_tools_db
> umask 022
> ```

## 4 The host, the sources and the lfs user (chapters 2 to 4)

`sol-pkg lfs prepare` does what the book asks of the host before chapter 5.
First see what it would do; this changes nothing:

```
# sol-pkg lfs check
```

Then let it:

```
# sol-pkg lfs prepare
```

| Task | Book |
|---|---|
| `$LFS` is a mount point, root's with mode 755, without nosuid/nodev/noexec, with room | [2.7](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter02/mounting.html) |
| The live system's overlay is enlarged (`cowspace`) | |
| `/etc/bash.bashrc` is moved aside | [4.4](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter04/settingenvironment.html) |
| The book's `version-check.sh`; if it finds errors, pacman installs `host_packages` (with `-Sy`, `archlinux-keyring` first) | [2.2](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter02/hostreqs.html) |
| The `lfs` user and group with a fixed uid, its `.bash_profile` and `.bashrc` | [4.3](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter04/addinguser.html), [4.4](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter04/settingenvironment.html) |
| `$LFS`'s directories, owned by lfs | [4.2](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter04/creatingminlayout.html), [4.3](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter04/addinguser.html) |
| `$LFS/sources`, writable by all and sticky | [3.1](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter03/introduction.html) |
| The LFS sources: copied from `sources_from` or downloaded, and checked against the book's md5 sums | [3.2](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter03/packages.html), [3.3](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter03/patches.html) |
| The install records for chapters 5 to 7 | |
| The sources for [9](#9-the-first-blfs-packages): copied from `blfs_sources_from` or downloaded, into `$LFS/blfs_sources` | |

Each task is skipped when it's already done, so `prepare` is safe to run again,
and it has to be after every reboot of the live system (see
[14.2](#142-the-live-system-rebooted)).

> **Note:** The lfs user needs no password: sol-pkg runs its steps for it. Give it
> one with `passwd lfs` only if you want to log in as lfs yourself.

## 5 The cross toolchain (chapter 5)

From here on, sol-pkg builds the book's packages, one command per section. It
runs as root on the live system, and runs the steps of chapters 5 and 6 as the
lfs user, in the environment of 4.4. Each install shows what it runs, keeps a log
of each step, and records the package when it's done.

Before a build, you can see what it will run, with the placeholders filled in:

```
# sol-pkg steps binutils-pass1
```

Then build the chapter, in the book's order:

```
# sol-pkg install binutils-pass1     # 5.2  Binutils, pass 1
# sol-pkg install gcc-pass1          # 5.3  GCC, pass 1
# sol-pkg install linux-headers      # 5.4  Linux API headers
# sol-pkg install glibc              # 5.5  Glibc
# sol-pkg install gcc-libstdc++      # 5.6  Libstdc++
```

- **The SBU.** binutils-pass1 builds with one job, as the book times it: the time
  it takes is one SBU on this machine. Put it (in minutes) in `sbu_minutes` in
  sol-pkg.toml, and the plans' estimates follow. Or set `sbu_minutes = "auto"`,
  and sol-pkg learns it from the builds as they go (see
  [using.md](using.md#settings)).
- **The sanity checks** after glibc (5.5) are part of its steps: the build fails
  when their output isn't what the book shows, so you don't need to compare it by
  eye.

The whole chapter (7 SBU) at once, instead:

```
# sol-pkg install gcc-libstdc++ --with-deps
```

## 6 Temporary tools (chapter 6)

```
# sol-pkg install m4                 # 6.2
# sol-pkg install ncurses            # 6.3
# sol-pkg install bash               # 6.4
# sol-pkg install coreutils          # 6.5
# sol-pkg install diffutils          # 6.6
# sol-pkg install file               # 6.7
# sol-pkg install findutils          # 6.8
# sol-pkg install gawk               # 6.9
# sol-pkg install grep               # 6.10
# sol-pkg install gzip               # 6.11
# sol-pkg install make               # 6.12
# sol-pkg install patch              # 6.13
# sol-pkg install sed                # 6.14
# sol-pkg install tar                # 6.15
# sol-pkg install xz                 # 6.16
# sol-pkg install binutils-pass2     # 6.17 Binutils, pass 2
# sol-pkg install gcc-pass2          # 6.18 GCC, pass 2
```

Or the whole chapter (about 8 SBU): `sol-pkg install gcc-pass2 --with-deps`.

## 7 The chroot and more temporary tools (chapter 7)

### 7.1 Changing ownership

[7.2](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter07/changingowner.html)
gives `$LFS` to root. It runs on the live system, like the chapters before:

```
# sol-pkg install changingowner      # 7.2
```

From now on, `sol-pkg lfs prepare` leaves the ownership of `$LFS` alone.

### 7.2 The virtual file systems and the chroot

There's nothing to do here. The rest of the chapter runs in the chroot, but you go on
running `sol-pkg install` on the live system: sol-pkg mounts the virtual file systems
([7.3](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter07/kernfs.html)),
and runs each step in the chroot with the book's environment
([7.4](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter07/chroot.html)).

To look around in the chroot, or to do them by hand anyway:

```
# sol-pkg lfs mount                  # 7.3 only
# sol-pkg lfs chroot                 # 7.3 and 7.4: a shell in the chroot
(lfs chroot) # exit                  # back to the live system
```

> **Warning:** Leave the chroot shell (`exit`) before going on: the commands in the rest
> of this chapter run on the live system.

### 7.3 Directories, essential files and the last tools

On the live system:

```
# sol-pkg install creatingdirs       # 7.5  Creating directories
# sol-pkg install createfiles        # 7.6  Creating essential files and symlinks
# sol-pkg install gettext            # 7.7
# sol-pkg install bison              # 7.8
# sol-pkg install perl               # 7.9
# sol-pkg install zlib               # 7.10
# sol-pkg install mpdecimal          # 7.11
# sol-pkg install Python             # 7.12
# sol-pkg install texinfo            # 7.13
# sol-pkg install util-linux         # 7.14
```

> **Note:** `createfiles` writes the book's `/etc/passwd` and `/etc/group` into
> `$LFS/etc`, not the live system's.

### 7.4 Cleaning up and saving the temporary system

[7.15.1](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter07/cleanup.html),
the cleaning:

```
# sol-pkg install cleanup            # 7.15.1
```

The backup
([7.15.2](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter07/cleanup.html))
is optional, but it lets you start chapter 8 again without the hour before it. It
unmounts the virtual file systems and packs `$LFS` into `backup_dir`:

```
# sol-pkg lfs backup                 # -> /mnt/usb/backup/lfs-temp-tools-<version>-systemd.tar.xz
```

To restore it
([7.15.3](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter07/cleanup.html)),
on the live system, first find the archive's name (`<version>` is that of the book it
was made from), and unmount everything inside `$LFS`:

```
# ls /mnt/usb/backup/
# BACKUP=/mnt/usb/backup/lfs-temp-tools-<version>-systemd.tar.xz
# sol-pkg lfs umount
# findmnt -R $LFS                    # must list $LFS alone
```

If `findmnt` lists anything below `$LFS`, such as the EFI system partition at
`$LFS/boot/efi`, unmount it too. The next command deletes everything in `$LFS`,
and in whatever is still mounted there, before it unpacks the backup. It does
nothing if `LFS` isn't set or the archive can't be read:

```
# test -r "$BACKUP" && cd "${LFS:?}" && rm -rf ./* && tar -xpf "$BACKUP"
```

> **Tip:** Instead of sections 5 to 7, the book's commands can also be run by
> hand, as one script per package: `sol-pkg steps cleanup --with-deps
> --script-dir $LFS/scripts` writes them. Run chapters 5 and 6 as lfs
> (`su - lfs`), `changingowner` as root, and the rest in `sol-pkg lfs chroot`,
> where they are `/scripts/NN-NAME.sh`. Scripts leave no install records, so a
> later `sol-pkg install` doesn't know they ran.

## 8 The base system (chapter 8)

### 8.1 sol-pkg in the new system

Chapter 8 is built in the chroot, by a sol-pkg installed there. Install it from the live
system:

```
# DESTDIR=$LFS $LFS/sources/sol-pkg/install.sh
```

Its first install starts the finished system's records,
`/var/lib/sol-pkg/installed.json`, for chapter 8 and every BLFS package. Chapters 5 to 7
keep theirs in `$LFS/sources/.sol-pkg-tools`.

### 8.2 Build the chapter

First choose what the system calls itself. The last package of the plan writes the
release files of
[11.1](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter11/theend.html)
(`/etc/lfs-release`, `/etc/lsb-release` and `/etc/os-release`), which desktops' About
pages and tools such as fastfetch show. Two packages write them, so install one:

| | `sol-release` (used in this guide) | `lfs-release` |
|---|---|---|
| The system is | Sol, sol-pkg's own system built from the books | Linux From Scratch, with the book's files as they are |
| `/etc/os-release` | `NAME="Sol"`, `ID=sol`; a rolling release without a version, with the LFS book it started from in `SOL_LFS_VERSION` | `NAME="Linux From Scratch"`, `ID=lfs`, `VERSION="13.1-systemd"` and your codename |
| appstream's metainfo, later | `no.akerholm.sol.xml` | the book's `org.linuxfromscratch.lfs.xml` |
| efibootmgr's folder on the EFI partition, later | `EFI/Sol` | `EFI/LFS` |

For `lfs-release`, set the codename in `$LFS/etc/sol-pkg/lfs.toml` first, and put
`lfs-release` in place of `sol-release` below:

```
[settings]
release_codename = "nova"     # lower case, no spaces
```

Then enter the chroot; this time you work in it. The settings are in `/etc/sol-pkg/` there,
so nothing needs to be exported:

```
# sol-pkg lfs chroot
```

See the plan: the book's 79 packages in order, then the release files:

```
(lfs chroot) # sol-pkg --db lfs_db deps sol-release
```

And build it (about 106 SBU):

```
(lfs chroot) # sol-pkg --db lfs_db install sol-release --with-deps
```

- The choices the book leaves to you (GRUB for UEFI or BIOS, extra locales, the
  timezone, the paper size) come from `lfs.toml`; `sol-pkg --db lfs_db choices
  glibc` shows what there is to choose for a package.
- Failing tests don't stop the build: the summary at the end lists them, with their
  logs. The book expects some to fail; each package's page says which.
- To build one package at a time instead, as in chapters 5 to 7, name each in the
  plan's order: `sol-pkg --db lfs_db install man-pages`, and so on.
- To change the release files later, also on the finished system: install the
  other package, drop the first one's record (`sol-pkg --db lfs_db forget
  sol-release`), and install appstream and efibootmgr again if they are
  installed. Remove the old metainfo file from `/usr/share/metainfo` by hand.

### 8.3 Finishing

Set root's password (8.30, Shadow), which the build leaves to you:

```
(lfs chroot) # passwd root
```

[8.83
Stripping](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter08/stripping.html)
is optional and left to you. The [8.84 Cleaning
up](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter08/cleanup.html):

```
(lfs chroot) # rm -rf /tmp/{*,.*}
(lfs chroot) # find /usr/lib /usr/libexec -name \*.la -delete
(lfs chroot) # find /usr -depth -name $(uname -m)-lfs-linux-gnu\* | xargs rm -rf
(lfs chroot) # userdel -r tester
```

## 9 The first BLFS packages

A few BLFS packages are needed before the first boot: CA certificates
([make-ca](https://www.linuxfromscratch.org/blfs/view/13.1-systemd/postlfs/make-ca.html)),
without which sol-pkg can't download over HTTPS, and on a wireless-only machine the wifi
packages. They are built in the chroot, from the sources `prepare` put in
`/blfs_sources`. `firstboot.txt` lists them, and what belongs there depends on the
machine:

| Machine | `firstboot.txt` |
|---|---|
| any | `make-ca`, so sol-pkg can download over HTTPS after the first boot |
| UEFI | `efibootmgr`, for the boot entry (see [11.3](#113-grub)) |
| wireless | `wpa_supplicant`, `libnl`, `iw` |
| wired | nothing more: systemd-networkd, from chapter 8, does it ([10](#10-system-configuration-chapter-9)) |

make-ca downloads Mozilla's certificates as it installs, so it needs name
resolution. The chroot has the live system's network, but not its resolver. Copy
that in, on the live system:

```
# cp -L /etc/resolv.conf $LFS/etc/
```

> **Note:** Remove this copy before the reboot ([12](#12-rebooting-chapter-11)). The new
> system uses systemd-resolved
> ([9.2.2.1](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter09/network.html)),
> which makes `/etc/resolv.conf` itself, but only if the file doesn't exist. A copy left
> in place would keep pointing at the live system's nameserver. If you use a static
> `/etc/resolv.conf` instead (9.2.2.2), write your own then.

Then, in the chroot, create the user BLFS packages are built as, and build the
list:

```
(lfs chroot) # useradd -m builder
(lfs chroot) # sol-pkg install @/etc/sol-pkg/firstboot.txt --with-deps
```

> **Tip:** On a machine with wired network, make-ca can also wait until after the
> first boot: leave it out here, and install it then (its sources are already
> there). Then nothing in this section needs the resolver.

## 10 System configuration (chapter 9)

Chapter 9 is mostly configuration files with values the book leaves to you.
The system-setup package writes them from settings: put yours in
`/etc/sol-pkg/system.toml` (the machine's copy from [3.2](#32-the-machines-settings)),
and leave out what the default suits:

```toml
[settings]
hostname = "<name>"            # default: lfs
keymap = "<keymap>"            # default: us (localectl list-keymaps, after the first boot)
console_font = "<font>"        # default: Lat2-Terminus16
locale = "<ll>_<CC>.UTF-8"     # default: en_US.UTF-8; must be installed (locale -a)
timezone = "<Area>/<City>"     # default: none, /etc/localtime stays as glibc set it

[packages.system-setup]
options = { dhcp-ether = true, dhcp-wlan = false }   # wired network by DHCP (default), wireless
```

Check what it will do, and install it:

```
(lfs chroot) # sol-pkg choices system-setup
(lfs chroot) # sol-pkg install system-setup
```

`--set NAME=VALUE` overrides a setting for one install
(`sol-pkg install system-setup --set hostname=test`). Change a setting later and
install it again: it rewrites every file it owns.

| Book | What | How |
|---|---|---|
| [9.2](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter09/network.html) | the network (systemd-networkd), `/etc/hostname`, `/etc/hosts` | system-setup: `hostname`, `domain`, `host_address`; the `dhcp-ether` and `dhcp-wlan` options ([10.1](#101-the-network)) |
| 9.2 | `/etc/resolv.conf` | by hand: before the reboot, `rm /etc/resolv.conf`, the copy from [9](#9-the-first-blfs-packages), so that systemd-resolved makes its own |
| [9.5](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter09/clock.html) | the system clock | by hand, if the hardware clock isn't in UTC |
| [9.6](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter09/console.html) | the console: keymap, font | system-setup: `keymap`, `console_font` |
| [9.7](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter09/locale.html) | `/etc/locale.conf`, `/etc/profile` | system-setup: `locale`; `/etc/profile` is bash-startup-files' ([9](#9-the-first-blfs-packages), or later) |
| [9.8](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter09/inputrc.html) | `/etc/inputrc` | system-setup: the book's |
| [9.9](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter09/etcshells.html) | `/etc/shells` | system-setup: the book's, plus zsh if it's installed |
| [9.10](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter09/systemd-custom.html) | systemd's own settings | by hand, if you want any |
| | the timezone | system-setup: `timezone`, with timedatectl on a running system |

### 10.1 The network

system-setup writes a `.network` file for each kind of connection you switch on
(9.2): `20-wired.network` with `dhcp-ether` (on by default), `25-wireless.network`
with `dhcp-wlan`. They match by type instead of by name, so you don't need to
know the interface's name yet.

**Wireless** also needs wpa_supplicant (from [9](#9-the-first-blfs-packages)) to
connect:

```
(lfs chroot) # install -v -dm755 /etc/wpa_supplicant
(lfs chroot) # wpa_passphrase '<SSID>' | sed '/^\t#/d' > /etc/wpa_supplicant/wpa_supplicant-<iface>.conf
(lfs chroot) # chmod 600 /etc/wpa_supplicant/wpa_supplicant-<iface>.conf
```

`wpa_passphrase` reads the passphrase from the terminal (type it and press Enter), so it
stays out of the shell's history. The `sed`, as in the book, drops the comment line that
would hold it in plain text. See BLFS's
[wpa_supplicant](https://www.linuxfromscratch.org/blfs/view/13.1-systemd/basicnet/wpa_supplicant.html)
for more.

> **Note:** The file and the service are named after the interface. `ip link` on the
> live system usually shows the name it will have (`wlp3s0`, say), but not always. So
> enable the service on the first boot ([13](#13-after-the-first-boot)), and rename the
> file then if the name differs.

This gets the system online. To use NetworkManager later, as desktops do, see
[13.1](#131-switching-to-networkmanager).

## 11 Making the system bootable (chapter 10)

### 11.1 fstab

If `sol-pkg lfs start` set the build up, it wrote `/etc/sol-pkg/fstab` from the
partitions you named, by UUID. Check it, and copy it:

```
(lfs chroot) # cat /etc/sol-pkg/fstab
(lfs chroot) # cp -v /etc/sol-pkg/fstab /etc/fstab
```

Otherwise, write `/etc/fstab` as in
[10.2](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter10/fstab.html),
and on a UEFI machine, add the EFI system partition at `/boot/efi` (or at `/boot`,
if it is shared with another system that has it there). `blkid` (on
the live system) gives the UUIDs, which survive a change of disk order better
than `/dev/` names.

### 11.2 The kernel

The kernel is configured and built by hand,
[10.3](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter10/kernel.html).

> **Note:** Which version: the book allows the latest stable kernel, "unless the errata
> page says otherwise"
> ([3.2](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter03/packages.html)).
> Since many updates are security fixes, go for the latest stable or longterm (LTS)
> release on [kernel.org](https://www.kernel.org/), and check the
> [errata](https://www.linuxfromscratch.org/lfs/errata/13.1-systemd/). `prepare` fetched
> one version, that of the linux-headers package (`ls $LFS/sources/linux-*`); the kernel
> doesn't have to match it. To download another, on the live system:
>
> ```
> # cd $LFS/sources && curl -LO https://cdn.kernel.org/pub/linux/kernel/v<major>.x/linux-<version>.tar.xz
> ```

Firmware that has to be built into the kernel, or that a driver loads (wifi,
mostly), goes into `$LFS/lib/firmware` first, from the live system
(`sol-pkg lfs start` copied `/mnt/usb/firmware` there already):

```
# cp -rv /mnt/usb/firmware/. $LFS/lib/firmware/
```

If the EFI system partition is to be `/boot` itself, mount it before copying the kernel
there: `mount -v /dev/<esp> $LFS/boot`, on the live system. Give the kernel files names
the other system doesn't use.

Then build it in the chroot; the book's page has the details. `sol-pkg kernel` checks
the `.config` against what LFS 10.3 asks for and what the packages you will install
later need. Its `--fragment` writes what is missing, to merge in instead of setting each
option in menuconfig; the comments in it list what is yours to choose, such as your
GPU's driver ([using.md](using.md#configuring-a-new-kernel)):

```
(lfs chroot) # cd /sources && tar -xf linux-<version>.tar.xz && cd linux-<version>
(lfs chroot) # make mrproper
(lfs chroot) # make menuconfig                # or: cp <your config> .config && make olddefconfig
(lfs chroot) # sol-pkg kernel @/etc/sol-pkg/packages.txt --with-deps --lfs --config . --fragment --missing > /tmp/needs.config
(lfs chroot) # scripts/kconfig/merge_config.sh -m .config /tmp/needs.config && make olddefconfig
(lfs chroot) # sol-pkg kernel @/etc/sol-pkg/packages.txt --with-deps --lfs --config . --missing   # anything left?
(lfs chroot) # make && make modules_install
(lfs chroot) # cp -iv arch/x86/boot/bzImage /boot/vmlinuz-<version>-lfs-13.1-systemd
(lfs chroot) # cp -iv System.map /boot/System.map-<version>
(lfs chroot) # cp -iv .config /boot/config-<version>
```

### 11.3 GRUB

Chapter 8 built GRUB for the target `lfs.toml` chose (`efi64` or `bios`).
[10.4](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter10/grub.html)
installs it.

**UEFI** (10.4.4.2): mount the EFI system partition from the live system, and
`efivarfs` in the chroot:

```
# mkdir -pv $LFS/boot/efi && mount -v /dev/<esp> $LFS/boot/efi
(lfs chroot) # mountpoint /sys/firmware/efi/efivars || mount -v -t efivarfs efivarfs /sys/firmware/efi/efivars
```

(If it is mounted at `/boot` or `/efi`, use that instead of `/boot/efi` here, in
`--efi-directory` and when unmounting.)

With efibootmgr installed (from [9](#9-the-first-blfs-packages)), grub-install
adds its own boot entry, under a name you choose. `Sol` (with sol-release) or
`LFS` (with lfs-release) matches efibootmgr's folder:

```
(lfs chroot) # grub-install --target=x86_64-efi --efi-directory=/boot/efi --bootloader-id=<name>
(lfs chroot) # efibootmgr -v
(lfs chroot) # umount -v /sys/firmware/efi/efivars
```

Without it, the book's `grub-install --target=x86_64-efi --removable` puts GRUB
where most firmware looks by itself.

**BIOS** (10.4.4.1): `grub-install /dev/<disk> --target=i386-pc`.

Either way, write `/boot/grub/grub.cfg` as in 10.4.5, with the kernel's name from
[11.2](#112-the-kernel) and the root partition (its UUID, from `blkid`, is the
safer choice).

> **Note:** On an EFI system partition shared with another system as `/boot`,
> `/boot/grub` is shared too, if that system uses GRUB: keep its `grub.cfg`, and
> add a menu entry for LFS to it, or an entry to whichever boot loader it has,
> instead of running `grub-install`. The kernel's path in an entry is from the top
> of the partition: `/vmlinuz-...`, not `/boot/vmlinuz-...`.

## 12 Rebooting (chapter 11)

`sol-release` (or `lfs-release`, see [8.2](#82-build-the-chapter)) has written
the release files of
[11.1](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter11/theend.html).
Remove the resolver copy from [9](#9-the-first-blfs-packages), so that
systemd-resolved makes its own on the first boot, then leave the chroot and
unmount everything
([11.3](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter11/reboot.html)):

```
(lfs chroot) # rm -v /etc/resolv.conf     # if you copied it in (and use systemd-resolved)
(lfs chroot) # exit
# sol-pkg lfs umount
# umount -v $LFS/boot/efi                 # UEFI
# umount -v $LFS
# reboot
```

## 13 After the first boot

Log in as root. On a wireless machine, find the interface's name, and enable
wpa_supplicant for it (renaming its file from [10.1](#101-the-network) if the
name differs):

```
# ip link
# mv -v /etc/wpa_supplicant/wpa_supplicant-<old>.conf /etc/wpa_supplicant/wpa_supplicant-<iface>.conf   # if it differs
# systemctl enable --now wpa_supplicant@<iface>
# wpa_cli status
```

Check the network either way:

```
# networkctl
# ls -l /etc/resolv.conf                  # -> /run/systemd/resolve/stub-resolv.conf
# ping -c 3 linuxfromscratch.org
```

If `/etc/resolv.conf` is a plain file rather than that link, it's the copy from
[9](#9-the-first-blfs-packages). Replace it with the link:
`ln -sfv /run/systemd/resolve/stub-resolv.conf /etc/resolv.conf`.

If make-ca waited, install it now (`sol-pkg install make-ca --with-deps`).
Then sol-pkg can download, and everything else is one plan away:

```
# sol-pkg deps @/etc/sol-pkg/packages.txt
# sol-pkg install @/etc/sol-pkg/packages.txt --with-deps
```

See [using.md](using.md) for installing, updating and choosing options, and
`sol-pkg list` for what is installed.

### 13.1 Switching to NetworkManager

The network from [10.1](#101-the-network) is systemd-networkd, with wpa_supplicant for
wireless. To have NetworkManager manage it instead (a desktop's network applet, `nmcli`,
`nmtui`), the old setup has to be stopped by hand: the networkmanager package enables
its own service, but doesn't start it, and leaves the old one alone.

Install it while the old network still works:

```
# sol-pkg install networkmanager --with-deps
```

NetworkManager drives wpa_supplicant over D-Bus, which wpa_supplicant's `dbus`
option builds (on by default). `sol-pkg info wpa_supplicant` should show it
among the options on; if it doesn't, reinstall it with `--opt dbus`.

Do the rest at the console: over ssh, the connection drops at the next step.
Stop the old setup:

```
# systemctl disable --now wpa_supplicant@<iface>        # wireless
# systemctl disable --now systemd-networkd.service systemd-networkd.socket systemd-networkd-wait-online.service
# ip link set <iface> down
```

`systemd-networkd-wait-online` goes too: without systemd-networkd, it would hold up
services that wait for the network until it times out. NetworkManager has its own.

Then have system-setup remove its `.network` files, so that installing it again
doesn't bring them back. In `/etc/sol-pkg/system.toml`, switch both options off
in the line from [10](#10-system-configuration-chapter-9) (a second
`[packages.system-setup.options]` table would define them twice, which TOML
refuses):

```toml
[packages.system-setup]
options = { dhcp-ether = false, dhcp-wlan = false }
```

```
# sol-pkg install system-setup
```

Start NetworkManager and connect. A wired connection comes up by itself:

```
# systemctl start NetworkManager
# nmcli --ask device wifi connect '<SSID>'   # wireless, or use nmtui
# nmcli general
# resolvectl status
# ping -c 3 linuxfromscratch.org
```

Keep systemd-resolved: NetworkManager sees that `/etc/resolv.conf` links to its
stub and gives it the DNS servers, so leave networkmanager's `no-dns-update`
option off.

Once it works, remove wpa_supplicant's file from [10.1](#101-the-network), since it
holds the Wi-Fi passphrase. NetworkManager keeps its own copy in
`/etc/NetworkManager/system-connections/`:

```
# rm -v /etc/wpa_supplicant/wpa_supplicant-<iface>.conf
```

## 14 When something goes wrong

### 14.1 A build failed

The install stops at the failing step, shows the end of its log and keeps the
source tree. The logs are in `.logs/<package>-<version>/` in the sources
directory (`$LFS/sources/.logs` for chapters 5 to 7, `/sources/.logs` for
chapter 8), one file per step. Fix the cause, then continue at the step that
failed:

```
# sol-pkg install <package> --resume
# sol-pkg install <package> --with-deps --resume       # in a --with-deps run
```

`sol-pkg status`, from another terminal, shows what is running.

### 14.2 The live system rebooted

Nothing on the LFS partition is lost, but the live system forgets the mounts,
the lfs user and its settings. If `sol-pkg lfs start` set the build up, run it
again:

```
# mount --mkdir LABEL=lfsdata /mnt/usb
# /mnt/usb/sol-pkg/lib/sol-pkg lfs start
# . /root/lfs-env.sh
# export SOL_PKG_DB=lfs_tools_db         # in chapters 5 to 7
```

It finds the build on the LFS partition, mounts it, puts sol-pkg back and runs
`prepare`. The settings stay as they are. If the data partition has a newer
sol-pkg, such as one with a fix, it takes over; when that would affect a build
waiting for `--resume`, it asks first (see [lfs.md](lfs.md#sol-pkg-lfs-start)).

By hand: mount again, put sol-pkg back in the `PATH`, and let `prepare` bring the
rest back:

```
# export LFS=/mnt/lfs SOL_PKG_DB=lfs_tools_db SOL_PKG_SETTINGS=/mnt/lfs/etc/sol-pkg/sol-pkg.toml
# umask 022
# mount -v -t ext4 /dev/<xxx> $LFS
# mount -v /dev/disk/by-label/lfsdata /mnt/usb        # if lfs-host.toml uses it
# ln -sfv $LFS/sources/sol-pkg/lib/sol-pkg /usr/local/bin/sol-pkg
# sol-pkg lfs prepare
```

Then go on where you were; a build that was interrupted continues with
`--resume`. In chapter 7, sol-pkg mounts the virtual file systems again by
itself; for chapter 8, `sol-pkg lfs chroot` does.

## See also

- [The quick guide](install-lfs-quick.md): the same, in as few commands as possible
- [lfs.md](lfs.md): lfs_tools_db, lfs_db, `sol-pkg lfs` and the settings in detail
- [using.md](using.md): settings, plans, options and how an install runs
- [Linux From Scratch 13.1-systemd](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/)
- [Beyond Linux From Scratch
  13.1-systemd](https://www.linuxfromscratch.org/blfs/view/13.1-systemd/)
