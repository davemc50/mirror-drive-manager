#!/usr/bin/python3
"""A network cable the tests can pull: relay.py LISTEN_PORT TARGET_HOST TARGET_PORT. Freeze it with SIGSTOP, heal it with SIGCONT, cut it with SIGKILL."""
import socket, sys, threading


def pump(a, b):
    try:
        while True:
            d = a.recv(262144)
            if not d:
                break
            b.sendall(d)
    except OSError:
        pass
    for x in (a, b):
        try:
            x.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass


srv = socket.socket()
srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
srv.bind(('127.0.0.1', int(sys.argv[1])))
srv.listen(8)
while True:
    c, _ = srv.accept()
    try:
        t = socket.create_connection((sys.argv[2], int(sys.argv[3])), 5)
    except OSError:
        c.close()
        continue
    for p in ((c, t), (t, c)):
        threading.Thread(target=pump, args=p, daemon=True).start()
