from datetime import datetime
from uuid import uuid4

from ..kernel.serialization import utc_now


class SystemClock:
    def now(self) -> datetime:
        return utc_now()


class RandomIdGenerator:
    def next(self, prefix: str) -> str:
        return f"{prefix}-{uuid4()}"
