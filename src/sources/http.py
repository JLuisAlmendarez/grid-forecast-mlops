"""GET con reintentos, compartido por las dos fuentes."""

import logging
import time
from collections.abc import Callable, Mapping, Sequence
from typing import Any

import httpx

log = logging.getLogger(__name__)

ATTEMPTS = 4
RETRY_STATUS = frozenset({429, 500, 502, 503, 504})


class SourceError(RuntimeError):
    """La fuente no respondió o respondió algo que no se puede usar."""


def get_json(
    client: httpx.Client,
    url: str,
    params: Sequence[tuple[str, str]],
    headers: Mapping[str, str] | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    reason = ""
    for attempt in range(ATTEMPTS):
        if attempt:
            sleep(2.0**attempt)
        try:
            response = client.get(url, params=httpx.QueryParams(tuple(params)), headers=headers)
        except httpx.TransportError as error:
            reason = type(error).__name__
        else:
            if response.is_success:
                try:
                    return response.json()
                except ValueError as error:
                    raise SourceError(f"{url}: la respuesta no es JSON") from error
            reason = f"HTTP {response.status_code}"
            if response.status_code not in RETRY_STATUS:
                break
        log.warning("falló la petición", extra={"url": url, "reason": reason, "attempt": attempt})
    raise SourceError(f"{url}: {reason}")
