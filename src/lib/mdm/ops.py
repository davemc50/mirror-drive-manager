"""Every action, as a plan first. A plan holds the checks, the reasons it can't be done, warnings, the exact commands,
a time estimate and how strongly it must be confirmed. Nothing here changes anything until Plan.steps are run by a job."""
import glob, hashlib, json, os, re, time
from . import dsmreg, gpt, inventory as inv, media, netdrive
from .util import Fail, estimate, human, lab, learn, load, now, out, quote, rd, rdi, run, save, span, spath, write_sys

OPS = {}


class Plan:
    def __init__(self, op, params):
        self.op, self.params, self.title = op, params, OPS[op]['label'] if op in OPS else op
        self.blocked, self.warnings, self.steps, self.facts, self.locks = [], [], [], [], set()
        self.secs, self.basis, self.confirm, self.word, self.undo, self.cleanup = 5, '', 'none', '', '', []
        self.after = ''

    def block(self, why):
        if why and why not in self.blocked:
            self.blocked.append(why)

    def warn(self, w):
        self.warnings.append(w)

    def cmd(self, *argv, desc='', timeout=300, ok=(0,)):
        self.steps.append(dict(kind='cmd', argv=[str(a) for a in argv], show=quote(argv), desc=desc, timeout=timeout, ok=ok))

    def set(self, path, value, desc=''):
        self.steps.append(dict(kind='set', path=path, value=value, show='echo %s > %s' % (value, path), desc=desc))

    def do(self, fn, show, desc=''):
        self.steps.append(dict(kind='fn', fn=fn, show=show, desc=desc))

    def takes(self, kind, size, key=''):
        s, b = estimate(kind, size, key)
        self.secs += s
        self.basis = b

    def ask(self, level, word=''):
        order = ['none', 'yes', 'type']
        if order.index(level) >= order.index(self.confirm):
            self.confirm, self.word = level, word or self.word

    def public(self, fp):
        return dict(op=self.op, title=self.title, params=masked(self.params), blocked=self.blocked, warnings=self.warnings, facts=self.facts, undo=self.undo, after=self.after,
                    steps=[dict(show=s['show'], desc=s['desc']) for s in self.steps], seconds=round(self.secs), time=span(self.secs), basis=self.basis, confirm=self.confirm, word=self.word, fingerprint=fp)


def masked(q):
    """Passwords are never shown, stored with a job, or logged."""
    return {k: '******' if k == 'password' and v else v for k, v in q.items()}


def op(name, group, target, tip, label, params=(), danger=False):
    def deco(fn):
        OPS[name] = dict(name=name, group=group, target=target, tip=tip, label=label, params=list(params), danger=danger, fn=fn)
        return fn
    return deco


def fingerprint(e):
    """Changes whenever drives, partitions, array membership or LVM allocation change."""
    k = [[d['serial'], d['name'], d['busy'], [(p['dev'], p['start'], p['sectors'], p['md']) for p in d['parts']]] for d in e['disks']]
    k += [[a['name'], a['level'], a['disks'], a['degraded'], a['bytes'], a['bitmap'], a['action'] != 'idle', [(m['dev'], m['slot']) for m in a['members']]] for a in e['arrays']]
    k += [[p['pv_name'], p['vg_name'], p['pv_size'], p['pv_pe_alloc_count']] for p in e['lvm']['pvs']]
    return hashlib.sha256(json.dumps(k).encode()).hexdigest()[:20]


def make(name, params, e=None):
    if name not in OPS:
        raise Fail('Unknown action: ' + str(name))
    if e is None:
        inv.forget()                                    # a plan is never based on cached facts
        e = inv.everything()
    p = Plan(name, params)
    try:
        OPS[name]['fn'](e, params, p)
    except Fail as x:
        p.block(str(x))
    return p, fingerprint(e)


EXPERIMENTAL = 'Experimental: tested on virtual drives only so far, not yet on real SSDs. Reports are welcome.'


# ---------------------------------------------------------------- helpers
def disk(e, q, k='disk'):
    if not q.get(k):
        raise Fail('Choose a drive first')
    return inv.find(e['disks'], q[k], 'Drive')


def array(e, q, k='array'):
    if not q.get(k):
        raise Fail('Choose an array first')
    return inv.find(e['arrays'], q[k], 'Array')


def md(a):
    return '/sys/block/%s/md/' % a['name']


def idle(e, p, only=None):
    for a in e['arrays']:
        if a['action'] not in ('idle', 'frozen') and (only is None or a['name'] in only):
            p.block('%s is busy (%s). Wait until it has finished' % (a['name'], a['action']))


def complete(a, p):
    if a['degraded']:
        p.block('%s is missing a drive. Repair it first' % a['name'])
    if any('faulty' in m['state'] for m in a['members']):
        p.block('%s has a failed member' % a['name'])


def not_system(a, p):
    if a['role'] == 'system':
        p.block('%s holds DSM itself. DSM manages it, so this is not offered here' % a['name'])


def wait(name, kind, size, key=''):
    """Step that follows a running sync to its end."""
    def fn(job):
        t, y, seen = time.time(), '/sys/block/%s/md/' % name, 0
        time.sleep(1)
        while True:
            job.check()
            g = inv.progress(name)
            if g is None:
                time.sleep(1)
                if inv.progress(name) is None:
                    break
                continue
            seen = 1
            job.progress(g['pct'], 100, '%s: %s%s' % (name, g['action'], ', waiting for another array' if g['waiting'] else ', %s/s' % human(g['speed'])), left=g['left'])
            time.sleep(2)
        if kind == 'recovery' and rdi(y + 'degraded'):
            raise Fail('%s is still missing a drive after the rebuild. Look at the drive and the log' % name)
        if seen:
            learn(kind, size, time.time() - t, key)
    return fn


def add_wait(p, a, kind, desc, size=None):
    n = size or a['component']
    p.do(wait(a['name'], kind, n), 'watch cat /proc/mdstat', desc)
    p.takes(kind, n)


def bitmap_on(a):
    return ['mdadm', '--grow', '/dev/' + a['name'], '--bitmap=internal']


def bitmap_off(a):
    return ['mdadm', '--grow', '/dev/' + a['name'], '--bitmap=none']


def dsm_note(p):
    p.warn('DSM does not know about this step. Storage Manager may show the pool differently until the next restart.')


# ================================================================ drives: health
def smart_ok(d, p):
    if d.get('net'):
        p.block('The health of a network drive is known only to the machine that lends it')
        return
    if d['lab']:
        p.block('Virtual drives have no SMART')


@op('disk.smart_short', 'Health', 'disk', 'Asks the drive to test itself: electronics, heads and a small part of the surface. Safe while in use.', 'Quick self-test')
def _(e, q, p):
    d = disk(e, q)
    smart_ok(d, p)
    p.cmd('smartctl', *inv.sat(d), '-t', 'short', '/dev/' + d['name'], desc='Start the self-test inside the drive', ok=(0, 4))
    p.secs, p.basis = 120, 'the drive decides; usually 2 minutes'
    p.after = 'The result appears under SMART details when the drive has finished.'


@op('disk.smart_long', 'Health', 'disk', 'The drive reads its whole surface by itself. The best single test for a second-hand or suspect drive. Safe while in use, but slower when busy.', 'Full self-test')
def _(e, q, p):
    d = disk(e, q)
    smart_ok(d, p)
    p.cmd('smartctl', *inv.sat(d), '-t', 'long', '/dev/' + d['name'], desc='Start the full self-test inside the drive', ok=(0, 4))
    p.takes('smart_long', d['bytes'])


@op('disk.smart_abort', 'Health', 'disk', 'Stops a running self-test. Nothing is lost.', 'Stop self-test')
def _(e, q, p):
    d = disk(e, q)
    smart_ok(d, p)
    p.cmd('smartctl', *inv.sat(d), '-X', '/dev/' + d['name'], desc='Stop the test', ok=(0, 4))


# ================================================================ drives: pull, power, rescan
def take_out(e, d, p, quick):
    """Steps that remove a drive from every array it is in. Returns [(array, partition, rejoin quickly?)]."""
    r = []
    for a in e['arrays']:
        for m in [m for m in a['members'] if m['disk'] == d['name']]:
            if a['action'] != 'idle':
                p.block('%s is busy (%s). Wait until it has finished' % (a['name'], a['action']))
            if m['slot'] is not None and 'in_sync' in m['state'] and a['can_lose'] < 1:
                p.block('%s can not lose this drive: its data would be gone' % a['name'])
            r.append((a, m, a['role'] != 'system' and a['metadata'].startswith('1')))
    if quick:
        for a, m, fast in r:
            if fast and not a['bitmap']:
                p.cmd(*bitmap_on(a), desc='Keep a list of changes, so the drive can rejoin quickly')
    for a, m, fast in r:
        p.cmd('mdadm', '/dev/' + a['name'], '--fail', '/dev/' + m['dev'], '--remove', '/dev/' + m['dev'], desc='Take the drive out of ' + a['name'])
        if a['can_lose'] == 1 and a['role'] != 'system':
            p.warn('%s has no protection until the drive is back: a second failure would lose its data.' % a['name'])
    return r


def others_hold(d, p):
    left = [b for b in d['busy'] if not re.match(r'^md\d+$', b)]
    if left:
        p.block('The drive is also in use: ' + ', '.join(left))


def detach_step(d):
    def fn(job):
        write_sys('/sys/block/%s/device/delete' % d['name'], 1)
        for _ in range(20):
            if not os.path.exists('/sys/block/' + d['name']):
                return
            time.sleep(.5)
        raise Fail('The drive did not let go')
    return fn


def real(d, p):
    if d.get('net'):
        p.block('A network drive has no bay and no power switch. Use "Disconnect network drive"')
    elif d['lab']:
        p.block('Virtual drives have no port or power switch')
    elif not d['host']:
        p.block('This kind of drive can not be switched off separately')
    elif d['kind'] == 'NVMe':
        p.block('An M.2 drive can not be pulled while the NAS runs')


@op('disk.eject', 'Pull and power', 'disk', 'Takes the drive out of its arrays, parks it and disconnects it, so it can be pulled safely while the NAS runs.', 'Prepare for removal')
def _(e, q, p):
    d = disk(e, q)
    real(d, p)
    others_hold(d, p)
    r = take_out(e, d, p, True)
    p.do(detach_step(d), 'echo 1 > /sys/block/%s/device/delete' % d['name'], 'Flush, spin down and disconnect the drive')
    p.locks |= {'arrays', 'disk:' + d['serial']}
    p.secs = 15
    p.ask('type' if any(a['can_lose'] == 1 and a['role'] != 'system' for a, _, _ in r) else 'yes', 'REMOVE')
    p.undo = 'Use "Look for drives" to bring it back, then "Rejoin" on each array.'
    p.after = 'You can now pull the drive in %s (serial %s).' % (d['bay'], d['serial'])


@op('disk.release', 'Pull and power', 'disk', "Takes the drive out of every array, DSM's own included, but leaves it running in its bay. The first step before wiping or reusing a drive that is in the NAS.", 'Take out of all arrays')
def _(e, q, p):
    d = disk(e, q)
    others_hold(d, p)
    r = take_out(e, d, p, False)
    if not r:
        p.block('The drive is in no array')
    p.locks |= {'arrays', 'disk:' + d['serial']}
    p.secs = 5
    p.ask('type' if any(a['can_lose'] == 1 and a['role'] != 'system' for a, _, _ in r) else 'yes', 'REMOVE')
    if any(a['role'] == 'system' for a, _, _ in r):
        p.warn('DSM will report that its system partition is missing on this drive. It keeps a copy on every other drive.')
    p.undo = 'Use "Rejoin or add a drive" on each array.'


def power_file(d):
    return '/sys/class/scsi_host/%s/syno_power_ctrl' % d['host']


def host_disks(host):
    return [os.path.basename(os.path.dirname(p)) for p in glob.glob('/sys/block/*/device') if '/%s/' % host in os.path.realpath(p)]


def scan(host):
    write_sys('/sys/class/scsi_host/%s/scan' % host, '- - -')


@op('disk.repower', 'Pull and power', 'disk', 'The software version of pulling a drive and pushing it back: out of the arrays, disconnected, power off for 20 seconds, power on, back into the arrays. Often revives a drive that has stopped answering.', 'Restart drive (power cycle)')
def _(e, q, p):
    d = disk(e, q)
    real(d, p)
    others_hold(d, p)
    if d['host'] and not os.path.exists(power_file(d)):
        p.block('This NAS model has no power switch per bay')
    if d['host'] and rd('/sys/class/scsi_host/%s/syno_pm_control_support' % d['host']) == '0':
        p.block('The kernel says this port has no power control')
    if d['host'] and len(host_disks(d['host'])) > 1:
        p.block('Other drives share this connection and would lose power too')
    r = take_out(e, d, p, True)
    p.do(detach_step(d), 'echo 1 > /sys/block/%s/device/delete' % d['name'], 'Flush, spin down and disconnect the drive')

    def cycle(job):
        n0 = len(inv.disk_names())
        try:
            write_sys(power_file(d), 0)
            for i in range(20):
                time.sleep(1)
                job.progress(i + 1, 60, 'Power is off')
            if len(inv.disk_names()) < n0:
                job.warn('Another drive disappeared while the power was off. Check the drive list.')
        finally:
            write_sys(power_file(d), 1)
        for i in range(60):
            time.sleep(1)
            job.progress(20 + i * 40 // 60, 60, 'Waiting for the drive to spin up')
            if i >= 8 and not i % 5:
                scan(d['host'])
            new = [x for x in host_disks(d['host']) if rd('/sys/block/%s/device/syno_disk_serial' % x) == d['serial'] or rd('/run/synostorage/disks/%s/serial' % x) == d['serial']]
            if new and rdi('/sys/block/%s/size' % new[0]):
                time.sleep(3)
                job.vars['name'] = new[0]
                return
        raise Fail('The drive did not come back within a minute. Its arrays run without it. Try pulling and reseating it, or replace it')
    p.do(cycle, 'echo 0 > %s; sleep 20; echo 1 > %s; echo "- - -" > /sys/class/scsi_host/%s/scan' % (power_file(d), power_file(d), d['host']), 'Power off for 20 seconds, then on again')

    def rejoin(job):
        n = job.vars['name']
        for a, m, fast in r:
            dev = '/dev/' + gpt.pname(n, int(re.search(r'(\d+)$', m['dev']).group(1)))
            c = run(['mdadm', '/dev/' + a['name'], '--re-add' if fast else '--add', dev], change=True, check=False)
            if c[0] and fast:
                job.warn('%s would not take the drive back quickly, so it is rebuilt in full.' % a['name'])
                run(['mdadm', '/dev/' + a['name'], '--add', dev], change=True)
        time.sleep(1)
    if r:
        p.do(rejoin, '; '.join('mdadm /dev/%s %s /dev/%s' % (a['name'], '--re-add' if f else '--add', m['dev']) for a, m, f in r), 'Put the drive back into its arrays')
        for a, m, f in r:
            p.do(wait(a['name'], 'rejoin', 0), 'watch cat /proc/mdstat', 'Wait until %s is complete' % a['name'])
        for a, m, f in r:
            if f and not a['bitmap']:
                p.cmd(*bitmap_off(a), desc='Remove the temporary list of changes')
    p.locks |= {'arrays', 'disk:' + d['serial']}
    p.secs = 90 + sum(a['component'] / 120e6 for a, _, f in r if not f)
    p.basis = 'measured on a DS1525+ and a DS920+'
    p.ask('type' if any(a['can_lose'] == 1 and a['role'] != 'system' for a, _, _ in r) else 'yes', 'RESTART')
    p.after = "DSM may keep showing an old warning for the drive: that is a record, not today's state."


@op('disk.rescan', 'Pull and power', 'system', 'Asks every drive port to look for drives again. Finds a drive that was ejected in software or has dropped off. Harmless.', 'Look for drives')
def _(e, q, p):
    if lab():
        p.block('Not used in lab mode')

    def fn(job):
        before = set(inv.disk_names())
        for h in sorted(glob.glob('/sys/class/scsi_host/host*')):
            f = h + '/syno_power_ctrl'
            scan(os.path.basename(h))
        time.sleep(8)
        new = set(inv.disk_names()) - before
        job.result['found'] = ', '.join(sorted(new)) or 'no new drives'
    p.do(fn, 'for h in /sys/class/scsi_host/host*; do echo "- - -" > $h/scan; done', 'Scan all ports')
    p.secs = 10


# ================================================================ drives: wipe and copy
def wipeable(e, d, p):
    if lab() and not d['lab']:
        p.block('Lab mode only touches virtual drives')
    if d['busy']:
        p.block('%s (%s) is in use by %s. Take it out of there first' % (d['bay'], d['serial'], ', '.join(d['busy'])))
    if d['unsure']:
        p.block('The drive can not be told apart safely: ' + d['unsure'])
    p.locks.add('disk:' + d['serial'])
    p.facts.append('%s, %s, serial %s, %s' % (d['bay'], d['model'], d['serial'], human(d['bytes'])))
    if d['parts']:
        p.facts.append('Partitions that will be lost: ' + ', '.join('%s (%s)' % (x['dev'], human(x['sectors'] * 512)) for x in d['parts']))


def resume_at(op_name, d, q, p, wiping):
    """Where to go on from. Only accepted if the last job of this kind on this drive really got that far, or the marker would lie."""
    try:
        at = int(q.get('resume') or 0)
    except ValueError:
        raise Fail('The position to continue from is not a number')
    if not at:
        return 0
    js = [j for j in load('jobs.json', []) if (j.get('params') or {}).get('disk') == d['serial'] and (j['op'] == op_name or wiping and j['op'].startswith('disk.') and j['op'] in ('disk.zerofill', 'disk.trim', 'disk.secure_erase', 'disk.clone', 'disk.layout'))]
    j = js[-1] if js else None
    if not j or j['op'] != op_name or j['state'] in ('running', 'done') or not 0 < at <= (j.get('mark') or 0) or at >= d['bytes'] or at % media.BLOCK:
        p.block('There is no unfinished job on this drive that can be continued from there. Start from the beginning')
    if wiping and (d['parts'] or d['mark']):
        p.block('The drive has been used since the wipe stopped. Start from the beginning')
    return at


def word_for(d):
    return 'WIPE ' + d['serial'][-4:].upper()


VERIFY = dict(name='verify', label='Check afterwards', type='choice', default='sample', choices=[['sample', '200 random places (seconds)'], ['full', 'Read everything back (doubles the time)'], ['none', 'No check']],
              tip='A full read-back proves every byte is zero. The sample is enough for most uses.')


@op('disk.zerofill', 'Wipe', 'disk', 'Writes zeros over the whole drive, then puts a marker on it: date, byte count, and one partition called "zerofilled". For drives you sell, return or reuse.', 'Zero-fill (wipe)',
    [dict(name='random', label='Overwrite with random data first', type='bool', default=False, tip='An extra pass with one random 4 MB block, repeated over the drive. On modern drives one pass of zeros is already beyond recovery by software; choose this only if a policy asks for it.'), VERIFY], danger=True)
def _(e, q, p):
    d = disk(e, q)
    wipeable(e, d, p)
    start = resume_at('disk.zerofill', d, q, p, True)
    if start:
        p.facts.append('Continues at ' + human(start))
    rnd, ver = bool(q.get('random')), q.get('verify', 'sample')
    if start and ver == 'none':
        ver = 'sample'
    p.do(lambda job: media.zerofill(job, d['name'], d['bytes'], d['bytes'] // 512, rnd, ver, start, d['model']), 'dd if=/dev/zero of=/dev/%s bs=4M oflag=direct' % d['name'], 'Overwrite %s with zeros, check, and write the marker' % human(d['bytes']))
    p.takes('zerofill', (d['bytes'] - start) * (1 + rnd + (ver == 'full')), d['model'])
    if d['kind'] != 'HDD':
        p.warn('This is an SSD. TRIM or secure erase is faster, wears it less, and also reaches the spare cells that zeros can not.')
    p.ask('type', word_for(d))
    p.undo = 'None. The data is gone for good.'


@op('disk.trim', 'Wipe', 'disk', 'Tells an SSD that all its blocks are free. Takes seconds and causes no wear. Checked afterwards: the drive must read back as zeros.', 'TRIM the whole SSD', danger=True)
def _(e, q, p):
    d = disk(e, q)
    if not d['trim']:
        p.block('This drive does not support TRIM' + (' (hard disks do not)' if d['kind'] == 'HDD' else ''))
    wipeable(e, d, p)
    p.do(lambda job: media.trim(job, d['name'], d['bytes'], d['bytes'] // 512), 'blkdiscard /dev/' + d['name'], 'Discard every block, check, and write the marker')
    p.takes('trim', d['bytes'])
    p.warn(EXPERIMENTAL)
    p.ask('type', word_for(d))
    p.undo = 'None. The data is gone for good.'


@op('disk.secure_erase', 'Wipe', 'disk', "Uses the drive's own erase command (ATA Security, through hdparm). It also reaches areas the NAS can't see. The drive must not lose power while it runs.", 'Secure erase (built into the drive)', danger=True)
def _(e, q, p):
    d = disk(e, q)
    wipeable(e, d, p)
    if d.get('net'):
        p.block('The erase command does not travel over the network. Use zero-fill')
        return
    if d['lab'] or d['kind'] == 'NVMe':
        p.block('Virtual drives have no secure erase' if d['lab'] else 'NVMe drives use a different command (nvme format). Use TRIM here')
        return
    sup, frozen, enh, mins, locked = media.erase_info(d['name'])
    if not sup:
        p.block('The drive does not support ATA secure erase')
    if frozen:
        p.block('The drive security is frozen by the NAS firmware. Restart the drive (power cycle) and try again')
    if locked:
        p.block('The drive already has a password set. Clear it first with hdparm --security-disable')
    enh = enh and d['kind'] == 'SSD'
    p.do(lambda job: media.secure_erase(job, d['name'], d['bytes'], d['bytes'] // 512, enh, mins), 'hdparm --user-master u --security-set-pass mdm /dev/%s; hdparm --user-master u --security-erase%s mdm /dev/%s' % (d['name'], '-enhanced' if enh else '', d['name']), 'The drive erases itself')
    p.secs, p.basis = (mins * 60 or d['bytes'] / 140e6), 'as stated by the drive' if mins else 'typical speed'
    p.warn(EXPERIMENTAL)
    p.warn('It can not be stopped once started. If power fails, the drive stays locked with the password "mdm" until the erase is run again.')
    p.ask('type', word_for(d))
    p.undo = 'None. The data is gone for good.'


def folders(e):
    return [[v['mount'], '%s (%s free)' % (v['mount'], human(v['free']))] for v in e['volumes'] if v['mount'] and not v['ro']]


@op('disk.clone', 'Copy', 'disk', 'Copies every byte of a drive, used or not, to another drive or to an image file. Unreadable spots are retried, then skipped and listed. For insurance copies, failing drives and forensics.', 'Bit-for-bit copy',
    [dict(name='to', label='Copy to', type='choice', source='clone_targets', tip='A drive of at least the same size that is not in use, or an image file in a folder on a volume.'),
     dict(name='retries', label='Tries per unreadable spot', type='choice', default='3', choices=[['0', 'None (fastest, for failing drives)'], ['3', '3'], ['10', '10 (slow)']], tip='A weak sector often reads on a later try. Each try can take seconds.'),
     dict(name='verify', label='Read the copy back and compare', type='bool', default=True, tip='Doubles the time. Proves the copy equals what was read.')], danger=True)
def _(e, q, p):
    s = disk(e, q)
    p.locks.add('disk:' + s['serial'])
    to, live = q.get('to', ''), bool(s['busy'])
    p.facts.append('From: %s, serial %s, %s' % (s['bay'], s['serial'], human(s['bytes'])))
    start, verify, tries = resume_at('disk.clone', s, q, p, False), q.get('verify', True) in (True, 'true'), min(100, max(0, int(q.get('retries', 3))))
    if start:
        p.facts.append('Continues at ' + human(start))
    if to.startswith('/'):
        f = os.path.realpath(to)
        v = next((v for v in e['volumes'] if v['mount'] and (f == v['mount'] or f.startswith(v['mount'] + '/'))), None)
        if not v or not os.path.isdir(f):
            raise Fail('The folder %s does not exist on a volume' % to)
        if v['free'] < s['bytes'] * 1.02:
            p.block('Not enough room: %s needed, %s free on %s' % (human(s['bytes']), human(v['free']), v['mount']))
        name = q.get('file') or '%s-%s.img' % (re.sub(r'\W+', '-', s['model'] + '-' + s['serial']), time.strftime('%Y%m%d-%H%M'))
        if not re.match(r'^[\w.-]+$', name):
            raise Fail('The file name may only have letters, digits, dots and dashes')
        t, tofile = os.path.join(f, name), True
        if os.path.lexists(t) and not start:
            p.block('%s exists already' % t)
        q['file'] = name
        p.ask('yes')
    else:
        d = disk(e, dict(disk=to))
        if d['serial'] == s['serial']:
            p.block('Source and target are the same drive')
        if d['bytes'] < s['bytes']:
            p.block('The target is smaller than the source (%s against %s)' % (human(d['bytes']), human(s['bytes'])))
        wipeable(e, d, p)
        if d['bytes'] > s['bytes']:
            p.warn('The target is larger. The extra space stays unused, and a GPT backup table will not be at its end: parted offers to fix that.')
        p.warn('The copy carries the same array and disk identities as the original. Eject one of the two before a restart, or the NAS may mix them up.')
        t, tofile = '/dev/' + d['name'], False
        p.ask('type', 'OVERWRITE ' + d['serial'][-4:].upper())
    if live:
        p.warn('The source is in use (%s). The copy will be like pulling the plug: usually recoverable, not guaranteed. For a clean copy, eject it from the array first.' % ', '.join(s['busy']))
    p.do(lambda job: media.clone(job, s['name'], s['bytes'], t, tofile, tries, verify, start, live, s['model']), 'ddrescue -d -r%d /dev/%s %s' % (tries, s['name'], t), 'Copy %s%s' % (human(s['bytes']), ', then read back and compare' if verify else ''))
    p.takes('clone', (s['bytes'] - start) * (2 if verify else 1), s['model'])


@op('disk.speed', 'Speed', 'disk', 'Read-only. Speed at five places from the start to the end of the drive, and small random reads. Finds the one slow drive that holds an array back.', 'Speed test')
def _(e, q, p):
    d = disk(e, q)

    def fn(job):
        r = media.disk_speed(job, d['name'], d['bytes'])
        r.update(kind='drive', serial=d['serial'], model=d['model'], bay=d['bay'], t=now())
        job.result.update(r)
        from .util import append
        append('speed.jsonl', r)
    p.do(fn, 'fio --name=seq --filename=/dev/%s --readonly --rw=read --bs=4M --direct=1' % d['name'], 'Read at five places, then random reads')
    p.secs = 22
    if d['busy']:
        p.warn('The drive is in use, so other work will lower the result a little.')


@op('disk.tune', 'Speed', 'disk', 'Command queueing (NCQ) lets the drive reorder requests. Some older drives get slower with it, above all in RAID 6.', 'Command queue',
    [dict(name='depth', label='Queue depth', type='choice', default='31', choices=[['1', '1 (NCQ off)'], ['8', '8'], ['16', '16'], ['31', '31 (normal)']], tip='1 switches NCQ off. Test A against B before you keep a change.')])
def _(e, q, p):
    d = disk(e, q)
    f = '/sys/block/%s/device/queue_depth' % d['name']
    if not os.path.exists(f) or d['lab']:
        p.block('This drive has no adjustable queue')
    p.set(f, int(q.get('depth', 31)), 'Set the queue depth (now %d)' % d['queue_depth'])
    p.undo = 'Set it back to %d. A restart also resets it.' % d['queue_depth']


# ================================================================ arrays: care
@op('array.check', 'Care', 'array', 'Reads every stripe and checks that the copies or parity agree. Reports differences, changes nothing. Do this a few times a year.', 'Check (scrub)')
def _(e, q, p):
    a = array(e, q)
    idle(e, p, [a['name']])
    if a['level'] in ('raid0', 'linear'):
        p.block('%s has no second copy to compare with' % a['level_text'])
    complete(a, p)
    p.set(md(a) + 'sync_action', 'check', 'Start the check')
    add_wait(p, a, 'check', 'Follow the check')

    def end(job):
        n = rdi(md(a) + 'mismatch_cnt')
        job.result['mismatches'] = n
        if n:
            job.warn('%d sectors differ. On a mirror that can be harmless swap or cache data; on RAID 5/6 run a repair.' % n)
    p.do(end, 'cat %smismatch_cnt' % md(a), 'Read the result')


@op('array.repair', 'Care', 'array', 'Like a check, but rewrites parity (or the second copy) wherever it differs. md trusts the data blocks, so make sure all drives are healthy first.', 'Repair parity')
def _(e, q, p):
    a = array(e, q)
    idle(e, p, [a['name']])
    complete(a, p)
    if a['level'] in ('raid0', 'linear'):
        p.block('%s has nothing to repair from' % a['level_text'])
    p.set(md(a) + 'sync_action', 'repair', 'Start the repair')
    add_wait(p, a, 'check', 'Follow the repair')
    p.ask('yes')


@op('array.stop_sync', 'Care', 'array', 'Stops a check or repair that is running. A rebuild is never stopped here, because the array needs it.', 'Stop check')
def _(e, q, p):
    a = array(e, q)
    if a['action'] not in ('check', 'repair'):
        p.block('No check is running' if a['action'] == 'idle' else 'This is a %s: the array needs it to be safe' % a['action'])
    p.set(md(a) + 'sync_action', 'idle', 'Stop')


@op('array.bitmap_on', 'Care', 'array', 'A bitmap is a small list of recently changed areas. With it, a drive that drops out and comes back catches up in minutes instead of a full rebuild. Costs a little write speed.', 'Turn on change list (bitmap)')
def _(e, q, p):
    a = array(e, q)
    not_system(a, p)
    idle(e, p, [a['name']])
    if a['bitmap']:
        p.block('It is on already')
    if a['level'] in ('raid0', 'linear'):
        p.block('Only useful with redundancy')
    if a['metadata'] == '0.90':
        p.block('This array uses the old 0.90 format; there is no safe room for the list')
    p.cmd(*bitmap_on(a), desc='Write the list into free space next to the array label')
    p.undo = 'Turn it off again at any time.'
    p.after = 'DSM does not set this itself. After a DSM update, a repair or an expansion, check that it is still on.'


@op('array.bitmap_off', 'Care', 'array', 'Removes the change list. Writes get slightly faster; a returning drive then needs a full rebuild.', 'Turn off change list')
def _(e, q, p):
    a = array(e, q)
    idle(e, p, [a['name']])
    if not a['bitmap']:
        p.block('It is off already')
    p.cmd(*bitmap_off(a), desc='Remove the list')


@op('array.tune', 'Speed', 'array', 'Memory for assembling full stripes (RAID 5/6), and how far ahead to read. More memory helps large writes and rebuilds, up to a point.', 'Tune array',
    [dict(name='stripe', label='Stripe cache (pages)', type='choice', default='', choices=[['', 'Leave as is'], ['256', '256'], ['1024', '1024'], ['4096', '4096 (DSM default)'], ['8192', '8192'], ['16384', '16384']], tip='RAM used = value x 4 KB x number of drives. 16384 on five drives is about 335 MB.'),
     dict(name='ahead', label='Read-ahead (KB)', type='choice', default='', choices=[['', 'Leave as is'], ['128', '128'], ['512', '512'], ['2048', '2048'], ['8192', '8192']], tip='Helps large files, can hurt many small ones.')])
def _(e, q, p):
    a = array(e, q)
    if q.get('stripe'):
        n = int(q['stripe'])
        if a['level'] not in ('raid5', 'raid6', 'raid4', 'raidF1'):
            p.block('Only RAID 5 and 6 have a stripe cache')
        ram = n * 4096 * a['disks']
        if ram > e['system']['mem_free'] * .5:
            p.block('That needs %s of RAM; only %s is free' % (human(ram), human(e['system']['mem_free'])))
        p.facts.append('Uses %s of RAM' % human(ram))
        p.set(md(a) + 'stripe_cache_size', n, 'Stripe cache (now %d)' % a['stripe_cache'])
    if q.get('ahead'):
        p.set('/sys/block/%s/queue/read_ahead_kb' % a['name'], int(q['ahead']), 'Read-ahead (now %d KB)' % a['read_ahead'])
    if not p.steps:
        p.block('Choose at least one setting')
    p.undo = 'Now: stripe cache %d, read-ahead %d KB. A restart also resets them.' % (a['stripe_cache'], a['read_ahead'])


@op('system.sync_speed', 'Speed', 'system', 'How fast rebuilds and checks may go. md steps back when people use the NAS, but never below the minimum.', 'Rebuild speed',
    [dict(name='mode', label='Priority', type='choice', default='normal', choices=[['gentle', 'Gentle: people first'], ['normal', 'Normal (DSM default)'], ['fast', 'Fast: rebuild first']], tip='Minimum per drive: 10, 10 or 100 MB/s. Maximum: 80, 600 or 2000 MB/s.')])
def _(e, q, p):
    lo, hi = dict(gentle=(1000, 80000), normal=(10000, 600000), fast=(100000, 2000000))[q.get('mode', 'normal')]
    p.set('/proc/sys/dev/raid/speed_limit_min', lo, 'Minimum KB/s per drive (now %d)' % e['system']['sync_min'])
    p.set('/proc/sys/dev/raid/speed_limit_max', hi, 'Maximum KB/s per drive (now %d)' % e['system']['sync_max'])


# ================================================================ arrays: members
def member_choices(e, a, want=None):
    return [[m['dev'], '%s, %s (%s)' % (next((d['bay'] for d in e['disks'] if d['name'] == m['disk']), m['disk']), m['dev'], m['state'] or 'spare')] for m in a['members']]


@op('array.remove', 'Members', 'array', 'Takes one drive (partition) out of this array only. The array keeps running on its redundancy.', 'Take a drive out', [dict(name='member', label='Drive', type='choice', source='members')])
def _(e, q, p):
    a = array(e, q)
    idle(e, p, [a['name']])
    not_system(a, p)
    m = next((m for m in a['members'] if m['dev'] == q.get('member')), None)
    if not m:
        raise Fail('Choose a drive')
    active = m['slot'] is not None and 'in_sync' in m['state']
    if active and a['can_lose'] < 1:
        p.block('%s can not lose a drive now: its data would be gone' % a['name'])
    p.cmd('mdadm', '/dev/' + a['name'], '--fail', '/dev/' + m['dev'], '--remove', '/dev/' + m['dev'], desc='Take it out')
    p.locks.add('arrays')
    if active and a['can_lose'] == 1:
        p.warn('The array has no protection afterwards.')
        p.ask('type', 'REMOVE')
    p.ask('yes')
    p.undo = 'Rejoin it: quick with a change list, otherwise a full rebuild.' + ('' if a['bitmap'] else ' The list is off on this array.')


def free_parts(e, need, also_blank=False):
    r = []
    for d in e['disks']:
        for x in d['parts']:
            if not x['use'] and not x['md'] and x['sectors'] * 512 >= need:
                r.append([x['dev'], '%s, %s (%s)' % (d['bay'], x['dev'], human(x['sectors'] * 512))])
    return r


def net_member(e, a, part, p, brief=True):
    """Rules for a network drive in an array. Losing the network must never cost data. Returns True for a network drive."""
    d = next((x for x in e['disks'] if x['name'] == inv.owner(part)), {})
    if not d.get('net'):
        return False
    if a['role'] != 'data':
        p.block('%s must not depend on the network: %s' % (a['name'], 'DSM itself runs from it' if a['role'] == 'system' else 'a cache has to be faster than the drives'))
    if not brief:
        p.block('This would make a network drive a permanent part of the array. They are only offered as temporary help, where the array can go on without them')
    can = {'raid1': a['disks'] - 1, 'raid5': 1, 'raid6': 2}.get(a['level'], 0)
    if sum(1 for m in a['members'] if m['disk'].startswith('iscsi')) + 1 > can:
        p.block('If the network dropped, %s would lose more drives than it can stand' % a['name'])
    if not d['net']['online']:
        p.block('The network connection to this drive is lost')
    p.warn(netdrive.STALL + ' When it is back, the drive rejoins by itself and only changes are copied.')
    p.warn('Writing is now as slow as the network. Use this to bridge the time until a real drive arrives.')
    return True


def net_slow(p, size):
    s = size / 100e6
    if s > p.secs:
        p.secs, p.basis = s, 'a 1 Gbit/s network'


def examine(dev):
    t = out('mdadm', '--examine', '/dev/' + dev)
    g = lambda k: (re.search(k + r' : (.+)', t) or [0, ''])[1].strip()
    return dict(uuid=g('Array UUID') or g(' UUID'), role=g('Device Role'), events=g('Events'), text=t)


def uuid_of(a):
    m = re.search(r'UUID : (\S+)', out('mdadm', '--detail', '/dev/' + a['name']))
    return m.group(1) if m else ''


@op('array.join', 'Members', 'array', 'Puts a drive back into the array, or adds a new one. If the drive was in this array before and there is a change list, only the changes are copied.', 'Rejoin or add a drive', [dict(name='part', label='Partition', type='choice', source='free_parts', tip='Only partitions that are large enough and not in use are listed. To use a blank drive, copy the partition layout to it first.')])
def _(e, q, p):
    a = array(e, q)
    idle(e, p, [a['name']])
    part = q.get('part', '')
    if part not in [x[0] for x in free_parts(e, a['component'])]:
        raise Fail('Choose a free partition of at least %s. A blank drive needs a partition layout first' % human(a['component']))
    ex, known = examine(part), uuid_of(a)
    net = net_member(e, a, part, p)
    if net and not a['bitmap']:
        p.cmd(*bitmap_on(a), desc='Keep a list of changes, so a short network outage costs minutes, not hours')
        a = dict(a, bitmap=True)
    again = bool(ex['uuid']) and ex['uuid'] == known
    if ex['uuid'] and not again:
        p.warn('The partition was part of another array (%s). That data will be overwritten.' % ex['uuid'])
        p.ask('type', 'OVERWRITE')
    if again and a['bitmap']:
        def fn(job):
            if run(['mdadm', '/dev/' + a['name'], '--re-add', '/dev/' + part], change=True, check=False)[0]:
                job.warn('A quick rejoin was not possible, so the drive is rebuilt in full.')
                run(['mdadm', '/dev/' + a['name'], '--add', '/dev/' + part], change=True)
        p.do(fn, 'mdadm /dev/%s --re-add /dev/%s' % (a['name'], part), 'Rejoin with only the changes')
        p.do(wait(a['name'], 'rejoin', 0), 'watch cat /proc/mdstat', 'Wait until the array is complete')
        p.secs = 60
    else:
        p.cmd('mdadm', '/dev/' + a['name'], '--add', *(['--write-mostly'] if net and a['level'] == 'raid1' else []) + ['/dev/' + part], desc='Add the drive' + ('' if a['degraded'] else ' as a spare') + (', and read from it only if there is no other way' if net and a['level'] == 'raid1' else ''))
        if a['degraded']:
            add_wait(p, a, 'recovery', 'Rebuild onto the drive')
            if net:
                net_slow(p, a['component'])
    p.locks |= {'arrays'}
    p.ask('yes')


@op('array.replace', 'Members', 'array', 'Copies a member onto a new drive while the old one stays in the array. Protection never drops, unlike pulling the old drive first.', 'Replace a drive (stays protected)',
    [dict(name='member', label='Old drive', type='choice', source='members'), dict(name='part', label='New partition', type='choice', source='free_parts')])
def _(e, q, p):
    a = array(e, q)
    idle(e, p, [a['name']])
    not_system(a, p)
    complete(a, p)
    if a['metadata'] == '0.90' or a['level'] in ('raid0', 'linear'):
        p.block('md can not do a protected replace on this array type')
    m, part = q.get('member'), q.get('part')
    if m not in [x['dev'] for x in a['members']]:
        raise Fail('Choose the old drive')
    if part not in [x[0] for x in free_parts(e, a['component'])]:
        raise Fail('Choose a free partition of at least %s on the new drive' % human(a['component']))
    if inv.owner(part) == inv.owner(m):
        p.block('Old and new are on the same drive')
    if any(x['disk'] == inv.owner(part) for x in a['members']):
        p.block('The new drive is already in this array; two members on one drive would defeat the protection')
    net = net_member(e, a, part, p)
    if net and not a['bitmap']:
        p.cmd(*bitmap_on(a), desc='Keep a list of changes, so a short network outage costs minutes, not hours')
    p.cmd('mdadm', '/dev/' + a['name'], '--add', *(['--write-mostly'] if net and a['level'] == 'raid1' else []) + ['/dev/' + part], desc='Add the new drive as a spare')
    p.cmd('mdadm', '/dev/' + a['name'], '--replace', '/dev/' + m, '--with', '/dev/' + part, desc='Copy the old member onto it')
    add_wait(p, a, 'recovery', 'Wait for the copy')
    if net:
        net_slow(p, a['component'])
    p.cmd('mdadm', '/dev/' + a['name'], '--remove', '/dev/' + m, desc='Take the old drive out')
    p.locks.add('arrays')
    p.ask('yes')


# ================================================================ arrays: shape
def reshape_ready(e, a, p):
    not_system(a, p)
    idle(e, p)
    complete(a, p)
    if a['metadata'] == '0.90':
        p.block('The old 0.90 format can not be reshaped')
    if a['role'] == 'cache':
        p.block('This is the SSD cache. Manage it in Storage Manager')
    if a['bitmap']:
        p.cmd(*bitmap_off(a), desc='The change list must be off while the shape changes')


def new_parts(e, a, q, p, n=1):
    part = q.get('part')
    if part not in [x[0] for x in free_parts(e, a['component'])]:
        raise Fail('Choose a free partition of at least %s' % human(a['component']))
    if any(x['disk'] == inv.owner(part) for x in a['members']):
        p.block('That drive is already in this array')
    ex = examine(part)
    if ex['uuid']:
        p.warn('The partition carries an old array label, which will be removed.')
        p.cmd('mdadm', '--zero-superblock', '/dev/' + part, desc='Remove the old label')
    return part


@op('array.mirror', 'Shape', 'array', 'Adds another full copy to a mirror. With three copies any two drives can fail, and reads get faster.', 'Add a mirror copy', [dict(name='part', label='New partition', type='choice', source='free_parts')])
def _(e, q, p):
    a = array(e, q)
    if a['level'] != 'raid1':
        raise Fail('Only for mirrors (RAID 1); this is %s' % a['level_text'])
    reshape_ready(e, a, p)
    part = new_parts(e, a, q, p)
    net = net_member(e, a, part, p)
    p.cmd('mdadm', '/dev/' + a['name'], '--add', *(['--write-mostly'] if net else []) + ['/dev/' + part], desc='Add the drive')
    p.cmd('mdadm', '--grow', '/dev/' + a['name'], '--raid-devices=%d' % (a['disks'] + 1), desc='Use it as copy number %d' % (a['disks'] + 1))
    add_wait(p, a, 'recovery', 'Copy the data')
    if net:
        net_slow(p, a['component'])
    if a['bitmap'] or net:
        p.cmd(*bitmap_on(a), desc='Turn the change list back on')
    p.locks.add('arrays')
    p.ask('yes')
    dsm_note(p)


@op('array.to_raid6', 'Shape', 'array', 'Turns RAID 5 (one drive may fail) into RAID 6 (any two may fail). The existing data and parity stay where they are; only the second parity is written to the new drive. Many times faster than the usual conversion.', 'RAID 5 to RAID 6, the fast way',
    [dict(name='part', label='New partition', type='choice', source='free_parts')])
def _(e, q, p):
    a = array(e, q)
    if a['level'] != 'raid5':
        raise Fail('Only for RAID 5; this is %s' % a['level_text'])
    if a['layout'] != '2':
        p.block('The array uses an unusual layout (%s), so the fast way does not work' % a['layout'])
    reshape_ready(e, a, p)
    part = new_parts(e, a, q, p)
    net = net_member(e, dict(a, level='raid6'), part, p)
    p.cmd('mdadm', '/dev/' + a['name'], '--add', '/dev/' + part, desc='Add the new drive')
    p.cmd('mdadm', '--grow', '/dev/' + a['name'], '--level=6', '--raid-devices=%d' % (a['disks'] + 1), '--layout=preserve', desc='Switch to RAID 6, keeping data and first parity in place')
    add_wait(p, a, 'recovery', 'Build the second parity')
    if net:
        net_slow(p, a['component'])
    if a['bitmap'] or net:
        p.cmd(*bitmap_on(a), desc='Turn the change list back on')
    p.locks.add('arrays')
    p.ask('type', 'CONVERT')
    p.facts.append('Capacity stays %s. The new drive is used for safety, not space.' % human(a['bytes']))
    p.facts.append('All second parity sits on the new drive, so it is written on every change. Speed is close to normal RAID 6.')
    p.undo = 'There is no quick way back once it has started. The data stays online throughout.'
    dsm_note(p)


@op('array.to_raid5', 'Shape', 'array', 'Turns a mirror of two drives into RAID 5 with three: twice the space, and one drive may still fail.', 'Mirror to RAID 5', [dict(name='part', label='New partition', type='choice', source='free_parts')])
def _(e, q, p):
    a = array(e, q)
    if a['level'] != 'raid1' or a['disks'] != 2:
        raise Fail('Only for a mirror of exactly two drives')
    reshape_ready(e, a, p)
    part = new_parts(e, a, q, p)
    net_member(e, a, part, p, False)
    p.cmd('mdadm', '--grow', '/dev/' + a['name'], '--level=5', desc='A two-drive RAID 5 is the same as a mirror, so this is instant')
    p.cmd('mdadm', '/dev/' + a['name'], '--add', '/dev/' + part, desc='Add the third drive')
    p.cmd('mdadm', '--grow', '/dev/' + a['name'], '--raid-devices=3', desc='Spread the data over three drives')
    add_wait(p, a, 'reshape', 'Wait for the spread', a['component'])
    if a['vg']:
        p.cmd('pvresize', '/dev/' + a['name'], desc='Tell LVM about the new space')
    p.locks.add('arrays')
    p.ask('type', 'CONVERT')
    p.warn('Do not switch the NAS off while the data is being spread. md can continue after a power cut, but have a backup.')
    dsm_note(p)


@op('array.widen', 'Shape', 'array', 'Adds a drive to RAID 5 or 6 for more space. Every stripe is rewritten, so it takes long.', 'Add a drive for space', [dict(name='part', label='New partition', type='choice', source='free_parts')])
def _(e, q, p):
    a = array(e, q)
    if a['level'] not in ('raid5', 'raid6'):
        raise Fail('Only for RAID 5 and 6; for a mirror use "Add a mirror copy"')
    if a['level'] == 'raid6' and a['layout'] not in ('2', '8'):
        p.block('This RAID 6 was made the fast way (layout %s), with all second parity on one drive. md can not widen it without a full rewrite; DSM does that with Add Drive in Storage Manager' % a['layout'])
    reshape_ready(e, a, p)
    part = new_parts(e, a, q, p)
    net_member(e, a, part, p, False)
    p.cmd('mdadm', '/dev/' + a['name'], '--add', '/dev/' + part, desc='Add the drive')
    p.cmd('mdadm', '--grow', '/dev/' + a['name'], '--raid-devices=%d' % (a['disks'] + 1), desc='Spread the data over %d drives' % (a['disks'] + 1))
    add_wait(p, a, 'reshape', 'Wait for the spread')
    if a['vg']:
        p.cmd('pvresize', '/dev/' + a['name'], desc='Tell LVM about the new space')
    p.locks.add('arrays')
    p.ask('type', 'WIDEN')
    p.warn('Every block is moved. Have a current backup and a stable power supply.')
    dsm_note(p)


@op('array.create', 'Shape', 'system', 'Makes a new array from drives that are not in use, with one partition each. DSM will not list it as a storage pool; it is for scratch space, tests and drive checks.', 'New array',
    [dict(name='level', label='Type', type='choice', default='1', choices=[['1', 'RAID 1: mirror'], ['0', 'RAID 0: fast, no protection'], ['5', 'RAID 5: one may fail'], ['6', 'RAID 6: two may fail'], ['10', 'RAID 10: mirrored stripes']]),
     dict(name='drives', label='Drives', type='multi', source='idle_disks', tip='Only drives that are not in use.')], danger=True)
def _(e, q, p):
    lvl, ds = str(q.get('level', '1')), [disk(e, dict(disk=x)) for x in (q.get('drives') or [])]
    need = dict([('0', 2), ('1', 2), ('5', 3), ('6', 4), ('10', 4)])[lvl]
    if len(set(d['serial'] for d in ds)) < need:
        raise Fail('RAID %s needs at least %d drives' % (lvl, need))
    n = next(i for i in range(20, 120) if not os.path.exists('/sys/block/md%d' % i))
    size = min(d['bytes'] for d in ds) // (1 << 20) - 2
    if any(d.get('net') for d in ds):
        p.block('A new array on a network drive would stop whenever the network does. Use the network drive as a folder instead')
    for d in ds:
        wipeable(e, d, p)
        p.cmd('parted', '-s', '/dev/' + d['name'], 'mklabel', 'gpt', 'mkpart', 'mdm', '1MiB', '%dMiB' % size, desc='One partition on ' + d['bay'])
    p.do(lambda job: time.sleep(2), 'sleep 2', 'Let the partitions appear')

    def fn(job):
        parts = ['/dev/' + gpt.pname(d['name'], 1) for d in ds]
        for x in parts:
            run(['mdadm', '--zero-superblock', x], change=True, check=False)
        run(['mdadm', '--create', '/dev/md%d' % n, '--run', '--metadata=1.2', '--level=' + lvl, '--raid-devices=%d' % len(ds)] + (['--chunk=64'] if lvl != '1' else []) + parts, change=True, stdin='y\n')
    p.do(fn, 'mdadm --create /dev/md%d --level=%s --raid-devices=%d %s' % (n, lvl, len(ds), ' '.join('/dev/' + gpt.pname(d['name'], 1) for d in ds)), 'Create the array')
    if lvl != '0':
        p.facts.append('The array can be used at once; the first sync runs in the background.')
    p.locks.add('arrays')
    p.ask('type', 'CREATE')


@op('disk.layout', 'Members', 'disk', 'Copies the partition layout of a drive that is already in the pool to this blank drive, so its partitions can join the same arrays.', 'Copy partition layout from…', [dict(name='like', label='Same layout as', type='choice', source='used_disks')])
def _(e, q, p):
    d, t = disk(e, q), disk(e, q, 'like')
    wipeable(e, d, p)
    if d['parts'] and not d['mark']:
        p.block('The drive has partitions. Wipe it first, so nothing is lost by mistake')
    last = max([x['end'] for x in t['parts']] or [0])
    if not last:
        p.block('The example drive has no partitions')
    if d['bytes'] // 512 - 34 < last:
        p.block('This drive is too small for that layout: %s needed' % human((last + 34) * 512))
    want = [x for x in t['parts'] if 'container' not in x['use']]

    def fn(job):
        secs, big = d['bytes'] // 512, t['table'] != 'MBR'
        fd = media.exclusive('/dev/' + d['name'])
        media.drop_partitions(fd, d['name'])
        os.close(fd)
        if big:
            n = max(x['n'] for x in want)
            by = {x['n']: x for x in want}
            m, h, f = gpt.build(secs, [(by[i]['start'], by[i]['end'], gpt.LINUX_RAID, by[i]['name']) if i in by else None for i in range(1, n + 1)])
            fd = os.open('/dev/' + d['name'], os.O_RDWR)
            try:
                os.pwrite(fd, f, (secs - 33) * 512)
                os.pwrite(fd, bytes(m) + h, 0)
                os.fsync(fd)
            finally:
                os.close(fd)
            media.reread('/dev/' + d['name'])
        else:
            run(['sfdisk', '-M1', '/dev/' + d['name']], change=True)
            ext = False
            for x in want:
                if x['n'] >= 5 and not ext:
                    c = next(y for y in t['parts'] if 'container' in y['use'])
                    run(['sfdisk', '-N%d' % c['n'], '-E', '-uS', '-q', '-f', '-j%d' % c['start'], '-z-1', '-tf', '-F', '/dev/' + d['name']], change=True)
                    ext = True
                run(['sfdisk', '-N%d' % x['n'], '-uS', '-q', '-f', '-o%d' % x['start'], '-z%d' % x['sectors'], '-tfd', '-F', '/dev/' + d['name']], change=True)
        time.sleep(2)
        for x in want:
            if gpt.ksize(d['name'], x['n']) != (x['start'], x['sectors']):
                raise Fail('Partition %d did not come out the same as on the example drive' % x['n'])
    p.do(fn, 'sfdisk -d /dev/%s | sfdisk /dev/%s   # same start and size for every partition' % (t['name'], d['name']), 'Create %d partitions and compare them with the example' % len(want))
    p.ask('yes')


@op('array.clear_label', 'Members', 'disk', 'Removes the md label from partitions of a drive that is no longer in any array, so the NAS stops recognising it.', 'Forget old arrays', danger=True)
def _(e, q, p):
    d = disk(e, q)
    if d['busy']:
        p.block('The drive is in use by ' + ', '.join(d['busy']))
    ps = [x['dev'] for x in d['parts'] if 'container' not in x['use'] and examine(x['dev'])['uuid']]
    if not ps:
        p.block('There are no array labels on this drive')
    for x in ps:
        p.cmd('mdadm', '--zero-superblock', '/dev/' + x, desc='Clear the label on ' + x)
    p.ask('type', 'FORGET')
    p.undo = 'None: the data can then no longer be put together by the normal tools.'
    p.locks.add('disk:' + d['serial'])


# ================================================================ pools and volumes
def vol(e, q):
    v = next((v for v in e['volumes'] if v['vg'] + '/' + v['name'] == q.get('volume') and not v['reserved']), None)
    if not v:
        raise Fail('Choose a volume')
    return v


def vg_of(e, name):
    return next(v for v in e['lvm']['vgs'] if v['vg_name'] == name)


@op('volume.expand', 'Volumes', 'volume', 'Uses all free space in the pool: LVM first learns about space the arrays have gained, then the volume and its file system grow. Online, takes seconds.', 'Expand to fill the pool')
def _(e, q, p):
    v = vol(e, q)
    idle(e, p)
    g = vg_of(e, v['vg'])
    gain = int(g['vg_free'])
    for x in e['lvm']['pvs']:
        if x['vg_name'] == v['vg']:
            d = int(x['dev_size']) - int(x['pv_size'])
            if d > 64 << 20:
                gain += d
                p.cmd('pvresize', x['pv_name'], desc='LVM learns about %s more on %s' % (human(d), x['pv_name']))
    ext = int(g['vg_extent_size'])
    if gain < 1 << 30 and not lab() or gain < 64 << 20:
        p.block('There is no free space in the pool (%s)' % human(gain))
    if v['ro']:
        p.block('The volume is read-only. Fix that first')
    if v['fs'] not in ('btrfs', 'ext4'):
        p.block('The volume must be mounted')
    p.facts.append('%s now, about %s more' % (human(v['bytes']), human(gain)))
    if not lab() and re.match(r'^/volume\d+$', v['mount']):
        def fn(job):
            free = int(out('vgs', '--noheadings', '--nosuffix', '--units', 'b', '-o', 'vg_free', v['vg']).strip() or 0)
            n = v['bytes'] + free // ext * ext
            o = run(['synowebapi', '--exec', 'api=SYNO.Storage.CGI.Volume', 'version=1', 'method=expand_pool_child', 'space_id="%s"' % v['name'], 'new_size="%d"' % n], change=True, check=False)[1]
            if '"success" : true' not in o:
                raise Fail('DSM refused to expand the volume: ' + o[-300:])
            for i in range(60):
                time.sleep(2)
                job.progress(i, 60, 'DSM is expanding the volume')
                if os.statvfs(v['mount']).f_blocks * os.statvfs(v['mount']).f_frsize > v['size'] * 1.001 + 1e6:
                    return
            job.warn('DSM accepted the request, but the volume has not grown yet. Look in Storage Manager.')
        p.do(fn, "synowebapi --exec api=SYNO.Storage.CGI.Volume version=1 method=expand_pool_child 'space_id=\"%s\"' 'new_size=\"<bytes>\"'" % v['name'], "Use DSM's own Expand function")
    else:
        p.cmd('lvm', 'lvextend', '-l', '+100%FREE', '%s/%s' % (v['vg'], v['name']), desc='Grow the logical volume')
        p.cmd(*(['btrfs', 'filesystem', 'resize', 'max', v['mount']] if v['fs'] == 'btrfs' else ['resize2fs', v['dev']]), desc='Grow the file system')
    p.secs = 40
    p.locks.add('arrays')
    p.ask('yes')
    p.undo = 'Shrinking later is possible only in special cases (see the wizards).'


def highest(dev):
    """End of the last piece of a btrfs file system that is in use, in bytes."""
    m = o = 0
    for l in out('btrfs-debug-tree', '-t', '4', dev, timeout=600).splitlines():
        x = re.search(r'DEV_EXTENT (\d+)', l)
        if x:
            o = int(x.group(1))
        y = re.search(r'\blength (\d+)', l)
        if y and o is not None:
            m = max(m, o + int(y.group(1)))
    return m


@op('volume.off_tail', 'Volumes', 'volume', 'When a pool has a second array on the end (the "long tail" of larger drives) and no files have landed there yet, this shrinks the volume so the tail is free again. Checks first, and refuses if any data is there.', 'Free the tail array', danger=True)
def _(e, q, p):
    v = vol(e, q)
    idle(e, p)
    if v['fs'] != 'btrfs':
        p.block('Only Btrfs can shrink while in use; this volume is %s. Ext4 would need an unmount, which DSM does not offer' % (v['fs'] or 'not mounted'))
        return
    if v['cache']:
        p.block('Remove the SSD cache in Storage Manager first: it may hold data that has not been written to the disks yet')
    s = v['segments']
    if len(s) < 2:
        raise Fail('The volume sits on one array only, so there is no tail')
    if len({x['pv'] for x in s}) != len(s) or len(s) != 2:
        raise Fail('The volume is spread in more than two pieces. That needs a manual plan')
    ext, edge = int(vg_of(e, v['vg'])['vg_extent_size']), s[1]['start']
    top = highest(v.get('top') or v['dev'])
    reserve = 1 << 30 if edge > 100 << 30 else 32 << 20
    new = edge - reserve
    p.facts += ['The first array (%s) carries the volume up to %s' % (s[0]['pv'], human(edge)), 'The last data is at %s' % human(top), 'The tail is %s: %s' % (s[1]['pv'], human(s[1]['bytes']))]
    if not top:
        p.block('Could not read where the data is')
    elif top >= new:
        p.block('Data already reaches onto the tail (last data at %s, limit %s). md and Btrfs could move it, but not safely with snapshots in play' % (human(top), human(new)))
    if v['used'] > new * .95:
        p.block('The volume would be too full afterwards')
    bak = spath('vg-%s-before-shrink-%d' % (v['vg'], time.time()))
    p.cmd('vgcfgbackup', '-f', bak, v['vg'], desc='Save the LVM layout')
    p.cmd('btrfs', 'filesystem', 'resize', str(new), v['mount'], desc='Shrink the file system to %s' % human(new))

    def verify(job):
        dev = v.get('top') or v['dev']
        run(['btrfs', 'filesystem', 'sync', v['mount']], change=True)
        h = highest(dev)
        if not h or h > new:
            run(['btrfs', 'filesystem', 'resize', 'max', v['mount']], change=True, check=False)
            raise Fail('Data was found beyond the new end, so the shrink was undone')
    p.do(verify, 'btrfs-debug-tree -t 4 %s' % v['dev'], 'Check that nothing is beyond the new end')
    p.cmd('lvm', 'lvreduce', '-f', '-l', str(edge // ext), '%s/%s' % (v['vg'], v['name']), desc='Shrink the logical volume to the first array')
    p.locks.add('arrays')
    p.secs = 60
    p.ask('type', 'SHRINK')
    p.undo = 'Until the tail array is removed: lvm lvextend -l +100%%FREE %s/%s; btrfs filesystem resize max %s' % (v['vg'], v['name'], v['mount'])
    p.after = 'Next: remove the empty tail array, then restart the NAS.'


@op('array.drop', 'Shape', 'array', 'Removes an array that holds no data from its pool. Refuses if even one block of it is in use.', 'Remove empty array', danger=True)
def _(e, q, p):
    a = array(e, q)
    idle(e, p)
    not_system(a, p)
    if a['vg']:
        if not a['pv_empty']:
            p.block('%s holds data of pool %s' % (a['name'], a['vg']))
        if len([x for x in e['lvm']['pvs'] if x['vg_name'] == a['vg']]) < 2:
            p.block('It is the only array in its pool')
        S = spath('dropped-%s-%d' % (a['name'], time.time()))
        p.do(lambda job: keep_record(e, a, S), 'vgcfgbackup; mdadm --detail; mdadm --examine   # saved in %s' % S, 'Save the layout for the record')
        p.cmd('vgreduce', a['vg'], '/dev/' + a['name'], desc='Take it out of the pool')
        p.cmd('pvremove', '/dev/' + a['name'], desc='Remove the LVM label')
    elif a['holders'] or any(('/dev/' + a['name']) == k for k in inv.mounts()):
        p.block('%s is in use' % a['name'])
    p.cmd('mdadm', '--stop', '/dev/' + a['name'], desc='Stop the array')
    for m in a['members']:
        p.cmd('mdadm', '--zero-superblock', '/dev/' + m['dev'], desc='Clear the label on ' + m['dev'])
    if not lab() and a['vg']:
        p.do(lambda job: dsmreg.clean(), 'mdm: remove %s from /var/lib/space/space_table and its copies' % a['name'], "Remove it from DSM's own register, which would otherwise refuse later repairs")
        p.do(lambda job: save('restart.json', dict(boot=e['system']['boot'], why='%s was removed. Restart before the next change to the arrays' % a['name'])), '# note: restart needed', 'Note that a restart is needed')
        p.warn('Restart the NAS straight afterwards, before anything else happens to the arrays. DSM still remembers the removed array and could otherwise set the volume to read-only.')
    save_parts = dict(parts=[m['dev'] for m in a['members']])
    p.facts.append('The partitions stay, empty: ' + ', '.join(save_parts['parts']))
    p.locks.add('arrays')
    p.ask('type', 'REMOVE ' + a['name'].upper())
    p.undo = 'None, but no data is on it.'


def keep_record(e, a, S):
    os.makedirs(S, mode=0o700)
    run(['vgcfgbackup', '-f', S + '/vg', a['vg']], change=True)
    with open(S + '/arrays.txt', 'w') as f:
        for x in e['arrays']:
            f.write(out('mdadm', '--detail', '/dev/' + x['name']))
        for m in a['members']:
            f.write(out('mdadm', '--examine', '/dev/' + m['dev']))


def need_restart(e):
    r = load('restart.json', {})
    return r.get('why', '') if r.get('boot') == e['system']['boot'] else ''


@op('array.absorb', 'Shape', 'array', 'When the partition right behind this array is empty on every drive, gives that space to the array: one larger array instead of two. Online. Partition tables are changed live, one drive at a time, each with a saved copy.', 'Merge the free space behind it', danger=True)
def _(e, q, p):
    a = array(e, q)
    if a['level'] not in ('raid1', 'raid5', 'raid6'):
        raise Fail('Only for RAID 1, 5 and 6')
    not_system(a, p)
    idle(e, p)
    complete(a, p)
    if a['metadata'] != '1.2':
        p.block('Needs the 1.2 format')
    p.block(need_restart(e))
    pairs = []
    for m in a['members']:
        d = inv.find(e['disks'], m['disk'], 'Drive')
        if d['table'] != 'GPT':
            p.block('%s has an MBR partition table; this works with GPT only' % d['bay'])
            continue
        ps = d['parts']
        me = next(x for x in ps if x['dev'] == m['dev'])
        nx = [x for x in ps if x['start'] > me['end']]
        if not nx or nx[0]['md'] or nx[0]['use']:
            raise Fail('There is no free partition behind %s on %s' % (m['dev'], d['bay']))
        if examine(nx[0]['dev'])['uuid']:
            p.block('%s still has an array label. Remove that array first' % nx[0]['dev'])
        gpt.merge_check(d['name'], me['n'], nx[0]['n'])
        pairs.append((d, me, nx[0]))
    if len(pairs) != len(a['members']):
        return
    grow = min(x['end'] for _, _, x in pairs) and min((x['end'] - me['end']) * 512 for _, me, x in pairs)
    S = spath('merge-%s-%d' % (a['name'], time.time()))
    if a['bitmap']:
        p.cmd(*bitmap_off(a), desc='The change list must be off while the size changes')
    p.do(lambda job: os.makedirs(S, mode=0o700), 'mkdir -p ' + S, 'Folder for the old partition tables')
    for d, me, x in pairs:
        p.do(lambda job, d=d, me=me, x=x: gpt.merge(d['name'], me['n'], x['n'], '%s/gpt.%s' % (S, d['serial'])), 'parted /dev/%s rm %d; parted /dev/%s resizepart %d %ds' % (d['name'], x['n'], d['name'], me['n'], x['end']), 'Join partition %d to %d on %s' % (x['n'], me['n'], d['bay']))
    p.cmd('mdadm', '--grow', '/dev/' + a['name'], '--size=max', desc='Let the array use the space')
    add_wait(p, a, 'recovery', 'Sync the new part', grow)
    if a['vg']:
        p.cmd('pvresize', '/dev/' + a['name'], desc='Tell LVM about the new space')
    if a['bitmap']:
        p.cmd(*bitmap_on(a), desc='Turn the change list back on')
    p.facts.append('Each drive gives %s more to %s' % (human(grow), a['name']))
    p.locks.add('arrays')
    p.ask('type', 'MERGE')
    p.undo = 'If a step fails before the array has grown, the old tables are in %s.' % S
    p.after = 'Next: restart the NAS once, then expand the volume.'


@op('dsm.forget', 'Volumes', 'system', "DSM keeps its own list of arrays. One that was removed outside Storage Manager stays there and blocks later repairs ('drive already in use'). This removes entries whose array no longer exists anywhere.", "Clean DSM's array register", danger=True)
def _(e, q, p):
    if lab():
        raise Fail('Not used in lab mode')
    idle(e, p)
    g = dsmreg.ghosts()
    if not g:
        p.block('The register is clean: every array it lists exists')
    for x in g:
        p.facts.append('%s: %s' % (x['md'], x['uuid']))
    p.do(lambda job: job.result.update(removed=dsmreg.clean()), 'edit /var/lib/space/space_table, /etc/space/space_table/*, /run/space/space_table (copies kept)', 'Remove %d stale entries' % len(g))
    p.ask('yes')
    p.after = 'Restart the NAS when convenient.'


# ================================================================ SSD cache and SSD space
@op('cache.tune', 'Cache', 'cache', "Settings of DSM's cache that Storage Manager doesn't show.", 'Tune cache',
    [dict(name='seq', label='Skip long sequential reads above', type='choice', default='', choices=[['', 'Leave as is'], ['0', 'Never skip (cache everything)'], ['1024', '1 MB (DSM default)'], ['4096', '4 MB'], ['16384', '16 MB']], tip='Hard disks are good at long reads. Caching those wears the SSDs for little gain.'),
     dict(name='dirty', label='Unwritten data allowed', type='choice', default='', choices=[['', 'Leave as is'], ['5', '5%: safer'], ['20', '20% (DSM default)'], ['50', '50%: faster bursts']], tip='Share of the cache that may hold data not yet on the hard disks. If both SSDs die, that data is lost.')])
def _(e, q, p):
    c = inv.find(e['caches'], q.get('cache'), 'Cache')
    if 'sysctl' not in c:
        raise Fail('The settings of this cache are not reachable on this DSM version')
    for k, f in (('seq', 'skip_seq_thresh_kb'), ('dirty', 'dirty_thresh_pct')):
        if q.get(k, '') != '':
            p.set('%s/%s' % (c['sysctl'], f), int(q[k]), '%s (now %s)' % (f, c['tunables'].get(f)))
    if not p.steps:
        p.block('Choose at least one setting')
    p.warn(EXPERIMENTAL)
    p.undo = 'Set the old values again. A restart also resets them.'


@op('ssd.space', 'Cache', 'system', 'Uses free room in a pool (for example the half of the SSDs that the cache does not use) as fast storage that shows up as a folder inside a shared folder. In Storage Manager, first create the cache with a smaller size than the SSDs.', 'Use free SSD space as a folder',
    [dict(name='vg', label='Pool with free room', type='choice', source='free_vgs', tip='shared_cache_vg… is the SSD group DSM makes for the cache.'), dict(name='share', label='Inside shared folder', type='choice', source='shares'), dict(name='folder', label='Folder name', type='text', default='ssd-space'),
     dict(name='gb', label='Size in GB', type='number', default=100)])
def _(e, q, p):
    g = next((x for x in e['lvm']['vgs'] if x['vg_name'] == q.get('vg')), None)
    if not g:
        raise Fail('No pool has free room. When DSM made the cache it took the whole SSD: remove the cache in Storage Manager and create it again with a smaller size')
    size, name = int(float(q.get('gb') or 0) * 1e9), q.get('folder', '')
    if not re.match(r'^[A-Za-z0-9][\w-]{0,40}$', name):
        p.block('Use letters, digits and dashes for the folder name')
    if size < (50e6 if lab() else 5e9) or size > int(g['vg_free']):
        p.block('The size must be between 5 GB and the free %s' % human(int(g['vg_free'])))
    share = os.path.realpath(q.get('share') or '/nowhere')
    if share not in [x[0] for x in shares(e)]:
        raise Fail('Choose a shared folder')
    t, lv = os.path.join(share, name), 'mdm_space_' + re.sub(r'\W', '_', name)
    if os.path.islink(t) or os.path.lexists(t) and (not os.path.isdir(t) or os.path.ismount(t) or os.listdir(t)):
        p.block('%s exists already and is not empty' % t)
    if any(v['name'] == lv for v in e['volumes']):
        p.block('That name is taken')
    dev = '/dev/%s/%s' % (g['vg_name'], lv)
    p.cmd('lvm', 'lvcreate', '-y', '-Zn', '-L', '%dm' % (size >> 20), '-n', lv, g['vg_name'], desc='Set the space aside')
    p.cmd('mkfs.ext4', '-q', '-F', '-m', '0', '-L', name[:16], dev, desc='Put a file system on it', timeout=900)
    p.cmd('mkdir', '-p', t, desc='Folder in the share')
    p.cmd('mount', '-o', 'noatime', dev, t, desc='Attach it')
    p.cmd('chmod', '0777', t, desc="Let the share's own permissions decide who gets in")

    def keep(job):
        m = load('mounts.json', [])
        save('mounts.json', [x for x in m if x['dir'] != t] + [dict(dev=dev, dir=t)])
    p.do(keep, '# remembered, and attached again at every start', 'Attach it again after a restart')
    p.warn('Snapshots, replication and Hyper Backup of the shared folder do not include this space. Use it for scratch data and working copies.')
    p.warn(EXPERIMENTAL)
    p.warn('To remove or change the SSD cache in Storage Manager later, remove this space first.')
    p.locks.add('arrays')
    p.ask('yes')


@op('ssd.space_remove', 'Cache', 'system', 'Removes a fast folder made here, with everything in it.', 'Remove SSD folder', [dict(name='dir', label='Folder', type='choice', source='spaces')], danger=True)
def _(e, q, p):
    m = next((x for x in load('mounts.json', []) if x['dir'] == q.get('dir') and 'net' not in x), None)
    if not m:
        raise Fail('Choose a folder that was made here')
    if os.path.ismount(m['dir']):
        p.cmd('umount', m['dir'], desc='Detach it (fails if files are open)')
    p.cmd('lvm', 'lvremove', '-f', m['dev'].replace('/dev/', ''), desc='Give the space back')
    p.do(lambda job: (save('mounts.json', [x for x in load('mounts.json', []) if x['dir'] != m['dir']]), os.rmdir(m['dir'])), 'rmdir ' + m['dir'], 'Remove the empty folder')
    p.ask('type', 'DELETE')


# ================================================================ network drives
@op('net.connect', 'Network drives', 'system', 'Uses a disk that another NAS or server lends over the network (iSCSI) as if it sat in a bay. Slower than a real drive, but it can stand in while you wait for one. On the other Synology: SAN Manager, create a LUN and a target.', 'Connect a network drive',
    [dict(name='host', label='Name or address', type='text', tip='The NAS or server that lends the drive. A name is better than a number: numbers change.'),
     dict(name='iqn', label='Target (IQN)', type='text', optional=True, tip='Leave empty to look it up. It starts with iqn.'),
     dict(name='user', label='CHAP name', type='text', optional=True, tip='Only if the target asks for a login. Recommended: without it, anyone in your network can use the drive.'),
     dict(name='password', label='CHAP password', type='password', optional=True, tip='Kept in a file only root can read. Never shown or logged.'),
     dict(name='port', label='Port', type='number', default=3260)])
def _(e, q, p):
    host, iqn, user, pw = (str(q.get(k) or '').strip() for k in ('host', 'iqn', 'user', 'password'))
    try:
        port = int(q.get('port') or 3260)
    except ValueError:
        port = 0
    netdrive.address(host, port)
    if bool(user) != bool(pw):
        p.block('Give both the CHAP name and the password, or neither')
    if user and (not re.match(r'^[\w.:@-]{1,223}$', user) or not re.match(r'^[\x21-\x7e]{12,16}$', pw)):
        p.block('A CHAP password has 12 to 16 characters without spaces')
    if not iqn:
        t = netdrive.offered(host, port)
        if len(t) != 1:
            raise Fail('%s offers %d targets: %s. Copy the right one into the field' % (host, len(t), ', '.join(t)) if t else '%s answers, but offers no target to this NAS. Create one in SAN Manager there, or type its IQN' % host)
        iqn = t[0]
    if not re.match(r'^(iqn|eui|naa)\.[A-Za-z0-9.:_-]{3,220}$', iqn):
        p.block('That is not a valid IQN')
    if lab() and 'mdmlab' not in iqn:
        p.block('Lab mode only touches virtual drives')
    if iqn in netdrive.records() or netdrive.session(iqn):
        p.block('That target is connected already')
    p.facts.append('Target %s on %s' % (iqn, host))
    p.do(netdrive.connect(iqn, host, port, user, pw), 'iscsiadm -m node -T %s -p %s:%d --login' % (iqn, host, port), 'Connect, and give up on a dead network after %d seconds instead of 120' % netdrive.WAIT)
    if not user:
        p.warn('No login is used: anyone in your network who knows the name can read and overwrite this drive. Fine for a short time in a network you trust.')
    p.warn('The drive must be used by this NAS only. Two machines writing to it destroy what is on it.')
    p.locks.add('net')
    p.secs = 15
    p.ask('yes')
    p.undo = 'Use "Disconnect network drive".'
    p.after = 'It is listed under HDD/SSD now, and is connected again after every restart.'


@op('net.disconnect', 'Network drives', 'disk', 'Ends the connection to a network drive. What is on it stays there.', 'Disconnect network drive')
def _(e, q, p):
    d = disk(e, q)
    if not d.get('net'):
        raise Fail('This drive sits in the NAS itself')
    for x in [x for x in e['disks'] if x.get('net') and x['net']['iqn'] == d['net']['iqn']]:
        if x['busy']:
            p.block('%s is still in use by %s. Take it out of there first' % (x['bay'], ', '.join(x['busy'])))
        p.locks.add('disk:' + x['serial'])
    p.do(netdrive.disconnect(d), 'iscsiadm -m node -T %s --logout' % d['net']['iqn'], 'Write everything out, disconnect and forget')
    p.locks.add('net')
    p.ask('yes')


@op('net.folder', 'Network drives', 'system', 'For a full volume: turns a network drive into a folder inside one of your shared folders. Move large, rarely used files there. Your own pool stays independent of the network.', 'Network drive as a folder',
    [dict(name='drive', label='Network drive', type='choice', source='net_idle'), dict(name='share', label='Inside shared folder', type='choice', source='shares'), dict(name='folder', label='Folder name', type='text', default='more-room')])
def _(e, q, p):
    d, name = disk(e, q, 'drive'), str(q.get('folder', ''))
    if not d.get('net') or d['busy'] or d['parts']:
        raise Fail('Choose a network drive that is not in use and has no partitions')
    if not d['net']['online']:
        p.block('The network connection to this drive is lost')
    if not re.match(r'^[A-Za-z0-9][\w-]{0,40}$', name):
        p.block('Use letters, digits and dashes for the folder name')
    share = os.path.realpath(q.get('share') or '/nowhere')
    if share not in [x[0] for x in shares(e)]:
        raise Fail('Choose a shared folder')
    t, dev = os.path.join(share, name), '/dev/' + d['name']
    if os.path.islink(t) or os.path.lexists(t) and (not os.path.isdir(t) or os.path.ismount(t) or os.listdir(t)):
        p.block('%s exists already and is not empty' % t)
    kind, _, lab_ = netdrive.label(dev)
    if kind == 'ext4' and lab_.startswith('mdm-'):
        p.facts.append('This drive was a folder of this app before. Its files are kept.')
    else:
        if kind:
            p.warn('There is something on this drive (%s). It will be overwritten.' % kind)
            p.ask('type', 'OVERWRITE')
        p.cmd('mkfs.ext4', '-q', '-F', '-m', '0', '-E', 'nodiscard', '-L', ('mdm-' + name)[:16], dev, desc='Put a file system on it', timeout=3600)
        p.secs = 15 + d['bytes'] / 20e9
    p.cmd('mkdir', '-p', t, desc='Folder in the share')
    p.cmd('chattr', '+i', t, desc='Lock the empty folder underneath, so nobody saves files into it while the network is down')

    def mount(job):
        m = dict(dir=t, net=d['serial'], uuid=netdrive.label(dev)[1])
        if not m['uuid'] or not netdrive.attach(m):
            run(['chattr', '-i', t], change=True, check=False)
            raise Fail('The folder could not be attached')
        os.chmod(t, 0o777)
        save('mounts.json', [x for x in load('mounts.json', []) if x['dir'] != t] + [m])
    p.do(mount, 'mount -o noatime,errors=remount-ro %s %s' % (dev, t), "Attach it, now and after every restart. The share's own permissions decide who gets in")
    p.warn('When the network or the other machine is down, this folder is empty and nothing can be saved there. It comes back by itself.')
    p.warn('Snapshots and Hyper Backup of the shared folder do not include it. What you move there has one copy only, unless the other machine is backed up.')
    p.locks |= {'net', 'disk:' + d['serial']}
    p.ask('yes')


@op('net.folder_remove', 'Network drives', 'system', 'Takes a network folder out of the shared folder. The files stay on the network drive and can be attached again.', 'Detach network folder', [dict(name='dir', label='Folder', type='choice', source='net_folders')])
def _(e, q, p):
    m = next((x for x in load('mounts.json', []) if x['dir'] == q.get('dir') and 'net' in x), None)
    if not m:
        raise Fail('Choose a network folder')
    if os.path.ismount(m['dir']):
        p.cmd('umount', m['dir'], desc='Detach it (fails if files are open)')
    p.cmd('chattr', '-i', m['dir'], desc='Unlock the folder underneath')

    def forget(job):
        save('mounts.json', [x for x in load('mounts.json', []) if x['dir'] != m['dir']])
        try:
            os.rmdir(m['dir'])
        except OSError as err:
            job.warn('The folder %s stays, because it could not be removed (%s). Look what is in it.' % (m['dir'], err.strerror))
    p.do(forget, 'rmdir ' + m['dir'], 'Remove the empty folder')
    p.locks.add('net')
    p.ask('yes')


def shares(e):
    r = []
    for v in e['volumes']:
        if v['mount'] and not v['ro']:
            try:
                ns = sorted(os.listdir(v['mount']))
            except OSError:                                           # a volume that gives errors must not take the menus with it
                continue
            for n in ns:
                f = os.path.join(v['mount'], n)
                if os.path.isdir(f) and not n.startswith(('@', '.', '#')) and n not in ('homes',) and not os.path.islink(f):
                    r.append([f, f])
            if v['mount'].startswith('/mnt/mdmlab'):
                r.append([v['mount'], v['mount']])
    return r


# ================================================================ choices for the forms
def choices(e, source, q):
    if source == 'members':
        return member_choices(e, array(e, q))
    if source == 'free_parts':
        return free_parts(e, array(e, q)['component'])
    if source == 'idle_disks':
        return [[d['serial'], '%s, %s, %s%s' % (d['bay'], d['model'], human(d['bytes']), '' if not d['parts'] or d['mark'] else ' (has old partitions)')] for d in e['disks'] if not d['busy']]
    if source == 'used_disks':
        return [[d['serial'], '%s, %s' % (d['bay'], d['model'])] for d in e['disks'] if d['busy'] and d['serial'] != q.get('disk')]
    if source == 'clone_targets':
        s = disk(e, q)
        return [[d['serial'], 'Drive: %s, %s, %s' % (d['bay'], d['serial'], human(d['bytes']))] for d in e['disks'] if not d['busy'] and d['serial'] != s['serial'] and d['bytes'] >= s['bytes']] + [[f[0], 'Image file in: ' + f[0]] for f in shares(e)]
    if source == 'free_vgs':
        return [[g['vg_name'], '%s (%s free)' % (g['vg_name'], human(int(g['vg_free'])))] for g in e['lvm']['vgs'] if int(g['vg_free']) > (5e9 if not lab() else 50e6)]
    if source == 'shares':
        return shares(e)
    if source == 'spaces':
        return [[m['dir'], m['dir']] for m in load('mounts.json', []) if 'net' not in m]
    if source == 'net_folders':
        return [[m['dir'], m['dir']] for m in load('mounts.json', []) if 'net' in m]
    if source == 'net_idle':
        return [[d['serial'], '%s, %s, %s' % (d['bay'], d['model'], human(d['bytes']))] for d in e['disks'] if d.get('net') and not d['busy'] and not d['parts']]
    return []


def kernel():
    return tuple(int(x) for x in re.findall(r'\d+', os.uname().release)[:2])


def never(target):
    """Things Linux md, LVM or other systems can do and this NAS can't, with the honest reason."""
    k, v = kernel(), os.uname().release
    app = 'The kernel here (%s) may support it, but this app does not offer it' % v
    old = lambda need, what: app if k >= need else '%s needs Linux %d.%d or newer; DSM on this NAS runs %s' % (what, need[0], need[1], v)
    r = dict(array=[('SSD write journal', 'Logs each write on an SSD first, which closes the RAID 5/6 "write hole" after a power cut.', old((4, 10), 'A dependable write journal')),
                    ('Partial parity log', 'Closes the RAID 5 write hole without an extra SSD.', old((4, 12), 'The partial parity log')),
                    ('Checksums on every drive (dm-integrity)', 'Lets RAID find out which drive is wrong, not only that something is wrong.', 'DSM does not ship the dm-integrity module. Btrfs checksums on shared folders do part of this job. Plain Linux can do it; TrueNAS does it with ZFS')],
             volume=[('Grow a full pool with a network drive', 'LVM could simply add it to the pool.', 'It would work, until the network drops for a moment: then the whole volume stops, with everything on it. Use the network drive as a folder instead, under Wizards'), ('Shrink an ext4 volume while in use', 'Ext4 can only shrink when it is not mounted.', 'No Linux system can do this online, and DSM has no way to unmount a volume for it. Btrfs volumes can shrink')],
             cache=[('Shrink the cache', 'Give part of the SSDs back without starting again.', "Synology's cache has a fixed size. Remove it and create a smaller one in Storage Manager"),
                    ('LVM cache or bcache', 'The standard Linux caches, with more settings and live resizing.', "DSM ships only Synology's own version of flashcache. Plain Linux and Proxmox offer both")],
             system=[('Network block device (NBD)', 'The simple Linux way to use a disk of another machine.', "DSM's kernel is built without it. iSCSI does the same job, and every Synology can lend a drive that way"), ('ZFS pools', 'Checksums, snapshots and RAID in one.', 'DSM has no ZFS. TrueNAS is built on it')]).get(target, [])
    return [dict(name='', label=a, group='Not on this NAS', tip=b, danger=False, params=[], reason=c, never=True) for a, b, c in r]


def catalog(e, target, name):
    """All actions for one thing, each with the reason if it can't be used now."""
    r = []
    for o in OPS.values():
        if o['target'] != target:
            continue
        q = {target: name} if target != 'system' else {}
        ps = [dict(x, choices=choices(e, x['source'], q)) if 'source' in x else x for x in o['params']]
        why = ''
        full = dict(q)
        for x in ps:
            c = x.get('choices')
            full[x['name']] = x.get('default', (c[0][0] if c else ''))
            if x['type'] == 'multi':
                full[x['name']] = [y[0] for y in c][:4]
            elif 'source' in x and c:
                full[x['name']] = c[0][0]
        typed = [x for x in ps if x['type'] == 'text' and not x.get('default') and not x.get('optional')]
        needs = [x for x in ps if x['type'] == 'choice' and '' in [y[0] for y in x.get('choices', [])]]
        b = make(o['name'], full, e)[0].blocked
        if b and not (typed and b[0].startswith('Type ')) and not (needs and b == ['Choose at least one setting']) and not (len([x for x in ps if len(x.get('choices', [])) > 1 and 'source' in x]) and 'choose' not in b[0].lower() and o['name'] in ('disk.clone', 'array.replace', 'array.remove', 'disk.layout')):
            why = b[0]
        r.append(dict(name=o['name'], label=o['label'], group=o['group'], tip=o['tip'], danger=o['danger'], params=ps, reason=why))
    return r + never(target)


# ================================================================ volume speed and A/B
@op('volume.speed', 'Speed', 'volume', 'Measures what the whole stack delivers: arrays, cache and file system together. Writes a temporary 1 GB file and removes it.', 'Speed test',
    [dict(name='secs', label='Time per test', type='choice', default='10', choices=[['5', '5 seconds'], ['10', '10 seconds'], ['30', '30 seconds (steadier)']])])
def _(e, q, p):
    v = vol(e, q)
    test_ready(e, v, p)
    secs = int(q.get('secs', 10))

    def fn(job):
        r = {}
        try:
            for i, t in enumerate(media.TESTS):
                job.check()
                job.progress(i, len(media.TESTS), media.TESTS[t][0])
                r[t] = media.volume_test(v['mount'], t, secs, '256M' if lab() else '1G')
        finally:
            media.cleanup_test(v['mount'])
        rec = dict(kind='volume', t=now(), volume=q['volume'], results=r)
        job.result.update(rec)
        from .util import append
        append('speed.jsonl', rec)
    p.do(fn, 'fio --filename=%s/.mdm-speedtest --size=1G --direct=1 …   # %d tests, see the log' % (v['mount'], len(media.TESTS)), 'Run %d tests' % len(media.TESTS))
    p.secs = len(media.TESTS) * (secs + 4)


def test_ready(e, v, p):
    if not v['mount'] or v['ro']:
        p.block('The volume is not writable')
    elif v['free'] < (5e9 if not lab() else 400e6):
        p.block('Needs 5 GB of free space')
    for a in e['arrays']:
        if a['action'] != 'idle':
            p.block('%s is busy (%s); the result would mean nothing' % (a['name'], a['action']))
    p.locks |= {'speed', 'arrays'}


AB = {'stripe:1024:4096': 'Stripe cache: 1024 (A) or 4096 (B)', 'stripe:4096:16384': 'Stripe cache: 4096 (A) or 16384 (B)', 'ahead:128:2048': 'Read-ahead: 128 KB (A) or 2 MB (B)', 'bitmap:off:on': 'Change list: off (A) or on (B)',
      'ncq:31:1': 'Command queue: on (A) or off (B)', 'cacheseq:1024:0': 'SSD cache: skip long reads (A) or cache everything (B)', 'none:1:1': 'No change at all (shows how much results vary by themselves)'}


@op('volume.ab', 'Speed', 'volume', 'Tries a setting both ways, in turns (A, B, A, B…), and only names a winner when the results are clearly apart. The old setting always comes back at the end.', 'Compare A and B',
    [dict(name='what', label='Compare', type='choice', default='stripe:4096:16384', choices=[[k, v] for k, v in AB.items()]),
     dict(name='test', label='With this work', type='choice', default='seqwrite', choices=[[k, v[0]] for k, v in media.TESTS.items()], tip='Pick the kind of work you care about. A setting can help one and hurt another.'),
     dict(name='rounds', label='Rounds', type='choice', default='3', choices=[['2', '2'], ['3', '3'], ['5', '5 (surer)']]), dict(name='secs', label='Time per run', type='choice', default='10', choices=[['5', '5 seconds'], ['10', '10 seconds'], ['30', '30 seconds']])])
def _(e, q, p):
    v = vol(e, q)
    test_ready(e, v, p)
    what, va, vb = q.get('what', '').split(':')
    arr = [a for a in e['arrays'] if a['name'] in {s['pv'] for s in v['segments']}]
    ds = [d for d in e['disks'] if d['name'] in {m['disk'] for a in arr for m in a['members']}]
    test, rounds, secs = q.get('test', 'seqwrite'), int(q.get('rounds', 3)), int(q.get('secs', 10))
    par = [a for a in arr if a['level'] in ('raid5', 'raid6')]
    if what == 'stripe':
        if not par:
            p.block('Only RAID 5 and 6 have a stripe cache')
        for x in (va, vb):
            if int(x) * 4096 * sum(a['disks'] for a in par) > e['system']['mem_free'] * .6:
                p.block('Not enough free RAM for a stripe cache of ' + x)
        items = [(md(a) + 'stripe_cache_size', a['stripe_cache']) for a in par]
    elif what == 'ahead':
        items = [('/sys/block/%s/queue/read_ahead_kb' % a['name'], a['read_ahead']) for a in arr]
        top = os.path.basename(os.path.realpath(v.get('top') or v['dev']))
        items.append(('/sys/block/%s/queue/read_ahead_kb' % top, rdi('/sys/block/%s/queue/read_ahead_kb' % top)))
    elif what == 'ncq':
        if any(d['lab'] for d in ds):
            p.block('Virtual drives have no command queue')
        items = [('/sys/block/%s/device/queue_depth' % d['name'], d['queue_depth']) for d in ds]
    elif what == 'cacheseq':
        c = next((c for c in e['caches'] if c['name'] == v['cache'] and 'sysctl' in c), None)
        if not c:
            p.block('This volume has no SSD cache')
        items = [(c['sysctl'] + '/skip_seq_thresh_kb', c['tunables']['skip_seq_thresh_kb'])] if c else []
    elif what == 'bitmap':
        items = []
        if any(a['metadata'] == '0.90' or a['level'] in ('raid0', 'linear') for a in arr):
            p.block('This array type can not have a change list')
    else:
        items = []

    def apply(x):
        if what == 'bitmap':
            for a in arr:
                on = rd(md(a) + 'bitmap/location', 'none') not in ('none', '')
                if on != (x == 'on'):
                    run(bitmap_on(a) if x == 'on' else bitmap_off(a), change=True)
        for f, _ in items:
            write_sys(f, x)

    def restore():
        if what == 'bitmap':
            for a in arr:
                on = rd(md(a) + 'bitmap/location', 'none') not in ('none', '')
                if on != a['bitmap']:
                    run(bitmap_on(a) if a['bitmap'] else bitmap_off(a), change=True, check=False)
        for f, x in items:
            write_sys(f, x)

    def fn(job):
        r, n = dict(a=[], b=[]), 0
        size = '256M' if lab() else '2G'
        try:
            media.volume_test(v['mount'], test, 3, size)                     # warm-up, not counted
            for i in range(rounds):
                for k, x in ((('a', va), ('b', vb)) if i % 2 == 0 else (('b', vb), ('a', va))):
                    job.check()
                    apply(x)
                    job.progress(n, rounds * 2, 'Round %d of %d, %s' % (i + 1, rounds, k.upper()))
                    r[k].append(media.volume_test(v['mount'], test, secs, size))
                    n += 1
        finally:
            restore()
            media.cleanup_test(v['mount'])
        rec = dict(kind='ab', t=now(), volume=q['volume'], what=AB[q['what']], test=media.TESTS[test][0], unit=media.TESTS[test][3], runs_a=r['a'], runs_b=r['b'], **media.compare(r['a'], r['b']))
        job.result.update(rec)
        from .util import append
        append('speed.jsonl', rec)
    p.do(fn, 'for round in 1..%d: set A; fio …; set B; fio …; then restore' % rounds, '%s, with "%s"' % (AB.get(q.get('what'), '?'), media.TESTS[test][0]))
    p.secs = rounds * 2 * (secs + 4) + 8
