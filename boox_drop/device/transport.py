"""HTTP plumbing under the device API: requests with wait-and-retry, liveness checks,
streaming multipart bodies. Knows nothing about BOOX Drop endpoints."""

import http.client
import json
import os
import socket
import time
import urllib.error
import urllib.parse
import urllib.request

USER_AGENT = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")


class DeviceUnreachable(Exception):
    pass


class MultipartStream:
    """File-like multipart/form-data body that streams the file instead of loading it."""

    def __init__(self, fields, file_path, filename, boundary, callback=None):
        self.content_type = f"multipart/form-data; boundary={boundary}"
        self.file_size = os.path.getsize(file_path)
        self.sent = 0
        self.callback = callback

        head = []
        for name, value in fields.items():
            head.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n')
        safe_name = filename.replace('"', '\\"')
        head.append(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
                    f'filename="{safe_name}"\r\nContent-Type: application/octet-stream\r\n\r\n')
        self._header = "".join(head).encode("utf-8")
        self._footer = f"\r\n--{boundary}--\r\n".encode("utf-8")
        self.total_size = len(self._header) + self.file_size + len(self._footer)

        self._file = open(file_path, "rb")
        self._chunks = self._iter_chunks()
        self._buf = bytearray()

    def _iter_chunks(self):
        yield self._header
        while True:
            chunk = self._file.read(1 << 16)
            if not chunk:
                break
            self.sent += len(chunk)
            if self.callback:
                self.callback(self.sent, self.file_size)
            yield chunk
        yield self._footer

    def read(self, size=-1):
        if size is None or size < 0:
            size = 1 << 16
        while len(self._buf) < size:
            try:
                self._buf += next(self._chunks)
            except StopIteration:
                break
        out = bytes(self._buf[:size])
        del self._buf[:size]
        return out

    def close(self):
        self._file.close()


class HttpClient:
    """Base URL, proxy-free opener, liveness check and request-with-retry."""

    def __init__(self, base_url, verbose=False, wait_seconds=120):
        self.base_url = base_url.rstrip("/")
        self.verbose = verbose
        self.wait_seconds = wait_seconds
        self.on_log = None     # callable(msg); replaces debug prints
        self.on_status = None  # callable(state, seconds_left); replaces wait prints
        parsed = urllib.parse.urlparse(self.base_url)
        self.host = parsed.hostname
        self.port = parsed.port or 80
        # Bypass system/VPN proxies for LAN traffic.
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def log(self, msg):
        if self.on_log:
            self.on_log(msg)
        elif self.verbose:
            print(f"  [DEBUG] {msg}")

    def tcp_alive(self, timeout=3):
        try:
            with socket.create_connection((self.host, self.port), timeout=timeout):
                return True
        except OSError:
            return False

    def wait_for_device(self, max_wait=None):
        """Poll TCP until the device answers. E-ink devices drop Wi-Fi when the
        screen sleeps, which surfaces as 'Errno 65 No route to host'."""
        max_wait = self.wait_seconds if max_wait is None else max_wait
        deadline = time.time() + max_wait
        waited = False
        while True:
            if self.tcp_alive():
                if waited:
                    self._status("reconnected", 0)
                return True
            if time.time() >= deadline:
                if waited:
                    self._status("gave_up", 0)
                return False
            self._status("still_waiting" if waited else "waiting", deadline - time.time())
            waited = True
            time.sleep(2)

    def _status(self, state, seconds_left):
        if self.on_status:
            self.on_status(state, seconds_left)
            return
        if state == "waiting":
            print(f"\n  Device not reachable (Wi-Fi asleep?). Tap the BOOX screen and keep "
                  f"BOOX Drop open. Retrying for up to {int(seconds_left)}s", end="", flush=True)
        elif state == "still_waiting":
            print(".", end="", flush=True)
        elif state == "reconnected":
            print(" reconnected.")
        else:
            print(" gave up.")

    def request(self, path, data=None, headers=None, method=None, timeout=30, attempts=4, receive=None):
        """Raw request with wait-and-retry on transient network errors.
        `data` may be a callable that builds a fresh body for each attempt."""
        url = self.base_url + path
        last_err = None
        for attempt in range(1, attempts + 1):
            body = data() if callable(data) else data
            req = urllib.request.Request(url, data=body, method=method,
                                         headers={"User-Agent": USER_AGENT, **(headers or {})})
            try:
                with self.opener.open(req, timeout=timeout) as resp:
                    return receive(resp) if receive else resp.read()
            except urllib.error.HTTPError as e:
                detail = e.read().decode("utf-8", "ignore")[:300]
                raise RuntimeError(f"HTTP {e.code} on {method or 'GET'} {path}: {detail}") from None
            except (urllib.error.URLError, OSError, http.client.HTTPException) as e:
                last_err = e
                self.log(f"{method or 'GET'} {path} attempt {attempt}/{attempts} failed: {e}")
                if attempt == attempts or not self.wait_for_device():
                    break
                time.sleep(1)
            finally:
                if hasattr(body, "close"):
                    body.close()
        raise DeviceUnreachable(f"{method or 'GET'} {path}: {last_err}")

    def get_json(self, path, timeout=30, attempts=4):
        return json.loads(self.request(path, timeout=timeout, attempts=attempts))

    def post_json(self, path, payload, timeout=30):
        raw = self.request(path, data=json.dumps(payload).encode("utf-8"),
                           headers={"Content-Type": "application/json"}, method="POST", timeout=timeout)
        return json.loads(raw)
