#!/usr/bin/env python3
"""config.py — 固定资产与默认约定

这里是「不变的东西」：
  · 小程序码（会享福二手车官方码）——朋友圈海报右下角固定使用
  · 二维码旁的引导文案
  · 品牌 logo

要换车不换码时，只改这里的路径即可。
"""
from __future__ import annotations

import os

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS = os.path.join(SKILL_DIR, "assets")

# ---- 固定资产 ----
LOGO = os.path.join(ASSETS, "会享福二手车.png")

# 会享福二手车小程序码（官方，绿色小程序标志）
# 不更换时，海报右下角固定放这一张
DEFAULT_QR = os.path.join(ASSETS, "会享福小程序码.png")

# 二维码旁边的引导语（固定，不更换时自动带上）
DEFAULT_QR_CAPTION = "扫码查看更多二手车源"

# 合规小字（朋友圈海报底部）
DEFAULT_NOTE = "检测依据 GB7258-2017 等国家标准 · 以门店书面协议为准"

# 默认出图参数
DEFAULT_KINDS = "poster"
DEFAULT_OUT = "output"


def qr_exists(path: str | None = None) -> bool:
    return os.path.exists(path or DEFAULT_QR)
