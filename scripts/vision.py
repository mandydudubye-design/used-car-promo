#!/usr/bin/env python3
"""vision.py — macOS Vision 封装：OCR 文本 / 带坐标 OCR / 前景抠图

首次调用自动用 swiftc 编译 scripts/vision_tool，产物缓存在 skill 的 .bin 下。
非 macOS 或缺少 swiftc 时，OCR 相关函数返回 None，由调用方降级。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(SKILL_DIR, "scripts", "vision_tool.swift")
BIN_DIR = os.path.join(SKILL_DIR, ".bin")
BIN = os.path.join(BIN_DIR, "vision_tool")

_checked = False
_available = False


def _ensure_bin() -> bool:
    """确保 vision_tool 二进制存在，返回是否可用。"""
    global _checked, _available
    if _checked:
        return _available
    _checked = True

    if sys.platform != "darwin":
        _available = False
        return False
    if not shutil.which("swiftc"):
        _available = False
        return False

    need_build = True
    if os.path.exists(BIN):
        try:
            need_build = os.path.getmtime(BIN) < os.path.getmtime(SRC)
        except OSError:
            need_build = True
    if need_build:
        os.makedirs(BIN_DIR, exist_ok=True)
        proc = subprocess.run(
            ["swiftc", "-O", SRC, "-o", BIN],
            capture_output=True, text=True, timeout=300,
        )
        if proc.returncode != 0:
            print(f"[vision] 编译失败，OCR 不可用：{proc.stderr[:400]}", file=sys.stderr)
            _available = False
            return False
    _available = os.path.exists(BIN)
    return _available


def available() -> bool:
    return _ensure_bin()


def ocr_text(path: str) -> str | None:
    """识别图片中的文字，按行返回。失败返回 None。"""
    if not _ensure_bin():
        return None
    proc = subprocess.run([BIN, "ocr", path], capture_output=True, text=True, timeout=300)
    if proc.returncode != 0:
        return None
    return proc.stdout


def ocr_boxes(path: str) -> list[dict] | None:
    """识别图片文字并返回坐标（归一化 0~1，原点左下）。"""
    if not _ensure_bin():
        return None
    proc = subprocess.run([BIN, "ocrbox", path], capture_output=True, text=True, timeout=300)
    if proc.returncode != 0:
        return None
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError:
        return None


def cutout(src: str, dst: str) -> bool:
    """把主体从背景中抠出，输出带 alpha 的 PNG。"""
    if not _ensure_bin():
        return False
    proc = subprocess.run([BIN, "cutout", src, dst], capture_output=True, text=True, timeout=300)
    return proc.returncode == 0 and os.path.exists(dst)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("usage: vision.py <img> [out.png]", file=sys.stderr)
        sys.exit(2)
    src = sys.argv[1]
    if len(sys.argv) >= 3:
        ok = cutout(src, sys.argv[2])
        print("cutout:", "ok" if ok else "failed")
    else:
        txt = ocr_text(src)
        print(txt if txt is not None else "(OCR 不可用)")
