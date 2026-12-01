from fastapi import FastAPI

from app.api.v1.router import router
from app.core.exceptions import register_error_handlers

app = FastAPI(title="快速记账助手 API", version="1.0.0")
register_error_handlers(app)
app.include_router(router)
