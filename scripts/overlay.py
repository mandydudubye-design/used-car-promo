#!/usr/bin/env python3
"""overlay.py — 在即梦生成的底图上叠加精确文字层

为什么需要这一层：
即梦擅长光影、质感、构图，但中文小字、手机号、二维码这类内容 AI 画不准，
容易出现错字、乱码、二维码扫不出来。所以分工是：
  即梦出底图（车 + 环境）→ 本模块叠加文案、数据、联系方式、二维码。

叠加原则：
1. 只画文字与二维码，不动底图的任何像素（不重绘、不加滤镜）。
2. 位置按底图的实际尺寸等比计算，换分辨率不用改代码。
3. 文字带半透明底板或描边，保证在深浅背景上都看得清。

────────────────────────────────────────────────────────
版面结构（自上而下，一套清晰的 4 级层级）
────────────────────────────────────────────────────────
  ┌──────────────────────────────┐
  │ 会享福二手车          ● A级车况 │  页眉：logo + 单色徽章
  │                              │
  │ A 级车况                       │  主标题：最大、最重
  │ 提车即干活                     │  副标题：强调色（唯一用色处之一）
  │ ────────                      │  分隔线
  │ 8.15万公里                     │  主数据：大数字
  │ 上牌 2023-07  燃料 CNG         │  次数据：弱化灰
  │ [非事故车] [非水泡车] ...       │  标签：统一弱边框，不用彩色
  │                              │
  │            （车辆主体）         │
  │                              │
  │ 90 天回购保障                   │  保障：正文白
  │ 检测依据 ...                    │  免责：最弱灰
  │               扫码查看更多车源 [码] │  二维码卡（白色实底）
  └──────────────────────────────┘

配色只有 4 个角色：accent（强调）/ text（正文）/ text_dim（次要）/ text_faint（最弱）。
上一版用了 6 种视觉处理，颜色互相抢焦点，所以「丑」。
"""
from __future__ import annotations

import os
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import brand  # noqa: E402
import typemap  # noqa: E402

# ⚠️ 字体已统一由 typemap.py 管理，这里不再自己维护候选列表。
#
# 历史事故（2026-12-24）：这里原本写死了
#   FONT_BOLD = ["/System/Library/Fonts/PingFang.ttc", ...]
# 但这台机器上 **PingFang.ttc 根本不存在**，_font() 找不到就静默
# ImageFont.load_default()（PIL 的 10px 位图字体），再被放大到 104px。
# 结果是整张海报的字都是放大的像素字体 —— 这才是「丑」的最大根因。
# 而且 bold=True / bold=False 加载的是同一个 face，标题和正文一样细。
#
# 现在字体只从 typemap 取：真实探测 + 缺失直接报错，不允许静默降级。

# 二维码卡：白底上的墨色（与配色无关，固定）
CARD_INK = brand.INK_ON_CARD
CARD_INK_DIM = brand.INK_ON_CARD_DIM


def _font(size: int, bold: bool = True) -> ImageFont.FreeTypeFont:
    """取字体。bold 映射到 typemap 的字重档。

    注意：bold=True 给的是 black 档（W6 + 2.2% 描边合成），
    比旧代码的「PingFang index=0」明显更重 —— 旧代码两个分支加载
    的是同一个 face，等于标题从来没真正加粗过。
    """
    return typemap.font(size, "black" if bold else "regular")


def _F(role: str, text: str, canvas_w: int) -> ImageFont.FreeTypeFont:
    """按 typemap 的角色取字体（字号由占宽比/磅值标尺决定）。

    这是替代散落各处 S(28)/S(30)/S(56) 魔数的统一入口。
    角色见 typemap.ROLES：title / subtitle / stat / body / label / caption
    """
    sz = typemap.fit_size(text, role, canvas_w)
    return typemap.font(sz, typemap.ROLES[role]["weight"])


def _hex(h: str) -> tuple[int, int, int]:
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def _rgba(h: str, a: int) -> tuple[int, int, int, int]:
    return _hex(h) + (a,)


def make_qr(data: str, size: int) -> Image.Image:
    """生成二维码。data 可以是微信号、手机号或链接。"""
    import qrcode
    qr = qrcode.QRCode(box_size=10, border=1,
                       error_correction=qrcode.constants.ERROR_CORRECT_M)
    qr.add_data(data)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white").convert("RGB")
    return img.resize((size, size), Image.LANCZOS)


def load_qr_image(path: str, size: int) -> Image.Image:
    """读入一张现成的二维码/小程序码图片，等比缩放到 size 见方。

    小程序码是圆形的、边缘是白的，所以用「贴到白底上再缩」的方式，
    避免直接 resize 导致圆形外缘出现黑边或锯齿。
    """
    src = Image.open(path).convert("RGBA")
    bg = Image.new("RGBA", (size, size), (255, 255, 255, 255))
    src.thumbnail((size, size), Image.LANCZOS)
    ox = (size - src.width) // 2
    oy = (size - src.height) // 2
    bg.alpha_composite(src, (ox, oy))
    return bg.convert("RGB")


def _text_with_shadow(base: Image.Image, xy, text: str, font, fill,
                      shadow=(0, 0, 0, 160), offset=(0, 2), anchor="la"):
    """带阴影的文字，保证在任意背景上可读。"""
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    x, y = xy
    d.text((x + offset[0], y + offset[1]), text, font=font, fill=shadow, anchor=anchor)
    d.text((x, y), text, font=font, fill=fill, anchor=anchor)
    return Image.alpha_composite(base.convert("RGBA"), layer)


def _text(base: Image.Image, xy, text: str, font, fill, anchor="la"):
    """纯文字（不带阴影），用于浅底或已有底板的地方。"""
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    ImageDraw.Draw(layer).text(xy, text, font=font, fill=fill, anchor=anchor)
    return Image.alpha_composite(base.convert("RGBA"), layer)


def _fit(text: str, font, max_w: int, min_size: int,
         bold: bool = True) -> ImageFont.FreeTypeFont:
    """自动缩字，直到宽度不超过 max_w。"""
    while True:
        tmp = ImageDraw.Draw(Image.new("RGB", (1, 1)))
        bb = tmp.textbbox((0, 0), text, font=font)
        if bb[2] - bb[0] <= max_w or font.size <= min_size:
            return font
        font = _font(int(font.size * 0.94), bold)


def _shadow(pal: dict) -> tuple[int, int, int, int]:
    """深底用纯黑阴影；浅底用很淡的阴影（或不要）。"""
    return (0, 0, 0, 0) if pal["on_light"] else (0, 0, 0, 190)


def _zone_luma(im: Image.Image, box: tuple[int, int, int, int]) -> float:
    """算某个区域的平均亮度（0-255）。"""
    g = np.asarray(im.convert("L").crop(box), dtype=np.float32)
    return float(g.mean()) if g.size else 128.0


def adapt_to_base(pal: dict, im: Image.Image) -> dict:
    """按底图实际亮度校正文字色，避免「深字压深底」看不清。

    为什么需要：配色方案里的文字色是按该方案自己的 bg_prompt 设计的
    （浅底方案配深字）。但底图是即梦出的，万一底图和方案不匹配
    （例如选了浅底方案、底图却是深色），深字就会糊进背景。
    这里实测文字区的亮度，必要时把文字色整套反过来。

    返回校正后的 pal 副本，并打上 'adapted' 标记。
    """
    W, H = im.size
    # 采样真正会写字的两块：顶部标题区 与 底部信息区
    top = _zone_luma(im, (0, 0, W, int(H * 0.26)))
    bot = _zone_luma(im, (0, int(H * 0.78), W, H))
    luma = (top + bot) / 2.0

    base_is_dark = luma < 128
    expect_dark_bg = not pal.get("on_light", False)

    out = dict(pal)
    if base_is_dark == expect_dark_bg:
        out["adapted"] = False
        return out

    # 方案与底图不匹配 → 把文字色系反转成能在该底图上读的那一套
    out["adapted"] = True
    if base_is_dark:
        # 深底：亮字 + 提亮强调色
        out.update({
            "on_light": False,
            "text": "#FFFFFF",
            "text_dim": "#A8ADB5",
            "text_faint": "#6B7078",
            "surface": "#FFFFFF",
            "surface_a": 14,
            "line": "#FFFFFF",
            "line_a": 42,
        })
        # 强调色也提亮一档，保证在深底上够跳
        if pal["accent"].lower() == brand.RED.lower():
            out["accent"] = brand.RED_LIFT
            out["accent_ink"] = "#FFFFFF"
    else:
        # 浅底：深字
        out.update({
            "on_light": True,
            "text": "#1A1A1A",
            "text_dim": "#4E5156",
            "text_faint": "#8B8F95",
            "surface": "#1A1A1A",
            "surface_a": 10,
            "line": "#1A1A1A",
            "line_a": 34,
        })
        if pal["accent"] == brand.RED_LIFT:
            out["accent"] = brand.RED
            out["accent_ink"] = "#FFFFFF"
    return out



def overlay(base_path: str, out_path: str, car: dict, scheme: str = "black-red",
            contact: dict | None = None, kind: str = "poster",
            logo_path: str | None = None, note: str | None = None,
            qr_image: str | None = None,
            qr_caption: str | None = "扫码查看更多二手车源") -> str:
    """在底图上叠加文案。返回输出路径。

    kind:
      poster — 朋友圈海报：走 poster.py 的排版系统（字号阶梯/字重合成/字距/双码）
      xhs    — 小红书图：只加大标题，保持清爽
      plain  — 原样输出，不叠任何文字（检测详情实拍页）
    """
    if kind == "plain":
        im = Image.open(base_path).convert("RGB")
        im.save(out_path, "PNG")
        return out_path

    if kind == "poster":
        import poster
        return poster.render(base_path, out_path, car, scheme, contact,
                             logo_path=logo_path, note=note,
                             qr_image=qr_image, qr_caption=qr_caption)

    return _overlay_pil(base_path, out_path, car, scheme, contact, kind,
                        logo_path, note, qr_image, qr_caption)


def _overlay_pil(base_path: str, out_path: str, car: dict, scheme: str,
                 contact: dict | None, kind: str, logo_path: str | None,
                 note: str | None, qr_image: str | None,
                 qr_caption: str | None) -> str:
    """旧的 PIL 手写坐标方案（降级用，保持原样不删）。"""
    pal = brand.get(scheme)
    contact = contact or {}

    im = Image.open(base_path).convert("RGBA")
    W, H = im.size
    # 缩放基准取「短边」：竖版 1080×1350 短边即 1080，字号与设计稿 1:1；
    # 横版 1920×1080 短边也是 1080，字号不会因为画布变宽而失控放大。
    s = min(W, H) / 1080.0
    # 横版（宽 > 高 1.2 倍）要换成「左文右车」的排版，否则文字全压在车身上
    wide = W > H * 1.2

    # 底图与配色方案不匹配时自动校正文字色，避免深字压深底
    pal = adapt_to_base(pal, im)
    light = bool(pal.get("on_light"))

    def S(v: float) -> int:
        return max(1, int(v * s))

    accent = _hex(pal["accent"])
    accent_ink = _hex(pal["accent_ink"])
    text_c = _hex(pal["text"])
    dim_c = _hex(pal["text_dim"])
    faint_c = _hex(pal["text_faint"])
    sh = _shadow(pal)
    sh_off = (0, S(3))

    def T(xy, txt, font, col, anchor="la"):
        """按底色决定是否带阴影的文字。"""
        nonlocal im
        if sh[3] == 0:
            im = _text(im, xy, txt, font, col + (255,), anchor=anchor)
        else:
            im = _text_with_shadow(im, xy, txt, font, col + (255,),
                                   shadow=sh, offset=sh_off, anchor=anchor)

    # 文字列：竖版铺满宽度；横版收窄到左侧 1/3，避免标题压到车身上
    if wide:
        col_x = S(56)
        col_w = int(W * 0.33) - S(56)
        # 横版兜底：左侧加一层从深到无的黑色渐变蒙版。
        # 即梦 16:9 出图时提示词已要求「车在右、左留白」，但底图未必听话，
        # 不压蒙版的话标题会直接压在白色车身上，读不清。
        grad_w = int(W * 0.52)
        alpha_row = Image.new("L", (grad_w, 1))
        for px in range(grad_w):
            t = px / grad_w
            alpha_row.putpixel((px, 0), max(0, int(225 * (1.0 - t ** 1.1))))
        veil = Image.new("RGBA", (grad_w, H), (0, 0, 0, 255))
        veil.putalpha(alpha_row.resize((grad_w, H), Image.BILINEAR))
        im.alpha_composite(veil, (0, 0))

        # 蒙版把左侧压成深底，所以文字色必须强制切到「深底亮字」那一套，
        # 否则 adapt_to_base 按原图判定为亮底、用深字，压在蒙版上会看不见。
        pal.update({
            "on_light": False,
            "text": "#FFFFFF",
            "text_dim": "#AEB3BB",
            "text_faint": "#757A83",
            "surface": "#FFFFFF",
            "surface_a": 16,
            "line": "#FFFFFF",
            "line_a": 48,
        })
        if pal["accent"].lower() == brand.RED.lower():
            pal["accent"] = brand.RED_LIFT
            pal["accent_ink"] = "#FFFFFF"
        accent = _hex(pal["accent"])
        accent_ink = _hex(pal["accent_ink"])
        text_c = _hex(pal["text"])
        dim_c = _hex(pal["text_dim"])
        faint_c = _hex(pal["text_faint"])
        light = False
        sh = _shadow(pal)
        sh_off = (0, S(3))
    else:
        col_x = S(56)
        col_w = W - S(112)
        # 竖版兜底：顶部压一层从上往下渐隐的暗色蒙版。
        # 即梦出的图车辆高度不固定，而 3:4→4:5 的中心裁切会把车整体上提，
        # 有时车顶会顶到标签区。加蒙版保证标题/数据/标签始终可读。
        gh = int(H * 0.46)
        alpha_col = Image.new("L", (1, gh))
        for py in range(gh):
            t = py / gh
            alpha_col.putpixel((0, py), max(0, int(150 * (1.0 - t ** 1.15))))
        veil = Image.new("RGBA", (W, gh), (0, 0, 0, 255))
        veil.putalpha(alpha_col.resize((W, gh), Image.BILINEAR))
        im.alpha_composite(veil, (0, 0))
        if pal.get("on_light"):
            # 蒙版把顶部压暗，浅底方案的文字色也要跟着翻成亮字
            pal.update({
                "on_light": False,
                "text": "#FFFFFF",
                "text_dim": "#AEB3BB",
                "text_faint": "#757A83",
                "surface": "#FFFFFF",
                "surface_a": 16,
                "line": "#FFFFFF",
                "line_a": 48,
            })
            if pal["accent"] == brand.RED:
                pal["accent"] = brand.RED_LIFT
                pal["accent_ink"] = "#FFFFFF"
            accent = _hex(pal["accent"])
            accent_ink = _hex(pal["accent_ink"])
            text_c = _hex(pal["text"])
            dim_c = _hex(pal["text_dim"])
            faint_c = _hex(pal["text_faint"])
            light = False
            sh = _shadow(pal)
            sh_off = (0, S(3))

    # ============ 页眉：品牌 logo（左） + 车况徽章（右） ============
    y_head = S(56)
    if logo_path and os.path.exists(logo_path):
        lg = Image.open(logo_path).convert("RGBA")
        lg = lg.crop(lg.split()[3].getbbox())
        lh = S(44)
        lw = int(lg.width * lh / lg.height)
        lg = lg.resize((lw, lh), Image.LANCZOS)
        if light:
            a = lg.split()[3]
            dark = Image.new("RGBA", lg.size, _hex(pal["text"]) + (255,))
            dark.putalpha(a)
            lg = dark
        im.alpha_composite(lg, (S(56), y_head))

    if car.get("grade"):
        badge = f"{car['grade']} 级车况"
        f_b = _font(S(28), True)
        tmp = ImageDraw.Draw(Image.new("RGB", (1, 1)))
        bb = tmp.textbbox((0, 0), badge, font=f_b)
        bw, bh = bb[2] - bb[0], bb[3] - bb[1]
        pad_x, pad_y = S(18), S(10)
        x1 = W - S(56)
        bx0 = x1 - bw - pad_x * 2
        by0 = y_head - S(2)
        layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        db = ImageDraw.Draw(layer)
        # 徽章：实底强调色 + 对比墨色字（只此一处用实底，够跳但不吵）
        db.rounded_rectangle([bx0, by0, bx0 + bw + pad_x * 2, by0 + bh + pad_y * 2],
                             radius=S(999), fill=accent + (255,))
        db.text((bx0 + pad_x, by0 + pad_y - bb[1]), badge, font=f_b,
                fill=accent_ink + (255,))
        im = Image.alpha_composite(im, layer)

    # ============ 主标题 + 副标题 + 分隔线 ============
    tagline = car.get("tagline", "")
    main = tagline.split("·")[0].strip() if tagline else ""
    sub = tagline.split("·")[1].strip() if "·" in tagline else ""

    y_t = S(132) if not wide else S(150)
    # ⚠️ 主标题字号不再写死。
    #
    # 历史事故（2026-12-24）：这里原本是 h_size = S(76) if wide else S(104)。
    # 104px 下「A 级车况」实际只占 498px = 画面 46%，
    # 而提示词里明明写着「占画面宽六成以上」—— 提示词是空的，代码说了算。
    # 结果主标题(46%)、副标题(46%)、小字(46%) 占宽几乎一样，没有层级。
    #
    # 现在由 typemap.fit_size 按「目标占宽 62%」反解：
    # 「A 级车况」5 字 -> 161px（占 61.8%）
    # 「时代祥菱 · 无需整备」12 字 -> 69px（同样占 61.8%）
    # 字数不同但视觉权重相同，这才是层级。
    if main:
        h_size = typemap.fit_size(main, "title", W)
        if wide:
            # 横版画布矮，主标题还得受高度约束，否则会顶出画面
            h_size = min(h_size, S(76))
        f_h = _font(h_size, True)
        f_h = _fit(main, f_h, col_w, S(40), True)
        T((col_x, y_t), main, f_h, text_c)
        y_next = y_t + int(f_h.size * 1.12)
    else:
        y_next = y_t

    if sub:
        s_size = typemap.fit_size(sub, "subtitle", W)
        f_s = _font(s_size, True)
        f_s = _fit(sub, f_s, col_w, S(28), True)
        T((col_x + S(2), y_next + S(6)), sub, f_s, accent)
        y_next = y_next + S(6) + int(f_s.size * 1.3)

    # 分隔短线：强调色，只此一处，用来切「标题区 / 数据区」
    y_line = y_next + S(22)
    lay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    dl = ImageDraw.Draw(lay)
    dl.rounded_rectangle([col_x, y_line, col_x + S(72), y_line + max(2, S(4))],
                         radius=max(1, S(2)), fill=accent + (235,))
    im = Image.alpha_composite(im, lay)
    y_next = y_line + S(30)

    if kind == "poster":
        specs = dict(car.get("specs") or [])
        mileage = specs.get("里程", "")
        if wide:
            # ---- 横版：里程与参数纵向堆叠在左栏，不横向铺开 ----
            y_stat = y_next + S(24)
            if mileage:
                f_big = _font(S(56), True)
                f_big = _fit(mileage, f_big, col_w, S(34), True)
                T((col_x, y_stat), mileage, f_big, text_c)
                y_stat += int(f_big.size * 1.24)
            side = [f"{k} {specs[k]}" for k in ("上牌", "燃料", "排放") if specs.get(k)]
            if side:
                f_side = _font(S(28), False)
                for i, t in enumerate(side[:3]):
                    T((col_x, y_stat + i * S(36)), t, f_side, dim_c)
                y_stat += len(side[:3]) * S(36)
            # 横版左栏窄，pill 标签会压到车身上，统一挪到左下，
            # 并加一条半透明深色底板——横版底图左下的车头常是亮白色，
            # 光靠渐变蒙版不够，底板能保证任何底图上都读得清。
            excl = (car.get("exclusions") or [])[:4]
            if excl:
                line = " · ".join(excl)
                f_ex = _fit(line, _font(S(28), True), col_w, S(28), True)
                tmp_e = ImageDraw.Draw(Image.new("RGB", (1, 1)))
                bb_e = tmp_e.textbbox((0, 0), line, font=f_ex)
                ew, eh = bb_e[2] - bb_e[0], bb_e[3] - bb_e[1]
                ex_y = H - S(170)
                pad_e = S(14)
                lay_e = Image.new("RGBA", (W, H), (0, 0, 0, 0))
                ImageDraw.Draw(lay_e).rounded_rectangle(
                    [col_x - pad_e, ex_y - pad_e,
                     col_x + ew + pad_e, ex_y + eh + pad_e],
                    radius=S(8), fill=(0, 0, 0, 132))
                im = Image.alpha_composite(im, lay_e)
                T((col_x, ex_y - bb_e[1]), line, f_ex, _hex("#DDE1E7"))

            # 横版底部：二维码卡靠右下，保障/免责在左下（蒙版范围内，保证可读）
            qs = S(128)
            qr = None
            qr_data = (contact.get("qr_data") or contact.get("wechat")
                       or contact.get("phone"))
            if qr_image and os.path.exists(qr_image):
                qr = load_qr_image(qr_image, qs).convert("RGBA")
            elif qr_data:
                qr = make_qr(qr_data, qs).convert("RGBA")

            pad = S(9)
            card_w, card_h = qs + pad * 2, qs + pad * 2
            qx = W - S(48) - card_w
            qy = H - S(48) - card_h
            card = Image.new("RGBA", (card_w, card_h), (0, 0, 0, 0))
            dc = ImageDraw.Draw(card)
            dc.rounded_rectangle([0, 0, card_w - 1, card_h - 1], radius=S(12),
                                 fill=(255, 255, 255, 255))
            if qr is not None:
                card.alpha_composite(qr, (pad, pad))
            im.alpha_composite(card, (qx, qy))

            # 引导语与联系文案右对齐到卡片左侧上方
            if qr is not None:
                tx_right = qx - S(14)
                if qr_caption:
                    f_cap = _font(S(28), True)
                    f_cap = _fit(qr_caption, f_cap, W - S(560), S(28), True)
                    tmp = ImageDraw.Draw(Image.new("RGB", (1, 1)))
                    bb = tmp.textbbox((0, 0), qr_caption, font=f_cap)
                    T((tx_right, qy + card_h // 2 - (bb[3] - bb[1]) // 2 - bb[1]),
                      qr_caption, f_cap, dim_c, anchor="ra")
                who = contact.get("name") or ""
                if who:
                    f_w = _font(S(30), True)
                    T((tx_right, qy - S(46)), who, f_w, text_c, anchor="ra")

            # 保障/免责放左下，宽度限制在蒙版内，不与二维码区打架
            if car.get("warranty"):
                f_w2 = _font(S(30), True)
                f_w2 = _fit(car["warranty"], f_w2, col_w, S(28), True)
                T((col_x, H - S(100)), car["warranty"], f_w2, text_c)
            if note:
                f_n = _font(S(28), False)
                f_n = _fit(note, f_n, col_w, S(28), False)
                T((col_x, H - S(52)), note, f_n, faint_c)
        else:
            # ---- 竖版：主数据（里程）与次数据（参数）横排 ----
            y_stat = y_next + S(34)
            if mileage:
                f_big = _font(S(66), True)
                f_big = _fit(mileage, f_big, col_w * 0.62, S(40), True)
                T((col_x, y_stat), mileage, f_big, text_c)
                tmp = ImageDraw.Draw(Image.new("RGB", (1, 1)))
                bb = tmp.textbbox((0, 0), mileage, font=f_big)
                side = [f"{k} {specs[k]}" for k in ("上牌", "燃料", "排放") if specs.get(k)]
                if side:
                    f_side = _font(S(28), False)
                    sx = col_x + (bb[2] - bb[0]) + S(28)
                    sy = y_stat + S(6)
                    for i, t in enumerate(side[:3]):
                        T((sx, sy + i * S(34)), t, f_side, dim_c)
                y_stat = y_stat + int(f_big.size * 1.3)

        # ============ 竖版底部区：三段式（参数来自 Ardot 设计稿实测）============
        # 右：二维码卡，卡底对齐 y=1190（1080 基准）
        # 中：联系文案 + 引导语，右对齐到卡左侧
        # 左：保障 y=1222 / 免责 y=1276，与右侧文字区完全分离不重叠
        BASE_H = 1350  # 设计基准高度

        def Y(v: float) -> int:
            """按设计基准 1350 高换算纵向位置。"""
            return max(1, int(v * H / BASE_H))

        if not wide:
            qs = S(140)
            qr = None
            qr_data = (contact.get("qr_data") or contact.get("wechat")
                       or contact.get("phone"))
            if qr_image and os.path.exists(qr_image):
                qr = load_qr_image(qr_image, qs).convert("RGBA")
            elif qr_data:
                qr = make_qr(qr_data, qs).convert("RGBA")

            pad = S(10)
            card_w, card_h = qs + pad * 2, qs + pad * 2
            qx = W - S(64) - card_w      # 卡片左上角 x
            qy = Y(1190) - card_h        # 卡片底边对齐 1190
            # 卡片：白色实底，圆角
            card = Image.new("RGBA", (card_w, card_h), (0, 0, 0, 0))
            dc = ImageDraw.Draw(card)
            dc.rounded_rectangle([0, 0, card_w - 1, card_h - 1], radius=S(14),
                                 fill=(255, 255, 255, 255))
            if qr is not None:
                card.alpha_composite(qr, (pad, pad))
            im.alpha_composite(card, (qx, qy))

            # 右侧文字区：右边界贴卡左侧留 16px，左边界 480
            tx_right = qx - S(16)
            tx_left = S(480)

            # ---- 引导语：卡左侧垂直居中
            if qr is not None and qr_caption:
                f_cap = _font(S(28), True)
                f_cap = _fit(qr_caption, f_cap, tx_right - tx_left, S(28), True)
                tmp = ImageDraw.Draw(Image.new("RGB", (1, 1)))
                bb = tmp.textbbox((0, 0), qr_caption, font=f_cap)
                cap_h = bb[3] - bb[1]
                T((tx_right, qy + (card_h - cap_h) // 2 - bb[1]),
                  qr_caption, f_cap, dim_c, anchor="ra")

            # ---- 联系文案：压在引导语上方（都右对齐）
            who = contact.get("name") or ""
            tel = contact.get("phone") or ""
            wx = contact.get("wechat") or ""
            if qr is not None and (who or tel or wx):
                lines2 = []
                if who:
                    f_who = _fit(who, _font(S(30), True),
                                 tx_right - tx_left, S(28), True)
                    lines2.append((who, f_who, text_c))
                if tel:
                    f_tel = _fit(tel, _font(S(30), True),
                                 tx_right - tx_left, S(28), True)
                    lines2.append((tel, f_tel, accent))
                if wx:
                    f_wx = _fit(f"微信 {wx}", _font(S(28), False),
                                tx_right - tx_left, S(28), False)
                    lines2.append((f"微信 {wx}", f_wx, dim_c))
                # 从引导语上方开始往上排
                yy = qy - S(16)
                for txt, f, col in reversed(lines2):
                    tmp = ImageDraw.Draw(Image.new("RGB", (1, 1)))
                    bb = tmp.textbbox((0, 0), txt, font=f)
                    yy -= (bb[3] - bb[1])
                    T((tx_right, yy - bb[1]), txt, f, col, anchor="ra")
                    yy -= S(12)

            # ---- 左下：标签两行 + 保障 + 免责，统一左对齐成一列 ----
            # 标签原本在数据区下方，但 3:4→4:5 中心裁切会把车整体上提，
            # 车顶经常顶到标签行。底部这块稳定留白更适合放标签。
            # 宽度上限＝右侧文字区的左边界（tx_left），避免撞上右对齐的引导语；
            # 一行放不下就折到第二行，最多两行。
            excl = (car.get("exclusions") or [])[:4]
            if excl:
                y_pill = Y(1030)
                f_pill = _font(S(28), True)
                max_w = tx_left - S(24)
                layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
                dp = ImageDraw.Draw(layer)
                tmp = ImageDraw.Draw(Image.new("RGB", (1, 1)))
                x, row = S(64), 0
                bb = tmp.textbbox((0, 0), excl[0], font=f_pill)
                step_y = (bb[3] - bb[1]) + S(18) + S(12)
                for t in excl:
                    bb = tmp.textbbox((0, 0), t, font=f_pill)
                    pw, ph = bb[2] - bb[0], bb[3] - bb[1]
                    if x + pw + S(32) > max_w:
                        x, row = S(64), row + 1
                        if row > 1:
                            break
                    py = y_pill + row * step_y
                    dp.rounded_rectangle(
                        [x, py, x + pw + S(32), py + ph + S(18)],
                        radius=S(6), fill=_rgba(pal["surface"], pal["surface_a"]),
                        outline=_rgba(pal["line"], pal["line_a"]), width=max(1, S(1)))
                    dp.text((x + S(16), py + S(9) - bb[1]), t, font=f_pill,
                            fill=dim_c + (255,))
                    x += pw + S(32) + S(12)
                im = Image.alpha_composite(im, layer)

            # ---- 左下：保障 + 免责（两行分开，不与右侧重叠）
            if car.get("warranty"):
                f_w = _font(S(30), True)
                f_w = _fit(car["warranty"], f_w, tx_left - S(64), S(28), True)
                T((S(64), Y(1222)), car["warranty"], f_w, text_c)
            if note:
                f_n = _font(S(28), False)
                f_n = _fit(note, f_n, tx_left - S(64), S(28), False)
                T((S(64), Y(1276)), note, f_n, faint_c)

    else:  # xhs：只加标题与少量标签，保持清爽
        if (car.get("exclusions") or []):
            f_t = _font(S(28), True)
            y = H - S(92)
            for i, t in enumerate((car.get("exclusions") or [])[:3]):
                T((S(56), y - i * S(38)), t, f_t, dim_c)

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    im.convert("RGB").save(out_path, quality=95)
    return out_path


def parse_contact(spec: str) -> dict:
    """解析联系方式字符串：姓名:手机号:微信号

    三项**都可以留空**——只写一个姓名（如「联系销售」）也是合法的。
    这样海报可以只靠小程序码承接流量，不必暴露手机号。

    重要：返回空 dict 表示**没有任何销售联系方式**，
    此时海报上不出现「联系销售 · 询价」这句文案（见 poster.py）。
    """
    parts = [p.strip() for p in (spec or "").split(":")]
    d = {}
    if len(parts) >= 1 and parts[0]:
        d["name"] = parts[0]
    if len(parts) >= 2 and parts[1]:
        d["phone"] = parts[1]
    if len(parts) >= 3 and parts[2]:
        d["wechat"] = parts[2]
    # 不再强制要求有一项——空联系方式是合法状态（只放小程序码）
    return d


if __name__ == "__main__":
    import json
    if len(sys.argv) < 4:
        print("usage: overlay.py <base.png> <out.png> <car.json> [scheme] [contact]",
              file=sys.stderr)
        sys.exit(2)
    car = json.load(open(sys.argv[3], encoding="utf-8"))
    scheme = sys.argv[4] if len(sys.argv) > 4 else brand.DEFAULT_SCHEME
    contact = parse_contact(sys.argv[5]) if len(sys.argv) > 5 else {}
    print(overlay(sys.argv[1], sys.argv[2], car, scheme, contact))
