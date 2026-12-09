# Installing LFS with sol-pkg, quickly

The shortest way from an Arch Linux live system to a booting Linux From Scratch
(13.1-systemd) with the first BLFS packages: one command per chapter, or less.
Everything here is explained, section by section, in
[the step-by-step guide](install-lfs.md); its section numbers are given as →.

> **Note:** `#` is a root shell on the live system, `(lfs chroot) #` one in the
> chroot. Fill in everything in `<angle brackets>`, and the `/mnt/usb` paths; see
> [Paths to adjust](install-lfs.md#12-paths-to-adjust).

## What you need

- the Arch live medium, booted with network (`iwctl`), on the target machine;
- a partition for LFS (and an EFI system partition for UEFI);
- a medium with the LFS sources (`sources/`), the BLFS sources for the first
  boot (`blfs_sources/`), sol-pkg (`sol-pkg/`) and the machine's settings
  (`machine/`: sol-pkg.toml, lfs.toml, system.toml, lfs-host.toml, firstboot.txt,
  packages.txt);
- about 7 hours at 3 minutes per SBU, most of it unattended.

## 1 The live system (→ 2 to 4)

Format and mount the LFS partition, mount the medium, and set sol-pkg up on the
partition:

```
# mkfs -v -t ext4 /dev/<xxx>
# export LFS=/mnt/lfs SOL_PKG_SETTINGS=/mnt/lfs/etc/sol-pkg/sol-pkg.toml
# umask 022
# mkdir -pv $LFS /mnt/usb
# mount -v -t ext4 /dev/<xxx> $LFS
# mount -v /dev/<usb> /mnt/usb
# mkdir -pv $LFS/sources $LFS/etc/sol-pkg
# cp -a /mnt/usb/sol-pkg $LFS/sources/
# cp -v /mnt/usb/machine/{sol-pkg.toml,lfs.toml,system.toml,lfs-host.toml,firstboot.txt,packages.txt} $LFS/etc/sol-pkg/
# ln -sfv $LFS/sources/sol-pkg/lib/sol-pkg /usr/local/bin/sol-pkg
```

Prepare the host: the build tools, the lfs user, `$LFS`'s layout, and the
sources, checked:

```
# sol-pkg lfs prepare
```

## 2 Chapters 5 to 7 (→ 5 to 7)

One plan, about 18 SBU: chapters 5 and 6 as the lfs user, `changingowner` as
root, and the rest of chapter 7 in the chroot, which sol-pkg enters by itself:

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
# sol-pkg lfs chroot sol-pkg --db lfs_db install sollinux-release --with-deps --yes
```

## 4 The first BLFS packages (→ 9)

Wifi, the boot entry and CA certificates, from `firstboot.txt`. make-ca needs
name resolution, so the live system's resolver goes in first:

```
# cp -L /etc/resolv.conf $LFS/etc/
# sol-pkg lfs chroot /usr/sbin/useradd -m builder
# sol-pkg lfs chroot sol-pkg install @/etc/sol-pkg/firstboot.txt --with-deps --yes
```

## 5 Configure and boot (→ 8.3, 10 to 12)

These are yours, in the chroot. Mount the EFI system partition first:

```
# mkdir -pv $LFS/boot/efi && mount -v /dev/<esp> $LFS/boot/efi
# cp -rv /mnt/usb/firmware/. $LFS/lib/firmware/          # firmware the kernel needs, if any
# sol-pkg lfs chroot
```

In the chroot:

1. `passwd root`.
2. Chapter 9's configuration files: network, `/etc/resolv.conf`, hostname,
   hosts, locale, inputrc, shells (→ [10](install-lfs.md#10-system-configuration-chapter-9)),
   and the wifi (wpa_supplicant).
3. `/etc/fstab` (→ [11.1](install-lfs.md#111-fstab)).
4. The kernel (→ [11.2](install-lfs.md#112-the-kernel)).
5. GRUB (→ [11.3](install-lfs.md#113-grub)):

   ```
   (lfs chroot) # mountpoint /sys/firmware/efi/efivars || mount -v -t efivarfs efivarfs /sys/firmware/efi/efivars
   (lfs chroot) # grub-install --target=x86_64-efi --efi-directory=/boot/efi --bootloader-id=<name>
   (lfs chroot) # umount -v /sys/firmware/efi/efivars
   ```

   and `/boot/grub/grub.cfg`.

Then leave the chroot, unmount and reboot:

```
(lfs chroot) # exit
# sol-pkg lfs umount
# umount -v $LFS/boot/efi $LFS
# reboot
```

## 6 After the first boot (→ 13)

```
# networkctl
# sol-pkg install @/etc/sol-pkg/packages.txt --with-deps
```

## If something goes wrong

- **A build failed:** fix the cause, then run the same command again with
  `--resume` added. The logs are in `.logs/` in the sources directory
  (→ [14.1](install-lfs.md#141-a-build-failed)).
- **The live system rebooted:** mount both partitions again, `export` the two
  variables and `umask 022`, link sol-pkg again, run `sol-pkg lfs prepare`, and
  go on (→ [14.2](install-lfs.md#142-the-live-system-rebooted)).
