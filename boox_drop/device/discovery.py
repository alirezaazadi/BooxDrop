"""Find a BOOX Drop server on the local network."""

import socket
from concurrent.futures import ThreadPoolExecutor

from .api import DEFAULT_PORT, BooxDropClient


def local_ipv4_addresses():
    addrs = set()
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))  # no packet is sent; selects the default route
            addrs.add(s.getsockname()[0])
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            addrs.add(info[4][0])
    except OSError:
        pass
    return sorted(a for a in addrs if not a.startswith("127."))


def discover(port=DEFAULT_PORT, timeout=0.5):
    """Scan the local /24 network(s) for a BOOX Drop server. Returns its base URL or None."""
    hosts = []
    for ip in local_ipv4_addresses():
        prefix = ip.rsplit(".", 1)[0]
        hosts += [f"{prefix}.{i}" for i in range(1, 255) if f"{prefix}.{i}" != ip]
    if not hosts:
        return None

    def probe(host):
        try:
            with socket.create_connection((host, port), timeout=timeout):
                pass
        except OSError:
            return None
        url = f"http://{host}:{port}"
        try:
            return url if BooxDropClient(url).ping() else None
        except Exception:
            return None

    with ThreadPoolExecutor(max_workers=64) as pool:
        for url in pool.map(probe, hosts):
            if url:
                return url
    return None
