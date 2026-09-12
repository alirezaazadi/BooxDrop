"""The web panel.

- panel    Session and Panel: upload sessions, staging, library browsing and deletion
- server   the HTTP server: static files and JSON routes; `booxdrop web`
- static   the browser side (index.html, app.js, style.css, artwork)
"""

from .panel import NoDevice, Panel, Session
from .server import STATIC_DIR, Handler, add_arguments, run

__all__ = ["STATIC_DIR", "Handler", "NoDevice", "Panel", "Session", "add_arguments", "run"]
