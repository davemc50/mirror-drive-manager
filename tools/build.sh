#!/bin/bash
# Build the package: dist/MirrorDriveManager-VERSION-BUILD.spk   (needs only bash, tar and python3)
set -e
cd "$(dirname "$0")/.."; V=$(cat VERSION); B=${BUILD:-$(git rev-list --count HEAD 2>/dev/null || echo 1)}; W=$(mktemp -d); trap 'rm -rf "$W"' EXIT
python3 -m py_compile src/lib/mdm/*.py
mkdir -p dist $W/p $W/s; cp -R src/lib src/bin src/ui src/disable.sh $W/p/; find $W/p -name __pycache__ -prune -exec rm -rf {} +; rm -f $W/p/ui/images/*.svg
echo "$V-$B" > $W/p/lib/mdm/VERSION; echo "$V-$B" > $W/p/ui/VERSION; cp LICENSE $W/p/
sed -i "s/@VERSION@/$V-$B/g" $W/p/ui/index.html $W/p/ui/window.js
chmod -R u=rwX,go=rX $W/p; chmod 755 $W/p/bin/* $W/p/ui/api.cgi $W/p/*.sh
T="--owner=0 --group=0 --numeric-owner --sort=name --mtime=@$(git log -1 --format=%ct 2>/dev/null || echo 0)"
tar $T -C $W/p -cf - . | gzip -9n > $W/s/package.tgz
sed "s/@VERSION@/$V/;s/@BUILD@/$B/" spk/INFO.in > $W/s/INFO
echo "extractsize=\"$(du -sk $W/p | cut -f1)\"" >> $W/s/INFO; echo "checksum=\"$(md5sum $W/s/package.tgz | cut -d' ' -f1)\"" >> $W/s/INFO
cp -R spk/conf spk/scripts LICENSE $W/s/; (cd $W/p && find lib bin disable.sh -type f | LC_ALL=C sort | xargs sha256sum) > $W/s/scripts/payload.sha256; chmod 644 $W/s/scripts/payload.sha256; cp src/ui/images/icon_64.png $W/s/PACKAGE_ICON.PNG; cp src/ui/images/icon_256.png $W/s/PACKAGE_ICON_256.PNG
O=dist/MirrorDriveManager-$V-$B.spk; tar $T -C $W/s -cf $O INFO package.tgz conf scripts LICENSE PACKAGE_ICON.PNG PACKAGE_ICON_256.PNG
echo "$O  $(stat -c %s $O) bytes  sha256 $(sha256sum $O | cut -c1-64)"
