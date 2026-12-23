"""参考提示词确定性结构体检（范式库第一步）。

依据：用户诊断「范式库：确定性结构体检 + LLM 三层逆向 + 规则注入 Agent」。
纪律：
  - 纯确定性、不调用 LLM、不臆造原提示词；
  - 只陈述文本中可观察的结构事实（OBSERVED），判定用四态；
  - 与 Spec Gate 共享同一套抽象词与模块语义，避免两套标准。
"""

from __future__ import annotations

import re
from typing import Any

from compile.spec_compiler import load_dialect
from core.truth_state import Verdict
from craft import detect_abstract_terms

MODULE_MARKERS: dict[str, tuple[str, ...]] = {
    "M01": ("生成参数", "总帧数", "帧率", "时长", "duration", "fps"),
    "M02": ("风格", "style lock", "风格锁定语", "胶片"),
    "M03": ("身份锁定", "immutable", "人物", "五官"),
    "M04": ("美术", "空间", "陈设", "材质"),
    "M05": ("景别", "角度", "焦段", "运镜", "构图"),
    "M06": ("光源", "光位", "色温曲线", "光比"),
    "M07": ("时间轴", "分镜", "阶段", "start_frame"),
    "M08": ("微表情", "表演", "台词", "入镜状态", "出镜状态"),
    "M09": ("触发", "载体", "方向", "完成方式", "锚帧"),
    "M10": ("音乐曲线", "音效", "节拍同步"),
    "M11": ("正向动作", "负面词", "负面提示"),
    "M12": ("程序验收", "视觉验收", "证据帧", "四态结论"),
}


def check_reference_structure(text: str, *, dialect: str = "generic-zh") -> dict[str, Any]:
    """对参考提示词文本做确定性结构体检，输出四态与逐项证据。"""
    low = text.lower()
    checks: list[dict[str, str]] = []

    def add(name: str, ok: bool | None, detail: str, evidence: str = "") -> None:
        status = Verdict.UNKNOWN.value if ok is None else (
            Verdict.PASS.value if ok else Verdict.FAIL.value)
        checks.append({"check": name, "status": status, "detail": detail,
                       "evidence": evidence[:200], "info_type": "OBSERVED"})

    # 1. 12 模块覆盖
    found = {k: [m for m in marks if m in low] for k, marks in MODULE_MARKERS.items()}
    present = [k for k, v in found.items() if v]
    missing = [k for k, v in found.items() if not v]
    add("module_coverage", not missing,
        f"参考文本命中 {len(present)}/12 模块" + (f"；未命中：{','.join(missing)}" if missing else ""),
        ",".join(f"{k}={','.join(v[:2])}" for k, v in found.items() if v))

    # 2. 时间轴与帧数等式（兼容帧号方言与秒数方言）
    has_frames = bool(re.search(r"总帧数|frames\s*=|帧数\s*[:：]", text))
    stages = re.findall(r"\[s\d+\]\s*帧\s*(\d+)-(\d+)", text)
    secs = re.findall(r"\[s\d+\]\s*([\d.]+)-([\d.]+)s", text)
    if stages:
        contiguous = all(int(stages[i][1]) + 1 == int(stages[i + 1][0])
                         for i in range(len(stages) - 1))
        detail = (f"检出 {len(stages)} 个帧号阶段且首尾相接" if contiguous
                  else "阶段帧号不连续")
        evidence = ";".join(f"{a}-{b}" for a, b in stages[:8])
    elif secs:
        contiguous = all(abs(float(secs[i][1]) - float(secs[i + 1][0])) < 1e-6
                         for i in range(len(secs) - 1))
        detail = (f"检出 {len(secs)} 个秒数阶段且首尾相接" if contiguous
                  else "阶段秒数不连续")
        evidence = ";".join(f"{a}-{b}s" for a, b in secs[:8])
    else:
        contiguous, detail, evidence = None, "未检出阶段时间码（无法判定首尾相接）", ""
    add("frame_equation", has_frames,
        "存在总帧数/帧率声明" if has_frames else "未检出总帧数声明（时间轴可能靠模型自由决定）",
        "总帧数(程序计算)" if has_frames else "")
    add("timeline_contiguous", contiguous, detail, evidence)

    # 3. 变化四元组与受控完成方式（负面约束中的禁用词是合规双写，不算违规）
    quad = all(k in text for k in ("触发", "载体", "方向", "完成方式"))
    # 仅检查 M09 变化完成方式中的正向描述，避免把 M11 负面词与 M12 验收项误判为违规
    m09 = ""
    for block in text.split("【M"):
        if block.startswith("09"):
            m09 = block.split("【")[0]
            break
    positive_lines = [ln for ln in m09.splitlines()
                      if "完成方式=" in ln] if m09 else []
    forbidden = [w for w in ("morph", "melt", "融化", "渐变变形")
                 if w in "\n".join(positive_lines).lower()]
    add("change_quadruple", quad,
        "四元组字段齐全" if quad else "缺少触发/载体/方向/完成方式中的字段",
        "trigger/carrier/direction/completion")
    add("completion_allowed", not forbidden,
        f"正向动作中检出不受控形变词：{','.join(forbidden)}" if forbidden
        else "未检出不受控形变词（负面约束中的禁用词为合规双写）",
        ",".join(forbidden))

    # 4. 风险双写
    dbl = "正向动作" in text and "负面词" in text
    add("risk_double_write", dbl,
        "正向动作与负面词成对出现" if dbl else "未见正向动作+负面词成对结构",
        "RiskPair")

    # 5. 曲线绑定
    curve = bool(re.search(r"curve_id|[情绪色温音乐]曲线\s*[:：]", text))
    add("curve_binding", curve,
        "存在情绪/色温/音乐曲线声明" if curve else "未检出曲线绑定",
        "curve_id")

    # 6. 全局锁定
    lock = "身份锁定" in text or "风格锁定语" in text
    add("global_lock", lock,
        "存在全局身份/风格锁定语" if lock else "未检出全局锁定语",
        "identity_lock / style_lock")

    # 7. 抽象词检测（复用工艺库口径）
    dialect_ids = list(load_dialect(dialect).get("sections", {}))
    abstract = detect_abstract_terms(text)
    add("abstract_word_detection", abstract["status"] == "PASS",
        abstract["detail"] + f"（方言段数={len(dialect_ids)}）",
        ",".join(abstract["hits"]))

    status = Verdict.PASS.value
    if any(c["status"] == Verdict.FAIL.value for c in checks):
        status = Verdict.FAIL.value
    elif any(c["status"] == Verdict.UNKNOWN.value for c in checks):
        status = Verdict.UNKNOWN.value
    return {
        "status": status,
        "checks": checks,
        "counts": {s.value: sum(1 for c in checks if c["status"] == s.value) for s in Verdict},
        "module_coverage": {"present": present, "missing": missing,
                            "rate": round(len(present) / 12, 3)},
        "info_type": "OBSERVED",
        "honest": "这是参考文本的确定性结构体检，只陈述字面可观察事实，不是原提示词还原",
    }
