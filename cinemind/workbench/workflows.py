"""标准工作流封装：视频复刻 / 动效宣传 / 科普拼贴 / AI 分镜短片（五层架构 §4）。

每个封装直接调用仓库内真实模块，返回四态结果与证据；不声称已调用未接通的外部模型。
"""

from __future__ import annotations

from typing import Any

from core.truth_state import Project
from flow.dispatcher import FlowDispatcher
from lab import ReferenceLab, check_reference_structure
from spec.orchestrator import SpecOrchestrator
from compile.spec_compiler import compile_spec, load_dialect
from verify.spec_auditor import audit_spec
from video import SegmentPlanner, build_stitch_plan, Compositor


class WorkflowCatalog:
    def __init__(self, dispatcher: FlowDispatcher | None = None):
        self.dispatcher = dispatcher or FlowDispatcher()

    def list(self) -> list[dict[str, Any]]:
        return self.dispatcher.list_workflows()

    def invoke(self, workflow_id: str, *, project: Project, message: str,
               dialect: str = "generic-zh") -> dict[str, Any]:
        if workflow_id not in self.dispatcher.workflows:
            raise KeyError(f"未知工作流：{workflow_id}")
        route = self.dispatcher.route(message, project.brief)
        if workflow_id == "replication":
            lab = ReferenceLab(project)
            ingest = lab.ingest(kind="text", text=message, analyze=True)
            pipe = lab.run_pipeline(ingest["asset"], new_story=message)
            return {"workflow": workflow_id, "status": pipe["status"],
                    "route": route.to_dict(), "pipeline": pipe}
        # 其余工作流统一走：规格组装 → 确定性编译 → Spec Gate → 结构体检
        spec = SpecOrchestrator().build_baseline_spec(project, message)
        compiled = compile_spec(spec, dialect)
        audit = audit_spec(spec, project=project, dialect=load_dialect(dialect),
                           prompt_length=len(compiled.prompt))
        struct = check_reference_structure(compiled.prompt)
        out: dict[str, Any] = {
            "workflow": workflow_id, "route": route.to_dict(),
            "status": audit.status.value if audit.status.value != "PASS" else struct["status"],
            "spec": spec.model_dump(mode="json"),
            "compiled_prompt": compiled.prompt, "compile": compiled.to_dict(),
            "spec_audit": audit.to_dict(), "structure_check": struct,
            "honest": "已完成程序级规格、门禁与结构体检；未调用外部生成模型，媒体效果待 L3 验证",
        }
        if workflow_id == "long_video":
            segs = SegmentPlanner(max_segment_seconds=5.0).plan(spec)
            stitch = build_stitch_plan(spec, segs)
            script = Compositor(fps=spec.params.fps).build_script(
                spec, segs, stitch, f"data/output/{project.id}.mp4")
            out["long_video"] = {"segments": len(segs), "stitch": stitch.to_dict(),
                                 "script": script.to_dict()}
        return out
