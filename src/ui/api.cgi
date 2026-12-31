#!/usr/bin/python3 -I
"""Bridge between the DSM desktop and the root service. Runs as the unprivileged package user.
Lets a request through only if DSM says the session is valid, the CSRF token matches and the user is an administrator."""
import json, os, socket, subprocess, sys
HERE = os.path.dirname(os.path.realpath(__file__))
SOCK = '/run/mirror-drive-manager.sock'
AUTH = '/usr/syno/synoman/webman/authenticate.cgi'


def answer(d, status='200 OK'):
    b = json.dumps(d).encode()
    sys.stdout.buffer.write(('Status: %s\r\nContent-Type: application/json; charset=utf-8\r\nCache-Control: no-store\r\nX-Content-Type-Options: nosniff\r\nContent-Length: %d\r\n\r\n' % (status, len(b))).encode() + b)
    sys.stdout.flush()
    sys.exit(0)


def no(code, error):
    answer(dict(ok=False, code=code, error=error))


def user():
    keep = ('HTTP_COOKIE', 'REMOTE_ADDR', 'QUERY_STRING', 'HTTP_X_SYNO_TOKEN', 'SERVER_ADDR', 'SERVER_PORT', 'HTTP_HOST', 'HTTPS', 'HTTP_X_REAL_IP', 'HTTP_X_FORWARDED_FOR', 'HTTP_X_SYNO_HASH', 'HTTP_USER_AGENT', 'REQUEST_METHOD', 'SCRIPT_NAME', 'REQUEST_URI')
    env = {k: os.environ[k] for k in keep if k in os.environ}
    env.update(PATH='/usr/bin:/bin', REQUEST_METHOD='GET')
    try:
        p = subprocess.run([AUTH], env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return ''
    n = p.stdout.decode('utf-8', 'replace').strip()
    return n if p.returncode == 0 and n and '\n' not in n and not n.startswith('-') else ''


def admin(name):
    p = subprocess.run(['/usr/bin/id', '-G', '--', name], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=dict(PATH='/usr/bin:/bin'))
    if p.returncode:                                                  # DSM's id may not know "--"
        p = subprocess.run(['/usr/bin/id', '-G', name], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=dict(PATH='/usr/bin:/bin'))
    return '101' in p.stdout.decode().split()                         # 101 is DSM's administrators group


def main():
    if os.environ.get('REQUEST_METHOD') != 'POST' or 'application/json' not in os.environ.get('CONTENT_TYPE', ''):
        answer(dict(ok=False, code='method', error='Use POST with JSON'), '405 Method Not Allowed')
    who = user()
    if not who:
        no('login', 'You are signed out. Sign in to DSM again')
    if not admin(who):
        no('admin', 'Only members of the administrators group can use Mirror Drive Manager')
    try:
        n = int(os.environ.get('CONTENT_LENGTH') or 0)
        if not 0 < n < 65536:
            raise ValueError
        q = json.loads(sys.stdin.buffer.read(n).decode())
        q['user'] = who                                               # never taken from the browser
    except (ValueError, TypeError):
        no('bad', 'The request was not understood')
    try:
        mine = open(os.path.join(HERE, 'VERSION')).read().strip()
    except OSError:
        mine = '?'
    s = socket.socket(socket.AF_UNIX)
    s.settimeout(100)
    try:
        s.connect(SOCK)
    except OSError:
        answer(dict(ok=False, code='off', version=mine, error='The service is not enabled yet'))
    try:
        s.sendall(json.dumps(q).encode() + b'\n')
        r = json.loads(s.makefile('rb').readline().decode())
    except (OSError, ValueError):
        no('busy', 'The service gave no answer. Try again in a moment')
    r['ui'] = mine
    answer(r)


main()
