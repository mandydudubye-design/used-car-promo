#!/usr/bin/env python3
"""plate_brand.py — 把真实车牌换成品牌牌（红底 + 白色 logo）

为什么这样做（而不是抹掉车牌）：
1. 合规：车牌会暴露原车主信息，不能露出。
2. 品牌：车牌位是画面正中、最自然的品牌露出点，比水印更可信。
3. 视觉：抹掉会在格栅上留下模糊块；换牌保留了牌照的形状与透视，最自然。

技术要点：
- 车牌常是斜贴的梯形，必须用四点透视变换（getPerspectiveTransform）贴图。
- 贴图前先把原车牌连同金属边框反光一起用品牌色覆盖，避免边缘露馅。
- logo 用白色透明 PNG；没有 logo 时用文字渲染兜底。
"""
from __future__ import annotations

import os
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import brand  # noqa: E402
import plate as plate_mod  # noqa: E402

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_LOGO = os.path.join(SKILL_DIR, "assets", "会享福二手车.png")

# ════════════════════════════════════════════════════════════
# 牌面留白规范 —— 对齐「用户认可的那一版」output/poster.png
# ════════════════════════════════════════════════════════════
# ⚠️ 这里有两套量法，别混用（2026-12-25 踩过这个坑）：
#
#   A. 含描边口径（量到的是「描边外沿到外沿」）
#      占宽 99.5% / 占高 86.0% / 上 6.5% / 下 7.5%
#      —— 基准 poster.png 上量到的就是这个数。它其实是内描边
#         的跨度，不是 logo 的跨度。拿它当 logo 目标值会永远对不上。
#
#   B. 排描边口径（先挖掉描边区，再量 logo 本身）
#      占宽 93.0% / 占高 84.8% / 上下各 7.6% / 左右各 3.5%
#      —— 这才是 logo 的真实占比，本实现量出来的就是这组数，
#         与基准一致。✅
#
# 所以：LOGO_PAD_X/Y 不是「离牌面边缘的距离」，而是历史遗留参数，
# 现在由 INSET_GAP + 描边几何决定 logo 位置（见 make_plate_face）。
# 保留这两个常量只是为了不破坏外部引用，实际布局不再读它们。
LOGO_PAD_X = 0.005
LOGO_PAD_Y = 0.07

# logo 与内描边之间留的空隙（像素）。1 表示紧贴描边内侧。
# 设为 0 或负数会让 logo 压到描边线上，量测时会把描边算进 logo 占比。
INSET_GAP = 1

# 贴牌时四边形外扩比例。1.10 = 外扩 10%。
# ⚠️ 这个值不能小于 1.08：实测 find_plate_quad 会略小于真实车牌
# （上边漏 3px、下边漏 8px），不扩就会露出原牌的字迹边，
# OCR 仍能读出原车牌号 —— 那是合规事故。
QUAD_EXPAND = 1.10

# 品牌字体（macOS 自带，用于无 logo 时渲染文字）
CN_FONT_CANDIDATES = [
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/STHeiti Medium.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
]


def find_plate_quad(im: Image.Image, hint: tuple | None = None) -> np.ndarray | None:
    """检测车牌四角（透视用），返回 4x2 数组，顺序为 左上/右上/右下/左下。

    优先用 minAreaRect 求倾斜矩形，比轴对齐 bbox 更贴合斜贴车牌。
    """
    try:
        import cv2
    except ImportError:
        return None

    arr = np.asarray(im.convert("RGB"))
    H, W = arr.shape[:2]
    r = arr[:, :, 0].astype(int)
    g = arr[:, :, 1].astype(int)
    b = arr[:, :, 2].astype(int)
    sat = arr.max(2).astype(int) - arr.min(2).astype(int)

    # 蓝牌 / 绿牌底色
    mask = ((b - r > 45) & (b > 70) & (sat > 55)) | ((g - r > 40) & (b > 60) & (sat > 45))
    m = (mask.astype(np.uint8)) * 255

    # 限制搜索范围，减少车身反光干扰
    if hint:
        x0, y0, x1, y1 = hint
        pad = int((y1 - y0) * 0.6)
        box = np.zeros_like(m)
        box[max(0, y0 - pad):min(H, y1 + pad), max(0, x0 - pad):min(W, x1 + pad)] = m[
            max(0, y0 - pad):min(H, y1 + pad), max(0, x0 - pad):min(W, x1 + pad)]
        m = box

    # 形态学闭运算，把被螺丝/字符切断的车牌连成整体
    k = cv2.getStructuringElement(cv2.MORPH_RECT, (9, 9))
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, k)

    cnts, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    best, best_area = None, 0
    for c in cnts:
        a = cv2.contourArea(c)
        if a < 800:
            continue
        rect = cv2.minAreaRect(c)
        (cx, cy), (rw, rh), ang = rect
        if rw < 10 or rh < 10:
            continue
        long_s, short_s = max(rw, rh), min(rw, rh)
        ratio = long_s / short_s
        if not (1.8 <= ratio <= 5.2):
            continue
        if a > best_area:
            best_area, best = a, cv2.boxPoints(rect)

    if best is None:
        return None

    pts = np.array(best, dtype="float32")
    # 排序：先按 y 分上下两组，再各自按 x 排左右
    s = pts.sum(1)
    d = np.diff(pts, axis=1).ravel()
    tl = pts[np.argmin(s)]
    br = pts[np.argmax(s)]
    tr = pts[np.argmin(d)]
    bl = pts[np.argmax(d)]
    quad = np.array([tl, tr, br, bl], dtype="float32")

    # 长边在上：若上边明显短于下边，说明方向判反，旋转一位
    w_top = np.linalg.norm(quad[1] - quad[0])
    w_bot = np.linalg.norm(quad[2] - quad[3])
    if w_top < w_bot * 0.8:
        quad = np.roll(quad, 1, axis=0)
    return quad


def _logo_image(logo_path: str | None, color: str, width: int, height: int,
                logo_crop: tuple[float, float] | None = None) -> Image.Image | None:
    """载入白色 logo 并着色、缩放。

    logo_crop 为 (起, 止) 的水平比例区间，用于只取 logo 的一部分。
    车牌宽高比约 3:1，6 个字的全称会被压得太小，通常只取「会享福」三个字。
    """
    p = logo_path or DEFAULT_LOGO
    if not os.path.exists(p):
        return None
    lg = Image.open(p).convert("RGBA")
    lg = lg.crop(lg.split()[3].getbbox())
    if logo_crop:
        a, b = logo_crop
        lg = lg.crop((int(lg.width * a), 0, int(lg.width * b), lg.height))
        lg = lg.crop(lg.split()[3].getbbox())
    lg = lg.resize((max(1, width), max(1, height)), Image.LANCZOS)
    rgb = Image.new("RGBA", lg.size, color)
    rgb.putalpha(lg.split()[3])
    return rgb


def _text_logo(text: str, color: str, width: int, height: int) -> Image.Image:
    """无 logo 文件时用字体渲染品牌文字。"""
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    dr = ImageDraw.Draw(img)
    font = None
    for fp in CN_FONT_CANDIDATES:
        if os.path.exists(fp):
            try:
                # 字号按高度自适应，逐级下调直到能放下
                for size in range(int(height * 1.1), 8, -1):
                    f = ImageFont.truetype(fp, size)
                    bb = dr.textbbox((0, 0), text, font=f)
                    if bb[2] - bb[0] <= width * 0.92:
                        font = f
                        break
                if font:
                    break
            except Exception:
                continue
    if font is None:
        font = ImageFont.load_default()
    bb = dr.textbbox((0, 0), text, font=font)
    tw, th = bb[2] - bb[0], bb[3] - bb[1]
    dr.text(((width - tw) / 2 - bb[0], (height - th) / 2 - bb[1]), text, font=font, fill=color)
    return img


def make_plate_face(scheme: dict, w: int, h: int, logo_path: str | None = None,
                    text: str = "会享福二手车",
                    logo_crop: tuple[float, float] | None = None) -> Image.Image:
    """生成品牌牌面（正视图），之后透视贴到车头上。

    ════════════════════════════════════════════════════════════
    规范：完整 logo 拉伸铺满牌面（2026-12-25 用户明确要求）
    ════════════════════════════════════════════════════════════
    用户原话：「你这个太丑了，要使用这个字体并且拉伸展示在车牌区域内，
              之前你这版车牌处理的就很好啊，你保留方法和规范」

    所以这里以「之前那版」（成品 `output/poster.png`）为基准，
    实测它的牌面结构并固化成常量：

      · 牌面 200×92，logo 占宽 99.5%、占高 86.0%
      · 左留白 0.0% / 右留白 0.5%  —— logo 横向几乎顶满
      · 上留白 6.5% / 下留白 7.5%  —— 只留一条窄边

    ⚠️ 曾经的两个错误做法（别再改回去）：
      1. logo_crop 默认 (0.0, 0.505)，**只取「会享福」三个字**，
         完整品牌名被切掉了。用户要的是「会享福二手车」全称。
      2. 按 logo 原始比例等比内嵌 —— logo 是 6.75:1，车牌是 3:1，
         等比内嵌后高度只剩一半，牌面上半部全是空红，非常丑。
         用户明确要求「拉伸展示」，所以允许非等比拉伸。

    为什么不担心变形：这个 logo 是纯文字标（无图形、无圆），
    横向拉伸 1.5 倍左右肉眼几乎看不出，反而显得更「正式、像真牌照」。
    这与「车辆本体绝不重绘」是两件事——车不能变形，牌面文字可以。
    """
    bg = scheme["plate_bg"]
    fg = scheme["plate_text"]
    face = Image.new("RGBA", (w, h), bg)

    dr = ImageDraw.Draw(face)
    # 内描边：模拟牌照的凹槽（旧版规范：高度 1/22 处起，线宽 1/40）
    inset = max(2, h // 22)
    stroke = max(2, h // 40)
    dr.rectangle([inset, inset, w - inset - 1, h - inset - 1],
                 outline=fg, width=stroke)

    # logo 可用区 = 描边内沿再内缩 INSET_GAP。
    # 之前按「牌面边缘 - pad」算，会压到描边线上（见顶部注释的量测错误）。
    ix0 = inset + stroke + INSET_GAP
    iy0 = inset + stroke + INSET_GAP
    ix1 = w - inset - stroke - INSET_GAP
    iy1 = h - inset - stroke - INSET_GAP
    lw, lh = max(1, ix1 - ix0), max(1, iy1 - iy0)

    probe = _logo_image(logo_path, fg, 1000, 1000, logo_crop)
    if probe is not None:
        # 直接拉伸到可用区，不等比内嵌
        logo = _logo_image(logo_path, fg, lw, lh, logo_crop)
    else:
        logo = _text_logo(text, fg, lw, lh)

    face.alpha_composite(logo, ((w - logo.width) // 2, (h - logo.height) // 2))
    return face


def paste_on_car(im: Image.Image, quad: np.ndarray, scheme: dict,
                 logo_path: str | None = None, logo_text: str = "会享福二手车",
                 expand: float = 1.0) -> Image.Image:
    """把品牌牌按透视贴到车牌位置。

    expand > 1 时把四边形外扩，盖住原车牌的金属边框与反光。

    ⚠️ 默认值从 1.05 改成 1.0（2026-12-25）：
    外扩已经统一在 apply() 里用 QUAD_EXPAND=1.10 做过了。
    这里再乘 1.05 会变成 1.155 —— 二次外扩，牌会盖住车头格栅。
    只有**单独调用**本函数（不走 apply）时才需要传 expand。
    """
    import cv2

    out = im.convert("RGB").copy()
    arr = np.asarray(out)

    # 外扩四边形（以中心为基准）
    c = quad.mean(axis=0)
    q = (quad - c) * expand + c

    w_top = np.linalg.norm(q[1] - q[0])
    w_bot = np.linalg.norm(q[2] - q[3])
    h_l = np.linalg.norm(q[3] - q[0])
    h_r = np.linalg.norm(q[2] - q[1])
    pw = int(max(w_top, w_bot))
    ph = int(max(h_l, h_r))
    if pw < 24 or ph < 8:
        return out

    face = make_plate_face(scheme, pw, ph, logo_path, logo_text)
    face_rgb = np.asarray(face.convert("RGB"))

    # 目标画布尺寸需覆盖外扩后的范围
    xs, ys = q[:, 0], q[:, 1]
    x0, x1 = int(np.floor(xs.min())) - 2, int(np.ceil(xs.max())) + 2
    y0, y1 = int(np.floor(ys.min())) - 2, int(np.ceil(ys.max())) + 2
    x0, y0 = max(0, x0), max(0, y0)
    x1, y1 = min(out.width, x1), min(out.height, y1)

    src = np.array([[0, 0], [pw - 1, 0], [pw - 1, ph - 1], [0, ph - 1]], dtype="float32")
    dst = q.astype("float32")

    M = cv2.getPerspectiveTransform(src, dst)
    warped = cv2.warpPerspective(face_rgb, M, (out.width, out.height),
                                 flags=cv2.INTER_LANCZOS4,
                                 borderMode=cv2.BORDER_CONSTANT,
                                 borderValue=(0, 0, 0))

    # 贴图掩膜：仅填充四边形内部，边缘羽化
    mask = np.zeros((out.height, out.width), dtype=np.uint8)
    cv2.fillConvexPoly(mask, dst.astype(np.int32), 255)
    mask = cv2.GaussianBlur(mask, (3, 3), 0).astype(np.float32)[:, :, None] / 255.0

    region = arr.astype(np.float32)
    region = warped.astype(np.float32) * mask + region * (1 - mask)
    out = Image.fromarray(np.clip(region, 0, 255).astype(np.uint8))
    return out


def _expand_quad(quad: np.ndarray, ratio: float = 0.10) -> np.ndarray:
    """把四边形以质心为中心向外扩一圈。

    ⚠️ 为什么必须扩（2026-12-25 实测，真车图 `9c6ac7d1...jpg`）：
    find_plate_quad 拟合出的四边形会**略小于**真实车牌 —— 那次 quad
    上边界 1869 而 bbox 上边界 1866，漏了 3px；下边界 1991 而 bbox 1999，
    漏了 8px。贴完牌 OCR 仍然能读出原车牌号「新N-UR183」，
    等于原车主信息没被盖掉，是合规事故。

    扩 10% 的原因：车牌四周通常还有一圈黑色边框/反光，
    那圈不属于牌面但会露出原牌的字迹边。多盖一点比漏一点安全得多。
    """
    q = quad.astype(np.float32)
    c = q.mean(axis=0)
    return c + (q - c) * (1.0 + ratio)


def apply(im: Image.Image, scheme_name: str = brand.DEFAULT_SCHEME,
          logo_path: str | None = None, logo_text: str = "会享福二手车",
          plate_box: tuple | None = None) -> tuple[Image.Image, str]:
    """完整流程：定位车牌 → 贴品牌牌。返回 (新图, 状态说明)。"""
    scheme = brand.get(scheme_name)

    # 先拿轴对齐 bbox 作为搜索提示
    bbox = plate_box or plate_mod.find_plate(im)
    quad = find_plate_quad(im, hint=bbox)

    if quad is None:
        if bbox is None:
            return im, "未检测到车牌，已跳过换牌"
        # 没有透视信息时，用 bbox 构造正矩形
        x0, y0, x1, y1 = bbox
        quad = np.array([[x0, y0], [x1, y0], [x1, y1], [x0, y1]], dtype="float32")
        note = "未取到车牌倾斜角，按正矩形贴牌"
    else:
        note = "已按车牌透视贴牌"

    # 外扩：确保完全盖住原牌，不留字迹边
    quad = _expand_quad(quad, QUAD_EXPAND - 1.0)
    note += f"（已外扩 {int((QUAD_EXPAND - 1) * 100)}% 盖住原牌）"

    return paste_on_car(im, quad, scheme, logo_path, logo_text), note


# ════════════════════════════════════════════════════════════
# 补牌：AI 已经把车牌抹掉的情况
# ════════════════════════════════════════════════════════════

# 牌位锚点（相对**车身 bbox** 的归一化坐标），实测自人工校准。
#
# ⚠️ 为什么不用纯几何推算：
#    试过「找车身最右端 → 往内退 4.5% → 取竖向 62%~84%」这套，
#    在 874×676 抠图上算出来 x[802,866]，而人工校准的正确位置是
#    x[638,686] —— 差了 160px，牌直接贴到车尾去了。
#    原因：这类平头微卡的「最右端」其实是驾驶室后方，不是车头，
#    靠外轮廓无法区分「车头端」和「车尾端」。
#    所以改成用人工校准出来的归一化锚点，跨图复用稳定得多。
#
# ════════════════════════════════════════════════════════════
# 2026-12-25 第二次修正：旧锚点把牌贴到了车轮上
# ════════════════════════════════════════════════════════════
# 用户反馈：「你这个车图没有优化，车牌贴到了车轱辘上」
#
# 旧值 PLATE_ANCHOR_U=0.7613 / V=0.7399 / W_RATIO=0.0556 算出来
# 牌位 x[640,688] y[491,515]，中心 (664,498)。而这张图的前轮中心是
# (600,622)、直径 79px（上沿 y=582）—— 牌距轮子只有 148px，
# 且落在车身**侧面中段**，看起来就像贴在轮子上。
#
# 根因：0.7613 这个 u 值是照着「车头朝右、前脸在 x≈660」估的，
# 但那块 x[639,699] y[401,513] 的暗区其实不是前脸，是**驾驶室侧窗+轮拱**。
# 真正的前脸面在 x[750,849]（竖直的驾驶室正面），
# 保险杠深色带在 y[384,408]。
#
# 同时牌宽从 5.56% 提到 11.01%：5.56% 只有 48px 宽，缩到牌面上的
# logo 根本看不清；基准版（用户认可的那张）牌宽占车身 17.3%，
# 本图前脸受透视压缩只有 99px，11.01% 是能塞进前脸的最大值。
#
# 校验方法（每次改完必须跑）：牌下沿要离前轮上沿足够远，
# 且牌必须落在前脸面的 x 区间内。本次：牌 y 下沿 428，
# 前轮上沿 582，间距 154px；牌 x[753,847] ⊂ 前脸 x[750,849] ✅
PLATE_ANCHOR_U = 0.9212   # 牌面中心 x / 车身宽
PLATE_ANCHOR_V = 0.5957   # 牌面中心 y / 车身高
PLATE_W_RATIO = 0.1101    # 牌宽 / 车身宽
PLATE_H_RATIO = 0.0628    # 牌高 / 车身高（= 42/669，实测值）
# 牌高必须独立给，不能沿用「牌宽/3」：
# 标准车牌是 3:1，但 3/4 视角下车牌被透视压扁，实测宽高比只有 2.28。
# 按 3:1 算会得到 96×32，牌明显偏扁，logo 也被压得难认。
PLATE_TILT_RATIO = 0.1368  # 上沿倾斜量 / 牌宽（前脸透视，远侧上边略高）


def _front_face_quad(im: Image.Image) -> tuple[np.ndarray, str] | None:
    """在抠图上按归一化锚点推算车头保险杠牌位。

    ════════════════════════════════════════════════════════════
    为什么需要这个函数
    ════════════════════════════════════════════════════════════
    即梦生成海报底图时，会把车牌抹掉（避免露出原车主信息）。
    这时 `apply()` 走不通 —— `find_plate` / `find_plate_quad`
    找的是「蓝牌 / 绿牌的蓝绿底色」，图上根本没有那块颜色。

    实测 2026-12-25：画布 `761452635123447` 的车辆抠图
    （874×676）上，find_plate 在 1x/2x/3x 三个尺度全部返回 None，
    OCR 只读出「<CNG」——车牌确实已被抹掉，不是检测失效。

    这条路径只做「添加品牌牌」，不需要外扩盖原牌
    （原牌不存在，没有要盖的东西）。
    """
    arr = np.asarray(im.convert("RGBA")).astype(np.float32)
    al = arr[:, :, 3]
    mask = al > 128
    if not mask.any():
        return None
    H, W = mask.shape
    ys, xs = np.where(mask)
    bx0, bx1, by0, by1 = xs.min(), xs.max(), ys.min(), ys.max()
    bw, bh = bx1 - bx0, by1 - by0
    if bw < 40 or bh < 40:
        return None

    cx = bx0 + bw * PLATE_ANCHOR_U
    cy = by0 + bh * PLATE_ANCHOR_V
    pw = max(24, int(bw * PLATE_W_RATIO))
    # 牌高走独立比例，不套 3:1 —— 见 PLATE_H_RATIO 的注释
    ph = max(8, int(round(bh * PLATE_H_RATIO)))
    # 倾斜量按牌宽算，但上限压在牌高的 55% 内（太大会糊成平行四边形）
    tilt = min(ph * 0.55, pw * PLATE_TILT_RATIO)

    x0 = cx - pw / 2.0
    x1 = cx + pw / 2.0
    y0 = cy - ph / 2.0
    x0 = max(1.0, min(W - 2.0, x0))
    x1 = max(2.0, min(W - 1.0, x1))
    y0 = max(1.0, min(H - 2.0, y0))

    quad = np.array([
        [x0, y0],
        [x1, y0 + tilt],
        [x1, y0 + tilt + ph],
        [x0, y0 + ph],
    ], dtype=np.float32)
    note = (f"抠图上无车牌（AI 已抹除），按锚点补牌："
            f"牌位 x[{int(x0)},{int(x1)}] y[{int(y0)},{int(y0 + tilt + ph)}]"
            f"（{pw}×{ph}，倾斜 {tilt:.0f}px）")
    return quad, note


def add_plate(im: Image.Image, scheme_name: str = brand.DEFAULT_SCHEME,
              logo_path: str | None = None,
              logo_text: str = "会享福二手车",
              quad: np.ndarray | None = None) -> tuple[Image.Image, str]:
    """在**没有原车牌**的图上补一块品牌牌。

    与 `apply()` 的区别：
      · apply()  = 替换（有原牌 → 盖住 → 贴新牌，必须外扩防露字）
      · add_plate = 添加（无原牌 → 直接贴新牌，不需要外扩）

    适用场景：即梦出底图时把车牌抹掉了（这是常见且正确的情况，
    抹掉是为了保护原车主隐私），但海报上车牌位空着很难看，
    也丢了一次最自然的品牌露出。

    传 quad 可跳过几何推算，直接用给定四点（画布微调时用）。
    """
    scheme = brand.get(scheme_name)
    if quad is None:
        got = _front_face_quad(im)
        if got is None:
            return im, "无法推算前脸位置，已跳过补牌"
        quad, note = got
    else:
        note = "按指定四点补牌"
    return paste_on_car(im, quad, scheme, logo_path, logo_text), note


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("usage: plate_brand.py <src> <dst> [scheme] [logo.png]",
              file=sys.stderr)
        sys.exit(2)
    src, dst = sys.argv[1], sys.argv[2]
    scheme_name = sys.argv[3] if len(sys.argv) > 3 else brand.DEFAULT_SCHEME
    logo = sys.argv[4] if len(sys.argv) > 4 else None
    im = Image.open(src).convert("RGB")
    out, note = apply(im, scheme_name, logo)
    if "未检测到" in note:
        # 原牌不存在 → 走补牌路径
        out, note = add_plate(im, scheme_name, logo)
    out.save(dst, quality=94, subsampling=1)
    print("saved", dst, "|", note)
