"""并发删除当前工作流的旧运行记录，默认保留最近 10 次。"""

import os
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
import requests

KEEP_RUNS = 10
MAX_WORKERS = 8
TIMEOUT = 20


def main():
    repository = os.environ["GITHUB_REPOSITORY"]
    workflow_ref = os.environ["GITHUB_WORKFLOW_REF"].split("@", 1)[0]
    token = os.environ.get("GH_TOKEN")
    if not token:
        print("未提供 GH_TOKEN，跳过运行记录清理")
        return

    api = f"https://api.github.com/repos/{repository}"
    session = requests.Session()
    session.headers.update(
        {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
    )

    # 通过工作流路径查找数字 ID，避免不同运行环境下的路径格式差异。
    response = session.get(f"{api}/actions/workflows", params={"per_page": 100}, timeout=TIMEOUT)
    response.raise_for_status()
    workflow = next(
        (
            item
            for item in response.json()["workflows"]
            if workflow_ref == item["path"]
            or workflow_ref.endswith("/" + item["path"])
            or workflow_ref == repository + "/" + item["path"]
        ),
        None,
    )
    if workflow is None:
        raise RuntimeError(f"找不到当前工作流：{workflow_ref}")
    workflow_id = workflow["id"]
    print(f"当前工作流：{workflow['name']}（ID: {workflow_id}）")

    runs = []
    page = 1
    while True:
        response = session.get(
            f"{api}/actions/workflows/{workflow_id}/runs",
            params={"per_page": 100, "page": page},
            timeout=TIMEOUT,
        )
        response.raise_for_status()
        batch = response.json().get("workflow_runs", [])
        runs.extend(batch)
        if len(batch) < 100:
            break
        page += 1

    stale_runs = runs[KEEP_RUNS:]
    print(
        f"当前工作流共 {len(runs)} 次运行，"
        f"保留 {min(KEEP_RUNS, len(runs))} 次，待清理 {len(stale_runs)} 次"
    )

    def delete(run):
        run_id = run["id"]
        try:
            result = session.delete(f"{api}/actions/runs/{run_id}", timeout=TIMEOUT)
            if result.status_code in (204, 404):
                return run_id, True, ""
            return run_id, False, f"HTTP {result.status_code}: {result.text[:200]}"
        except requests.RequestException as exc:
            return run_id, False, str(exc)

    failures = []
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        futures = [pool.submit(delete, run) for run in stale_runs]
        for future in as_completed(futures):
            run_id, ok, error = future.result()
            if not ok:
                failures.append((run_id, error))

    if failures:
        for run_id, error in failures:
            print(f"清理运行 {run_id} 失败：{error}", file=sys.stderr)
        raise RuntimeError(f"{len(failures)} 条运行记录清理失败")
    print(f"已清理 {len(stale_runs)} 条旧运行记录")


if __name__ == "__main__":
    main()
