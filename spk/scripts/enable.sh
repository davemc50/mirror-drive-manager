#!/bin/sh
# Mirror Drive Manager: switch the root service on (run once as root, and again after each update).
# It copies the program to a folder that only root can change, so nothing else on the NAS can alter what runs as root.
# The package's own files belong to the package user. So this script lives in the package's scripts folder, which belongs to
# root, and checks every copied file against the list below, made when the package was built (tools/stage.sh).
# Running it again, or at every start of the NAS, does no harm: if nothing is new it only makes sure the service runs.
set -e
export PATH=/usr/syno/bin:/usr/syno/sbin:/usr/bin:/usr/sbin:/bin:/sbin
[ "$(id -u)" = 0 ] || { echo "Run this as root:  sudo sh $0"; exit 1; }
PKG='@PACKAGE@'
SUMS=$(cat <<'S'
@SUMS@
S
)
LIB=/usr/local/lib/mirror-drive-manager; STATE=/usr/local/etc/mirror-drive-manager; SOCKET=/run/mirror-drive-manager.sock
UNIT=/usr/local/lib/systemd/system/mirror-drive-manager.service; RC=/usr/local/etc/rc.d/mirror-drive-manager.sh
case "$PKG" in @*) PKG=; SUMS=; FROM="$(dirname "$(readlink -f "$0")")/../../src";; *) FROM=$(readlink -f "/var/packages/$PKG/target");; esac      # not built: run from the source code
ready() {
  for i in 1 2 3 4 5 6 7 8 9 10; do $LIB/bin/synoctl-md hello --json >/dev/null 2>&1 && { echo "Mirror Drive Manager $(cat $LIB/lib/mdm/VERSION) is running. Go back to its window in DSM."; exit 0; }; sleep 1; done
  echo "The service did not start. Look at:  systemctl status mirror-drive-manager"; exit 1
}
[ -f "$FROM/lib/mdm/service.py" ] || { echo "Program files not found in $FROM"; exit 1; }
rm -rf "$LIB.new"; mkdir -p "$(dirname $LIB)"; mkdir -m 700 "$LIB.new"
cp -R -P "$FROM/lib" "$FROM/bin" "$FROM/disable.sh" "$LIB.new/"; rm -rf "$LIB.new/lib/mdm/__pycache__"
if [ -n "$SUMS" ]; then
  bad() { rm -rf "$LIB.new"; echo "STOP: the program files are not the ones this package came with ($1). Nothing was changed. Install the package again."; exit 1; }
  [ -z "$(find "$LIB.new" ! -type f ! -type d)" ] || bad "a link or special file"
  [ "$(find "$LIB.new" -type f | wc -l)" = "$(echo "$SUMS" | wc -l)" ] || bad "the number of files differs"
  (cd "$LIB.new" && echo "$SUMS" | sha256sum -c - > /dev/null 2>&1) || bad "a file was changed"
  echo "$SUMS" > "$LIB.new/installed.sha256"
  if [ -f $UNIT ] && [ -f $RC ] && cmp -s "$LIB.new/installed.sha256" $LIB/installed.sha256; then
    rm -rf "$LIB.new"; systemctl start mirror-drive-manager; ready; fi
else touch "$LIB.new/standalone"; fi
if [ -S $SOCKET ] && [ -x $LIB/bin/synoctl-md ] && $LIB/bin/synoctl-md jobs --json 2>/dev/null | grep -q '"state": "running"'; then
  rm -rf "$LIB.new"; echo "A job is still running. Wait until it has finished, then run this again."; exit 1; fi
mkdir -p "$(dirname $UNIT)" "$(dirname $RC)" /usr/local/bin; mkdir -p -m 700 $STATE
chown -R root:root "$LIB.new"; chmod -R u=rwX,go=rX "$LIB.new"; chmod 755 "$LIB.new"/bin/* ; chown root:root $STATE; chmod 700 $STATE
rm -rf "$LIB.old"; [ ! -d $LIB ] || mv $LIB "$LIB.old"; mv "$LIB.new" $LIB; rm -rf "$LIB.old"
ln -sfn $LIB/bin/synoctl-md /usr/local/bin/synoctl-md
cat > $UNIT <<U
[Unit]
Description=Mirror Drive Manager service
After=local-fs.target

[Service]
ExecStart=$LIB/bin/mdm-service
Restart=on-failure
RestartSec=5
KillMode=mixed
TimeoutStopSec=20
Environment=PATH=/usr/syno/bin:/usr/syno/sbin:/usr/bin:/usr/sbin:/bin:/sbin
U
cat > $RC <<U
#!/bin/sh
case "\$1" in start) systemctl daemon-reload; systemctl start mirror-drive-manager;; stop) systemctl stop mirror-drive-manager;; esac
U
chmod 644 $UNIT; chmod 755 $RC
systemctl daemon-reload; systemctl restart mirror-drive-manager
ready
