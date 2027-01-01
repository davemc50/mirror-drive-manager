#!/usr/bin/env python3
"""Try the app without a Synology: the real interface and the real engine on a NAS that exists only in memory.
    python3 tools/sandbox.py [layout] [port]        then open http://localhost:8098/
Nothing here can touch a real drive. Extra buttons at the bottom make drives fail, pull the network or add a drive.
It listens on this computer only."""
import http.server, json, os, sys, tempfile, threading, time
R = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ['MDM_STATE'] = tempfile.mkdtemp(prefix='mdm-sandbox-')
sys.path[:0] = [R + '/tests', R + '/src/lib']
import sim
from mdm import service, util
LAYOUT, PORT = (sys.argv[1:] + ['shr'])[0], int((sys.argv[2:] + ['8098'])[0])
RATE = 8e12 / 60                                          # an 8 TB rebuild takes a minute here
if LAYOUT not in sim.LAYOUTS:
    sys.exit('Layouts: ' + ', '.join(sim.LAYOUTS))
M = sim.Machine(LAYOUT, RATE).install()
TYPES = {'.js': 'text/javascript', '.css': 'text/css', '.html': 'text/html; charset=utf-8', '.png': 'image/png', '.svg': 'image/svg+xml'}
BAR = """'use strict';
(async () => {
  const bar = document.createElement('div'); bar.id = 'sandbox';
  bar.style.cssText = 'position:fixed;left:200px;right:0;bottom:0;padding:6px 14px;background:#fff6e0;border-top:1px solid #e8cf8f;display:flex;gap:8px;align-items:center;flex-wrap:wrap;z-index:5';
  const go = async q => { await fetch('sandbox', { method: 'POST', body: JSON.stringify(q) }); location.reload(); };
  const s = await (await fetch('sandbox', { method: 'POST', body: '{}' })).json();
  const b = (t, q) => { const x = document.createElement('button'); x.className = 'b s'; x.textContent = t; x.onclick = () => go(q); return x; };
  const sel = document.createElement('select'); sel.style.width = 'auto'; s.layouts.forEach(l => { const o = document.createElement('option'); o.textContent = l; o.selected = l === s.layout; sel.append(o); }); sel.onchange = () => go({ layout: sel.value });
  bar.append('Sandbox, nothing is real. NAS:', sel, ...s.disks.map(d => b('Kill ' + d, { kill: d })), b('Add a drive', { add: 1 }), b('Finish syncing', { finish: 1 }), b('Restart', { restart: 1 }));
  document.body.append(bar);
})();
"""


class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, body, kind='application/json', code=200):
        self.send_response(code)
        self.send_header('Content-Type', kind)
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(body if isinstance(body, bytes) else json.dumps(body).encode())

    def local(self):
        """Other web pages must not be able to talk to this through the browser."""
        o, h = self.headers.get('Origin'), self.headers.get('Host', '')
        return h.split(':')[0] in ('localhost', '127.0.0.1') and o in (None, 'http://' + h)

    def do_GET(self):
        p = self.path.split('?')[0].lstrip('/') or 'index.html'
        f = os.path.realpath(os.path.join(R, 'src/ui', p))
        if p == 'favicon.ico':
            return self.send(b'', 'image/x-icon')
        if p == 'sandbox.js':
            return self.send(BAR.encode(), 'text/javascript')
        if not f.startswith(R + '/src/ui/') or not os.path.isfile(f) or os.path.splitext(f)[1] not in TYPES:
            return self.send(b'not found', 'text/plain', 404)
        b = open(f, 'rb').read()
        if p == 'index.html':
            b = b.replace(b'</body>', b'<script src="sandbox.js"></script></body>')
        self.send(b, TYPES[os.path.splitext(f)[1]])

    def do_POST(self):
        global M, LAYOUT
        if not self.local():
            return self.send(dict(ok=False, error='local use only'), code=403)
        q = json.loads(self.rfile.read(min(1 << 20, int(self.headers.get('Content-Length', 0)))) or b'{}')
        if self.path.startswith('/sandbox'):
            if q.get('layout') in sim.LAYOUTS:
                LAYOUT = q['layout']
                M = sim.Machine(LAYOUT, RATE).install()
            with M.lock:
                if q.get('kill') in M.disks:
                    M.kill(q['kill'])
                if q.get('add'):
                    k = next(i for i in range(1, 99) if 'sata%d' % i not in M.disks)
                    M.disk('sata%d' % k, 8, serial='SIM-NEW%d' % int(time.time() % 1e5), bay='Drive %d' % k)
                if q.get('finish'):
                    M.settle_now()
                if q.get('restart'):
                    M.boot = str(time.time())
                return self.send(dict(layouts=sim.LAYOUTS, layout=LAYOUT, disks=[d for d in M.disks if not M.disks[d]['dead']]))
        try:
            r = dict(ok=True, data=service.handle(q, 'sandbox'))
        except util.Fail as e:
            r = dict(ok=False, error=str(e))
        except Exception as e:
            r = dict(ok=False, error='%s: %s' % (type(e).__name__, e))
            import traceback
            traceback.print_exc()
        self.send(r)


def watch():
    while True:
        try:
            service.track(M.e(light=True))
        except Exception as e:
            print('watcher:', e)
        time.sleep(3)


if __name__ == '__main__':
    threading.Thread(target=watch, daemon=True).start()
    print('Sandbox NAS "%s" on http://localhost:%d/   (Ctrl-C ends it)' % (LAYOUT, PORT), flush=True)
    http.server.ThreadingHTTPServer(('127.0.0.1', PORT), H).serve_forever()
