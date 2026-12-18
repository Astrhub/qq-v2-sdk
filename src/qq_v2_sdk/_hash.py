"""Fingerprint JSON payloads for operation tracking."""

import hashlib
import json


def digest(value):
    """Hash finite JSON values with sorted keys for reproducible comparisons."""
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()
    ).hexdigest()
