# Package files

How a package is written. A package is one file,
`db/install_db/<category>/<pkg>.json`, that follows the book's page; what
differs from the book on purpose is recorded with a reason (see
[maintaining.md](maintaining.md#comparing-with-the-books)).
[db/install_db/item_example.json](../db/install_db/item_example.json) uses every
feature, and `sol-pkg validate` checks all of this.

- [Format](#format)
  - [Dependencies](#dependencies)
- [Steps](#steps)
- [Tags](#tags)
- [Placeholders](#placeholders)
- [Config files](#config-files)
- [Options](#options)
- [Rebuilds](#rebuilds)
- [Kernel options](#kernel-options)
- [Loop pages](#loop-pages)

## Format

| key | required | meaning |
|---|---|---|
| `download` | yes | list of `{"urls": [...], "sums": {...}, "option": NAME}`; the first entry is the source tarball. May be `[]` (below) |
| `dl_size`, `inst_size` | yes | sizes in MB, from the book |
| `sbu`, `sbu_tests` | no | the book's estimated build time in SBU, and the extra time for its tests when the book gives that separately ("add 4.1 SBU for tests"); plans show them in minutes (see [using.md](using.md#settings)). `sbu_tests` only counts if the package has a `[test]` step |
| `meta.version` | yes | the package version; everywhere else, write `{version}` |
| `meta.dependencies` | yes | the packages it needs, by kind: `required`, `recommended` and `optional`, and if needed `runtime` and `one_of` (see [Dependencies](#dependencies)) |
| `meta.license` | no | |
| `meta.dependency_notes` | no | the book's remark on a dependency, by name: `{"libavif": "runtime, deprecated"}`; the importer fills it in, `sol-pkg choices` shows it |
| `meta.dependency_options` | no | dependencies that must be built with some of their options on, by name: `{"libcanberra": ["gtk3"]}` for the book's "libcanberra (built with GTK-3 support)" (see [Options](#options)) |
| `meta.book_differences` | no | differences from the book that are on purpose, with the reason, by the key `sol-pkg bookdiff` prints: `{"version": "10.6p2 fixes CVE-...", "dep:linux-pam": "..."}` (see [maintaining.md](maintaining.md#comparing-with-the-books)) |
| `meta.book_page` | no | for a package made from a book page that isn't a package page (The Bash Shell Startup Files, Which, the Xorg build environment): the book and the page, `"BLFS postlfs/profile.html"`; bookdiff counts it as from the books and only checks that the download's file name is on the page (see [maintaining.md](maintaining.md#packages-outside-the-books)) |
| `meta.upstream` | no | where new versions are announced, for a package not in the books or newer than the book's version, when bookdiff can't work it out from the download URL: `"https://go.dev/dl/"` (`sol-pkg bookdiff --outside` lists it) |
| `meta.provides` | no | packages this one builds too, which then count as installed when it is (or when a plan places it first): `["plasma-activities", "plasma-activities-stats"]` for plasma-all, whose loop builds them; okular and kio-extras require them, and the book has them on pages of their own for when Plasma isn't built yet |
| `meta.rebuilds`, `meta.rebuilds_always` | no | installed packages to rebuild once this one is installed, e.g. `["shadow", "systemd"]` for linux-pam (see [Rebuilds](#rebuilds)) |
| `installation` | yes | the build steps, in order (see [Steps](#steps)) |
| `max_build_jobs` | no | number, or an expression like `"{mem_gb} / 2"`; default and upper limit is nproc + 1 |
| `chroot` | no | `true`: the steps run in the chroot of the database's `lfs_dir`, as root (LFS chapter 7 after changingowner; see [lfs.md](lfs.md#chapter-7-in-the-chroot)) |
| `options` | no | the book's choices for the package (see [Options](#options)) |
| `settings` | no | defaults for the `{setting:NAME}` values its steps use, by name: `{"hostname": {"description": "the computer's name", "default": "lfs"}}` (a string or a list); `--set` and the config file's `[settings]` override them (see [using.md](using.md#choices-systemtoml)) |
| `components` | no | the tarballs a loop page builds (x7lib, frameworks6, plasma-all; see [Loop pages](#loop-pages)) |
| `kernel` | no | the kernel options the package needs, and what for (see [Kernel options](#kernel-options)) |
| `notes` | no | printed after a successful install |
| `installed_programs`, `installed_libraries`, `installed_directories` | no | from the book's "Contents" section |

**Package names** are the file names: `shells/zsh.json` is `zsh`. Dependencies and
`if:`/`if-not:` tags use these names.

**Downloads.** Every download is needed for an install, except those with
`"option": NAME`, which are only needed when that option is on. The local file name
is the last part of the URL (without any `?query`); all mirrors of one download
must have the same file name. Use `md5sum` (what BLFS lists) or `sha256sum`.

A package with `"download": []` has no source: its steps run in an empty
directory. That suits a package that only installs config files, and setup
pages such as the Xorg build environment (`xorg-env`), so packages can depend
on them.

### Dependencies

`meta.dependencies` has the book's three kinds, each a list of package names, and
two lists that say more about names in those:

```json
"dependencies": {
    "required": ["libpng", "gtk3", "gtk4"],
    "recommended": ["cups-filters"],
    "optional": [],
    "runtime": ["cups-filters"],
    "one_of": [["gtk3", "gtk4"]]
}
```

- `required`, `recommended`, `optional`: always there, as the book lists them.
- `runtime` (if any): the ones only needed to run the package, not to build it, or
  that the book says to install after it (cups's "Required (Postinstall)"
  cups-filters). They are installed after the package.
- `one_of` (if any): groups of alternatives, any one of which will do. A group's
  names are all in the same kind list. A package may be in two groups, as Mesa is
  in scenefx's `[["libgbm", "mesa"], ["libglvnd", "mesa"]]`.

[internals.md](internals.md#which-dependencies-a-plan-has) has how a plan uses them.

## Steps

Each step is one string, `role[tags]: command`:

```
"user: ./configure --prefix=/usr"
"user[test]: make check"
"root: make install"
```

- `user:` runs as the build user (`builder`), `root:` as root.
- Each step runs in its own `bash -eo pipefail`, but the current directory and
  shell variables carry over to the next step, so `cd build` or
  `export FOO=bar` keep working, also when the next step runs as the other user.
  A step that fails carries nothing over. The directory stack and shell
  functions are not carried over either, so keep `pushd … popd` in one step.
- Each step first sources `/etc/profile` (and so `/etc/profile.d/*.sh`), like a
  login shell. Variables that packages put there, such as `/opt/rustc/bin` in
  `PATH` from rustc or `XORG_PREFIX`, are set without the package listing them.
  Only variables a step changes are carried over; the rest come from the
  profile again, for the step's own user. A carried `PATH` keeps the
  directories the profile adds for that user (`/usr/sbin` for root). The umask
  is always 022, whatever `umask.sh` says.
- Root steps get `TAR_OPTIONS=--no-same-owner`, so a tarball a step unpacks into
  the system, such as alsa-lib's alsa-ucm-conf into `/usr/share/alsa`, is owned by
  root and not by whoever made the tarball. After each root step the source tree
  goes back to the build user, except files hard-linked into it from elsewhere
  (rust's install links `/usr/bin/llc` and other LLVM tools into its tree).
- The source tarball is unpacked in `/blfs_sources`, and the first step starts in
  the unpacked directory, so the book's `../foo.patch` paths work as written.
  It may also be a `.zip` (the DocBook packages), which needs no extra step.
  A zip with its files at the top instead of in one directory, like
  `docbook-xml-4.5.zip`, is unpacked into `/blfs_sources/<name>-<version>`,
  which is what the book does by hand with `python3 -m zipfile -e`.
- A step may span several lines (`\n` in the JSON), e.g. for a heredoc.
- Don't end a step with `&&`; split it into steps or join the lines.
- A step that starts a process in the background (`Xvfb &`) must stop it even
  when a later command fails (`trap 'kill $PID' EXIT`): the runner reads the
  step's output until every process holding it has exited.

## Tags

| tag | effect |
|---|---|
| `opt:NAME` | runs only when option NAME is on (`opt:docs`, `opt:tests`, or one of the package's `options`) |
| `opt-not:NAME` | runs only when option NAME is off |
| `test` | skipped with `--skip-tests` |
| `critical` | a test suite the book says not to skip (LFS's glibc, binutils, gcc, gmp and mpfr): it runs even with `--skip-tests`, and with `may-fail` a failure counts as a test's, so the build still counts as complete for its stale report and rebuild marks |
| `may-fail` | if it fails, the install continues and the failure is recorded |
| `if:PKG` | runs only if PKG is in `installed.json`. PKG may be another database's: install_db's appstream and efibootmgr use `if:sol-release` (lfs_db's), and the validator only warns about a PKG that no database has and isn't installed |
| `if-not:PKG` | runs only if PKG is not in `installed.json` |
| `graphical` | runs only in a graphical session (`DISPLAY` or `WAYLAND_DISPLAY` set when sol-pkg starts), with `DISPLAY`, `WAYLAND_DISPLAY`, `XAUTHORITY` and `XDG_RUNTIME_DIR` passed on; from a text console it's skipped, with a note |
| `session-bus` | runs under `dbus-run-session`, with a D-Bus session bus of its own (the build user can't use the desktop's) |
| `matches-fail` | for a check such as the book's `grep "Timed out" ...`: finding nothing (exit 1) counts as a pass and finding something (exit 0) as a failure, so with `may-fail` the summary lists it only when there was something to find |

A `test` or `may-fail` step that writes its output to a file instead of the
log (vim's `make test &> vim-test.log`, `| tee check.log`) gets that file copied
next to the step's log as `NN-NAME`, since the source tree is removed after the
install.

Tags combine, e.g. `user[test,may-fail]: make check`. A step runs only if
all of its tags allow it, so `[if:doxygen,if:graphviz]` needs both packages.
For tests the book says need "an active graphical session with a bus address"
(NetworkManager, cups, pygobject3) that is `[test,graphical,session-bus]`; the
importer adds both from the book's sentence.

`if:` and `if-not:` together choose between two versions of a step:

```
"user[if:doxygen]: ./configure --prefix=/usr --enable-docs",
"user[if-not:doxygen]: ./configure --prefix=/usr --disable-docs",
```

## Placeholders

| placeholder | value | allowed in |
|---|---|---|
| `{version}` | `meta.version` | steps, notes, download URLs, `installed_*` |
| `{build_jobs}` | from `max_build_jobs` and the machine | steps, notes |
| `{nproc}`, `{mem_gb}` | CPU count, memory in GB | steps, notes, `max_build_jobs` |
| `{setting:NAME}` | `--set NAME=VALUE`, else `NAME` in the config file's `[settings]`, else the package's `settings` default (a list: space-separated, unquoted); a step that runs without any is an error | steps |
| `{opt:NAME}` | the option's `on` or `off` text (see [Options](#options)) | steps |

Shell variables such as `${FOO}` and brace expansions like `zsh.{html,txt}` are left
alone.

## Config files

Config files the book creates with `cat > /etc/... << "EOF"` go in the package's
files directory instead, and the step names them:

```
"root: {config-file:etc/pam.d/system-auth}"                  -> /etc/pam.d/system-auth, mode 644
"root: {config-file:test/other,/etc/pam.d/other}"            -> a different destination
"root: {config-file:etc/foo/secret.conf,/etc/foo/secret.conf,600}"
```

The source path is relative to the files directory (`security/linux-pam/` for
`security/linux-pam.json`). It must be the whole step. The validator warns
about files in the directory that no step uses.

## Options

The book offers choices for many packages: steps to run only if you want them
(documentation, extra test suites, starting a daemon at boot, extra components,
configuration files), and build switches to add or change ("Command
Explanations"). Each such choice is an option, never written straight into a
command (a test checks this). The package lists them under `"options"`, with the
book's reason as the description:

```json
"options": {
    "wallpaper": {
        "description": "the wallpaper portal, which is only for GNOME",
        "needs": ["gnome-desktop"],
        "on": "-D wallpaper=enabled",
        "off": "-D wallpaper=disabled"
    },
    "gtk-doc": {
        "description": "build the API documentation",
        "on": "-D gtk_doc=true",
        "needs": ["gtk-doc"],
        "default": false
    },
    "service": {"description": "install and enable sshd.service: to start the SSH server at boot"}
}
```

- A step tagged `[opt:NAME]` runs only when the option is on, `[opt-not:NAME]`
  only when it is off; `{opt:NAME}` in a command is replaced by its `on` or `off`
  text (which may use `{version}`). A download with `"option": NAME` is only
  needed when it is on.
- `needs` lists what the option needs; without a `default`, the option is on
  when all of it is installed. Give `"default": false` to an option that should
  stay off until asked for, even then (documentation, say). A need may also be
  a package built with one of its options: `"appstream:qt"`.
- `docs` (extra documentation) and `tests` (extra test suites: very long ones,
  or ones that fetch data or modules from the network) exist in every package
  that uses them, without being listed; both are off unless switched on.
  `[opt:tests]` steps must also carry `[test]`, so `--skip-tests` leaves them
  out. A `docs` or `tests` defined with `needs` must also have
  `"default": false` (the validator checks); a package's ordinary test suite
  that is only built when its dependency is there (libusb: umockdev) gets
  another name, `tests-build`, without a default. `service` (install and enable
  the package's systemd unit) is the third name shared across packages.
- Man pages are not `docs`: a `man` option (libxslt and docbook-xsl, scdoc,
  XML::Parser, ...) has no default, so they are built whenever the tools are
  there, even where the book says "if you wish to". They are small, quick to
  make, and used every day; API documentation and the like stays `docs`.

When the book says a dependency has to be built with something ("libcanberra
(built with GTK-3 support)" on notification-daemon's page), and that something
is one of the dependency's options, list it in the depending package's
`meta.dependency_options`:

```json
"meta": {
    "dependencies": {"required": ["gtk3", "libcanberra"], "recommended": [], "optional": []},
    "dependency_options": {"libcanberra": ["gtk3"]}
}
```

A plan that pulls libcanberra in for notification-daemon then builds it with
`gtk3` on, like an option's `"libcanberra:gtk3"` need. The dependency stays in
`meta.dependencies` as the book lists it. The importer adds a `_review` note for
each "built with" remark; if the dependency has no option for it, add one when
the book offers the switch (libcanberra's `--disable-gtk3`), or leave it as a
`dependency_notes` remark. The validator checks that the option exists.

How an option is switched on or off is in [using.md](using.md#options).

## Rebuilds

When the book says to rebuild packages after this one (Shadow and systemd
after Linux-PAM, Mesa after Vulkan-Loader, cairo after HarfBuzz), list them in
the *triggering* package's `meta.rebuilds`:

```
linux-pam.json:   "rebuilds": ["shadow", "systemd"]
harfbuzz.json:    "rebuilds": ["cairo"]
```

`meta.rebuilds_always` lists those to rebuild whenever they are installed, not
only when a plan needs them: linux-pam's shadow and systemd, which only use PAM
once rebuilt. What a plan does with these is in [internals.md](internals.md#rebuilds-in-a-plan).

The same entries break dependency cycles. cairo recommends harfbuzz and harfbuzz
recommends cairo; since harfbuzz rebuilds cairo, the plan is cairo, harfbuzz,
cairo again. Steps tagged `if-not:harfbuzz` / `if:harfbuzz` pick the right
switches for each build.

The importer can't fill `rebuilds` in, but it adds a `_review` note for each
sentence in the book about rebuilding a package after another, or about a cycle.

## Kernel options

What the book's "Kernel Configuration" section asks for, and what its text says
a feature or a test needs, goes in `kernel`: a list of groups, each with what
it is for. `sol-pkg kernel` shows them under the menus `make menuconfig` has
them in, and checks a kernel configuration (see
[using.md](using.md#kernel-options)).

```
"kernel": [
    {"for": "mounting FUSE file systems", "config": {"FUSE_FS": "y/m"}},
    {"for": "test_cuse fails without CUSE", "when": "test",
     "config": {"FUSE_FS": "y/m", "CUSE": "y/m"}},
    {"for": "the DRM driver for your GPU, by Mesa's Gallium3D driver: ...", "any": true,
     "config": {"DRM_RADEON": "y/m", "DRM_AMDGPU": "y/m", "DRM_I915": "y/m", "DRM_VGEM": "y"}},
    {"for": "radeonsi on every GPU amdgpu supports: the display engine", "when": "kernel:DRM_AMDGPU",
     "config": {"DRM_AMD_DC": "y"}}
]
```

| key | meaning |
|---|---|
| `for` | what the options are for, in a few words (the book's reason; "the tests" is said by `when`) |
| `config` | symbol (without `CONFIG_`) -> value: `y` built in, `m` a module, `y/m` either, `n` off, `=TEXT` a string option set to TEXT (`"DRM_PANIC_SCREEN": "=kmsg"`), `has:WORD` a list with WORD in it (`"LSM": "has:landlock"`) |
| `when` | tags, comma-separated, as on steps: `test` (only when a test step runs: not with `--skip-tests`, and not when the test steps' `opt:` tags are off), `opt:NAME`/`opt-not:NAME`, `if:PKG`/`if-not:PKG`, and `kernel:SYMBOL`: only when the configuration has SYMBOL (what a driver needs on top of itself) |
| `any` | one of them is enough: the driver for your hardware |
| `optional` | worth having, not needed: the book's "optionally" and "if needed", one test of many, a fallback |

The book's markers translate as `<*/M>` `y/m`, `<*>` `[*]` `-*-` `y`, `<M>` `m`,
`[ ]` `n`, `(text)` `=text`. Its `< /*/M>` and `[ /*]` ("as your hardware needs")
become an `any` group, or an `optional` one. The menus above an option the book
shows with a marker (`[*] Networking support`) are listed too: the check would
call them missing anyway, since what is in them can't be set without them.

Options a book names only in its text ("the test named X fails if the kernel
does not have CONFIG_Y") belong here too, usually `"when": "test"` and
`"optional": true`. A package outside the books lists what upstream says it
needs.

Where each symbol is in the menus comes from the database's `kernel.json`,
which `dev/kernel_menus.py` writes from a kernel tree's Kconfig; `sol-pkg
validate` reports a symbol it doesn't have (see
[maintaining.md](maintaining.md#kernel-options)). Its `system` list, in the same
form, holds what the system itself needs: lfs_db's is LFS's chapter 10.3, and
lfs_tools_db's what LFS 2.2 asks of the host.

## Loop pages

Seven pages build a list of tarballs in one loop (`x7lib`, `x7app`, `x7font`,
`x7legacy`, `xcb-utilities`, `frameworks6`, `plasma-all`). Each is one package
whose `components` say what to download and build; a `{components}` step in
`installation` says when (steps before and after it run once). See
[components.py](../lib/components.py) for the format:

```json
"components": {
    "url": "https://www.x.org/pub/individual/lib/{file}",
    "steps": ["user: ./configure $XORG_CONFIG {args}", "user: make -j{build_jobs}", "root: make install"],
    "list": [
        {"name": "libXt", "version": "1.3.1", "md5sum": "...", "args": "--with-appdefaultdir=/etc/X11/app-defaults"},
        {"name": "libpciaccess", "version": "0.19", "md5sum": "...", "steps": ["user: meson setup ...", "..."]},
        {"name": "breeze-icons", "md5sum": "...", "skip": "its own package"},
        {"name": "discover", "md5sum": "...", "option": "discover"}
    ]
},
"installation": ["root: {components}", "root: ..."]
```

- A component's `version` defaults to the package's (all of KDE's are the
  same; every Xorg library has its own). In its steps `{version}` and `{name}`
  are the component's.
- `skip` keeps a component the book comments out in the list, with the reason,
  so bookdiff can still compare the list; `option` builds it only when that
  option is on (plasma-all's discover, flatpak-kcm, plasma-sdk, and
  print-manager with printing). A component's own `steps` may carry option
  tags too: xdg-desktop-portal-kde's `[opt-not:printing]` steps take its print
  portal out when Qt has no CUPS support.
- The runner unpacks each component in the sources directory, runs its steps
  there, and removes the tree after it (`--keep` keeps them). `--resume`
  continues at the step that failed, inside the component it was building.
  `sol-pkg steps` lists every step, a component whose steps are all skipped on
  one line, and the components that aren't built.
- The install record lists the components built, with their versions
  (`sol-pkg info`). The file list covers the whole set.
- `sol-pkg install PKG --only COMPONENT,...` builds some of them again on
  their own (see [using.md](using.md#rebuilding-some-components-of-a-loop-page)).
- The BLFS KF6 and Plasma pages run plain `make`; their package files run
  `make -j{build_jobs}` instead (as the importer writes any plain `make`), so
  they build in parallel without `parallel_make`.
- `sol-pkg bookdiff` compares the list with the book's (`component:` keys; see
  [maintaining.md](maintaining.md#comparing-with-the-books)).
