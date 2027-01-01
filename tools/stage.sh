#!/bin/sh
# Lay out the package files:  tools/stage.sh FOLDER ENABLE-SCRIPT [PACKAGE [USER [INSTALLED-ENABLE-SCRIPT]]]
# FOLDER gets what the package installs. ENABLE-SCRIPT is the script root runs, with the checksums of those files inside; the
# package must put it where only root can write. Used by tools/build.sh, and by other packagers under their own package name.
set -e
OUT=$1; EN=$2; PKG=${3:-MirrorDriveManager}; USR=${4:-$PKG}; AT=${5:-/var/packages/$PKG/scripts/enable.sh}
[ -n "$OUT" ] && [ -n "$EN" ] || { sed -n 2,4p "$0"; exit 2; }
cd "$(dirname "$0")/.."; V=${LABEL:-$(cat VERSION)}
mkdir -p "$OUT"; cp -R src/lib src/bin src/ui src/disable.sh LICENSE "$OUT/"; rm -rf "$OUT/lib/mdm/__pycache__"; rm -f "$OUT"/ui/images/*.svg
echo "$V" > "$OUT/lib/mdm/VERSION"; echo "$V" > "$OUT/ui/VERSION"; echo "$PKG $USR" > "$OUT/lib/mdm/PACKAGE"
sed -i "s|@VERSION@|$V|g;s|@PACKAGE@|$PKG|g;s|@ENABLE@|$AT|g" "$OUT/ui/index.html" "$OUT/ui/window.js" "$OUT/ui/app.js"
chmod -R u=rwX,go=rX "$OUT"; chmod 755 "$OUT"/bin/* "$OUT/ui/api.cgi" "$OUT/disable.sh"
(cd "$OUT" && find lib bin disable.sh -type f | LC_ALL=C sort | xargs sha256sum) > "$EN.sums"
sed -e "s|@PACKAGE@|$PKG|g" -e "/^@SUMS@\$/{r $EN.sums
d}" spk/scripts/enable.sh > "$EN"; rm "$EN.sums"; chmod 755 "$EN"
