"""The root service: runs jobs, remembers drives, and answers requests on a local socket (one JSON line each way)."""
import json, os, pwd, re, signal, socket, socketserver, struct, sys, threading, time, traceback, uuid
from . import __version__, inventory as inv, media, netdrive, ops, wizards
from .util import SOCK, STATE, Fail, append, human, lab, load, now, out, reads, run, save, set_job, spath, tail, write_sys

JOBS, LOCK = {}, threading.RLock()


def package():
    """The package's name and its user: they differ between packagers. Written by tools/stage.sh."""
    try:
        with open(os.path.join(os.path.dirname(os.path.realpath(__file__)), 'PACKAGE')) as f:
            return f.read().split()
    except OSError:
        return ['MirrorDriveManager', 'MirrorDriveManager']


PACKAGE, USER = package()


class Stop(Exception):
    pass


class Job:
    KEYS = ('id', 'op', 'title', 'params', 'user', 'state', 'step', 'steps', 'pct', 'text', 'left', 'result', 'warnings', 'error', 'start', 'end', 'estimate', 'mark', 'after', 'target', 'when')

    def __init__(self, plan, user):
        self.id, self.op, self.title, self.params, self.user = uuid.uuid4().hex[:8], plan.op, plan.title, ops.masked(plan.params), user
        self.state, self.step, self.steps, self.pct, self.text, self.left = 'running', 0, [dict(show=s['show'], desc=s['desc'], state='waiting') for s in plan.steps], 0, 'Starting', plan.secs
        self.when = now()
        self.result, self.warnings, self.error, self.start, self.end, self.estimate, self.mark, self.after = {}, [], '', time.time(), 0, plan.secs, 0, plan.after
        self.target = plan.params.get('disk') or plan.params.get('array') or plan.params.get('volume') or ''
        self.vars, self.plan, self._stop, self._saved, self._tick, self._speed = {}, plan, False, 0, None, None

    def public(self):
        if self._tick:
            t0, secs, text = self._tick
            d = time.time() - t0
            self.pct, self.left, self.text = min(99, round(100 * d / secs, 1)), max(0, secs - d), text
        return {k: getattr(self, k) for k in self.KEYS}

    # used by the steps
    def check(self):
        if self._stop:
            raise Stop()

    def warn(self, w):
        self.warnings.append(w)

    def ticker(self, secs, text):
        self._tick = (time.time(), secs, text) if secs else None

    def progress(self, done, total, text, left=None, mark=0):
        self.pct, self.text = round(100.0 * done / max(1, total), 1), text
        t = time.time()
        if left is None and total > 1000:
            if not self._speed or self._speed[2] != text or done < self._speed[1]:
                self._speed = (t, done, text)
            elif t - self._speed[0] > 2:
                v = (done - self._speed[1]) / (t - self._speed[0])
                left = (total - done) / v if v else None
                self.text = '%s: %s of %s, %s/s' % (text, human(done), human(total), human(v))
        if left is not None:
            self.left = left
        if mark:
            self.mark = mark
        if t - self._saved > 20:
            self._saved = t
            store()

    def run(self):
        set_job(self.id, self.user)
        try:
            for i, s in enumerate(self.plan.steps):
                self.check()
                self.step, self.steps[i]['state'], self.text = i, 'running', s['desc'] or s['show']
                if s['kind'] == 'cmd':
                    self.steps[i]['out'] = run(s['argv'], change=True, timeout=s['timeout'], ok=s['ok'], note=s['desc'])[1][-1500:]
                elif s['kind'] == 'set':
                    write_sys(s['path'], s['value'])
                else:
                    s['fn'](self)
                self.steps[i]['state'] = 'done'
            self.state, self.pct, self.left, self.text = 'done', 100, 0, 'Finished'
        except Stop:
            self.state, self.text = 'stopped', 'Stopped by ' + (self.vars.get('stopper') or 'a user')
            self.steps[self.step]['state'] = 'failed'
        except Fail as e:
            self.state, self.error, self.text = 'failed', str(e), 'Failed at step %d' % (self.step + 1)
            self.steps[self.step]['state'] = 'failed'
        except Exception as e:                                        # a bug or a dying drive: report it, never die
            self.state, self.error, self.text = 'failed', '%s: %s' % (type(e).__name__, e), 'Failed at step %d' % (self.step + 1)
            self.steps[self.step]['state'] = 'failed'
            append('errors.jsonl', dict(t=now(), job=self.id, trace=traceback.format_exc()))
        self._tick, self.end = None, time.time()
        inv.forget()
        try:
            if self.params.get('disk'):
                remember(self.params['disk'], '%s: %s%s' % (self.title, self.state, ' (%s)' % self.error[:200] if self.error else ''), self.user)
            if self.op == 'disk.clone' and not str(self.params.get('to', '/')).startswith('/'):
                remember(self.params['to'], 'Overwritten with a copy of %s: %s' % (self.params['disk'], self.state), self.user)
        finally:
            store()
            set_job('')


def store():
    with LOCK:
        js = sorted(JOBS.values(), key=lambda j: j['start'] if isinstance(j, dict) else j.start)[-300:]
        save('jobs.json', [j if isinstance(j, dict) else j.public() for j in js])


def pub(j):
    return j if isinstance(j, dict) else j.public()


def running():
    return [j for j in JOBS.values() if isinstance(j, Job) and j.state == 'running']


def start(q, user):
    with LOCK:
        plan, fp = ops.make(q['op'], q.get('params') or {})
        if plan.blocked:
            raise Fail(plan.blocked[0])
        if q.get('fingerprint') != fp:
            raise Fail('The drives or arrays have changed since you looked at this plan. Nothing was done. Review it again')
        if plan.confirm == 'yes' and not q.get('confirm') or plan.confirm == 'type' and (q.get('confirm') or '') != plan.word:
            raise Fail('Not confirmed. Type %s to go ahead' % plan.word if plan.confirm == 'type' else 'Not confirmed')
        for j in running():
            both = plan.locks & j.plan.locks
            if both:
                raise Fail('"%s" is still running and uses the same %s. Wait for it, or stop it under Activity' % (j.title, 'arrays' if 'arrays' in both else 'drive'))
        try:
            append('commands.jsonl', dict(t=now(), job='', user=user, cmd='# start: ' + plan.title, rc=0, out='', secs=0, note=''))
            store()
        except OSError as err:                                        # without a log and a job list nothing could be explained or continued
            raise Fail("Nothing was done: the log can not be written (%s). Is DSM's system partition full?" % err.strerror)
        j = Job(plan, user)
        JOBS[j.id] = j
        threading.Thread(target=j.run, daemon=True, name='job-' + j.id).start()
    store()
    return j.public()


# ---------------------------------------------------------------- the drive log
def remember(serial, what, user=''):
    with LOCK:
        h = load('drives.json', {})
        r = h.setdefault(serial, dict(serial=serial, first=now(), events=[]))
        r['events'] = (r['events'] + [dict(t=now(), what=what, user=user)])[-300:]
        save('drives.json', h)


SEEN = {}


def track(e):
    """Record every drive that comes, goes or moves. Returns serials that arrived."""
    new = []
    with LOCK:
        h, ch, here = load('drives.json', {}), False, {}
        for d in e['disks']:
            s = d['serial']
            if d['unsure']:
                continue
            here[s] = d['bay']
            r = h.get(s)
            if r is None:
                r = h[s] = dict(serial=s, first=now(), events=[])
                r['events'].append(dict(t=now(), what='First seen, in ' + d['bay'], user=''))
                ch = True
            elif not r.get('here'):
                r['events'].append(dict(t=now(), what='Back, in ' + d['bay'], user=''))
                ch = True
            elif r.get('bay') != d['bay']:
                r['events'].append(dict(t=now(), what='Moved from %s to %s' % (r.get('bay'), d['bay']), user=''))
                ch = True
            if not r.get('here'):
                new.append(s)
            if d['mark'] and r.get('mark') != d['mark']:
                ch = True
            r.update(model=d['model'], bytes=d['bytes'], firmware=d['firmware'], kind=d['kind'], bay=d['bay'], here=True, mark=d['mark'])
            if time.time() - SEEN.get(s, 0) > 3600:
                r['last'], ch, SEEN[s] = now(), True, time.time()
            if d['health'] != r.get('health', 'normal'):
                r['events'].append(dict(t=now(), what='Health: %s. %s' % (d['health'], d['health_why']), user=''))
                r['health'], ch = d['health'], True
        for s, r in h.items():
            if r.get('here') and s not in here and (s.startswith('LAB-') == lab()):
                r['here'], r['last'], ch = False, now(), True
                r['events'].append(dict(t=now(), what='Gone from ' + str(r.get('bay')), user=''))
        if ch:
            save('drives.json', h)
    return new


STATION = {}


def station(e, new):
    """Wipe station: only drives that arrive while it is on, after a minute's grace, never one that belongs here."""
    s = load('settings.json', {}).get('station') or {}
    if not s.get('until') or time.time() > s['until']:
        STATION.clear()
        return
    known = {ops.uuid_of(a) for a in e['arrays']} if new else set()
    for x in new:
        if x in s.get('known', []):
            continue
        d = inv.find(e['disks'], x, 'Drive')
        if d.get('net'):
            continue                                                # somebody else's disk: never by itself
        if d['busy'] or any(ops.examine(p['dev'])['uuid'] in known - {''} for p in d['parts'] if p['sectors'] > 2):
            remember(x, 'Wipe station: skipped, it belongs to an array on this NAS')
            continue
        if d['mark']:
            remember(x, 'Wipe station: skipped, it is already zero-filled')
            continue
        STATION[x] = time.time() + s.get('grace', 60)
        remember(x, 'Wipe station: will be wiped in %d seconds' % s.get('grace', 60))
    for x, t in list(STATION.items()):
        if not any(d['serial'] == x for d in e['disks']):
            STATION.pop(x)
        elif time.time() > t:
            STATION.pop(x)
            d = inv.find(e['disks'], x, 'Drive')
            q = dict(op='disk.trim' if d['trim'] and not d['lab'] else 'disk.zerofill', params=dict(disk=x, verify='sample'))
            try:
                p, fp = ops.make(q['op'], q['params'])
                start(dict(q, fingerprint=fp, confirm=p.word), 'wipe station')
            except Fail as err:
                remember(x, 'Wipe station: not wiped. %s' % err)


HOME = '/usr/local/lib/mirror-drive-manager'


def orphaned(since):
    """The package was removed in Package Center: it can't clean up as root, so the service does that itself. Drives stay untouched."""
    if not os.path.realpath(__file__).startswith(HOME + '/') or os.path.exists(HOME + '/standalone') or os.path.exists('/var/packages/' + PACKAGE) or running():
        return 0
    since = since or time.time()
    if time.time() - since > 180:
        import subprocess
        subprocess.Popen(['/bin/bash', HOME + '/disable.sh'], start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(60)
    return since


def array_uuid(a):
    return inv.cached('uuid:' + a['name'], tuple(m['dev'] for m in a['members']), 1e9, lambda: ops.uuid_of(a))


def watcher():
    first, gone = True, 0
    while True:
        gone = orphaned(gone)
        try:
            e = inv.everything(light=True)
            new = track(e)
            station(e, [] if first else new)
            first = False
            netdrive.keep(e, any('arrays' in j.plan.locks or 'net' in j.plan.locks for j in running()), array_uuid, ops.examine, remember)
            netdrive.folders()
        except Exception:
            append('errors.jsonl', dict(t=now(), job='watcher', trace=traceback.format_exc()))
        time.sleep(3 if lab() else 15)


# ---------------------------------------------------------------- SMART
KNOWN = {1: 'Read errors the drive corrected itself. Large numbers are normal on Seagate.', 3: 'Time to spin up.', 4: 'How often the motor started.', 5: 'Bad sectors that were replaced with spares. Should be 0. Rising means: replace the drive.', 7: 'Seek errors. Large numbers are normal on Seagate.', 9: 'Hours powered on. 8,760 is one year.', 10: 'Failed spin-ups. Should be 0.', 12: 'How often power was switched on.',
         177: 'SSD wear: starts at 100 and counts down.', 184: 'Errors inside the drive electronics. Should be 0.', 187: 'Reads that failed for good. Should be 0.', 188: 'Commands that timed out. A few come from cabling or power.', 190: 'Air flow temperature.', 191: 'Knocks and vibration.', 192: 'Emergency head parks, for example at a power cut.', 193: 'How often the heads were parked. 300,000 to 600,000 is a usual design limit.', 194: 'Temperature in °C. 25 to 45 is comfortable.', 196: 'Attempts to replace bad sectors.', 197: 'Sectors that could not be read and wait for a rewrite. Should be 0.', 198: 'Sectors that failed the offline test. Should be 0.', 199: 'Errors on the cable or connector, not on the disk. A few old ones are harmless; rising means: reseat the drive.', 231: 'SSD life left.', 241: 'Total written.', 242: 'Total read.'}


def smart(e, name):
    d = inv.find(e['disks'], name, 'Drive')
    if d['lab'] or d.get('net'):
        raise Fail('The health of a network drive is known only to the machine that lends it' if d.get('net') else 'Virtual drives have no SMART')
    t = out('smartctl', *(inv.sat(d) + ['-x', '/dev/' + d['name']]), timeout=60)
    if not re.search(r'SMART (overall-health|Health Status)', t):               # SAS behind an sd name, for instance
        t = out('smartctl', '-x', '/dev/' + d['name'], timeout=60) or t
    return dict(parse_smart(t), disk=d['name'], serial=d['serial'], model=d['model'], bay=d['bay'], raw=t[:60000])


def parse_smart(t):
    r = dict(attrs=[], tests=[], health='unknown', errors=0, info=[])
    m = re.search(r'(?:self-assessment test result|SMART Health Status): *(\w+)', t)
    r['health'] = m.group(1) if m else 'unknown'
    for l in t.splitlines():
        m = re.match(r'^\s*(\d+) ([\w/-]+)\s+(\S{6,7})\s+(\d+)\s+(\d+)\s+(\d+|---)\s+(?:\S+\s+\S+\s+)?(\S+)\s+(\d.*)$', l)
        if m and len(m.group(3)) >= 6:
            i, raw = int(m.group(1)), int(re.match(r'\d+', m.group(8)).group(0))
            v, th = int(m.group(4)), int(m.group(6)) if m.group(6).isdigit() else 0
            lvl = 'bad' if th and v <= th or i in (5, 187, 197, 198, 184, 10) and raw > (0 if i != 5 else 10) else 'warn' if i in (5, 199, 188) and raw else 'ok'
            r['attrs'].append(dict(id=i, name=m.group(2).replace('_', ' '), value=v, worst=int(m.group(5)), limit=th, raw=m.group(8).strip(), level=lvl, tip=KNOWN.get(i, 'Meaning depends on the maker.')))
        m = re.match(r'^# *(\d+)\s+(.+?)\s{2,}(.+?)\s{2,}(\d+)%\s+(\d+)\s+(\S+)', l)
        if m:
            r['tests'].append(dict(kind=m.group(2), result=m.group(3), left=int(m.group(4)), hours=int(m.group(5)), lba=m.group(6)))
        m = re.match(r'^(Critical Warning|Temperature|Available Spare|Percentage Used|Data Units Read|Data Units Written|Power Cycles|Power On Hours|Unsafe Shutdowns|Media and Data Integrity Errors|Error Information Log Entries):\s+(.+)$', l)
        if m and not r['attrs']:
            r['info'].append([m.group(1), m.group(2)])
    m = re.search(r'(?:Device Error Count|ATA Error Count): *(\d+)', t)
    r['errors'] = int(m.group(1)) if m else 0
    m = re.search(r'(\d+)% of test remaining', t)
    r['testing'] = int(m.group(1)) if m else None
    return r


# ---------------------------------------------------------------- requests
def limited(r, n):
    return r[-n:]


def handle(q, user):
    c = q.get('cmd')
    if c == 'hello':
        return dict(version=__version__, lab=lab())
    if c == 'state':
        e = inv.everything()
        e.update(version=__version__, jobs=[pub(j) for j in list(JOBS.values()) if pub(j)['state'] == 'running' or time.time() - pub(j)['end'] < 3600 and pub(j)['end']], restart=ops.need_restart(e), station=station_state())
        return e
    if c == 'actions':
        return ops.catalog(inv.everything(), q['target'], q.get('name', ''))
    if c == 'never':
        return ops.never(q.get('target', ''))
    if c == 'choices':
        e, o = inv.everything(), ops.OPS[q['op']]
        return {x['name']: ops.choices(e, x['source'], q.get('params', {})) for x in o['params'] if 'source' in x}
    if c == 'describe':
        o = ops.OPS.get(q.get('op'))
        if not o:
            raise Fail('Unknown action')
        e = inv.everything()
        return dict({k: o[k] for k in ('name', 'label', 'group', 'target', 'tip', 'danger')}, params=[dict(x, choices=ops.choices(e, x['source'], q.get('params', {}))) if 'source' in x else x for x in o['params']])
    if c == 'ops':
        return [{k: o[k] for k in ('name', 'label', 'group', 'target', 'tip', 'danger', 'params')} for o in ops.OPS.values()]
    if c == 'plan':
        p, fp = ops.make(q['op'], q.get('params') or {})
        return p.public(fp)
    if c == 'run':
        return start(q, user)
    if c == 'jobs':
        return [pub(j) for j in sorted(JOBS.values(), key=lambda j: -pub(j)['start'])][:int(q.get('n', 100))]
    if c == 'job':
        if q['id'] not in JOBS:
            raise Fail('No such job')
        return pub(JOBS[q['id']])
    if c == 'stop':
        j = JOBS.get(q['id'])
        if not isinstance(j, Job) or j.state != 'running':
            raise Fail('That job is not running')
        if j._tick:
            raise Fail('The drive is doing this by itself and can not be stopped')
        j.vars['stopper'], j._stop = user, True
        return dict(ok=True, note='A rebuild that has started goes on by itself: stopping only ends the steps that follow.' if 'arrays' in j.plan.locks else 'Stopping')
    if c == 'log':
        s = (q.get('find') or '').lower()
        r = tail('commands.jsonl', int(q.get('n', 300)), (lambda x: s in (x['cmd'] + x['out'] + x.get('job', '')).lower()) if s else None)
        return dict(changes=r[::-1], reads=[dict(v) for v in list(reads.values())[::-1] if s in v['cmd'].lower()] if q.get('reads') else [])
    if c == 'drives':
        return dict(drives=sorted([r for r in load('drives.json', {}).values() if r['serial'].startswith('LAB-') == lab()], key=lambda r: (not r.get('here'), r.get('last', '')), reverse=False), notes=load('notes.json', {}))
    if c == 'note':
        s, text = str(q['serial']), str(q.get('text', '')).strip()[:1000]
        with LOCK:
            n = load('notes.json', {})
            if q.get('delete') is not None:
                n.get(s, []).pop(int(q['delete']))
            elif text:
                n.setdefault(s, []).append(dict(t=now(), user=user, text=text))
            else:
                raise Fail('The note is empty')
            save('notes.json', n)
        return n.get(s, [])
    if c == 'smart':
        return smart(inv.everything(), q['disk'])
    if c == 'speed':
        return tail('speed.jsonl', 200)[::-1]
    if c == 'wizards':
        return wizards.listing()
    if c == 'wizard':
        return wizards.show(inv.everything(), q['name'], q.get('pick'))
    if c == 'station':
        return station_set(q, user)
    if c == 'timings':
        return load('timings.json', {})
    raise Fail('Unknown request')


def station_state():
    s = load('settings.json', {}).get('station') or {}
    on = bool(s.get('until')) and time.time() < s['until']
    return dict(on=on, until=s.get('until', 0) if on else 0, by=s.get('by', ''), waiting={k: max(0, round(v - time.time())) for k, v in STATION.items()})


def station_set(q, user):
    with LOCK:
        s = load('settings.json', {})
        if q.get('on'):
            if q.get('confirm') != 'WIPE EVERY NEW DRIVE':
                raise Fail('Type WIPE EVERY NEW DRIVE to switch this on')
            h = min(72, max(1, int(q.get('hours', 8))))
            known = [d['serial'] for d in inv.everything()['disks']]
            s['station'] = dict(until=time.time() + h * 3600, by=user, known=known, grace=int(q.get('grace', 60)) if lab() else 60)
        else:
            s['station'] = {}
            STATION.clear()
        if q.get('skip'):
            STATION.pop(q['skip'], None)
        save('settings.json', s)
    append('commands.jsonl', dict(t=now(), job='', user=user, cmd='# wipe station switched %s' % ('on' if q.get('on') else 'off'), rc=0, out='', secs=0, note=''))
    return station_state()


class Handler(socketserver.StreamRequestHandler):
    timeout = 30

    def handle(self):
        try:
            _, uid, _ = struct.unpack('3i', self.connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
            line = self.rfile.readline(1 << 20)
            if not line.strip():
                return                                              # connected and hung up: a probe, not a request
            q = json.loads(line)
            user = 'root' if uid == 0 and not q.get('user') else re.sub(r'[^\w.@\\ -]', '', str(q.get('user', '?')))[:64]
            r = dict(ok=True, data=handle(q, user))
        except Fail as e:
            r = dict(ok=False, error=str(e))
        except (KeyError, ValueError, TypeError) as e:
            r = dict(ok=False, error='The request was not understood (%s: %s)' % (type(e).__name__, e))
            append('errors.jsonl', dict(t=now(), job='request', trace=traceback.format_exc()))
        except Exception as e:
            r = dict(ok=False, error='Unexpected problem: %s' % e)
            append('errors.jsonl', dict(t=now(), job='request', trace=traceback.format_exc()))
        try:
            self.wfile.write(json.dumps(r).encode() + b'\n')
        except OSError:
            pass


class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True
    request_queue_size = 32


def remount():
    for m in load('mounts.json', []):
        if 'net' in m:
            continue                                                # the watcher attaches these once the network is there
        if not os.path.ismount(m['dir']):
            vg = m['dev'].split('/')[2]
            run(['lvm', 'vgchange', '-ay', vg], change=True, check=False)
            if os.path.isdir(m['dir']):
                run(['mount', '-o', 'noatime', m['dev'], m['dir']], change=True, check=False, note='fast folder')


def main():
    if os.geteuid():
        sys.exit('The service must run as root')
    os.makedirs(STATE, mode=0o700, exist_ok=True)
    os.chmod(STATE, 0o700)
    for j in load('jobs.json', []):
        if j['state'] == 'running':
            j.update(state='interrupted', end=time.time(), text='The service or the NAS was restarted', left=0)
        JOBS[j['id']] = j
    store()                                                         # so a continued wipe or copy finds where it stopped
    if os.path.exists(SOCK):
        os.unlink(SOCK)
    old = os.umask(0o177)
    s = Server(SOCK, Handler)
    os.umask(old)
    try:
        g = pwd.getpwnam(USER)
        os.chown(SOCK, g.pw_uid, 0)
    except KeyError:
        pass
    set_job('', 'service')
    threading.Thread(target=remount, daemon=True).start()
    threading.Thread(target=watcher, daemon=True).start()
    signal.signal(signal.SIGTERM, lambda *a: (store(), os._exit(0)))
    s.serve_forever()


if __name__ == '__main__':
    main()
