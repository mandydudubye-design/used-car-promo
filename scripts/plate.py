#!/usr/bin/env python3
"""plate.py — 车牌处理：自动定位 + 智能遮盖

为什么要处理：二手车宣传图直接露出车牌，会泄露原车主信息，也不利于跨区域投放。
为什么不直接打高斯模糊：深色背景上会形成突兀的灰块，像马赛克故障。
做法：定位车牌 → 取车牌四周的车身底色 → 用同色渐变填充 → 保留车牌框线条感。

定位策略（双路）：
1. 颜色路：中国车牌底色是高饱和的蓝或绿，用 HSV 阈值找连通块。
2. 比例路：车牌宽高比约 3.1:1 ~ 3.6:1，且位于车头下部 1/3 区域。
两路都命中才算可信，只命中一路时放宽比例继续找。
"""
from __future__ import annotations

import os
import sys

import numpy as np
from PIL import Image, ImageFilter


def _blue_green_mask(arr: np.ndarray) -> np.ndarray:
    """返回车牌底色候选掩膜（蓝牌 / 新能源绿牌）。"""
    r = arr[:, :, 0].astype(int)
    g = arr[:, :, 1].astype(int)
    b = arr[:, :, 2].astype(int)
    mx = arr.max(2).astype(int)
    mn = arr.min(2).astype(int)
    sat = mx - mn

    # 蓝牌：b 明显高于 r，且饱和度足够
    blue = (b - r > 45) & (b > 70) & (sat > 55) & (g < b + 10)
    # 绿牌：g 最高且 b 也较高
    green = (g - r > 40) & (b > 60) & (sat > 45)
    return blue | green


def _components(mask: np.ndarray, min_area: int = 400) -> list[tuple[int, int, int, int, int]]:
    """简易连通域（BFS），返回 (x0, y0, x1, y1, area)。"""
    h, w = mask.shape
    seen = np.zeros_like(mask, dtype=bool)
    out = []
    for y in range(0, h, 2):
        for x in range(0, w, 2):
            if not mask[y, x] or seen[y, x]:
                continue
            stack = [(y, x)]
            seen[y, x] = True
            xs, ys = [], []
            while stack:
                cy, cx = stack.pop()
                xs.append(cx)
                ys.append(cy)
                for dy in (-2, 0, 2):
                    for dx in (-2, 0, 2):
                        ny, nx = cy + dy, cx + dx
                        if 0 <= ny < h and 0 <= nx < w and mask[ny, nx] and not seen[ny, nx]:
                            seen[ny, nx] = True
                            stack.append((ny, nx))
            if len(xs) >= min_area:
                out.append((min(xs), min(ys), max(xs), max(ys), len(xs)))
    return out


def find_plate(im: Image.Image, y_hint: float | None = None) -> tuple[int, int, int, int] | None:
    """定位车牌矩形，返回 (x0, y0, x1, y1)。找不到返回 None。"""
    W, H = im.size
    small = im.convert("RGB").resize((min(W, 900), int(min(W, 900) * H / W)), Image.BILINEAR)
    arr = np.asarray(small)
    sh, sw = arr.shape[:2]
    mask = _blue_green_mask(arr)

    best = None
    best_score = 0.0
    for x0, y0, x1, y1, area in _components(mask):
        bw, bh = x1 - x0 + 1, y1 - y0 + 1
        if bw < 20 or bh < 8:
            continue
        ratio = bw / bh
        # 车牌比例 3.1~3.6。倾斜安装时 bbox 会被拉高，放宽到 1.6~4.8
        if not (1.6 <= ratio <= 4.8):
            continue
        fill = area / float(bw * bh)
        # 车牌贴在黑色格栅上时连通块会被切碎，填充率可能低到 0.1，
        # 因此阈值放到 0.08，靠面积与比例共同把关
        if fill < 0.08:
            continue
        cy = (y0 + y1) / 2.0 / sh             # 纵向相对位置
        score = fill * min(ratio, 3.6) / 3.6
        if y_hint is not None and abs(cy - y_hint) < 0.12:
            score *= 1.6
        if score > best_score:
            best_score = score
            best = (x0, y0, x1, y1)

    if not best:
        return None
    sx, sy = W / float(sw), H / float(sh)
    x0, y0, x1, y1 = best
    pad_x = int((x1 - x0) * 0.06) + 2
    pad_y = int((y1 - y0) * 0.18) + 2
    return (
        max(0, int(x0 * sx) - pad_x),
        max(0, int(y0 * sy) - pad_y),
        min(W, int(x1 * sx) + pad_x),
        min(H, int(y1 * sy) + pad_y),
    )


def _body_color(im: Image.Image, box: tuple[int, int, int, int]) -> tuple[int, int, int]:
    """采样车牌紧邻区域的底色，用于填充。

    车牌可能贴在车身（白/灰）上，也可能挂在黑色格栅上。
    这里取紧邻车牌的一圈像素，选出现最多的亮度档，避免误取到远处背景。
    """
    W, H = im.size
    x0, y0, x1, y1 = box
    bw, bh = x1 - x0, y1 - y0
    pad = max(3, int(bh * 0.45))
    rx0, ry0 = max(0, x0 - pad), max(0, y0 - pad)
    rx1, ry1 = min(W, x1 + pad), min(H, y1 + pad)

    ring = im.crop((rx0, ry0, rx1, ry1)).convert("RGB")
    ra = np.asarray(ring).astype(int)
    rh, rw = ra.shape[:2]
    inner_x0, inner_y0 = x0 - rx0, y0 - ry0
    inner_x1, inner_y1 = inner_x0 + bw, inner_y0 + bh

    keep = np.ones((rh, rw), dtype=bool)
    keep[max(0, inner_y0):max(0, inner_y1), max(0, inner_x0):max(0, inner_x1)] = False
    px = ra[keep]
    if len(px) < 20:
        return (235, 235, 235)

    lum = px.mean(1)
    # 排除高饱和像素（可能是车身贴纸、装饰条、反光色斑）
    sat = px.max(1) - px.min(1)
    neutral = px[sat < 60]
    if len(neutral) >= 20:
        px, lum = neutral, neutral.mean(1)

    # 取中位数代表主流底色
    med = np.median(px, axis=0)
    return tuple(int(v) for v in med)


def mask_plate(im: Image.Image, box: tuple[int, int, int, int] | None = None,
               y_hint: float | None = None, method: str = "extend") -> tuple[Image.Image, tuple | None]:
    """智能遮盖车牌。box 为 None 时自动定位。

    method:
      extend  — 用车牌左右两侧的真实纹理镜像平铺填充（推荐）。
                格栅、车身饰条都是水平重复纹理，这样能延续原纹理，
                比 inpaint 的平滑模糊更自然。
      inpaint — OpenCV 图像修复，适合纹理简单的大面积区域。
      fill    — 四周底色纯色填充，最后的降级方案。
    """
    if box is None:
        box = find_plate(im, y_hint=y_hint)
    if not box:
        return im, None

    x0, y0, x1, y1 = box
    if x1 - x0 < 12 or y1 - y0 < 6:
        return im, None

    if method == "extend":
        try:
            return _extend(im, box), box
        except Exception:
            pass
    if method == "inpaint":
        try:
            return _inpaint(im, box), box
        except Exception:
            pass
    return _fill(im, box), box


def _extend(im: Image.Image, box: tuple[int, int, int, int]) -> Image.Image:
    """用左右两侧纹理镜像平铺填充车牌区域。

    车牌通常横跨水平重复纹理（格栅、车身腰线），
    从两侧各取等宽条带，镜像翻转后拼进去，纹理走向能接上。
    """
    W, H = im.size
    x0, y0, x1, y1 = box
    w, h = x1 - x0, y1 - y0
    out = im.convert("RGB").copy()

    # 向外扩，盖住车牌金属边框的反光
    pad = max(2, h // 14)
    py0, py1 = max(0, y0 - pad), min(H, y1 + pad)
    ph = py1 - py0

    half = w // 2
    # 左侧：取车牌左边等宽区域，水平镜像后贴到左半边
    lx1 = x0
    lx0 = max(0, x0 - half)
    if lx1 - lx0 >= 8:
        band = out.crop((lx0, py0, lx1, py1)).transpose(Image.FLIP_LEFT_RIGHT)
        band = band.resize((half, ph), Image.LANCZOS)
        out.paste(band, (x0, py0))
    else:
        # 左侧不足，用左侧最后一列拉伸
        col = out.crop((max(0, x0 - 2), py0, x0, py1)).resize((half, ph), Image.LANCZOS)
        out.paste(col, (x0, py0))

    # 右侧：取车牌右边等宽区域，水平镜像后贴到右半边
    rx0 = x1
    rx1 = min(W, x1 + (w - half))
    if rx1 - rx0 >= 8:
        band = out.crop((rx0, py0, rx1, py1)).transpose(Image.FLIP_LEFT_RIGHT)
        band = band.resize((w - half, ph), Image.LANCZOS)
        out.paste(band, (x0 + half, py0))
    else:
        col = out.crop((min(W, x1), py0, min(W, x1 + 2), py1)).resize((w - half, ph), Image.LANCZOS)
        out.paste(col, (x0 + half, py0))

    # 接缝羽化：把填充区与原图的边界柔化
    from PIL import ImageDraw
    blend = Image.new("L", (W, H), 0)
    ImageDraw.Draw(blend).rectangle([x0, py0, x1 - 1, py1 - 1], fill=255)
    blend = blend.filter(ImageFilter.GaussianBlur(max(1, pad // 2)))
    return Image.composite(out, im.convert("RGB"), blend)


def _inpaint(im: Image.Image, box: tuple[int, int, int, int]) -> Image.Image:
    """用 OpenCV inpaint 重建车牌区域，保留格栅/车身纹理。"""
    import cv2

    W, H = im.size
    x0, y0, x1, y1 = box
    # 向外扩一圈，确保盖住车牌边缘的金属反光
    m = max(3, (y1 - y0) // 12)
    bx0, by0 = max(0, x0 - m), max(0, y0 - m)
    bx1, by1 = min(W, x1 + m), min(H, y1 + m)

    arr = np.asarray(im.convert("RGB"))
    mask = np.zeros(arr.shape[:2], dtype=np.uint8)
    mask[by0:by1, bx0:bx1] = 255

    # 修复半径按区域大小自适应，太小会留车牌色残影
    radius = max(5, int(min(bx1 - bx0, by1 - by0) * 0.35))
    fixed = cv2.inpaint(arr[:, :, ::-1], mask, radius, cv2.INPAINT_TELEA)
    out = Image.fromarray(fixed[:, :, ::-1])

    # 修复区边缘做羽化融合，避免出现接缝
    blend_mask = Image.new("L", (W, H), 0)
    from PIL import ImageDraw
    ImageDraw.Draw(blend_mask).rectangle([bx0, by0, bx1 - 1, by1 - 1], fill=255)
    blend_mask = blend_mask.filter(ImageFilter.GaussianBlur(max(2, m // 2)))
    return Image.composite(out, im.convert("RGB"), blend_mask)


def _fill(im: Image.Image, box: tuple[int, int, int, int]) -> Image.Image:
    """纯色填充（降级方案）。"""
    x0, y0, x1, y1 = box
    color = _body_color(im, box)
    plate = im.crop((x0, y0, x1, y1)).convert("RGB")
    w, h = plate.size

    grad = Image.new("RGB", (w, h), color)
    ga = np.asarray(grad).astype(float)
    ramp = np.linspace(1.03, 0.94, h).reshape(h, 1, 1)
    grad = Image.fromarray(np.clip(ga * ramp, 0, 255).astype(np.uint8))

    feather = max(2, min(h, w) // 40)
    mnp = np.zeros((h, w), dtype=np.uint8)
    mnp[feather:h - feather, feather:w - feather] = 255
    mask = Image.fromarray(mnp).filter(ImageFilter.GaussianBlur(feather))

    im.paste(grad, (x0, y0), mask)
    return im


def process(src: str, dst: str, box=None, y_hint=None) -> tuple[str, tuple | None]:
    im = Image.open(src).convert("RGB")
    out, found = mask_plate(im, box, y_hint=y_hint)
    os.makedirs(os.path.dirname(os.path.abspath(dst)), exist_ok=True)
    out.save(dst, quality=94, subsampling=1)
    return dst, found


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("usage: plate.py <src> <dst> [x0,y0,x1,y1]", file=sys.stderr)
        sys.exit(2)
    b = None
    if len(sys.argv) > 3:
        b = tuple(int(v) for v in sys.argv[3].split(","))
    p, f = process(sys.argv[1], sys.argv[2], b)
    print("saved", p, "plate", f)
