# Example configurations

Config files for a whole install: LFS, then a minimal desktop on top of it,
for each of the desktop environments in the database.

```
examples/
  common/           the same whatever the desktop
    sol-pkg.toml      machine settings: parallel builds, SBU time
    lfs.toml          LFS chapter 8 (lfs_db): time zone, paper size, GRUB for UEFI
    lfs-host.toml     the live system for chapters 5 to 7 (sol-pkg lfs ...)
    firstboot.txt     BLFS packages to build in the chroot, before the first boot
  gnome/            GNOME, with GDM
  plasma/           KDE Plasma, with Plasma Login Manager
  xfce/             Xfce (X11), with LightDM
  lxqt/             LXQt (X11 with Openbox, Wayland with Wayfire), with LightDM
    system.toml       the build choices (/etc/sol-pkg/system.toml)
    packages.txt      what to install after the first boot (sol-pkg install @packages.txt)
```

Each desktop's packages.txt lists only what you ask for. The plan pulls in
everything those packages need, together with the book's recommended
dependencies, so the lists stay short. "Minimal" means the desktop, its login
screen, a terminal, a file manager and a font. The system.toml files leave out
a few large recommended dependencies that the desktop doesn't use. Each one
gives its reason, and lists other things you could leave out.

## Using them

`sol-pkg lfs start` (on the Arch live system, see
[install-lfs.md 2.3](../docs/install-lfs.md#23-the-short-way-sol-pkg-lfs-start)) makes
a machine's files from these: it asks for the desktop, your login, the host
name, time zone, keymap, locale and so on, and fills them in, as below. To
start from them by hand instead:

Put the common files and one desktop's files together in one machine
directory, e.g. on the USB drive that [install-lfs.md](../docs/install-lfs.md)
uses, and edit them there:

```
cp -v examples/common/* examples/gnome/* /mnt/usb/machine/
```

Before installing:

- Set what's marked "set this" in each file: the time zone in lfs.toml (UTC
  here), and `desktop_user` in system.toml for GNOME, Plasma and LXQt.
- Create that user (`useradd -m NAME`, `passwd NAME`) before installing the
  desktop. NetworkManager adds it to the netdev group, and Wayfire (LXQt)
  writes its config into its home.
- Check the GRUB choice in lfs.toml: UEFI here, BIOS in the book.

To check a desktop's plan here first, with its system.toml:

```
SOL_PKG_CONFIG=examples/gnome/system.toml sol-pkg deps @examples/gnome/packages.txt
```

## Sizes

Built on a base LFS system (lfs_db, with common/firstboot.txt's packages), at 3
minutes per SBU (the default `sbu_minutes`), with the choices in each
system.toml. The tests are between a quarter and a half of the time;
`skip_tests = true` in system.toml leaves them out.

| Desktop | Packages | SBU | Of which tests | Time |
|---|---|---|---|---|
| GNOME | 300 | 219 | 98 | about 11 h |
| KDE Plasma | 310 | 231 | 65 | about 11.5 h |
| Xfce | 151 | 116 | 43 | about 6 h |
| LXQt | 287 | 206 | 80 | about 10.5 h |

The numbers change as the database does; `sol-pkg deps` gives the current ones.
