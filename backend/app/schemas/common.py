from uuid import uuid4

from pydantic import BaseModel, Field


def request_id() -> str:
    return f"req_{uuid4().hex}"


class ApiResponse[T](BaseModel):
    code: int = 0
    message: str = "ok"
    data: T
    request_id: str = Field(default_factory=request_id)
