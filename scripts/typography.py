#!/usr/bin/env python3
"""typography.py — 字体 / 字重 / 字距 / 字号阶梯

════════════════════════════════════════════════════════════
⚠️ 2026-12-24 重大修正：字号阶梯改为由 typemap.py 驱动
════════════════════════════════════════════════════════════
这个文件原来的问题（实测确认，是「丑」的直接原因）：

  SCALE = {"display": 93, ...}  —— 字号写死成绝对像素。
  「A 级车况」5 字在 93px 下只占画面 46%，
  而提示词里写着「主标题占画面宽六成以上」。**提示词是空的，代码说了算。**

  更糟的是 PingFang.ttc 在这台机器上不存在，
  _probe() 静默回退到 PIL 的 10px 位图字体 —— 整张图的字都是放大的像素字体。

现在的分工：
  typemap.py  —— 唯一标尺。定义「每个角色该占画面多少比例」，
                按真实文案反解字号，并硬性校验层级铁律。
  typography.py —— 只负责「怎么把字画好看」：字体探测、字重合成、
                字距、绘制。不再决定字号。

  get(role, ...) 现在接受一个可选的 canvas_w / text，
  走 typemap 的占宽反解；不传则退回旧的绝对像素（兼容旧调用）。

════════════════════════════════════════════════════════════
审美上不去的三个结构性原因，以及这里的对策：
════════════════════════════════════════════════════════════
1. 系统只有 2 档中文字重
   实测这台机器可用的中文字体只有 Hiragino Sans GB W3/W6、STHeiti Light/Medium。
   只有「粗」和「细」两档，做不出「特黑标题 + 中黑副标 + 常规正文 + 细字注释」。
   → 对策：用 FreeType 描边（stroke）在 W6 上合成更粗的字重，得到 6 档视觉字重。

2. 字号是随手写的魔数（已由 typemap 解决）
   → 对策：字号只从 typemap.ROLES 取，按占宽比反解。

3. PIL 不支持字距（letter-spacing）
   中文大字紧贴在一起像糊了一块，小标签又挤成一坨。
   → 对策：逐字绘制，大字负字距（收紧）、小标签正字距（放开）。
"""
from __future__ import annotations

import os
import sys

from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import typemap  # noqa: E402

# ---------------- 字体解析 ----------------
# ⚠️ 字体已统一由 typemap.py 探测（真实可用性 + 缺失即报错）。
# 这里原来的 FONT_CANDIDATES 首位是 PingFang.ttc，但这台机器上**不存在**，
# _probe() 会静默降级到 PIL 的 10px 位图字体 —— 整张图都是放大的像素字体。
# 现在改成委托给 typemap，探测失败直接抛错，不允许静默出丑图。

# 字重名到 typemap 的映射。
# typemap 只有 black / medium / regular 三档真实 face，
# 其余字重靠描边合成（见 WEIGHTS）。
_WEIGHT_TO_FACE = {
    "light": "regular",
    "regular": "regular",
    "medium": "medium",
    "semibold": "medium",
    "bold": "black",
    "black": "black",
}

_probe_done = False


def _probe() -> None:
    """自检字体。委托 typemap，缺字体直接抛错而不是静默降级。"""
    global _probe_done
    if _probe_done:
        return
    typemap.assert_fonts_ok()
    _probe_done = True


def describe_font() -> str:
    """返回当前实际使用的字体说明（写进日志，方便排查「字体丑」）。"""
    _probe()
    return typemap.describe()


def _truetype(size: int, bold: bool) -> ImageFont.FreeTypeFont:
    """取字体。bold 走 typemap 的 black face（真实 W6），非 bold 走 regular（W3）。

    旧代码两个分支加载的是同一个 face，等于「粗体」从来没粗过。
    """
    _probe()
    return typemap.font(size, "black" if bold else "regular")


# ---------------- 字号阶梯 ----------------
# ⚠️ 这套 SCALE 只在「不传 text/canvas_w」的旧调用里用到，保留作兼容。
# 真正的字号由 typemap.ROLES 决定（占宽反解 / 磅值标尺）。
SCALE = {
    "caption": 28,     # 免责、极小注释（Ardot 硬规范下限 28）
    "body": 34,        # 正文、保障行
    "subtitle": 42,    # 副标题
    "title3": 51,      # 小节标题
    "title2": 62,      # 里程这类主数据
    "title1": 76,      # 次级大标题
    "display": 93,     # 主标题
}
ROLE_ORDER = ["display", "title1", "title2", "title3", "subtitle", "body", "caption"]

# typography 的角色名 -> typemap 的角色名。
# 两套命名历史不同：typography 按「阶梯级数」命名（display/title1/...），
# typemap 按「信息角色」命名（title/subtitle/stat/body/...）。
# 这张表是两者唯一的桥，改任何一边都要同步这里。
_ROLE_TO_TM = {
    "display": "title",
    "title1": "title",
    "title2": "stat",
    "title3": "subtitle",
    "subtitle": "subtitle",
    "body": "body",
    "caption": "caption",
}


def _tm_role(role: str) -> str:
    """把 typography 的阶梯名翻译成 typemap 的信息角色名。"""
    return _ROLE_TO_TM.get(role, "body")

# ---------------- 字重合成 ----------------
# (是否用 W6 粗体, 描边占字号的比例)
WEIGHTS = {
    "light":    (False, 0.000),
    "regular":  (False, 0.000),
    "medium":   (True,  0.000),
    "semibold": (True,  0.012),
    "bold":     (True,  0.026),
    "black":    (True,  0.042),
}

# ---------------- 字距（em 比例） ----------------
# 大字收紧显得紧凑有力，小标签放开显得精致——这是中文排版的常见做法。
TRACKING = {
    "display": -0.022,
    "title1": -0.018,
    "title2": -0.012,
    "title3": -0.006,
    "subtitle": 0.006,
    "body": 0.000,
    "caption": 0.018,
}


class Type:
    """一套排好的字：字体 + 描边 + 字距，一起用。"""

    __slots__ = ("font", "size", "stroke", "tracking", "role")

    def __init__(self, font, size, stroke, tracking, role):
        self.font = font
        self.size = size
        self.stroke = stroke
        self.tracking = tracking
        self.role = role

    def __repr__(self) -> str:
        return f"<Type {self.role} {self.size}px stroke={self.stroke}>"


def get(role: str, weight: str = "regular", s: float = 1.0,
        text: str | None = None, canvas_w: int | None = None) -> Type:
    """取一套字。role 决定字号与字距，weight 决定粗细，s 是整体缩放。

    ⚠️ 字号来源有两条路（2026-12-24 改）：
      · 传了 text + canvas_w  -> 走 typemap 的占宽反解，这是**推荐用法**。
        主标题会自动撑到占画面 62%，不同字数的标题视觉权重一致。
      · 都不传                -> 退回 SCALE 的绝对像素（兼容旧调用，但会层级平）。

    传 canvas_w 而不传 text 时，按 role 的磅值/比例给一个基准字号，
    适用于「先定字号、内容后填」的场景（如二维码引导语）。
    """
    tm_role = _tm_role(role)

    if text is not None and canvas_w:
        # 占宽反解：这才是能保证层级的路径
        size = typemap.fit_size(text, tm_role, canvas_w)
        # 字重由 typemap 的角色意图决定（避免 body 被传 black 拉平层级）
        weight = typemap.ROLES.get(tm_role, typemap.ROLES["body"])["weight"]
    elif canvas_w:
        spec = typemap.ROLES.get(tm_role, typemap.ROLES["body"])
        cap = spec.get("cap")
        if cap:
            size = max(1, int(round(cap * canvas_w / typemap.BASE_W)))
        else:
            size = max(1, int(round(canvas_w * (spec.get("ratio") or 0.1))))
        weight = spec["weight"]
    else:
        size = max(1, round(SCALE.get(role, SCALE["body"]) * s))

    bold, stroke_ratio = WEIGHTS.get(weight, WEIGHTS["regular"])
    stroke = max(0, round(size * stroke_ratio))
    tracking = round(size * TRACKING.get(role, 0.0))
    return Type(_truetype(size, bold), size, stroke, tracking, role)


def get_fitted(text: str, role: str, weight: str, max_w: int,
               s: float = 1.0, min_role: str = "caption",
               canvas_w: int | None = None) -> Type:
    """取一套字，放不下就沿阶梯降级，直到宽度合适。

    ⚠️ 现在优先走 typemap 的占宽反解（能保证层级）。
    canvas_w 请**尽量传真实画布宽** —— 占宽比是相对画布的，
    靠 max_w 反推会有误差（实测 58.6% vs 目标 62%）。
    不传时才退回 max_w/0.92 的估算。
    """
    _probe()
    est_canvas = canvas_w or (int(max_w / 0.92) if max_w else typemap.BASE_W)
    t = get(role, weight, s, text=text, canvas_w=est_canvas)

    # 超宽则逐档缩（max_w 是栏宽，占宽反解不知道栏宽，这里必须兜一次）
    while width(text, t) > max_w and t.size > 12:
        nxt = int(t.size * 0.94)
        bold, stroke_ratio = WEIGHTS.get(weight, WEIGHTS["regular"])
        t = Type(_truetype(nxt, bold), nxt,
                 max(0, round(nxt * stroke_ratio)),
                 round(nxt * TRACKING.get(role, 0.0)), role)
    return t


# ---------------- 测量与绘制 ----------------

def _drawer() -> ImageDraw.ImageDraw:
    return ImageDraw.Draw(Image.new("RGB", (1, 1)))


def width(text: str, t: Type) -> int:
    """字符串实际占宽（含字距与描边）。"""
    if not text:
        return 0
    d = _drawer()
    chars = list(text)
    w = sum(d.textlength(c, font=t.font) for c in chars)
    w += t.tracking * max(0, len(chars) - 1)
    return int(w) + t.stroke * 2


def height(t: Type) -> int:
    """行高：按字号给 1.32 倍，比 PIL 默认的紧贴行距舒服。"""
    return int(t.size * 1.32)


def draw_text(im: Image.Image, xy, text: str, t: Type, color,
              anchor: str = "la", shadow: tuple | None = None,
              shadow_offset=(0, 2)) -> Image.Image:
    """逐字绘制，支持字距、描边与阴影。

    anchor 只支持 la / ra / ma（左上 / 右上 / 水平居中），
    因为中文排版几乎只需要这三种。
    """
    if not text:
        return im
    layer = Image.new("RGBA", im.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)

    total = width(text, t)
    x, y = xy
    if anchor[0] == "r":
        x -= total
    elif anchor[0] == "m":
        x -= total // 2

    fill = tuple(color) + (255,) if len(color) == 3 else tuple(color)

    def _pass(px, py, col):
        cx = px + t.stroke
        for ch in text:
            d.text((cx, py), ch, font=t.font, fill=col,
                   stroke_width=t.stroke, stroke_fill=col)
            cx += d.textlength(ch, font=t.font) + t.tracking

    if shadow and shadow[3] > 0:
        _pass(x + shadow_offset[0], y + shadow_offset[1], shadow)
    _pass(x, y, fill)
    return Image.alpha_composite(im.convert("RGBA"), layer)


if __name__ == "__main__":
    print("实际使用字体：", describe_font())
    print()
    print("字号阶梯：")
    for r in ROLE_ORDER:
        print(f"  {r:10s} {SCALE[r]:3d}px  字距 {TRACKING[r]:+.3f}em")
    print()
    print("字重：")
    for w, (b, ratio) in WEIGHTS.items():
        print(f"  {w:10s} {'W6' if b else 'W3'}  描边 {ratio:.3f}")
    print()
    for role in ("display", "title2", "caption"):
        for w in ("medium", "bold", "black"):
            t = get(role, w)
            print(f"  {role}/{w}: {t}  宽('会享福二手车')={width('会享福二手车', t)}")
