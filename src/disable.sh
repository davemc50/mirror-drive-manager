#!/bin/bash
# Mirror Drive Manager: remove the root service. Arrays and drives are not touched. Notes and drive history stay unless you add --purge.
export PATH=/usr/syno/bin:/usr/syno/sbin:/usr/bin:/usr/sbin:/bin:/sbin
[ "$(id -u)" = 0 ] || { echo "Run this as root:  sudo bash $0"; exit 1; }
STATE=/usr/local/etc/mirror-drive-manager
[ "$1" = --purge ] && [ -s $STATE/mounts.json ] && [ "$(tr -d ' \n' < $STATE/mounts.json)" != '[]' ] && { echo "There are still SSD folders made by this app. Remove them in the app first."; exit 1; }
rm -f /usr/local/etc/rc.d/mirror-drive-manager.sh /usr/local/lib/systemd/system/mirror-drive-manager.service /usr/local/bin/synoctl-md
rm -rf /usr/local/lib/mirror-drive-manager /usr/local/lib/mirror-drive-manager.old /usr/local/lib/mirror-drive-manager.new
[ "$1" = --purge ] && rm -rf $STATE
echo "Mirror Drive Manager service removed."
systemctl stop mirror-drive-manager 2>/dev/null; systemctl daemon-reload; rm -f /run/mirror-drive-manager.sock
exit 0
