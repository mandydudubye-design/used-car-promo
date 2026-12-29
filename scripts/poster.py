#!/usr/bin/env python3
"""poster.py — 竖版朋友圈海报的最终排版（排版系统接入版）

用 typography.py 的字号阶梯 / 字重合成 / 字距，替换旧 overlay 里
「随手写死 28/30/32/56/66/104 + 只用 W6 一档字重」的硬编码。
旧实现看着平、没有层级，是因为系统只有 2 档字重，而且字号之间没有比例关系。

────────────────────────────────────────────────────────
双码排版（新增）
────────────────────────────────────────────────────────
海报右下角现在可能有**两个码**：

  ┌────────────────────────────────────────────┐
  │  会享福二手车              ● A 级车况          │
  │                                            │
  │  A 级车况                                  │
  │  提车即干活                                 │
  │  ───                                     │
  │  8.15万公里   上牌 2023-07  燃料 CNG         │
  │                                            │
  │              （车）                         │
  │                                            │
  │  [非事故车] [非水泡车] [非火烧车] [调表]     │
  │                                            │
  │  90 天回购保障                              │
  │  检测依据 …                                 │
  │                            ┌───┐  ┌───┐     │
  │  联系销售 · 询价              │ 码 │  │ 码 │   │
  │  扫码查看更多二手车源        └───┘  └───┘     │
  │  王经理 138xxxx                小程序码  销售码 │
  └────────────────────────────────────────────┘

只有小程序码时（默认）：一张卡，右侧文字区（引导语 + 联系文案）。
两个码时：两张等高卡并排，主码（小程序码）在**左**、次级码（销售码）在**右**，
两张卡共用一条底边；文字区右对齐到**左侧那张卡**的左边，不和码重叠。

为什么主码在左：
阅读顺序是「文字 → 码」。引导语写的是「扫码查看更多车源」，
指的就是小程序码，所以它必须紧挨文案；销售码是「找这个人」，
放最右当第二落点，不影响主视线。

两张卡要不要标注：
  小程序码 → 标签「小程序码」
  销售码   → 标签取 contact['qr_label']，默认「加销售」
标签放在卡**正下方**，28px，用 text_faint，不加底板。
"""
from __future__ import annotations

import os
import sys

from PIL import Image, ImageDraw

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import brand  # noqa: E402
import hierarchy  # noqa: E402
import typography as tp  # noqa: E402

# 二维码卡（白底）
CARD_BG = (255, 255, 255, 255)
CARD_PAD = 10          # 码与卡片边缘的内边距（1080 基准）
CARD_RADIUS = 14
CARD_LABEL_H = 34      # 卡下方标签占高


# ---------------- 网格 ----------------

class Grid:
    """1080 基准的版面网格。所有坐标都从这里取，避免手写魔数。

    页边距 56 / 左右分栏用 64 对齐线 / 竖版设计基准高 1350。
    """

    def __init__(self, W: int, H: int):
        self.W, self.H = W, H
        self.s = min(W, H) / 1080.0
        self.wide = W > H * 1.2
        self.base_h = 1350

        # 四边页边距（横版左右各留 48，竖版各留 64）
        self.mx = self.S(48 if self.wide else 64)
        self.mt = self.S(56)
        self.mb = self.S(48)

        # 列宽：竖版铺满；横版收窄到左侧 1/3
        if self.wide:
            self.col_w = int(W * 0.33) - self.S(56)
        else:
            self.col_w = W - self.mx * 2

    def S(self, v: float) -> int:
        return max(1, round(v * self.s))

    def Y(self, v: float) -> int:
        """按 1350 设计高换算纵向位置。"""
        return max(1, round(v * self.H / self.base_h))


# ---------------- 颜色 ----------------

def _c(h: str):
    h = (h or "#FFFFFF").lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def _c4(h: str, a: int = 255):
    return _c(h) + (a,)


def _luma(im: Image.Image, box) -> float:
    import numpy as np
    g = np.asarray(im.convert("L").crop(box), dtype=np.float32)
    return float(g.mean()) if g.size else 128.0


def adapt_palette(pal: dict, im: Image.Image) -> dict:
    """底图与方案不匹配时把文字色系整体反转，避免深字压深底。"""
    W, H = im.size
    top = _luma(im, (0, 0, W, int(H * 0.26)))
    bot = _luma(im, (0, int(H * 0.78), W, H))
    base_dark = (top + bot) / 2.0 < 128
    expect_dark = not pal.get("on_light", False)

    out = dict(pal)
    if base_dark == expect_dark:
        out["adapted"] = False
        return out
    out["adapted"] = True
    if base_dark:
        out.update({"on_light": False, "text": "#FFFFFF", "text_dim": "#A8ADB5",
                    "text_faint": "#6B7078", "surface": "#FFFFFF", "surface_a": 14,
                    "line": "#FFFFFF", "line_a": 42})
        if pal["accent"].lower() == brand.RED.lower():
            out["accent"] = brand.RED_LIFT
            out["accent_ink"] = "#FFFFFF"
    else:
        out.update({"on_light": True, "text": "#1A1A1A", "text_dim": "#4E5156",
                    "text_faint": "#8B8F95", "surface": "#1A1A1A", "surface_a": 10,
                    "line": "#1A1A1A", "line_a": 34})
        if pal["accent"] == brand.RED_LIFT:
            out["accent"] = brand.RED
    return out


# ---------------- 遮罩 ----------------

def add_top_veil(im: Image.Image, g: Grid, strength: int = 150) -> Image.Image:
    """顶部压一层自上而下渐隐的暗色蒙版，保证标题/数据在任何底图上可读。"""
    gh = int(g.H * 0.46)
    col = Image.new("L", (1, gh))
    for py in range(gh):
        t = py / gh
        col.putpixel((0, py), max(0, int(strength * (1.0 - t ** 1.15))))
    veil = Image.new("RGBA", (g.W, gh), (0, 0, 0, 255))
    veil.putalpha(col.resize((g.W, gh), Image.BILINEAR))
    im = im.convert("RGBA")
    im.alpha_composite(veil, (0, 0))
    return im


def add_left_veil(im: Image.Image, g: Grid, strength: int = 225) -> Image.Image:
    """横版：左侧压暗，给「左文右车」留出可读区。"""
    gw = int(g.W * 0.52)
    row = Image.new("L", (gw, 1))
    for px in range(gw):
        t = px / gw
        row.putpixel((px, 0), max(0, int(strength * (1.0 - t ** 1.1))))
    veil = Image.new("RGBA", (gw, g.H), (0, 0, 0, 255))
    veil.putalpha(row.resize((gw, g.H), Image.BILINEAR))
    im = im.convert("RGBA")
    im.alpha_composite(veil, (0, 0))
    return im


def add_bottom_veil(im: Image.Image, g: Grid, strength: int = 205) -> Image.Image:
    """底部压暗：底部信息区（标签/保障/二维码）需要稳定的深底。"""
    gh = int(g.H * 0.36)
    col = Image.new("L", (1, gh))
    for py in range(gh):
        t = py / gh
        col.putpixel((0, py), max(0, int(strength * (t ** 1.35))))
    veil = Image.new("RGBA", (g.W, gh), (0, 0, 0, 255))
    veil.putalpha(col.resize((g.W, gh), Image.BILINEAR))
    im = im.convert("RGBA")
    im.alpha_composite(veil, (0, g.H - gh))
    return im


# ---------------- 二维码 ----------------

def load_qr(path: str, size: int) -> Image.Image:
    """读入二维码图片，等比缩到 size 见方，贴在白底上（防圆码出黑边）。"""
    src = Image.open(path).convert("RGBA")
    bg = Image.new("RGBA", (size, size), CARD_BG)
    src.thumbnail((size, size), Image.LANCZOS)
    bg.alpha_composite(src, ((size - src.width) // 2, (size - src.height) // 2))
    return bg.convert("RGB")


def make_qr(data: str, size: int) -> Image.Image:
    import qrcode
    qr = qrcode.QRCode(box_size=10, border=1,
                       error_correction=qrcode.constants.ERROR_CORRECT_M)
    qr.add_data(data)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white").convert("RGB")
    return img.resize((size, size), Image.LANCZOS)


def _qr_card(im: Image.Image, g: Grid, qr_img: Image.Image,
             qx: int, qy: int, qs: int) -> tuple[int, int]:
    """画一张二维码卡（白底圆角），返回卡片尺寸。"""
    pad = g.S(CARD_PAD)
    cw = ch = qs + pad * 2
    card = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    ImageDraw.Draw(card).rounded_rectangle(
        [0, 0, cw - 1, ch - 1], radius=g.S(CARD_RADIUS), fill=CARD_BG)
    card.alpha_composite(qr_img.convert("RGBA"), (pad, pad))
    im.alpha_composite(card, (qx, qy))
    return cw, ch


def _qr_label(im: Image.Image, g: Grid, text: str, cx: int, y: int,
              color) -> Image.Image:
    """卡下方的小标签，水平居中于卡。"""
    t = tp.get("caption", "medium", s=g.s)
    return tp.draw_text(im, (cx, y), text, t, color, anchor="ma")


# ---------------- 双码区域 ----------------

def _build_qr_list(qr_image: str | None, contact: dict,
                   caption: str | None) -> list[dict]:
    """组装要画的二维码列表。

    主码：小程序码（qr_image），永远第一张。
    次码：销售二维码（contact['sales_qr']），有才加。
    """
    items = []
    if qr_image and os.path.exists(qr_image):
        items.append({
            "path": qr_image,
            "label": contact.get("main_qr_label") or "小程序码",
            "role": "main",
        })
    sales = contact.get("sales_qr")
    if sales and os.path.exists(sales):
        items.append({
            "path": sales,
            "label": contact.get("qr_label") or "加销售",
            "role": "sales",
        })
    return items


def draw_qr_block(im: Image.Image, g: Grid, qr_items: list[dict],
                  pal: dict) -> tuple[Image.Image, int, int, int]:
    """在右下角画二维码区，返回 (图, 区块左边界, 区块顶, 区块底)。

    两张码时等高并排，共用底边；一张码时就是单卡。
    卡片下方加一行小标签，说明这个码是干什么的。
    """
    if not qr_items:
        return im, g.W - g.mx, g.H - g.mb, g.H - g.mb

    n = len(qr_items)
    qs = g.S(132 if n == 1 else 124)      # 双码时略缩，给文字留空间
    pad = g.S(CARD_PAD)
    card = qs + pad * 2
    gap = g.S(18)
    label_h = g.S(CARD_LABEL_H)

    block_w = card * n + gap * (n - 1)
    block_h = card + label_h
    bottom = g.H - g.mb
    top = bottom - block_h
    left = g.W - g.mx - block_w

    faint = _c(pal["text_faint"])

    for i, it in enumerate(qr_items):
        cx0 = left + i * (card + gap)
        try:
            qr = load_qr(it["path"], qs)
        except Exception:
            continue
        _qr_card(im, g, qr, cx0, top, qs)
        im = _qr_label(im, g, it["label"], cx0 + card // 2,
                       top + card + g.S(8), faint)

    return im, left, top, bottom


# ---------------- 主排版 ----------------

def render(base_path: str, out_path: str, car: dict, scheme: str,
           contact: dict | None = None, logo_path: str | None = None,
           note: str | None = None, qr_image: str | None = None,
           qr_caption: str | None = "扫码查看更多二手车源") -> str:
    """竖版朋友圈海报排版。返回输出路径。"""
    contact = dict(contact or {})
    pal = brand.get(scheme)

    im = Image.open(base_path).convert("RGBA")
    g = Grid(*im.size)
    pal = adapt_palette(pal, im)
    light = bool(pal.get("on_light"))

    # ---- 遮罩：先定底色，再决定用哪套字色 ----
    if g.wide:
        im = add_left_veil(im, g)
        pal.update({"on_light": False, "text": "#FFFFFF", "text_dim": "#AEB3BB",
                    "text_faint": "#757A83", "surface": "#FFFFFF", "surface_a": 16,
                    "line": "#FFFFFF", "line_a": 48})
        if pal["accent"].lower() == brand.RED.lower():
            pal["accent"] = brand.RED_LIFT
        light = False
    else:
        im = add_top_veil(im, g)
        im = add_bottom_veil(im, g)
        if light:
            pal.update({"on_light": False, "text": "#FFFFFF", "text_dim": "#AEB3BB",
                        "text_faint": "#757A83", "surface": "#FFFFFF",
                        "surface_a": 16, "line": "#FFFFFF", "line_a": 48})
            if pal["accent"] == brand.RED:
                pal["accent"] = brand.RED_LIFT
            light = False

    accent = _c(pal["accent"])
    accent_ink = _c(pal["accent_ink"])
    text_c = _c(pal["text"])
    dim_c = _c(pal["text_dim"])
    faint_c = _c(pal["text_faint"])
    shadow = (0, 0, 0, 0) if light else (0, 0, 0, 185)
    sh_off = (0, g.S(3))

    def T(xy, txt, t, col, anchor="la"):
        nonlocal im
        im = tp.draw_text(im, xy, txt, t, col, anchor=anchor,
                          shadow=shadow, shadow_offset=sh_off)

    x0 = g.mx
    y = g.mt

    # ===== 页眉：logo 左 + 车况徽章 右 =====
    logo_h = g.S(44)
    if logo_path and os.path.exists(logo_path):
        lg = Image.open(logo_path).convert("RGBA")
        bb = lg.split()[3].getbbox()
        if bb:
            lg = lg.crop(bb)
        lw = int(lg.width * logo_h / max(1, lg.height))
        lg = lg.resize((max(1, lw), logo_h), Image.LANCZOS)
        if light:
            a = lg.split()[3]
            dark = Image.new("RGBA", lg.size, text_c + (255,))
            dark.putalpha(a)
            lg = dark
        im.alpha_composite(lg, (x0, y))

    # 车况徽章 = hierarchy 的 L3 落位（右上角）
    # ⚠️ 2026-12-25 用户明确要求：**红底徽章**，不随风格强调色变。
    # 因为车况等级是全画面唯一的「认证信号」，用品牌红才有一致性；
    # 若跟着风格走（navy 是金色、cinematic 是青色），
    # 同一家车商的不同图配色会飘，认不出是一套物料。
    if car.get("grade"):
        t_b = tp.get("body", "bold", s=g.s)
        txt = f"{car['grade']} 级车况"
        tw = tp.width(txt, t_b)
        padx, pady = g.S(20), g.S(11)
        bh = t_b.size + pady * 2
        bx1 = g.W - g.mx
        bx0 = bx1 - tw - padx * 2
        badge_fill = _c(brand.BADGE_RED)
        layer = Image.new("RGBA", (g.W, g.H), (0, 0, 0, 0))
        ImageDraw.Draw(layer).rounded_rectangle(
            [bx0, y, bx1, y + bh], radius=bh // 2, fill=badge_fill + (255,))
        im = Image.alpha_composite(im, layer)
        # 徽章内文字垂直居中：按字号与行高的差补偏移
        T((bx0 + padx, y + (bh - t_b.size) // 2 - g.S(3)),
          txt, t_b, (255, 255, 255, 255))
    y += g.S(78)

    # ===== 主标题 / 副标题 / 分隔线 =====
    # ⚠️ 2026-12-25 改动：这里以前是
    #     tagline = car["tagline"]; main = tagline.split("·")[0]
    # 而 tagline 是「A 级车况 · 提车即干活」——
    # 于是主标题永远是「A 级车况」，车型名根本进不到主标题。
    # 现在一律从 hierarchy.resolve() 取 L1/L2，它是信息优先级的唯一定义。
    _h = hierarchy.resolve(car)
    main = _h["L1"]["text"]
    sub = _h["L2"]["text"]

    col_w = g.col_w
    # ⚠️ canvas_w=g.W 必须传：占宽比是相对**画布**的，不传就退化成按栏宽估算，
    # 实测会从 62% 掉到 58.6%。主标题的层级完全靠这个数。
    if main:
        t_h = tp.get_fitted(main, "title1" if g.wide else "display",
                            "black", col_w, g.s, min_role="subtitle",
                            canvas_w=g.W)
        T((x0, y), main, t_h, text_c)
        y += tp.height(t_h)
    if sub:
        t_s = tp.get_fitted(sub, "subtitle", "semibold", col_w, g.s,
                            min_role="caption", canvas_w=g.W)
        T((x0, y + g.S(4)), sub, t_s, accent)
        y += g.S(4) + tp.height(t_s)

    # 分隔短线：全图唯一一处 accent 色块，用来切「标题区 / 数据区」
    y += g.S(20)
    lay = Image.new("RGBA", (g.W, g.H), (0, 0, 0, 0))
    ImageDraw.Draw(lay).rounded_rectangle(
        [x0, y, x0 + g.S(72), y + max(2, g.S(4))],
        radius=max(1, g.S(2)), fill=accent + (235,))
    im = Image.alpha_composite(im, lay)
    y += g.S(34)

    # ===== 数据区 =====
    specs = dict(car.get("specs") or [])
    mileage = specs.get("里程", "")

    if g.wide:
        if mileage:
            t_m = tp.get_fitted(mileage, "title2", "black", col_w, g.s, canvas_w=g.W,
                                min_role="body")
            T((x0, y), mileage, t_m, text_c)
            y += tp.height(t_m)
        side = [f"{k} {specs[k]}" for k in ("上牌", "燃料", "排放") if specs.get(k)]
        for s_ in side[:3]:
            t = tp.get_fitted(s_, "body", "regular", col_w, g.s, min_role="caption", canvas_w=g.W)
            T((x0, y), s_, t, dim_c)
            y += tp.height(t)
    else:
        if mileage:
            t_m = tp.get_fitted(mileage, "title2", "black", col_w * 0.62, g.s, canvas_w=g.W,
                                min_role="body")
            T((x0, y), mileage, t_m, text_c)
            mw = tp.width(mileage, t_m)
            # 参数列：与里程**基线对齐**，不是顶部对齐——顶部对齐会显得参差
            side = [f"{k} {specs[k]}" for k in ("上牌", "燃料", "排放") if specs.get(k)]
            if side:
                sx = x0 + mw + g.S(30)
                avail = g.W - g.mx - sx
                t_s = tp.get("caption", "regular", s=g.s)
                # 里程大字与小字的视觉差：把小字往下推半个高度差
                sy = y + (t_m.size - t_s.size) // 2
                for s_ in side[:3]:
                    t_ss = tp.get_fitted(s_, "caption", "regular", avail, g.s, canvas_w=g.W)
                    T((sx, sy), s_, t_ss, dim_c)
                    sy += tp.height(t_ss)
            y += tp.height(t_m)

    # ===== 底部区：标签 / 保障 / 免责 / 二维码 =====
    bottom_y = g.H - g.mb

    # ---- 二维码（先算，因为左边文字要让位）----
    qr_items = _build_qr_list(qr_image, contact, qr_caption)
    im, qr_left, qr_top, qr_bottom = draw_qr_block(im, g, qr_items, pal)

    # ---- 左侧文字区：右边界贴二维码区左边 ----
    text_right = qr_left - g.S(20)
    text_left = x0
    text_w = max(g.S(200), text_right - text_left)

    # 底部自下而上排：免责 → 保障 → 联系信息 → 引导语
    y_cur = bottom_y

    if note:
        t_n = tp.get_fitted(note, "caption", "regular", text_w, g.s, canvas_w=g.W)
        y_cur -= tp.height(t_n)
        T((text_left, y_cur), note, t_n, faint_c)

    if car.get("warranty"):
        t_w = tp.get_fitted(car["warranty"], "body", "semibold", text_w, g.s, canvas_w=g.W,
                            min_role="caption")
        y_cur -= g.S(10) + tp.height(t_w)
        T((text_left, y_cur), car["warranty"], t_w, text_c)

    # ---- 联系信息：只有真的填了销售联系方式才出现 ----
    who = (contact.get("name") or "").strip()
    tel = (contact.get("phone") or "").strip()
    wx = (contact.get("wechat") or "").strip()
    has_sales = bool(who or tel or wx)

    if has_sales and qr_items:
        y_cur -= g.S(22)
        lines = []
        if who:
            lines.append((who, tp.get_fitted(who, "body", "semibold",
                                             text_w, g.s, min_role="caption"),
                          text_c))
        if tel:
            lines.append((tel, tp.get_fitted(tel, "title3", "bold",
                                             text_w, g.s, min_role="body"),
                          accent))
        if wx:
            lines.append((f"微信 {wx}",
                          tp.get_fitted(f"微信 {wx}", "caption", "regular",
                                        text_w, g.s),
                          dim_c))
        for txt, t, col in reversed(lines):
            y_cur -= tp.height(t)
            T((text_right, y_cur), txt, t, col, anchor="ra")

    # ---- 引导语：紧贴二维码区左侧，垂直居中于卡 ----
    if qr_items and qr_caption:
        t_c = tp.get_fitted(qr_caption, "body", "semibold", text_w, g.s, canvas_w=g.W,
                            min_role="caption")
        cy = qr_top + g.S(132 if len(qr_items) == 1 else 124) // 2
        cy -= t_c.size // 2
        T((qr_left - g.S(18), cy), qr_caption, t_c, dim_c, anchor="ra")

    # ---- 排除项标签：放在底部文字区上方，避免压车身 ----
    excl = (car.get("exclusions") or [])[:4]
    if excl:
        y_pill = min(y_cur - g.S(28), g.H - g.mb - g.S(250))
        t_p = tp.get("caption", "semibold", s=g.s)
        pad_x, pad_y = g.S(16), g.S(10)
        pill_h = t_p.size + pad_y * 2
        gap = g.S(12)
        layer = Image.new("RGBA", (g.W, g.H), (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        px, row = text_left, 0
        max_w = g.W - g.mx
        for t in excl:
            pw = tp.width(t, t_p) + pad_x * 2
            if px + pw > max_w:
                px, row = text_left, row + 1
                if row > 1:
                    break
            py = y_pill + row * (pill_h + gap)
            d.rounded_rectangle([px, py, px + pw, py + pill_h],
                                radius=g.S(7),
                                fill=_c4(pal["surface"], pal["surface_a"]),
                                outline=_c4(pal["line"], pal["line_a"]),
                                width=max(1, g.S(1)))
            im2 = tp.draw_text(Image.new("RGBA", (g.W, g.H), (0, 0, 0, 0)),
                               (px + pad_x, py + pad_y - g.S(3)), t, t_p,
                               dim_c, shadow=shadow, shadow_offset=sh_off)
            layer = Image.alpha_composite(layer, im2)
            px += pw + gap
        im = Image.alpha_composite(im, layer)

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    im.convert("RGB").save(out_path, "PNG")
    return out_path
