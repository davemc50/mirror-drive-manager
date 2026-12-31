#!/bin/bash
# The same actions on REAL drives of a TEST NAS (RAID 6 or SHR-2, so that one drive may leave). Wipes the drive you name!
#   tests/hardware.sh "Drive 4" "Drive 1"      wipe and rebuild the first, copy the layout of the second
export PATH=/usr/local/bin:/usr/syno/bin:/usr/syno/sbin:$PATH; C=synoctl-md; [ -e /usr/local/etc/mirror-drive-manager/lab ] && { echo "lab mode is on"; exit 1; }
f(){ $C status --json | python3 -c "import json,sys; e=json.load(sys.stdin); $1"; }
sn(){ f "print(next(d['serial'] for d in e['disks'] if d['bay']=='$1'))"; }
A=$(sn "$1"); T=$(sn "$2"); W="WIPE $(echo -n "$A" | tail -c4)"; n=0
r(){ local w=$1; shift; o=$($C run "$@" --confirm "$w" --wait 2>&1); if [ $? = 0 ]; then echo "PASS $* | $(echo "$o" | grep -v DONE | tr '\n' ' ' | cut -c1-220)"; else echo "FAIL $* | $(echo "$o" | tr '\n' ' ' | cut -c1-500)"; n=$((n+1)); fi; }
part(){ f "d=next(d for d in e['disks'] if d['serial']=='$A'); a=next(a for a in e['arrays'] if a['name']=='$1'); m=a['members'][0]['dev']; k=int(m[len(a['members'][0]['disk'])+1:]); print(next(p['dev'] for p in d['parts'] if p['n']==k))"; }
echo "start $(date)"; r yes disk.repower disk=$A
r yes disk.smart_short disk=$A; r yes disk.speed disk=$A; r yes disk.eject disk=$A
f "sys.exit(any(d['serial']=='$A' for d in e['disks']))" && echo "PASS the drive is gone" || { echo "FAIL still there"; n=$((n+1)); }
r yes disk.rescan; f "sys.exit(not any(d['serial']=='$A' for d in e['disks']))" && echo "PASS the drive is back" || { echo "FAIL not back"; exit 1; }
for a in $(f "print(' '.join(a['name'] for a in e['arrays'] if a['role']!='cache'))"); do $C status --json | grep -q "$A" && p=$(part $a) && f "sys.exit(any(m['dev']=='$p' for a in e['arrays'] for m in a['members']))" && r yes array.join array=$a part=$p; done
r yes disk.release disk=$A; r "$W" disk.zerofill disk=$A verify=full; r yes disk.layout disk=$A like=$T
for a in $(f "print(' '.join(a['name'] for a in e['arrays'] if a['role']!='cache'))"); do r yes array.join array=$a part=$(part $a); done
for a in $(f "print(' '.join(a['name'] for a in e['arrays'] if a['role']=='data'))"); do r yes array.check array=$a; done
r yes volume.speed volume=$(f "v=next(v for v in e['volumes'] if v['mount']=='/volume1'); print(v['vg']+'/'+v['name'])"); $C status; echo "end $(date): $n failed"
