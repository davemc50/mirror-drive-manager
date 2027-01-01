"""Network drives: an iSCSI disk that another NAS or server lends us, used here as if it sat in a bay.
Meant as temporary help. The rules in ops.py make sure that losing the network can never cost data; this file connects,
reconnects after an outage or a restart, and lets a drive rejoin its array when only changes have to be copied."""
import glob, os, re, socket, time
from . import inventory as inv
from .util import Fail, append, human, lab, load, now, out, rd, run, save, span

REC, NODES, WAIT = 'netdrives.json', '/etc/iscsi/nodes', 15          # WAIT: seconds without an answer before the array goes on without the drive
STALL = 'If the network drops, everything that writes to this array waits for about %d seconds. Then the array goes on without the drive.' % (WAIT + 10)
ERR = {'24': 'The other side refused the login. Check the CHAP name and password, and that this NAS is allowed to use the target', '8': 'No answer in time', '15': 'Already connected', '21': 'The other side does not offer that target'}


def records():
    return load(REC, {})


def info(name):
    """Session facts for a drive such as iscsi1, or None for other drives."""
    if not name.startswith('iscsi'):
        return None
    m = re.search(r'/session(\d+)/', os.path.realpath('/sys/block/%s/device' % name))
    if not m:
        return dict(iqn='', host='', port='', sid='', online=False)
    s, c = '/sys/class/iscsi_session/session%s/' % m.group(1), '/sys/class/iscsi_connection/connection%s:0/' % m.group(1)
    return dict(iqn=rd(s + 'targetname'), host=rd(c + 'persistent_address'), port=rd(c + 'persistent_port'), sid=m.group(1),
                online=rd(s + 'state') == 'LOGGED_IN' and rd('/sys/block/%s/device/state' % name) == 'running')


def serial(name):
    try:
        with open('/sys/block/%s/device/vpd_pg80' % name, 'rb') as f:
            return re.sub(r'[^\w.:-]', '', f.read()[4:].decode('ascii', 'replace'))[:64]
    except OSError:
        return ''


def names():
    return [os.path.basename(p) for p in glob.glob('/sys/block/iscsi*')]


def session(iqn):
    for s in glob.glob('/sys/class/iscsi_session/session*'):
        if rd(s + '/targetname') == iqn:
            return os.path.basename(s)[7:]
    return ''


# ---------------------------------------------------------------- checks for the plan
def address(host, port):
    """Refuses nonsense, this NAS itself, and machines that don't answer. Changes nothing."""
    if not re.match(r'^[A-Za-z0-9]([A-Za-z0-9.-]{0,250}[A-Za-z0-9])?$', host):
        raise Fail('Type the name or address of the NAS or server that lends the drive')
    if not 0 < port < 65536:
        raise Fail('The port must be a number, normally 3260')
    try:
        ip = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)[0][4][0]
    except OSError:
        raise Fail('The name %s can not be found in the network' % host)
    if not lab():
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.bind((ip, 0))                                  # only works for an address of our own
            raise Fail('That is this NAS itself. A drive that lives on its own pool would lock the NAS up; use another machine')
        except OSError:
            pass
        finally:
            s.close()
    try:
        socket.create_connection((ip, port), 3).close()
    except OSError as e:
        raise Fail('%s does not answer on port %d (%s). Is the iSCSI target switched on there, and allowed through the firewall?' % (host, port, e.strerror or 'no answer'))


def offered(host, port):
    t = out('iscsiadm', '-m', 'discovery', '-t', 'sendtargets', '-o', 'nonpersistent', '-p', '%s:%d' % (host, port), timeout=15)
    return sorted(set(re.findall(r'^\S+ (iqn\.\S+|eui\.\S+|naa\.\S+)', t, re.M)))


# ---------------------------------------------------------------- connect and disconnect
def ready():
    """Driver and helper program. DSM ships both, but starts neither."""
    if not os.path.isdir('/sys/module/iscsi_tcp'):
        run(['modprobe', 'iscsi_tcp'], change=True)
    if not out('pidof', 'iscsid').strip():
        run(['systemctl', 'start', 'iscsid'], change=True, timeout=30)
        time.sleep(1)


def secret(iqn, user, password):
    """The password goes straight into the root-only record, so it never shows up in a command line or a log."""
    for f in glob.glob('%s/%s/*' % (NODES, glob.escape(iqn))):
        f = f if os.path.isfile(f) else os.path.join(f, 'default')
        keep = [l for l in open(f).read().splitlines() if not l.startswith('node.session.auth.')]
        i = next((k for k, l in enumerate(keep) if l.startswith('# END')), len(keep))
        keep[i:i] = ['node.session.auth.authmethod = CHAP', 'node.session.auth.username = ' + user, 'node.session.auth.password = ' + password]
        fd = os.open(f + '.new', os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, 'w') as g:
            g.write('\n'.join(keep) + '\n')
        os.replace(f + '.new', f)


def login(iqn, host, port):
    rc, o = run(['iscsiadm', '-m', 'node', '-T', iqn, '-p', '%s:%d' % (host, port), '--login'], change=True, check=False, timeout=60)
    if rc not in (0, 15):
        m = re.search(r'error \((\d+)', o)
        raise Fail(ERR.get(m.group(1) if m else str(rc), 'The connection failed: ' + o.strip()[-200:]))
    for _ in range(30):
        new = [n for n in names() if (info(n) or {}).get('iqn') == iqn and inv.rdi('/sys/block/%s/size' % n)]
        if new:
            time.sleep(1)
            return new
        time.sleep(.5)
    raise Fail('Connected, but no drive appeared. Is a LUN mapped to that target?')


def connect(iqn, host, port, user='', password=''):
    """Step of a job. Leaves nothing behind when it fails."""
    def fn(job):
        ready()
        at = ['iscsiadm', '-m', 'node', '-T', iqn, '-p', '%s:%d' % (host, port)]
        run(at + ['-o', 'new'], change=True)
        try:
            for k, v in (('node.startup', 'manual'), ('node.session.timeo.replacement_timeout', WAIT), ('node.conn[0].timeo.noop_out_interval', 5), ('node.conn[0].timeo.noop_out_timeout', 5),
                         ('node.conn[0].timeo.login_timeout', 10), ('node.session.initial_login_retry_max', 2)):
                run(at + ['-o', 'update', '-n', k, '-v', v], change=True)
            if user:
                secret(iqn, user, password)
            new = login(iqn, host, port)
        except Fail:
            if session(iqn):
                run(at + ['--logout'], change=True, check=False, timeout=40)
            run(at + ['-o', 'delete'], change=True, check=False)
            raise
        r = records()
        r[iqn] = dict(iqn=iqn, host=host, port=port, since=now(), want=[])
        save(REC, r)
        job.result['drive'] = ', '.join('%s (%s)' % (n, human(inv.rdi('/sys/block/%s/size' % n) * 512)) for n in new)
    return fn


def disconnect(d):
    def fn(job):
        n = d['net']
        r = records()
        x = r.pop(n['iqn'], None) or dict(host=n['host'], port=n['port'])
        save(REC, r)                                          # first, so the watcher doesn't connect it again
        at = ['iscsiadm', '-m', 'node', '-T', n['iqn'], '-p', '%s:%s' % (x['host'], x['port'])]
        run(['blockdev', '--flushbufs', '/dev/' + d['name']], change=True, check=False, timeout=40)
        run(at + ['--logout'], change=True, timeout=60)
        run(at + ['-o', 'delete'], change=True, check=False)
    return fn


# ---------------------------------------------------------------- keep it connected
K = dict(first=True, again={}, rejoined={}, note={})


def say(iqn, text, remember, serials):
    """Once per change, in the history of the drive."""
    if K['note'].get(iqn) != text:
        K['note'][iqn] = text
        for s in serials:
            remember(s, text, 'service')


def rejoin(a, part, remember, ser):
    """Only ever a quick rejoin. A full rebuild is a decision for a person."""
    k = [t for t in K['rejoined'].get((a['name'], part), []) if time.time() - t < 3600]
    if len(k) >= 3:
        say(part, 'The network connection keeps dropping. It is not put back into %s by itself any more' % a['name'], remember, [ser])
        return False
    if not a['bitmap']:
        say(part, '%s has no change list, so the drive is not put back by itself' % a['name'], remember, [ser])
        return False
    K['rejoined'][(a['name'], part)] = k + [time.time()]
    run(['mdadm', '/dev/' + a['name'], '--remove', '/dev/' + part], change=True, check=False)
    rc, _ = run(['mdadm', '/dev/' + a['name'], '--re-add', '/dev/' + part], change=True, check=False, note='network drive is back')
    remember(ser, 'Back on the network, %s %s' % ('rejoined' if not rc else 'but could not rejoin', a['name']), 'service')
    return not rc


def keep(e, busy, uuid_of, examine, remember):
    """Called by the watcher every few seconds. busy: a job is changing arrays, so hands off."""
    r = records()
    if not r:
        K['first'] = False
        return
    changed, t = False, time.time()
    ds = {d['name']: d for d in e['disks'] if d.get('net')}
    for iqn, x in r.items():
        mine = {n: d for n, d in ds.items() if d['net']['iqn'] == iqn}
        fresh = K['first']
        if not mine and not session(iqn):
            n, due = K['again'].get(iqn, (0, 0))
            if t < due:
                continue
            K['again'][iqn] = (n + 1, t + min(600, 15 * 2 ** n))
            try:
                ready()
                login(iqn, x['host'], x['port'])
                K['again'].pop(iqn, None)
                inv.forget()
                e = inv.everything(light=True)
                mine, fresh = {d['name']: d for d in e['disks'] if d.get('net') and d['net']['iqn'] == iqn}, True
            except Fail as err:
                append('commands.jsonl', dict(t=now(), job='', user='service', cmd='# network drive %s: %s' % (x['host'], err), rc=1, out='', secs=0, note=''))
                continue
        sers = [d['serial'] for d in mine.values()]
        if any(not d['net']['online'] for d in mine.values()):
            say(iqn, 'The network connection to %s is lost' % x['host'], remember, sers)
            continue
        say(iqn, 'Connected to ' + x['host'], remember, sers)
        if busy:
            continue
        here = [(a, m) for a in e['arrays'] for m in a['members'] if m['disk'] in mine]
        for a, m in here:
            if 'faulty' in m['state']:
                rejoin(a, m['dev'], remember, mine[m['disk']]['serial'])
        want = [[uuid_of(a), mine[m['disk']]['serial'], int(m['dev'].rsplit('p', 1)[1])] for a, m in here if 'p' in m['dev'][5:]]
        if fresh:                                             # after a restart the arrays came up without it
            for u, s, n in x.get('want', []):
                if [u, s, n] in want:
                    continue
                a = next((a for a in e['arrays'] if uuid_of(a) == u and a['degraded']), None)
                d = next((d for d in mine.values() if d['serial'] == s), None)
                p = next((p for p in d['parts'] if p['n'] == n and not p['md'] and not p['use']), None) if d else None
                if a and p and examine(p['dev'])['uuid'] == u and rejoin(a, p['dev'], remember, s):
                    want.append([u, s, n])
        if want != x.get('want'):
            x['want'], changed = want, True
    K['first'] = False
    if changed:
        cur = records()
        for iqn in cur:
            if iqn in r:
                cur[iqn]['want'] = r[iqn].get('want', [])
        save(REC, cur)


# ---------------------------------------------------------------- a folder on a network drive
def label(dev):
    """(type, uuid, label) of the file system on a whole drive."""
    t = out('blkid', '-p', '-o', 'export', dev)
    g = lambda k: (re.search(r'^%s=(.*)$' % k, t, re.M) or ['', ''])[1]
    return g('TYPE') or g('PTTYPE'), g('UUID'), g('LABEL')


def attach(m):
    """Mount a folder from mounts.json that lives on a network drive. True when it is there."""
    n = next((n for n in names() if serial(n) == m['net'] and (info(n) or {}).get('online')), None)
    if not n or label('/dev/' + n)[1] != m['uuid'] or not os.path.isdir(m['dir']):
        return False
    return run(['mount', '-o', 'noatime,errors=remount-ro', '/dev/' + n, m['dir']], change=True, check=False, note='folder on a network drive')[0] == 0


def folders():
    """Bring folders back after an outage: a file system that saw errors has turned itself read-only."""
    for m in load('mounts.json', []):
        if 'net' not in m:
            continue
        n = next((n for n in names() if serial(n) == m['net'] and (info(n) or {}).get('online')), None)
        if not n:
            continue
        l = next((l.split() for l in rd('/proc/mounts').splitlines() if l.split()[1].replace('\\040', ' ') == m['dir']), None)
        if l and l[3].split(',')[0] == 'rw' and l[0] == '/dev/' + n:
            continue
        if l:
            if run(['umount', m['dir']], change=True, check=False)[0]:
                run(['umount', '-l', m['dir']], change=True, check=False)
            run(['e2fsck', '-p', '/dev/' + n], change=True, check=False, timeout=1800)
        attach(m)
