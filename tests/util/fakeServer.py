import json
import socket
import struct
import threading
import time

import requests


class RecordedRequest:

    def __init__(self, method, path, headers, body):
        self.method = method
        self.path = path
        self.headers = headers
        self.body = body

    def header(self, name):
        return self.headers.get(name.lower())


def respond(status, body="", headers=None):
    def action(conn, request):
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
    def action(conn, request):
        pass

    return action


def reset_connection():
    def action(conn, request):
        conn.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))

    return action


def truncated_body():
    def action(conn, request):
        conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 100\r\nConnection: close\r\n\r\n{\"ok\"")

    return action


def hang(seconds):
    def action(conn, request):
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
            (action or respond(599, "no response queued"))(conn, request)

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


def forward_to(base_url, drop_response=False):
    """Sends the request on to base_url, and returns its response unless drop_response."""

    def action(conn, request):
        headers = {name: value for name, value in request.headers.items() if name not in ("host", "content-length")}
        response = requests.request(request.method, base_url + request.path, headers=headers, data=request.body.encode("utf-8"))
        if not drop_response:
            forwarded_headers = {name: response.headers[name] for name in ("Content-Type", "Idempotency-Key-Status") if name in response.headers}
            respond(response.status_code, response.text, forwarded_headers)(conn, request)

    return action


def unused_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port
