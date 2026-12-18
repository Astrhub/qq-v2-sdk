"""Limit the total time spent traversing QQ result pages."""

import asyncio
from contextlib import asynccontextmanager

from ._timeout import timeout
from .errors import V2Error


@asynccontextmanager
async def page_deadline():
    """Raise a pagination error if traversal takes longer than two minutes."""
    try:
        async with timeout(120):
            yield
    except asyncio.TimeoutError:
        raise V2Error(
            "pagination_incomplete", "Native pagination timed out.", status=504
        ) from None
