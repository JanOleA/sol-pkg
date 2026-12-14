#!/bin/sh
# Install sol-pkg: the tool (lib/, with the sol-pkg command), the package databases (db/),
# docs/ and examples/, without the books, drafts and maintainer tools.
#
#   ./install.sh [--with-dev]
#
#   PREFIX=/usr (default)   installs into $PREFIX/lib/sol-pkg, with $PREFIX/bin/sol-pkg
#                           a symlink to lib/sol-pkg there
#   DESTDIR=DIR             installs under DIR (for packaging, or into /mnt/lfs)
#   --with-dev              also the maintainer tools (import, bookdiff) and the tests;
#                           the books are not copied (put them in dev/books/ there)
#
# Shell completion: /etc/bash_completion.d/sol-pkg (bash; sourced by
# bash-startup-files' /etc/bashrc with its completions option) and
# $PREFIX/share/zsh/site-functions/_sol-pkg (zsh, after compinit).
#
# Run it again to update: lib/ and db/ are replaced, so files removed here go
# there too. Settings and package choices live in /etc/sol-pkg/ and are left
# alone; the examples are copied to $PREFIX/lib/sol-pkg/.
set -eu

src=$(cd "$(dirname "$0")" && pwd -P)
prefix=${PREFIX:-/usr}
dest="${DESTDIR:-}$prefix/lib/sol-pkg"
bin="${DESTDIR:-}$prefix/bin"
with_dev=no

for arg in "$@"; do
    case $arg in
        --with-dev) with_dev=yes ;;
        -h|--help) sed -n '2,/^set -eu/{/^set -eu/d;s/^# \{0,1\}//;p}' "$0"; exit 0 ;;
        *) echo "install.sh: unknown argument '$arg' (--with-dev, --help)" >&2; exit 2 ;;
    esac
done

# copy_dir SRC DEST: DEST becomes a copy of SRC, without Python caches
copy_dir() {
    rm -rf "$2"
    cp -R "$1" "$2"
    find "$2" -name __pycache__ -prune -exec rm -rf {} +
}

mkdir -p "$dest" "$bin"
copy_dir "$src/lib" "$dest/lib"
chmod 755 "$dest/lib/sol-pkg"
copy_dir "$src/db" "$dest/db"
copy_dir "$src/docs" "$dest/docs"
copy_dir "$src/examples" "$dest/examples"
cp "$src/system.toml.example" "$src/lfs.toml.example" "$src/lfs-host.toml.example" "$src/README.md" "$src/LICENSE" "$src/NOTICE.md" "$dest/"
# the version with the commit it came from, since the copy has no .git
python3 "$src/lib/version.py" > "$dest/lib/VERSION"

if [ "$with_dev" = yes ]; then
    mkdir -p "$dest/dev"
    cp "$src"/dev/*.py "$dest/dev/"
    copy_dir "$src/tests" "$dest/tests"
else
    rm -rf "$dest/dev" "$dest/tests"
fi

ln -sfn ../lib/sol-pkg/lib/sol-pkg "$bin/sol-pkg"  # relative: also right under DESTDIR

bash_comp="${DESTDIR:-}/etc/bash_completion.d"
zsh_comp="${DESTDIR:-}$prefix/share/zsh/site-functions"
mkdir -p "$bash_comp" "$zsh_comp"
cp "$src/lib/completion/sol-pkg.bash" "$bash_comp/sol-pkg"
cp "$src/lib/completion/_sol-pkg" "$zsh_comp/_sol-pkg"

echo "Installed sol-pkg $(cat "$dest/lib/VERSION") in $dest ($bin/sol-pkg)."
[ -e "${DESTDIR:-}/etc/sol-pkg/system.toml" ] ||
    echo "No /etc/sol-pkg/system.toml yet: start from $prefix/lib/sol-pkg/system.toml.example."
