"""DSM's own register of arrays (space_table). Arrays removed outside Storage Manager stay listed there."""
import glob, json, os, re, shutil, time
from .util import Fail, logcmd, out, rd, spath

LIB, RUN = '/var/lib/space/', '/run/space/space_table'


def files():
    return [f for f in sorted(glob.glob('/etc/space/space_table/space_table_*'))[-2:] + [LIB + 'space_table', RUN] if os.path.isfile(f)]


def live():
    r = set()
    for l in rd('/proc/partitions').splitlines()[2:]:
        n = l.split()[3]
        if re.match(r'((sata|sas)\d+|nvme\d+n\d+)p\d+$|sd[a-z]+\d+$', n):
            r.update(re.findall(r'UUID : ([0-9a-f:]{35})', out('mdadm', '--examine', '/dev/' + n)))
    for m in glob.glob('/sys/block/md*'):
        r.update(re.findall(r'UUID : ([0-9a-f:]{35})', out('mdadm', '--detail', '/dev/' + os.path.basename(m))))
    return r


def scan():
    ok, pv, r = live(), out('pvs', '--noheadings', '-o', 'pv_name').split(), []
    if not ok or not pv:
        raise Fail('Could not read the arrays')
    for f in files():
        try:
            d = json.load(open(f))
        except ValueError:
            raise Fail('%s is not in the expected format on this DSM version' % f)
        gone = []
        for pool in d:
            keep = []
            for a in pool['raids']:
                dead = a['uuid'] not in ok and not (a['md_path'] in pv and os.path.exists(a['md_path']))
                (gone if dead else keep).append(a)
            if not keep:
                raise Fail('The register would be empty afterwards, so nothing was changed')
            pool['raids'] = keep
        r.append((f, d, gone))
    return r


def ghosts():
    s = {a['uuid']: a['md_path'] for _, _, g in scan() for a in g}
    return [dict(uuid=u, md=m) for u, m in s.items()]


def write(f, text):
    keep = spath('register-backup')
    os.makedirs(keep, mode=0o700, exist_ok=True)
    shutil.copy2(f, '%s/%s.%d' % (keep, f.strip('/').replace('/', '_'), time.time()))
    st = os.stat(f)
    fd = os.open(f + '.new', os.O_WRONLY | os.O_CREAT | os.O_TRUNC, st.st_mode & 0o777)
    with os.fdopen(fd, 'w') as h:
        h.write(text)
        h.flush()
        os.fsync(h.fileno())
    os.replace(f + '.new', f)
    logcmd('# rewrote %s without stale arrays (copy in %s)' % (f, keep), 0, '', 0)


def clean():
    dead = set()
    for f, d, gone in scan():
        if gone:
            dead |= {a['uuid'] for a in gone}
            write(f, json.dumps(d, separators=(',', ':')))
    f = LIB + 'space_resource'
    if dead and os.path.isfile(f):
        L = open(f).read().splitlines(True)
        k = [l for l in L if not (re.match(r'\d+=', l) and l.strip().split('=')[1] in dead)]
        if len(k) != len(L):
            write(f, ''.join(k))
    return sorted(dead)
