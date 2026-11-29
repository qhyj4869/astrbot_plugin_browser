"""轻量健康记录。

代码里有很多 `except Exception: pass`，真实故障会被静默吞掉。
这里把关键失败点记录下来，通过 `/浏览器状态` 暴露，避免"坏了但没人知道"。
"""

from __future__ import annotations

import time
from collections import deque


class Health:
    """环形缓冲，保留最近若干条失败记录。"""

    _records: deque[tuple[str, str, str]] = deque(maxlen=20)

    @classmethod
    def record(cls, scope: str, error: object) -> None:
        try:
            message = str(error).replace("\n", " ")[:160]
        except Exception:
            message = "<unprintable>"
        cls._records.append((time.strftime("%H:%M:%S"), scope, message))

    @classmethod
    def recent(cls, limit: int = 5) -> list[tuple[str, str, str]]:
        return list(cls._records)[-limit:]

    @classmethod
    def count(cls) -> int:
        return len(cls._records)

    @classmethod
    def clear(cls) -> None:
        cls._records.clear()

    @classmethod
    def summary(cls, limit: int = 3) -> str:
        items = cls.recent(limit)
        if not items:
            return "近期异常：无"
        lines = [f"近期异常（共 {cls.count()} 条，显示最近 {len(items)} 条）："]
        for ts, scope, message in items:
            lines.append(f"  [{ts}] {scope}: {message}")
        return "\n".join(lines)
