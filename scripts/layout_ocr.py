#!/usr/bin/env python3
"""layout_ocr.py — 按坐标重建表格行，解决「标签一栏、值一栏」版式

检测报告的「车辆基本信息」是左右两栏表格：
    车牌号码：    新NUR183
    车型分类：    载货车
纯文本 OCR 会把整列标签和整列值分别吐出，导致「车牌号码：」后面没有值。
本模块用 boundingBox 把同一水平行的碎片拼回去，再按列切分。

另外：Vision 在超过 ~2500px 的长图上识别率会明显下降，因此始终切片处理，
段内做行重建（行内配对只需段内局部坐标，无需全局换算）。
"""
from __future__ import annotations

import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vision  # noqa: E402

from PIL import Image  # noqa: E402

SEG_H = 2200        # 每段目标高度（原图像素）
OVERLAP = 100       # 段间重叠，避免切断行
MIN_W = 1600        # 放大后最小宽度，提升小字识别率


def _line_rows(boxes: list[dict], tol: float = 0.012) -> list[list[dict]]:
    """把 OCR 框按纵向中心聚成行（归一化坐标，原点左下）。"""
    items = sorted(((b["y"] + b["h"] / 2.0, b) for b in boxes), key=lambda t: -t[0])
    rows: list[list[dict]] = []
    for cy, b in items:
        for row in rows:
            rcy = row[0]["y"] + row[0]["h"] / 2.0
            if abs(rcy - cy) <= tol:
                row.append(b)
                break
        else:
            rows.append([b])
    for row in rows:
        row.sort(key=lambda b: b["x"])
    return rows


def row_text(boxes: list[dict], tol: float = 0.012) -> list[str]:
    """每行拼成一段文本，列之间用双空格分隔（便于后续按列切）。"""
    return ["  ".join(b["text"] for b in row) for row in _line_rows(boxes, tol)]


def _segments(img_path: str):
    """生成 (临时文件路径, 段高度) 列表；短图直接返回原图。"""
    with Image.open(img_path) as im:
        W, H = im.size
        if H <= SEG_H * 1.2:
            return [(img_path, H)], None
        tmpdir = tempfile.mkdtemp(prefix="lay_")
        segs = []
        y = 0
        idx = 0
        while y < H:
            y2 = min(H, y + SEG_H)
            crop = im.crop((0, y, W, y2)).convert("RGB")
            if crop.width < MIN_W:
                s = MIN_W / crop.width
                crop = crop.resize((int(crop.width * s), int(crop.height * s)), Image.LANCZOS)
            p = os.path.join(tmpdir, f"s_{idx}.png")
            crop.save(p)
            segs.append((p, y2 - y))
            idx += 1
            if y2 >= H:
                break
            y = y2 - OVERLAP
        return segs, tmpdir


def read_rows(img_path: str) -> list[str]:
    """对图片做带坐标 OCR，返回重建后的文本行（自上而下）。"""
    segs, _ = _segments(img_path)
    lines: list[str] = []
    for p, _h in segs:
        boxes = vision.ocr_boxes(p)
        if boxes:
            lines.extend(row_text(boxes))
    return lines


def _dedupe(lines: list[str]) -> list[str]:
    """去掉切片重叠导致的重复行（保留首次出现）。"""
    seen: set[str] = set()
    out: list[str] = []
    for ln in lines:
        key = "".join(ln.split())
        if key and key not in seen:
            seen.add(key)
            out.append(ln)
    return out


def kv_pairs(img_path: str) -> dict[str, str]:
    """从「标签列 + 值列」版式中提取键值对。

    同一行内若有多个「xxx：yyy」片段，逐个拆出；
    标签无值且同行右侧还有独立文本时，视为值（双空格分隔的第二列）。
    """
    result: dict[str, str] = {}
    for line in _dedupe(read_rows(img_path)):
        segs = [s.strip() for s in line.split("  ") if s.strip()]
        for i, seg in enumerate(segs):
            key, val = "", ""
            for sep in ("：", ":"):
                if sep in seg:
                    key, val = (x.strip() for x in seg.split(sep, 1))
                    break
            if not key:
                continue
            # 标签单独成段、值在右侧独立段的情况
            if not val and i + 1 < len(segs) and "：" not in segs[i + 1] and ":" not in segs[i + 1]:
                val = segs[i + 1]
            if key and key not in result:
                result[key] = val
    return result


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(2)
    for ln in read_rows(sys.argv[1]):
        print(ln)
