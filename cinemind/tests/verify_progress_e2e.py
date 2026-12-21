"""真实 HTTP 端到端验证：创作期间 /api/progress/{id} 的阶段变化。

前置：服务已启动在 127.0.0.1:8765。
用法：python tests/verify_progress_e2e.py
说明：本脚本发起真实 LLM 创作（免费模型 1 RPM），会等待限速窗口。
"""

from __future__ import annotations

import threading
import time

import httpx

BASE = "http://127.0.0.1:8765"
PID = "PROGRESS_E2E"


def main() -> None:
    with httpx.Client(timeout=10, trust_env=False) as client:
        r = client.post(
            f"{BASE}/api/projects",
            json={
                "id": PID,
                "title": "进度验证",
                "brief": {"logline": "霓虹雨夜的都市短片", "duration": 30},
            },
        )
        print(f"[create] {r.status_code} {r.text[:120]}", flush=True)

    result: dict[str, object] = {}

    def do_chat() -> None:
        try:
            rr = httpx.post(
                f"{BASE}/api/projects/{PID}/chat",
                json={"message": "创作一段霓虹雨夜的都市短片", "enable_l2": False},
                timeout=300,
                trust_env=False,
            )
            result["status"] = rr.status_code
            result["body"] = rr.text[:600]
        except Exception as exc:  # noqa: BLE001
            result["error"] = str(exc)

    worker = threading.Thread(target=do_chat, daemon=True)
    worker.start()

    seen: list[str] = []
    with httpx.Client(timeout=5, trust_env=False) as client:
        # 免费模型 1 RPM + reasoning 长创作可能耗时 10 分钟以上，窗口留足
        for i in range(900):
            try:
                p = client.get(f"{BASE}/api/progress/{PID}").json()
            except Exception as exc:  # noqa: BLE001
                print(f"[poll {i}s] error: {exc}", flush=True)
                break
            stage = str(p.get("stage", "?"))
            if not seen or seen[-1] != stage:
                seen.append(stage)
                print(
                    f"[poll {i}s] stage={stage} status={p.get('status')} "
                    f"label={p.get('label')} detail={p.get('detail')} "
                    f"wait={p.get('wait_remaining')}",
                    flush=True,
                )
            if p.get("status") in ("done", "error"):
                break
            time.sleep(1)

    # 回收创作线程结果（daemon 线程随主进程退出，必须显式 join）
    worker.join(timeout=180)

    print(f"[chat] status={result.get('status')} error={result.get('error')}", flush=True)
    print(f"[chat] body={str(result.get('body', ''))[:400]}", flush=True)
    print(f"[stages] {' -> '.join(seen)}", flush=True)


if __name__ == "__main__":
    main()
