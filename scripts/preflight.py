#!/usr/bin/env python3
"""preflight.py — Skill 启动前置检查

为什么要有它：业务同事第一次用这个 skill 时，最常见的问题是
「点了没反应」——其实是即梦没登录、Ardot 没授权、或者缺 Python 库。
以前这些问题要跑到一半才报错，浪费一次出图额度。

现在启动时统一检查，缺什么给什么命令，一次性列出来。

检查项：
  1. Python 依赖（Pillow / numpy / opencv / qrcode）
  2. 即梦 CLI（dreamina-canvas）+ 登录态 + 可用积分
  3. Ardot 授权（token 存在且未过期；过期自动刷新）
  4. 本地资源（品牌 logo / 小程序码 / 10 套主题 9:16 参考图）
  5. macOS Vision（OCR / 抠图；非 macOS 跳过）

用法：
  python3 scripts/preflight.py            # 检查并打印状态
  python3 scripts/preflight.py --fix      # 缺 Ardot 授权时自动起 OAuth 流程
  python3 scripts/preflight.py --quiet    # 只返回是否通过
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS = os.path.join(SKILL_DIR, "assets")
TOKEN_FILE = os.path.expanduser("~/.ardot_mcp/token.json")
ISSUER = "https://ardot.tencent.com"
ARDOT_CLIENT_ID = "01a2ac27-6f97-732f-97a5-e79fc15768f5"
ARDOT_PORT = 50360
ARDOT_REDIRECT = f"http://127.0.0.1:{ARDOT_PORT}/callback/DcD8E8LJbFmM"

OK, WARN, FAIL = "✅", "⚠️", "❌"


# ── 1. Python 依赖 ─────────────────────────────────────────
def check_python() -> list[tuple[str, str, str]]:
    out = []
    # 必需依赖
    for mod, name in (("PIL", "Pillow"), ("numpy", "numpy"),
                      ("cv2", "opencv-python-headless")):
        try:
            __import__(mod)
            out.append((name, OK, ""))
        except Exception:
            out.append((name, FAIL, f"pip install {name}"))
    # 可选：用联系方式生成二维码时才需要（默认用固定小程序码图片）
    try:
        __import__("qrcode")
        out.append(("qrcode（可选）", OK, ""))
    except Exception:
        out.append(("qrcode（可选）", WARN,
                    "仅「用联系方式生成二维码」时需要，可 pip install qrcode"))
    return out


# ── 2. 即梦 CLI ────────────────────────────────────────────
def check_dreamina() -> tuple[str, str, str]:
    cli = shutil.which("dreamina-canvas") or os.path.expanduser(
        "~/.local/bin/dreamina-canvas")
    if not os.path.exists(cli):
        return ("即梦 CLI", FAIL,
                "安装 dreamina-canvas（见 skill 文档「启动前准备」）")
    try:
        r = subprocess.run([cli, "auth", "account", "--format", "json",
                            "--non-interactive"],
                           capture_output=True, text=True, timeout=60)
        data = json.loads(r.stdout or "{}")
        if not data.get("ok"):
            return ("即梦登录", FAIL, "dreamina-canvas auth login")
        acc = data.get("data") or {}
        credits = acc.get("availableCredits", "?")
        return ("即梦登录", OK, f"账号 {acc.get('displayName','?')}，"
                                f"可用积分 {credits}")
    except Exception as e:
        return ("即梦登录", FAIL, f"dreamina-canvas auth login（{str(e)[:60]}）")


# ── 3. Ardot 授权 ──────────────────────────────────────────
def _ardot_token_valid() -> tuple[bool, str]:
    if not os.path.exists(TOKEN_FILE):
        return False, "未授权"
    try:
        t = json.load(open(TOKEN_FILE))
    except Exception as e:
        return False, f"token 损坏（{str(e)[:40]}）"
    if t.get("expires_at") and time.time() > t["expires_at"] - 60:
        return False, "token 已过期"
    if not t.get("access_token"):
        return False, "token 缺 access_token"
    return True, f"有效期至 {time.strftime('%Y-%m-%d %H:%M', time.localtime(t.get('expires_at', 0)))}"


def check_ardot(fix: bool = False) -> tuple[str, str, str]:
    ok, msg = _ardot_token_valid()
    if ok:
        return ("Ardot 授权", OK, msg)
    if fix:
        print("\n  启动 Ardot 授权流程，请在浏览器完成登录…")
        r = subprocess.run([sys.executable,
                            os.path.expanduser("~/.ardot_mcp/oauth.py")])
        if r.returncode == 0:
            ok2, msg2 = _ardot_token_valid()
            if ok2:
                return ("Ardot 授权", OK, msg2)
        return ("Ardot 授权", FAIL, "授权未完成，重跑 `python3 scripts/preflight.py --fix`")
    return ("Ardot 授权", FAIL, "运行 `python3 scripts/preflight.py --fix` 完成授权")


# ── 4. 本地资源 ────────────────────────────────────────────
def check_assets() -> list[tuple[str, str, str]]:
    out = []
    logo = os.path.join(ASSETS, "会享福二手车.png")
    qr = os.path.join(ASSETS, "会享福小程序码.png")
    out.append(("品牌 logo", OK if os.path.exists(logo) else FAIL,
                "" if os.path.exists(logo) else "缺 assets/会享福二手车.png"))
    out.append(("小程序码", OK if os.path.exists(qr) else FAIL,
                "" if os.path.exists(qr) else "缺 assets/会享福小程序码.png"))
    bg = os.path.join(ASSETS, "backgrounds")
    n = len([f for f in os.listdir(bg) if f.endswith("_9x16.jpg")]) \
        if os.path.isdir(bg) else 0
    out.append(("主题参考图", OK if n >= 10 else WARN,
                f"{n} 套 9:16（建议 10 套）"))
    return out


# ── 5. macOS Vision ────────────────────────────────────────
def check_vision() -> tuple[str, str, str]:
    if sys.platform != "darwin":
        return ("macOS Vision", WARN, "非 macOS，OCR/抠图不可用（可跳过）")
    try:
        sys.path.insert(0, os.path.join(SKILL_DIR, "scripts"))
        import vision
        return ("macOS Vision", OK if vision.available() else WARN,
                "" if vision.available() else "首次运行会自动编译")
    except Exception as e:
        return ("macOS Vision", WARN, f"{str(e)[:50]}")


def run(fix: bool = False) -> list[tuple[str, str, str]]:
    rows = []
    rows += check_python()
    rows.append(check_dreamina())
    rows.append(check_ardot(fix))
    rows += check_assets()
    rows.append(check_vision())
    return rows


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fix", action="store_true", help="缺授权时自动走 OAuth")
    ap.add_argument("--quiet", action="store_true", help="只输出是否通过")
    a = ap.parse_args()

    rows = run(fix=a.fix)
    failed = [r for r in rows if r[1] == FAIL]

    if not a.quiet:
        print("\n=== 启动前检查 ===")
        for name, status, detail in rows:
            print(f"  {status} {name:16s} {detail}")
        print("=" * 18)
        if failed:
            print(f"\n还有 {len(failed)} 项未就绪：")
            for name, _, detail in failed:
                print(f"  · {name}：{detail}")
            print("\n按提示处理完后重跑 `python3 scripts/preflight.py`。")
        else:
            print("全部就绪，可以开始使用。")

    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
