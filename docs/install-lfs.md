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
> [Paths to adjust](#12-paths-to-adjust).

## Contents

1. [Before you start](#1-before-you-start)
2. [Preparing the live system (chapter 2)](#2-preparing-the-live-system-chapter-2)
3. [sol-pkg on the live system](#3-sol-pkg-on-the-live-system)
4. [The host, the sources and the lfs user (chapters 2 to 4)](#4-the-host-the-sources-and-the-lfs-user-chapters-2-to-4)
5. [The cross toolchain (chapter 5)](#5-the-cross-toolchain-chapter-5)
6. [Temporary tools (chapter 6)](#6-temporary-tools-chapter-6)
7. [The chroot and more temporary tools (chapter 7)](#7-the-chroot-and-more-temporary-tools-chapter-7)
8. [The base system (chapter 8)](#8-the-base-system-chapter-8)
9. [The first BLFS packages](#9-the-first-blfs-packages)
10. [System configuration (chapter 9)](#10-system-configuration-chapter-9)
11. [Making the system bootable (chapter 10)](#11-making-the-system-bootable-chapter-10)
12. [Rebooting (chapter 11)](#12-rebooting-chapter-11)
13. [After the first boot](#13-after-the-first-boot)
14. [When something goes wrong](#14-when-something-goes-wrong)

## 1 Before you start

### 1.1 What you need

- **An Arch Linux live medium**, booted on the machine LFS goes on (or on another
  machine, with the target disk attached).
- **A second medium** (a USB disk, say), with:
  - `sources/`: the LFS sources, the book's
    [wget-list-systemd](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/wget-list-systemd)
    and patches (chapter 3);
  - `blfs_sources/`: the sources of the BLFS packages to build before the first
    boot (see [9](#9-the-first-blfs-packages)); `sol-pkg download @firstboot.txt
    --with-deps`, on any machine with network, fetches them;
  - `sol-pkg/`: a checkout or an unpacked release of sol-pkg;
  - `machine/`: the machine's sol-pkg files: `sol-pkg.toml`, `lfs.toml`,
    `system.toml`, `lfs-host.toml`, `firstboot.txt` and `packages.txt`;
  - room for the backup after chapter 7 (about 1 GB), if you want one.
- **A partition for LFS**, and an EFI system partition if the machine boots with
  UEFI.
- **Time.** At 3 minutes per SBU: about 1 hour for chapters 5 to 7, and 5 to 6
  hours for chapter 8.

### 1.2 Paths to adjust

| What | Where it's set | In this guide |
|---|---|---|
| The LFS partition | your commands | `/dev/<xxx>`, mounted at `/mnt/lfs` |
| Its mount point, if not `/mnt/lfs` | `lfs_dir` in `[db.lfs_tools_db]` of sol-pkg.toml, and `LFS` | `/mnt/lfs` |
| The medium with the sources | your commands | `/dev/<usb>`, mounted at `/mnt/usb` |
| The LFS sources on it | `sources_from` in lfs-host.toml | `/mnt/usb/sources` |
| The BLFS sources for the first boot | `blfs_sources_from` in lfs-host.toml | `/mnt/usb/blfs_sources` |
| Where the backup goes | `backup_dir` in lfs-host.toml | `/mnt/usb/backup` |
| sol-pkg and the machine's files on it | your commands | `/mnt/usb/sol-pkg`, `/mnt/usb/machine` |
| The EFI system partition | your commands, `/etc/fstab` | `/dev/<esp>` |
| Firmware the kernel needs (wifi) | your commands | `/mnt/usb/firmware` |

## 2 Preparing the live system (chapter 2)

### 2.1 Boot the live system

Boot the Arch live medium. Its writable overlay is only 256 MB, which is too
small for the build tools that come later. Either boot it with
`cow_spacesize=8G` added to the kernel command line, or set `cowspace = "8G"` in
lfs-host.toml and let sol-pkg enlarge it.

Connect to the network, as the
[Arch installation guide](https://wiki.archlinux.org/title/Installation_guide#Connect_to_the_internet)
describes; for wifi, with `iwctl`. It is only needed to install the build tools
with pacman (2.2).

```
# iwctl station <wlan0> connect <SSID>
# ping -c 3 archlinux.org
```

### 2.2 Partition and format

Partitioning and making the file system are left to you
([2.4](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter02/creatingpartition.html),
[2.5](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter02/creatingfilesystem.html)):

```
# fdisk /dev/<disk>
# mkfs -v -t ext4 /dev/<xxx>
```

### 2.3 Mount the partition

Set `LFS` and the umask, and mount the partition
([2.6](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter02/aboutlfs.html),
[2.7](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter02/mounting.html)):

```
# export LFS=/mnt/lfs
# umask 022
# mkdir -pv $LFS
# mount -v -t ext4 /dev/<xxx> $LFS
```

> **Note:** Leave the ownership and mode of `$LFS` to sol-pkg: `sol-pkg lfs
> prepare` makes it root's with mode 755, as 2.7 asks.

### 2.4 Mount the medium

```
# mkdir -pv /mnt/usb
# mount -v /dev/<usb> /mnt/usb
```

## 3 sol-pkg on the live system

### 3.1 The tool

Copy sol-pkg onto the LFS partition, where it outlasts a reboot of the live
system and is at `/sources/sol-pkg` in the chroot later, and put it in the
`PATH`:

```
# mkdir -pv $LFS/sources
# cp -a /mnt/usb/sol-pkg $LFS/sources/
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
| `lfs-host.toml` | `sol-pkg lfs` | the live system: lfs's uid, host packages, where the sources and backup are |
| `lfs.toml` | chapter 8 (lfs_db) | the book's choices and settings: timezone, locales, GRUB's target |
| `system.toml` | BLFS (install_db) | which optional dependencies and options to build with |
| `firstboot.txt` | `sol-pkg lfs prepare`, then you | the BLFS packages for before the first boot |
| `packages.txt` | you | everything else, after the first boot |

See [lfs-host.toml.example](../lfs-host.toml.example) and
[lfs.toml.example](../lfs.toml.example) for what they can hold.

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

> **Tip:** Put the `export` lines of [2.3](#23-mount-the-partition) and this
> section in a file on the medium, and `source` it in each new shell.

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
| The book's `version-check.sh`; if it finds errors, pacman installs `host_packages` | [2.2](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter02/hostreqs.html) |
| The `lfs` user and group with a fixed uid, its `.bash_profile` and `.bashrc` | [4.3](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter04/addinguser.html), [4.4](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter04/settingenvironment.html) |
| `$LFS`'s directories, owned by lfs | [4.2](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter04/creatingminlayout.html), [4.3](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter04/addinguser.html) |
| `$LFS/sources`, writable by all and sticky | [3.1](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter03/introduction.html) |
| The LFS sources, from `sources_from`, checked against the book's md5 sums | [3.2](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter03/packages.html), [3.3](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter03/patches.html) |
| The install records for chapters 5 to 7 | |
| The BLFS sources for the first boot, from `blfs_sources_from` | |

Each task is skipped when it's already done, so `prepare` is safe to run again,
and it has to be after every reboot of the live system (see
[14.2](#142-the-live-system-rebooted)).

> **Note:** The lfs user needs no password: sol-pkg runs its steps for it. Give it
> one with `passwd lfs` only if you want to log in as lfs yourself.

## 5 The cross toolchain (chapter 5)

From here on, sol-pkg builds the book's packages, one command per section. It
runs as root, and runs the steps of chapters 5 and 6 as the lfs user, in the
environment of 4.4. Each install shows what it runs, keeps a log of each step,
and records the package when it's done.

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
  sol-pkg.toml, and the plans' estimates follow.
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

The rest of the chapter runs in the chroot: sol-pkg stays on the live system and
runs each step through `chroot $LFS`, as root, with the book's environment
([7.4](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter07/chroot.html)).
Before the first such step it mounts the virtual file systems
([7.3](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter07/kernfs.html)),
and they stay mounted. There's nothing to do here, but you can do both yourself:

```
# sol-pkg lfs mount                  # 7.3 only
# sol-pkg lfs chroot                 # 7.3 and 7.4: a shell in the chroot; exit leaves it
```

### 7.3 Directories, essential files and the last tools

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

The backup ([7.15.2](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter07/cleanup.html))
is optional, but it lets you start chapter 8 again without the hour before it.
It unmounts the virtual file systems and packs `$LFS` into `backup_dir`:

```
# sol-pkg lfs backup                 # -> /mnt/usb/backup/lfs-temp-tools-13.1-systemd.tar.xz
```

To restore it ([7.15.3](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter07/cleanup.html)),
which starts by deleting everything in `$LFS`:

```
# cd $LFS
# rm -rf ./*
# tar -xpf /mnt/usb/backup/lfs-temp-tools-13.1-systemd.tar.xz
```

> **Tip:** Instead of sections 5 to 7, the book's commands can also be run by
> hand, as one script per package: `sol-pkg steps cleanup --with-deps
> --script-dir $LFS/scripts` writes them. Run chapters 5 and 6 as lfs
> (`su - lfs`), `changingowner` as root, and the rest in `sol-pkg lfs chroot`,
> where they are `/scripts/NN-NAME.sh`. Scripts leave no install records, so a
> later `sol-pkg install` doesn't know they ran.

## 8 The base system (chapter 8)

### 8.1 sol-pkg in the new system

Chapter 8 is built in the chroot by the chroot's own sol-pkg, which the
temporary Python of chapter 7 can run. Install it into `$LFS`, and create the
system's install records, from the live system:

```
# DESTDIR=$LFS $LFS/sources/sol-pkg/install.sh
# mkdir -pv $LFS/var/lib/sol-pkg
# echo '{"installed_groups": [], "installed_packages": {}}' > $LFS/var/lib/sol-pkg/installed.json
```

These records are the finished system's: chapter 8 and every BLFS package go in
them. Chapters 5 to 7 keep theirs on the side, in `$LFS/sources/.sol-pkg-tools`.

### 8.2 Build the chapter

Enter the chroot:

```
# sol-pkg lfs chroot
```

The settings are `/etc/sol-pkg/` there, so nothing needs to be exported. See the
plan: the book's 79 packages in order, then `sollinux-release` (the release
files of 11.1):

```
(lfs chroot) # sol-pkg --db lfs_db deps sollinux-release
```

And build it (about 106 SBU):

```
(lfs chroot) # sol-pkg --db lfs_db install sollinux-release --with-deps
```

- The choices the book leaves to you (GRUB for UEFI or BIOS, extra locales, the
  timezone, the paper size) come from `lfs.toml`; `sol-pkg --db lfs_db choices
  glibc` shows what there is to choose for a package.
- The test suites run, and a failing test doesn't stop the build: the summary at
  the end lists them, with their logs. The book expects some to fail; read
  each package's page for which.
- To build one package at a time instead, as in chapters 5 to 7, name each in the
  plan's order: `sol-pkg --db lfs_db install man-pages`, and so on.

### 8.3 Finishing

Set root's password (8.30, Shadow), which the build leaves to you:

```
(lfs chroot) # passwd root
```

[8.83 Stripping](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter08/stripping.html)
is optional and left to you. The
[8.84 Cleaning up](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter08/cleanup.html):

```
(lfs chroot) # rm -rf /tmp/{*,.*}
(lfs chroot) # find /usr/lib /usr/libexec -name \*.la -delete
(lfs chroot) # find /usr -depth -name $(uname -m)-lfs-linux-gnu\* | xargs rm -rf
(lfs chroot) # userdel -r tester
```

## 9 The first BLFS packages

The new system has no network until its wifi works, and it can't download with
TLS until it has CA certificates. `firstboot.txt` lists the BLFS packages for
that (for example efibootmgr, libnl, wpa_supplicant, iw and make-ca), and
`sol-pkg lfs prepare` has put their sources, with their dependencies', in
`/blfs_sources`.

[make-ca](https://www.linuxfromscratch.org/blfs/view/13.1-systemd/postlfs/make-ca.html)
downloads Mozilla's certificates as it installs, so it needs name resolution. The
chroot has the live system's network, but not its resolver. Copy that in, on the
live system:

```
# cp -L /etc/resolv.conf $LFS/etc/
```

Then, in the chroot, create the build user BLFS packages are built as, and
build the list:

```
(lfs chroot) # useradd -m builder
(lfs chroot) # sol-pkg install @/etc/sol-pkg/firstboot.txt --with-deps
```

> **Note:** Without the resolver, take make-ca out of the list and install it
> after the first boot, once the wifi works; its sources are there already.

## 10 System configuration (chapter 9)

Chapter 9 is configuration files, which are yours to write, in the chroot, as
the book shows:

| Book | What |
|---|---|
| [9.2](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter09/network.html) | the network (systemd-networkd), `/etc/resolv.conf` (it replaces the copy from [9](#9-the-first-blfs-packages)), `/etc/hostname`, `/etc/hosts` |
| [9.5](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter09/clock.html) | the system clock |
| [9.6](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter09/console.html) | the console: keymap, font |
| [9.7](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter09/locale.html) | `/etc/locale.conf`, `/etc/profile` |
| [9.8](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter09/inputrc.html) | `/etc/inputrc` |
| [9.9](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter09/etcshells.html) | `/etc/shells` |
| [9.10](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter09/systemd-custom.html) | systemd's own settings |

For wifi with wpa_supplicant (from [9](#9-the-first-blfs-packages)), with
`<iface>` the interface (`ls /sys/class/net` on the live system):

```
(lfs chroot) # wpa_passphrase '<SSID>' '<passphrase>' > /etc/wpa_supplicant/wpa_supplicant-<iface>.conf
(lfs chroot) # chmod 600 /etc/wpa_supplicant/wpa_supplicant-<iface>.conf
(lfs chroot) # systemctl enable wpa_supplicant@<iface>
(lfs chroot) # printf '[Match]\nType=wlan\n\n[Network]\nDHCP=yes\n' > /etc/systemd/network/25-wireless.network
```

`wpa_passphrase` leaves the passphrase in the file as a comment (`#psk=`);
delete that line. See BLFS's
[wpa_supplicant](https://www.linuxfromscratch.org/blfs/view/13.1-systemd/basicnet/wpa_supplicant.html)
for more.

## 11 Making the system bootable (chapter 10)

### 11.1 fstab

Write `/etc/fstab` as in
[10.2](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter10/fstab.html),
with the EFI system partition at `/boot/efi` if the machine boots with UEFI.
`blkid` (on the live system) gives the UUIDs, which survive a change of disk
order better than `/dev/` names.

### 11.2 The kernel

The kernel is configured and built by hand,
[10.3](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter10/kernel.html),
from its tarball in `/sources`. Firmware that has to be built in, or that a
driver loads (wifi, mostly), goes into `$LFS/lib/firmware` first, from the live
system:

```
# cp -rv /mnt/usb/firmware/. $LFS/lib/firmware/
```

Then in the chroot, in short (the book's page has the details, and the
configuration options systemd needs):

```
(lfs chroot) # cd /sources && tar -xf linux-<version>.tar.xz && cd linux-<version>
(lfs chroot) # make mrproper
(lfs chroot) # make menuconfig                # or: cp <your config> .config && make olddefconfig
(lfs chroot) # make && make modules_install
(lfs chroot) # cp -iv arch/x86/boot/bzImage /boot/vmlinuz-<version>-lfs-13.1-systemd
(lfs chroot) # cp -iv System.map /boot/System.map-<version>
(lfs chroot) # cp -iv .config /boot/config-<version>
```

### 11.3 GRUB

Chapter 8 built GRUB for the target `lfs.toml` chose (`efi64` or `bios`).
[10.4](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter10/grub.html)
installs it. With UEFI (10.4.4.2), mount the EFI system partition from the live
system, and `efivarfs` in the chroot:

```
# mkdir -pv $LFS/boot/efi && mount -v /dev/<esp> $LFS/boot/efi
(lfs chroot) # mountpoint /sys/firmware/efi/efivars || mount -v -t efivarfs efivarfs /sys/firmware/efi/efivars
```

With efibootmgr installed (from [9](#9-the-first-blfs-packages)), grub-install
adds its own boot entry, under a name you choose:

```
(lfs chroot) # grub-install --target=x86_64-efi --efi-directory=/boot/efi --bootloader-id=<name>
(lfs chroot) # efibootmgr -v
```

Without it, the book's `grub-install --target=x86_64-efi --removable` puts GRUB
where most firmware looks by itself. Then write `/boot/grub/grub.cfg` as in
10.4.5, with the kernel's name from [11.2](#112-the-kernel) and the root
partition (its UUID, from `blkid`, is the safer choice).

## 12 Rebooting (chapter 11)

`sollinux-release` has written the release files of
[11.1](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter11/theend.html).
Leave the chroot and unmount everything
([11.3](https://www.linuxfromscratch.org/lfs/view/13.1-systemd/chapter11/reboot.html)):

```
(lfs chroot) # umount -v /sys/firmware/efi/efivars     # if you mounted it (11.3)
(lfs chroot) # exit
# sol-pkg lfs umount
# umount -v $LFS/boot/efi
# umount -v $LFS
# reboot
```

## 13 After the first boot

Log in as root and check the network:

```
# iw dev
# wpa_cli status
# networkctl
```

If make-ca waited, install it now (`sol-pkg install make-ca --with-deps`).
Then sol-pkg can download, and everything else is one plan away:

```
# sol-pkg deps @/etc/sol-pkg/packages.txt
# sol-pkg install @/etc/sol-pkg/packages.txt --with-deps
```

See [using.md](using.md) for installing, updating and choosing options, and
`sol-pkg list` for what is installed.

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
the lfs user and its settings. Mount again, put sol-pkg back in the `PATH`, and
let `prepare` bring the rest back:

```
# export LFS=/mnt/lfs SOL_PKG_DB=lfs_tools_db SOL_PKG_SETTINGS=/mnt/lfs/etc/sol-pkg/sol-pkg.toml
# umask 022
# mount -v -t ext4 /dev/<xxx> $LFS
# mount -v /dev/<usb> /mnt/usb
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
- [Beyond Linux From Scratch 13.1-systemd](https://www.linuxfromscratch.org/blfs/view/13.1-systemd/)
