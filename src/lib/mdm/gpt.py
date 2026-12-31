"""GUID partition tables: read, write, merge two neighbours on a live disk, and the 'zerofilled' marker."""
import binascii, ctypes, fcntl, os, struct, time, uuid
from .util import Fail, logcmd, rdi

LINUX_RAID = uuid.UUID('A19D880F-05FC-4D3B-A006-743F0F84911E')
LINUX_DATA = uuid.UUID('0FC63DAF-8483-4772-8E79-3D69D8477DE4')
SIG = b'ZEROFILLED '


def crc(b):
    return binascii.crc32(b) & 0xffffffff


class Part(ctypes.Structure):
    _fields_ = [('start', ctypes.c_longlong), ('length', ctypes.c_longlong), ('pno', ctypes.c_int), ('d', ctypes.c_char * 64), ('v', ctypes.c_char * 64)]


class Arg(ctypes.Structure):
    _fields_ = [('op', ctypes.c_int), ('flags', ctypes.c_int), ('datalen', ctypes.c_int), ('data', ctypes.c_void_p)]


def blkpg(f, op, p, start=0, length=0):
    """op 1 add, 2 delete, 3 resize: tells the kernel about one partition without re-reading the disk."""
    q = Part(start * 512, length * 512, p, b'', b'')
    try:
        fcntl.ioctl(f, 0x1269, Arg(op, 0, ctypes.sizeof(q), ctypes.addressof(q)))
    except OSError as e:
        raise Fail('The kernel refused to change partition %d: %s' % (p, e.strerror))


def pname(disk, n):
    return disk + ('p%d' % n if disk[-1].isdigit() else str(n))


def ksize(disk, n):
    s = '/sys/block/%s/%s/' % (disk, pname(disk, n))
    return (rdi(s + 'start'), rdi(s + 'size')) if os.path.exists(s) else None


class Table:
    def __init__(self, dev, secs, rw=False):
        self.dev, self.secs = dev, secs
        self.f = open(dev, 'r+b' if rw else 'rb', buffering=0)
        self.h1, self.a = self._hdr('main', 1)
        self.h2, self.b = self._hdr('backup', self.a['alt'])
        if self.a['alt'] != secs - 1:
            raise Fail('The backup partition table is not at the end of the disk')
        if self.a['es'] != 128 or self.b['es'] != 128 or self.a['n'] != self.b['n']:
            raise Fail('Unexpected partition table format')
        k = self.a['n'] * 128
        t1, t2 = self.rd(self.a['tab'], (k + 511) // 512), self.rd(self.b['tab'], (k + 511) // 512)
        if crc(t1[:k]) != self.a['tcrc'] or crc(t2[:k]) != self.b['tcrc'] or t1 != t2:
            raise Fail('The two partition tables on the disk are damaged or differ')
        self.t = bytearray(t1)

    def rd(self, lba, n):
        return os.pread(self.f.fileno(), n * 512, lba * 512)

    def _hdr(self, what, lba):
        h = self.rd(lba, 1)
        if h[:8] != b'EFI PART':
            raise Fail('No %s GPT partition table' % what)
        v = struct.unpack('<8sIIIIQQQQ16sQIII', h[:92])
        if v[2] > 512 or crc(h[:16] + b'\0' * 4 + h[20:v[2]]) != v[3] or v[5] != lba:
            raise Fail('The %s partition table is damaged' % what)
        return h, dict(size=v[2], my=v[5], alt=v[6], first=v[7], last=v[8], tab=v[10], n=v[11], es=v[12], tcrc=v[13])

    def ent(self, p, t=None):
        e = (t or self.t)[(p - 1) * 128:p * 128]
        return None if bytes(e[:16]) == b'\0' * 16 else struct.unpack('<QQ', e[32:48])

    def parts(self):
        r = []
        for p in range(1, self.a['n'] + 1):
            x = self.ent(p)
            if x:
                e = self.t[(p - 1) * 128:p * 128]
                r.append(dict(n=p, start=x[0], end=x[1], type=str(uuid.UUID(bytes_le=bytes(e[:16]))).upper(),
                              name=bytes(e[56:128]).decode('utf-16le', 'replace').split('\0')[0]))
        return r

    def write(self, t):
        """Backup table first, then the main one: a power cut always leaves one good copy."""
        c, fd = crc(bytes(t[:self.a['n'] * 128])), self.f.fileno()
        for hh, x in ((self.h2, self.b), (self.h1, self.a)):
            h = bytearray(hh)
            h[88:92] = struct.pack('<I', c)
            h[16:20] = b'\0' * 4
            h[16:20] = struct.pack('<I', crc(bytes(h[:x['size']])))
            os.pwrite(fd, bytes(t), x['tab'] * 512)
            os.pwrite(fd, bytes(h), x['my'] * 512)
            os.fsync(fd)


def merge_check(disk, keep, drop):
    """Raise Fail with the reason if partition `drop` can't be given to `keep`. Returns the new end."""
    t = Table('/dev/' + disk, rdi('/sys/block/%s/size' % disk))
    k, x = t.ent(keep), t.ent(drop)
    if not k or not x:
        raise Fail('%s: partition %d or %d is missing' % (disk, keep, drop))
    if x[0] <= k[1] or x[0] - k[1] > 65536:
        raise Fail('%s: partition %d does not directly follow partition %d' % (disk, drop, keep))
    ps = t.parts()
    if [p for p in ps if p['n'] not in (keep, drop) and p['end'] > k[0] and p['start'] <= x[1]]:
        raise Fail('%s: another partition is in the way' % disk)
    if max(ps, key=lambda q: q['end'])['n'] != drop:
        raise Fail('%s: partition %d is not the last one' % (disk, drop))
    if ksize(disk, keep) != (k[0], k[1] - k[0] + 1) or ksize(disk, drop) != (x[0], x[1] - x[0] + 1):
        raise Fail('%s: the kernel and the disk disagree about the partitions; restart the NAS first' % disk)
    if os.listdir('/sys/block/%s/%s/holders' % (disk, pname(disk, drop))):
        raise Fail('%s: partition %d is in use' % (disk, drop))
    return x[1]


def merge(disk, keep, drop, save):
    """Give the space of `drop` to `keep`, live. The old table is saved in `save` first."""
    end = merge_check(disk, keep, drop)
    secs = rdi('/sys/block/%s/size' % disk)
    t = Table('/dev/' + disk, secs, rw=True)
    fd = os.open(save, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'wb') as o:
        o.write(bytes(t.t))
        o.flush()
        os.fsync(o.fileno())
    k = t.ent(keep)
    n = bytearray(t.t)
    n[(keep - 1) * 128 + 40:(keep - 1) * 128 + 48] = struct.pack('<Q', end)
    n[(drop - 1) * 128:drop * 128] = b'\0' * 128
    blkpg(t.f, 2, drop)                     # fails if in use, before anything is written
    t.write(n)
    blkpg(t.f, 3, keep, k[0], end - k[0] + 1)
    if ksize(disk, keep) != (k[0], end - k[0] + 1):
        raise Fail('%s: the kernel did not take the new size' % disk)
    Table('/dev/' + disk, secs)
    logcmd('parted /dev/%s rm %d; parted /dev/%s resizepart %d %ds   # done live through the BLKPG kernel call' % (disk, drop, disk, keep, end), 0,
           'old table saved in ' + save, 0)


def build(secs, parts, guid=None):
    """Bytes for (lba0..33) and the last 33 sectors. parts: list of (start, end, type uuid, name)."""
    guid = guid or uuid.uuid4()
    t = bytearray(128 * 128)
    for i, x in enumerate(parts):
        if x is None:
            continue
        s, e, ty, name = x
        t[i * 128:i * 128 + 16] = ty.bytes_le
        t[i * 128 + 16:i * 128 + 32] = uuid.uuid4().bytes_le
        t[i * 128 + 32:i * 128 + 48] = struct.pack('<QQ', s, e)
        nm = name.encode('utf-16le')[:72]
        t[i * 128 + 56:i * 128 + 56 + len(nm)] = nm

    def hdr(my, alt, tab):
        h = bytearray(struct.pack('<8sIIIIQQQQ16sQIII', b'EFI PART', 0x10000, 92, 0, 0, my, alt, 34, secs - 34, guid.bytes_le, tab, 128, 128, crc(bytes(t))))
        h[16:20] = struct.pack('<I', crc(bytes(h)))
        return bytes(h) + b'\0' * 420
    mbr = bytearray(512)
    mbr[446:462] = struct.pack('<B3sB3sII', 0, b'\0\2\0', 0xEE, b'\xff\xff\xff', 1, min(secs - 1, 0xffffffff))
    mbr[510:512] = b'\x55\xaa'
    return mbr, hdr(1, secs - 1, 2) + bytes(t), bytes(t) + hdr(secs - 1, 1, secs - 33)


def mark_zerofilled(dev, secs, text):
    """Text in the unused boot code area of sector 0, and one partition named 'zerofilled'."""
    first = 2048 if secs > 8192 else 34
    mbr, head, foot = build(secs, [(first, secs - 34, LINUX_DATA, 'zerofilled')])
    s = (SIG + text.encode('ascii', 'replace'))[:439]
    mbr[0:len(s)] = s
    fd = os.open(dev, os.O_RDWR)
    try:
        os.pwrite(fd, foot, (secs - 33) * 512)
        os.pwrite(fd, bytes(mbr) + head, 0)
        os.fsync(fd)
    finally:
        os.close(fd)


def read_mark(sector0):
    if not sector0.startswith(SIG):
        return ''
    return sector0[:440].split(b'\0')[0].decode('ascii', 'replace')


def zero_text(bytes_written, method='zero fill'):
    return '%s UTC; %d zero bytes written; method: %s; first 34 and last 33 sectors hold this marker' % (
        time.strftime('%Y-%m-%d %H:%M:%S', time.gmtime()), bytes_written, method)
