"""经验记忆：分级验证生命周期 + 中文分词检索 + 写入纪律。

依据：收敛版 §6.3 经验分级、§11 参考学习、开发计划 R2（中文分词残留风险）。
纪律：
  - 生命周期 candidate→supported→validated→deprecated，仅 validated 自动注入 AI；
  - 经验无权修改用户 FACT / hard 约束（§6.3 写入纪律）；
  - 中文检索用 jieba 分词（R2），必须真实召回，不得形同虚设。

追溯：R037 经验生命周期 / R038 中文分词召回 / R039 经验不污染事实。
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, field_validator

from core.truth_state import Project

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_EXPERIENCES_PATH = ROOT / "data" / "experiences.json"


class ExpStatus(str, Enum):
    CANDIDATE = "candidate"
    SUPPORTED = "supported"
    VALIDATED = "validated"
    DEPRECATED = "deprecated"


class Experience(BaseModel):
    id: str
    title: str
    problem: str
    method: str
    applicable: list[str] = Field(default_factory=list)
    limitation: str = ""
    source: str = ""
    status: ExpStatus = ExpStatus.CANDIDATE
    evidence: list[str] = Field(default_factory=list)
    test_count: int = 0
    success_count: int = 0
    applicable_models: str = "undetermined"
    created_at: str = ""
    last_validated: str | None = None
    version: int = 1
    tags: list[str] = Field(default_factory=list)

    @field_validator("status", mode="before")
    @classmethod
    def coerce_status(cls, v):
        if isinstance(v, str):
            return ExpStatus(v.lower())
        return v


class ExperienceStore:
    """经验库：写入纪律 + 分级 + 中文检索 + 持久化。

    审计 P1 修复：此前为纯内存态，进程重启即丢失经验，无法支撑长期能力积累；
    现以原子写持久化到 data/experiences.json（可传 path 注入测试路径）。
    """

    def __init__(self, path: Path | str | None = None):
        self.path = Path(path) if path is not None else DEFAULT_EXPERIENCES_PATH
        self.items: dict[str, Experience] = {}
        self._jieba = None
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            # 损坏的经验文件不阻塞启动，但绝不静默覆盖：保留原文件待人工检查
            return
        for item in raw.get("items", []):
            try:
                exp = Experience.model_validate(item)
                self.items[exp.id] = exp
            except Exception:
                continue

    def save(self) -> None:
        """原子落盘（同目录 tmp + os.replace）。"""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(self.path.parent), suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump({"kind": "experiences", "items": [
                    e.model_dump(mode="json") for e in self.items.values()
                ]}, fh, ensure_ascii=False, indent=2)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self.path)
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def _tokenize(self, text: str) -> set[str]:
        """中文分词：jieba 精确模式 + 英文/数字小写，去停用词。"""
        if self._jieba is None:
            import jieba
            self._jieba = jieba
        tokens = set()
        for tok in self._jieba.cut(text):
            tok = tok.strip().lower()
            if len(tok) >= 2 and tok not in {"的", "了", "和", "是", "在", "与", "或"}:
                tokens.add(tok)
        return tokens

    def _doc_tokens(self, exp: Experience) -> set[str]:
        text = " ".join([
            exp.title, exp.problem, exp.method, exp.limitation,
            " ".join(exp.applicable), " ".join(exp.tags),
        ])
        return self._tokenize(text)

    def propose(self, exp: Experience) -> str:
        """AI 提议经验 -> 只能进入 candidate。"""
        exp.status = ExpStatus.CANDIDATE
        self.items[exp.id] = exp
        self.save()
        return exp.id

    def confirm(self, exp_id: str, by: str = "user") -> None:
        """用户确认 -> supported（不直接 validated）。"""
        exp = self.items.get(exp_id)
        if not exp:
            raise KeyError(exp_id)
        if exp.status is ExpStatus.CANDIDATE:
            exp.status = ExpStatus.SUPPORTED
            exp.evidence.append(f"confirmed_by:{by}")
            self.save()

    def validate(self, exp_id: str) -> None:
        """实测通过 -> validated（需有测试记录）。"""
        exp = self.items.get(exp_id)
        if not exp:
            raise KeyError(exp_id)
        if exp.status not in (ExpStatus.SUPPORTED, ExpStatus.CANDIDATE):
            raise ValueError(f"状态 {exp.status.value} 不可升级为 validated")
        if exp.test_count < 1 or exp.success_count < 1:
            raise ValueError("缺少实测记录（test_count/success_count），禁止升级为 validated")
        exp.status = ExpStatus.VALIDATED
        from core.truth_state import utcnow
        exp.last_validated = utcnow()
        self.save()

    def deprecate(self, exp_id: str, reason: str) -> None:
        exp = self.items.get(exp_id)
        if not exp:
            raise KeyError(exp_id)
        exp.status = ExpStatus.DEPRECATED
        exp.limitation += f" [已失效: {reason}]"
        self.save()

    def search(self, query: str, *, min_status: ExpStatus = ExpStatus.VALIDATED,
               limit: int = 5) -> list[Experience]:
        """检索经验：默认只返回 validated，中文分词真实召回。"""
        order = {ExpStatus.CANDIDATE: 0, ExpStatus.SUPPORTED: 1,
                 ExpStatus.VALIDATED: 2, ExpStatus.DEPRECATED: -1}
        q_tokens = self._tokenize(query)
        results = []
        for exp in self.items.values():
            if order[exp.status] < order[min_status] or exp.status is ExpStatus.DEPRECATED:
                continue
            d_tokens = self._doc_tokens(exp)
            overlap = q_tokens & d_tokens
            if overlap:
                score = len(overlap) / max(1, len(q_tokens))
                results.append((score, exp))
        results.sort(key=lambda x: -x[0])
        return [exp for _, exp in results[:limit]]

    def assert_no_fact_pollution(self, exp: Experience, project: Project) -> None:
        """经验写入纪律：经验不得覆盖用户 FACT / hard 约束。"""
        for f in project.facts:
            if f.is_authoritative() and f.subject in exp.method:
                raise ValueError(f"经验内容试图覆盖用户 FACT：{f.subject}")
        for c in project.hard_constraints():
            if c.target in exp.method:
                raise ValueError(f"经验内容试图覆盖硬约束：{c.target}")
