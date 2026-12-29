#!/usr/bin/env python3
"""brand.py — 卡友福 / 会享福二手车 品牌色与配色方案

色值取自品牌标准色板（PANTONE 对应）：
  卡友红 PANTONE 185 C  → #CC1333
  暖阳黄 PANTONE 123 C  → #FBCE1B
  晨光白               → #FFFFF7
  福曜黑               → #1A1A1A

────────────────────────────────────────────────────────
配色系统的核心原则（这是上一版「丑」的根因，别改回去）
────────────────────────────────────────────────────────
上一版一次用了 6 种视觉处理：白标题 + 红副标题 + 灰侧栏 +
红框粉字标签 + 黄保障行 + 灰小字。颜色互相抢焦点，看着乱。

现在每个方案只有 **一个强调色**，其余全部用中性色：

  强调色（accent）  只用于 3 个地方：车况徽章底、副标题、分隔短线
  正文（text）      标题、大数字、保障文案
  次要（text_dim）  参数标签、标签文字、二维码说明
  微末（text_faint）合规小字

颜色少、对比强、层级清，才不土。
每个方案都是一套**固定搭配好**的完整色板，换方案＝换一整套，不会出现不搭的颜色。
"""
from __future__ import annotations

# ---- 品牌标准色 ----
RED = "#CC1333"        # 卡友红：主色，高饱和高反
YELLOW = "#FBCE1B"     # 暖阳黄：辅助色，活力、温度
WHITE = "#FFFFF7"      # 晨光白：微暖白，去冷感
BLACK = "#1A1A1A"      # 福曜黑：低冷调黑，稳重工业感

# 深底上的「提亮红」：品牌红 #CC1333 直接铺在近黑背景上会发闷，
# 提亮到 #E62B47 后仍是同一个色相，只是亮度够、能跳出来。
RED_LIFT = "#E62B47"
# 深底上的「提亮黄」
YELLOW_LIFT = "#F5C518"

# 车况徽章底色：固定用提亮红，**不随风格强调色变**。
# 理由（用户 2026-12-25 明确要求「红底」）：车况等级是全画面唯一的
# 「认证信号」，同一家车商不同风格的物料必须一眼看出是一套。
# 若跟着风格走（navy 金、cinematic 青），配色会飘，品牌识别散掉。
BADGE_RED = RED_LIFT

# 白卡片上的固定墨色（二维码卡里永远用这个，与方案无关）
INK_ON_CARD = "#2A2A2C"
INK_ON_CARD_DIM = "#6E7176"


SCHEMES = {
    # ─────────────────────────────────────────────
    # 1. 黑红 · 品牌标准（默认）
    # 中性黑底 + 卡友红，最稳、最像品牌标准做法
    # ─────────────────────────────────────────────
    "black-red": {
        "name": "黑红 · 品牌标准",
        "desc": "中性黑底 + 卡友红，稳重有质感，最通用的车源海报",
        "on_light": False,
        "bg_top": "#1E2024",
        "bg_bottom": "#0B0C0E",
        "bg_words": "从深炭灰到底部近黑的",
        "text": "#FFFFFF",
        "text_dim": "#A8ADB5",
        "text_faint": "#6B7078",
        "accent": RED_LIFT,
        "accent_ink": "#FFFFFF",
        "line": "#FFFFFF",
        "line_a": 42,
        "surface": "#FFFFFF",
        "surface_a": 14,
        "plate_bg": RED,
        "plate_text": "#FFFFFF",
        "bg_prompt": (
            "极简商用车影棚，中性近黑色无缝背景，"
            "从深炭灰到底部近黑的平滑渐变，纯色无杂物、无道具、无文字；"
            "左上方 45 度柔光照明，在地面形成明亮光池与柔和倒影；"
            "高级工业质感，超写实商业汽车摄影，8k，画面中不要出现任何车辆"
        ),
    },

    # ─────────────────────────────────────────────
    # 2. 黑金 · 精品质感
    # 暖调黑底 + 暖阳黄，高客单、精品车用
    # ─────────────────────────────────────────────
    "black-gold": {
        "name": "黑金 · 精品质感",
        "desc": "暖调黑底 + 暖阳黄，质感强、信任感高，适合精品车",
        "on_light": False,
        "bg_top": "#1C1813",
        "bg_bottom": "#090807",
        "bg_words": "从暖调深褐黑到底部近黑的",
        "text": "#FFFFFF",
        "text_dim": "#B5AC9E",
        "text_faint": "#756C5F",
        "accent": YELLOW_LIFT,
        "accent_ink": "#1A1A1A",
        "line": "#F5C518",
        "line_a": 46,
        "surface": "#F5C518",
        "surface_a": 12,
        "plate_bg": RED,
        "plate_text": "#FFFFFF",
        "bg_prompt": (
            "极简商用车影棚，暖调近黑色无缝背景，"
            "从暖调深褐黑到底部近黑的平滑渐变，纯色无杂物、无道具、无文字；"
            "左上方 45 度暖色柔光，地面形成温暖光池与长倒影；"
            "高级质感，超写实商业汽车摄影，8k，画面中不要出现任何车辆"
        ),
    },

    # ─────────────────────────────────────────────
    # 3. 米白红 · 清爽
    # 浅底深字，白天刷到不刺眼，小红书耐看
    # ─────────────────────────────────────────────
    "light-red": {
        "name": "米白红 · 清爽",
        "desc": "浅灰白底 + 卡友红，白天投放不刺眼，小红书更耐看",
        "on_light": True,
        "bg_top": "#F7F7F2",
        "bg_bottom": "#E4E4DC",
        "bg_words": "从微暖白到底部浅灰的",
        "text": "#1A1A1A",
        "text_dim": "#4E5156",
        "text_faint": "#8B8F95",
        "accent": RED,
        "accent_ink": "#FFFFFF",
        "line": "#1A1A1A",
        "line_a": 34,
        "surface": "#1A1A1A",
        "surface_a": 10,
        "plate_bg": RED,
        "plate_text": "#FFFFFF",
        "bg_prompt": (
            "极简商用车影棚，浅灰白无缝背景，"
            "墙面与地面同为微暖白到浅灰的柔和渐变，无杂物、无道具、无文字；"
            "顶部大面积柔光，地面有淡淡接触阴影；干净明亮，超写实商业摄影，8k，"
            "画面中不要出现任何车辆"
        ),
    },

    # ─────────────────────────────────────────────
    # 4. 满版红 · 促销冲击
    # 整版卡友红 + 暖阳黄，刷屏、限时促销用
    # ─────────────────────────────────────────────
    "solid-red": {
        "name": "满版红 · 促销冲击",
        "desc": "整版卡友红 + 暖阳黄，冲击力最强，适合限时促销刷屏",
        "on_light": False,
        "bg_top": "#D61B3C",
        "bg_bottom": "#A50D24",
        "bg_words": "从明亮正红到底部深红的",
        "text": "#FFFFFF",
        "text_dim": "#FFD2DA",
        "text_faint": "#E8A5B2",
        "accent": YELLOW,
        "accent_ink": "#1A1A1A",
        "line": "#FFFFFF",
        "line_a": 52,
        "surface": "#FFFFFF",
        "surface_a": 18,
        "plate_bg": "#FFFFFF",
        "plate_text": RED,
        "bg_prompt": (
            "极简商用车影棚，深红色无缝背景墙与地面一体，"
            "从明亮正红到底部深红的平滑渐变，纯色无杂物、无道具、无文字；"
            "顶部大面积柔光，地面有柔和反光区；超写实商业汽车摄影，8k，"
            "画面中不要出现任何车辆"
        ),
    },
}

# 展示顺序（向导按这个编号）
SCHEME_ORDER = ["black-red", "black-gold", "light-red", "solid-red"]
DEFAULT_SCHEME = "black-red"

# 旧方案名兼容，避免历史命令报错
_ALIAS = {
    "brand-red": "black-red",
    "brand-gold": "black-gold",
    "brand-light": "light-red",
    "brand-red-solid": "solid-red",
}


def get(scheme: str | None) -> dict:
    """取配色方案，未知名称回落到默认。"""
    key = (scheme or DEFAULT_SCHEME).strip().lower()
    key = _ALIAS.get(key, key)
    if key in SCHEMES:
        return dict(SCHEMES[key], key=key)
    return dict(SCHEMES[DEFAULT_SCHEME], key=DEFAULT_SCHEME)


def choices() -> list[tuple[str, str, str]]:
    """给向导用：[(key, 名称, 描述), ...]，顺序稳定。"""
    return [(k, SCHEMES[k]["name"], SCHEMES[k]["desc"]) for k in SCHEME_ORDER]


def list_schemes() -> str:
    lines = []
    for i, k in enumerate(SCHEME_ORDER, 1):
        v = SCHEMES[k]
        mark = "（默认）" if k == DEFAULT_SCHEME else ""
        lines.append(f"  {i}) {v['name']}{mark}  [{k}]")
        lines.append(f"     {v['desc']}")
    return "\n".join(lines)


if __name__ == "__main__":
    print("品牌标准色：")
    print(f"  卡友红 {RED}  暖阳黄 {YELLOW}  晨光白 {WHITE}  福曜黑 {BLACK}")
    print("\n配色方案：")
    print(list_schemes())
