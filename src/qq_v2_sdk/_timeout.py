"""Provide async timeouts on Python 3.10 and later."""

import sys

if sys.version_info >= (3, 11):
    from asyncio import timeout
else:
    from async_timeout import timeout

__all__ = ("timeout",)
