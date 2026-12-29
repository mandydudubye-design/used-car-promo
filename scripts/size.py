#!/usr/bin/env python3
"""size.py — 尺寸规格库与场景推荐

核心问题：即梦只支持有限的几种比例（1:1 / 3:4 / 16:9 / 4:3 / 9:16 / 2:3 / 3:2 / 21:9），
而真实投放需要的尺寸远不止这些（朋友圈 4:5、微信头图 2.35:1 等）。

所以流程拆成两步：
  1. 按「最接近的即梦比例」出图（留足构图余量）
  2. 程序裁切到目标像素尺寸

这样尺寸可以自由加，不受即梦限制。

场景推荐逻辑：告诉用户「你要发哪儿」，直接给出该平台最合适的尺寸，
而不是甩一堆 1080×1920 这种数字让人自己算。
"""
from __future__ import annotations

# ────────────────────────────────────────────────────────────
# 尺寸表：key 是内部标识，含中文名、像素、用途、即梦比例
# ────────────────────────────────────────────────────────────
SIZES = {
    # ── 朋友圈 ──
    # 9:16 设为默认：手机全屏竖版，一屏占满，比 4:5 更有冲击力，
    # 也方便在下方多放一栏检测/保障信息。Ardot 画布直接用这个像素。
    "moments-9x16": {
        "name": "朋友圈竖版 9:16",
        "w": 1080, "h": 1920,
        "scene": "moments",
        "desc": "手机全屏竖版，一屏占满，冲击力最强（推荐）",
        "dreamina_ratio": "9:16",
        "crop": "center",
        "recommend": 1,
    },
    "moments-4x5": {
        "name": "朋友圈竖版 4:5",
        "w": 1080, "h": 1350,
        "scene": "moments",
        "desc": "朋友圈单图常规版，信息量较少时用",
        "dreamina_ratio": "3:4",     # 即梦无 4:5，用 3:4 出图后裁
        "crop": "center",
        "recommend": 2,
    },
    # 长图：信息更密（检测项、保障条款、多角度图），像一张「车型详情页」
    "moments-long": {
        "name": "朋友圈长图 1:2",
        "w": 1080, "h": 2160,
        "scene": "moments",
        "desc": "长图，放得下检测项与保障条款，适合做车型详情页",
        "dreamina_ratio": "9:16",
        "crop": "center",
        "recommend": 3,
    },
    "moments-1x1": {
        "name": "朋友圈方形 1:1",
        "w": 1080, "h": 1080,
        "scene": "moments",
        "desc": "九宫格发图用，方形缩略图不裁切",
        "dreamina_ratio": "1:1",
        "crop": "center",
        "recommend": 4,
    },
    # ── 小红书 ──
    "xhs-3x4": {
        "name": "小红书竖版 3:4",
        "w": 1080, "h": 1440,
        "scene": "xhs",
        "desc": "小红书标准竖版，封面与内页都用这个",
        "dreamina_ratio": "3:4",
        "crop": "center",
        "recommend": 1,
    },
    "xhs-9x16": {
        "name": "小红书长图 9:16",
        "w": 1080, "h": 1920,
        "scene": "xhs",
        "desc": "更沉浸的竖屏，适合做长图故事流",
        "dreamina_ratio": "9:16",
        "crop": "center",
        "recommend": 2,
    },
    # ── 其他投放位 ──
    "poster-2x3": {
        "name": "海报 2:3",
        "w": 1200, "h": 1800,
        "scene": "print",
        "desc": "打印/门店贴，接近 A 系列比例",
        "dreamina_ratio": "2:3",
        "crop": "center",
        "recommend": 1,
    },
    "wide-16x9": {
        "name": "横版 16:9",
        "w": 1920, "h": 1080,
        "scene": "wide",
        "desc": "公众号头图、电脑/电视展示",
        "dreamina_ratio": "16:9",
        "crop": "center",
        "recommend": 1,
    },
}

# 场景分组：向导里按这个顺序问
SCENES = {
    "moments": {
        "name": "朋友圈",
        "desc": "发给微信好友 / 朋友圈单图",
    },
    "xhs": {
        "name": "小红书",
        "desc": "小红书笔记封面与内页（需要检测详情图）",
    },
    "wide": {
        "name": "横版展示",
        "desc": "公众号头图、电脑/电视横屏展示",
    },
    "print": {
        "name": "打印 / 门店贴",
        "desc": "需要打印出来的纸质海报",
    },
    "custom": {
        "name": "自定义尺寸",
        "desc": "直接填像素，例如 1080×1920",
    },
}

DEFAULT_SIZE = "moments-9x16"


# ────────────────────────────────────────────────────────────
# 用户自定义尺寸：直接报像素，不必从表里挑
# ────────────────────────────────────────────────────────────
# 用户说「我做 1080×1350」「要 1200*1800」时不该逼他从选项里找。
# 这里解析成自定义尺寸，登记进 SIZES（key 形如 "custom-1080x1920"），
# 后续 get() / crop_to() 全都照常工作。
#
# 即梦只认固定比例枚举，所以自定义尺寸也要挑一个最接近的出图比例，
# 再用 crop_to() 裁到目标像素。

_IMAGINE_RATIOS = {
    1 / 1: "1:1", 3 / 4: "3:4", 16 / 9: "16:9", 4 / 3: "4:3",
    9 / 16: "9:16", 2 / 3: "2:3", 3 / 2: "3:2", 21 / 9: "21:9",
}


def _nearest_ratio(w: int, h: int) -> str:
    """挑最接近的即梦比例（对数距离，避免宽高颠倒时选反）。"""
    import math
    target = math.log(w / h)
    best = min(_IMAGINE_RATIOS,
               key=lambda r: abs(math.log(r) - target))
    return _IMAGINE_RATIOS[best]


def parse_size(text: str) -> str | None:
    """解析用户输入的像素尺寸，返回可用的 key；认不出来返回 None。

    支持：`1080x1920` `1080×1350` `1080*1350` `1080 1350` `1080:1350`
         也支持只写宽（`1080`），按 9:16 推算高。
    """
    import re
    s = (text or "").strip().lower().replace("×", "x").replace("*", "x")
    s = s.replace(" ", "x").replace("：", ":").replace(":", "x")
    m = re.fullmatch(r"(\d{3,5})(?:x(\d{3,5}))?", s)
    if not m:
        return None
    w = int(m.group(1))
    h = int(m.group(2)) if m.group(2) else int(round(w * 16 / 9))
    if not (200 <= w <= 6000 and 200 <= h <= 6000):
        return None
    key = f"custom-{w}x{h}"
    if key not in SIZES:
        SIZES[key] = {
            "name": f"自定义 {w}×{h}",
            "w": w, "h": h,
            "scene": "custom",
            "desc": f"用户指定像素，按 {_nearest_ratio(w, h)} 出图后裁切",
            "dreamina_ratio": _nearest_ratio(w, h),
            "crop": "center",
            "recommend": 1,
        }
    return key



def get(key: str | None) -> dict:
    """取尺寸规格，未知回落到默认。"""
    k = (key or DEFAULT_SIZE).strip()
    if k in SIZES:
        return dict(SIZES[k], key=k)
    return dict(SIZES[DEFAULT_SIZE], key=DEFAULT_SIZE)


def for_scene(scene: str) -> list[tuple[str, dict]]:
    """某场景下所有尺寸，按推荐度排序。"""
    items = [(k, v) for k, v in SIZES.items() if v["scene"] == scene]
    items.sort(key=lambda kv: kv[1]["recommend"])
    return items


def recommend(scene: str) -> str:
    """某场景的推荐尺寸 key。"""
    items = for_scene(scene)
    return items[0][0] if items else DEFAULT_SIZE


def describe(key: str) -> str:
    """一行描述，给向导和日志用。"""
    s = get(key)
    return f"{s['name']}（{s['w']}×{s['h']}）"


def choices_for_wizard() -> list[tuple[str, str, str, str]]:
    """给向导用：[(scene_key, 场景名, 场景描述, 推荐尺寸key), ...]

    custom 不在里面——它不是「发哪儿」，而是用户直接填像素的兜底，
    列在场景列表里会误导。
    """
    return [
        (k, v["name"], v["desc"], recommend(k))
        for k, v in SCENES.items()
        if k != "custom"
    ]


def crop_to(img, w: int, h: int, mode: str = "center"):
    """把生成图裁切/缩放到目标像素尺寸。

    即梦出的图比例和目标接近但不完全一致（如 3:4 出图要 4:5 成品），
    这里先按目标比例裁出中心区域，再等比缩到目标像素。
    用 LANCZOS 保证文字边缘锐利。
    """
    from PIL import Image

    src_w, src_h = img.size
    target_ratio = w / h
    src_ratio = src_w / src_h

    if abs(src_ratio - target_ratio) < 1e-4:
        # 比例一致，直接缩放
        return img.resize((w, h), Image.LANCZOS)

    if src_ratio > target_ratio:
        # 源图更宽 → 裁左右
        new_w = int(round(src_h * target_ratio))
        x0 = (src_w - new_w) // 2
        img = img.crop((x0, 0, x0 + new_w, src_h))
    else:
        # 源图更高 → 裁上下
        new_h = int(round(src_w / target_ratio))
        if mode == "top":
            y0 = 0
        else:
            y0 = (src_h - new_h) // 2
        img = img.crop((0, y0, src_w, y0 + new_h))

    return img.resize((w, h), Image.LANCZOS)


if __name__ == "__main__":
    print("场景：")
    for sk, name, desc, rec in choices_for_wizard():
        print(f"\n  {name} —— {desc}")
        print(f"    推荐：{describe(rec)}")
        for k, v in for_scene(sk):
            mark = " ★" if k == rec else ""
            print(f"      · {v['name']}  {v['w']}×{v['h']}{mark}")
