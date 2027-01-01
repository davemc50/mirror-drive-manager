"""Reads everything the interface shows. Uses /sys and /proc where it can, so refreshing doesn't wake sleeping disks;
anything that has to touch a disk (partition names, LVM labels) is cached until the layout changes."""
import glob, json, os, re, threading, time
from . import gpt
from .util import Fail, lab, load, out, rd, rdi, run

DISK = re.compile(r'^(sata\d+|sas\d+|sd[a-z]+|nvme\d+n\d+|iscsi\d+)$')
_cache, _lock = {}, threading.RLock()
LEVELS = {'raid0': 'RAID 0', 'raid1': 'RAID 1', 'raid5': 'RAID 5', 'raid6': 'RAID 6', 'raid10': 'RAID 10', 'linear': 'JBOD', 'raidF1': 'RAID F1'}


def cached(name, key, ttl, fn):
    with _lock:
        c = _cache.get(name)
        if c and c[0] == key and time.time() - c[1] < ttl:
            return c[2]
        v = fn()
        _cache[name] = (key, time.time(), v)
        return v


def forget():
    with _lock:
        _cache.clear()


def disk_names():
    names = sorted(os.listdir('/sys/block'), key=lambda s: [int(x) if x.isdigit() else x for x in re.split(r'(\d+)', s)])
    if lab():
        return [n for n in names if n.startswith('loop') and 'mdmlab' in rd('/sys/block/%s/loop/backing_file' % n) or n.startswith('dm-') and rd('/sys/block/%s/dm/name' % n).startswith('mdmlab') or labnet(n)]
    return [n for n in names if DISK.match(n)]


def labnet(name):
    from . import netdrive
    return 'mdmlab' in (netdrive.info(name) or {}).get('iqn', '')


def owner(dev):
    """Disk name for a partition or disk name."""
    m = re.match(r'^((?:sata|sas|loop|dm-|iscsi)\d+|nvme\d+n\d+)(?:p\d+)?$', dev) or re.match(r'^(sd[a-z]+)\d*$', dev)
    return m.group(1) if m else ''


def mounts():
    r = {}
    for l in rd('/proc/mounts').splitlines():
        f = l.split()
        if len(f) > 3:
            m = (f[1].replace('\\040', ' '), f[2], f[3].split(',')[0])
            r.setdefault(os.path.realpath(f[0]), []).append(m)
            if f[0].startswith('/dev/mapper/') and os.path.exists(f[0]):      # often a node of its own, not a link to dm-N
                t = '/dev/dm-%d' % os.minor(os.stat(f[0]).st_rdev)
                if t != os.path.realpath(f[0]):
                    r.setdefault(t, []).append(m)
    return r


def table(name, secs):
    from . import netdrive
    n = netdrive.info(name)
    if n and not n['online']:                                  # reading would hang until the time-out
        c = _cache.get('pt:' + name)
        return c[2] if c else dict(kind='none', names={}, mark='')

    def read():
        r = dict(kind='none', names={}, mark='')
        try:
            fd = os.open('/dev/' + name, os.O_RDONLY)
            try:
                s0 = os.pread(fd, 512, 0)
            finally:
                os.close(fd)
            r['mark'] = gpt.read_mark(s0)
            if s0[510:512] == b'\x55\xaa':
                r['kind'] = 'GPT' if s0[450] == 0xEE else 'MBR'
            if r['kind'] == 'GPT':
                for p in gpt.Table('/dev/' + name, secs).parts():
                    r['names'][str(p['n'])] = dict(name=p['name'], raid=p['type'] == str(gpt.LINUX_RAID).upper())
        except (OSError, Fail) as e:
            r['error'] = str(e)
        return r
    key = (secs, rd('/sys/block/%s/device/syno_disk_serial' % name) or netdrive.serial(name), tuple(sorted(glob.glob('/sys/block/%s/%s*' % (name, name)))))
    return cached('pt:' + name, key, 1e9, read)                # no expiry: a timed re-read would keep drives from sleeping


def identify(ds):
    """Every drive needs a name of its own. Some report no serial number, and some cheap ones all report the same."""
    n = {}
    for d in ds:
        n[d['serial']] = n.get(d['serial'], 0) + 1
    for d in ds:
        d['unsure'] = '' if d['serial'] and n[d['serial']] == 1 else 'it reports the same serial number as another drive' if d['serial'] else 'it reports no serial number'
        if d['unsure']:
            d['serial'] = '%s@%s' % (d['serial'] or 'no-serial', d['name'])
    return ds


def disks(md):
    from . import netdrive
    r, mt = [], mounts()
    swaps = [os.path.realpath(l.split()[0]) for l in rd('/proc/swaps').splitlines()[1:]]
    member = {m['dev']: (a, m) for a in md for m in a['members']}
    for n in disk_names():
        s, d = '/sys/block/%s/' % n, '/run/synostorage/disks/%s/' % n
        secs = rdi(s + 'size')
        if not secs:
            continue
        isloop, link = n.startswith(('loop', 'dm-')), os.path.realpath(s + 'device')
        host = re.search(r'/(host\d+)/', link)
        pt = table(n, secs)
        bay = rd(d + 'id')
        x = dict(name=n, bytes=secs * 512, serial=rd(d + 'serial') or rd(s + 'device/syno_disk_serial') or rd(s + 'device/serial'),
                 model=rd(d + 'model') or rd(s + 'device/model'), firmware=rd(d + 'firm') or rd(s + 'device/rev'),
                 temp=rdi(d + 'temperature') or None, host=host.group(1) if host else '', lab=isloop,
                 kind='NVMe' if n.startswith('nvme') else 'HDD' if rd(s + 'queue/rotational') == '1' else 'SSD', table=pt['kind'], mark=pt['mark'],
                 table_error=pt.get('error', ''), trim=rdi(s + 'queue/discard_max_bytes') > 0,
                 queue_depth=rdi(s + 'device/queue_depth'), read_ahead=rdi(s + 'queue/read_ahead_kb'))
        if isloop:
            f = os.path.basename(rd(s + 'loop/backing_file')) or rd(s + 'dm/name').replace('mdmlab_', '')
            x.update(serial='LAB-' + f.split('.')[0].upper(), model='Virtual drive', bay='Lab ' + n[4:], kind='HDD')
        else:
            x['bay'] = bay if not bay.isdigit() else 'Drive ' + bay
        net = netdrive.info(n)
        if net:
            x.update(net=net, kind='Network', bay='Network ' + n[5:], serial=netdrive.serial(n), host='', model='Network drive on ' + (net['host'] or '?'), lab=lab(), temp=None)
        x['bay'] = x['bay'] or n
        flags = {k: rd(d + k) for k in ('smart', 'unc_status', 'reset_fail_status', 'timeout_status', 'predict_status', 'compatibility') if rd(d + k)}
        x['flags'] = flags
        bad = [k for k, v in flags.items() if v in ('critical', 'failing', 'warning', 'danger') and k != 'compatibility']
        x['health'] = 'warning' if bad else 'normal'
        x['health_why'] = '; '.join({'smart': 'SMART reports a problem', 'unc_status': 'unreadable sectors were seen', 'reset_fail_status': 'the drive failed to answer a reset (DSM keeps this record even after the drive recovers)',
                                     'timeout_status': 'the drive timed out', 'predict_status': 'DSM predicts a failure'}[k] for k in bad)
        if net and not net['online']:
            x['health'], x['health_why'] = 'critical', 'the network connection to %s is lost' % (net['host'] or 'the other side')
        ps = []
        for p in glob.glob(s + n + '*'):
            pn = os.path.basename(p)
            num = rdi(p + '/partition')
            if not num:
                continue
            q = dict(dev=pn, n=num, start=rdi(p + '/start'), sectors=rdi(p + '/size'), name=pt['names'].get(str(num), {}).get('name', ''), use='', md='', state='')
            q['end'] = q['start'] + q['sectors'] - 1
            hold = os.listdir(p + '/holders')
            if pn in member:
                a, m = member[pn]
                q.update(md=a['name'], state=m['state'], use=a['role_text'])
            elif hold:
                q['use'] = 'in use by ' + ', '.join(hold)
            elif '/dev/' + pn in mt:
                q['use'] = 'mounted on ' + mt['/dev/' + pn][0][0]
            elif '/dev/' + pn in swaps:
                q['use'] = 'swap'
            if q['sectors'] == 2 or (pt['kind'] == 'MBR' and any(o['start'] > q['start'] and o['end'] <= q['end'] for o in ps)):
                q['use'] = q['use'] or 'extended partition (container)'
            ps.append(q)
        ps.sort(key=lambda q: q['start'])
        x['parts'] = ps
        x['busy'] = sorted({q['md'] or q['use'] for q in ps if q['md'] or (q['use'] and 'container' not in q['use'])})
        if '/dev/' + n in mt:
            x['busy'].append('mounted on ' + mt['/dev/' + n][0][0])
        if n in member:
            x['busy'].append(member[n][0]['name'])
        x['busy'] += [h for h in os.listdir(s + 'holders')]
        x['role'] = 'In use' if x['busy'] else 'Zero-filled' if x['mark'] else 'Blank' if not ps else 'Not in use'
        r.append(x)
    identify(r)
    r.sort(key=lambda x: [int(t) if t.isdigit() else t for t in re.split(r'(\d+)', x['bay'])])
    return r


def progress(md):
    """(percent, seconds left, speed B/s, text) of a running sync, or None."""
    y = '/sys/block/%s/md/' % md
    act = rd(y + 'sync_action')
    if act in ('', 'idle', 'frozen'):
        return None
    c = rd(y + 'sync_completed').split('/')
    if len(c) != 2:
        return dict(action=act, pct=0, left=None, speed=0, waiting=True)
    d, t = int(c[0]), max(1, int(c[1]))
    sp = rdi(y + 'sync_speed') * 1024
    return dict(action=act, pct=round(100.0 * d / t, 2), left=(t - d) * 512 / sp if sp else None, speed=sp, waiting=False)


def arrays():
    r = []
    for s in sorted(glob.glob('/sys/block/md*'), key=lambda p: int(re.sub(r'\D', '', os.path.basename(p)) or 0)):
        y, n = s + '/md/', os.path.basename(s)
        if not os.path.isdir(y) or rd(y + 'array_state') in ('', 'clear', 'inactive'):
            continue
        ms = []
        for d in glob.glob(y + 'dev-*'):
            dev = os.path.basename(os.path.realpath(d + '/block'))
            sl = rd(d + '/slot')
            ms.append(dict(dev=dev, disk=owner(dev), slot=int(sl) if sl.isdigit() else None, state=rd(d + '/state'), errors=rdi(d + '/errors')))
        ms.sort(key=lambda m: (m['slot'] is None, m['slot'] or 0, m['dev']))
        islab = any(m['dev'].startswith('loop') or labnet(m['disk']) for m in ms)
        if islab != lab() and (islab or lab()):
            continue
        lv, meta = rd(y + 'level'), rd(y + 'metadata_version')
        a = dict(name=n, level=lv, level_text=LEVELS.get(lv, lv), disks=rdi(y + 'raid_disks'), degraded=rdi(y + 'degraded'), state=rd(y + 'array_state'),
                 action=rd(y + 'sync_action') or 'idle', bytes=rdi(s + '/size') * 512, component=rdi(y + 'component_size') * 1024, chunk=rdi(y + 'chunk_size'),
                 layout=rd(y + 'layout'), metadata=meta, mismatches=rdi(y + 'mismatch_cnt'), bitmap=rd(y + 'bitmap/location', 'none') not in ('none', ''),
                 stripe_cache=rdi(y + 'stripe_cache_size'), read_ahead=rdi(s + '/queue/read_ahead_kb'), members=ms, progress=progress(n), holders=os.listdir(s + '/holders'), lab=islab,
                 speed_max=rdi(y + 'sync_speed_max'))
        a['role'] = 'system' if n in ('md0', 'md1') and not islab else 'cache' if any(m['dev'].startswith('nvme') for m in ms) else 'data'
        a['role_text'] = {'md0': 'DSM system', 'md1': 'Swap'}.get(n, 'SSD cache or pool' if a['role'] == 'cache' else 'Data') if not islab else 'Data'
        good = len([m for m in ms if m['slot'] is not None and 'in_sync' in m['state']])
        a['in_sync'] = good
        spare = {'raid1': good - 1, 'raid5': 1 - a['degraded'], 'raid6': 2 - a['degraded'], 'raid10': 0 if a['degraded'] else 1, 'raidF1': 1 - a['degraded']}.get(lv, 0)
        a['can_lose'] = max(0, spare)
        a['health'] = 'normal' if not a['degraded'] or (a['role'] == 'system' and good > 1) else 'critical' if a['can_lose'] == 0 else 'warning'
        r.append(a)
    return r


def lvm(md):
    key = (tuple((a['name'], a['bytes'], tuple(m['dev'] for m in a['members'])) for a in md), tuple(sorted(os.listdir('/sys/block'))), rd('/proc/mounts'))

    def read():
        def rows(cmd, cols):
            t = out(cmd, '--noheadings', '--nosuffix', '--units', 'b', '--separator', '|', '-o', ','.join(cols))
            return [dict(zip(cols, [c.strip() for c in l.split('|')])) for l in t.splitlines() if l.count('|') == len(cols) - 1]
        pv = rows('pvs', ['pv_name', 'vg_name', 'pv_size', 'pv_free', 'dev_size', 'pv_uuid', 'pv_pe_count', 'pv_pe_alloc_count'])
        vg = rows('vgs', ['vg_name', 'vg_size', 'vg_free', 'vg_extent_size', 'pv_count', 'lv_count', 'vg_attr', 'vg_uuid'])
        lv = rows('lvs', ['lv_name', 'vg_name', 'lv_size', 'lv_attr', 'lv_uuid'])
        for l in lv:
            l['segments'] = []
            dm = '%s-%s' % (l['vg_name'].replace('-', '--'), l['lv_name'].replace('-', '--'))
            for s in out('dmsetup', 'table', dm).splitlines():
                f = s.split()
                if len(f) >= 5 and f[2] == 'linear':
                    l['segments'].append(dict(start=int(f[0]) * 512, bytes=int(f[1]) * 512, pv=os.path.basename(os.path.realpath('/sys/dev/block/' + f[3])), offset=int(f[4]) * 512))
            l['dm'] = dm
        return dict(pvs=pv, vgs=vg, lvs=lv)
    r = json.loads(json.dumps(cached('lvm', key, 120, read)))
    names = {a['name'] for a in md} | {d + '' for d in disk_names()}
    mine = lambda p: os.path.basename(p) in names or owner(os.path.basename(p)) in names
    r['pvs'] = [p for p in r['pvs'] if mine(p['pv_name'])]
    vgs = {p['vg_name'] for p in r['pvs']}
    r['vgs'] = [v for v in r['vgs'] if v['vg_name'] in vgs]
    r['lvs'] = [v for v in r['lvs'] if v['vg_name'] in vgs]
    return r


def flash(text):
    """Counters of Synology's flashcache from 'dmsetup status'."""
    return {k.strip().replace(' ', '_'): int(v) for k, v in re.findall(r'([a-z][a-z ]*?)\s*\((\d+)\)', text)}


def parse_cache(name, table, status):
    m = re.search(r'ssd dev \(([^)]+)\), disk dev \(([^)]+)\) cache mode\((\w+)\)', table)
    if not m or m.group(1) == 'none':                  # DSM's pass-through layer, no cache
        return None
    c = dict(name=name, ssd=m.group(1), disk=m.group(2), mode=m.group(3), stats=flash(status))
    c.update({k: v for k, v in flash(table).items() if k in ('total_blocks', 'cached_blocks', 'cache_percent', 'dirty_blocks')})
    return c


def caches():
    def read():
        r = []
        for l in out('dmsetup', 'ls', '--target', 'flashcache-syno').splitlines():
            n = l.split()[0] if l.split() else ''
            if not n or n == 'No':
                continue
            t, s = out('dmsetup', 'table', n), out('dmsetup', 'status', n)
            c = parse_cache(n, t, s)
            if not c:
                continue
            base = '/proc/sys/dev/'
            for d in glob.glob(base + 'flashcache*/*+*') + glob.glob(base + 'flashcache_*+*'):
                if os.path.basename(c['disk']) in d:
                    c['sysctl'] = d
                    c['tunables'] = {k: rd(d + '/' + k) for k in ('skip_seq_thresh_kb', 'dirty_thresh_pct', 'reclaim_policy', 'fallow_delay', 'fallow_clean_speed', 'max_clean_ios_total') if rd(d + '/' + k)}
            r.append(c)
        return r
    return [] if lab() else cached('flash', '', 4, read)


def volumes(lv, cs):
    mt, r = mounts(), []
    for l in lv['lvs']:
        dev = '/dev/mapper/' + l['dm']
        c = next((c for c in cs if os.path.realpath(c['disk']) == os.path.realpath(dev)), None)
        top = '/dev/mapper/' + c['name'] if c else dev
        # DSM puts a pass-through device on top of the volume even without a cache
        real = 'dm-%d' % os.minor(os.stat(dev).st_rdev) if os.path.exists(dev) else os.path.basename(os.path.realpath(dev))
        tops = [os.path.realpath(top), '/dev/' + real]
        for h in (os.listdir('/sys/block/%s/holders' % real) if os.path.isdir('/sys/block/%s/holders' % real) else []):
            tops.append('/dev/' + h)
        m = next((mt[t] for t in tops if t in mt), None)
        v = dict(name=l['lv_name'], vg=l['vg_name'], bytes=int(l['lv_size']), dev=dev, segments=l['segments'], cache=c['name'] if c else '', mount='', fs='', used=0, free=0, ro=False)
        if m:
            m = min(m, key=lambda q: len(q[0]))
            v.update(mount=m[0], fs=m[1], ro=m[2] == 'ro', top=next(t for t in tops if t in mt))
            try:
                s = os.statvfs(m[0])
                v.update(size=s.f_blocks * s.f_frsize, free=s.f_bavail * s.f_frsize, used=(s.f_blocks - s.f_bfree) * s.f_frsize)
            except OSError:
                pass
        v['reserved'] = 'reserved' in l['lv_name']
        r.append(v)
    return r


def system():
    u = float(rd('/proc/uptime', '0').split()[0])
    mem = {k: int(v) * 1024 for k, v in re.findall(r'(\w+):\s+(\d+) kB', rd('/proc/meminfo'))}
    ver = dict(re.findall(r'(\w+)="([^"]*)"', rd('/etc.defaults/VERSION')))
    return dict(dsm='DSM %s-%s%s' % (ver.get('productversion', '?'), ver.get('buildnumber', '?'), ' Update ' + ver['smallfixnumber'] if ver.get('smallfixnumber', '0') != '0' else ''),
                model=rd('/proc/sys/kernel/syno_hw_version') or 'NAS', kernel=os.uname().release, uptime=int(u), mem=mem.get('MemTotal', 0), mem_free=mem.get('MemAvailable', 0),
                cpus=os.cpu_count(), load=rd('/proc/loadavg').split()[0], boot=rd('/proc/sys/kernel/random/boot_id'), sync_max=rdi('/proc/sys/dev/raid/speed_limit_max'), sync_min=rdi('/proc/sys/dev/raid/speed_limit_min'))


def everything(light=False):
    """light: only what /sys knows, for the background watcher. Reading LVM labels would keep sleeping drives awake."""
    md = arrays()
    ds, lv, cs = disks(md), dict(pvs=[], vgs=[], lvs=[]) if light else lvm(md), [] if light else caches()
    pv = {os.path.basename(p['pv_name']): p for p in lv['pvs']}
    for a in md:
        p = pv.get(a['name'])
        a['vg'] = p['vg_name'] if p else ''
        a['pv_empty'] = bool(p) and int(p['pv_pe_alloc_count'] or 0) == 0
    return dict(t=time.time(), lab=lab(), system=system(), disks=ds, arrays=md, lvm=lv, volumes=volumes(lv, cs), caches=cs, notes=load('notes.json', {}))


def sat(d):
    """smartctl takes DSM's sataN names for SCSI unless told otherwise."""
    return ['-d', 'sat'] if re.match(r'sata|sd', d['name']) else []


def find(items, name, what):
    for i in items:
        if i['name'] == name or i.get('serial') == name:
            return i
    raise Fail('%s %s is not there any more' % (what, name))
