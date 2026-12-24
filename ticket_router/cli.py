import argparse
import logging
import os
import sqlite3
import sys
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from langchain_core.exceptions import ModelError, OutputParserException
from langfuse import Langfuse
from langfuse.langchain import CallbackHandler
from langgraph.checkpoint.sqlite import SqliteSaver
from openai import OpenAIError
from pydantic import ValidationError

from .database import TicketStore
from .graph import build_graph
from .llm_tools import LLMTools
from .model import build_chat_model
from .observability import init_tracing, trace_span

logger = logging.getLogger(__name__)
TRACE_NAME = "TicketRouter"


def emit(text: str) -> None:
    """Печатает ответ в консоль, не падая на кодировке без символа рубля."""
    encoding = sys.stdout.encoding or "utf-8"
    print(text.encode(encoding, "replace").decode(encoding, "replace"))


def process_request(
    text: str,
    session: str,
    *,
    reset_draft: bool,
    store: TicketStore,
    llm: LLMTools,
    client: Langfuse | None,
) -> dict[str, Any]:
    """Прогоняет один запрос через граф. Черновик и заявки хранятся в SQLite."""
    state = {"raw_text": text, "reset_draft": reset_draft}
    config = {
        "configurable": {"thread_id": session},
        "run_name": TRACE_NAME,
        "callbacks": [CallbackHandler()] if client is not None else [],
    }
    with SqliteSaver.from_conn_string(str(store.path)) as checkpoint:
        graph = build_graph(store, llm, checkpoint)
        with trace_span(
            TRACE_NAME,
            session_id=session,
            input=state,
            metadata={"thread_id": session},
            client=client,
        ) as span:
            result = graph.invoke(state, config)
            if span is not None:
                span.update(output=result["response"])
            return result


def main() -> int:
    load_dotenv(dotenv_path=Path.cwd() / ".env")
    parser = argparse.ArgumentParser(description="Регистрация заявок компьютерного сервиса")
    parser.add_argument("text", nargs="?", help="текст заявки, либо прочитать его из stdin")
    parser.add_argument("--session", default="default", help="ID диалога для памяти")
    parser.add_argument("--new", action="store_true", help="начать заявку с чистого черновика")
    parser.add_argument("--db", type=Path, default=os.getenv("TICKET_DB", "var/tickets.sqlite3"))
    args = parser.parse_args()
    if args.text is None and sys.stdin.isatty():
        parser.error("передайте текст заявки аргументом или через stdin")
    text = (args.text if args.text is not None else sys.stdin.read()).strip()
    if not text:
        parser.error("текст заявки пуст")
    if not args.session.strip():
        parser.error("ID диалога не может быть пустым")
    if not os.getenv("DEEPSEEK_API_KEY"):
        parser.error("задайте DEEPSEEK_API_KEY в окружении или в файле .env")

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    for noisy in ("httpx", "httpx2"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    client = init_tracing()
    store = TicketStore(args.db)
    try:
        store.initialize()
        llm = LLMTools(build_chat_model(), store.catalog())
        result = process_request(
            text, args.session, reset_draft=args.new, store=store, llm=llm, client=client
        )
    except (ModelError, OpenAIError, OutputParserException, ValidationError) as exc:
        logger.error("Ошибка разбора заявки через LLM (%s)", type(exc).__name__)
        return 1
    except (OSError, sqlite3.Error, ValueError, KeyError) as exc:
        logger.error("Ошибка обработки заявки (%s): %s", type(exc).__name__, exc)
        return 1
    finally:
        if client is not None:
            client.flush()
    emit(result["response"])
    return 0 if result["valid"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
