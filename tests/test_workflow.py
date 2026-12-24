import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from typing import Any

import httpx
from langfuse import Langfuse
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from ticket_router.cli import emit, process_request
from ticket_router.database import TicketStore
from ticket_router.llm_tools import LLMTools
from ticket_router.model import build_chat_model

TRACE_NAME = "TicketRouter"
SESSION = "demo"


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
            self.assertEqual(payload["response_format"], {"type": "json_object"})
            self.assertEqual(payload["thinking"], {"type": "disabled"})
            self.assertIn("json", payload["messages"][0]["content"].lower())
            index = len(model_calls)
            model_calls.append(payload)
            return httpx.Response(200, json={
                "id": f"chatcmpl-test-{index}",
                "object": "chat.completion",
                "created": 0,
                "model": "deepseek-flash",
                "choices": [{
                    "index": 0,
                    "message": {"role": "assistant", "content": json.dumps(model_outputs[index])},
                    "finish_reason": "stop",
                }],
                "usage": {"prompt_tokens": 12, "completion_tokens": 8, "total_tokens": 20},
            })

        with tempfile.TemporaryDirectory() as scratch, httpx.Client(
            transport=httpx.MockTransport(answer)
        ) as transport:
            path = Path(scratch) / "tickets.sqlite3"
            store = TicketStore(path)
            store.initialize()
            model = build_chat_model(
                api_key="test-key",
                base_url="http://localhost/v1",
                http_client=transport,
            )
            llm = LLMTools(model, store.catalog())
            exporter = InMemorySpanExporter()
            client = Langfuse(
                public_key="pk-lf-test",
                secret_key="sk-lf-test",
                base_url="http://localhost:1",
                tracer_provider=TracerProvider(),
                span_exporter=exporter,
                flush_at=1,
                flush_interval=1,
            )
            with self.assertLogs("ticket_router", level="INFO") as journal:
                first = process_request(
                    "Срочно нужно настроить Wi-Fi-роутер",
                    SESSION,
                    reset_draft=False,
                    store=store,
                    llm=llm,
                    client=client,
                )
                self.assertFalse(first["valid"])
                self.assertIsNone(first["ticket_id"])
                self.assertEqual(len(model_calls), 1)
                with closing(sqlite3.connect(path)) as conn:
                    self.assertEqual(conn.execute("SELECT count(*) FROM tickets").fetchone(), (0,))

                # Граф и соединение создаются заново: черновик должен восстановиться из SQLite.
                second = process_request(
                    "Адрес: Москва, ул. Лесная, д. 7",
                    SESSION,
                    reset_draft=False,
                    store=store,
                    llm=llm,
                    client=client,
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

            client.flush()
            spans = exporter.get_finished_spans()
            client.shutdown()

            def kind(span: Any) -> str | None:
                return (span.attributes or {}).get("langfuse.observation.type")

            roots = [span for span in spans if span.name == TRACE_NAME and span.parent is None]
            self.assertEqual(len(roots), 2)
            expected = [
                ["extract_request"],
                ["extract_request", "lookup_price", "save_ticket", "render_response"],
            ]
            for root, tools in zip(roots, expected, strict=True):
                self.assertEqual(kind(root), "agent")
                self.assertEqual(root.attributes["langfuse.trace.name"], TRACE_NAME)
                self.assertEqual(root.attributes["session.id"], SESSION)
                trace_spans = [s for s in spans if s.context.trace_id == root.context.trace_id]
                names = [s.name for s in trace_spans if kind(s) == "tool"]
                self.assertCountEqual(names, tools)
                generations = [s for s in trace_spans if kind(s) == "generation"]
                self.assertGreaterEqual(len(generations), 1)
                print(
                    f"Langfuse SDK | trace_id={root.context.trace_id:032x}"
                    f" | tools={', '.join(names)} | generations={len(generations)}"
                )
            print("\n".join(journal.output))
            emit(first["response"])
            emit(second["response"])


if __name__ == "__main__":
    unittest.main()
