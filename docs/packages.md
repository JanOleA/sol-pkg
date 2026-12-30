# Package files

A package is one file, `db/install_db/<category>/<pkg>.json`, that follows the book's
page. What differs from the book on purpose is recorded with a reason (see
[maintaining.md](maintaining.md#comparing-with-the-books)).

[item_example.json](../db/install_db/item_example.json) uses every feature, and
`sol-pkg validate` checks a file against all of this. `sol-pkg import` drafts one from
the book ([maintaining.md](maintaining.md#drafting-packages-from-the-book)).

- [Format](#format)
  - [Downloads](#downloads)
  - [Dependencies](#dependencies)
- [Steps](#steps)
- [Tags](#tags)
- [Placeholders](#placeholders)
- [Config files](#config-files)
- [Options](#options)
  - [Options of a dependency](#options-of-a-dependency)
- [Rebuilds](#rebuilds)
- [Kernel options](#kernel-options)
- [Loop pages](#loop-pages)

## Format

The keys every package has:

| key | meaning |
|---|---|
| `download` | list of `{"urls": [...], "sums": {...}}`; the first is the source tarball, except on a [loop page](#loop-pages) ([below](#downloads)) |
| `dl_size`, `inst_size` | sizes in MB, from the book |
| `meta.version` | the version; everywhere else, write `{version}` |
| `meta.dependencies` | the packages it needs, by kind ([below](#dependencies)) |
| `installation` | the build steps, in order (see [Steps](#steps)) |

Those that change how it is built or planned:

| key | meaning |
|---|---|
| `options` | the book's choices for the package (see [Options](#options)) |
| `settings` | defaults for the `{setting:NAME}` values its steps use: `{"hostname": {"description": "the computer's name", "default": "lfs"}}` (a string or a list) |
| `kernel` | the kernel options it needs, and what for (see [Kernel options](#kernel-options)) |
| `components` | the tarballs a loop page builds (see [Loop pages](#loop-pages)) |
| `max_build_jobs` | a number, or an expression like `"{mem_gb} / 2"`; default and upper limit is nproc + 1 |
| `chroot` | `true`: the steps run in the chroot of `lfs_dir`, as root (see [lfs.md](lfs.md#chapter-7-in-the-chroot)) |
| `meta.rebuilds`, `meta.rebuilds_always` | installed packages to rebuild after this one (see [Rebuilds](#rebuilds)) |
| `meta.provides` | packages this one builds too, which count as installed when it is: plasma-all's `["plasma-activities", "plasma-activities-stats"]`, which have pages of their own in the book |
| `meta.dependency_options` | dependencies that must be built with some of their options on: `{"libcanberra": ["gtk3"]}` (see [Options of a dependency](#options-of-a-dependency)) |

Those for information, and for comparing with the books:

| key | meaning |
|---|---|
| `sbu`, `sbu_tests` | the book's build time in SBU, and the extra time for the tests if it gives that separately; `sbu_tests` only counts with a `[test]` step |
| `sbu_jobs` | the jobs the book timed that with ("using parallelism=8"), only if 8 or more: such times are [learned apart](using.md#learning-the-sbu) |
| `notes` | printed after a successful install |
| `installed_programs`, `installed_libraries`, `installed_directories` | from the book's "Contents" section |
| `meta.license` | the package's license |
| `meta.dependency_notes` | the book's remark on a dependency: `{"libavif": "runtime, deprecated"}`; `sol-pkg choices` shows it |
| `meta.book_differences` | differences from the book that are on purpose, with the reason: `{"version": "10.6p2 fixes CVE-..."}` (see [maintaining.md](maintaining.md#comparing-with-the-books)) |
| `meta.book_page` | the book page of a package that has no package page of its own: `"BLFS postlfs/profile.html"` (see [maintaining.md](maintaining.md#packages-outside-the-books)) |
| `meta.upstream` | where new versions are announced, if bookdiff can't tell from the download URL (see [maintaining.md](maintaining.md#packages-outside-the-books)) |

**Package names** are the file names: `shells/zsh.json` is `zsh`. Dependencies and
`if:`/`if-not:` tags use these names.

### Downloads

- One with `"option": NAME` is only needed when that option is on.
- The local file name is the last part of the URL (without any `?query`), so all mirrors
  of a download must have the same one.
- `sums` has `md5sum` (what BLFS lists) or `sha256sum`.
- With `"download": []`, the steps run in an empty directory. That suits a package that
  only installs config files, and setup pages such as the Xorg build environment
  (`xorg-env`), so packages can depend on them.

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
- A step may span several lines (`\n` in the JSON), e.g. for a heredoc.
- Don't end a step with `&&`; split it into steps or join the lines.

**What carries over.** Each step runs in its own `bash -eo pipefail`, but the current
directory and the shell variables it changed carry over to the next step, also when that
runs as the other user. So `cd build` and `export FOO=bar` keep working. Shell functions
and the directory stack don't, so keep `pushd … popd` in one step. A step that fails
carries nothing over.

**Environment.** Each step first sources `/etc/profile`, like a login shell. Variables that
packages put in `/etc/profile.d/`, such as rustc's `PATH` entry or `XORG_PREFIX`, are set
without the package listing them. A carried `PATH` keeps the directories the profile adds
for the step's user (`/usr/sbin` for root). The umask is always 022.

**Source tree.** The source is unpacked in `/blfs_sources`, and the first step starts in the
unpacked directory, so the book's `../foo.patch` paths work as written. A `.zip` works too;
one with its files at the top, like `docbook-xml-4.5.zip`, is unpacked into
`/blfs_sources/<name>-<version>`.

**Ownership.** After each root step the source tree goes back to the build user, except
files hard-linked into it from elsewhere (rust's install links `/usr/bin/llc`). Root steps
get `TAR_OPTIONS=--no-same-owner`, so what they unpack into the system is root's, not
the owner's that the tarball records.

**Background processes.** A step that starts one (`Xvfb &`) must stop it even when a later
command fails (`trap 'kill $PID' EXIT`): the runner waits until every process holding the
step's output has exited.

## Tags

| tag | effect |
|---|---|
| `opt:NAME`, `opt-not:NAME` | runs only when option NAME is on, or off |
| `if:PKG`, `if-not:PKG` | runs only if PKG is, or isn't, in `installed.json`. PKG may be another database's (`if:sol-release`, lfs_db's) |
| `test` | skipped with `--skip-tests` |
| `critical` | a test suite the book says not to skip (LFS's glibc, binutils, gcc, gmp and mpfr): runs even with `--skip-tests`. Its failure still counts as a test's, so the build counts as complete for stale files and rebuild marks |
| `may-fail` | if it fails, the install continues and the failure is recorded |
| `matches-fail` | for a check such as `grep "Timed out" ...`: finding something is the failure, and finding nothing a pass. With `may-fail`, the summary lists it only when there was something to find |
| `graphical` | runs only in a graphical session (`DISPLAY` or `WAYLAND_DISPLAY` set when sol-pkg starts); skipped with a note otherwise |
| `session-bus` | runs under `dbus-run-session`, with a D-Bus session bus of its own (the build user can't use the desktop's) |

Tags combine, and a step runs only if all of them allow it: `[if:doxygen,if:graphviz]` needs
both packages. Tests the book says need "an active graphical session with a bus address" are
`[test,graphical,session-bus]`.

A `test` or `may-fail` step that writes its output to a file (`make test &> vim-test.log`,
`| tee check.log`) gets that file copied next to its log as `NN-NAME`, since the source tree
is removed after the install.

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
(documentation, long test suites, starting a daemon at boot), and build switches to add
or change ("Command Explanations"). Each one is an option, never written straight into a
command (a test checks this), with the book's reason as its description:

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

| key | meaning |
|---|---|
| `description` | what it does, in the book's words where possible |
| `on`, `off` | the text `{opt:NAME}` in a command becomes when it is on or off (may use `{version}`) |
| `needs` | the packages it needs, or a package built with one of its options: `"appstream:qt"` |
| `default` | `false`: off until asked for, also when what it needs is installed (documentation, say) |

Without a `default`, an option with `needs` is on when all of that is installed. Steps
are tied to an option with `[opt:NAME]` and `[opt-not:NAME]`, and downloads with
`"option": NAME`. [using.md](using.md#options) has how the user switches one on or off.

**Shared names.** These mean the same in every package:

- `docs`: extra documentation. `tests`: extra test suites that are very long, or fetch
  data from the network. Both exist in every package that uses them, without being
  listed, and are off unless switched on. If one is listed with `needs`, it must also
  have `"default": false`. `[opt:tests]` steps must also carry `[test]`.
- `service`: install and enable the package's systemd unit.

Two things that look like them have other names:

- `tests-build`: an ordinary test suite that is only built when its dependency is there
  (libusb: umockdev). It has no default.
- `man`: man pages that need extra tools (libxslt and docbook-xsl, scdoc, ...). It has no
  default either, so they are built whenever the tools are there, even where the book says
  "if you wish to": they are small, quick to make and used every day.

### Options of a dependency

When the book says a dependency has to be built with something ("libcanberra (built with
GTK-3 support)" on notification-daemon's page), and that is one of the dependency's
options, list it in `meta.dependency_options`:

```json
"meta": {
    "dependencies": {"required": ["gtk3", "libcanberra"], "recommended": [], "optional": []},
    "dependency_options": {"libcanberra": ["gtk3"]}
}
```

A plan for notification-daemon then builds libcanberra with `gtk3` on. The dependency
stays in `meta.dependencies` as the book lists it.

The importer adds a `_review` note for each "built with" remark. If the dependency has
no option for it, add one when the book offers the switch (libcanberra's
`--disable-gtk3`), or else leave it as a `dependency_notes` remark.

## Rebuilds

When the book says to rebuild packages after this one (Shadow and systemd
after Linux-PAM, Mesa after Vulkan-Loader, cairo after HarfBuzz), list them in
the *triggering* package's `meta.rebuilds`:

```
linux-pam.json:   "rebuilds": ["shadow", "systemd"]
harfbuzz.json:    "rebuilds": ["cairo"]
```

`meta.rebuilds_always` lists those to rebuild whenever they are installed, not only when
a plan needs them: Linux-PAM's shadow and systemd, which only use PAM once rebuilt.
[internals.md](internals.md#rebuilds-in-a-plan) has what a plan does with both.

The same entries break dependency cycles. Cairo and harfbuzz recommend each other; since
harfbuzz rebuilds cairo, the plan is cairo, harfbuzz, cairo again. Steps tagged
`if-not:harfbuzz` and `if:harfbuzz` pick the right switches for each build.

The importer can't fill `rebuilds` in. It adds a `_review` note for each sentence in the
book about rebuilding a package after another, or about a cycle.

## Kernel options

What the book's "Kernel Configuration" section asks for, and what its text says a
feature or a test needs, goes in `kernel`: a list of groups, each with what it is for.
`sol-pkg kernel` shows them and checks a kernel configuration
([using.md](using.md#kernel-options)).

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

The book's markers become:

| in the book | here |
|---|---|
| `<*/M>` | `y/m` |
| `<*>`, `[*]`, `-*-` | `y` |
| `<M>` | `m` |
| `[ ]` | `n` |
| `(text)` | `=text` |
| `< /*/M>`, `[ /*]` ("as your hardware needs") | an `any` group, or an `optional` one |

- Include the menus above an option that the book shows with a marker (`[*] Networking
  support`): what is in them can't be set without them.
- Options a book names only in its text ("the test named X fails if the kernel does not have
  CONFIG_Y") belong here too, usually with `"when": "test"` and `"optional": true`.
- A package outside the books lists what upstream says it needs.

Where each symbol is in the menus comes from the database's `kernel.json`; `sol-pkg
validate` reports a symbol it doesn't have (see
[maintaining.md](maintaining.md#kernel-options)). Its `system` list, in the same form,
holds what the system itself needs: LFS 10.3 in lfs_db, and what LFS 2.2 asks of the
host in lfs_tools_db.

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

- `version` defaults to the package's (all of KDE's are the same; every Xorg library has
  its own). In a component's steps, `{version}` and `{name}` are the component's.
- `skip` keeps a component the book comments out in the list, with the reason, so
  bookdiff can still compare the list.
- `option` builds it only when that option is on (plasma-all's discover, flatpak-kcm and
  plasma-sdk). A component's own `steps` may have option tags too.
- The runner unpacks each component, runs its steps in its tree, and removes the tree
  (`--keep` keeps them). `--resume` continues at the step that failed, inside its
  component.
- A file a component needs besides its tarball, such as a patch, goes in the package's
  `download`. On a loop page nothing there is unpacked, and a component's steps find it at
  `../FILE` (frameworks6's patch for KHolidays).
- The install record lists the components built, with their versions. The file list
  covers the whole set.
- `sol-pkg install PKG --only COMPONENT,...` builds some of them again on their own (see
  [using.md](using.md#rebuilding-some-components-of-a-loop-page)).
- The BLFS KF6 and Plasma pages run plain `make`; their package files run
  `make -j{build_jobs}` instead (as the importer writes any plain `make`), so
  they build in parallel without `parallel_make`.
- `sol-pkg bookdiff` compares the list with the book's (`component:` keys; see
  [maintaining.md](maintaining.md#comparing-with-the-books)).
