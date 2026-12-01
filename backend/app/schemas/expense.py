from datetime import date, datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, Field, model_validator

from app.schemas.catalog import ResourceId, TagName

Cents = Annotated[int, Field(strict=True, ge=1, le=99999999)]
Note = Annotated[str, Field(max_length=100)]
TagIds = Annotated[list[ResourceId], Field(max_length=50)]
TagNames = Annotated[list[TagName], Field(max_length=50)]


class ExpenseCreate(BaseModel):
    client_request_id: UUID
    amount_cents: Cents
    category_id: ResourceId
    tag_ids: TagIds = Field(default_factory=list)
    tag_names: TagNames = Field(default_factory=list)
    expense_date: date
    expense_time: AwareDatetime
    note: Note = ""


class ExpenseUpdate(BaseModel):
    client_request_id: UUID | None = None
    amount_cents: Cents | None = None
    category_id: ResourceId | None = None
    tag_ids: TagIds | None = None
    tag_names: TagNames | None = None
    expense_date: date | None = None
    expense_time: AwareDatetime | None = None
    note: Note | None = None

    @model_validator(mode="after")
    def reject_null_fields(self) -> "ExpenseUpdate":
        if any(getattr(self, field) is None for field in self.model_fields_set if field != "expected_version"):
            raise ValueError("Expense fields cannot be null")
        return self


class LedgerExpenseUpdate(ExpenseUpdate):
    expected_version: Annotated[int, Field(strict=True, ge=1, le=2**63 - 1)] | None = None


class ExpenseCategory(BaseModel):
    id: int
    name: str
    icon: str


class ExpenseTag(BaseModel):
    id: int
    name: str


class RecentTag(ExpenseTag):
    default_category_id: int | None


class Expense(BaseModel):
    id: int
    amount_cents: int
    category: ExpenseCategory
    tags: list[ExpenseTag]
    expense_date: date
    expense_time: datetime
    note: str
    source: str
    client_request_id: str | None


class ExpenseCreator(BaseModel):
    user_id: int
    nickname: str


class SharedExpense(Expense):
    version: int
    created_by: ExpenseCreator


class CategorySummary(BaseModel):
    category_id: int
    category_name: str
    amount_cents: int
    ratio: float


class TodayExpenses(BaseModel):
    date: date
    total_cents: int
    count: int
    category_summary: list[CategorySummary]
    recent_tags: list[RecentTag]
    items: list[Expense]


class ExpensePage(BaseModel):
    total_count: int
    total_cents: int
    page: int
    page_size: int
    items: list[Expense]


class LedgerExpensePage(ExpensePage):
    items: list[SharedExpense]  # type: ignore[assignment]


class LedgerTodayExpenses(TodayExpenses):
    items: list[SharedExpense]  # type: ignore[assignment]


class BatchRequest(BaseModel):
    items: Annotated[list[Any], Field(min_length=1, max_length=100)]


class BatchResult(BaseModel):
    client_request_id: str | None
    status: Literal["synced", "failed"]
    expense_id: int | None = None
    code: int | None = None
    message: str | None = None


class BatchResponse(BaseModel):
    results: list[BatchResult]


class ExpenseDeletion(BaseModel):
    deleted: bool = True
    expense_id: int
