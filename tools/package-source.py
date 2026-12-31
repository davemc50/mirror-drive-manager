#!/usr/bin/env python3
"""A small package source for DSM's Package Center:  tools/package-source.py [PORT]   serves the newest .spk in dist/.
In DSM: Package Center, Settings, Package Sources, Add, http://THIS-HOST:PORT/"""
import glob, hashlib, http.server, json, os, re, sys, tarfile
D = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'dist')


def newest():
    return max(glob.glob(D + '/*.spk'), key=lambda f: [int(x) for x in re.findall(r'\d+', os.path.basename(f))])


class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        n = int(self.headers.get('Content-Length') or 0)
        self.rfile.read(min(n, 1 << 16))
        base, f = 'http://' + self.headers.get('Host', 'localhost'), newest()
        t = tarfile.open(f)
        if self.path == '/' + os.path.basename(f):
            return self.send(open(f, 'rb').read(), 'application/octet-stream')
        if self.path == '/icon.png':
            return self.send(t.extractfile('PACKAGE_ICON_256.PNG').read(), 'image/png')
        if self.path.split('?')[0] != '/':
            return self.send_error(404)
        i = dict(re.findall(r'^(\w+)="(.*)"$', t.extractfile('INFO').read().decode(), re.M))
        b = open(f, 'rb').read()
        p = dict(package=i['package'], version=i['version'], dname=i['displayname'], desc=i['description'], price=0, download_count=0, recent_download_count=0, link='%s/%s' % (base, os.path.basename(f)), size=len(b), md5=hashlib.md5(b).hexdigest(),
                 thumbnail=[base + '/icon.png'], snapshot=[], qinst=True, qstart=True, qupgrade=True, depsers=None, deppkgs=None, conflictpkgs=None, start=True, maintainer=i['maintainer'], maintainer_url=i['maintainer_url'], distributor='', distributor_url='', changelog='', thirdparty=True, category=0, subcategory=0, type=0, silent_install=True, silent_uninstall=True, silent_upgrade=True, beta=True)
        self.send(json.dumps(dict(packages=[p], keyrings=[])).encode(), 'application/json')
    do_POST = do_GET

    def send(self, b, kind):
        self.send_response(200)
        self.send_header('Content-Type', kind)
        self.send_header('Content-Length', str(len(b)))
        self.end_headers()
        self.wfile.write(b)


if __name__ == '__main__':
    http.server.ThreadingHTTPServer(('', int(sys.argv[1]) if len(sys.argv) > 1 else 8099), H).serve_forever()
