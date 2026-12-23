import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import httpx
from langchain_openai import ChatOpenAI
from langgraph.checkpoint.sqlite import SqliteSaver
from langsmith import Client, tracing_context

from ticket_router.database import TicketStore
from ticket_router.graph import build_graph
from ticket_router.llm_tools import LLMTools


class WorkflowTest(unittest.TestCase):
    def test_clarification_then_create_ticket(self):
        model_outputs = [
            {
                "work_type": 44, "urgency": "urgent", "address": None,
                "description": "Настроить Wi-Fi-роутер",
            },
            {
                "work_type": None, "urgency": None, "address": "Москва, ул. Лесная, д. 7",
                "description": None,
            },
            {"opening": "Мы зарегистрировали вашу заявку."},
        ]
        model_calls = []

        def answer(request: httpx.Request) -> httpx.Response:
            payload = json.loads(request.content)
            self.assertEqual(request.url.path, "/v1/chat/completions")
            self.assertEqual(payload["response_format"]["type"], "json_schema")
            index = len(model_calls)
            model_calls.append(payload)
            return httpx.Response(200, json={
                "id": f"chatcmpl-test-{index}",
                "object": "chat.completion",
                "created": 0,
                "model": "gpt-4o-mini",
                "choices": [{
                    "index": 0,
                    "message": {"role": "assistant", "content": json.dumps(model_outputs[index])},
                    "finish_reason": "stop",
                }],
            })

        with tempfile.TemporaryDirectory() as scratch, httpx.Client(
            transport=httpx.MockTransport(answer)
        ) as transport:
            path = Path(scratch) / "tickets.sqlite3"
            store = TicketStore(path)
            store.initialize()
            model = ChatOpenAI(
                model="gpt-4o-mini",
                api_key="test-key",
                base_url="http://localhost/v1",
                http_client=transport,
                max_retries=0,
                http_socket_options=(),
            )
            llm = LLMTools(model, store.catalog())
            client = Client(api_url="http://localhost:1", auto_batch_tracing=False)
            config = {"configurable": {"thread_id": "demo"}, "run_name": "TicketRouter"}
            with (
                patch.object(Client, "create_run") as spans,
                patch.object(Client, "update_run"),
                tracing_context(enabled=True, project_name="ticket-router-demo", client=client),
                self.assertLogs("ticket_router", level="INFO") as journal,
            ):
                with SqliteSaver.from_conn_string(str(path)) as checkpoint:
                    first = build_graph(store, llm, checkpoint).invoke(
                        {"raw_text": "Срочно нужно настроить Wi-Fi-роутер", "reset_draft": False},
                        config,
                    )
                self.assertFalse(first["valid"])
                self.assertIsNone(first["ticket_id"])
                self.assertEqual(len(model_calls), 1)
                with closing(sqlite3.connect(path)) as conn:
                    self.assertEqual(conn.execute("SELECT count(*) FROM tickets").fetchone(), (0,))

                # A new graph and connection must recover the draft after restart.
                with SqliteSaver.from_conn_string(str(path)) as checkpoint:
                    second = build_graph(store, llm, checkpoint).invoke(
                        {"raw_text": "Адрес: Москва, ул. Лесная, д. 7", "reset_draft": False},
                        config,
                    )
                self.assertTrue(second["valid"])
                self.assertEqual(second["ticket_id"], 1)
                self.assertEqual(len(model_calls), 3)

            resumed_input = json.loads(model_calls[1]["messages"][-1]["content"])
            self.assertEqual(resumed_input["draft"]["work_type"], 44)
            self.assertIn("1200,00 ₽", second["response"])
            self.assertIn("24 часа", second["response"])
            with closing(sqlite3.connect(path)) as conn:
                self.assertEqual(conn.execute("SELECT count(*) FROM catalog").fetchone(), (63,))
                self.assertEqual(conn.execute("SELECT count(*) FROM price").fetchone(), (63,))
                self.assertEqual(conn.execute(
                    "SELECT id, product_id, status, total_kopecks, deadline FROM tickets"
                ).fetchall(), [(1, 44, "accepted", 120000, "24 часа")])

            runs = [call.kwargs for call in spans.call_args_list]
            roots = [run for run in runs if run.get("name") == "TicketRouter"]
            self.assertEqual(len(roots), 2)
            expected = [
                ["extract_request"],
                ["extract_request", "lookup_price", "save_ticket", "render_response"],
            ]
            for root, tools in zip(roots, expected, strict=True):
                names = [
                    run["name"] for run in runs
                    if run.get("trace_id") == root["id"] and run["run_type"] == "tool"
                ]
                self.assertCountEqual(names, tools)
                print(f"LangSmith SDK | trace_id={root['id']} | tools={', '.join(names)}")
            print("\n".join(journal.output))
            print(first["response"])
            print(second["response"])


if __name__ == "__main__":
    unittest.main()
