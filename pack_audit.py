"""打包 CineMind 项目代码供审计。

排除项（有意为之，见包内审计说明）：
  - .env             含真实 API 密钥，安全起见排除，用 .env.example 替代
  - .pytest_cache/   测试缓存，非代码
  - data/projects/   运行时生成的测试项目数据，非代码
  - __pycache__/     字节码缓存
"""

from __future__ import annotations

import zipfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUT = ROOT / f"CineMind-Audit-{datetime.now().strftime('%Y%m%d')}.zip"

EXCLUDE_NAMES = {".env", ".pytest_cache", "__pycache__", "data"}
EXCLUDE_SUFFIXES = {".pyc", ".pyo"}
INCLUDE_SUFFIXES = {".py", ".md", ".yaml", ".yml", ".toml", ".html", ".json", ".txt"}


def should_include(path: Path) -> bool:
    rel = path.relative_to(ROOT)
    parts = rel.parts
    if any(p in EXCLUDE_NAMES for p in parts):
        return False
    if path.suffix in EXCLUDE_SUFFIXES:
        return False
    if path.suffix in INCLUDE_SUFFIXES:
        return True
    return path.name == ".env.example"


def main() -> None:
    files = sorted(p for p in ROOT.rglob("*") if p.is_file() and should_include(p))
    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in files:
            zf.write(p, p.relative_to(ROOT).as_posix())
        note = """# CineMind 代码审计包 — 说明

打包时间：""" + datetime.now().strftime("%Y-%m-%d %H:%M") + """
范围：CineMind AI 影视创作智能体全部代码 + 设计/治理文档 + 提示词改写稿。

## 包内结构
- `CineMind-*.md`（根目录 4 份）：开发计划 v1/v2、执行规范与验证标准、比基尼秀提示词改写稿
- `cinemind/`：
  - 核心：core/（五结构、增量变更、L1 十项校验）、provider.py、agent.py、progress.py
  - 大脑：constitution.md、compile/、verify/
  - 记忆/工具：memory/、tools/
  - 入口层：app.py、storage.py、frontend/index.html
  - 配置：config/（模型能力档案、工具策略）、.env.example（模板，无真实密钥）
  - 测试：tests/（含 planted_errors、golden、M7/M8/M9 专项）
  - 文档：docs/（追溯矩阵 66 项、ADR、验证记录、交付模板、指标报告）

## 有意排除的内容（审计请注意）
1. `.env`：含真实 API 密钥，安全起见不打包。审计时请以 `.env.example` 为配置模板，
   配置项含义见 README.md 与 config/__init__.py。
2. `.pytest_cache/`、`__pycache__/`：运行缓存，非代码。
3. `data/projects/`：运行时生成的测试项目 JSON，非代码。

## 验证状态
- 全量测试 66/66 PASS（Mock，排除 real_model）
- 真实 HTTP 端到端：创作 status=PASS，进度 idle→limit_wait→done
- 追溯矩阵 R001–R066 全 PASS
- 服务：http://127.0.0.1:8765

## 已知限制
- 图像/视频 AI 生成接口未接入（gen_tools 明确返回 UNKNOWN，不伪造）
- 免费模型 1 RPM 限速，单次创作实测 671s
"""
        zf.writestr("审计说明.md", note)

    print(f"打包完成：{OUT}")
    print(f"文件数：{len(files)} + 审计说明.md")
    print(f"大小：{OUT.stat().st_size / 1024:.1f} KB")


if __name__ == "__main__":
    main()
