import atexit
import json
import os
import shutil
import socket
import ssl
import struct
import subprocess
import tempfile
import threading
import time

import requests

TLS_DIRECTORY = tempfile.mkdtemp(prefix="seatsio-fake-server-tls-")
atexit.register(shutil.rmtree, TLS_DIRECTORY, True)
TLS_CERTIFICATE = os.path.join(TLS_DIRECTORY, "cert.pem")
TLS_KEY = os.path.join(TLS_DIRECTORY, "key.pem")


def ensure_tls_certificate():
    if os.path.exists(TLS_CERTIFICATE):
        return
    subprocess.run([
        "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
        "-keyout", TLS_KEY, "-out", TLS_CERTIFICATE, "-days", "1",
        "-subj", "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1",
    ], check=True, capture_output=True)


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


def undecodable_body():
    return respond(200, "this is not gzip", {"Content-Type": "application/json", "Content-Encoding": "gzip"})


def conflicting_content_length():
    def action(conn, request):
        conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 2\r\nContent-Length: 3\r\nConnection: close\r\n\r\n{}")

    return action


def bad_tls_record():
    def action(conn, request):
        with socket.socket(fileno=os.dup(conn.fileno())) as raw:
            raw.sendall(b"\x17\x03\x03\x00\x20" + os.urandom(32))

    return action


def stall_mid_body(seconds):
    def action(conn, request):
        conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 20\r\nConnection: close\r\n\r\n{\"ok\"")
        time.sleep(seconds)

    return action


def hang(seconds):
    def action(conn, request):
        time.sleep(seconds)

    return action


class FakeServer:
    def __init__(self, port=0, tls=False):
        self.requests = []
        self._tls_context = self._server_tls_context() if tls else None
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
        return ("https" if self._tls_context else "http") + "://127.0.0.1:" + str(self.port)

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

    @staticmethod
    def _server_tls_context():
        ensure_tls_certificate()
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(TLS_CERTIFICATE, TLS_KEY)
        return context

    def _handle(self, conn):
        if self._tls_context:
            try:
                conn = self._tls_context.wrap_socket(conn, server_side=True)
            except (ssl.SSLError, OSError):
                conn.close()
                return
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


class SilentServer:
    def __init__(self):
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._socket.bind(("127.0.0.1", 0))
        self._socket.listen(16)
        self.url = "https://127.0.0.1:" + str(self._socket.getsockname()[1])

    def close(self):
        self._socket.close()
