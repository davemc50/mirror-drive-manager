"""Paths, command runner with a command log, and small safe JSON stores."""
import collections, fcntl, json, os, re, shlex, subprocess, threading, time

STATE = os.environ.get('MDM_STATE', '/usr/local/etc/mirror-drive-manager')
SOCK = os.environ.get('MDM_SOCK', '/run/mirror-drive-manager.sock')
os.environ['PATH'] = '/usr/syno/bin:/usr/syno/sbin:/usr/local/bin:/usr/local/sbin:/usr/bin:/usr/sbin:/bin:/sbin'
os.environ['LC_ALL'] = 'C'
_lock = threading.RLock()
_ctx = threading.local()
reads = collections.OrderedDict()          # last read-only commands, for the log tab


class Fail(Exception):
    """An error with a message that is fit to show to a person."""


def lab():
    """Lab mode: only loop devices may be changed. Used by the test suite."""
    return os.path.exists(os.path.join(STATE, 'lab'))


def now():
    return time.strftime('%Y-%m-%d %H:%M:%S')


def human(n):
    n = float(n or 0)
    for u in ('B', 'KB', 'MB', 'GB', 'TB'):
        if n < 1000 or u == 'TB':
            return ('%d %s' if u == 'B' or n >= 100 else '%.1f %s' if n >= 10 else '%.2f %s') % (n, u)
        n /= 1000


def span(s):
    s = int(max(0, s))
    if s < 60:
        return 'under a minute' if s > 2 else 'a moment'
    if s < 3600:
        return 'about %d min' % round(s / 60.0)
    if s < 36 * 3600:
        return 'about %.1f hours' % (s / 3600.0)
    return 'about %.1f days' % (s / 86400.0)


def rd(path, default=''):
    try:
        with open(path) as f:
            return f.read().strip()
    except (OSError, UnicodeDecodeError):
        return default


def rdi(path, default=0):
    try:
        return int(rd(path).split()[0])
    except (ValueError, IndexError):
        return default


# ---------------------------------------------------------------- stores
def spath(name):
    return os.path.join(STATE, name)


def load(name, default):
    with _lock:
        for p in (spath(name), spath(name) + '.bak'):
            try:
                with open(p) as f:
                    return json.load(f)
            except (OSError, ValueError):
                continue
        return default


def save(name, data):
    """Write through a temporary file; the previous copy stays as .bak."""
    with _lock:
        os.makedirs(STATE, mode=0o700, exist_ok=True)
        p = spath(name)
        fd = os.open(p + '.new', os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, 'w') as f:
            json.dump(data, f, indent=1, sort_keys=True)
            f.flush()
            os.fsync(f.fileno())
        if os.path.exists(p):
            os.replace(p, p + '.bak')
        os.replace(p + '.new', p)


def append(name, rec, keep=20000):
    with _lock:
        os.makedirs(STATE, mode=0o700, exist_ok=True)
        p = spath(name)
        with open(p, 'a') as f:
            f.write(json.dumps(rec, sort_keys=True) + '\n')
        if os.path.getsize(p) > keep * 400:
            os.replace(p, p + '.1')


def tail(name, n=500, match=None):
    out = []
    for p in (spath(name) + '.1', spath(name)):
        try:
            with open(p) as f:
                for line in f:
                    try:
                        r = json.loads(line)
                    except ValueError:
                        continue
                    if match is None or match(r):
                        out.append(r)
        except OSError:
            pass
    return out[-n:]


# ---------------------------------------------------------------- commands
def set_job(job_id, user=''):
    _ctx.job, _ctx.user = job_id, user


def logcmd(cmd, rc, out, secs, note=''):
    append('commands.jsonl', dict(t=now(), job=getattr(_ctx, 'job', ''), user=getattr(_ctx, 'user', ''),
                                  cmd=cmd, rc=rc, out=out[-3000:], secs=round(secs, 2), note=note))


def quote(argv):
    return ' '.join(shlex.quote(str(a)) for a in argv)


def run(argv, change=False, timeout=120, check=True, stdin=None, note='', ok=(0,)):
    """Run a command. change=True records it in the permanent command log."""
    argv = [str(a) for a in argv]
    t = time.time()
    try:
        p = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT if change else subprocess.PIPE,
                           input=stdin.encode() if stdin is not None else None, timeout=timeout,
                           stdin=None if stdin is not None else subprocess.DEVNULL)
        rc, out = p.returncode, p.stdout.decode('utf-8', 'replace')
        err = '' if change else p.stderr.decode('utf-8', 'replace')
    except FileNotFoundError:
        rc, out, err = 127, '', '%s is not installed on this NAS' % argv[0]
    except subprocess.TimeoutExpired:
        rc, out, err = 124, '', 'no answer after %d seconds' % timeout
    line = quote(argv)
    if change:
        logcmd(line, rc, out or err, time.time() - t, note)
    else:
        with _lock:
            reads.pop(line, None)
            reads[line] = dict(t=now(), cmd=line, rc=rc)
            while len(reads) > 200:
                reads.popitem(last=False)
    if check and rc not in ok:
        raise Fail('%s failed (code %d): %s' % (argv[0], rc, (out + err).strip()[-600:] or 'no message'))
    return rc, out + err if rc else out


def out(*argv, **kw):
    return run(argv, check=False, **kw)[1]


def write_sys(path, value):
    """Write a kernel setting, logged as the shell command that does the same."""
    line, t = 'echo %s > %s' % (shlex.quote(str(value)), path), time.time()
    try:
        fd = os.open(path, os.O_WRONLY)
        try:
            os.write(fd, (str(value) + '\n').encode())
        finally:
            os.close(fd)
    except OSError as e:
        logcmd(line, e.errno or 1, str(e), time.time() - t)
        raise Fail('The kernel refused "%s": %s' % (line, e.strerror))
    logcmd(line, 0, '', time.time() - t)


# ---------------------------------------------------------------- timing memory
TYPICAL = dict(recovery=130e6, check=150e6, reshape=45e6, zerofill=150e6, clone=130e6, trim=20e9, erase=140e6, smart_long=170e6)


def rate(kind, key=''):
    r = load('timings.json', {})
    for k in (kind + '|' + key, kind):
        if k in r and r[k]['n']:
            return r[k]['rate'], r[k]['n']
    return TYPICAL.get(kind, 100e6), 0


def estimate(kind, size, key=''):
    v, n = rate(kind, key)
    return size / v, ('measured on this NAS, %d run%s' % (n, '' if n == 1 else 's')) if n else 'typical speed, not measured here yet'


def learn(kind, size, secs, key=''):
    if secs < 5 or size < 100e6:
        return
    with _lock:
        r = load('timings.json', {})
        for k in {kind + '|' + key, kind}:
            o = r.get(k, dict(rate=0, n=0))
            w = min(o['n'], 4)
            r[k] = dict(rate=(o['rate'] * w + size / secs) / (w + 1), n=o['n'] + 1, last=now())
        save('timings.json', r)
