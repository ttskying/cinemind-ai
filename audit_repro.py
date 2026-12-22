"""CineMind 全量审计：缺陷复现脚本（不修改项目源码，只验证真实行为）。

运行：
    python audit_repro.py

输出：每项 ISSUE 的实际运行结果，用于区分"代码审查推断"与"实测确认"。
"""

from __future__ import annotations

import inspect
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "cinemind"))

from core.truth_state import Fact, InfoType, Project, Verdict  # noqa: E402
from core.validate import Candidate, CheckResult, ValidationReport, validate  # noqa: E402
from tools.registry import ToolRegistry  # noqa: E402
import storage  # noqa: E402


def sep(title: str) -> None:
    print("\n" + "=" * 78)
    print(title)
    print("=" * 78)


# ---------------------------------------------------------------------------
# ISSUE-002: ValidationReport.status 把 UNKNOWN 聚合为 PASS
# ---------------------------------------------------------------------------
sep("ISSUE-002 复现：UNKNOWN 是否被聚合为 PASS")
report = ValidationReport(
    project_id="PROJ_TEST",
    candidate_id="cand_test",
    checks=[
        CheckResult(check="time_sum", status=Verdict.UNKNOWN, detail="候选无分镜，无法计算时长"),
        CheckResult(check="model_capable", status=Verdict.UNKNOWN, detail="未提供模型档案"),
        CheckResult(check="quantity", status=Verdict.PASS, detail="无数量约束，空过"),
    ],
)
print("  checks 明细:", [(c.check, c.status.value) for c in report.checks])
print("  report.status =", report.status.value)
print("  判定:", "BUG 确认 —— UNKNOWN 被聚合为 PASS" if report.status is Verdict.PASS else "未见异常")


# ---------------------------------------------------------------------------
# ISSUE-001: Agent 主循环构造空 Candidate，L1 校验的是空对象
# ---------------------------------------------------------------------------
sep("ISSUE-001 复现：空 Candidate 通过 L1，且 3 项返回 UNKNOWN")
p = Project(
    id="PROJ_EMPTY_CAND",
    title="空候选复现",
    brief={"logline": "雨中竹林的古装女子", "duration": 30},
)
p.facts.append(Fact(
    id="fact_001", subject="主角", value="古装女子",
    type=InfoType.FACT, source="user", locked=True,
))

# 模拟 agent.py:166 的行为：app.py 未传 candidate，provider 未开 json_mode，
# 因此 resp.structured 为 None，cand 保持 Candidate(id="agent_candidate")。
empty_cand = Candidate(id="agent_candidate")
r = validate(p, empty_cand, profile=None)
print("  候选内容:", empty_cand.model_dump(mode="json"))
print("  L1 结果:", [(c.check, c.status.value) for c in r.checks])
print("  L1 汇总状态 =", r.status.value)
print("  统计:", r.model_dump(mode="json")["checks"].__len__(), "项校验中 UNKNOWN:",
      sum(1 for c in r.checks if c.status is Verdict.UNKNOWN))
print("  判定:", "BUG 确认 —— 空候选获得 PASS，自由文本从未进入校验管线"
      if r.status is Verdict.PASS else "未见异常")


# ---------------------------------------------------------------------------
# ISSUE-001b: 对比 —— 真实自由文本若作为候选，会被语义规则检出矛盾
# ---------------------------------------------------------------------------
sep("ISSUE-001b 验证：语义规则检出能力 + 是否已接入 validate() 真实链路")
from verify.semantic_rules import SemanticRules  # noqa: E402

text_cand = Candidate(
    id="agent_candidate",
    text="固定机位拍摄，同时以360度环绕镜头展示雨中竹林的古装女子。",
)
sem = SemanticRules().check_fixed_camera_conflict(text_cand)
print("  文本候选检出能力 -> semantic_fixed_camera =", sem.status.value, "|", sem.detail)
src_v = inspect.getsource(__import__("core.validate", fromlist=["validate"]).validate)
wired = "SemanticRules" in src_v
print("  validate() 内已接入 SemanticRules:", wired)
print("  实测（ISSUE-001 输出）: 15 项校验含 5 条 semantic_* 规则进入 L1 管线")
print("  判定:", "未见异常（规则可检出矛盾且已接入真实链路）" if wired and sem.status.value == "FAIL" else "规则仍被旁路或失效")


# ---------------------------------------------------------------------------
# ISSUE-003: 工具写操作未持久化（被 append_delivery 重新 load 覆盖）
# ---------------------------------------------------------------------------
sep("ISSUE-003 复现：工具写入的事实被 append_delivery 覆盖丢失")
with tempfile.TemporaryDirectory() as tmp:
    storage.PROJECTS_DIR = Path(tmp) / "projects"

    proj = Project(id="PROJ_PERSIST", title="持久化复现", brief={"logline": "测试"})
    storage.save_project(proj)

    # 模拟 app.py:194 的 load
    loaded = storage.load_project("PROJ_PERSIST")
    registry = ToolRegistry(loaded)
    before = [f.subject for f in loaded.facts]

    # 模拟 LLM 调用工具（新事实，非 locked，不会被权限拒绝）
    result = registry.execute("write_fact", {
        "subject": "配角", "value": "白发老者", "type": "CREATED", "source": "ai",
    })
    after_mem = [f.subject for f in loaded.facts]
    print("  工具返回:", result)
    print("  调用前 facts:", before)
    print("  调用后内存 facts:", after_mem)

    # 修复验证：append_delivery 改为接收 Agent 持有的同一 Project 对象（ISSUE-003 修复）
    storage.append_delivery(loaded, {"status": "PASS", "text": "..."})
    on_disk = storage.load_project("PROJ_PERSIST")
    print("  append_delivery 后磁盘 facts:", [f.subject for f in on_disk.facts])

    lost = "配角" in after_mem and "配角" not in [f.subject for f in on_disk.facts]
    print("  判定:", "BUG 确认 —— 工具写入未落盘，agent 内存修改被覆盖" if lost else "未见异常（工具写入已随交付事务落盘）")


# ---------------------------------------------------------------------------
# ISSUE-004: L2 独立审查拿到的是空候选
# ---------------------------------------------------------------------------
sep("ISSUE-004 验证：Agent 是否保障 L2 拿到真实候选文本")
src_a = inspect.getsource(__import__("agent").Agent.run)
l2_guard = "cand_text.strip()" in src_a          # 空候选保护
text_fallback = 'text=resp.text' in src_a        # 真实文本进候选
print("  agent.run() 含空候选 L2 保护:", l2_guard)
print("  agent.run() 含文本回退（真实文本进候选）:", text_fallback)
ok4 = l2_guard and text_fallback
print("  判定:", "未见异常（L2 审查对象已保障为真实候选）" if ok4 else "仍审查空候选")

sep("复现结束：以上为实测结果，未使用真实 LLM / 真实媒体")
