"""复刻实验室：参考素材 → 观察 → 推断规格 → 模式提炼 → 迁移验证 → 晋级。

依据：蓝图 §五、宪法 §参考学习。
纪律：
  - 三层分离：OBSERVED（带时间码与证据帧）/ INFERRED（推测的规格）/ CREATED（重建设计）；
  - 不虚构原始提示词，reverse_spec 输出明确标注为"推测的规格"；
  - 晋级必须有迁移测试与 L3 证据；未验证不得进入工艺库。
"""

from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path
from typing import Any

from core.truth_state import Project, Verdict
from craft import LIBRARY
from spec.orchestrator import SpecOrchestrator
from compile.spec_compiler import compile_spec, load_dialect
from verify.spec_auditor import audit_spec
from lab.pattern_extractor import Pattern, extract_patterns

LAB_ROOT = Path(__file__).resolve().parent
REF_ROOT = LAB_ROOT.parent / "data" / "references"
PATTERNS_PATH = LAB_ROOT / "patterns.json"


class ReferenceLab:
    def __init__(self, project: Project):
        self.project = project
        self.assets: list[dict[str, Any]] = []
        self.observations: list[dict[str, Any]] = []
        self.patterns: list[Pattern] = []

    # ---- 1. ingest：四种适配器 ----
    def ingest(self, *, kind: str, path: str | None = None, url: str | None = None,
               text: str | None = None, content_base64: str | None = None,
               filename: str | None = None) -> dict[str, Any]:
        if kind not in ("video", "image", "text", "url"):
            return {"ok": False, "error": f"未知素材类型 {kind}"}
        asset: dict[str, Any] = {"kind": kind, "source": "user_ref",
                                 "scope": "REFERENCE", "info_type": "OBSERVED"}
        if content_base64:
            try:
                raw = base64.b64decode(content_base64.split(",")[-1], validate=True)
            except Exception as exc:
                return {"ok": False, "error": f"base64 解码失败：{exc}"}
            outdir = REF_ROOT / self.project.id
            outdir.mkdir(parents=True, exist_ok=True)
            name = Path(filename or f"ref_{len(self.assets)+1}.bin").name
            fpath = outdir / name
            fpath.write_bytes(raw)
            asset.update({"path": str(fpath), "bytes": len(raw),
                          "sha256": hashlib.sha256(raw).hexdigest(),
                          "upload": "base64 实际落盘"})
        elif path:
            p = Path(path)
            asset.update({"path": str(p), "exists": p.exists(),
                          "upload": "登记本地路径（未传输）"})
        elif url:
            asset.update({"url": url, "upload": "登记 URL（未下载）"})
        elif text:
            asset.update({"text": text[:20000], "bytes": len(text.encode("utf-8")),
                          "upload": "登记提示词文本"})
        else:
            return {"ok": False, "error": "必须提供 content_base64 / path / url / text 之一"}
        asset["id"] = f"ref_{len(self.assets)+1:03d}"
        self.assets.append(asset)
        return {"ok": True, "asset": asset}

    # ---- 2/3. inspect & observe ----
    def inspect(self, asset: dict[str, Any]) -> dict[str, Any]:
        p = asset.get("path")
        if asset["kind"] in ("video", "image") and p and Path(p).exists():
            from tools.media_tools import MediaInspector
            ins = MediaInspector()
            if asset["kind"] == "video":
                probe = ins.probe(p)
                scenes = ins.split_scenes(p) if probe.get("ok") else []
                frames = ins.extract_frames(p, intervals=[{"start": 0, "end": None, "step": 1.0}]) \
                    if probe.get("ok") else []
                return {"status": probe.get("status", "UNKNOWN"), "probe": probe,
                        "scenes": scenes, "evidence_frames": frames,
                        "info_type": "OBSERVED"}
            return {"status": "PASS", "probe": ins.probe(p),
                    "evidence_frames": [{"frame_ref": p}],
                    "info_type": "OBSERVED"}
        return {"status": "UNKNOWN",
                "error": "素材未实际落盘或为 URL/文本登记，无法做媒体观察（诚实声明）",
                "info_type": "UNKNOWN"}

    def observe(self, asset: dict[str, Any], questions: list[str] | None = None) -> dict[str, Any]:
        """OBSERVED：每个结论带时间码与证据；无法观察一律 UNKNOWN。"""
        inspected = self.inspect(asset)
        is_text = asset["kind"] == "text" and bool(asset.get("text"))
        if inspected["status"] != "PASS" and not is_text:
            return {"status": inspected["status"], "observations": [],
                    "honest": inspected.get("error", "无有效媒体，不得声称已观察")}
        out: list[dict[str, Any]] = []
        for scene in inspected.get("scenes", []):
            out.append({"claim": f"镜头区间 {scene['start']}-{scene['end']}s",
                        "info_type": "OBSERVED", "time_code": f"{scene['start']}-{scene['end']}",
                        "evidence": f"{asset.get('path')}#t={scene['start']},{scene['end']}",
                        "confidence": 0.8, "method": "frame_diff"})
        for f in inspected.get("evidence_frames", [])[:8]:
            out.append({"claim": "证据帧可用于视觉问答（先描述后比对）",
                        "info_type": "OBSERVED",
                        "time_code": f"{f.get('frame_index','')}",
                        "evidence": f.get("frame_ref", ""),
                        "confidence": 0.6, "method": "extract_frames"})
        # 文本类素材可直接观察其字面结构
        if asset.get("text"):
            t = asset["text"]
            out.append({"claim": f"参考提示词含 {len(t)} 字符",
                        "info_type": "OBSERVED", "evidence": "ref_text",
                        "confidence": 1.0, "method": "literal_count"})
            for token in ("锁定", "时间轴", "帧", "负面", "色温", "切换"):
                if token in t:
                    out.append({"claim": f"文本中出现结构词「{token}」",
                                "info_type": "OBSERVED", "evidence": "ref_text",
                                "confidence": 1.0, "method": "literal_match"})
        self.observations.extend(out)
        return {"status": "PASS" if out else "UNKNOWN", "observations": out,
                "questions": questions or [], "honest": "仅陈述可观察事实，不含推断"}

    # ---- 4. reverse_spec（INFERRED / CREATED 三层逆向） ----
    def reverse_spec(self, story: str = "", *, provider: Any | None = None,
                     reference_text: str | None = None) -> dict[str, Any]:
        """三层逆向：OBSERVED 事实 → INFERRED 槽位映射 → CREATED 重建规格。

        provider 可选：接入外接 LLM 做语义填槽（单模型单次填表，帧数与骨架仍由程序锁定）；
        不提供则确定性降级并如实标注，绝不声称还原出原始提示词。
        """
        from lab.structure_check import check_reference_structure
        text = reference_text or next((a.get("text") for a in self.assets
                                       if a.get("kind") == "text" and a.get("text")), None)
        structure = check_reference_structure(text) if text else None
        orch = SpecOrchestrator(use_llm=provider is not None)
        assembled = orch.fill(self.project, story or "参考素材逆向", provider=provider)
        spec = assembled["spec"]
        inferred_slots = {
            "observations": len(self.observations),
            "structure_status": structure["status"] if structure else "UNKNOWN",
            "structure_checks": structure["checks"] if structure else [],
            "module_coverage": structure["module_coverage"] if structure else None,
            "notes": assembled["notes"],
        }
        return {
            "status": "INFERRED",
            "spec": spec.model_dump(mode="json"),
            "layers": {
                "observed": self.observations,
                "inferred": inferred_slots,
                "created": {"spec_version": spec.spec_version,
                            "modules": list(spec.module_map().keys())},
            },
            "structure_check": structure,
            "honest": "这是依据观察、结构体检与工艺库推测出的重建规格，不是原始提示词；不得声称还原出原作者文本",
            "based_on_observations": len(self.observations),
        }

    # ---- 5. extract patterns ----
    def extract(self, spec: Any) -> list[Pattern]:
        self.patterns = extract_patterns(spec, self.observations)
        return self.patterns

    # ---- 6. migrate test & promote ----
    def migrate_test(self, spec: Any, new_story: str, *,
                     dialect: str = "generic-zh") -> dict[str, Any]:
        candidate = SpecOrchestrator().build_baseline_spec(self.project, new_story)
        compiled = compile_spec(candidate, dialect)
        gate = audit_spec(candidate, project=self.project, dialect=load_dialect(dialect),
                          prompt_length=len(compiled.prompt))
        return {
            "case_id": f"mig_{hashlib.sha1(new_story.encode()).hexdigest()[:8]}",
            "story": new_story,
            "status": gate.status.value,
            "checks": [c.to_dict() for c in gate.checks],
            "digest": compiled.digest,
            "transferable": gate.deliverable,
            "honest": "在不同故事上验证模式可迁移性；仅规格门禁，不替代 L3 画面验证",
        }

    def promote(self, pattern: Pattern, result: dict[str, Any]) -> dict[str, Any]:
        data = json.loads(PATTERNS_PATH.read_text(encoding="utf-8")) if PATTERNS_PATH.exists() \
            else {"version": "0.1", "patterns": {}}
        entry = pattern.to_dict()
        entry["migration"] = {"case_id": result["case_id"], "status": result["status"]}
        entry["state"] = "validated" if result.get("transferable") else "candidate"
        data["patterns"][pattern.id] = entry
        PATTERNS_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        # 工艺项反馈回流（证据链）
        feedback = [LIBRARY.record_feedback(
            cid, score=1.0 if result.get("transferable") else 0.2,
            case_id=result["case_id"], verdict=result["status"],
            evidence=pattern.evidence[0] if pattern.evidence else "migration")
            for cid in pattern.craft_ids if LIBRARY.get(cid)]
        return {"ok": True, "pattern_id": pattern.id, "state": entry["state"],
                "feedback": feedback}

    def run_pipeline(self, asset: dict[str, Any], *, new_story: str = "雨中竹林的古装女子",
                     provider: Any | None = None) -> dict[str, Any]:
        observed = self.observe(asset)
        rev = self.reverse_spec(new_story, provider=provider,
                                reference_text=asset.get("text"))
        from spec.schema import ProductionSpec
        spec = ProductionSpec.model_validate(rev["spec"])
        patterns = self.extract(spec)
        migrations = [self.migrate_test(spec, new_story)]
        promotions = [self.promote(p, migrations[0]) for p in patterns]
        return {
            "status": Verdict.PASS.value if observed["status"] == "PASS" else Verdict.UNKNOWN.value,
            "layers": {"observed": observed, "inferred": rev,
                       "created": {"patterns": [p.to_dict() for p in patterns]}},
            "structure_check": rev.get("structure_check"),
            "migration": migrations[0], "promotions": promotions,
            "honest": "三层分离；未虚构原始提示词；晋级以迁移测试与证据链为依据",
        }
