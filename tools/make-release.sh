#!/bin/sh
# make-release.sh - build this repository's three release assets from a checkout:
#   rhapsody-mdd-patcher                       single-file front end (Python zip application)
#   rhapsody-patcher-mdd-linux-VERSION.tar.gz  tool, installer scripts and sources, no Git or Meson needed
#   rhap-mdd-patch-linux-ARCH                  the bare command-line tool
#
#   sh tools/make-release.sh [OUTDIR]           (default OUTDIR: release/)
#
# Needs Meson, a C compiler, Python 3 and GNU tar; common/ must be populated
# (git submodule update --init). The tool is built without Apple's original BootX
# header, as published releases must be. Archive dates come from SOURCE_DATE_EPOCH,
# by default the last commit's date, so a rebuild of the same commit gives the same
# archives (the binary itself depends on the compiler version).
set -eu
cd "$(dirname "$0")/.."
VERSION=$(sed -n "s/^  version : '\([^']*\)',.*/\1/p" meson.build)
OUT=${1:-release}
[ -n "$VERSION" ] || { echo "no version found in meson.build" >&2; exit 1; }
[ -f common/meson.build ] || { echo "common/ is empty: run git submodule update --init" >&2; exit 1; }
SOURCE_DATE_EPOCH=${SOURCE_DATE_EPOCH:-$(git log -1 --format=%ct 2>/dev/null || echo 946684800)}
export SOURCE_DATE_EPOCH

BUILD=build-release
rm -rf "$BUILD"
meson setup "$BUILD" >/dev/null
meson compile -C "$BUILD" >/dev/null
TOOL=$BUILD/rhap-mdd-patch
mkdir -p "$OUT"
cp "$TOOL" "$OUT/rhap-mdd-patch-linux-$(uname -m)"

NAME=rhapsody-patcher-mdd-linux-$VERSION
STAGE=$(mktemp -d)
trap 'rm -rf "$STAGE"' EXIT
D=$STAGE/$NAME
mkdir -p "$D/bin" "$D/installer" "$D/src" "$D/common/src" "$D/common/tools"
cp "$TOOL" "$D/bin/rhap-mdd-patch"
cp README.md LICENSE "$D/"
cp installer/*.py installer/README.md "$D/installer/"
cp src/rhap-mdd-patch.c "$D/src/"
cp common/src/*.c common/src/*.h common/src/*.fs "$D/common/src/"
cp common/tools/gen-bootx-data.py "$D/common/tools/"
cp common/README.md common/LICENSE "$D/common/"
find "$D" -type d -exec chmod 755 {} +
find "$D" -type f -exec chmod 644 {} +
chmod 755 "$D/bin/rhap-mdd-patch" "$D/installer/make-mdd-installer.py" "$D/installer/get-ati-driver-update.py" \
    "$D/installer/mdd_patcher.py" "$D/installer/rhap_inst_partition.py"
(cd "$STAGE" && tar --sort=name --mtime="@$SOURCE_DATE_EPOCH" --owner=0 --group=0 --numeric-owner -cf - "$NAME") |
    gzip -9n > "$OUT/$NAME.tar.gz"

python3 -I tools/build-single-file.py --binary "$TOOL" --out "$OUT/rhapsody-mdd-patcher" >/dev/null
rm -rf "$BUILD"
cd "$OUT"
sha256sum rhapsody-mdd-patcher "$NAME.tar.gz" "rhap-mdd-patch-linux-$(uname -m)"
