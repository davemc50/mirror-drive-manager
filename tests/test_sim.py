#!/usr/bin/env python3
"""The real engine on a simulated NAS. No Synology, no root, a few seconds:  python3 tests/test_sim.py
Every action is run once as it should be, then again with each of its steps broken: the command fails, each drive in turn dies, or the power goes.
The rule: from a healthy start, one failure never loses data, and the app always says honestly what happened."""
import os, sys, tempfile, unittest, warnings
os.environ['MDM_STATE'] = tempfile.mkdtemp()
warnings.simplefilter('ignore', ResourceWarning)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sim
from mdm import netdrive, ops, service, util, wizards

CASES = [  # layout, action, values, one more failure may lose data (the plan must then say so)
    ('plain', 'array.to_raid6', dict(array='md2', part='sata4p5')),
    ('plain', 'array.widen', dict(array='md2', part='sata4p5')),
    ('plain', 'array.replace', dict(array='md2', member='sata1p5', part='sata4p5')),
    ('plain', 'array.join', dict(array='md2', part='sata4p5')),
    ('plain', 'array.remove', dict(array='md2', member='sata2p5'), True),
    ('plain', 'disk.release', dict(disk='SIM-SATA2'), True),
    ('plain', 'disk.eject', dict(disk='SIM-SATA2'), True),
    ('plain', 'disk.layout', dict(disk='SIM-SATA5', like='SIM-SATA1')),
    ('plain', 'disk.zerofill', dict(disk='SIM-SATA5')),
    ('plain', 'array.bitmap_off', dict(array='md2')),
    ('plain', 'array.tune', dict(array='md2', stripe='8192')),
    ('plain', 'array.check', dict(array='md2')),
    ('mirror', 'array.mirror', dict(array='md2', part='sata3p5')),
    ('mirror', 'array.to_raid5', dict(array='md2', part='sata3p5')),
    ('raid6', 'disk.eject', dict(disk='SIM-SATA3')),
    ('raid6', 'array.remove', dict(array='md2', member='sata2p5')),
    ('shr', 'volume.off_tail', dict(volume='vg1/volume_1')),
    ('two', 'array.drop', dict(array='md3')),
    ('two', 'volume.expand', dict(volume='vg1/volume_1')),
    ('degraded', 'disk.layout', dict(disk='SIM-ISCSI1', like='SIM-SATA1')),
    ('degraded', 'net.disconnect', dict(disk='SIM-ISCSI1')),
]


def go(m, name, q):
    """Plan, confirm and run in this thread. Returns the job, or the plan if it is refused."""
    p, fp = ops.make(name, q)
    if p.blocked:
        return p
    j = service.Job(p, 'test')
    service.JOBS[j.id] = j
    try:
        j.run()
    except sim.Crash:
        pass
    return j


def look(t, m, where):
    """Whatever state the NAS is in: every menu, plan and wizard must open."""
    e = m.e()
    for target, names in (('disk', [d['serial'] for d in e['disks']]), ('array', [a['name'] for a in e['arrays']]), ('volume', [v['vg'] + '/' + v['name'] for v in e['volumes']]), ('system', [''])):
        for n in names:
            for a in ops.catalog(e, target, n):
                t.assertTrue(a['label'], where)
    for w, x in wizards.W.items():
        for pick in [c[0] for c in wizards.picks(e, x['pick'])] if x['pick'] else [None]:
            try:
                wizards.show(e, w, pick)
            except util.Fail:
                pass
    ops.fingerprint(e)


class Steps(unittest.TestCase):
    def setUp(self):
        for f in ('restart.json', 'jobs.json'):
            if os.path.exists(util.spath(f)):
                os.unlink(util.spath(f))

    def test_everything_works(self):
        for c in CASES:
            with self.subTest(c[1], layout=c[0]):
                self.setUp()
                m = sim.Machine(c[0]).install()
                j = go(m, c[1], c[2])
                self.assertEqual(getattr(j, 'state', 'refused'), 'done', getattr(j, 'error', '') or getattr(j, 'blocked', ''))
                self.assertEqual(m.lost(), [])
                look(self, m, c[1])

    def test_every_step_broken(self):
        runs = 0
        for c in CASES:
            m = sim.Machine(c[0]).install()
            go(m, c[1], c[2])
            steps, drives = m.n, [d for d in sim.Machine(c[0]).disks if d.startswith('sata')]
            for k in range(1, steps + 1):
                for how in ['error', 'crash'] + ['dies:' + d for d in drives]:
                    with self.subTest(c[1], layout=c[0], step=k, how=how):
                        runs += 1
                        self.setUp()
                        m = sim.Machine(c[0]).install()
                        p = ops.make(c[1], c[2])[0]
                        m.fail_at = (k, how)
                        j = go(m, c[1], c[2])
                        if how == 'error':
                            self.assertIn(j.state, ('failed', 'done'))
                            self.assertTrue(j.error or j.warnings or j.state == 'done')
                            if j.state == 'done':            # a step that may fail must be made good by a later one
                                self.assertTrue(m.n > k or j.warnings, 'a failed step was passed over in silence')
                        if how == 'crash':
                            self.assertEqual(j.state, 'running')       # what is on disk; the next start turns it into "interrupted"
                        hurt = 'dies:' in how and (c[0] == 'degraded' or len(c) > 3)
                        if hurt and m.lost():
                            self.assertTrue(any('no protection' in w for w in p.warnings) and p.confirm == 'type' or c[0] == 'degraded', 'the plan did not say that protection is gone')
                        else:
                            self.assertEqual(m.lost(), [])
                        m.fail_at = None
                        look(self, m, '%s step %d %s' % (c[1], k, how))
        self.assertGreater(runs, 300)
        print('   %d broken runs' % runs)


class Odd(unittest.TestCase):
    def test_every_machine_opens(self):
        for l in sim.LAYOUTS:
            m = sim.Machine(l).install()
            look(self, m, l)
            for d in list(m.disks):                              # and after any one drive has died
                m = sim.Machine(l).install()
                m.kill(d)
                look(self, m, l + ' without ' + d)

    def test_used_drives_can_not_be_destroyed(self):
        """On every machine, in every state: no plan that wipes, overwrites or partitions a drive that is in use."""
        for l in sim.LAYOUTS:
            m = sim.Machine(l).install()
            e = m.e()
            for d in [d for d in e['disks'] if d['busy']]:
                for o, q in (('disk.zerofill', {}), ('disk.trim', {}), ('disk.secure_erase', {}), ('disk.layout', dict(like=e['disks'][0]['serial'])), ('disk.clear_label', {}), ('array.create', dict(level='0', drives=[d['serial'], e['disks'][-1]['serial']]))):
                    if o in ops.OPS:
                        self.assertTrue(ops.make(o, dict(q, disk=d['serial']))[0].blocked, '%s %s %s' % (l, o, d['serial']))

    def test_drives_without_an_identity(self):
        sim.Machine('odd').install()
        for d in ('sas3', 'sata4', 'sata5', 'SAME@sata5'):
            self.assertIn('told apart', ' '.join(ops.make('disk.zerofill', dict(disk=d))[0].blocked), d)
        self.assertTrue(ops.make('disk.zerofill', dict(disk='SAME'))[0].blocked)

    def test_last_copy_is_sacred(self):
        m = sim.Machine('plain').install()
        m.kill('sata1')
        for o, q in (('array.remove', dict(array='md2', member='sata2p5')), ('disk.eject', dict(disk='SIM-SATA2')), ('disk.release', dict(disk='SIM-SATA2')), ('disk.repower', dict(disk='SIM-SATA2'))):
            self.assertTrue(ops.make(o, q)[0].blocked, o)


class Network(unittest.TestCase):
    def test_rescue_from_start_to_end(self):
        """The wizard alone leads from a dead drive to a complete array."""
        m = sim.Machine('degraded').install()
        for _ in range(6):
            s = next((s for s in wizards.show(m.e(), 'lend', 'vg1')['steps'] if s['next']), None)
            if not s:
                break
            j = go(m, s['op'], s['params'])
            self.assertEqual(getattr(j, 'state', j.blocked if hasattr(j, 'blocked') else ''), 'done')
        a = m.arrays['md2']
        self.assertEqual((a['slots'].count(None), a['bitmap']), (0, True))
        self.assertIn('iscsi1p5', a['slots'])
        m.kill('iscsi1')
        self.assertEqual(m.lost(), [], 'losing the network drive costs nothing')

    def test_never_permanent_never_too_many(self):
        m = sim.Machine('plain').install()
        net = lambda k: dict(iqn='iqn.x:%d' % k, host='other', port='3260', sid=str(k), online=True)
        for k in (1, 2):
            m.disk('iscsi%d' % k, 5, m.data(4), kind='Network', bay='Network %d' % k, net=net(k))
        why = lambda o, **q: ' '.join(ops.make(o, dict(q, array=q.get('array', 'md2')))[0].blocked)
        self.assertIn('permanent', why('array.widen', part='iscsi1p5'))
        self.assertIn('depend on the network', why('array.join', array='md0', part='iscsi1p1'))
        self.assertEqual(go(m, 'array.replace', dict(array='md2', member='sata3p5', part='iscsi1p5')).state, 'done')
        self.assertIn('more drives than it can stand', why('array.replace', member='sata1p5', part='iscsi2p5'))
        for o in ('disk.eject', 'disk.repower', 'disk.smart_long', 'disk.secure_erase'):
            self.assertTrue(ops.make(o, dict(disk='SIM-ISCSI2'))[0].blocked, o)
        self.assertIn('folder instead', str(ops.make('array.create', dict(level='1', drives=['SIM-ISCSI2', 'SIM-SATA5']))[0].blocked))

    def test_password_is_never_kept(self):
        m = sim.Machine('plain').install()
        q = dict(host='other', user='me', password='verysecret123')
        p, fp = ops.make('net.connect', q)
        self.assertFalse(p.blocked, p.blocked)
        self.assertNotIn('verysecret', str(p.public(fp)))
        j = go(m, 'net.connect', q)
        self.assertEqual(j.state, 'done')
        for f in os.listdir(util.STATE):
            if os.path.isfile(util.spath(f)):
                self.assertNotIn('verysecret', open(util.spath(f)).read(), f)


class Stale(unittest.TestCase):
    def test_plan_is_refused_when_a_drive_dies_after_reading_it(self):
        m = sim.Machine('plain').install()
        q = dict(op='array.to_raid6', params=dict(array='md2', part='sata4p5'))
        p, fp = ops.make(q['op'], q['params'])
        m.kill('sata2')
        with self.assertRaises(util.Fail):
            service.start(dict(q, fingerprint=fp, confirm='CONVERT'), 'test')
        self.assertEqual(m.n, 0, 'nothing was changed')


if __name__ == '__main__':
    unittest.main(warnings='ignore')
