import logging
from decimal import Decimal
from typing import Literal

from langgraph.graph import END, START, StateGraph

from .database import TicketStore
from .llm_tools import LLMTools
from .models import (
    DEADLINES, DEPARTMENTS, STATUS, PriceInfo, Quote, RequestFields, Ticket, TicketInput,
    TicketState,
)

logger = logging.getLogger(__name__)


def format_rubles(kopecks: int) -> str:
    return f"{Decimal(kopecks).scaleb(-2):.2f}".replace(".", ",")


def calculate_price(info: PriceInfo) -> Quote:
    base = info["base_kopecks"]
    coefficient = Decimal(info["coefficient_percent"]) / 100
    total = round(base * coefficient)
    return {
        "base": format_rubles(base),
        "coefficient": float(coefficient),
        "total": format_rubles(total),
        "unit": info["unit"],
        "base_kopecks": base,
        "total_kopecks": total,
    }


def validate_request(
    request: RequestFields, catalog: dict[int, tuple[str, str]]
) -> list[str]:
    errors = []
    if request["work_type"] not in catalog:
        errors.append("уточните одну услугу или позицию из каталога")
    if request["urgency"] not in DEADLINES:
        errors.append("укажите срочность: несрочно, обычно или срочно")
    if not request["address"]:
        errors.append("укажите адрес обслуживания")
    if not request["description"]:
        errors.append("опишите, какие работы нужны")
    return errors


def build_graph(store: TicketStore, llm: LLMTools, checkpointer):
    catalog = store.catalog()

    def parse(state: TicketState) -> dict:
        draft = None if state["reset_draft"] or state.get("valid") else state.get("request")
        current = llm.extract_request(state["raw_text"], draft).fields()
        if draft:
            current = {key: draft[key] if value is None else value for key, value in current.items()}
        return {
            "request": current,
            "valid": False,
            "validation_errors": [],
            "department": None,
            "price": None,
            "ticket_id": None,
            "response": None,
        }

    def validate(state: TicketState) -> dict:
        errors = validate_request(state["request"], catalog)
        logger.info("node=validate route=%s errors=%d", "reject" if errors else "classify", len(errors))
        return {"valid": not errors, "validation_errors": errors}

    def route(state: TicketState) -> Literal["classify", "reject"]:
        return "classify" if state["valid"] else "reject"

    def reject(state: TicketState) -> dict:
        reasons = "\n".join(f"• {error}" for error in state["validation_errors"])
        return {"response": f"Для регистрации заявки нужны уточнения.\n{reasons}"}

    def classify(state: TicketState) -> dict:
        work_type = state["request"]["work_type"]
        category = catalog[work_type][1]
        return {"department": DEPARTMENTS[category]}

    def calculate(state: TicketState) -> dict:
        request = state["request"]
        info = store.lookup_price(request["work_type"], request["urgency"])
        return {"price": calculate_price(info)}

    def ticket_from_state(state: TicketState) -> Ticket:
        request = state["request"]
        return {
            "work_type": request["work_type"],
            "urgency": request["urgency"],
            "address": request["address"],
            "description": request["description"],
            "department": state["department"],
            "deadline": DEADLINES[request["urgency"]],
            "status": STATUS,
            "price": state["price"],
        }

    def persist(state: TicketState) -> dict:
        ticket_id = store.save_ticket(ticket_from_state(state))
        logger.info("node=persist ticket_id=%s status=%s", ticket_id, STATUS)
        return {"ticket_id": ticket_id}

    def respond(state: TicketState) -> dict:
        ticket = ticket_from_state(state)
        return {"response": llm.render_response(state["ticket_id"], ticket, ticket["price"])}

    graph = StateGraph(TicketState, input_schema=TicketInput)
    for node in (parse, validate, reject, classify, calculate, persist, respond):
        graph.add_node(node)
    graph.add_edge(START, "parse")
    graph.add_edge("parse", "validate")
    graph.add_conditional_edges("validate", route)
    graph.add_edge("reject", END)
    graph.add_edge("classify", "calculate")
    graph.add_edge("calculate", "persist")
    graph.add_edge("persist", "respond")
    graph.add_edge("respond", END)
    return graph.compile(checkpointer=checkpointer, name="TicketRouter")
