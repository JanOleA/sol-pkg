# sol-pkg

A package installer for a BLFS system built on LFS: a database of packages
(sources, checksums and build steps taken from the BLFS, SLFS and LFS books) and
a runner that builds and installs them one at a time, keeping a record of what
was installed and which files each package owns.

It runs on Python 3.11 or later with only the standard library, also in the LFS
chroot, where Python has no ssl, zlib, bz2 or lzma modules.

## Documentation

| file | for |
|---|---|
| [docs/using.md](docs/using.md) | installing packages: settings, system.toml, options, plans, running and resuming, rebuilds, the install records |
| [docs/packages.md](docs/packages.md) | writing a package file: the format, steps, tags, placeholders, config files, options, rebuilds, loop pages |
| [docs/maintaining.md](docs/maintaining.md) | keeping the databases in step with the books: importing drafts, bookdiff, the repository layout, tests |
| [docs/new-book-version.md](docs/new-book-version.md) | a checklist for moving to a new release of the books: what bookdiff doesn't report |
| [docs/lfs.md](docs/lfs.md) | lfs_db: building LFS chapter 8 in the chroot; lfs_tools_db: chapters 5 to 7 |
| [docs/install-lfs.md](docs/install-lfs.md) | a guide: installing LFS from a live system, following the book section by section |
| [docs/install-lfs-quick.md](docs/install-lfs-quick.md) | the same in as few commands as possible |

## Installing

`install.sh` copies the tool (`lib/`), the databases (`db/`) and the
documentation to `/usr/lib/sol-pkg/`, about 3 MB, with `/usr/bin/sol-pkg`
linked to it. Run it from a checkout or from an unpacked release tarball
(`sol-pkg-VERSION.tar.xz`, on the GitHub releases page). `PREFIX=/usr/local` installs elsewhere,
`DESTDIR=/mnt/lfs` under another root, and `--with-dev` adds the maintainer
scripts and the tests (not the books). Settings and choices live in
`/etc/sol-pkg/` and are left alone. It also installs bash and zsh completion
(see [docs/using.md](docs/using.md#shell-completion)).

```
./install.sh                     # as root, from a checkout or a release tarball
sol-pkg settings                 # check where everything is
sol-pkg sync                     # later: update to the latest release (as root)
```

`sol-pkg sync` in an installed copy downloads the latest release, checks its
sha256 and runs its `install.sh` with the same prefix (`--check` only says
whether there is one). Where there is no network or ssl, as in the LFS chroot,
copy the tarball in and use `sol-pkg sync --from sol-pkg-VERSION.tar.xz`.

A git checkout can also be used as it is, with `sol-pkg sync` (git pull) to
update it: link `lib/sol-pkg` into the `PATH`, e.g.
`ln -s $PWD/lib/sol-pkg /usr/local/bin/sol-pkg`.

### First install

On a new system, create an empty install database before the first install:

```
mkdir -p /var/lib/sol-pkg
echo '{"installed_groups": [], "installed_packages": {}}' > /var/lib/sol-pkg/installed.json
```

Then, as root:

```
sol-pkg deps git                 # what installing git takes, in build order
sol-pkg install git --with-deps  # install that plan
```

## Commands

`sol-pkg` hands each command to the script that does the work, so it can be run
from any directory. `sol-pkg help COMMAND` shows the full help of that script.

```
sol-pkg install zsh [--skip-tests ...]   build and install
sol-pkg install curl nss brotli          several: just these (installed ones again, e.g. updates), in
                                         the order they need each other, with one plan and summary
sol-pkg install git --with-deps          git's missing dependencies first, then git
sol-pkg install plasma-all --only discover  one component of a loop page again
sol-pkg steps zsh                        what would run, with placeholders filled in
sol-pkg download zsh                     only fetch the sources (no root needed)
sol-pkg status                           the install running now, e.g. from another terminal
sol-pkg --version                        the version, with the git commit

sol-pkg list                             installed packages
sol-pkg list py 'lib*'                   ... matching part of the name or a glob, any case
sol-pkg list --outdated                  ... whose version differs from install_db
sol-pkg list --needs-rebuild             ... to rebuild since a package listing them in
                                         meta.rebuilds was installed
sol-pkg list --options-changed           ... that a build today would give other options
sol-pkg info zsh wget                    version, dependencies, install date, options, build time
sol-pkg files zsh                        the files zsh installed
sol-pkg files zsh --modified             ... only those that were there before it (--created:
                                         the others)
sol-pkg owner /usr/bin/zsh               which package installed a file
sol-pkg available                        packages in install_db not installed yet, with
                                         their missing required dependencies
sol-pkg available --ready                ... only those that can be built now
sol-pkg deps git                         what installing git takes, in build order
sol-pkg deps git --no-recommended --with doxygen
sol-pkg deps @packages.txt               package names from a file (# comments left out)
sol-pkg kernel @packages.txt --with-deps the kernel options their plan needs, where menuconfig
                                         has them, checked against the running kernel
sol-pkg choices ffmpeg                   what there is to choose for ffmpeg, with the book's
                                         remarks, and what system.toml decides
sol-pkg choices                          what system.toml sets, checked against install_db
sol-pkg add pip=25.2                     record a package installed by hand
sol-pkg forget pyyaml                    drop an install record (a mistaken or duplicate add);
                                         files are left alone, --force for runner installs
sol-pkg unmark gdk-pixbuf                drop a rebuild mark without rebuilding
sol-pkg rebuild [--dry-run]              rebuild every package marked for a rebuild,
                                         lfs_db's first (--dry-run: the plans)
sol-pkg upgrade [--dry-run]              install every newer version the databases have,
                                         and rebuild the marked packages, lfs_db's first
sol-pkg settings                         the settings in effect and where each comes from

sol-pkg sync                             git pull --ff-only in a git checkout; the latest
                                         release in an installed copy
sol-pkg validate [--summary]             check the database (warnings grouped with --summary)
sol-pkg index                            list every package file
sol-pkg import wget                      draft a package from the book (dev/)
sol-pkg promote wget                     move a finished draft into install_db (dev/)
sol-pkg bookdiff [PKG...]                how install_db differs from the books (dev/)
sol-pkg book libdrm -s explanations      a package's book page: in the browser, or as text (dev/)
sol-pkg logcheck LOGS --files DIR --installed FILE
                                         what a machine's builds didn't find (dev/)
sol-pkg logcheck --rebuilds              on a build machine: what to rebuild for dependencies
                                         installed after it (--with-dev)
sol-pkg test                             the tools' own tests (tests/)
sol-pkg --db lfs_db deps e2fsprogs       any command on another package database (LFS chapter 8)
```

## Not done yet

- There is no uninstall yet. File lists tell created files apart from modified
  ones only for packages installed since that was added.

## Thanks

The people behind [LFS and BLFS](https://www.linuxfromscratch.org/) and [SLFS](https://glfs-book.github.io/slfs/) deserve the greatest thanks for their amazing work.
Pretty much every build step in this repo comes straight from their books. sol-pkg just helps me automate the installation, resolve dependencies, and track changes.
The effort the book teams put in, release after release, is a lot of work, and the books are all extremely good.
I've learned more about how a Linux system fits together from them, than from anything else. Thanks!

## License

sol-pkg is under the [MIT License](LICENSE). The package databases are adapted
from the LFS, BLFS and SLFS books: their build steps and configuration files are
under the books' MIT License, and their text and data under the books' Creative
Commons Attribution-NonCommercial-ShareAlike 2.0 License. [NOTICE.md](NOTICE.md)
has the details and the books' copyright notices. sol-pkg is not part of the
Linux From Scratch project, nor endorsed by it.

## AI usage disclaimer
Claude has been of immense help in producing this project.

I have had multiple back-and-forths with it, tested the project extensively myself, investigated the AI-written code thoroughly, and have run the whole install from scratch on my own hardware.

Could I have coded it all myself? Yes, but it would have taken way longer, and probably been a lot less documented.