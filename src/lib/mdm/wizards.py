"""Guided multi-step jobs. A wizard keeps no state of its own: every time it is shown it looks at the machine and
works out which steps are done, which is next and what stands in the way. So it survives restarts and changed minds."""
from . import dsmreg, inventory as inv, ops
from .util import Fail, human, lab

W = {}


def wizard(name, title, text, pick=None, icon='wand'):
    def deco(fn):
        W[name] = dict(name=name, title=title, text=text, pick=pick, icon=icon, fn=fn)
        return fn
    return deco


def step(title, text, done=False, op=None, params=None, why='', manual=False):
    return dict(title=title, text=text, done=done, op=op, params=params or {}, why=why, manual=manual)


def restart_step(e, why='DSM forgets the old arrays only at a restart.'):
    n = ops.need_restart(e)
    return step('Restart the NAS', why + ' Control Panel, or the power button at the top right of DSM.', done=not n, manual=True)


def sync_step(e, names):
    busy = [a for a in e['arrays'] if a['name'] in names and a['action'] != 'idle']
    return step('Wait for the arrays', 'Rebuilding or syncing. You can close this window; it goes on by itself.' if busy else 'All arrays are idle.', done=not busy, manual=True)


def pools(e):
    return {g['vg_name']: [a for a in e['arrays'] if a['vg'] == g['vg_name'] and a['role'] == 'data'] for g in e['lvm']['vgs']}


def main_volume(e, vg):
    return next((v for v in e['volumes'] if v['vg'] == vg and not v['reserved'] and v['mount']), None)


@wizard('revive', 'Bring back a drive that dropped out', 'For a drive that is healthy but was kicked out or stopped answering. Restarts its power and lets it rejoin, copying only what changed if it can.', 'disk', 'power')
def _(e, pick):
    d = inv.find(e['disks'], pick, 'Drive')
    out_of = [a for a in e['arrays'] if a['role'] == 'data' and a['degraded']]
    r = [step('Look at its health', d['health_why'] or 'DSM reports no problem with this drive.', done=True),
         step('Restart the drive', 'Takes it out of its arrays, switches its bay off for 20 seconds, and puts it back.', op='disk.repower', params=dict(disk=d['serial']))]
    for a in out_of:
        ps = [x[0] for x in ops.free_parts(e, a['component']) if inv.owner(x[0]) == d['name']]
        r.append(step('Rejoin %s' % a['name'], '%s is missing a drive.' % a['name'], op='array.join' if ps else None, params=dict(array=a['name'], part=ps[0]) if ps else {}, why='' if ps else 'No free partition of the right size on this drive'))
    r.append(step('Run a full self-test', 'Before you trust it again. Hours, but the NAS stays usable.', op='disk.smart_long', params=dict(disk=d['serial'])))
    return r


@wizard('replace', 'Replace a drive without losing protection', 'Copies the old drive onto a new one in a free bay while both are in the NAS. Better than pulling first, because the arrays stay complete the whole time.', 'disk', 'swap')
def _(e, pick):
    d = inv.find(e['disks'], pick, 'Drive')
    mine = [(a, m) for a in e['arrays'] for m in a['members'] if m['disk'] == d['name'] and a['role'] == 'data']
    blank = [x for x in e['disks'] if not x['busy'] and x['serial'] != d['serial'] and not x.get('net')]
    need = max([p['end'] for p in d['parts']] or [0]) * 512
    fit = [x for x in blank if x['bytes'] > need]
    new = next((x for x in fit if x['parts'] and not x['mark']), fit[0] if fit else None)
    has = bool(new and new['parts'] and not new['mark'])
    r = [step('Put the new drive in a free bay', '%s in %s will do.' % (new['model'], new['bay']) if new else 'It must be at least %s. There is none yet.' % human(need), done=bool(new), manual=True),
         step('Give it the same partitions', 'Copies the layout of the old drive.', done=has, op='disk.layout' if new else None, params=dict(disk=new['serial'], like=d['serial']) if new else {}, why='' if new else 'Needs the new drive first')]
    if not mine and not d['busy']:
        r.append(step('Copy the old drive', 'Done: the old drive is no longer in any array.', done=True))
    for a, m in mine:
        n = int(''.join(c for c in m['dev'].split('p')[-1] if c.isdigit()))
        t = next((x['dev'] for x in new['parts'] if x['n'] == n and not x['md']), None) if has else None
        r.append(step('Copy its part of %s' % a['name'], 'The old drive stays in the array until the copy is finished.', op='array.replace' if t else None, params=dict(array=a['name'], member=m['dev'], part=t) if t else {}, why='' if t else 'Needs the partitions first'))
    r += [step('Take the old drive out', 'Ends the connection to the other machine.' if d.get('net') else 'Ejects it so you can pull it.', op='net.disconnect' if d.get('net') else 'disk.eject', params=dict(disk=d['serial']), why='Its arrays still use it' if mine else '')]
    if not lab():
        r.append(step('Let DSM repair its own system partitions', 'Storage Manager may offer a repair for the system partition. Accept it.', manual=True))
    return r


@wizard('tail', 'Reclaim a long tail', 'With mixed drive sizes, SHR builds a second array on the end of the larger drives. When those drives go, that tail is in the way. If no file has landed there yet, it can be removed without moving any data.', 'pool', 'cut')
def _(e, pick):
    ar = pools(e).get(pick, [])
    v = main_volume(e, pick)
    if not v:
        raise Fail('This pool has no mounted volume')
    two = len(v['segments']) > 1
    tail = next((a for a in ar if a['name'] == v['segments'][-1]['pv']), None) if two else next((a for a in ar if a['pv_empty']), None)
    r = [step('Have a backup', 'You are about to shrink a volume. The checks are strict, but a second copy is what lets you sleep.', manual=True),
         step('Remove the SSD cache', 'In Storage Manager. It may hold data that is not on the disks yet.', done=not v['cache'], manual=True),
         step('Take the volume off the tail', 'Shrinks the file system and the volume to the first array.' if two else 'The volume does not use a tail.', done=not two, op='volume.off_tail' if two else None, params=dict(volume=v['vg'] + '/' + v['name'])),
         step('Remove the empty tail array', '%s holds nothing.' % tail['name'] if tail and not two else 'There is no empty array.' if not two else 'After the step above.', done=not tail, op='array.drop' if tail and not two else None, params=dict(array=tail['name']) if tail else {}, why='The volume still uses it' if two else '')]
    if not lab():
        r.append(restart_step(e))
    r.append(step('Replace the large drives', 'Now smaller drives fit. Use "Replace a drive", one at a time. If DSM offers to use unallocated capacity, leave it unticked, or the tail comes back.', manual=True))
    return r


@wizard('merge', 'Turn two arrays into one', 'A pool of equal drives can still consist of two arrays, left from the days of mixed sizes. If the second is empty, its space can join the first: fewer layers, less head movement, one rebuild.', 'pool', 'merge')
def _(e, pick):
    ar = pools(e).get(pick, [])
    v = main_volume(e, pick)
    empty = next((a for a in ar if a['pv_empty']), None)
    keep = next((a for a in ar if not a['pv_empty']), None)
    if not keep:
        raise Fail('No array with data in this pool')
    behind = False
    for m in keep['members']:
        d = inv.find(e['disks'], m['disk'], 'Drive')
        me = next(x for x in d['parts'] if x['dev'] == m['dev'])
        behind = behind or any(x['start'] > me['end'] and not x['md'] for x in d['parts'])
    one = len(ar) == 1 and not behind
    g = ops.vg_of(e, pick)
    room = int(g['vg_free']) > (1 << 30 if not lab() else 64 << 20) or any(int(x['dev_size']) - int(x['pv_size']) > 64 << 20 for x in e['lvm']['pvs'] if x['vg_name'] == pick)
    r = [step('Have a backup', 'The data is not moved, but partition tables are changed.', manual=True),
         step('Remove the empty array', '%s holds nothing.' % empty['name'] if empty else 'Done, or no array in this pool is empty.', done=len(ar) == 1, op='array.drop' if empty and len(ar) > 1 else None, params=dict(array=empty['name']) if empty else {}, why='' if empty or len(ar) == 1 else 'Both arrays hold data. If the volume reaches only a little onto the second, try "Reclaim a long tail" first')]
    if not lab():
        r.append(restart_step(e))
    r += [step('Join the partitions and grow the array', 'Online. The new part is then synced, which takes hours on large drives.' if not one else '%s uses the whole drives.' % keep['name'], done=one, op='array.absorb' if len(ar) == 1 and behind else None, params=dict(array=keep['name']), why='' if one or len(ar) == 1 else 'First remove the empty array'), sync_step(e, [keep['name']])]
    r.append(step('Expand the volume', 'Gives the new room to your files.' if room else 'The volume fills the pool.', done=one and not room, op='volume.expand' if v and one and room else None, params=dict(volume=v['vg'] + '/' + v['name']) if v else {}, why='' if one else 'After the arrays are one'))
    return r


@wizard('raid6', 'Survive two failures: SHR-1 to SHR-2, fast', "DSM's own conversion rewrites every block and takes days. This keeps data and first parity where they are and only writes the second parity to a new drive.", 'pool', 'shield')
def _(e, pick):
    ar = pools(e).get(pick, [])
    r5, r6 = [a for a in ar if a['level'] == 'raid5'], [a for a in ar if a['level'] == 'raid6']
    other = [a for a in ar if a['level'] not in ('raid5', 'raid6')]
    if not ar:
        raise Fail('No data arrays in this pool')
    # copy the layout of the drive that is in most of these arrays and ends soonest: larger drives may carry leftovers of an old tail
    cand = [d for d in e['disks'] if any(m['disk'] == d['name'] for a in ar for m in a['members'])]
    tmpl = min(cand, key=lambda d: (-sum(any(m['disk'] == d['name'] for m in a['members']) for a in ar), max(p['end'] for p in d['parts'])))
    need = max(p['end'] for p in tmpl['parts']) * 512
    used = {m['disk'] for a in ar for m in a['members']}
    done_disk = next((d for d in e['disks'] if d['parts'] and not d['mark'] and any(not p['md'] and not p['use'] for p in d['parts']) and d['name'] not in {m['disk'] for a in r5 for m in a['members']}), None)
    new = done_disk or next((d for d in e['disks'] if not d['busy'] and d['bytes'] > need), None)
    has = bool(new and new['parts'] and not new['mark'])
    r = [step('Check the pool', 'All arrays must be RAID 5.' if not other else '%s is %s: a mirrored tail. Reclaim it first, or add a third mirror copy.' % (other[0]['name'], other[0]['level_text']), done=not other, manual=True),
         step('Put a blank drive in a free bay', '%s in %s will do.' % (new['model'], new['bay']) if new else 'At least %s.' % human(need), done=bool(new) or not r5, manual=True),
         step('Give it the same partitions', 'Layout copied from %s.' % tmpl['bay'], done=has or not r5, op='disk.layout' if new else None, params=dict(disk=new['serial'], like=tmpl['serial']) if new else {}, why='' if new else 'Needs the drive first')]
    for a in ar:
        if a['level'] == 'raid6':
            r.append(step('Convert ' + a['name'], 'RAID 6 already.', done=not a['degraded'], manual=True))
        elif a['level'] == 'raid5':
            n = a['members'][0]['dev'].split('p')[-1]
            t = next((p['dev'] for p in new['parts'] if str(p['n']) == n and not p['md']), None) if has else None
            r.append(step('Convert ' + a['name'], 'Adds the second parity. Online.', op='array.to_raid6' if t else None, params=dict(array=a['name'], part=t) if t else {}, why='' if t else 'Needs the partitions first'))
    r.append(sync_step(e, [a['name'] for a in ar]))
    if not lab():
        r.append(step('Let DSM catch up', 'Storage Manager then shows SHR with two-drive protection, and may offer to repair the system partition on the new drive. Accept it.', manual=True))
    return r


@wizard('retire', 'Retire a drive safely', 'For drives you sell, return or throw away: out of the NAS, wiped, checked and marked, with a record in the drive history.', 'disk', 'trash')
def _(e, pick):
    d = inv.find(e['disks'], pick, 'Drive')
    r = [step('Is it still in use?', 'In use by %s. Better: use "Replace a drive" first, so protection never drops.' % ', '.join(d['busy']) if d['busy'] else 'Not in use.', done=not d['busy'], manual=True)]
    if d['busy']:
        r.append(step('Take it out of its arrays', 'They then run with less protection, or none, until another drive takes its place.', op='disk.release', params=dict(disk=d['serial'])))
    r += [step('Insurance copy (optional)', 'A bit-for-bit image, in case you need something later.', op='disk.clone', params=dict(disk=d['serial'])),
          step('Wipe it', 'TRIM takes seconds on this SSD.' if d['trim'] else 'Zero-fill writes every sector and leaves a marker with the date.', done=bool(d['mark']), op='disk.trim' if d['trim'] and not lab() else 'disk.zerofill', params=dict(disk=d['serial']), why='Still in use' if d['busy'] else ''),
          step('Eject it', 'Then pull it from %s.' % d['bay'], op='disk.eject', params=dict(disk=d['serial']))]
    return r


@wizard('copy', 'Copy a failing or important drive', 'Every byte, with retries on bad spots and a report at the end. Works on drives from other machines too.', 'disk', 'copy')
def _(e, pick):
    d = inv.find(e['disks'], pick, 'Drive')
    return [step('Do not test it first', 'If the drive is failing, every read counts. Copy now, test later.', manual=True),
            step('Take it out of use (best)', 'In use by %s: a copy made now is a snapshot of a moving target.' % ', '.join(d['busy']) if d['busy'] else 'Not in use: the copy will be exact.', done=not d['busy'], manual=True),
            step('Copy it', 'To another drive or to an image file on a volume.', op='disk.clone', params=dict(disk=d['serial'])),
            step('Read the report', 'Under Activity: unreadable places, checksum, and whether the copy was verified. It is also saved next to an image file.', manual=True)]


@wizard('tune', 'Find out what makes it faster', 'Measure first, change one thing, measure again. Settings that are not clearly better are put back.', 'volume', 'speed')
def _(e, pick):
    q = dict(volume=pick)
    return [step('Measure how it is now', 'Five kinds of work, about a minute.', op='volume.speed', params=q), step('See how much results vary by themselves', 'Runs the same thing as A and as B. Differences smaller than this mean nothing.', op='volume.ab', params=dict(q, what='none:1:1')),
            step('Try a larger stripe cache', 'Often helps large writes on RAID 5 and 6. Costs RAM.', op='volume.ab', params=dict(q, what='stripe:4096:16384', test='seqwrite')),
            step('Try a longer read-ahead', 'Can help large files.', op='volume.ab', params=dict(q, what='ahead:128:2048', test='seqread')),
            step('See what the change list costs', 'It makes a returning drive quick to repair.', op='volume.ab', params=dict(q, what='bitmap:off:on', test='syncwrite')),
            step('Look for one slow drive', 'Run the speed test on each drive under Drives. An array is as fast as its slowest member.', manual=True)]


@wizard('ssd', 'Use only part of the SSDs as cache', 'A cache rarely needs a whole terabyte. Give it half, and use the rest as a fast folder for working files.', None, 'ssd')
def _(e, pick):
    g = [x for x in e['lvm']['vgs'] if 'cache' in x['vg_name']]
    free = next((x for x in g if int(x['vg_free']) > 5e9), None)
    return [step('Create the cache with a smaller size', "Storage Manager, SSD Cache, Create. At 'size' choose for example half. If DSM has used the whole SSDs already: remove the cache there and create it again. An existing cache can not shrink." if not free else '%s is free in %s.' % (human(int(free['vg_free'])), free['vg_name']), done=bool(free), manual=True),
            step('Turn the rest into a folder', 'It appears inside a shared folder you choose, protected by the same SSD mirror.', op='ssd.space' if free else None, params=dict(vg=free['vg_name'], gb=int(int(free['vg_free']) * .9 / 1e9)) if free else {}, why='' if free else 'No free room on the SSDs')]


@wizard('lend', 'A drive died and there is no spare: borrow one over the network', 'Another NAS or server lends disk space that stands in for the missing drive, so your files are protected again tonight instead of next week. Slower, and meant to be temporary.', 'pool', 'net')
def _(e, pick):
    ar = pools(e).get(pick, [])
    hurt = [a for a in ar if a['degraded']]
    net = [d for d in e['disks'] if d.get('net')]
    cand = [d for d in e['disks'] if not d.get('net') and any(m['disk'] == d['name'] for a in (hurt or ar) for m in a['members'])]
    if not cand:
        raise Fail('No data arrays in this pool')
    tmpl = min(cand, key=lambda d: (-sum(any(m['disk'] == d['name'] for m in a['members']) for a in hurt), max(p['end'] for p in d['parts'])))
    need = (max(p['end'] for p in tmpl['parts']) + 34) * 512
    used = [d for d in net if any(m['disk'] == d['name'] for a in ar for m in a['members'])]
    new = used[0] if used else next((d for d in net if not d['busy'] and d['bytes'] >= need), None)
    has = bool(new and new['parts'] and not new['mark'])
    r = [step('Is a drive missing?', ', '.join('%s is missing a drive' % a['name'] for a in hurt) + '.' if hurt else 'A network drive is standing in.' if used else 'All arrays are complete, so you do not need this now.', done=True),
         step('Lend a drive on the other machine', 'It needs %s free. On a Synology: SAN Manager, LUN, Create, at least %d GB, with a new target. Set a CHAP password, and allow only this NAS.' % (human(need), need // (1 << 30) + 1), done=bool(new), manual=True),
         step('Connect it', '%s is connected.' % new['model'] if new else 'With the name of that machine.', done=bool(new), op='net.connect'),
         step('Give it the same partitions', 'Layout copied from %s.' % tmpl['bay'], done=has, op='disk.layout' if new else None, params=dict(disk=new['serial'], like=tmpl['serial']) if new else {}, why='' if new else 'Needs the network drive first')]
    for a in hurt:
        n = next((m['dev'].rsplit('p', 1)[-1] for m in a['members'] if m['disk'] == tmpl['name']), '')
        t = next((p['dev'] for p in new['parts'] if str(p['n']) == n and not p['md']), None) if has else None
        r.append(step('Put it into ' + a['name'], 'Everything that was on the missing drive is worked out again and sent over the network.', op='array.join' if t else None, params=dict(array=a['name'], part=t) if t else {}, why='' if t else 'Needs the partitions first'))
    r.append(sync_step(e, [a['name'] for a in ar]))
    r.append(step('When the real drive arrives', 'Put it in the empty bay and use "Replace a drive", with the network drive as the old one. You stay protected the whole time.', done=False, manual=True))
    return r


@wizard('room', 'Volume full: borrow room from another NAS', 'A network drive becomes a folder inside one of your shared folders. Move large, old files there and your volume can breathe. Your pool does not depend on the network.', None, 'net')
def _(e, pick):
    free = [d for d in e['disks'] if d.get('net') and not d['busy'] and not d['parts']]
    have = ops.choices(e, 'net_folders', {})
    return [step('Lend a drive on the other machine', 'On a Synology: SAN Manager, LUN, Create, with a new target. Set a CHAP password, and allow only this NAS.', done=bool(free or have), manual=True),
            step('Connect it', '%s is connected.' % free[0]['model'] if free else 'With the name of that machine.', done=bool(free or have), op='net.connect'),
            step('Turn it into a folder', 'In use: %s.' % ', '.join(x[0] for x in have) if have else 'Choose where it appears.', done=bool(have), op='net.folder' if free else None, params=dict(drive=free[0]['serial']) if free else {}, why='' if free else 'Needs the network drive first'),
            step('Move files there', 'With File Station. Check the copy before you delete anything, and remember it has only one copy unless the other machine is backed up.', manual=True)]


def listing():
    return [dict((k, w[k]) for k in ('name', 'title', 'text', 'pick', 'icon')) for w in W.values()]


def picks(e, kind):
    if kind == 'disk':
        return [[d['serial'], '%s: %s, %s (%s)' % (d['bay'], d['model'], human(d['bytes']), d['role'].lower())] for d in e['disks']]
    if kind == 'pool':
        return [[g, '%s: %s' % (g, ' + '.join('%s %s' % (a['name'], a['level_text']) for a in ar))] for g, ar in pools(e).items() if ar]
    if kind == 'volume':
        return [[v['vg'] + '/' + v['name'], v['mount']] for v in e['volumes'] if v['mount'] and not v['reserved']]
    return []


def show(e, name, pick):
    w = W.get(name)
    if not w:
        raise Fail('Unknown wizard')
    ch = picks(e, w['pick']) if w['pick'] else []
    if w['pick'] and not pick:
        pick = ch[0][0] if ch else ''
    if w['pick'] and not pick:
        raise Fail('There is nothing here to use this on')
    s, nxt = w['fn'](e, pick), True
    for x in s:
        x['next'] = bool(nxt and not x['done'] and not x['manual'] and x['op'] and not x['why'])
        if x['next']:
            nxt = False
    return dict(name=name, title=w['title'], text=w['text'], pick=pick, choices=ch, steps=s)
