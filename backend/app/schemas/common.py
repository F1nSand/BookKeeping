from pydantic import BaseModel, Field

from app.core.context import request_id


class ApiResponse[T](BaseModel):
    code: int = 0
    message: str = "ok"
    data: T
    request_id: str = Field(default_factory=request_id)
