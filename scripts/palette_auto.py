#!/usr/bin/env python3
"""palette_auto.py — 按底图实测亮度自动决定文字配色与标签样式。

2026-12-29 用户反馈：
  · 文字颜色必须跟背景有区分度（对比度），红底不能再用红字/红标签
  · 参数文字要看得清
  · 深色背景用白字

做法：
  1. 按文字区逐区实测 sRGB 亮度，算黑字/白字对比度，取更优方案
  2. 红底（R 明显高于 G、B）强制白字 + 金标，绝不用红
  3. 对比度不足 4.5 时，只在文字区（顶部 0~46%、底部 82~100%）
     叠自适应强度的深色蒙版，车区不动
  4. 底部区单独判断（footer 常与顶部明暗相反）
"""
from __future__ import annotations

import numpy as np
from PIL import Image

BANDS = {
    "brand":  (0.03, 0.055),
    "title":  (0.095, 0.18),
    "sub":    (0.18, 0.215),
    "info":   (0.24, 0.36),
    "tags":   (0.355, 0.40),
    "footer": (0.86, 0.96),
}
WHITE = (255, 255, 255)
BLACK = (20, 20, 20)
RED = (230, 43, 71)
GOLD = (255, 200, 90)
NAVY = (15, 45, 80)          # 蓝底强调色：深海军蓝
BLUE_ACCENT = (18, 52, 96)
AA = 4.5


def _lin(c):
    c = c / 255.0
    return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4


def rel_lum(rgb):
    return 0.2126 * _lin(rgb[0]) + 0.7152 * _lin(rgb[1]) + 0.0722 * _lin(rgb[2])


def contrast(a, b):
    la, lb = rel_lum(a), rel_lum(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


def band_lum(img_path: str) -> dict:
    im = Image.open(img_path).convert("RGB").resize((270, 480))
    a = np.asarray(im).astype(float)
    out = {}
    for k, (y0, y1) in BANDS.items():
        r = a[int(y0 * 480):int(y1 * 480)]
        rgb = tuple(int(v) for v in r.reshape(-1, 3).mean(0))
        out[k] = {"rgb": rgb, "lum": float(rel_lum(rgb))}
    return out


def _is_red_bg(b: dict) -> bool:
    for k in ("title", "info", "footer"):
        r, g, bl = b[k]["rgb"]
        if r > 120 and r - g > 55 and r - bl > 55:
            return True
    return False


def _is_blue_bg(b: dict) -> bool:
    """底色是否偏蓝：B 明显高于 R，且不是暖色。"""
    for k in ("title", "info", "footer"):
        r, g, bl = b[k]["rgb"]
        if bl > 120 and bl - r > 40 and bl >= g:
            return True
    return False


def choose_text_colors(img_path: str) -> dict:
    b = band_lum(img_path)
    worst_black = min(contrast(BLACK, b[k]["rgb"]) for k in BANDS)
    worst_white = min(contrast(WHITE, b[k]["rgb"]) for k in BANDS)
    if _is_red_bg(b):
        return {"theme": "dark", "ink": WHITE, "accent": GOLD,
                "muted": (240, 226, 200), "worst": worst_white, "red_bg": True}
    if _is_blue_bg(b) and worst_black >= 3.0:
        # 蓝底：重点色用亮金（只用于实心色块：徽章/标签/分隔线），
        # 副标题仍用深色文字，避免金底上金字看不清
        return {"theme": "light", "ink": BLACK, "accent": GOLD,
                "sub": (15, 45, 80), "muted": (45, 70, 100),
                "worst": worst_black, "red_bg": False, "blue_bg": True}
    if worst_black >= AA and worst_black >= worst_white:
        return {"theme": "light", "ink": BLACK, "accent": RED,
                "muted": (70, 70, 70), "worst": worst_black, "red_bg": False}
    if worst_white >= worst_black:
        return {"theme": "dark", "ink": WHITE, "accent": GOLD,
                "muted": (215, 220, 228), "worst": worst_white,
                "red_bg": False, "blue_bg": False}
    return {"theme": "light", "ink": BLACK, "accent": RED,
            "muted": (70, 70, 70), "worst": worst_black,
            "red_bg": False, "blue_bg": False}


def choose_tag_style(img_path: str, colors: dict) -> dict:
    if colors.get("blue_bg"):
        # 蓝底标签：亮金实心底 + 深字，做视觉重点
        return {"fill": GOLD, "ink": (25, 30, 40), "stroke": None,
                "contrast": round(contrast((25, 30, 40), GOLD), 2)}
    if colors.get("red_bg") or colors["theme"] == "dark":
        return {"fill": GOLD, "ink": (20, 20, 20), "stroke": None,
                "contrast": round(contrast((20, 20, 20), GOLD), 2)}
    return {"fill": RED, "ink": WHITE, "stroke": None,
            "contrast": round(contrast(WHITE, RED), 2)}


def footer_colors(img_path: str, colors: dict) -> dict:
    """底部区单独判断：footer 常与顶部明暗相反。"""
    b = band_lum(img_path)["footer"]
    if colors.get("red_bg"):
        return {"ink": WHITE, "muted": (240, 226, 200)}
    if contrast(BLACK, b["rgb"]) >= contrast(WHITE, b["rgb"]):
        return {"ink": BLACK, "muted": (70, 70, 70)}
    return {"ink": WHITE, "muted": (215, 220, 228)}


def add_text_scrim(img_path: str, out_path: str, alpha: float = 0.55,
                   color=(10, 12, 16)) -> str:
    im = Image.open(img_path).convert("RGB")
    a = np.asarray(im).astype(np.float32)
    h, w, _ = a.shape
    yy = np.linspace(0, 1, h)[:, None, None]
    top = np.clip(1 - yy / 0.46, 0, 1) ** 1.3 * alpha
    bot = np.clip((yy - 0.82) / 0.18, 0, 1) ** 1.3 * alpha
    m = np.maximum(top, bot)
    dark = np.array(color, np.float32)
    out = a * (1 - m) + dark * m
    Image.fromarray(np.clip(out, 0, 255).astype(np.uint8)).save(out_path)
    return out_path


def report(img_path: str) -> str:
    """一行摘要，验收用：背景类型 + 配色 + 对比度。"""
    c = choose_text_colors(img_path)
    t = choose_tag_style(img_path, c)
    f = footer_colors(img_path, c)
    bg = "red" if c.get("red_bg") else ("blue" if c.get("blue_bg") else c["theme"])
    return (f"bg={bg} worst={c['worst']:.1f} ink={c['ink']} "
            f"accent={c['accent']} footer={f['ink']} tag={t['fill']}")


if __name__ == "__main__":
    import sys
    for p in sys.argv[1:]:
        print(p, report(p))
