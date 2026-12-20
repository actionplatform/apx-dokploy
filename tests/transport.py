from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any
from unittest import mock

import httpx

REAL_CLIENT = httpx.Client


@contextmanager
def plug(handler: Callable[[httpx.Request], httpx.Response]) -> Iterator[None]:
    def build(*args: Any, **kwargs: Any) -> httpx.Client:
        return REAL_CLIENT(*args, transport=httpx.MockTransport(handler), **kwargs)

    with mock.patch.object(httpx, "Client", build):
        yield
