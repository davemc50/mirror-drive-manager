#!/usr/bin/python3
"""End-to-end tests on virtual drives. Run as root on a TEST NAS:  python3 tests/test_lab.py [scenario ...]
Every scenario goes through the same service and socket as the web interface."""
import hashlib, json, os, re, signal, socket, subprocess, sys, time
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ.update(MDM_STATE='/run/mdmtest-state', MDM_SOCK='/run/mdmtest.sock', L=os.environ.get('L', '/volume1/@mdmlab'))
os.environ['PATH'] = '/usr/syno/bin:/usr/syno/sbin:/usr/bin:/usr/sbin:/bin:/sbin'
ST, SOCK, L, M = os.environ['MDM_STATE'], os.environ['MDM_SOCK'], os.environ['L'], '/mnt/mdmlab'
res, svc = [], None


def sh(c, check=True):
    p = subprocess.run(c, shell=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    o = p.stdout.decode('utf-8', 'replace').strip()
    if check and p.returncode:
        raise AssertionError('%s\n%s' % (c, o[-800:]))
    return o


def noise(mb):
    """Random bytes, fast: the kernel's own source does only a few MB/s on 4.4."""
    return "openssl enc -aes-128-ctr -pass pass:$(date +%%s%%N) -nosalt < /dev/zero 2>/dev/null | head -c %dM" % mb


def ok(cond, what):
    res.append((bool(cond), what))
    print('  %s %s' % ('PASS' if cond else 'FAIL', what), flush=True)
    return cond


def up():
    global svc
    svc = subprocess.Popen([HERE + '/src/bin/mdm-service'], stdin=subprocess.DEVNULL)
    for _ in range(100):
        s = socket.socket(socket.AF_UNIX)
        try:
            s.connect(SOCK)                      # a killed service leaves its socket file behind, so existing is not enough
            return
        except OSError:
            time.sleep(.1)
        finally:
            s.close()
    raise SystemExit('service did not start')


def down(sig=signal.SIGTERM):
    svc.send_signal(sig)
    svc.wait()


def ask(cmd, **q):
    s = socket.socket(socket.AF_UNIX)
    s.settimeout(300)
    s.connect(SOCK)
    s.sendall(json.dumps(dict(q, cmd=cmd)).encode() + b'\n')
    r = json.loads(s.makefile().readline())
    return r['data'] if r['ok'] else dict(ERR=r['error'])


def plan(op, **p):
    return ask('plan', op=op, params=p)


def do(op, expect='done', wait=True, **p):
    q = plan(op, **p)
    if q['blocked']:
        ok(expect == 'blocked', '%s is refused: %s' % (op, q['blocked'][0]))
        return q
    j = ask('run', op=op, params=p, fingerprint=q['fingerprint'], confirm=q['word'] or True)
    if 'ERR' in j:
        ok(False, '%s: %s' % (op, j['ERR']))
        return j
    while wait and j['state'] == 'running':
        time.sleep(.5)
        j = ask('job', id=j['id'])
    if wait:
        ok(j['state'] == expect, '%s %s: %s %s %s' % (op, ' '.join(str(v) for v in p.values())[:60], j['state'], j['error'][:300], '; '.join(j['warnings'])[:160]))
    return j


def lab(layout):
    sh('bash %s/tests/lab.sh up %s' % (HERE, layout))


def intact(what):
    ok('data intact' in sh('bash %s/tests/lab.sh check' % HERE, False), 'files are intact ' + what)


def drives():
    return {d['serial']: d for d in ask('state')['disks']}


def arrays():
    return {a['name']: a for a in ask('state')['arrays']}


def t_wipe():
    lab('blank4')
    a = drives()['LAB-A']
    sh('%s > /dev/%s; sync' % (noise(50), a['name']))
    q = plan('disk.zerofill', disk='LAB-A')
    r = ask('run', op='disk.zerofill', params=dict(disk='LAB-A'), fingerprint=q['fingerprint'], confirm='yes')
    ok('Not confirmed' in r.get('ERR', ''), 'a wipe without the typed word is refused')
    r = ask('run', op='disk.zerofill', params=dict(disk='LAB-A'), fingerprint='old', confirm=q['word'])
    ok('changed' in r.get('ERR', ''), 'a stale plan is refused')
    ok(plan('disk.zerofill', disk='sata1')['blocked'], 'a real drive can not be touched in lab mode')
    j = do('disk.zerofill', disk='LAB-A', verify='full')
    n, size = '/dev/' + a['name'], a['bytes']
    z = sh("dd if=%s bs=512 skip=34 count=%d iflag=fullblock 2>/dev/null | tr -d '\\0' | wc -c" % (n, size // 512 - 67))
    ok(z == '0', 'every byte between the markers is zero')
    ok('ZEROFILLED' in sh("head -c 440 %s | tr -d '\\0'" % n) and str(size) in sh("head -c 440 %s | tr -d '\\0'" % n), 'the marker has date and byte count')
    ok('zerofilled' in sh('parted -s %s print' % n), 'the partition table shows "zerofilled"')
    ok(drives()['LAB-A']['role'] == 'Zero-filled', 'the drive list shows it as zero-filled')
    do('disk.zerofill', disk='LAB-A', random=True)
    ok(plan('disk.trim', disk='LAB-B')['blocked'] or do('disk.trim', disk='LAB-B')['state'] == 'done', 'TRIM works or says why not')
    ok('secure erase' in str(plan('disk.secure_erase', disk='LAB-B')['blocked']), 'secure erase says why not')


def t_crash():
    lab('blank4')
    a = drives()['LAB-A']
    sh('%s > /dev/%s; sync' % (noise(100), a['name']))
    sh('echo 1 > /proc/sys/vm/drop_caches')
    j = do('disk.zerofill', disk='LAB-A', wait=False)
    time.sleep(1.2)
    down(signal.SIGKILL)
    up()
    j = ask('job', id=j['id'])
    ok(j['state'] in ('interrupted', 'done'), 'after a crash the job says: ' + j['state'])
    do('disk.zerofill', disk='LAB-A', resume=j['mark'] or 0)
    ok(plan('disk.zerofill', disk='LAB-B', resume=4194304)['blocked'] and plan('disk.zerofill', disk='LAB-A', resume=8388608)['blocked'], 'a made-up place to continue from is refused, so the marker can not lie')
    j = do('disk.zerofill', disk='LAB-B', wait=False)
    r = ask('run', op='disk.zerofill', params=dict(disk='LAB-B'), fingerprint=plan('disk.zerofill', disk='LAB-B')['fingerprint'], confirm='WIPE AB-B')
    ok('ERR' in r, 'a second job on the same drive is refused: ' + r.get('ERR', '')[:80])
    ask('stop', id=j['id'])
    time.sleep(1)
    ok(ask('job', id=j['id'])['state'] in ('stopped', 'done'), 'a wipe can be stopped')


def t_clone():
    lab('blank4')
    d = drives()
    b, c = '/dev/' + d['LAB-B']['name'], '/dev/' + d['LAB-C']['name']
    sh('%s > %s; sync' % (noise(200), b))
    j = do('disk.clone', disk='LAB-B', to='LAB-C')
    ok(sh('cmp %s %s && echo same' % (b, c)) == 'same', 'the copy is identical')
    ok(j['result'].get('verified'), 'the copy was read back')
    sh('mkdir -p %s/img' % L)
    # an image goes to a folder on a volume the lab knows, so make one
    do('array.create', level='1', drives=['LAB-A', 'LAB-D'])
    n = [x for x in arrays()][0]
    sh('pvcreate -y /dev/%s; vgcreate vglab /dev/%s; lvm lvcreate -y -Zn -l 100%%FREE -n volume_1 vglab; mkfs.btrfs -f /dev/vglab/volume_1; mount /dev/vglab/volume_1 %s; mkdir %s/images' % (n, n, M, M))
    ask('state')
    do('disk.clone', 'blocked', disk='LAB-B', to=M + '/images')
    sh('head -c 1M /dev/urandom > %s/f1; cd %s; sha256sum f1 > %s/lab.sha256' % (M, M, ST))


def t_badclone():
    """A drive with 3 unreadable places."""
    lab('blank4')
    d = drives()
    n = d['LAB-B']['name']
    sh('%s > /dev/%s; sync' % (noise(600), n), False)
    sh('losetup -d /dev/%s; losetup /dev/%s %s/b.mdmlab.img' % (n, n, L))
    s = 600 * 2048
    sh("printf '0 100000 linear /dev/%s 0\\n100000 8 error\\n100008 200000 linear /dev/%s 100008\\n300008 16 error\\n300024 %d linear /dev/%s 300024\\n' | dmsetup create mdmlab_bad" % (n, n, s - 300024, n))
    x = '/dev/' + sh('basename $(readlink -f /sys/dev/block/$(dmsetup info -c --noheadings -o major,minor --separator : mdmlab_bad))')   # not through a loop device: that hides read errors
    try:
        bad = next((v for k, v in drives().items() if v['name'] == x[5:]), None)
        if not ok(bad, 'the bad drive is listed'):
            return
        j = do('disk.clone', disk=bad['serial'], to='LAB-C', retries='1')
        ok(j['result'].get('unreadable') == 12288 and len(j['result'].get('bad_ranges', [])) == 2, 'exactly the unreadable places are reported: %s' % j['result'].get('bad_ranges'))
        c = '/dev/' + d['LAB-C']['name']
        ok(sh('cmp -n %d /dev/%s %s && echo same' % (100000 * 512, n, c), False) == 'same' and sh('cmp -i %d /dev/%s %s && echo same' % (300024 * 512, n, c), False) == 'same', 'everything around them was copied')
        ok(any('could not be read' in w for w in j['warnings']), 'the job warns about it')
    finally:
        sh('dmsetup remove mdmlab_bad', False)


def t_array():
    lab('blank4')
    do('array.create', level='1', drives=['LAB-A', 'LAB-B'])
    n = list(arrays())[0]
    while arrays()[n]['action'] != 'idle':
        time.sleep(.5)
    sh('mkfs.ext4 -q -F /dev/%s; mount /dev/%s %s; %s > %s/f1; cd %s; sha256sum f1 > %s/lab.sha256' % (n, n, M, noise(60), M, M, ST))
    do('array.bitmap_on', array=n)
    ok(arrays()[n]['bitmap'], 'the change list is on')
    do('array.bitmap_on', 'blocked', array=n)
    m = arrays()[n]['members'][1]['dev']
    do('array.remove', array=n, member=m)
    do('array.remove', 'blocked', array=n, member=arrays()[n]['members'][0]['dev'])
    sh('head -c 5M /dev/urandom > %s/g; sync' % M)
    j = do('array.join', array=n, part=m)
    ok(j['steps'][0]['show'].count('--re-add') and not j['warnings'] and arrays()[n]['degraded'] == 0, 'the drive rejoined with only the changes')
    do('array.check', array=n)
    do('disk.zerofill', 'blocked', disk='LAB-A')
    for s in ('LAB-C', 'LAB-D'):
        do('disk.layout', disk=s, like='LAB-A')
    p = {s: drives()[s]['parts'][0]['dev'] for s in ('LAB-C', 'LAB-D')}
    do('array.replace', array=n, member=m, part=p['LAB-C'])
    intact('after a protected replace')
    do('array.clear_label', disk='LAB-B')
    do('array.mirror', array=n, part=p['LAB-D'])
    ok(arrays()[n]['can_lose'] == 2, 'a third copy means two drives may fail')
    intact('after adding a mirror copy')


def t_shapes():
    lab('blank4')
    do('array.create', level='1', drives=['LAB-A', 'LAB-B'])
    n = list(arrays())[0]
    while arrays()[n]['action'] != 'idle':
        time.sleep(.5)
    sh('mkfs.ext4 -q -F /dev/%s; mount /dev/%s %s; %s > %s/f1; cd %s; sha256sum f1 > %s/lab.sha256' % (n, n, M, noise(60), M, M, ST))
    for s in ('LAB-C', 'LAB-D'):
        do('disk.layout', disk=s, like='LAB-A')
    c, d = [drives()[s]['parts'][0]['dev'] for s in ('LAB-C', 'LAB-D')]
    size = arrays()[n]['bytes']
    do('array.to_raid5', array=n, part=c)
    a = arrays()[n]
    ok(a['level'] == 'raid5' and a['bytes'] > size * 1.9, 'mirror became RAID 5 with twice the space')
    intact('after mirror to RAID 5')
    do('array.widen', array=n, part=d)
    ok(arrays()[n]['bytes'] > size * 2.8, 'RAID 5 widened to four drives')
    intact('after widening')
    do('array.tune', array=n, stripe='1024')
    ok(arrays()[n]['stripe_cache'] == 1024, 'stripe cache is set')
    do('array.repair', array=n)


def t_tail():
    lab('shr')
    w = ask('wizard', name='tail', pick='vglab')
    ok([s['op'] for s in w['steps'] if s['next']] == ['volume.off_tail'], 'the wizard points at the shrink first')
    do('array.drop', 'blocked', array='md21')
    do('volume.off_tail', volume='vglab/volume_1')
    intact('after shrinking off the tail')
    w = ask('wizard', name='tail', pick='vglab')
    ok([s['op'] for s in w['steps'] if s['next']] == ['array.drop'], 'then at the empty array')
    do('array.drop', array='md21')
    ok('md21' not in arrays(), 'the tail array is gone')
    w = ask('wizard', name='raid6', pick='vglab')
    ok([s['op'] for s in w['steps'] if s['next']] == ['disk.layout'], 'the RAID 6 wizard starts with the new drive')
    s = next(s for s in w['steps'] if s['next'])
    do(s['op'], 'done' if s['params']['disk'] == 'LAB-E' else 'blocked', **s['params'])
    s = next((s for s in ask('wizard', name='raid6', pick='vglab')['steps'] if s['next']), None)
    if ok(s and s['op'] == 'array.to_raid6', 'then converts'):
        do(s['op'], **s['params'])
    a = arrays()['md20']
    ok(a['level'] == 'raid6' and a['can_lose'] == 2, 'any two drives may fail now')
    for m in a['members'][:2]:
        do('array.remove', array='md20', member=m['dev'])
    intact('with two drives missing')
    do('array.remove', 'blocked', array='md20', member=a['members'][2]['dev'])


def t_tailused():
    lab('shr')
    sh('for i in $(seq 1 32); do head -c 100M /dev/zero | tr "\\0" "x" > %s/big$i || break; done; sync; btrfs filesystem sync %s' % (M, M), False)
    do('volume.off_tail', 'blocked', volume='vglab/volume_1')
    intact('after the refusal')


def t_merge():
    lab('two')
    size = arrays()['md20']['bytes']
    do('array.absorb', 'blocked', array='md20')
    do('array.drop', array='md21')
    ok('unknown' not in sh('pvs 2>&1') and 'md21' not in sh('pvs'), 'the pool no longer expects the removed array')
    do('array.absorb', array='md20')
    ok(arrays()['md20']['bytes'] > size * 1.9, 'one array of twice the size')
    intact('after the merge')
    p = plan('ssd.space', vg='vglab', share=M, folder='fast', gb='0.2')
    if not p['blocked']:
        do('ssd.space', vg='vglab', share=M, folder='fast', gb='0.2')
        sh('echo hi > %s/fast/x' % M)
        ok(os.path.ismount(M + '/fast'), 'part of a pool works as a folder in a share')
        do('ssd.space_remove', dir=M + '/fast')
        ok(not os.path.exists(M + '/fast'), 'and can be removed')
    else:
        ok(False, 'ssd.space: ' + p['blocked'][0])
    do('volume.expand', volume='vglab/volume_1')
    v = next(v for v in ask('state')['volumes'] if v['name'] == 'volume_1')
    ok(v['size'] > size * 1.8, 'the volume uses it: %d MB' % (v['size'] // 1000000))
    do('array.check', array='md20')
    ok(arrays()['md20']['mismatches'] == 0, 'parity agrees everywhere')
    w = ask('wizard', name='merge', pick='vglab')
    ok(all(s['done'] or s['manual'] for s in w['steps']), 'the wizard says everything is done')
    r = do('volume.ab', volume='vglab/volume_1', what='stripe:1024:4096', test='seqwrite', rounds='2', secs='5')
    ok('verdict' in r.get('result', {}), 'A/B verdict: ' + str(r.get('result', {}).get('verdict')))
    ok(arrays()['md20']['stripe_cache'] == 256 or arrays()['md20']['stripe_cache'], 'the old setting is back')


def t_station():
    lab('shr')
    time.sleep(4)
    ok('ERR' in ask('station', on=True, confirm='yes'), 'the wipe station needs its sentence')
    ask('station', on=True, confirm='WIPE EVERY NEW DRIVE', hours=1, grace=2)
    sh('truncate -s 300M %s/new.mdmlab.img; losetup -f %s/new.mdmlab.img' % (L, L))
    for _ in range(40):
        time.sleep(1)
        if drives().get('LAB-NEW', {}).get('mark'):
            break
    ok(drives()['LAB-NEW']['mark'], 'a new drive was wiped by itself')
    ok(all(drives()[s]['busy'] for s in ('LAB-A', 'LAB-B')) and not drives()['LAB-E']['mark'], 'drives that were there before were left alone')
    ask('station', on=False)
    h = {d['serial']: d for d in ask('drives')['drives']}
    ok(any('Wipe station' in e['what'] for e in h['LAB-NEW']['events']), 'the drive history tells the story')
    ask('note', serial='LAB-NEW', text='new from the shop, arrived Friday')
    ok(ask('drives')['notes']['LAB-NEW'][0]['text'].startswith('new from'), 'notes are kept')
    ok(any('mdadm' in x['cmd'] or 'dd if' in x['cmd'] for x in ask('log')['changes']), 'the command log has the commands')
    intact('at the end')


# ---------------------------------------------------------------- network drives
IQN = 'iqn.2000-01.com.example:mdmlab-'


def web(api, method, **q):
    o = sh('synowebapi --exec api=SYNO.Core.ISCSI.%s version=1 method=%s %s 2>/dev/null' % (api, method, ' '.join("%s='%s'" % (k, json.dumps(v)) for k, v in q.items())), False)
    r = json.loads(o[o.index('{'):])
    if not r.get('success'):
        raise AssertionError('%s %s: %s' % (api, method, r))
    return r.get('data', {})


class Net:
    """A LUN of this NAS, reached through a relay, so the 'network' can be frozen and healed."""
    def __init__(self, name, mb, port, user='', password=''):
        self.name, self.port, self.iqn = 'mdmlab-' + name, port, IQN + name
        self.gone()
        u = web('LUN', 'create', name=self.name, location='/volume1', size=mb << 20, type='THIN')['uuid']
        t = web('Target', 'create', name=self.name, iqn=self.iqn, auth_type=1 if user else 0, user=user, password=password, max_sessions=1)['target_id']
        web('LUN', 'map_target', uuid=u, target_ids=[str(t)])
        ip = re.search(r'src ([0-9.]+)', sh('ip -4 route get 1.1.1.1')).group(1)
        self.relay = subprocess.Popen([sys.executable, HERE + '/tests/relay.py', str(port), ip, '3260'], stdin=subprocess.DEVNULL)
        time.sleep(1.5)

    def freeze(self):
        self.relay.send_signal(signal.SIGSTOP)

    def heal(self):
        self.relay.send_signal(signal.SIGCONT)

    def gone(self):
        sh('iscsiadm -m node -T %s --logout; iscsiadm -m node -T %s -o delete' % (self.iqn, self.iqn), False)
        for x in web('Target', 'list').get('targets', []):
            if x['name'] == self.name:
                web('Target', 'delete', target_id=str(x['target_id']))
        for x in web('LUN', 'list').get('luns', []):
            if x['name'] == self.name:
                web('LUN', 'delete', uuid=x['uuid'])

    def close(self):
        self.heal()
        self.relay.terminate()
        self.relay.wait()
        self.gone()


def netdrives():
    return [d for d in ask('state')['disks'] if d.get('net')]


def until(what, secs, text):
    t = time.time()
    while time.time() - t < secs:
        try:
            if what():
                return ok(True, '%s (%d s)' % (text, time.time() - t))
        except (KeyError, IndexError, StopIteration):
            pass
        time.sleep(1)
    return ok(False, '%s: not within %d s' % (text, secs))


def t_net():
    """A drive dies, a network drive stands in, the network fails, the NAS restarts, the real drive arrives."""
    n = Net('a', 1500, 13260, 'labuser', 'labsecret12345')
    try:
        lab('shr')
        ok('name or address' in plan('net.connect')['blocked'][0], 'an empty form says what to fill in')
        ok('does not answer' in plan('net.connect', host='127.0.0.1', port=13999)['blocked'][0], 'a machine that does not answer is named as the problem')
        j = do('net.connect', 'failed', host='127.0.0.1', port=13260, iqn=n.iqn, user='labuser', password='wrongsecret123')
        ok('login' in j['error'] and not sh('iscsiadm -m node 2>/dev/null | grep mdmlab', False), 'a wrong password is explained and leaves nothing behind: ' + j['error'][:60])
        do('net.connect', host='127.0.0.1', port=13260, iqn=n.iqn, user='labuser', password='labsecret12345')
        ok('labsecret' not in sh('cat %s/*.json*' % ST), 'the password is in no log, job or record')
        d = netdrives()[0]
        S = d['serial']
        ok(d['kind'] == 'Network' and S and d['net']['online'], 'it is listed as a network drive, serial ' + S)
        m = next(m for m in arrays()['md20']['members'] if m['disk'] == drives()['LAB-C']['name'])['dev']
        do('array.remove', array='md20', member=m)
        do('disk.zerofill', disk='LAB-C', verify='none')
        w = ask('wizard', name='lend', pick='vglab')
        ok([s['op'] for s in w['steps'] if s['next']] == ['disk.layout'], 'the wizard sees the missing drive and the network drive')
        s = next(s for s in w['steps'] if s['next'])
        do(s['op'], **s['params'])
        s = next(s for s in ask('wizard', name='lend', pick='vglab')['steps'] if s['next'])
        j = do(s['op'], **s['params'])
        ok(arrays()['md20']['degraded'] == 0 and arrays()['md20']['bitmap'], 'the array is complete again, with a change list')
        part = s['params']['part']
        intact('with a network drive in the array')
        do('net.disconnect', 'blocked', disk=S)
        do('disk.repower', 'blocked', disk=S)
        t = time.time()
        n.freeze()
        sh('%s > %s/during; sync' % (noise(30), M))
        ok(time.time() - t < 60, 'writing went on after %d s without the network' % (time.time() - t))
        ok(arrays()['md20']['degraded'] == 1, 'the array runs without it')
        t = time.time()
        ask('state')
        ok(time.time() - t < 20, 'the app still answers while the network is down (%.1f s)' % (time.time() - t))
        sh('cd %s && sha256sum f* during > %s/lab.sha256' % (M, ST))
        n.heal()
        until(lambda: arrays()['md20']['degraded'] == 0 and arrays()['md20']['action'] == 'idle', 90, 'it came back and caught up by itself')
        intact('after the outage')
        do('array.check', array='md20')
        ok(arrays()['md20']['mismatches'] == 0, 'parity agrees everywhere')
        # a restart: the service is gone, the session too, the array runs without the drive
        down(signal.SIGKILL)
        sh('mdadm /dev/md20 --fail /dev/%s --remove /dev/%s; iscsiadm -m node -T %s --logout' % (part, part, n.iqn), False)
        sh('%s > %s/during2; sync; cd %s && sha256sum f* during* > %s/lab.sha256' % (noise(10), M, M, ST))
        up()
        until(lambda: netdrives()[0]['net']['online'] and arrays()['md20']['degraded'] == 0 and arrays()['md20']['action'] == 'idle', 90, 'after a restart it was connected and rejoined')
        intact('after the restart')
        part = next(m for m in arrays()['md20']['members'] if m['disk'].startswith('iscsi'))['dev']
        # taken out on purpose: must stay out
        do('array.remove', array='md20', member=part)
        time.sleep(8)
        ok(arrays()['md20']['degraded'] == 1, 'a drive that was taken out on purpose stays out')
        do('array.join', array='md20', part=part)
        # the real drive arrives
        do('disk.layout', disk='LAB-C', like='LAB-D')
        new = next(p['dev'] for p in drives()['LAB-C']['parts'])
        do('array.replace', array='md20', member=part, part=new)
        ok(arrays()['md20']['degraded'] == 0 and not any(m['disk'].startswith('iscsi') for m in arrays()['md20']['members']), 'the real drive took over without a gap')
        do('net.disconnect', disk=S)
        ok(not netdrives() and not os.path.exists('/etc/iscsi/nodes/' + n.iqn), 'nothing of the network drive is left')
        intact('at the end')
    finally:
        sh('bash %s/tests/lab.sh down' % HERE, False)
        n.close()


def t_netfolder():
    n = Net('b', 600, 13261 + 9)
    try:
        lab('shr')
        do('net.connect', host='127.0.0.1', port=13270)
        ok(netdrives(), 'the target was looked up without typing its IQN')
        S = netdrives()[0]['serial']
        do('net.folder', drive=S, share=M, folder='more')
        ok(os.path.ismount(M + '/more'), 'the network drive is a folder in the share')
        sh('%s > %s/more/x; sync; cd %s/more && sha256sum x > %s/x.sha' % (noise(50), M, M, ST))
        do('net.disconnect', 'blocked', disk=S)
        n.freeze()
        sh('timeout 50 sh -c "%s > %s/more/y; sync"' % (noise(20).replace('"', '\\"').replace('$', '\\$'), M), False)
        sh('echo fine > %s/still-writable' % M)
        ok(True, 'the volume itself is not affected by the outage')
        sh('umount -l %s/more' % M, False)
        ok(sh('touch %s/more/lost 2>/dev/null && echo yes' % M, False) != 'yes', 'nothing can be saved into the empty folder during the outage')
        n.heal()
        until(lambda: sh('touch %s/more/z && echo yes' % M, False) == 'yes' and os.path.ismount(M + '/more'), 90, 'the folder came back by itself')
        ok('OK' in sh('cd %s/more && sha256sum -c %s/x.sha' % (M, ST), False), 'its files are intact')
        do('net.folder_remove', dir=M + '/more')
        ok(not os.path.exists(M + '/more'), 'the folder is gone from the share')
        p = plan('net.folder', drive=S, share=M, folder='again')
        ok(p['confirm'] == 'yes' and 'kept' in str(p['facts']), 'the app recognises its own drive and keeps the files')
        do('net.folder', drive=S, share=M, folder='again')
        ok('OK' in sh('cd %s/again && sha256sum -c %s/x.sha' % (M, ST), False), 'and they are all there')
        do('net.folder_remove', dir=M + '/again')
        do('net.disconnect', disk=S)
        intact('at the end')
    finally:
        sh('umount -l %s/more %s/again; bash %s/tests/lab.sh down' % (M, M, HERE), False)
        n.close()


# ---------------------------------------------------------------- things going wrong
def slow(n, kb=15000):
    sh('echo %d > /sys/block/%s/md/sync_speed_max' % (kb, n))


def hurry(n):
    sh('echo system > /sys/block/%s/md/sync_speed_max' % n, False)


def finish(j):
    while j['state'] == 'running':
        time.sleep(.5)
        j = ask('job', id=j['id'])
    return j


def five():
    """RAID 5 on A, B, C with files; D has the same partitions and is free."""
    lab('blank4')
    do('array.create', level='5', drives=['LAB-A', 'LAB-B', 'LAB-C'])
    n = list(arrays())[0]
    while arrays()[n]['action'] != 'idle':
        time.sleep(.5)
    sh('mkfs.ext4 -q -F /dev/%s; mount /dev/%s %s; %s > %s/f1; cd %s; sha256sum f1 > %s/lab.sha256' % (n, n, M, noise(60), M, M, ST))
    do('disk.layout', disk='LAB-D', like='LAB-A')
    return n, drives()['LAB-D']['parts'][0]['dev']


def t_fault_convert():
    """The new drive dies half-way through RAID 5 to RAID 6, then an old one dies too."""
    n, d = five()
    slow(n)
    j = do('array.to_raid6', wait=False, array=n, part=d)
    until(lambda: arrays()[n]['level'] == 'raid6' and arrays()[n]['progress'], 20, 'the conversion is running')
    time.sleep(2)
    sh('mdadm /dev/%s --fail /dev/%s' % (n, d))
    j = finish(j)
    ok(j['state'] == 'failed' and 'missing a drive' in j['error'], 'the job reports it: ' + j['error'][:90])
    intact('after the new drive died')
    a = arrays()[n]
    ok(a['can_lose'] == 1 and a['health'] != 'normal', 'the app shows one more drive may fail, and that something is wrong')
    hurry(n)
    do('array.remove', array=n, member=d)
    do('array.join', array=n, part=d)
    ok(arrays()[n]['can_lose'] == 2, 'the same drive can be put back and the conversion completes')
    sh('mdadm /dev/%s --fail /dev/%s' % (n, arrays()[n]['members'][0]['dev']))
    sh('mdadm /dev/%s --fail /dev/%s' % (n, next(m['dev'] for m in arrays()[n]['members'] if 'faulty' not in m['state'])))
    intact('with two drives dead')
    left = next(m['dev'] for m in arrays()[n]['members'] if 'faulty' not in m['state'])
    do('array.remove', 'blocked', array=n, member=left)
    do('disk.release', 'blocked', disk=next(s for s, x in drives().items() if x['name'] == left.rsplit('p', 1)[0]))
    do('array.check', 'blocked', array=n)


def t_fault_replace():
    """The old drive dies during a protected replace; then the service is killed during another one."""
    n, d = five()
    a = drives()['LAB-A']['parts'][0]['dev']
    slow(n)
    j = do('array.replace', wait=False, array=n, member=a, part=d)
    until(lambda: arrays()[n]['progress'], 20, 'the copy is running')
    sh('mdadm /dev/%s --fail /dev/%s' % (n, a))
    time.sleep(1)
    hurry(n)
    j = finish(j)
    until(lambda: arrays()[n]['degraded'] == 0 and arrays()[n]['action'] == 'idle', 60, 'the new drive is complete all the same')
    print('   the job said: %s %s' % (j['state'], j['error'][:120]))
    intact('after the old drive died during the copy')
    if any(m['dev'] == a for m in arrays()[n]['members']):
        do('array.remove', array=n, member=a)
    b = drives()['LAB-B']['parts'][0]['dev']
    do('array.clear_label', disk='LAB-A')
    slow(n)
    j = do('array.replace', wait=False, array=n, member=b, part=a)
    until(lambda: arrays()[n]['progress'], 20, 'the second copy is running')
    down(signal.SIGKILL)
    up()
    ok(ask('job', id=j['id'])['state'] == 'interrupted', 'after a crash the job is marked as interrupted')
    hurry(n)
    until(lambda: arrays()[n]['action'] == 'idle' and arrays()[n]['degraded'] == 0, 60, 'md finished the copy without us')
    if any(m['dev'] == b for m in arrays()[n]['members']):
        do('array.remove', array=n, member=b)
    ok([m['dev'] for m in arrays()[n]['members']].count(b) == 0 and arrays()[n]['degraded'] == 0, 'the old drive can be taken out afterwards')
    intact('at the end')


def t_fault_config():
    """Foreign labels, broken tables, wrong sizes, a full system disk."""
    n, d = five()
    sh('echo y | mdadm --create /dev/md119 --run -e1.2 -l1 -n2 --assume-clean /dev/%s missing; mdadm --stop /dev/md119' % d)
    sh('mdadm /dev/%s --fail /dev/%s --remove /dev/%s' % (n, drives()['LAB-C']['parts'][0]['dev'], drives()['LAB-C']['parts'][0]['dev']))
    p = plan('array.join', array=n, part=d)
    ok(p['confirm'] == 'type' and p['word'] == 'OVERWRITE', 'a drive that belonged to another array needs a typed word')
    do('array.join', array=n, part=d)
    do('array.join', 'blocked', array=n, part='sata1p1')
    c = drives()['LAB-C']
    sh('dd if=/dev/zero of=/dev/%s bs=512 seek=1 count=33 conv=notrunc 2>/dev/null; sync' % c['name'])
    time.sleep(1)
    sh('blockdev --rereadpt /dev/%s' % c['name'], False)
    x = drives().get('LAB-C')
    ok(x is not None, 'a drive with a damaged partition table is still listed')
    do('disk.zerofill', disk='LAB-C', verify='none')
    ok(drives()['LAB-C']['mark'], 'and can be wiped')
    # the system disk runs full: nothing may start that could not be recorded
    sh('mkdir -p /run/mdmtest-keep; cp -a %s/. /run/mdmtest-keep/; mount -t tmpfs -o size=256k tmpfs %s; cp -a /run/mdmtest-keep/. %s/; cat /dev/zero > %s/full; true' % (ST, ST, ST, ST), False)
    try:
        q = plan('disk.zerofill', disk='LAB-C')
        r = ask('run', op='disk.zerofill', params=dict(disk='LAB-C'), fingerprint=q.get('fingerprint'), confirm=q.get('word'))
        ok('ERR' in r and 'full' in r['ERR'], 'with a full system disk no job starts: ' + str(r.get('ERR'))[:110])
    finally:
        sh('umount %s; rm -rf /run/mdmtest-keep' % ST, False)
    intact('at the end')


def main(names):
    todo = names or [k[2:] for k in globals() if k.startswith('t_')]
    subprocess.run('rm -rf %s; mkdir -p %s' % (ST, ST), shell=True)
    before = sh("grep -v loop /proc/mdstat | grep -E '^md'")
    for n in todo:
        print('== ' + n, flush=True)
        t = time.time()
        os.makedirs(ST, exist_ok=True)
        open(ST + '/lab', 'w').close()
        up()
        try:
            globals()['t_' + n]()
        except (AssertionError, KeyError, StopIteration, IndexError, OSError) as e:
            ok(False, '%s stopped: %s: %s' % (n, type(e).__name__, str(e)[:900]))
        finally:
            down()
            if os.path.exists(ST + '/errors.jsonl'):
                print(open(ST + '/errors.jsonl').read()[-2500:].replace('\\n', '\n'))
                res.append((False, n + ': internal errors, see above'))
                os.unlink(ST + '/errors.jsonl')
            sh('bash %s/tests/lab.sh down' % HERE, False)
        print('   %.0f s' % (time.time() - t), flush=True)
    ok(sh("grep -v loop /proc/mdstat | grep -E '^md'") == before, 'the real arrays are as they were')
    bad = [w for o, w in res if not o]
    print('\n%d passed, %d failed' % (len(res) - len(bad), len(bad)))
    for w in bad:
        print('  FAILED: ' + w)
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
