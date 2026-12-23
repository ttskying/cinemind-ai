"""通用原子 JSON 存储：跨窗口持久化的统一底座。

纪律：
  - 同目录临时文件 + os.replace + fsync，崩溃不留半截 JSON；
  - 读失败不静默覆盖原文件，保留待人工检查；
  - 只存项目级/系统级数据，绝不存 API 密钥。
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any


class JsonStore:
    def __init__(self, path: Path | str):
        self.path = Path(path)

    def read(self, default: dict[str, Any] | None = None) -> dict[str, Any]:
        if not self.path.exists():
            return dict(default or {})
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            # 损坏文件不静默覆盖
            return dict(default or {})
        return raw if isinstance(raw, dict) else dict(default or {})

    def write(self, payload: dict[str, Any]) -> Path:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(self.path.parent), suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, ensure_ascii=False, indent=2)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self.path)
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        return self.path
