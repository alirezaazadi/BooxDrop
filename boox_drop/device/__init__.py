"""The API layer: everything that talks to the reader.

- transport   HTTP requests with wait-and-retry, liveness, streaming multipart
- api         BooxDropClient, one method per BOOX Drop endpoint
- discovery   find the device on the LAN
"""

from .api import DEFAULT_PORT, BooxDropClient
from .discovery import discover, local_ipv4_addresses
from .transport import USER_AGENT, DeviceUnreachable, HttpClient, MultipartStream

__all__ = ["DEFAULT_PORT", "USER_AGENT", "BooxDropClient", "DeviceUnreachable", "HttpClient",
           "MultipartStream", "discover", "local_ipv4_addresses"]
