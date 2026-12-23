"""五层架构统一 API：把「AIGC 视频创作大师」五层职责映射到 CineMind 真实模块。

挂载于 app.py 静态前端之前，所有端点输出四态与证据，不虚构外部工具已接通。
"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from core.truth_state import Project
from flow import DeliveryChecklist, FlowDispatcher
from memory.brain import BrainEntry, BrainLayer, DirectorBrain, MemoryStatus
from quality import QualityController
from routing import ProductionTeam
from workbench import ObsidianSync, Workbench, WorkflowCatalog


class BrainAddRequest(BaseModel):
    layer: str
    title: str
    content: str
    status: str = "candidate"
    scope: str = "global"
    tags: list[str] = Field(default_factory=list)
    source: str = ""


class RouteRequest(BaseModel):
    message: str
    init_checklist: bool = True


class ChecklistUpdateRequest(BaseModel):
    item_id: str
    status: str
    evidence: str = ""


class TeamPlanRequest(BaseModel):
    roles: list[str]


class AssetAddRequest(BaseModel):
    kind: str
    name: str
    content: str = ""
    location: str = ""
    tags: list[str] = Field(default_factory=list)
    source_project: str = ""


class WorkflowInvokeRequest(BaseModel):
    project_id: str
    message: str
    dialect: str = "generic-zh"


class KickoffRequest(BaseModel):
    brief: dict[str, Any] | None = None
    reference: str = ""


class BoardItemRequest(BaseModel):
    item: str
    path: str = ""
    note: str = ""


class BudgetRequest(BaseModel):
    ceiling: float | None = None
    usage: list[dict[str, Any]] = Field(default_factory=list)


class ConfirmRequest(BaseModel):
    gate: str
    by: str
    note: str = ""


class FinalQcRequest(BaseModel):
    clean_path: str = ""
    credited_path: str = ""
    sample_frames: int = 3


def overview() -> dict[str, Any]:
    brain = DirectorBrain().to_dict()
    team = ProductionTeam().inspect()
    return {
        "architecture": "CineMind 五层生产体系（对齐 AIGC 视频创作大师）",
        "layers": {
            "L1_记忆与审美": {"module": "memory.brain:DirectorBrain",
                          "status": "PASS" if brain["validated"] else "UNKNOWN",
                          "validated_entries": brain["validated"],
                          "obsidian_vault": brain["obsidian_vault"]},
            "L2_流程与调度": {"module": "flow.dispatcher:FlowDispatcher + flow.checklist",
                          "status": "PASS", "workflows": len(FlowDispatcher().workflows)},
            "L3_工具与执行": {"module": "routing.team:ProductionTeam",
                          "status": "PASS" if team["ready_roles"] else "UNKNOWN",
                          "ready_roles": team["ready_roles"], "total_roles": team["total_roles"]},
            "L4_素材与工作台": {"module": "workbench:*", "status": "PASS",
                            "summary": Workbench().summary(),
                            "obsidian": ObsidianSync().status()},
            "L5_质量与成本": {"module": "quality.gates:QualityController",
                          "status": "PASS", "checkpoints": 5},
        },
        "honest": "本地模块已落地；未配置能力档案/密钥的外部模型与 Obsidian/Orca 均标为 UNKNOWN，不宣称已接通",
    }


def register(app: FastAPI) -> None:
    def _project(pid: str) -> Project:
        from app import _get_project
        return _get_project(pid)

    @app.get("/api/five-layers")
    def five_layers_api() -> dict[str, Any]:
        return overview()

    # ---- L1 记忆与审美层 ----
    @app.get("/api/brain")
    def brain_api(q: str = "") -> dict[str, Any]:
        brain = DirectorBrain()
        hits = brain.search(q) if q else list(brain.entries.values())
        return {"status": "PASS", "counts": brain.to_dict()["counts"],
                "entries": [e.model_dump(mode="json") for e in hits]}

    @app.post("/api/brain", status_code=201)
    def brain_add_api(req: BrainAddRequest) -> dict[str, Any]:
        try:
            layer = BrainLayer(req.layer)
            status = MemoryStatus(req.status)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        brain = DirectorBrain()
        try:
            e = brain.add(BrainEntry(layer=layer, title=req.title, content=req.content,
                                     status=status, scope=req.scope, tags=req.tags,
                                     source=req.source))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        return {"status": "PASS", "entry": e.model_dump(mode="json")}

    @app.post("/api/brain/obsidian/import")
    def brain_import_api() -> dict[str, Any]:
        return DirectorBrain().import_obsidian()

    @app.post("/api/brain/obsidian/export")
    def brain_export_api() -> dict[str, Any]:
        return DirectorBrain().export_obsidian()

    # ---- L2 流程与调度层 ----
    @app.post("/api/projects/{project_id}/route")
    def route_api(project_id: str, req: RouteRequest) -> dict[str, Any]:
        p = _project(project_id)
        decision = FlowDispatcher().route(req.message, p.brief)
        out = decision.to_dict()
        if req.init_checklist:
            out["checklist"] = DeliveryChecklist(project_id).init(decision.workflow_id)
        return out

    @app.get("/api/projects/{project_id}/checklist")
    def checklist_api(project_id: str) -> dict[str, Any]:
        _project(project_id)
        return DeliveryChecklist(project_id).to_dict()

    @app.post("/api/projects/{project_id}/checklist")
    def checklist_update_api(project_id: str, req: ChecklistUpdateRequest) -> dict[str, Any]:
        _project(project_id)
        try:
            c = DeliveryChecklist(project_id).update(req.item_id, req.status, req.evidence)
        except (KeyError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        return {"status": "PASS", "item": c.model_dump(mode="json")}

    # ---- L3 工具与执行层 ----
    @app.get("/api/team")
    def team_api() -> dict[str, Any]:
        return ProductionTeam().inspect()

    @app.post("/api/team/plan")
    def team_plan_api(req: TeamPlanRequest) -> dict[str, Any]:
        try:
            return ProductionTeam().plan(req.roles).to_dict()
        except KeyError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    # ---- L4 素材与工作台层 ----
    @app.get("/api/workbench/assets")
    def assets_api(kind: str = "", q: str = "") -> dict[str, Any]:
        wb = Workbench()
        return {"status": "PASS", "summary": wb.summary(),
                "assets": wb.search(q) if q else wb.list(kind or None)}

    @app.post("/api/workbench/assets", status_code=201)
    def asset_add_api(req: AssetAddRequest) -> dict[str, Any]:
        try:
            return Workbench().add(kind=req.kind, name=req.name, content=req.content,
                                   location=req.location, tags=req.tags,
                                   source_project=req.source_project)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.get("/api/workbench/workflows")
    def workflows_api() -> dict[str, Any]:
        return {"status": "PASS", "workflows": WorkflowCatalog().list()}

    @app.post("/api/workbench/workflows/{workflow_id}/invoke")
    def workflow_invoke_api(workflow_id: str, req: WorkflowInvokeRequest) -> dict[str, Any]:
        p = _project(req.project_id)
        try:
            return WorkflowCatalog().invoke(workflow_id, project=p, message=req.message,
                                            dialect=req.dialect)
        except KeyError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.get("/api/workbench/obsidian")
    def obsidian_status_api() -> dict[str, Any]:
        return ObsidianSync().status()

    @app.post("/api/workbench/obsidian/pull")
    def obsidian_pull_api() -> dict[str, Any]:
        return ObsidianSync().pull()

    @app.post("/api/workbench/obsidian/push")
    def obsidian_push_api() -> dict[str, Any]:
        return ObsidianSync().push()

    # ---- L5 质量与成本层 ----
    @app.get("/api/projects/{project_id}/quality")
    def quality_api(project_id: str) -> dict[str, Any]:
        _project(project_id)
        return QualityController(project_id).to_dict()

    @app.post("/api/projects/{project_id}/quality/kickoff")
    def quality_kickoff_api(project_id: str, req: KickoffRequest) -> dict[str, Any]:
        p = _project(project_id)
        brief = {**p.brief, **(req.brief or {})}
        brief.setdefault("title", p.title)
        return QualityController(project_id).kickoff_alignment(brief, reference=req.reference)

    @app.post("/api/projects/{project_id}/quality/board")
    def quality_board_api(project_id: str, req: BoardItemRequest) -> dict[str, Any]:
        _project(project_id)
        try:
            return QualityController(project_id).add_board_item(
                req.item, path=req.path, note=req.note)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.post("/api/projects/{project_id}/quality/budget")
    def quality_budget_api(project_id: str, req: BudgetRequest) -> dict[str, Any]:
        _project(project_id)
        qc = QualityController(project_id)
        if req.usage:
            return qc.estimate_budget(ceiling=req.ceiling, usage=req.usage)
        return qc.budget or qc.estimate_budget(ceiling=req.ceiling, usage=[])

    @app.post("/api/projects/{project_id}/quality/confirm")
    def quality_confirm_api(project_id: str, req: ConfirmRequest) -> dict[str, Any]:
        _project(project_id)
        try:
            return QualityController(project_id).confirm(req.gate, by=req.by, note=req.note)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.post("/api/projects/{project_id}/quality/final-qc")
    def quality_final_api(project_id: str, req: FinalQcRequest) -> dict[str, Any]:
        _project(project_id)
        return QualityController(project_id).final_qc(
            clean_path=req.clean_path, credited_path=req.credited_path,
            sample_frames=req.sample_frames)

    @app.post("/api/projects/{project_id}/quality/closeout")
    def quality_closeout_api(project_id: str) -> dict[str, Any]:
        _project(project_id)
        return QualityController(project_id).closeout()
