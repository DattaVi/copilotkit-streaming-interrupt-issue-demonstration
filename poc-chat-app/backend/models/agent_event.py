from typing import Optional
from pydantic import BaseModel


class ThreadSummary(BaseModel):
    thread_id: str
    title: str
    created_at: str
    message_count: int


class ThreadListResponse(BaseModel):
    threads: list[ThreadSummary]
    customer_id: Optional[str] = None
