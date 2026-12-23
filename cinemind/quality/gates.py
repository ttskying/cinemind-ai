"""质量与成本层：管预算守底线的「品控总监」（五层架构 §5）。

五道门禁：
  1. 立项对齐：主题脚本/时长/画幅/参考资料对齐后再推进；
  2. 阶段试听与拼图确认：配乐试听 + 总览审看板（定调小样/角色定妆/全片分镜/局部精修/多款封面），人工确认；
  3. 预算把关：动态生成前核对实时报价与预算上限，确认后执行；无报价则 UNKNOWN，绝不编造价格；
  4. 质检与收尾：纯净版 + 署名版、画质/音量实测与关键帧抽检、版本递增留档；
  5. 完结巡检：交付清单巡检 + 仅清理 data/tmp/{project_id}/ 临时文件（绝不触碰个人目录）。

所有门禁输出四态；人工确认未完成时整体 verdict 只能为 UNKNOWN。
"""

from __future__ import annotations

import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

from core.json_store import JsonStore
from flow.checklist import DeliveryChecklist
from verify.l3_media import MediaInspector

ROOT = Path(__file__).resolve().parent.parent
GATES_PATH = ROOT / "quality" / "gates.yaml"
QUALITY_DIR = ROOT / "data" / "quality"
PRICING_PATH = ROOT / "config" / "pricing.yaml"
_SAFE_ID = re.compile(r"^[A-Za-z0-9_\-]{1,64}$")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class QualityController:
    def __init__(self, project_id: str, path: Path | str | None = None,
                 config_path: Path | None = None):
        if not _SAFE_ID.match(project_id):
            raise ValueError(f"非法 project_id：{project_id!r}")
        self.project_id = project_id
        self.cfg = yaml.safe_load((config_path or GATES_PATH).read_text(encoding="utf-8"))
        self.store = JsonStore(path or (QUALITY_DIR / f"{project_id}.json"))
        raw = self.store.read({"kind": "quality_gates", "project_id": project_id,
                               "gates": {}, "board": [], "budget": {}, "versions": []})
        self.gates: dict[str, dict[str, Any]] = raw.get("gates", {})
        self.board: list[dict[str, Any]] = raw.get("board", [])
        self.budget: dict[str, Any] = raw.get("budget", {})
        self.versions: list[dict[str, Any]] = raw.get("versions", [])

    def save(self) -> None:
        self.store.write({
            "kind": "quality_gates", "project_id": self.project_id,
            "gates": self.gates, "board": self.board,
            "budget": self.budget, "versions": self.versions,
        })

    @staticmethod
    def _verdict(statuses: list[str]) -> str:
        if "FAIL" in statuses:
            return "FAIL"
        if "UNKNOWN" in statuses:
            return "UNKNOWN"
        return "PASS"

    def kickoff_alignment(self, brief: dict[str, Any], *, reference: str = "") -> dict[str, Any]:
        required = self.cfg["checkpoints"]["kickoff_alignment"]["required_brief_fields"]
        missing = [k for k in required if not brief.get(k)]
        if brief.get("title") and "theme" in missing:
            missing.remove("theme")
        status = "PASS" if not missing and reference else ("UNKNOWN" if not missing else "FAIL")
        detail = ("主题/时长/画幅/参考资料已对齐" if status == "PASS"
                  else f"缺少必填项：{', '.join(missing)}" if missing
                  else "参考资料未声明（可显式写「无参考」视为对齐）")
        rec = {"status": status, "detail": detail, "missing": missing,
               "reference": reference, "at": _now()}
        self.gates["kickoff_alignment"] = rec
        self.save()
        return rec

    def add_board_item(self, item: str, *, path: str = "", note: str = "") -> dict[str, Any]:
        allowed = self.cfg["checkpoints"]["review_board"]["board_items"]
        if item not in allowed:
            raise ValueError(f"非审看板项：{item}（允许：{', '.join(allowed)}）")
        self.board.append({"item": item, "path": path, "note": note, "at": _now()})
        self.save()
        return self.board_status()

    def board_status(self) -> dict[str, Any]:
        allowed = self.cfg["checkpoints"]["review_board"]["board_items"]
        present = {b["item"] for b in self.board}
        missing = [i for i in allowed if i not in present]
        confirmed = self.gates.get("review_board", {}).get("confirmed_by", "")
        status = "PASS" if not missing and confirmed else "UNKNOWN"
        rec = {"status": status, "missing": missing, "items": list(self.board),
               "confirmed_by": confirmed, "confirm_required": True,
               "detail": ("审看板齐全且人工已确认" if status == "PASS"
                          else "待人工确认或审看板未齐，禁止进入下一环")}
        self.gates["review_board"] = rec
        self.save()
        return rec

    def estimate_budget(self, *, ceiling: float | None,
                        usage: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        """预算估算：只读取真实报价配置，缺失则 UNKNOWN，禁止编造价格。"""
        pricing = JsonStore(PRICING_PATH).read({})
        rates: dict[str, Any] = pricing.get("rates", {})
        rows = []
        total = 0.0
        unknown = False
        for u in usage or []:
            key = str(u.get("model_id", ""))
            qty = float(u.get("units", 0) or 0)
            if key not in rates or float(rates[key].get("unit_price", 0) or 0) <= 0:
                unknown = True
                rows.append({"model_id": key, "units": qty, "status": "UNKNOWN",
                             "reason": "缺少实时报价配置 config/pricing.yaml，不得编造价格"})
                continue
            unit = float(rates[key]["unit_price"])
            amount = round(unit * qty, 4)
            total += amount
            rows.append({"model_id": key, "units": qty, "unit_price": unit,
                         "amount": amount, "status": "PASS",
                         "quoted_at": rates[key].get("quoted_at", "")})
        status = "UNKNOWN" if unknown else "PASS"
        over = ceiling is not None and total > float(ceiling)
        if over:
            status = "FAIL"
        confirmed = self.budget.get("confirmed_by", "")
        if status == "PASS" and not confirmed:
            status = "UNKNOWN"  # 人工确认前不得放行
        self.budget = {"status": status, "total": round(total, 4), "ceiling": ceiling,
                       "over_budget": over, "rows": rows, "confirmed_by": confirmed,
                       "requires_confirmation": bool(usage),
                       "detail": ("超预算，禁止执行" if over else
                                  "报价缺失，禁止编造价格，需先获取实时报价" if unknown else
                                  "预算内且已人工确认" if confirmed else
                                  "预算内但尚未人工确认，禁止执行消耗积分的生成")}
        self.gates["budget_gate"] = {k: v for k, v in self.budget.items()
                                     if k != "rows"}
        self.save()
        return self.budget

    def confirm(self, gate: str, *, by: str, note: str = "") -> dict[str, Any]:
        if not by.strip():
            raise ValueError("人工确认必须提供确认人标识")
        if gate == "review_board":
            self.gates.setdefault("review_board", {})["confirmed_by"] = by
            self.gates["review_board"]["confirm_note"] = note
            self.gates["review_board"]["confirmed_at"] = _now()
            rec = self.board_status()
        elif gate == "budget_gate":
            self.budget["confirmed_by"] = by
            self.budget["confirm_note"] = note
            self.budget["confirmed_at"] = _now()
            rec = self.estimate_budget(ceiling=self.budget.get("ceiling"))
        else:
            raise ValueError(f"该门禁不需人工确认：{gate}")
        self.save()
        return rec

    def final_qc(self, *, clean_path: str = "", credited_path: str = "",
                 sample_frames: int = 3) -> dict[str, Any]:
        """纯净版/署名版存在性 + 实测画质音量 + 关键帧抽检 + 版本递增留档。"""
        checks: dict[str, str] = {}
        evidence: dict[str, Any] = {}
        for label, path in (("clean", clean_path), ("credited", credited_path)):
            p = Path(path) if path else None
            checks[label] = "PASS" if (p and p.exists() and p.is_file()) else "FAIL"
            evidence[label] = path
        if checks["clean"] == "PASS":
            try:
                probe = MediaInspector().probe(clean_path)
                ok = bool(probe.get("ok"))
                checks["media_probe"] = "PASS" if ok else "UNKNOWN"
                evidence["probe"] = probe
                if ok:
                    insp = MediaInspector()
                    outdir = ROOT / "data" / "tmp" / self.project_id / "frames"
                    frames = insp.extract_frames(
                        clean_path, out_dir=str(outdir),
                        intervals=[{"start": 0, "end": max(0.5, float(sample_frames) * 0.5),
                                    "step": 0.5}])
                    checks["keyframe_sample"] = "PASS" if frames else "UNKNOWN"
                    evidence["keyframes"] = [f.get("path", "") for f in frames[:sample_frames]]
            except Exception as exc:
                checks["media_probe"] = "UNKNOWN"
                evidence["probe_error"] = str(exc)
        else:
            checks["media_probe"] = "UNKNOWN"
            checks["keyframe_sample"] = "UNKNOWN"
        version = len(self.versions) + 1
        rec = {"status": self._verdict(list(checks.values())), "checks": checks,
               "evidence": evidence, "version": version, "at": _now(),
               "honest": "仅对实际存在的文件做实测；无媒体时不得宣称画质音量已验证"}
        if rec["status"] == "PASS":
            self.versions.append({"version": version, "clean": clean_path,
                                  "credited": credited_path, "at": rec["at"]})
        self.gates["final_qc"] = rec
        self.save()
        return rec

    def closeout(self, *, checklist: DeliveryChecklist | None = None) -> dict[str, Any]:
        """巡检清单并清理项目临时目录（严格限定 data/tmp/{project_id}/）。"""
        cl = checklist or DeliveryChecklist(self.project_id)
        summary = cl.summary()
        temp_dir = ROOT / "data" / "tmp" / self.project_id
        cleaned: list[str] = []
        if temp_dir.exists() and temp_dir.is_dir() and ROOT in temp_dir.parents:
            for child in sorted(temp_dir.iterdir()):
                if child.is_file() or child.is_symlink():
                    child.unlink()
                    cleaned.append(str(child))
                elif child.is_dir():
                    shutil.rmtree(child)
                    cleaned.append(str(child))
        status = "PASS" if summary["status"] == "PASS" else "UNKNOWN"
        rec = {"status": status, "checklist": summary, "temp_scope": f"data/tmp/{self.project_id}/",
               "cleaned_count": len(cleaned), "at": _now()}
        self.gates["closeout"] = rec
        self.save()
        return rec

    def overall(self) -> dict[str, Any]:
        statuses = [g.get("status", "UNKNOWN") for g in self.gates.values()]
        return {"status": self._verdict(statuses),
                "gates": {k: v.get("status", "UNKNOWN") for k, v in self.gates.items()},
                "pending_confirmations": [
                    k for k in ("review_board", "budget_gate")
                    if not self.gates.get(k, {}).get("confirmed_by")
                ]}

    def to_dict(self) -> dict[str, Any]:
        return {"project_id": self.project_id, "overall": self.overall(),
                "gates": self.gates, "board": self.board, "budget": self.budget,
                "versions": self.versions}
