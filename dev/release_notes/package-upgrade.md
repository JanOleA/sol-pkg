# sol-pkg x

## Packages and scripts
- **Packages and scripts are upgraded to match the most recent versions of the books

- **Go's files belong to root.** `cp -a` kept the build user as the owner of
  `/opt/go-VERSION` and its documentation. Reinstall `go`, or correct an
  installed one with
  `chown -R root:root /opt/go-1.27.4 /usr/share/doc/go-1.27.4`.
- **`dotfiles-prep` requires `xdg-desktop-portal-wlr`**, for screen sharing
  under Sway, as the dotfiles' README lists it.
- **flatpak can be reinstalled and upgraded.** Its last step added the Flathub
  remote, which fails when it is there already.
- **openssl's HTML documentation goes in `/usr/share/doc/openssl-VERSION`** with
  the `docs` option off too, as the book now installs it there directly. It was
  only renamed with `docs` on, and stayed in `/usr/share/doc/openssl` otherwise.

## Maintainer tools

- **The importer no longer doubles the `rm -rf` before a documentation
  directory's `mv` on LFS pages** (openssl). LFS steps went through the
  rewrite for reinstalls twice; doing it again now changes nothing.
