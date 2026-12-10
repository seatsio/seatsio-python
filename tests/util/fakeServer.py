import json
import socket
import struct
import threading
import time


class RecordedRequest:

    def __init__(self, method, path, headers, body):
        self.method = method
        self.path = path
        self.headers = headers
        self.body = body

    def header(self, name):
        return self.headers.get(name.lower())


def respond(status, body="", headers=None):
    def action(conn):
        payload = body.encode("utf-8")
        all_headers = {"Content-Length": str(len(payload)), "Connection": "close"}
        all_headers.update(headers or {})
        head = "HTTP/1.1 " + str(status) + " Status\r\n"
        head += "".join(name + ": " + value + "\r\n" for name, value in all_headers.items())
        conn.sendall(head.encode("utf-8") + b"\r\n" + payload)

    return action


def respond_json(status, body, headers=None):
    all_headers = {"Content-Type": "application/json"}
    all_headers.update(headers or {})
    return respond(status, json.dumps(body), all_headers)


def respond_error(status, code, message="error", headers=None):
    return respond_json(status, {"errors": [{"code": code, "message": message}], "requestId": "aRequestId"}, headers)


def close_without_response():
    def action(conn):
        pass

    return action


def reset_connection():
    def action(conn):
        conn.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))

    return action


def truncated_body():
    def action(conn):
        conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 100\r\nConnection: close\r\n\r\n{\"ok\"")

    return action


def hang(seconds):
    def action(conn):
        time.sleep(seconds)

    return action


class FakeServer:
    """A tiny HTTP server that answers each request with the next queued action, and records what it received."""

    def __init__(self, port=0):
        self.requests = []
        self.actions = []
        self.unexpected_requests = 0
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._socket.bind(("127.0.0.1", port))
        self._socket.listen(16)
        self._socket.settimeout(0.1)
        self.port = self._socket.getsockname()[1]
        self._lock = threading.Lock()
        self._running = True
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    @property
    def url(self):
        return "http://127.0.0.1:" + str(self.port)

    def enqueue(self, action):
        self.actions.append(action)

    def close(self):
        self._running = False
        self._thread.join()
        self._socket.close()

    def _serve(self):
        while self._running:
            try:
                conn, _ = self._socket.accept()
            except socket.timeout:
                continue
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, conn):
        with conn:
            request = self._read_request(conn)
            if request is None:
                return
            with self._lock:
                self.requests.append(request)
                action = self.actions.pop(0) if self.actions else None
                if action is None:
                    self.unexpected_requests += 1
            (action or respond(599, "no response queued"))(conn)

    @staticmethod
    def _read_request(conn):
        conn.settimeout(5)
        data = b""
        while b"\r\n\r\n" not in data:
            chunk = conn.recv(4096)
            if not chunk:
                return None
            data += chunk
        head, body = data.split(b"\r\n\r\n", 1)
        lines = head.decode("utf-8").split("\r\n")
        method, path, _ = lines[0].split(" ", 2)
        headers = {}
        for line in lines[1:]:
            name, value = line.split(":", 1)
            headers[name.strip().lower()] = value.strip()
        length = int(headers.get("content-length", "0"))
        while len(body) < length:
            chunk = conn.recv(4096)
            if not chunk:
                break
            body += chunk
        return RecordedRequest(method, path, headers, body.decode("utf-8"))


def unused_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port
