from dataclasses import dataclass, field
from datetime import date

from sqlalchemy import and_, func, select
from sqlalchemy.sql.elements import ColumnElement

from app.db.tables import expense_tags, expenses


@dataclass(frozen=True)
class ExpenseFilter:
    start_date: date | None
    end_date: date | None
    category_ids: list[int] = field(default_factory=list)
    include_tag_ids: list[int] = field(default_factory=list)
    exclude_tag_ids: list[int] = field(default_factory=list)
    created_by_user_id: int | None = None
    required_tag_id: int | None = None
    keyword: str | None = None

    def conditions(self, ledger_id: int) -> ColumnElement[bool]:
        clauses = [expenses.c.ledger_id == ledger_id, expenses.c.deleted_at.is_(None)]
        if self.start_date is not None:
            clauses.append(expenses.c.expense_date >= self.start_date)
        if self.end_date is not None:
            clauses.append(expenses.c.expense_date <= self.end_date)
        if self.category_ids:
            clauses.append(expenses.c.category_id.in_(self.category_ids))
        if self.include_tag_ids:
            clauses.append(tag_match(self.include_tag_ids))
        if self.exclude_tag_ids:
            clauses.append(~tag_match(self.exclude_tag_ids))
        if self.created_by_user_id is not None:
            clauses.append(expenses.c.created_by_user_id == self.created_by_user_id)
        if self.required_tag_id is not None:
            clauses.append(tag_match([self.required_tag_id]))
        if self.keyword and self.keyword.strip():
            clauses.append(func.locate(func.lower(self.keyword.strip()), func.lower(expenses.c.note)) > 0)
        return and_(*clauses)


def tag_match(ids: list[int]) -> ColumnElement[bool]:
    return select(1).where(
        expense_tags.c.ledger_id == expenses.c.ledger_id,
        expense_tags.c.expense_id == expenses.c.id,
        expense_tags.c.tag_id.in_(ids),
    ).correlate(expenses).exists()
