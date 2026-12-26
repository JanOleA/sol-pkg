# Notices: the Linux From Scratch books

sol-pkg's own code and documentation are under the MIT License (see
[LICENSE](LICENSE)). Its package databases (`db/`), and some commands in its
documentation, are adapted from these books of the
[Linux From Scratch project](https://www.linuxfromscratch.org/):

| Book | Version | Copyright | Where |
|---|---|---|---|
| Linux From Scratch (LFS) | 13.1-systemd | Copyright © 1999-2026 Gerard Beekmans | <https://www.linuxfromscratch.org/lfs/> |
| Beyond Linux From Scratch (BLFS) | 13.1-systemd | Copyright © 1999-2026 The BLFS Development Team | <https://www.linuxfromscratch.org/blfs/> |
| Supplemental Linux From Scratch (SLFS) | 13.1 | Copyright © 1999-2026 The BLFS Development Team; Copyright © 2024-2026 The GLFS Development Team | <https://www.linuxfromscratch.org/slfs/>, <https://github.com/glfs-book/slfs> |

Each book says: "This book is licensed under the Creative Commons
Attribution-NonCommercial-ShareAlike 2.0 License. Computer instructions may be
extracted from the book under the MIT License."

sol-pkg is not part of the Linux From Scratch project, and is not endorsed by
it. A problem with a package as sol-pkg builds it is sol-pkg's: please don't
take it to the books' mailing lists or IRC channels unless it also happens
following the book by hand.

Linux® is a registered trademark of Linus Torvalds.

## What comes from the books, and under which license

**Computer instructions, under the MIT License** (the books' notices are
below):

- the build and installation steps in the package files of `db/`
  (`installation`, and the switches of `options`);
- the configuration files under `db/install_db/<category>/<package>/` that come
  from the books;
- the source URLs and checksums;
- the commands from the books in `docs/`, such as those in `install-lfs.md`;
- the way `dev/kernel_menus.py` reads the kernel's Kconfig files, adapted from
  `kernel-config.py` in the SLFS book's sources (Copyright 2023 The LFS
  Editors), the script that draws the books' menuconfig trees.

sol-pkg has changed them: it has put them into its own step format, made `make`
parallel (`make -j{build_jobs}`), turned the book's choices into options, and
changed some on purpose. A package file lists those changes, with the reason,
in `meta.book_differences`.

**Text and data, under the Creative Commons Attribution-NonCommercial-ShareAlike
2.0 License** ([legal code](https://creativecommons.org/licenses/by-nc-sa/2.0/legalcode),
[summary](https://creativecommons.org/licenses/by-nc-sa/2.0/)):

- the rest of the package files in `db/`: the notes (`notes`), the descriptions
  of dependencies (`meta.dependency_notes`) and of options (many from the books'
  "Command Explanations"), `meta.book_differences`, and the books' data:
  versions, dependencies, sizes, build times, the kernel options packages need
  and what for (`kernel`, and `kernel.json`'s `system`), and the lists of
  installed programs, libraries and directories.

That text is taken from the books, shortened, reworded, and mixed with
sol-pkg's own notes. As the license asks of an adaptation, the text and data of
`db/` as a whole are licensed under CC BY-NC-SA 2.0. So they may not be used
for commercial purposes, and an adaptation of them must be under the same
license.

The books themselves are not part of sol-pkg. The maintainer tools in `dev/`
read a local copy of them (`dev/books/`), which is not in git and not in a
release.

## The Google API credentials

Two packages have Google credentials the LFS project provides in BLFS:
`geoclue2` an API key (in its `90-lfs-google.conf`), and `gnome-online-accounts`
an OAuth client ID and secret (in its `meson setup` step). The book says they are
specific to LFS. They are here only for building LFS systems from source, as the
book does, and the licenses here give no right to use them for anything else. If
you adapt sol-pkg for another distribution, or distribute binary copies of these
packages, replace them with
[your own](https://www.chromium.org/developers/how-tos/api-keys).

## The MIT License (the books' computer instructions)

Copyright © 1999-2026 Gerard Beekmans\
Copyright © 1999-2026 The BLFS Development Team\
Copyright © 2024-2026 The GLFS Development Team\
Copyright © 2023 The LFS Editors (kernel-config.py)

Permission is hereby granted, free of charge, to any person obtaining a copy of
this software and associated documentation files (the "Software"), to deal in
the Software without restriction, including without limitation the rights to
use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of
the Software, and to permit persons to whom the Software is furnished to do so,
subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS
FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR
COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER
IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN
CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.
