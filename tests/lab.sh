#!/bin/bash
# Builds a scale model of a NAS out of loop devices: a real md/LVM/btrfs stack in files, away from the real disks.
#   lab.sh up [layout]   layouts: blank4 (4 blank drives), shr (4 drives, RAID5 + mirrored tail), two (4 drives, two RAID5 layers, second empty)
#   lab.sh down
# Run on a TEST NAS only.  L=folder for the files (on a volume with about 10 GB free)
export PATH=/usr/syno/bin:/usr/syno/sbin:/usr/bin:/usr/sbin:/bin:/sbin
L=${L:-/volume1/@mdmlab}; ST=${MDM_STATE:-/usr/local/etc/mirror-drive-manager}; VG=vglab; M=/mnt/mdmlab
set -o pipefail
die(){ echo "LAB: $*" >&2; exit 1; }
down(){
  umount /mnt/mdmlab-ssd 2>/dev/null; umount $M 2>/dev/null
  for v in $(lvs --noheadings -o vg_name 2>/dev/null | sort -u | grep vglab); do vgchange -an $v >/dev/null 2>&1; done
  for m in $(grep -E 'loop[0-9]+p?' /proc/mdstat | cut -d' ' -f1); do mdadm --stop /dev/$m >/dev/null 2>&1; done
  dmsetup ls 2>/dev/null | awk '/^mdmlab/{print $1}' | while read d; do dmsetup remove $d; done
  losetup -a | grep mdmlab | cut -d: -f1 | while read d; do losetup -d $d; done
  rm -rf "$L"; rm -f $ST/lab; }
disk(){ # name size
  truncate -s $2 $L/$1.mdmlab.img; losetup -fP --show $L/$1.mdmlab.img; }
part(){ # dev sizes in MiB...   GPT, partitions 1 2 5 6 like DSM
  local d=$1; shift; parted -s $d mklabel gpt; local s=1; for z in "$@"; do parted -s $d mkpart lab ${s}MiB $((s+z))MiB; s=$((s+z)); done; sleep .3; }
sync_wait(){ while grep -qE 'loop' /proc/mdstat && grep -A3 loop /proc/mdstat | grep -qE 'resync|recovery|reshape|DELAYED|PENDING'; do sleep .5; done; }
up(){
  down 2>/dev/null; mkdir -p $L $M $ST; touch $ST/lab; modprobe loop 2>/dev/null
  case $1 in
  blank4) for i in a b c d; do disk $i 600M >/dev/null; done;;
  shr) A=$(disk a 2100M); B=$(disk b 2100M); C=$(disk c 1100M); D=$(disk d 1100M); disk e 1100M >/dev/null
    part $A 1000 1000; part $B 1000 1000; part $C 1000; part $D 1000
    echo y | mdadm --create --assume-clean /dev/md20 -e1.2 -l5 -n4 -c64 ${A}p1 ${B}p1 ${C}p1 ${D}p1 >/dev/null 2>&1 || die md20
    echo y | mdadm --create --assume-clean /dev/md21 -e1.2 -l1 -n2 ${A}p2 ${B}p2 >/dev/null 2>&1 || die md21
    fs /dev/md20 /dev/md21;;
  two) for i in a b c d; do X=$(disk $i 2100M); part $X 1000 1000; P="$P ${X}p1"; Q="$Q ${X}p2"; done
    echo y | mdadm --create --assume-clean /dev/md20 -e1.2 -l5 -n4 -c64 $P >/dev/null 2>&1 || die md20
    echo y | mdadm --create --assume-clean /dev/md21 -e1.2 -l5 -n4 -c64 $Q >/dev/null 2>&1 || die md21
    fs /dev/md20; vgextend $VG /dev/md21 >/dev/null; disk e 2100M >/dev/null;;
  *) die "unknown layout";; esac
  sync_wait; echo "LAB: $1 is up"; }
fs(){ pvcreate -ff -y "$@" >/dev/null && vgcreate -s 4M $VG "$@" >/dev/null && lvm lvcreate -y -Zn -l 100%FREE -n volume_1 $VG >/dev/null || die lvm
  mkfs.btrfs -f /dev/$VG/volume_1 >/dev/null 2>&1 || die mkfs; mount /dev/$VG/volume_1 $M || die mount
  for i in 1 2 3 4 5 6 7 8; do { openssl enc -aes-128-ctr -pass pass:lab$i$RANDOM -nosalt < /dev/zero 2>/dev/null || true; } | head -c 20M > $M/f$i; done; (cd $M && sha256sum f* > $ST/lab.sha256); sync; }
case $1 in up) up ${2:-shr};; down) down;; check) sync; echo 3 > /proc/sys/vm/drop_caches; (cd $M && sha256sum -c --quiet $ST/lab.sha256) && echo "LAB: data intact";; *) sed -n 2,7p $0;; esac
