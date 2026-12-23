import argparse
import logging
import os
import sqlite3
import sys
from pathlib import Path

from dotenv import load_dotenv
from langchain_core.exceptions import ModelError, OutputParserException
from langchain_openai import ChatOpenAI
from langgraph.checkpoint.sqlite import SqliteSaver
from openai import OpenAIError
from pydantic import ValidationError

from .database import TicketStore
from .graph import build_graph
from .llm_tools import LLMTools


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
    if not os.getenv("OPENAI_API_KEY"):
        parser.error("задайте OPENAI_API_KEY в окружении или в файле .env")

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logger = logging.getLogger(__name__)
    store = TicketStore(args.db)
    try:
        store.initialize()
        model = ChatOpenAI(
            model=os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
            temperature=0,
            max_retries=0,
            http_socket_options=(),
            timeout=30,
        )
        llm = LLMTools(model, store.catalog())
        with SqliteSaver.from_conn_string(str(args.db)) as checkpoint:
            graph = build_graph(store, llm, checkpoint)
            result = graph.invoke(
                {"raw_text": text, "reset_draft": args.new},
                {"configurable": {"thread_id": args.session}, "run_name": "TicketRouter"},
            )
    except (ModelError, OpenAIError, OutputParserException, ValidationError) as exc:
        logger.error("Ошибка разбора заявки через LLM (%s)", type(exc).__name__)
        return 1
    except (OSError, sqlite3.Error, ValueError, KeyError) as exc:
        logger.error("Ошибка обработки заявки (%s): %s", type(exc).__name__, exc)
        return 1
    print(result["response"])
    return 0 if result["valid"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
