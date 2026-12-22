"""通过 GitHub REST API (api.github.com) 推送本地已提交的文件。

背景：github.com 域名在本环境不通，但 api.github.com 可访问。
用 Git Data API：blob -> tree -> commit -> ref，一次提交全部文件。
token 从命令行参数传入，不写入任何文件。
"""

from __future__ import annotations

import base64
import json
import subprocess
import sys
import urllib.error
import urllib.request

TOKEN = sys.argv[1]
OWNER, REPO, BRANCH = "ttskying", "cinemind-ai", "main"
API = "https://api.github.com"


def api(method: str, path: str, body: dict | None = None) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        f"{API}{path}",
        data=data,
        method=method,
        headers={
            "Authorization": f"Bearer {TOKEN}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "cinemind-push",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")[:500]
        raise RuntimeError(f"{method} {path} -> HTTP {exc.code}: {detail}") from exc


def main() -> None:
    # 1. 本地文件清单（git HEAD 中的文件）
    files = subprocess.check_output(
        ["git", "-c", "core.quotepath=false", "ls-tree", "-r", "--name-only", "HEAD"],
        text=True,
    ).splitlines()
    print(f"本地文件数: {len(files)}")

    # 2. 逐个创建 blob
    tree_entries = []
    for i, rel in enumerate(files, 1):
        with open(rel, "rb") as fh:
            content = fh.read()
        blob = api(
            "POST",
            f"/repos/{OWNER}/{REPO}/git/blobs",
            {"content": base64.b64encode(content).decode(), "encoding": "base64"},
        )
        tree_entries.append(
            {"path": rel, "mode": "100644", "type": "blob", "sha": blob["sha"]}
        )
        if i % 10 == 0 or i == len(files):
            print(f"  已上传 blob {i}/{len(files)}")

    # 3. 获取 main 分支当前 commit SHA（auto_init 创建的初始提交）
    ref = api("GET", f"/repos/{OWNER}/{REPO}/git/ref/heads/{BRANCH}")
    base_sha = ref["object"]["sha"]
    print(f"基线 commit: {base_sha[:8]}")

    # 4. 创建 tree（基于基线 tree，覆盖全部文件）
    base_commit = api("GET", f"/repos/{OWNER}/{REPO}/git/commits/{base_sha}")
    base_tree = base_commit["tree"]["sha"]
    tree = api(
        "POST",
        f"/repos/{OWNER}/{REPO}/git/trees",
        {"base_tree": base_tree, "tree": tree_entries},
    )
    print(f"新 tree: {tree['sha'][:8]}")

    # 5. 创建 commit
    commit = api(
        "POST",
        f"/repos/{OWNER}/{REPO}/git/commits",
        {
            "message": "feat: CineMind AI 影视创作智能体完整实现 (M1-M9)",
            "tree": tree["sha"],
            "parents": [base_sha],
        },
    )
    print(f"新 commit: {commit['sha'][:8]}")

    # 6. 更新 ref
    api(
        "PATCH",
        f"/repos/{OWNER}/{REPO}/git/refs/heads/{BRANCH}",
        {"sha": commit["sha"], "force": False},
    )
    print("推送完成！")
    print(f"链接: https://github.com/{OWNER}/{REPO}")


if __name__ == "__main__":
    main()
