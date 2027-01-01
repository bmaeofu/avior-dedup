"""Shared test environment for isolated recording locks."""

import os
import tempfile

os.environ.setdefault(
    "AVIOR_NFO_LOCK_DIR",
    tempfile.mkdtemp(prefix="avior-nfo-locks-"),
)
