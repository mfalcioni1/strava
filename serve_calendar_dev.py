#!/usr/bin/env python3
"""Dev launcher: same calendar server, with auto-reload on code and static edits."""

import os

os.environ["STRAVA_RELOAD"] = "1"

from webapp.server import serve

if __name__ == "__main__":
    serve()
