"""Carries the connections of a test server out of its container (``aegis/sandbox_windows_run.py``).

Both ends of one pipe pair speak the same small protocol: frames of a connection number, a length and the data. Length 0
means that nothing more comes from this end; connection 0 with one byte says that the server inside answers now.

``inside`` runs as a program of its own in the container (handed over with ``python -c``, so nothing has to be readable
there), ``outside`` as a thread of the launcher. What arrives from inside is not trusted: only known connections and
short frames count.
"""
import os
import queue
import socket
import struct
import sys
import threading
import time

HEAD = struct.Struct("<II")
CHUNK = 32768
ABORT = 0xFFFFFFFF  # instead of a length: the other end of this connection is gone
WAITING = 512  # frames of one connection nobody has fetched yet
PATIENCE = 30  # seconds until such a connection is given up


class Link:
    def __init__(self, source, target, opened=None):
        self.source, self.target, self.opened = source, target, opened
        self.lock, self.connections = threading.Lock(), {}

    def send(self, number, data=b"", length=None):
        try:
            with self.lock:
                self.target.write(HEAD.pack(number, len(data) if length is None else length) + data)
                self.target.flush()
        except (OSError, ValueError):
            pass  # the other side has ended, run() notices it

    def attach(self, number, connection):
        """Two threads per connection, so a slow one does not hold up the others."""
        waiting = queue.Queue(WAITING)
        self.connections[number] = waiting, connection
        threading.Thread(target=self._read, args=(number, connection), daemon=True).start()
        threading.Thread(target=self._write, args=(number, connection, waiting), daemon=True).start()

    def _read(self, number, connection):
        try:
            while data := connection.recv(CHUNK):
                self.send(number, data)
        except OSError:
            pass
        self.send(number)

    def _write(self, number, connection, waiting):
        try:
            while data := waiting.get():
                connection.sendall(data)
            connection.shutdown(socket.SHUT_WR)
        except OSError:
            hang_up(connection)
            self.send(number, length=ABORT)
            while waiting.get():
                pass

    def run(self):
        while len(head := self.source.read(HEAD.size)) == HEAD.size:
            number, length = HEAD.unpack(head)
            data = b""
            if length != ABORT:
                if length > CHUNK or len(data := self.source.read(length)) < length:
                    return
                if data and self.opened and number not in self.connections:
                    self.opened(number)
            if number not in self.connections:
                continue
            waiting, connection = self.connections[number]
            if length == ABORT:
                hang_up(connection)
            try:
                waiting.put(data, timeout=PATIENCE)
            except queue.Full:
                hang_up(connection)
                waiting.put(data)
            if not data:
                del self.connections[number]


def hang_up(connection):
    try:
        connection.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass


def outside(source, target, port):
    """Launcher: opens 127.0.0.1:<port> once the server inside answers."""
    if source.read(HEAD.size + 1) != HEAD.pack(0, 1) + b"+":
        return
    link = Link(source, target)
    server = socket.create_server(("127.0.0.1", port))

    def accept():
        number = 0
        while True:
            try:
                connection, _ = server.accept()
            except OSError:
                return  # closed: the helper has ended
            number += 1
            link.attach(number, connection)

    threading.Thread(target=accept, daemon=True).start()
    link.run()
    server.close()


def inside(source, target, port):
    """Container: one connection to the test server for every connection outside."""
    while True:
        try:
            socket.create_connection(("127.0.0.1", port), 2).close()
            break
        except OSError:
            time.sleep(0.1)

    def opened(number):
        try:
            link.attach(number, socket.create_connection(("127.0.0.1", port), 10))
        except OSError:
            link.send(number)

    link = Link(source, target, opened)
    link.send(0, b"+")
    link.run()


if __name__ == "__main__":
    inside(os.fdopen(0, "rb"), os.fdopen(1, "wb"), int(sys.argv[1]))
