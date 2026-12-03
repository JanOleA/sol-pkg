#!/bin/bash
# Make a release tarball: dist/sol-pkg-VERSION.tar.xz, from the tag vVERSION.
#
#   dev/release.sh VERSION      e.g. dev/release.sh 0.2.0
#
# Before: set lib/VERSION to VERSION and commit it. The script then checks that
# the working tree has no uncommitted changes and that the tests and validate
# pass, tags HEAD as vVERSION (annotated; an existing tag must already point at
# HEAD), and writes from the tag, with git archive:
#
#   dist/sol-pkg-VERSION.tar.xz          unpacks into sol-pkg-VERSION/
#   dist/sol-pkg-VERSION.tar.xz.sha256
#   dist/sol-pkg-VERSION.tar.xz.md5      the books' checksum, for a package file
#
# Then it updates sol-pkg's own package file (db/install_db/system-utilities/
# sol-pkg.json) to the new version, checksum and size; commit that once the
# release is published. (A tarball can't hold its own checksum, so the package
# file always describes the latest published release, and a release's tarball
# holds the file for the release before it.)
#
# The tarball holds what git holds at the tag (.gitattributes leaves out a few
# repo-only files and writes the commit into lib/VERSION.git). The script checks
# that the unpacked copy reports "VERSION (git COMMIT)". It pushes nothing: it
# prints the commands for that.
set -eu

die() { echo "release.sh: $*" >&2; exit 1; }

[ $# -eq 1 ] || { sed -n '2,/^set -eu/{/^set -eu/d;s/^# \{0,1\}//;p}' "$0"; exit 2; }
version=$1
[[ $version =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || die "VERSION looks like 0.2.0, not '$version'"

top=$(cd "$(dirname "$0")/.." && pwd -P)
cd "$top"
git rev-parse --git-dir > /dev/null 2>&1 || die "$top is not a git checkout"

have=$(tr -d '[:space:]' < lib/VERSION)
[ "$have" = "$version" ] || die "lib/VERSION says $have; set it to $version and commit that first"
git diff --quiet HEAD -- || die "uncommitted changes (git status); commit or stash them first"

tag=v$version
head=$(git rev-parse HEAD)
if git rev-parse -q --verify "refs/tags/$tag" > /dev/null; then
    [ "$(git rev-parse "$tag^{commit}")" = "$head" ] || die "$tag exists and isn't HEAD"
    new_tag=no
else
    new_tag=yes
fi

echo "Running the tests and validate ..."
./lib/sol-pkg test > /dev/null 2>&1 || die "the tests fail (./lib/sol-pkg test)"
./lib/sol-pkg validate > /dev/null 2>&1 || die "validate fails (./lib/sol-pkg validate)"

if [ $new_tag = yes ]; then
    git tag -a "$tag" -m "sol-pkg $version"
    echo "Tagged $tag at $(git rev-parse --short HEAD)."
fi

name=sol-pkg-$version
mkdir -p dist
tarball=dist/$name.tar.xz
git archive --format=tar --prefix="$name/" "$tag" | xz -9 > "$tarball.tmp"
mv -f "$tarball.tmp" "$tarball"
(cd dist && sha256sum "$name.tar.xz" > "$name.tar.xz.sha256" && md5sum "$name.tar.xz" > "$name.tar.xz.md5")

# the unpacked tarball must know its version without .git
check=$(mktemp -d)
trap 'rm -rf "$check"' EXIT
tar -xf "$tarball" -C "$check"
want="$version (git $(git rev-parse --short=7 "$tag^{commit}"))"
got=$(python3 "$check/$name/lib/version.py")
[ "$got" = "$want" ] || die "the unpacked tarball says '$got', not '$want'"

# sol-pkg's own package file: now this release
package=db/install_db/system-utilities/sol-pkg.json
python3 - "$package" "$version" "$(cut -d' ' -f1 "dist/$name.tar.xz.md5")" "$tarball" << 'EOF'
import json, os, sys
path, version, md5, tarball = sys.argv[1:]
with open(path) as f:
    data = json.load(f)
data["meta"]["version"] = version
data["download"][0]["sums"] = {"md5sum": md5}
data["dl_size"] = max(0.1, round(os.path.getsize(tarball) / 1e6, 1))
with open(path, "w") as f:
    f.write(json.dumps(data, indent=4, ensure_ascii=False) + "\n")
EOF

echo
echo "$tarball ($(du -h "$tarball" | cut -f1)): sol-pkg $got"
echo "  sha256 $(cut -d' ' -f1 "dist/$name.tar.xz.sha256")"
echo "  md5    $(cut -d' ' -f1 "dist/$name.tar.xz.md5")"
echo
echo "To publish:"
echo "  git push origin $tag"
echo "  gh release create $tag $tarball $tarball.sha256 --title 'sol-pkg $version' --notes '...'"
echo "then commit $package (updated to $version):"
echo "  git commit -m 'sol-pkg: $version' $package"
