import logging
import os
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from langfuse import Langfuse, propagate_attributes

logger = logging.getLogger(__name__)


def init_tracing() -> Langfuse | None:
    """Возвращает клиент Langfuse, если заданы ключи проекта и трассировка не отключена.

    Без ключей возвращается `None`: приложение работает как обычно, а спаны не создаются.
    """
    public_key = os.getenv("LANGFUSE_PUBLIC_KEY")
    secret_key = os.getenv("LANGFUSE_SECRET_KEY")
    enabled = os.getenv("LANGFUSE_TRACING_ENABLED", "true").strip().lower()
    if not public_key or not secret_key or enabled in {"0", "false", "no"}:
        return None
    client = Langfuse(public_key=public_key, secret_key=secret_key)
    logger.info("tracing=langfuse enabled")
    return client


@contextmanager
def trace_span(
    name: str,
    *,
    session_id: str,
    input: Any = None,
    metadata: dict[str, Any] | None = None,
    client: Langfuse | None = None,
) -> Iterator[Any]:
    """Открывает корневой спан запроса и переносит `session_id` на всю трассу.

    Атрибуты трассы (`trace_name`, `session_id`) выставляются только на активном
    спане, поэтому `propagate_attributes` вызывается внутри открытого спана.
    """
    if client is None:
        yield None
        return
    with client.start_as_current_observation(
        name=name, as_type="agent", input=input, metadata=metadata
    ) as span:
        with propagate_attributes(trace_name=name, session_id=session_id):
            yield span
