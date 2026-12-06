# Review: recommended-dependency switches made into options (commit 2709ae1)

## Check the diff

```
git show 2709ae1                       # the whole change (22 files, +308/-50)
git show 2709ae1 --stat
git show 2709ae1 -- '*/vlc.json'       # one package
git show 2709ae1 --word-diff=color     # easier to spot the {opt:NAME} edits
```

Then check that the result is what you expect:

```
./lib/sol-pkg test
./lib/sol-pkg validate --summary        # expect 0 errors, 795 warnings
./lib/sol-pkg bookdiff -v vlc gnutls cyrus-sasl libraw   # the switches are gone
./lib/sol-pkg steps vlc                 # dependencies missing: every --disable-*
./lib/sol-pkg steps vlc --opt a52,ffmpeg   # those switches dropped
```

On a build machine, `steps` shows the "on" texts for whatever is installed.

## What changed

Every switch the book tied to a recommended or optional dependency is now an
option with `needs` and no `default`. Such an option is on when its needs are
installed (or in the plan), so a full system builds exactly as before. If the
dependency is missing (`--no-recommended`, `without`), the option's off text
goes in, or the switch is left out where the book says to remove it.

Switches that used to be written straight into the command:

| Package     | Option             | Needs                   | Switch                                   |
|-------------|--------------------|-------------------------|------------------------------------------|
| colord      | vapi               | vala                    | `-D vapi=true/false`                     |
| cyrus-sasl  | lmdb               | lmdb                    | `--with-dblib=lmdb`, off `=gdbm`         |
| doxygen     | build-wizard       | qt6                     | `-D build_wizard=ON -D force_qt=Qt6` / `OFF` |
| gnutls      | p11-kit            | p11-kit                 | trust store on, off `--without-p11-kit`  |
| gs          | system-libtiff     | tiff                    | system libtiff                           |
| gtk4        | vulkan             | glslc, vulkan-loader    | `-D vulkan=enabled/disabled`             |
| imath       | python             | numpy                   | `-D PYTHON=ON/OFF`                       |
| libraw      | jpeg, jasper, lcms | each library            | enables when installed                   |
| polkit      | man                | libxslt, docbook-xsl    | `-D man=true/false`                      |
| wireplumber | system-lua         | lua                     | system Lua (see the caveats)             |

Book choices ("use this if you don't have X") that are now options:

- bluez: manpages (docutils; off `--disable-manpages`)
- exiv2: brotli, inih
- gcr: gtk (gtk3)
- glycin: vapi (vala)
- gnome-desktop: gtk4, legacy-library (gtk3)
- gpgme: gpg-test (gnupg)
- pulseaudio: man (perl-xml-parser)
- pygobject3: pycairo
- vala: valadoc (graphviz)
- vlc: a52, alsa, ffmpeg (off `--disable-avcodec --disable-swscale`),
  libgcrypt, mad, vpx
- xorg-server, xwayland: secure-rpc (libtirpc)

For packages that had no options before, `options` sits just before
`installation`. Nothing else in the files was reformatted.

## Things worth a look

- **wireplumber:** with `system-lua` off, meson downloads Lua itself, as the
  book says. That needs the network, so it fails in the chroot.
- **vlc `--disable-xcb`:** left out. It would need X listed as a vlc
  dependency, and the book doesn't list it. vlc's configure finds xcb itself.
- **What bookdiff still lists for these packages:** feature choices
  nobody has asked for (gtk4's tracker, polkit's examples, ...), and the
  gi-docgen ones, which are already behind `[opt:docs,if:gi-docgen]`.
