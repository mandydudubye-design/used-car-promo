#!/usr/bin/env python3
"""car_position.py — 把车摆进「车区」，保证不被文字压住。

1080×1920 画板三段硬分界：
  0 ~ 845       文字区：品牌 / 主标题 / 副标题 / 里程参数 / 四个标签
  845 ~ 1536    车区  ：整车，车顶不进口文字区、车底不进底部区
  1536 ~ 1920   底部区：保障 / 检测 / 二维码

定位方法：**连通域分析**（2026-12-29 验证，比亮度阈值可靠）。
  1. 灰度 < 90 做二值反相 → 得到暗区
  2. 25×25 闭运算连接车的各部分（车窗、轮胎、货厢会断开）
  3. 取最大的、宽 > 55% 画面、高 < 75%、面积 > 3% 的连通域 = 车辆

踩过的坑（别再走）：
  · 亮度阈值 / 边缘密度在深色主题上不可靠（背景本身暗，分不出车）
  · 裁掉顶部会让车上移；要下移应在**顶部补背景**
  · 补背景用顶部 16~20 行的中位数颜色，不要用纯色
  · 整体下移会把车推出画面，只平移车所在段
"""
from __future__ import annotations

import numpy as np
from PIL import Image

TEXT_BOTTOM = 845
CAR_BOTTOM = 1536
CAR_TOP = 845
TARGET_CAR_TOP = 860          # 验收目标：车顶落在这里，离标签区 ≥112px


def _find_car(img_path: str) -> tuple[int, int] | None:
    """返回车辆连通域的 (y0, y1) 像素坐标；找不到返回 None。"""
    import cv2

    img = cv2.imread(img_path)
    if img is None:
        return None
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    h, w = g.shape
    _, bw = cv2.threshold(g, 90, 255, cv2.THRESH_BINARY_INV)
    k = cv2.getStructuringElement(cv2.MORPH_RECT, (25, 25))
    bw = cv2.morphologyEx(bw, cv2.MORPH_CLOSE, k)
    n, _, stats, _ = cv2.connectedComponentsWithStats(bw)
    best = None
    for i in range(1, n):
        x, y, ww, hh, area = stats[i]
        if ww > w * 0.55 and hh < h * 0.75 and area > h * w * 0.03:
            if best is None or area > best[4]:
                best = (x, y, ww, hh, area)
    if best is None:
        return None
    return best[1], best[1] + best[3]


def measure(img_path: str) -> dict | None:
    """返回车辆在 1080×1920 坐标系下的位置。"""
    band = _find_car(img_path)
    if band is None:
        return None
    im = Image.open(img_path)
    h = im.size[1]
    return {"car_top": band[0] / h * 1920, "car_bottom": band[1] / h * 1920}


def normalize_car_zone(img_path: str, out_path: str | None = None,
                       target_top: int = TARGET_CAR_TOP) -> dict:
    """车顶越线时，在顶部补背景让车整体下移。

    只平移车所在的那一段，不缩放、不裁车。
    """
    im = Image.open(img_path).convert("RGB")
    a = np.asarray(im).copy()
    h, w, _ = a.shape
    band = _find_car(img_path)
    if band is None:
        return {"ok": False, "reason": "未找到车辆连通域"}
    car_top = band[0] / h * 1920
    shift = int(max(0, target_top - car_top) / 1920 * h)
    if shift > 0:
        fill = np.median(a[:20].reshape(-1, 3), axis=0).astype(np.uint8)
        pad = np.broadcast_to(fill, (shift, w, 3))
        a = np.concatenate([pad, a[: h - shift]], axis=0)
    out = out_path or img_path
    Image.fromarray(a).save(out)
    m = measure(out)
    ok = bool(m and m["car_top"] >= CAR_TOP - 2 and m["car_bottom"] <= CAR_BOTTOM + 2)
    return {"ok": ok, "shift": shift,
            "car_top": round(m["car_top"]) if m else None,
            "car_bottom": round(m["car_bottom"]) if m else None}


if __name__ == "__main__":
    import sys
    for p in sys.argv[1:]:
        print(p, normalize_car_zone(p))
