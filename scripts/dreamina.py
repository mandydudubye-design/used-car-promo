#!/usr/bin/env python3
"""dreamina.py — 把素材和提示词交给即梦出图

本 Skill 不自己合成图片，所有成图都由即梦 Seedream 5.0 Flash（i2i）完成。
这里只做三件事：
1. 上传素材（车图、logo 图）到即梦画布，拿到节点 ID
2. 用参考图 + 提示词创建生图节点并提交
3. 等待结果并下载到本地

CLI 是唯一的执行事实来源：命令、参数、模型 ID 均以已安装的 dreamina-canvas 为准。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time

CLI = shutil.which("dreamina-canvas") or os.path.expanduser("~/.local/bin/dreamina-canvas")


class DreaminaError(RuntimeError):
    pass


def _run(args: list[str], timeout: int = 300, check: bool = True) -> dict:
    """执行 CLI 命令并解析 JSON 回执。"""
    if not os.path.exists(CLI):
        raise DreaminaError("未找到即梦 CLI，请先安装 dreamina-canvas")
    cmd = [CLI] + args + ["--format", "json", "--non-interactive"]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    out = proc.stdout.strip()
    if not out:
        if check and proc.returncode != 0:
            raise DreaminaError(f"命令失败（exit {proc.returncode}）：{(proc.stderr or '')[:400]}")
        return {}
    try:
        data = json.loads(out)
    except json.JSONDecodeError:
        if check:
            raise DreaminaError(f"无法解析回执：{out[:400]}")
        return {}
    if check and not data.get("ok"):
        err = data.get("error", {})
        raise DreaminaError(f"{err.get('message', '未知错误')}（code {err.get('code')}）")
    return data


def ensure_auth() -> dict:
    """检查登录态与账号。返回账号信息。"""
    data = _run(["auth", "account"], check=False)
    if not data.get("ok"):
        raise DreaminaError("即梦未登录或授权失效，请先执行 dreamina-canvas auth login")
    return data.get("data", {})


def current_canvas() -> str | None:
    """取当前绑定的画布 ID。"""
    data = _run(["canvas", "current"], check=False)
    cur = (data.get("data") or {}).get("currentCanvas") or {}
    return (cur.get("canvas") or {}).get("projectId")


def create_canvas(name: str) -> tuple[str, str]:
    """新建并绑定画布，返回 (projectId, webUrl)。"""
    data = _run(["canvas", "create", name, "--use", "--yes"])
    proj = data["data"]["project"]["projectId"]
    url = data["data"]["project"].get("webUrl", "")
    return proj, url


def upload(path: str, project_id: str, name: str | None = None) -> str:
    """上传素材到画布并建节点，返回 nodeId。"""
    args = ["resource", "upload", "--project-id", project_id,
            "--file", path, "--as-node", "--yes"]
    if name:
        args += ["--name", name]
    data = _run(args, timeout=600)
    node_id = (data.get("data") or {}).get("nodeId")
    if not node_id:
        raise DreaminaError(f"上传后未返回节点 ID：{json.dumps(data)[:300]}")
    return node_id


def generate(project_id: str, prompt: str, refs: list[str], ratio: str,
             title: str, model: str | None = None,
             resolution: str = "2K", count: int = 1,
             credit_ceiling: int | None = None,
             block: bool = True,
             background: str | None = None) -> dict:
    """创建生图节点并提交，返回回执（含 submitId 与报价）。

    ratio 与 resolution 都必须在目标模型支持范围内：
    - ratio 传 4:5 这类不支持的写法会被服务端静默回落到 1:1
    - 5.0 Lite 不支持 1.5K（只有 2K/4K）
    因此在本地统一做映射，避免花积分出一张比例或清晰度不对的图。

    background：图片背景设置，可选 auto / opaque / transparent。
    ⚠️ 只有部分模型支持这个参数（实测 seedream_5.5、N-3.0 支持，
    5.0 Lite / 5.0 Flash / 4.7 不支持，传了会被服务端拒绝）。
    传 None 表示不带该参数，走模型默认（auto）。

    block=True 时加 --wait，一条命令跑完「提交 + 等待」，
    回执里直接带 resourceId，省掉 operation wait 那一次往返。
    实测：合并前 3 次 CLI 调用，合并后 1 次，省约 5~8 秒固定开销。
    """
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import prompts
    if not model:
        model = prompts.DEFAULT_MODEL
    # 提示词里的十六进制色号会被 Seedream 当成要印上去的文字（实测出现过「会CC1333」）。
    # 这是唯一的发送口，在这里拦一次，比靠人记住规则可靠。
    prompts.assert_no_hex(prompt, where=f"（{title}）")
    ratio = prompts.resolve_ratio(ratio)
    resolution = prompts.resolve_resolution(resolution, model)

    args = [
        "node", "create", "image",
        "--project-id", project_id,
        "--mode", "i2i",
        "--model", model,
        "--ratio", ratio,
        "--resolution", resolution,
        "--count", str(count),
        "--prompt", prompt,
        "--title", title,
    ]
    for r in refs:
        args += ["--ref", f"node:{r}"]
    if background:
        args += ["--background", background]
    args.append("--run")
    if block:
        # --wait 必须配 --run，单独用会报 "--wait requires --run"
        args += ["--wait", "--interval", "2s"]
    if credit_ceiling is not None:
        args += ["--credit-ceiling", str(credit_ceiling)]
    args.append("--yes")

    cmd = [CLI] + args + ["--format", "json", "--non-interactive"]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
    out = proc.stdout.strip()
    data = json.loads(out) if out.startswith("{") else {}

    # 需要积分批准时 CLI 退 10，此时节点已保存但未扣费
    if proc.returncode == 10 or (data.get("creditConfirmation")):
        cc = data.get("creditConfirmation") or {}
        raise DreaminaError(
            f"需要积分批准：本次最多消耗 {cc.get('minimumCreditCeiling', '未知')} 积分。"
            f"节点已保存但未扣费。请确认后带 --credit-ceiling 重试。"
        )
    if proc.returncode != 0 or not data.get("ok"):
        err = data.get("error") or {}
        raise DreaminaError(
            f"提交失败（exit {proc.returncode}）：{err.get('message') or (proc.stderr or '')[:300]}"
        )
    return data


def wait(project_id: str, submit_id: str, timeout: int = 900) -> dict:
    """等待生成完成，返回含 Resource ID 的回执。"""
    return _run(["operation", "wait", submit_id, "--project-id", project_id],
                timeout=timeout)


def download(project_id: str, resource_id: str, out_path: str) -> str:
    """下载生成结果到本地。

    ⚠️ CLI 的 download 拒绝覆盖已有文件，会报
    "The download destination already exists."（code 7）。
    重跑同一路径时必然踩到，所以先把旧文件改名备份，再下载。
    """
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    if os.path.exists(out_path):
        bak = out_path + ".prev"
        os.replace(out_path, bak)
    _run(["resource", "download", resource_id, "--project-id", project_id,
          "--output", out_path], timeout=600)
    if not os.path.exists(out_path):
        raise DreaminaError(f"下载后未找到文件：{out_path}")
    return out_path


def run_job(project_id: str, prompt: str, refs: list[str], ratio: str,
            title: str, out_path: str, model: str | None = None,
            resolution: str = "2K", credit_ceiling: int | None = None,
            poll_max: int = 900, background: str | None = None) -> dict:
    """一次完整的出图流程：提交（含等待）→ 下载。

    走 --run --wait 合并通道：提交回执里通常已带 resourceId，
    直接下载即可，不必再发 operation wait。只有回执里确实没有 ID 时
    才补一次 wait —— 这是实测 33 秒出图的关键。

    background="transparent" 时产出透明背景 PNG（需 seedream_5.5 或 N-3.0）。

    返回 {"path": 本地路径, "nodeId", "submitId", "resourceId", "canvas"}
    """
    if not model:
        import prompts
        model = prompts.DEFAULT_MODEL
    res = generate(project_id, prompt, refs, ratio, title, model,
                   resolution, 1, credit_ceiling, block=True,
                   background=background)
    d = res.get("data") or {}
    sub = d.get("submission") or {}
    submit_id = sub.get("submitId") or sub.get("submissionId")
    node_id = (d.get("node") or {}).get("nodeId") or sub.get("nodeId")
    if not submit_id:
        raise DreaminaError(f"未返回 submitId：{json.dumps(d)[:300]}")

    # 优先从提交回执里直接取（--wait 已经等完了，ID 就在回执里）
    rid = _extract_resource_id(d) or _extract_resource_id(sub)
    if not rid:
        # 少数版本回执里不给 ID，才补一次 wait
        w = wait(project_id, submit_id, timeout=poll_max)
        wd = w.get("data") or {}
        rid = _extract_resource_id(wd)
    if not rid:
        raise DreaminaError(f"等待完成但未拿到资源 ID：{json.dumps(d)[:300]}")

    download(project_id, rid, out_path)
    return {"path": out_path, "nodeId": node_id, "submitId": submit_id,
            "resourceId": rid, "canvas": project_id}


def _extract_resource_id(wd: dict) -> str | None:
    """从 operation wait 的返回里取资源 ID。

    CLI 不同版本的字段形态不一致，实测可能是：
      {"resourceId": "..."} 或 {"resources": [{"resourceId": "..."}]}
    这里按顺序兼容，避免"明明成功了却说没拿到 ID"。
    """
    for k in ("resourceId", "selectedResourceId"):
        v = wd.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()

    for key in ("resources", "items"):
        arr = wd.get(key)
        if isinstance(arr, list):
            for it in arr:
                if isinstance(it, dict):
                    for k in ("resourceId", "id"):
                        v = it.get(k)
                        if isinstance(v, str) and v.strip():
                            return v.strip()
    return None


if __name__ == "__main__":
    acc = ensure_auth()
    print("账号：", acc.get("displayName"), "| 会员：", acc.get("isVip"),
          "| 积分：", acc.get("availableCredits"))
    print("当前画布：", current_canvas())
