from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints, model_validator

ResourceId = Annotated[int, Field(gt=0, le=2**63 - 1)]
SortOrder = Annotated[int, Field(ge=-(2**31), le=2**31 - 1)]
CategoryName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=10)]
TagName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=12)]
Icon = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]


class CategoryCreate(BaseModel):
    name: CategoryName
    icon: Icon = "tag-default"
    sort_order: SortOrder = 100


class CategoryUpdate(BaseModel):
    name: CategoryName | None = None
    icon: Icon | None = None
    sort_order: SortOrder | None = None

    @model_validator(mode="after")
    def reject_null_fields(self) -> "CategoryUpdate":
        if any(getattr(self, field) is None for field in self.model_fields_set):
            raise ValueError("Category fields cannot be null")
        return self


class Category(BaseModel):
    id: int
    name: str
    icon: str
    sort_order: int
    is_system: bool
    is_fallback: bool


class TagCreate(BaseModel):
    name: TagName
    default_category_id: ResourceId | None = None


class TagUpdate(BaseModel):
    name: TagName | None = None
    default_category_id: ResourceId | None = None

    @model_validator(mode="after")
    def reject_null_name(self) -> "TagUpdate":
        if "name" in self.model_fields_set and self.name is None:
            raise ValueError("Tag name cannot be null")
        return self


class Tag(BaseModel):
    id: int
    name: str
    default_category_id: int | None
    usage_count: int
    last_used_at: datetime | None


class TagCreation(Tag):
    created: bool


class Items[T](BaseModel):
    items: list[T]


class CategoryDeletion(BaseModel):
    deleted: bool = True
    category_id: int


class TagDeletion(BaseModel):
    deleted: bool = True
    tag_id: int
