"""A NAS that exists only in memory, so the real engine can run without a Synology, without root and without drives.
It imitates what the engine sees (the inventory) and what its commands do (mdadm, LVM, partitions), and it can break on cue:
  m = Machine('shr'); m.install()           # the engine now works on m
  m.fail_at = (3, 'error')                  # the third change fails;  'dies:sata2' a drive dies there, 'crash' the power goes
m.lost() says whether any array has lost data: the one thing that must never happen because of something the engine did."""
import copy, os, re, sys, threading, time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src/lib'))
from mdm import dsmreg, gpt, inventory as inv, media, netdrive, ops, service, util
TB, MIN = 10 ** 12, {'raid1': lambda n: 1, 'raid5': lambda n: n - 1, 'raid6': lambda n: n - 2, 'raid0': lambda n: n, 'raid10': lambda n: n - 1}
SYS = [(2048, 4982528), (4982784, 4194304)]


class Crash(BaseException):
    pass


class Machine:
    def __init__(self, layout='shr', rate=0):
        self.disks, self.arrays, self.vgs, self.vols, self.labels, self.cmds = {}, {}, {}, [], {}, []
        self.fail_at, self.n, self.rate, self.sync, self.lock, self.boot, self.extra = None, 0, rate, {}, threading.RLock(), 'sim', []
        getattr(self, 'up_' + layout)()

    # ------------------------------------------------------------ building
    def disk(self, name, tb, parts=(), serial='', **kw):
        secs = int(tb * TB) // 512
        d = dict(name=name, secs=secs, serial=serial or 'SIM-%s' % name.upper(), parts={}, mark='', dead=False, kind='HDD', model='Example %g TB' % tb, bay='Drive %d' % (len(self.disks) + 1), net=None)
        d.update(kw)
        self.disks[name] = d
        for n, (s, z) in parts:
            d['parts'][n] = dict(start=s, secs=z)
        return d

    def data(self, *ends):
        """The DSM layout: system, swap, then one data partition up to each given size in TB."""
        r, s = [(1, SYS[0]), (2, SYS[1])], 9453280
        for i, e in enumerate(ends):
            z = int(e * TB) // 512 - s - 2048
            r.append((5 + i, (s, z)))
            s += z + 16
        return r

    def md(self, name, level, parts, bitmap=True, **kw):
        a = dict(name=name, level=level, n=len(parts), slots=list(parts), spares=[], faulty=[], bitmap=bitmap, uuid='%08x:sim:sim:%s' % (len(self.arrays) + 1, name), size=min(self.part(p)['secs'] for p in parts if p) * 512, layout='2', metadata='1.2', mism=0, stripe=4096, lost=False)
        a.update(kw)
        self.arrays[name] = a
        for p in parts:
            if p:
                self.labels[p] = a['uuid']

    def base(self, drives):
        self.md('md0', 'raid1', [gpt.pname(d, 1) for d in drives], False, metadata='0.90')
        self.md('md1', 'raid1', [gpt.pname(d, 2) for d in drives], False, metadata='0.90')

    def pool(self, *mds, top=None):
        self.vgs['vg1'] = dict(pvs={m: self.bytes(self.arrays[m]) for m in mds}, ext=4 << 20)
        seg, at = [], 0
        for m in mds if top is None else mds[:top]:
            z = self.bytes(self.arrays[m])
            seg.append(dict(start=at, bytes=z, pv=m, offset=0))
            at += z
        self.vols.append(dict(name='volume_1', vg='vg1', segments=seg, mount='/volume1', fs='btrfs', used=int(at * .3), highest=int(self.bytes(self.arrays[mds[0]]) * .5)))

    def up_shr(self):
        """Two 8 TB and two 4 TB drives with a mirrored tail, and a blank 8 TB."""
        for i, t in enumerate((8, 8, 4, 4)):
            self.disk('sata%d' % (i + 1), t, self.data(4, 8) if t == 8 else self.data(4))
        self.disk('sata5', 8)
        self.base(['sata1', 'sata2', 'sata3', 'sata4'])
        self.md('md2', 'raid5', ['sata%dp5' % i for i in (1, 2, 3, 4)])
        self.md('md3', 'raid1', ['sata1p6', 'sata2p6'])
        self.pool('md2', 'md3')

    def up_two(self):
        """Four equal drives with two stacked arrays, the second one empty, and a blank drive."""
        for i in range(1, 5):
            self.disk('sata%d' % i, 8, self.data(4, 8))
        self.disk('sata5', 8)
        self.base(['sata%d' % i for i in range(1, 5)])
        self.md('md2', 'raid5', ['sata%dp5' % i for i in range(1, 5)])
        self.md('md3', 'raid5', ['sata%dp6' % i for i in range(1, 5)])
        self.pool('md2', 'md3', top=1)

    def up_raid6(self):
        for i in range(1, 6):
            self.disk('sata%d' % i, 8, self.data(8))
        self.disk('sata6', 8)
        self.base(['sata%d' % i for i in range(1, 6)])
        self.md('md2', 'raid6', ['sata%dp5' % i for i in range(1, 6)], layout='18')
        self.pool('md2')

    def up_plain(self):
        """RAID 5 on three drives, one spare drive with the right partitions, one blank."""
        for i in range(1, 5):
            self.disk('sata%d' % i, 4, self.data(4))
        self.disk('sata5', 4)
        self.base(['sata1', 'sata2', 'sata3'])
        self.md('md2', 'raid5', ['sata%dp5' % i for i in (1, 2, 3)])
        self.pool('md2')

    def up_degraded(self):
        """A drive died. A network drive is connected."""
        self.up_plain()
        self.kill('sata3')
        self.disks.pop('sata3')
        self.disks.pop('sata4')
        for a in self.arrays.values():
            a['faulty'] = []
        self.disk('iscsi1', 5, kind='Network', bay='Network 1', model='Network drive on backup-nas', net=dict(iqn='iqn.2000-01.com.example:spare', host='backup-nas', port='3260', sid='1', online=True))

    def up_mirror(self):
        for i in (1, 2, 3):
            self.disk('sata%d' % i, 4, self.data(4))
        self.base(['sata1', 'sata2'])
        self.md('md2', 'raid1', ['sata1p5', 'sata2p5'])
        self.pool('md2')

    def up_empty(self):
        self.disk('sata1', 4)

    def up_odd(self):
        """Everything that is rare but real: no serial, two drives with one serial, MBR, sdX and SAS names, a foreign array label, a damaged table, NVMe, a level we don't know, a pool without a volume."""
        self.disk('sda', 4, self.data(4), table='MBR')
        self.disk('sdb', 4, self.data(4), table='MBR')
        self.disk('sas3', 4, self.data(4), serial=' ')
        self.disk('sata4', 4, serial='SAME')
        self.disk('sata5', 4, serial='SAME')
        self.disk('sata6', 4, self.data(4), table='none', table_error='the partition table is damaged')
        self.disk('nvme0n1', 1, [(1, (2048, 10 ** 9))], kind='NVMe', bay='M.2 Drive 1')
        self.base(['sda', 'sdb'])
        self.md('md2', 'linear', ['sda5', 'sdb5'], False)
        self.md('md4', 'raidF1', ['sas3p5', 'nvme0n1p1'], False)
        self.labels['sata6p5'] = 'foreign:array'
        self.vgs['vg9'] = dict(pvs={'md2': 10 ** 12}, ext=4 << 20)

    # ------------------------------------------------------------ what md would know
    def part(self, dev):
        o = inv.owner(dev)
        return self.disks[o]['parts'][int(re.search(r'(\d+)$', dev).group(1))]

    def good(self, a):
        """Members that hold complete data."""
        return [p for i, p in enumerate(a['slots']) if p and (a['name'], p) not in self.sync and not self.gone(p)]

    def gone(self, dev):
        d = self.disks.get(inv.owner(dev))
        return not d or d['dead']

    def need(self, a):
        # while RAID 5 becomes RAID 6 the old parity still counts
        return MIN.get(a['level'], lambda n: n)(a['n'])

    def bytes(self, a):
        k = {'raid1': 1, 'raid5': a['n'] - 1, 'raid6': a['n'] - 2, 'raid10': a['n'] // 2}.get(a['level'], a['n'])
        return a['size'] * k

    def check(self):
        for a in self.arrays.values():
            if len(self.good(a)) < self.need(a):
                a['lost'] = True

    def lost(self):
        self.check()
        return [a['name'] for a in self.arrays.values() if a['lost']]

    def kill(self, name):
        """A drive dies: md throws it out of everything."""
        self.disks[name]['dead'] = True
        for a in self.arrays.values():
            for i, p in enumerate(a['slots']):
                if p and inv.owner(p) == name:
                    a['slots'][i] = None
                    a['faulty'].append(p)
                    self.sync.pop((a['name'], p), None)
            a['spares'] = [p for p in a['spares'] if inv.owner(p) != name]
        self.check()
        self.settle()

    def settle(self):
        """Spares go to work; finished syncs end."""
        t = time.time()
        for k in [k for k, v in self.sync.items() if t >= v[1]]:
            v = self.sync.pop(k)
            if len(v) > 2:
                a = self.arrays[k[0]]
                a['slots'][a['slots'].index(k[1])] = k[1]
                a['faulty'].append(v[2])
        for a in self.arrays.values():
            while a['spares'] and None in a['slots']:
                p = a['spares'].pop(0)
                a['slots'][a['slots'].index(None)] = p
                self.sync[(a['name'], p)] = (t, t + self.secs(a['size']))
        if not self.rate and self.sync:
            self.settle_now()

    def settle_now(self):
        for k in list(self.sync):
            self.sync[k] = (0, 0) + self.sync[k][2:]
        self.settle()

    def secs(self, size):
        return size / self.rate if self.rate else 0

    # ------------------------------------------------------------ inventory
    def e(self, light=False):
        with self.lock:
            self.settle()
            return copy.deepcopy(self._e())

    def _e(self):
        ar, t = [], time.time()
        for a in self.arrays.values():
            ms = [dict(dev=p, disk=inv.owner(p), slot=i, state='in_sync' if (a['name'], p) not in self.sync else 'spare', errors=0) for i, p in enumerate(a['slots']) if p]
            ms += [dict(dev=p, disk=inv.owner(p), slot=None, state=s, errors=0) for l, s in ((a['spares'], 'spare'), (a['faulty'], 'faulty')) for p in l]
            sy = [v for k, v in self.sync.items() if k[0] == a['name']]
            deg = sum(1 for p in a['slots'] if not p or (a['name'], p) in self.sync and len(self.sync[(a['name'], p)]) < 3)
            sysrole = a['name'] in ('md0', 'md1')
            good = len([m for m in ms if m['slot'] is not None and m['state'] == 'in_sync'])
            lose = max(0, {'raid1': good - 1, 'raid5': 1 - deg, 'raid6': 2 - deg, 'raidF1': 1 - deg}.get(a['level'], 0))
            pg = None
            if sy:
                s0, s1 = sy[0][:2]
                pg = dict(action='recovery', pct=round(min(99.9, 100 * (t - s0) / max(.001, s1 - s0)), 1), left=max(0, s1 - t), speed=self.rate, waiting=False)
            pv = next((g for g in self.vgs if a['name'] in self.vgs[g]['pvs']), '')
            used = sum(s['bytes'] for v in self.vols for s in v['segments'] if s['pv'] == a['name'])
            ar.append(dict(name=a['name'], level=a['level'], level_text=inv.LEVELS.get(a['level'], a['level']), disks=a['n'], degraded=deg, state='clean', action='recovery' if sy else 'idle', bytes=self.bytes(a), component=a['size'], chunk=65536, layout=a['layout'],
                           metadata=a['metadata'], mismatches=a['mism'], bitmap=a['bitmap'], stripe_cache=a['stripe'] if a['level'] in ('raid5', 'raid6') else 0, read_ahead=768, members=ms, progress=pg, holders=['dm-1'] if pv else [], lab=False, speed_max=200000, role='system' if sysrole else 'cache' if any(m['dev'].startswith('nvme') for m in ms) else 'data',
                           role_text={'md0': 'DSM system', 'md1': 'Swap'}.get(a['name'], 'Data'), in_sync=good, can_lose=lose, health='normal' if not deg or sysrole and good > 1 else 'critical' if not lose else 'warning', vg=pv, pv_empty=bool(pv) and not used))
        own = {m['dev']: (a, m) for a in ar for m in a['members']}
        ds = []
        for d in self.disks.values():
            if d['dead']:
                continue
            ps = [dict(dev=gpt.pname(d['name'], n), n=n, start=p['start'], sectors=p['secs'], end=p['start'] + p['secs'] - 1, name='', use='', md='', state='') for n, p in sorted(d['parts'].items())]
            for p in ps:
                if p['dev'] in own:
                    a, m = own[p['dev']]
                    p.update(md=a['name'], state=m['state'], use=a['role_text'])
            busy = sorted({p['md'] for p in ps if p['md']}) + [x[1] for x in self.extra if x[0] == d['name']]
            on = not d['net'] or d['net']['online']
            ds.append(dict(name=d['name'], bytes=d['secs'] * 512, serial=d['serial'].strip(), model=d['model'], firmware='1.0', temp=None if d['net'] else 33, host='host%d' % (list(self.disks).index(d['name'])), lab=False, kind=d['kind'], table=d.get('table', 'GPT' if ps else 'none'), mark=d['mark'], table_error=d.get('table_error', ''), trim=False, queue_depth=31,
                           read_ahead=128, bay=d['bay'], flags={}, health='normal' if on else 'critical', health_why='' if on else 'the network connection is lost', parts=ps, busy=busy, role='In use' if busy else 'Zero-filled' if d['mark'] else 'Blank' if not ps else 'Not in use', **(dict(net=dict(d['net'])) if d['net'] else {})))
        inv.identify(ds)
        pvs, vgs = [], []
        for g, x in self.vgs.items():
            tot = al = 0
            for m, z in x['pvs'].items():
                u = sum(s['bytes'] for v in self.vols if v['vg'] == g for s in v['segments'] if s['pv'] == m)
                pvs.append(dict(pv_name='/dev/' + m, vg_name=g, pv_size=str(z), pv_free=str(z - u), dev_size=str(self.bytes(self.arrays[m])), pv_uuid=m, pv_pe_count=str(z // x['ext']), pv_pe_alloc_count=str(u // x['ext'])))
                tot, al = tot + z, al + u
            vgs.append(dict(vg_name=g, vg_size=str(tot), vg_free=str(tot - al), vg_extent_size=str(x['ext']), pv_count=str(len(x['pvs'])), lv_count='1', vg_attr='wz--n-', vg_uuid=g))
        vo = []
        for v in self.vols:
            z = sum(s['bytes'] for s in v['segments'])
            vo.append(dict(name=v['name'], vg=v['vg'], bytes=z, dev='/dev/mapper/%s-%s' % (v['vg'], v['name']), segments=v['segments'], cache='', mount=v['mount'], fs=v['fs'], used=v['used'], free=z - v['used'], size=z, ro=bool(self.lost()), reserved=False))
        return dict(t=t, lab=False, system=dict(dsm='DSM (simulated)', model='Sandbox NAS', kernel='4.4.302+', uptime=3600, mem=4e9, mem_free=2e9, cpus=4, load='0.1', boot=self.boot, sync_max=200000, sync_min=10000), disks=ds, arrays=ar, lvm=dict(pvs=pvs, vgs=vgs, lvs=[]), volumes=vo, caches=[], notes=util.load('notes.json', {}))

    # ------------------------------------------------------------ commands
    def change(self, text):
        """Every change passes here: count it, and break if told to."""
        self.cmds.append(text)
        self.n += 1
        if self.fail_at and self.n == self.fail_at[0]:
            how = self.fail_at[1]
            if how == 'crash':
                raise Crash()
            if how.startswith('dies:'):
                self.kill(how[5:])
            else:
                return 'simulated failure'
        return ''

    def run(self, argv, change=False, timeout=0, check=True, stdin=None, note='', ok=(0,)):
        argv = [str(x) for x in argv]
        with self.lock:
            err = self.change(' '.join(argv)) if change else ''
            try:
                o = err or self.do(argv) or ''
                rc = 1 if err else 0
            except (KeyError, ValueError, AssertionError, StopIteration) as x:
                rc, o = 1, 'refused: %s %s' % (type(x).__name__, x)
            self.check()
        if change:
            util.logcmd(util.quote(argv), rc, o, 0, note)
        if rc and check:
            raise util.Fail('%s failed (code %d): %s' % (argv[0], rc, o))
        return rc, o

    def do(self, v):
        c, dev = v[0], lambda s: s.replace('/dev/', '')
        if c == 'mdadm':
            if v[1] == '--zero-superblock':
                p = dev(v[2])
                assert not any(p in a['slots'] + a['spares'] for a in self.arrays.values()), 'busy'
                self.labels.pop(p, None)
            elif v[1] == '--stop':
                n = dev(v[2])
                assert not any(n in g['pvs'] for g in self.vgs.values()), 'in use'
                self.arrays.pop(n)
            elif v[1] == '--create':
                n = dev(v[2])
                ps = [dev(x) for x in v if re.match(r'/dev/.*\d$', x)][1:]
                o = dict(x[2:].split('=') for x in v if x.startswith('--') and '=' in x)
                self.md(n, 'raid' + o['level'], ps, False)
            elif v[1] == '--grow':
                a, o = self.arrays[dev(v[2])], dict(x[2:].split('=') for x in v[3:])
                if 'bitmap' in o:
                    a['bitmap'] = o['bitmap'] == 'internal'
                if o.get('size') == 'max':
                    a['size'] = min(self.part(p)['secs'] for p in a['slots']) * 512
                if 'level' in o and a['level'] == 'raid1':
                    a['level'] = 'raid5'
                if 'level' in o and o['level'] == '6':
                    assert a['spares'] and not a['bitmap'], 'needs a spare and no bitmap'
                    a.update(level='raid6', layout='18', n=a['n'] + 1)
                    a['slots'].append(None)
                elif 'raid-devices' in o:
                    k = int(o['raid-devices'])
                    assert k > a['n'] and len(a['spares']) >= k - a['n'], 'no spare'
                    a['slots'] += [None] * (k - a['n'])
                    if a['level'] != 'raid1':                       # a reshape moves data, it does not run without the new drive
                        a['slots'][-1] = a['spares'].pop(0)
                    a['n'] = k
            elif v[1].startswith('/dev/md'):
                a, i = self.arrays[dev(v[1])], 2
                while i < len(v):
                    f, p = v[i], dev(v[i + 1]) if i + 1 < len(v) else ''
                    if f == '--write-mostly':
                        i += 1
                        continue
                    if f == '--fail':
                        k = a['slots'].index(p)
                        a['slots'][k] = None
                        self.sync.pop((a['name'], p), None)
                        a['faulty'].append(p)
                    elif f == '--remove':
                        (a['faulty'] if p in a['faulty'] else a['spares']).remove(p)
                    elif f in ('--add', '--re-add'):
                        if p == '--write-mostly':
                            p, i = dev(v[i + 2]), i + 1
                        assert not self.gone(p) and self.part(p)['secs'] * 512 >= a['size'], 'too small or gone'
                        assert not any(p in x['slots'] + x['spares'] + x['faulty'] for x in self.arrays.values()), 'busy'
                        assert f == '--add' or self.labels.get(p) == a['uuid'] and a['bitmap'], 'not possible'
                        self.labels[p] = a['uuid']
                        a['spares'].append(p)
                    elif f == '--replace':
                        q = dev(v[i + 3])
                        a['spares'].remove(q)
                        k = a['slots'].index(p)
                        a['slots'][k] = q                            # the old one stays readable until the copy is done
                        t = time.time()
                        if self.rate:
                            self.sync[(a['name'], q)] = (t, t + self.secs(a['size']), p)
                        else:
                            a['faulty'].append(p)
                        i += 2
                    i += 2
            elif v[1] == '--examine':
                u = self.labels.get(dev(v[2]), '')
                return 'Array UUID : %s\n' % u if u else ''
            elif v[1] == '--detail':
                return 'UUID : %s\n' % self.arrays[dev(v[2])]['uuid']
            self.settle()
        elif c == 'vgreduce':
            assert not any(s['pv'] == dev(v[2]) for x in self.vols for s in x['segments']), 'in use'
            self.vgs[v[1]]['pvs'].pop(dev(v[2]))
        elif c == 'pvresize':
            g = next(g for g in self.vgs.values() if dev(v[1]) in g['pvs'])
            g['pvs'][dev(v[1])] = self.bytes(self.arrays[dev(v[1])])
        elif c == 'btrfs' and v[2] == 'resize':
            x = next(x for x in self.vols if x['mount'] == v[4])
            x['fssize'] = None if v[3] == 'max' else int(v[3])
        elif c == 'lvm' and v[1] == 'lvreduce':
            x = self.vols[0]
            new = int(v[4]) * self.vgs[x['vg']]['ext']
            if (x.get('fssize') or 1 << 62) > new or x['highest'] > new:
                self.arrays[x['segments'][0]['pv']]['lost'] = True    # cut off a file system: the worst thing there is
            x['segments'] = x['segments'][:1]
        elif c == 'parted':
            d = self.disks[dev(v[2])]
            d['parts'], d['mark'] = {1: dict(start=2048, secs=d['secs'] - 8192)}, ''
        elif c in ('pvs', 'vgs'):
            g = self._e()['lvm']['vgs']
            return g[0]['vg_free'] if g and 'vg_free' in v else ''
        return ''

    def sys(self, path, value):
        with self.lock:
            e = self.change('echo %s > %s' % (value, path))
            util.logcmd('echo %s > %s' % (value, path), 1 if e else 0, e, 0)
            if e:
                raise util.Fail('Could not write %s' % path)
            m = re.match(r'/sys/block/(md\d+)/md/stripe_cache_size', path)
            if m:
                self.arrays[m.group(1)]['stripe'] = int(value)

    # ------------------------------------------------------------ steps that are code, not commands
    def step(self, op, q, text):
        """What a built-in step does to the model; None: let the real code run."""
        g = lambda k: next(d for d in self.disks.values() if q.get(k) in (d['serial'], d['name']) and q.get(k))
        if text.startswith('watch '):
            return None

        def note(job):
            with self.lock:
                e = self.change(text)
                util.logcmd('# ' + text, 1 if e else 0, e, 0)
                if e:
                    raise util.Fail(e)

        def layout(job):
            note(job)
            g('disk').update(parts=copy.deepcopy(g('like')['parts']), mark='')

        def wipe(job):
            d = g('disk')
            for i in range(20 if self.rate else 1):
                job.check()
                time.sleep(.5 if self.rate else 0)
                job.progress(i * d['secs'] * 512 // 20, d['secs'] * 512, 'Writing zeros (pass 1 of 1)')
            note(job)
            d.update(parts={}, mark='%s UTC; %d zero bytes written; method: zero fill (simulated)' % (util.now(), d['secs'] * 512))

        def eject(job):
            note(job)
            self.disks.pop(g('disk')['name'])

        def absorb(job):
            note(job)
            k = job.vars.get('k', 0)
            job.vars['k'] = k + 1
            if k:                                                  # the first one only makes a folder
                a = self.arrays[q['array']]
                d, n = self.disks[inv.owner(a['slots'][k - 1])], int(re.search(r'(\d+)$', a['slots'][k - 1]).group(1))
                x = d['parts'].pop(n + 1)
                d['parts'][n]['secs'] = x['start'] + x['secs'] - d['parts'][n]['start']

        def grow(job):
            note(job)
            x = next(x for x in self.vols if x['vg'] + '/' + x['name'] == q['volume'])
            at, x['segments'] = 0, []
            for m, z in self.vgs[x['vg']]['pvs'].items():
                x['segments'].append(dict(start=at, bytes=z, pv=m, offset=0))
                at += z

        def connect(job):
            note(job)
            k = 1 + sum(1 for d in self.disks if d.startswith('iscsi'))
            self.disk('iscsi%d' % k, 9, kind='Network', bay='Network %d' % k, model='Network drive on ' + q['host'], net=dict(iqn=q.get('iqn') or 'iqn.2000-01.com.example:demo', host=q['host'], port='3260', sid=str(k), online=True))

        def speed(job):
            time.sleep(2 if self.rate else 0)
            r = dict(kind='volume', volume=q.get('volume'), t=util.now(), results=dict(seqwrite=410.0, seqread=520.0, syncwrite=22.0, randread=800.0, mixed=300.0))
            job.result.update(r)
            util.append('speed.jsonl', r)
        if op == 'array.create' and text.startswith('mdadm') or op in ('array.join', 'disk.repower') and 're-add' in text or op == 'volume.off_tail' or text.startswith('# note: restart'):
            return None
        return {'disk.layout': layout, 'disk.zerofill': wipe, 'disk.eject': eject, 'net.disconnect': eject, 'array.absorb': absorb, 'volume.expand': grow, 'net.connect': connect, 'volume.speed': speed}.get(op, note)

    def progress(self, name):
        with self.lock:
            self.settle()
            return next((a['progress'] for a in self._e()['arrays'] if a['name'] == name), None)

    # ------------------------------------------------------------ plug in
    def install(self):
        m = self

        class Plan(REAL['Plan']):
            def do(s, fn, show, desc=''):
                REAL['Plan'].do(s, m.step(s.op, s.params, show) or fn, show, desc)

        class Clock:
            """Tests don't wait; the sandbox does."""
            sleep = staticmethod(lambda s: time.sleep(min(s, .5) if m.rate else 0))

            def __getattr__(s, k):
                return getattr(time, k)
        out = lambda *a, **k: m.run(a, check=False)[1]
        ops.Plan, ops.time = Plan, Clock()
        for mod in (ops, service, netdrive, dsmreg, inv):
            mod.run, mod.out = m.run, out
            if hasattr(mod, 'write_sys'):
                mod.write_sys = m.sys
        inv.everything, inv.progress, inv.forget = m.e, m.progress, lambda: None
        inv.disk_names = lambda: [d for d in m.disks if not m.disks[d]['dead']]
        ops.rdi = lambda p, default=0: next((a['degraded'] for a in m._e()['arrays'] if p == '/sys/block/%s/md/degraded' % a['name']), default)
        ops.highest = lambda dev: m.vols[0]['highest']
        ops.lab = service.lab = lambda: False
        gpt.merge_check = lambda *a: None
        media.erase_info = lambda n: (False, False, False, 0, False)
        netdrive.address, netdrive.offered, netdrive.keep, netdrive.folders = lambda h, p: None if re.match(r'^[A-Za-z0-9.-]+$', h) else (_ for _ in ()).throw(util.Fail('Type the name or address of the NAS or server that lends the drive')), lambda h, p: ['iqn.2000-01.com.example:demo'], lambda *a: None, lambda: None
        dsmreg.ghosts, dsmreg.clean = lambda: [], lambda: []
        service.JOBS.clear()
        return self


REAL = dict(Plan=ops.Plan)
LAYOUTS = [k[3:] for k in dir(Machine) if k.startswith('up_')]
