#!/bin/bash
# Mirror Drive Manager: switch the root service on (run once as root, and again after each update).
# It copies the program to a folder that only root can change, so nothing else on the NAS can alter what runs as root.
set -e
export PATH=/usr/syno/bin:/usr/syno/sbin:/usr/bin:/usr/sbin:/bin:/sbin
[ "$(id -u)" = 0 ] || { echo "Run this as root:  sudo bash $0"; exit 1; }
HERE=$(dirname "$(readlink -f "$0")"); LIB=/usr/local/lib/mirror-drive-manager; STATE=/usr/local/etc/mirror-drive-manager
UNIT=/usr/local/lib/systemd/system/mirror-drive-manager.service; RC=/usr/local/etc/rc.d/mirror-drive-manager.sh
[ -f "$HERE/lib/mdm/service.py" ] || { echo "Program files not found in $HERE"; exit 1; }
if [ -S /run/mirror-drive-manager.sock ] && [ -x $LIB/bin/synoctl-md ] && $LIB/bin/synoctl-md jobs --json 2>/dev/null | grep -q '"state": "running"'; then
  echo "A job is still running. Wait until it has finished, then run this again."; exit 1; fi
rm -rf "$LIB.new"; mkdir -p "$LIB.new" "$(dirname $UNIT)" "$(dirname $RC)" /usr/local/bin; mkdir -p -m 700 $STATE
cp -R "$HERE/lib" "$HERE/bin" "$HERE/enable.sh" "$HERE/disable.sh" "$LIB.new/"; rm -rf "$LIB.new/lib/mdm/__pycache__"
[ -d /var/packages/MirrorDriveManager ] || touch "$LIB.new/standalone"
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
for i in 1 2 3 4 5 6 7 8 9 10; do $LIB/bin/synoctl-md hello --json >/dev/null 2>&1 && { echo "Mirror Drive Manager $(cat $LIB/lib/mdm/VERSION) is running. Go back to its window in DSM."; exit 0; }; sleep 1; done
echo "The service did not start. Look at:  systemctl status mirror-drive-manager"; exit 1
