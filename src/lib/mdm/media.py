"""Work on the surface of a drive: wipe, trim, secure erase, bit-for-bit copy, speed tests."""
import errno, fcntl, hashlib, json, mmap, os, random, re, statistics, struct, time
from . import gpt
from .util import Fail, human, learn, logcmd, out, rd, rdi, run

BLOCK = 4 << 20


def buf(n, fill=None):
    m = mmap.mmap(-1, n)                    # page aligned, as direct I/O wants
    if fill:
        m.write(fill)
    return m


def opend(path, flags):
    """Open past the cache; loop files and some drives don't allow that, so fall back."""
    try:
        return os.open(path, flags | os.O_DIRECT)
    except OSError as e:
        if e.errno != errno.EINVAL:
            raise
        return os.open(path, flags)


def pread(fd, m, off, n):
    os.lseek(fd, off, os.SEEK_SET)
    return os.readv(fd, [memoryview(m)[:n]])


def pwrite(fd, m, off, n):
    os.lseek(fd, off, os.SEEK_SET)
    return os.writev(fd, [memoryview(m)[:n]])


def exclusive(dev):
    """Fail if anything (md, LVM, a mount) holds the device."""
    try:
        return os.open(dev, os.O_RDWR | os.O_EXCL)
    except OSError as e:
        raise Fail('%s is in use by the system (%s), so it can not be overwritten' % (dev, e.strerror))


def drop_partitions(fd, disk):
    f = os.fdopen(os.dup(fd), 'r+b', buffering=0)
    for p in sorted(os.listdir('/sys/block/' + disk)):
        if p.startswith(disk) and rdi('/sys/block/%s/%s/partition' % (disk, p)):
            gpt.blkpg(f, 2, rdi('/sys/block/%s/%s/partition' % (disk, p)))
    f.close()


def reread(dev):
    try:
        fd = os.open(dev, os.O_RDONLY)
        try:
            fcntl.ioctl(fd, 0x125F)
        finally:
            os.close(fd)
    except OSError:
        pass


def zeros_sample(dev, size, n=200):
    """Read n random places; return how many were not all zero."""
    fd, m, bad = opend(dev, os.O_RDONLY), buf(65536), 0
    try:
        for i in range(n):
            o = (0 if i == 0 else size - 65536 if i == 1 else random.randrange(0, size - 65536)) // 4096 * 4096
            pread(fd, m, o, 65536)
            bad += any(m[:65536])
    finally:
        os.close(fd)
    return bad


def zerofill(job, disk, size, secs, random_first=False, verify='sample', start=0, key=''):
    dev = '/dev/' + disk
    fd = exclusive(dev)
    try:
        drop_partitions(fd, disk)
        passes = [('random data', os.urandom(1 << 20) * 4)] if random_first and not start else []
        passes.append(('zeros', None))
        bad = []
        for i, (what, fill) in enumerate(passes):
            m, w = buf(BLOCK, fill), opend(dev, os.O_WRONLY)
            t, off, t0 = time.time(), start, start
            logcmd('%s of=%s bs=4M oflag=direct%s' % ('# one random 4 MB block, repeated: dd' if fill else 'dd if=/dev/zero', dev, ' seek=%d' % (start // BLOCK) if start else ''), 0, 'running', 0)
            try:
                while off < size:
                    job.check()
                    n = min(BLOCK, size - off)
                    try:
                        pwrite(w, m, off, n)
                    except OSError as e:
                        if e.errno not in (errno.EIO, errno.EREMOTEIO, errno.ENODATA):
                            raise Fail('The drive stopped answering at %s: %s' % (human(off), e.strerror))
                        for o in range(off, off + n, 4096):         # find the bad spots, keep the rest
                            try:
                                pwrite(w, m, o, min(4096, off + n - o))
                            except OSError:
                                bad.append(o)
                                if len(bad) > 10000:
                                    raise Fail('More than 10,000 places could not be written: this drive is failing. Destroy it physically if the data matters')
                    off += n
                    job.progress(off, size, 'Writing %s (pass %d of %d)' % (what, i + 1, len(passes)), mark=off if not fill else 0)
                os.fsync(w)
            finally:
                os.close(w)
            if not bad:
                learn('zerofill', size - t0, time.time() - t, key)
        if verify == 'full':
            r, m, zero = opend(dev, os.O_RDONLY), buf(BLOCK), bytes(BLOCK)
            try:
                for off in range(0, size, BLOCK):
                    job.check()
                    n = min(BLOCK, size - off)
                    pread(r, m, off, n)
                    if m[:n] != zero[:n]:
                        raise Fail('Read-back found data that is not zero near %s' % human(off))
                    job.progress(off + n, size, 'Reading everything back')
            finally:
                os.close(r)
        elif verify == 'sample' and not bad:
            b = zeros_sample(dev, size)
            if b:
                raise Fail('Read-back failed: %d of 200 sampled places are not zero' % b)
    finally:
        os.close(fd)
    if bad:
        job.warn('%d places of 4 KB could not be overwritten. Old data may remain there: for sensitive data, destroy the drive.' % len(bad))
    text = gpt.zero_text(size - 4096 * len(bad), ('random + zero fill' if random_first else 'zero fill') + ('; %d unwritable 4K blocks' % len(bad) if bad else ''))
    mark(disk, secs, text)
    job.result.update(bytes=size, unwritable=len(bad), marker=text)


def mark(disk, secs, text):
    gpt.mark_zerofilled('/dev/' + disk, secs, text)
    logcmd('# wrote marker to /dev/%s: %s%s' % (disk, gpt.SIG.decode(), text), 0, 'read it with: head -c 440 /dev/%s | strings' % disk, 0)
    reread('/dev/' + disk)


def trim(job, disk, size, secs):
    dev = '/dev/' + disk
    fd, t = exclusive(dev), time.time()
    try:
        drop_partitions(fd, disk)
        step = 1 << 30
        for off in range(0, size, step):
            job.check()
            try:
                fcntl.ioctl(fd, 0x1277, struct.pack('QQ', off, min(step, size - off)))
            except OSError as e:
                raise Fail('This drive does not accept TRIM (%s). Use zero fill instead' % e.strerror)
            job.progress(min(size, off + step), size, 'Discarding all blocks')
        os.fsync(fd)
    finally:
        os.close(fd)
    logcmd('blkdiscard ' + dev, 0, '', time.time() - t)
    b = zeros_sample(dev, size)
    if b:
        raise Fail('TRIM was accepted, but %d of 200 sampled places still return data. Run a zero fill as well' % b)
    learn('trim', size, time.time() - t)
    mark(disk, secs, gpt.zero_text(size, 'TRIM, reads back as zero'))


def erase_info(disk):
    """(supported, frozen, enhanced, minutes) from hdparm -I."""
    t = out('hdparm', '-I', '/dev/' + disk)
    s = t[t.find('Security:'):] if 'Security:' in t else ''
    m = re.search(r'(\d+)min for SECURITY ERASE UNIT', s)
    return bool(re.search(r'^\s*supported\s*$', s, re.M)), not re.search(r'not\s+frozen', s), 'supported: enhanced erase' in s, int(m.group(1)) if m else 0, bool(re.search(r'^\s+enabled\s*$', s, re.M))


def secure_erase(job, disk, size, secs, enhanced, minutes):
    dev, p, t = '/dev/' + disk, 'mdm', time.time()
    fd = exclusive(dev)
    drop_partitions(fd, disk)
    os.close(fd)
    run(['hdparm', '--user-master', 'u', '--security-set-pass', p, dev], change=True)
    job.ticker(minutes * 60 or size / 140e6, 'The drive is erasing itself. Do not switch it off')
    try:
        run(['hdparm', '--user-master', 'u', '--security-erase' + ('-enhanced' if enhanced else ''), p, dev], change=True, timeout=max(7200, minutes * 180))
    except Fail as e:
        run(['hdparm', '--user-master', 'u', '--security-disable', p, dev], change=True, check=False)
        raise Fail('%s. If the drive now asks for a password, it is "%s": hdparm --security-disable %s %s' % (e, p, p, dev))
    finally:
        job.ticker(0, '')
    b = zeros_sample(dev, size)
    learn('erase', size, time.time() - t)
    if b and not enhanced:
        raise Fail('The drive said it was done, but %d of 200 sampled places are not zero. Run a zero fill' % b)
    mark(disk, secs, gpt.zero_text(size, 'ATA secure erase' + (' (enhanced)' if enhanced else '')))


def clone(job, src, size, dst, to_file, retries=3, verify=True, start=0, live=False, key=''):
    """Bit-for-bit copy. Unreadable places are retried, then filled with zeros and reported."""
    s = opend('/dev/' + src, os.O_RDONLY)
    lock = None if to_file else exclusive(dst)
    if lock is not None:
        drop_partitions(lock, os.path.basename(dst))
    d = os.open(dst, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | (0 if start else os.O_EXCL), 0o600) if to_file else opend(dst, os.O_RDWR)
    if to_file:
        os.ftruncate(d, size)
    logcmd('ddrescue -d -r%d /dev/%s %s   # same job, done by the built-in copier' % (retries, src, dst), 0, 'running', 0)
    m, small, zero, bad, t, off = buf(BLOCK), buf(4096), bytes(BLOCK), [], time.time(), start
    slow = 0
    h = hashlib.sha256() if not start else None
    try:
        while off < size:
            job.check()
            n = min(BLOCK, size - off)
            try:
                if pread(s, m, off, n) != n:
                    raise OSError(errno.EIO, 'short read')
            except OSError as e:
                if e.errno in (errno.ENODEV, errno.ENXIO):
                    raise Fail('The source drive disappeared at %s. Start the copy again to continue from there' % human(off))
                slow += 1
                for o in range(0, n, 4096):
                    k = min(4096, n - o)
                    for a in range(retries + 1):
                        try:
                            if pread(s, small, off + o, k) != k:
                                raise OSError(errno.EIO, 'short read')
                            m[o:o + k] = small[:k]
                            break
                        except OSError:
                            if a == retries:
                                m[o:o + k] = zero[:k]
                                if bad and bad[-1][0] + bad[-1][1] == off + o:
                                    bad[-1][1] += k
                                else:
                                    bad.append([off + o, k])
                    if not o % (64 * 4096):
                        job.check()
            if not (to_file and m[:n] == zero[:n]):          # keep image files sparse
                pwrite(d, m, off, n)
            if h:
                h.update(memoryview(m)[:n])
            off += n
            job.progress(off, size, 'Copying' + (', %s unreadable so far' % human(sum(b[1] for b in bad)) if bad else ''), mark=off)
        os.fsync(d)
        if not slow:
            learn('clone', size - start, time.time() - t, key)
        job.result.update(bytes=size, unreadable=sum(b[1] for b in bad), bad_ranges=[dict(offset=b[0], bytes=b[1]) for b in bad[:500]], sha256=h.hexdigest() if h else 'not available: the copy was continued', source=src, target=dst)
        if verify and h:
            v = hashlib.sha256()
            r = os.open(dst, os.O_RDONLY) if to_file else opend(dst, os.O_RDONLY)
            try:
                for off in range(0, size, BLOCK):
                    job.check()
                    n = min(BLOCK, size - off)
                    pread(r, m, off, n)
                    v.update(memoryview(m)[:n])
                    job.progress(off + n, size, 'Reading the copy back')
            finally:
                os.close(r)
            if v.hexdigest() != h.hexdigest():
                raise Fail('The copy does not match what was read from the source. Do not rely on it')
            job.result['verified'] = True
        if to_file:
            with open(dst + '.report.json', 'w') as f:
                json.dump(job.result, f, indent=1)
    finally:
        for x in (s, d, lock):
            if x is not None:
                os.close(x)
    if bad:
        job.warn('%s in %d places could not be read and is zero in the copy. The report lists where.' % (human(sum(b[1] for b in bad)), len(bad)))
    if live:
        job.warn('The drive was in use while it was copied, so files that changed during the copy may be inconsistent in it.')


# ---------------------------------------------------------------- speed tests
def disk_speed(job, disk, size, seconds=3):
    """Read-only: sequential speed at five places, and random 4 KB reads."""
    fd, r = opend('/dev/' + disk, os.O_RDONLY), dict(seq=[], disk=disk)
    m = buf(BLOCK)
    try:
        for i, f in enumerate((0, .25, .5, .75, .97)):
            o = int(size * f) // BLOCK * BLOCK
            t = time.time()
            n = 0
            while time.time() - t < seconds and o + n + BLOCK <= size:
                job.check()
                n += pread(fd, m, o + n, BLOCK)
            r['seq'].append(dict(at=int(f * 100), mbs=round(n / 1e6 / max(.001, time.time() - t), 1)))
            job.progress(i + 1, 6, 'Reading at %d%% of the disk' % (f * 100))
        t, n, lat = time.time(), 0, []
        while time.time() - t < seconds * 2:
            job.check()
            a = time.time()
            pread(fd, m, random.randrange(0, size // 4096 - 1) * 4096, 4096)
            lat.append(time.time() - a)
        lat.sort()
        r.update(iops=round(len(lat) / (time.time() - t)), ms=round(1000 * statistics.mean(lat), 2), ms99=round(1000 * lat[int(len(lat) * .99)], 2))
        job.progress(6, 6, 'Done')
    finally:
        os.close(fd)
    logcmd('fio --name=seq --filename=/dev/%s --readonly --rw=read --bs=4M --direct=1 --runtime=%d --time_based   # equivalent' % (disk, seconds), 0, json.dumps(r), 0)
    return r


TESTS = {'seqwrite': ('Large file write', ['--rw=write', '--bs=1M', '--iodepth=4', '--end_fsync=1'], 'bw', 'MB/s'),
         'seqread': ('Large file read', ['--rw=read', '--bs=1M', '--iodepth=4'], 'bw', 'MB/s'),
         'syncwrite': ('Small safe writes (4 KB, synced)', ['--rw=randwrite', '--bs=4k', '--iodepth=1', '--fsync=1'], 'iops', 'per second'),
         'randread': ('Small random reads (4 KB)', ['--rw=randread', '--bs=4k', '--iodepth=8'], 'iops', 'per second'),
         'mixed': ('Office mix (70% read, 16 KB)', ['--rw=randrw', '--rwmixread=70', '--bs=16k', '--iodepth=4'], 'iops', 'per second')}


def volume_test(folder, test, seconds=10, size='1G'):
    name, args, unit, _ = TESTS[test]
    f = os.path.join(folder, '.mdm-speedtest')
    a = ['fio', '--name=t', '--filename=' + f, '--size=' + size, '--ioengine=libaio', '--direct=1', '--time_based', '--runtime=%d' % seconds, '--output-format=json', '--refill_buffers'] + args
    c, o = run(a, change=True, timeout=seconds + 180, note='speed test')
    try:
        j = json.loads(o[o.index('{'):])['jobs'][0]
    except (ValueError, KeyError, IndexError):
        raise Fail('The speed test gave no usable answer: ' + o[-300:])
    side = [j['read'], j['write']]
    return round(sum(s['bw'] for s in side) * 1024 / 1e6, 1) if unit == 'bw' else round(sum(s['iops'] for s in side), 1)


def cleanup_test(folder):
    try:
        os.unlink(os.path.join(folder, '.mdm-speedtest'))
    except OSError:
        pass


def compare(a, b):
    """Plain verdict on two lists of results: only calls a winner when the ranges are clearly apart."""
    ma, mb = statistics.median(a), statistics.median(b)
    if not ma:
        return dict(a=ma, b=mb, pct=0, verdict='No usable result')
    pct = round(100.0 * (mb - ma) / ma, 1)
    apart = min(b) > max(a) or min(a) > max(b)
    noise = round(100 * max((max(x) - min(x)) / max(statistics.median(x), .001) for x in (a, b)), 1)
    v = 'No clear difference (runs vary by %s%%)' % noise if not apart or abs(pct) < 3 else 'B is faster by %s%%' % pct if pct > 0 else 'A is faster: B loses %s%%' % abs(pct)
    return dict(a=ma, b=mb, pct=pct, noise=noise, clear=apart and abs(pct) >= 3, verdict=v)
