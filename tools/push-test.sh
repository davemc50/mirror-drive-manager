#!/bin/sh
# Copy the working tree to a test NAS without packaging it.   push-test.sh root@test-nas
cd "$(dirname "$0")/.." && cp VERSION src/lib/mdm/VERSION && tar cz --exclude=__pycache__ src tests | ssh "$1" 'mkdir -p /root/mdm && tar xz -C /root/mdm'
