#!/bin/sh
# Start the virtual-drive tests on a test NAS so that a dropped connection doesn't stop them: tools/run-lab.sh root@HOST [scenario ...]
H=$1; shift
ssh "$H" "cd /root/mdm && : > /root/lab.log && (nohup setsid python3 -u tests/test_lab.py $* > /root/lab.log 2>&1 < /dev/null &) ; sleep 1; echo started"
