#!/usr/bin/env python3
"""Tests that need no NAS and no root:  python3 tests/test_unit.py"""
import os, re, subprocess, sys, tempfile, unittest, warnings
warnings.simplefilter('ignore', ResourceWarning)
R = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ['MDM_STATE'] = tempfile.mkdtemp()
sys.path.insert(0, R + '/src/lib')
from mdm import gpt, inventory as inv, media, ops, service, util, wizards
data = lambda n: open(R + '/tests/data/' + n).read()


class Parse(unittest.TestCase):
    def test_smart(self):
        r = service.parse_smart(data('smart-hdd.txt'))
        self.assertEqual(r['health'], 'PASSED')
        a = {x['id']: x for x in r['attrs']}
        self.assertIn(5, a); self.assertIn(194, a); self.assertGreater(len(a), 12)
        self.assertEqual(a[5]['level'], 'ok')
        self.assertTrue(r['tests'] and 'without error' in r['tests'][0]['result'])

    def test_smart_levels(self):
        t = '=== x\nSMART overall-health self-assessment test result: FAILED!\n  5 Reallocated_Sector_Ct   PO--CK   100   100   010    -    88\n197 Current_Pending_Sector  -O--CK   100   100   000    -    3\n199 UDMA_CRC_Error_Count    -O--CK   200   200   000    -    2\n'
        r = service.parse_smart(t)
        self.assertEqual((r['health'], [a['level'] for a in r['attrs']]), ('FAILED', ['bad', 'bad', 'warn']))

    def test_cache(self):
        c = inv.parse_cache('cachedev_0', data('flashcache-table.txt'), data('flashcache-status.txt'))
        self.assertEqual((c['mode'], c['dirty_blocks'], c['total_blocks'], c['stats']['reads'], c['stats']['read_hits']), ('WRITE_BACK', 7834, 15249408, 44928950, 40880704))
        self.assertIsNone(inv.parse_cache('x', '0 1 flashcache-syno conf: ssd dev (none), disk dev (/dev/vg1/volume_1) cache mode(DUMMY)', ''))

    def test_owner(self):
        for d, o in (('sata1p5', 'sata1'), ('sda3', 'sda'), ('nvme0n1p1', 'nvme0n1'), ('loop12p2', 'loop12'), ('sata10', 'sata10'), ('md2', ''), ('sas3p1', 'sas3')):
            self.assertEqual(inv.owner(d), o)


class Maths(unittest.TestCase):
    def test_compare(self):
        self.assertFalse(media.compare([100, 110, 105], [108, 104, 109])['clear'])
        self.assertTrue(media.compare([100, 101, 102], [130, 131, 129])['clear'])
        self.assertIn('A is faster', media.compare([130, 131], [100, 99])['verdict'])
        self.assertFalse(media.compare([100, 100], [102, 102])['clear'], 'under 3% is not worth a verdict')

    def test_estimate_learns(self):
        a = util.estimate('zerofill', 1e12)[0]
        util.learn('zerofill', 1e12, 5000)
        self.assertAlmostEqual(util.estimate('zerofill', 1e12)[0], 5000, delta=2500)
        self.assertGreater(a, 0)


class Table(unittest.TestCase):
    def test_marker(self):
        size = 64 << 20
        f = tempfile.NamedTemporaryFile(delete=False); f.truncate(size); f.close()
        gpt.mark_zerofilled(f.name, size // 512, gpt.zero_text(size))
        h = open(f.name, 'rb').read(512)
        self.assertIn(str(size), gpt.read_mark(h)); self.assertEqual(h[510:512], b'\x55\xaa')
        self.assertEqual([p['name'] for p in gpt.Table(f.name, size // 512).parts()], ['zerofilled'])
        os.unlink(f.name)


class Actions(unittest.TestCase):
    def test_every_action_explains_itself(self):
        for o in ops.OPS.values():
            self.assertGreater(len(o['tip']), 30, o['name'])
            self.assertIn(o['target'], ('disk', 'array', 'volume', 'cache', 'system'))
            for p in o['params']:
                self.assertTrue(p['label'] and p['type'] in ('choice', 'bool', 'text', 'number', 'multi', 'password'), o['name'])

    def test_empty_machine_is_refused_politely(self):
        e = dict(disks=[], arrays=[], volumes=[], caches=[], lvm=dict(pvs=[], vgs=[], lvs=[]), system=dict(boot='x', sync_min=1, sync_max=2, mem_free=1e9), lab=False)
        for n, o in ops.OPS.items():
            if n in ('disk.rescan', 'system.sync_speed', 'dsm.forget'):
                continue
            p, _ = ops.make(n, {o['target']: 'nothing'}, e)
            self.assertTrue(p.blocked, n)

    def test_big_losses_need_a_typed_word(self):
        src = open(R + '/src/lib/mdm/ops.py').read()
        for n in ('zerofill', 'trim', 'secure_erase'):
            body = src[src.index("@op('disk.%s'" % n):]
            self.assertIn("p.ask('type', word_for(d))", body[:body.index('\n@op(', 5)], n)

    def test_wizards_only_use_real_actions(self):
        src = open(R + '/src/lib/mdm/wizards.py').read()
        for n in re.findall(r"'((?:disk|array|volume|ssd|cache|system|dsm)\.[a-z_0-9]+)'", src):
            self.assertIn(n, ops.OPS)


class House(unittest.TestCase):
    def test_no_outside_names_or_addresses(self):
        """A denylist can be given in MDM_DENY (comma separated), so private names never appear in this file."""
        deny = [w for w in os.environ.get('MDM_DENY', '').lower().split(',') if w]
        for f in subprocess.run(['git', '-C', R, 'ls-files', '-co', '--exclude-standard'], stdout=subprocess.PIPE).stdout.decode().split():
            if f.endswith(('.png', 'LICENSE')) or not os.path.isfile(os.path.join(R, f)):
                continue
            t = open(os.path.join(R, f), errors='replace').read().lower()
            self.assertFalse(re.findall(r'\b(?:10|192\.168|172\.(?:1[6-9]|2\d|3[01]))(?:\.\d{1,3}){2,3}\b', t), f)
            for w in deny:
                self.assertIsNone(re.search(r'\b%s' % re.escape(w) + (r'\b' if len(w) < 6 else ''), t), '%s: %s' % (f, w))

    def test_root_runs_nothing_the_package_user_can_change(self):
        for f in ('src/ui/app.js', 'README.md', 'tools/deploy-test.sh'):
            self.assertNotIn('target/enable', open(os.path.join(R, f)).read(), f)
        self.assertIn('sha256sum -c - ', open(R + '/spk/scripts/enable.sh').read())

    def test_enable_refuses_changed_program_files(self):
        """Runs the copy-and-check half of enable.sh on a pretend package, with every path moved into a temporary folder."""
        import shutil, subprocess, tempfile
        t = tempfile.mkdtemp()
        try:
            subprocess.check_call([R + '/tools/stage.sh', t + '/good', t + '/enable.sh', 'some-package', 'sc-some'])
            text = open(t + '/enable.sh').read()
            head = text[:text.index('if [ -S $SOCKET')]
            self.assertNotRegex(head, '@(SUMS|PACKAGE)@.*\n')
            self.assertIn('sha256sum -c', head)
            head = head.replace('"$(id -u)" = 0', '1 = 1').replace('/usr/local', t + '/usr').replace('/run/', t + '/run/').replace('/var/packages', t + '/packages') + 'echo ACCEPTED\n'

            def attempt(change):
                target = t + '/packages/some-package/target'
                shutil.rmtree(target, True)
                shutil.copytree(t + '/good', target)
                open(t + '/head.sh', 'w').write(head)
                change(target)
                p = subprocess.run(['sh', t + '/head.sh'], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
                return p.stdout.decode()

            def link(d):
                os.remove(d + '/lib/mdm/ops.py')
                os.symlink('/etc/hostname', d + '/lib/mdm/ops.py')
            self.assertIn('ACCEPTED', attempt(lambda d: None))
            self.assertEqual(open(t + '/good/lib/mdm/PACKAGE').read(), 'some-package sc-some\n')
            for f in ('index.html', 'window.js', 'app.js'):
                self.assertNotRegex(open(t + '/good/ui/' + f).read(), '@(VERSION|PACKAGE|ENABLE)@')
            for name, change in (('changed', lambda d: open(d + '/lib/mdm/ops.py', 'a').write('#')), ('added', lambda d: open(d + '/lib/mdm/json.py', 'w').write('')),
                                 ('removed', lambda d: os.remove(d + '/lib/mdm/ops.py')), ('linked', link)):
                out = attempt(change)
                self.assertIn('STOP', out, name)
                self.assertNotIn('ACCEPTED', out, name)
                self.assertFalse(os.path.exists(t + '/usr/lib/mirror-drive-manager.new'), name)
        finally:
            shutil.rmtree(t, True)

    def test_page_builds_no_html_from_text(self):
        js = open(R + '/src/ui/app.js').read()
        for bad in ('innerHTML', 'outerHTML', 'insertAdjacentHTML', 'document.write', 'eval('):
            self.assertNotIn(bad, js)


if __name__ == '__main__':
    unittest.main(warnings='ignore')
