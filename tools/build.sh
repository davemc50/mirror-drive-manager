#!/bin/bash
# Build the package: dist/MirrorDriveManager-VERSION-BUILD.spk   (needs only bash, tar and python3)
set -e
cd "$(dirname "$0")/.."; V=$(cat VERSION); B=${BUILD:-$(git rev-list --count HEAD 2>/dev/null || echo 1)}; W=$(mktemp -d); trap 'rm -rf "$W"' EXIT
python3 -m py_compile src/lib/mdm/*.py
mkdir -p dist $W/s; cp -R spk/conf spk/scripts LICENSE $W/s/; LABEL=$V-$B tools/stage.sh $W/p $W/s/scripts/enable.sh
T="--owner=0 --group=0 --numeric-owner --sort=name --mtime=@$(git log -1 --format=%ct 2>/dev/null || echo 0)"
tar $T -C $W/p -cf - . | gzip -9n > $W/s/package.tgz
sed "s/@VERSION@/$V/;s/@BUILD@/$B/" spk/INFO.in > $W/s/INFO
echo "extractsize=\"$(du -sk --apparent-size $W/p | cut -f1)\"" >> $W/s/INFO; echo "checksum=\"$(md5sum $W/s/package.tgz | cut -d' ' -f1)\"" >> $W/s/INFO
cp src/ui/images/icon_64.png $W/s/PACKAGE_ICON.PNG; cp src/ui/images/icon_256.png $W/s/PACKAGE_ICON_256.PNG
O=dist/MirrorDriveManager-$V-$B.spk; tar $T -C $W/s -cf $O INFO package.tgz conf scripts LICENSE PACKAGE_ICON.PNG PACKAGE_ICON_256.PNG
echo "$O  $(stat -c %s $O) bytes  sha256 $(sha256sum $O | cut -c1-64)"
