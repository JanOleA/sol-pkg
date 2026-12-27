# Installing LFS with sol-pkg, quickly

The shortest way from an Arch Linux live system to a booting Linux From Scratch
(13.1-systemd) with the first BLFS packages: one command per chapter, or less.
Everything here is explained, section by section, in
[the step-by-step guide](install-lfs.md); its section numbers are given as →.

> **Note:** `#` is a root shell on the live system, `(lfs chroot) #` one in the
> chroot. Fill in everything in `<angle brackets>`, and the `/mnt/usb` paths; see
> [Paths to adjust](install-lfs.md#12-paths-to-adjust).

## What you need

- a USB drive of 8 GB or more, with Ventoy and the Arch ISO, and an ext4 data
  partition labelled `lfsdata` (see [0](#0-the-usb-drive--13)), booted on the target machine, with
  network (wired, or `iwctl` for wireless);
- a partition for LFS (and an EFI system partition for UEFI);
- on `lfsdata`: sol-pkg (`sol-pkg/`), optionally the machine's settings
  (`machine/`: sol-pkg.toml, lfs.toml, system.toml, lfs-host.toml, firstboot.txt,
  packages.txt; `sol-pkg lfs start` makes them if they aren't there), and
  optionally copies of the sources (→
  [1.1](install-lfs.md#11-what-you-need)); what isn't there is downloaded;
- `firstboot.txt` to suit the machine: make-ca, plus efibootmgr for UEFI and
  wpa_supplicant, libnl and iw for wireless (→ [9](install-lfs.md#9-the-first-blfs-packages));
- about 7 hours at 3 minutes per SBU, most of it unattended.

## 0 The USB drive (→ 1.3)

On any Linux computer, as root. This **erases the drive**. Ventoy boots the ISO on
BIOS and UEFI; `-r` leaves all but 4 GiB free for the data partition, partition 3:

```
# lsblk -o NAME,SIZE,MODEL,TRAN                     # find the drive
# cd ventoy-<version> && sh Ventoy2Disk.sh -i -r $(( $(lsblk -bdno SIZE /dev/<sdX>) / 1048576 - 4096 )) /dev/<sdX>
# fdisk /dev/<sdX>                                  # n, p, 3, Enter, Enter, w
# mkfs -v -t ext4 -L lfsdata /dev/<sdX>3
# mkdir -pv /mnt/ventoy /mnt/usb
# mount -v /dev/disk/by-label/Ventoy /mnt/ventoy
# cp -v archlinux-<YYYY.MM.DD>-x86_64.iso /mnt/ventoy/ && umount -v /mnt/ventoy
# mount -v /dev/disk/by-label/lfsdata /mnt/usb
# mkdir -pv /mnt/usb/{machine,sources,blfs_sources,backup,firmware}
# git clone <sol-pkg repository> /mnt/usb/sol-pkg
# cp -v <the machine's files> /mnt/usb/machine/
# cp -rv <the machine's firmware>/. /mnt/usb/firmware/ && umount -v /mnt/usb
```

Turn Secure Boot off, boot from the drive, and pick the Arch ISO in Ventoy's menu.

## 1 The live system (→ 2 to 4)

Partition the disk (`fdisk` or `cfdisk`: a partition for LFS, the EFI system
partition for UEFI, swap and `/home` if you like). Then mount the data partition
and let `sol-pkg lfs start` do the rest. It asks which partitions to use, and
for the settings (or uses those in `machine/`), formats what has no file system
yet, mounts the LFS partition, copies sol-pkg and the settings onto it, and runs
`sol-pkg lfs prepare` (→ [2.3](install-lfs.md#23-the-short-way-sol-pkg-lfs-start)):

```
# mount --mkdir LABEL=lfsdata /mnt/usb
# /mnt/usb/sol-pkg/lib/sol-pkg lfs start
# . /root/lfs-env.sh
```

Or by hand: format and mount the LFS partition, mount the data partition, set
sol-pkg up on the partition,

```
# mkfs -v -t ext4 /dev/<xxx>
# export LFS=/mnt/lfs SOL_PKG_SETTINGS=/mnt/lfs/etc/sol-pkg/sol-pkg.toml
# umask 022
# mkdir -pv $LFS /mnt/usb
# mount -v -t ext4 /dev/<xxx> $LFS
# mount -v /dev/disk/by-label/lfsdata /mnt/usb
# mkdir -pv $LFS/sources $LFS/etc/sol-pkg
# cp -a --no-preserve=ownership /mnt/usb/sol-pkg $LFS/sources/
# cp -v /mnt/usb/machine/{sol-pkg.toml,lfs.toml,system.toml,lfs-host.toml,firstboot.txt,packages.txt} $LFS/etc/sol-pkg/
# ln -sfv $LFS/sources/sol-pkg/lib/sol-pkg /usr/local/bin/sol-pkg
```

and prepare the host: the build tools, the lfs user, `$LFS`'s layout, and every
source the install needs, copied or downloaded, and checked:

```
# sol-pkg lfs prepare
```

## 2 Chapters 5 to 7 (→ 5 to 7)

One plan, about 18 SBU, run from the live system: chapters 5 and 6 as the lfs
user, `changingowner` as root, and the rest of chapter 7 in the chroot, which
sol-pkg mounts and enters for each step by itself:

```
# sol-pkg --db lfs_tools_db install cleanup --with-deps
```

Optionally, save the temporary system to `backup_dir`:

```
# sol-pkg lfs backup
```

## 3 Chapter 8 (→ 8)

Install sol-pkg and the install records into the new system, then build the
chapter in the chroot, about 106 SBU:

```
# DESTDIR=$LFS $LFS/sources/sol-pkg/install.sh
# mkdir -pv $LFS/var/lib/sol-pkg
# echo '{"installed_groups": [], "installed_packages": {}}' > $LFS/var/lib/sol-pkg/installed.json
# sol-pkg lfs chroot sol-pkg --db lfs_db install sol-release --with-deps --yes
```

`sol-release`, last, writes the release files (11.1) for Sol, sol-pkg's own
system. For the book's files, which describe Linux From Scratch, use `lfs-release`
instead. Before you do, set `release_codename` (your name for the system) in
`$LFS/etc/sol-pkg/lfs.toml`. [install-lfs.md 8.2](install-lfs.md#82-build-the-chapter)
compares the two.

## 4 The first BLFS packages (→ 9)

The packages of `firstboot.txt`. make-ca needs name resolution, so the live
system's resolver goes in first. That copy is only for the chroot: remove it
before the reboot (see 5), so that systemd-resolved makes its own
(→ [9](install-lfs.md#9-the-first-blfs-packages)).

```
# cp -L /etc/resolv.conf $LFS/etc/
# sol-pkg lfs chroot useradd -m builder
# sol-pkg lfs chroot sol-pkg install @/etc/sol-pkg/firstboot.txt --with-deps --yes
```

## 5 Configure and boot (→ 8.3, 10 to 12)

These are yours. On the live system, bring in the firmware the kernel needs (if
any; `sol-pkg lfs start` copied `/mnt/usb/firmware` in already) and a newer
kernel's tarball (if you want one, → [11.2](install-lfs.md#112-the-kernel)),
mount the EFI system partition (UEFI; at `$LFS/boot` instead if it is shared
with another system as its `/boot`, → [11.3](install-lfs.md#113-grub)), and
enter the chroot:

```
# cp -rv /mnt/usb/firmware/. $LFS/lib/firmware/
# cd $LFS/sources && curl -LO https://cdn.kernel.org/pub/linux/kernel/v<major>.x/linux-<version>.tar.xz
# mkdir -pv $LFS/boot/efi && mount -v /dev/<esp> $LFS/boot/efi
# sol-pkg lfs chroot
```

In the chroot:

1. `passwd root`.
2. Chapter 9: put `hostname`, `keymap`, `locale` and `timezone` in `[settings]`
   of `/etc/sol-pkg/system.toml`, and system-setup's `dhcp-ether`/`dhcp-wlan`
   options (wired is on by default), then `sol-pkg install system-setup`
   (→ [10](install-lfs.md#10-system-configuration-chapter-9)).
3. Wireless: wpa_supplicant's configuration (→ [10.1](install-lfs.md#101-the-network)).
4. `/etc/fstab`: `sol-pkg lfs start` wrote `/etc/sol-pkg/fstab`; check it and
   copy it there (→ [11.1](install-lfs.md#111-fstab)).
5. The kernel (→ [11.2](install-lfs.md#112-the-kernel)).
6. GRUB and `/boot/grub/grub.cfg` (→ [11.3](install-lfs.md#113-grub)); for UEFI:

   ```
   (lfs chroot) # mountpoint /sys/firmware/efi/efivars || mount -v -t efivarfs efivarfs /sys/firmware/efi/efivars
   (lfs chroot) # grub-install --target=x86_64-efi --efi-directory=/boot/efi --bootloader-id=<name>
   (lfs chroot) # umount -v /sys/firmware/efi/efivars
   ```

Then remove the resolver copy from 4 (systemd-resolved makes its own link on
the first boot), leave the chroot, unmount and reboot:

```
(lfs chroot) # rm -v /etc/resolv.conf     # if you copied it in (and use systemd-resolved)
(lfs chroot) # exit
# sol-pkg lfs umount
# umount -v $LFS/boot/efi                 # UEFI
# umount -v $LFS
# reboot
```

## 6 After the first boot (→ 13)

On a wireless machine, enable wpa_supplicant for the interface `ip link` shows
(renaming its configuration file if the name differs from the one you guessed):

```
# systemctl enable --now wpa_supplicant@<iface>
```

Then:

```
# networkctl
# ls -l /etc/resolv.conf     # a link to /run/systemd/resolve/stub-resolv.conf? if not:
# ln -sfv /run/systemd/resolve/stub-resolv.conf /etc/resolv.conf
# sol-pkg install @/etc/sol-pkg/packages.txt --with-deps
```

To have NetworkManager manage the network instead, as desktops do, see
[13.1](install-lfs.md#131-switching-to-networkmanager).

## If something goes wrong

- **A build failed:** fix the cause, then run the same command again with
  `--resume` added. The logs are in `.logs/` in the sources directory
  (→ [14.1](install-lfs.md#141-a-build-failed)).
- **The live system rebooted:** mount the data partition and run `sol-pkg lfs
  start` again (or by hand: mount the partitions again, `export` the two
  variables and `umask 022`, link sol-pkg again, run `sol-pkg lfs prepare`), and
  go on (→ [14.2](install-lfs.md#142-the-live-system-rebooted)).
