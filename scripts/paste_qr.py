#!/usr/bin/env python3
"""paste_qr.py — 在右下角盖一张白色卡片，贴入真实二维码

────────────────────────────────────────────────────────
为什么简化成「盖白卡 + 贴码」（把之前的检测逻辑全删了）
────────────────────────────────────────────────────────
之前写了 200 多行检测：找白块、算亮度、分列聚簇、方正度过滤、
两码间隙切分……越写越复杂，还经常误检（灰块检不到、
两块粘连、文字笔画混进来）。

这些复杂度的根源是一个错误假设：**要贴着模型画的预留区去贴码**。
但其实根本不需要贴得严丝合缝——只需要一件事：

  在右下角盖一块干净的白色卡片，然后把真码贴上去。

白色卡片是纯色矩形，我们自己画，位置尺寸完全可控，
不需要知道模型在哪里画了什么，也不需要检测。
模型那边只要「右下角别放重要内容」，就足够了。

这样一行代码能解决的事，不必用 200 行去猜。

────────────────────────────────────────────────────────
为什么二维码必须本地贴
────────────────────────────────────────────────────────
实测模型画的二维码是「装饰性伪码」：有码的样子，
码点分布像模像样，但扫描器读不出任何信息。
用户拿去发朋友圈，客户扫不出东西，这图就是废图。
所以二维码必须用原始图片贴上去，不能让模型「理解并重绘」。
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from PIL import Image, ImageDraw, ImageFont  # noqa: E402

# 卡片在画面上的相对尺寸（相对于画面短边）
CARD_PAD = 0.030      # 卡片内边距
CARD_RADIUS = 0.018   # 卡片圆角
QR_SIZE = 0.132       # 单个二维码边长
QR_GAP = 0.020        # 两码间隙
LABEL_GAP = 0.014     # 码到标签的距离
LABEL_SIZE = 0.021    # 标签字号
QUIET = 0.070         # 二维码静默区（相对码宽）
MARGIN = 0.045        # 卡片到画面边缘的距离


def _font(size: int):
    for p in ("/System/Library/Fonts/Hiragino Sans GB.ttc",
              "/System/Library/Fonts/STHeiti Medium.ttc",
              "/Library/Fonts/Arial Unicode.ttf"):
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                pass
    return None


def _load(path: str, size: int) -> Image.Image:
    """读二维码并补白边。静默区是扫码器能读的前提，不能省。"""
    im = Image.open(path).convert("RGBA")
    pad = int(size * QUIET)
    inner = size - pad * 2
    im = im.resize((inner, inner), Image.LANCZOS)
    canvas = Image.new("RGBA", (size, size), (255, 255, 255, 255))
    canvas.paste(im, (pad, pad), im)
    return canvas


def _fingerprint(path: str) -> str:
    """算图片内容指纹，用来判重。

    ⚠️ 实测踩坑（2026-12-24）：`--sales-qr` 传的销售二维码和默认的
    会享福小程序码其实是同一个文件（MD5 完全一致），结果右下角并排
    贴了两张一模一样的码，白卡还被撑宽一倍。同一张码只贴一次。
    """
    import hashlib
    try:
        with open(path, "rb") as f:
            return hashlib.md5(f.read()).hexdigest()
    except OSError:
        return path


def paste_qr(base_path: str, out_path: str,
             qr_image: str | None = None,
             sales_qr: str | None = None) -> dict:
    """在右下角画一张白色卡片，贴入 1~2 个真实二维码。

    卡片是纯白、带圆角、有轻微投影，看起来像一个设计过的模块，
    而不是一块裸露的方块。

    内容相同的两张码只贴一个 —— 并排两张一样的码只会让人困惑。
    """
    if not os.path.exists(base_path):
        raise FileNotFoundError(base_path)

    im = Image.open(base_path).convert("RGBA")
    W, H = im.size
    s = min(W, H)

    items = []
    seen: set[str] = set()
    for path, label in ((qr_image, "小程序码"), (sales_qr, "加销售")):
        if not path or not os.path.exists(path):
            continue
        fp = _fingerprint(path)
        if fp in seen:
            continue
        seen.add(fp)
        items.append((path, label))
    if not items:
        im.convert("RGB").save(out_path, "PNG")
        return {"path": out_path, "count": 0, "note": "无可贴二维码"}

    n = len(items)
    qr = int(s * QR_SIZE)
    gap = int(s * QR_GAP)
    lab = int(s * LABEL_SIZE)
    lab_gap = int(s * LABEL_GAP)
    pad = int(s * CARD_PAD)
    radius = int(s * CARD_RADIUS)
    margin = int(s * MARGIN)

    content_w = qr * n + gap * (n - 1)
    card_w = content_w + pad * 2
    card_h = qr + lab_gap + lab + pad * 2

    # 卡片位置：贴右下角
    card_l = W - margin - card_w
    card_t = H - margin - card_h

    # 投影：先叠一层半透明黑，再画白卡，看起来有层次
    shadow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle(
        (card_l + 4, card_t + 6, card_l + card_w + 4, card_t + card_h + 6),
        radius=radius, fill=(0, 0, 0, 70))
    im = Image.alpha_composite(im, shadow)

    d = ImageDraw.Draw(im)
    d.rounded_rectangle((card_l, card_t, card_l + card_w, card_t + card_h),
                        radius=radius, fill=(255, 255, 255, 255))

    font = _font(lab)
    for i, (path, label) in enumerate(items):
        x = card_l + pad + i * (qr + gap)
        y = card_t + pad
        code = _load(path, qr)
        im.paste(code, (x, y), code)
        if font:
            bb = d.textbbox((0, 0), label, font=font)
            tw = bb[2] - bb[0]
            d.text((x + (qr - tw) // 2, y + qr + lab_gap),
                   label, font=font, fill=(42, 42, 44))

    im.convert("RGB").save(out_path, "PNG")
    return {"path": out_path, "count": n,
            "card": {"l": card_l, "t": card_t,
                     "r": card_l + card_w, "b": card_t + card_h}}


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("用法：paste_qr.py <底图> <输出> [主码] [销售码]")
        sys.exit(1)
    print(paste_qr(sys.argv[1], sys.argv[2],
                   sys.argv[3] if len(sys.argv) > 3 else None,
                   sys.argv[4] if len(sys.argv) > 4 else None))
