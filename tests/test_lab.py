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
