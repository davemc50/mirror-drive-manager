#!/bin/bash
# Build, install and enable on a TEST NAS:  tools/deploy-test.sh root@HOST
set -e; cd "$(dirname "$0")/.."; BUILD=$(date +%s | cut -c4-); export BUILD; F=$(tools/build.sh | tee /dev/stderr | cut -d' ' -f1)
ssh "$1" 'cat > /root/mdm.spk' < "$F"
ssh "$1" 'export PATH=/usr/syno/bin:/usr/syno/sbin:$PATH; synopkg install /root/mdm.spk | grep -o "\"success\":[a-z]*" | tail -1; synopkg start MirrorDriveManager >/dev/null; bash /var/packages/MirrorDriveManager/target/enable.sh; rm -f /root/mdm.spk'
rm -f "$F"
