from typing import TypedDict

from pydantic import BaseModel, Field

DEPARTMENTS = {
    "Программное обеспечение": "Отдел программного обеспечения",
    "Аппаратное обеспечение (компьютер)": "Мастерская настольных ПК",
    "Аппаратное обеспечение (ноутбук)": "Мастерская ноутбуков",
    "Сетевое обеспечение": "Сетевой отдел",
    "Выполнение работ по заявкам": "Выездная служба",
    "Комплектующие": "Отдел комплектующих",
    "Расходные материалы": "Отдел расходных материалов",
}
COEFFICIENTS = {"low": 100, "normal": 120, "urgent": 150}
DEADLINES = {"low": "5 рабочих дней", "normal": "2 рабочих дня", "urgent": "24 часа"}
STATUS = "accepted"


class RequestFields(TypedDict):
    work_type: int | None
    urgency: str | None
    address: str | None
    description: str | None


class RequestSchema(BaseModel):
    work_type: int | None = Field(description="ID позиции каталога, 0 для неизвестных работ")
    urgency: str | None = Field(description="low, normal, urgent или unknown")
    address: str | None
    description: str | None

    def fields(self) -> RequestFields:
        return {
            "work_type": self.work_type,
            "urgency": self.urgency.strip().lower() if self.urgency else None,
            "address": self.address.strip() if self.address else None,
            "description": self.description.strip() if self.description else None,
        }


class PriceInfo(TypedDict):
    base_kopecks: int
    coefficient_percent: int
    unit: str


class Quote(TypedDict):
    base: str
    coefficient: float
    total: str
    unit: str
    total_kopecks: int
    base_kopecks: int


class Ticket(TypedDict):
    work_type: int
    urgency: str
    address: str
    description: str
    department: str
    deadline: str
    status: str
    price: Quote


class TicketInput(TypedDict):
    raw_text: str
    reset_draft: bool


class TicketState(TicketInput, total=False):
    request: RequestFields
    valid: bool
    validation_errors: list[str]
    department: str | None
    price: Quote | None
    ticket_id: int | None
    response: str | None
