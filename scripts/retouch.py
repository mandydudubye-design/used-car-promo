#!/usr/bin/env python3
"""retouch.py — 车图基础处理：把手机随手拍的车图，修成能当参考图的素材

════════════════════════════════════════════════════════════
为什么需要这个文件
════════════════════════════════════════════════════════════
2026-12-25 用户反馈原话：

    「车图你好歹做个基础处理，现在角度也不友好」

「角度」那半已经由 viewpoint.py 解决了（判视角、挑主图、算构图分）。
但只挑不修，等于把最难用的那张原封不动丢给即梦：

  · 手机拍的图偏暗、发灰、白平衡偏冷 —— 即梦会把这种「脏」学进底图，
    出图也是一层灰，这就是用户说「丑」的隐性原因之一。
  · 车在画面角落、上方大片空墙 —— 即梦按参考图构图，
    主标题区就会落到墙上，字压不到车身上。
  · 图很糊 —— 即梦不会帮你补细节，它只按参考图的气质画。

所以这个模块在**上传之前**做一轮本地处理，把「素材」修成「素材」。

════════════════════════════════════════════════════════════
铁律：只调不改
════════════════════════════════════════════════════════════
这个模块只做**像素级的色彩与几何调整**，绝不重绘、绝不修补、绝不生成：

  允许：亮度、对比度、白平衡、锐化、裁切、轻微降噪
  禁止：重绘车身、修钣金、补大灯、改车色、抹背景换背景

理由：一旦本地重绘，即梦会把它当「已经是成品」直接沿用，
      车就不再是那台车了。买家到店发现不是同一台车，是欺骗。

════════════════════════════════════════════════════════════
处理什么（按顺序）
════════════════════════════════════════════════════════════
  1. 自动白平衡 —— 手机在树荫/路灯下会偏蓝或偏黄，按灰世界假设校正
  2. 自动色阶   —— 图偏灰是因为直方图没用满，把 1%/99% 拉满
  3. 对比与饱和 —— 车身漆面要「亮」，轻微提对比 + 微饱和
  4. 锐化       —— UnsharpMask，只锐不噪（radius 小、amount 温和）
  5. 构图裁切   —— 按 compose_score 的结论补留白 / 居中
  6. 落盘       —— 统一 PNG，长边限 2048（即梦参考图不需要更大）

════════════════════════════════════════════════════════════
每一档都留开关
════════════════════════════════════════════════════════════
车商给的原图质量参差。有人给的是摄影棚出图，本来就完美，
再调就是破坏。所以：

  level="none"  原样返回（出图前完全不碰）
  level="light" 只做色阶与锐化，不动构图（默认）
  level="full"  色阶 + 锐化 + 构图裁切

命令行 --retouch 控制，向导里也会问一句。
"""

from __future__ import annotations

import os
import sys

import numpy as np
from PIL import Image, ImageEnhance, ImageFilter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# 处理档位
LEVELS = ("none", "light", "full")
DEFAULT_LEVEL = "light"

# 参考图长边上限：即梦的参考图权重按整图算，
# 传 4000px 的原图既慢又不会更准，2048 足够。
MAX_SIDE = 2048

# 裁切后的目标构图（与 viewpoint.compose_score 的阈值对应）
TARGET_TOP_GAP = 0.18   # 车顶上方留 18%，放主标题
TARGET_BOT_GAP = 0.12   # 车底下方留 12%，放标签


# ────────────────────────────────────────────────────────────
# 一、色彩：白平衡 / 色阶 / 对比 / 锐化
# ────────────────────────────────────────────────────────────

def _auto_white_balance(im: Image.Image) -> tuple[Image.Image, str]:
    """灰世界白平衡：假设整张图的平均色应该是中性灰。

    手机在树荫下拍会整体偏蓝（树叶反光）、在路灯下会整体偏黄，
    校正后漆面颜色才对 —— 客户看海报认车是靠颜色认的。
    """
    arr = np.asarray(im).astype(np.float32)
    means = arr.reshape(-1, 3).mean(axis=0)
    if means.min() < 1:
        return im, "过暗，跳过白平衡"

    # 以三通道均值的平均作为目标灰
    target = float(means.mean())
    gain = target / np.maximum(means, 1.0)

    # 偏色小于 3% 就不动 —— 轻微偏色是自然光感，校掉反而假
    if np.abs(gain - 1.0).max() < 0.03:
        return im, "白平衡正常"

    arr = np.clip(arr * gain.reshape(1, 1, 3), 0, 255)
    out = Image.fromarray(arr.astype(np.uint8))
    note = (f"白平衡校正 增益 "
            f"R×{gain[0]:.2f} G×{gain[1]:.2f} B×{gain[2]:.2f}")
    return out, note


def _auto_levels(im: Image.Image) -> tuple[Image.Image, str]:
    """自动色阶：把直方图 1%/99% 分位拉到 0/255。

    手机直出普遍「灰」，因为最暗不是纯黑、最亮不是纯白。
    这一档是**整条链路里对观感提升最大的一步**，几乎无风险。
    """
    arr = np.asarray(im).astype(np.float32)
    gray = arr.mean(axis=2)
    lo = float(np.percentile(gray, 1))
    hi = float(np.percentile(gray, 99))

    # 对比度本来就够的图不要硬拉，否则高光会溢出成死白
    if hi - lo < 30:
        return im, "对比度过低，跳过色阶（可能整图过曝/欠曝）"

    arr = (arr - lo) * (255.0 / (hi - lo))
    arr = np.clip(arr, 0, 255)
    out = Image.fromarray(arr.astype(np.uint8))
    return out, f"色阶 {lo:.0f}~{hi:.0f} → 0~255"


def _contrast_saturation(im: Image.Image) -> tuple[Image.Image, str]:
    """轻提对比 + 微饱和。车漆要「亮」，但不能过。

    对比 1.06、饱和 1.05 —— 这个量级肉眼几乎看不出是「处理过的」，
    只是觉得「这张图更精神」。再往上就开始假。
    """
    im = ImageEnhance.Contrast(im).enhance(1.06)
    im = ImageEnhance.Color(im).enhance(1.05)
    return im, "对比 +6% / 饱和 +5%"


def _sharpen(im: Image.Image) -> tuple[Image.Image, str]:
    """温和锐化。radius 小是为了锐「边缘」而不是锐「噪点」。

    radius=1.2 只作用在 1~2px 的高频，车身线条会变清晰，
    但天空/地面的颗粒不会被放大成噪点。
    """
    im = im.filter(ImageFilter.UnsharpMask(radius=1.2, percent=110, threshold=3))
    return im, "锐化 r1.2 / 110%"


def _limit_size(im: Image.Image) -> tuple[Image.Image, str]:
    """长边压到 MAX_SIDE 以内（用 LANCZOS，缩小最干净）。"""
    w, h = im.size
    m = max(w, h)
    if m <= MAX_SIDE:
        return im, ""
    k = MAX_SIDE / m
    out = im.resize((int(w * k), int(h * k)), Image.LANCZOS)
    return out, f"缩放 {w}×{h} → {out.size[0]}×{out.size[1]}"


# ────────────────────────────────────────────────────────────
# 二、构图：按 compose_score 的结论补留白
# ────────────────────────────────────────────────────────────

def _car_box(im: Image.Image) -> tuple[int, int, int, int] | None:
    """找车身框，用**局部对比**而不是全局背景色。

    ⚠️ 为什么不复用 viewpoint._car_bbox：
    它的做法是「四角取背景色，与背景色差 > 60 算主体」。
    这对干净背景（影棚白底）很准，但对**真实手机拍摄**很脆：
      · 上亮下暗的墙面 + 地面 → 整幅图都「与四角不同」，整幅被判成主体
      · 树荫光斑、地面反光 → 判成主体
    实测三张模拟图全部退化成「整幅都是主体」，于是构图重排直接被跳过。

    这里改成基于**局部方差**：车是硬边的、锐利的，背景（墙面/地面/天空）
    是低频渐变、模糊的。所以「与自身高斯模糊版的差异」大 = 有硬边 = 车。

    这是纯统计判断，不依赖任何模型，也不会把车切掉 ——
    只用来算留白，算不出来就返回 None，调用方保持原构图。
    """
    W, H = im.size
    small = im.resize((min(W, 640), max(1, int(min(W, 640) * H / W))),
                      Image.BILINEAR)
    arr = np.asarray(small).astype(np.float32)
    g = arr.mean(axis=2)
    sh, sw = g.shape

    # 局部高频：原图 - 模糊图，绝对值大的地方是硬边（车轮廓、格栅、车轮）
    blur = np.asarray(small.filter(ImageFilter.GaussianBlur(3))).astype(np.float32).mean(axis=2)
    hp = np.abs(g - blur)

    # 自适应阈值：取高频的 95 分位，且不低于 1.5（低于这个值说明整图没硬边，
    # 主体找不到，宁可返回 None 也别硬猜）。
    # 95 这个数实测出来：92 分位只有 0.67（车的边缘在画面里占比很小，
    # 分位取低了会落进噪点里），99 分位又会把车的细碎边缘一起漏掉。
    thr = max(1.5, float(np.percentile(hp, 95)))
    mask = hp > thr

    # 只保留「中部区域」的连通密度 —— 车一定在画面中段，不在四角
    col = mask.sum(axis=0)
    row = mask.sum(axis=1)
    col = np.convolve(col, np.ones(9) / 9, mode="same")
    row = np.convolve(row, np.ones(9) / 9, mode="same")

    cthr = max(1.0, col.max() * 0.12)
    rthr = max(1.0, row.max() * 0.12)
    xs = np.where(col > cthr)[0]
    ys = np.where(row > rthr)[0]
    if len(xs) == 0 or len(ys) == 0:
        return None

    kx, ky = W / sw, H / sh
    x0, x1 = int(xs[0] * kx), int(xs[-1] * kx)
    y0, y1 = int(ys[0] * ky), int(ys[-1] * ky)

    # 太小的框是误判（一片纹理），太大的是没分出来 —— 两种都不可信
    if (x1 - x0) < W * 0.25 or (y1 - y0) < H * 0.12:
        return None
    if (x1 - x0) > W * 0.97 and (y1 - y0) > H * 0.97:
        return None
    return x0, y0, x1, y1


def _reframe(im: Image.Image) -> tuple[Image.Image, str]:
    """按 compose_score 的具体问题**补留白**：只扩不裁，车永远不会被切。

    ⚠️ 这里踩过一次坑，写下来免得再犯：
    最初版本是「算出理想画框然后裁过去」。问题是 _car_bbox 在背景有渐变
    （上亮下暗的墙面）时会返回接近整幅的范围，于是理想画框比原图还大，
    裁出来只剩原图中间一块 —— **车被切掉了**。实测构图分从 87% 掉到 35%。
    客户看到车身被切一半，这张图就废了。

    所以现在改成「只扩不裁」：
      · 上方留白不够 → 顶部加边（车相对下移）
      · 下方留白不够 → 底部加边
      · 主体偏一侧   → 偏的那侧少补、另一侧多补，把车扶回中间
      · 什么都不缺   → 一个像素都不动

    加边用 numpy 的 edge 模式复制边界像素，不是凭空画背景 ——
    这样延展区只是原背景的自然延续，即梦不会把它当「另一个物体」。

    为什么补留白这件事必须做：主标题要落在车顶上方，里程标签要落在
    车底下方。原图车贴着上边，标题只能压到车身上，整张图就塌了。
    """
    W, H = im.size
    cb = _car_box(im)
    if not cb:
        return im, "找不到车身主体，保持原构图"

    x0, y0, x1, y1 = cb

    # 目标留白：上 18%（放主标题）、下 12%（放标签）、左右各 12%
    need_top = max(0, int(H * TARGET_TOP_GAP) - y0)
    need_bot = max(0, int(H * TARGET_BOT_GAP) - (H - y1))
    need_l = max(0, int(W * 0.12) - x0)
    need_r = max(0, int(W * 0.12) - (W - x1))

    if not (need_top or need_bot or need_l or need_r):
        return im, "构图已合适，不裁"

    # 单边最多补原尺寸的 45% —— 补太多就是一堆空墙，反而更难看
    cap_v, cap_h = int(H * 0.45), int(W * 0.45)
    need_top, need_bot = min(need_top, cap_v), min(need_bot, cap_v)
    need_l, need_r = min(need_l, cap_h), min(need_r, cap_h)

    a = np.pad(np.asarray(im), ((need_top, need_bot), (need_l, need_r), (0, 0)),
               mode="edge")
    out = Image.fromarray(a)

    parts = []
    for k, v in (("上", need_top), ("下", need_bot),
                 ("左", need_l), ("右", need_r)):
        if v:
            parts.append(f"{k}+{v}px")
    note = (f"补留白 {' '.join(parts)}：{W}×{H} → "
            f"{out.size[0]}×{out.size[1]}")
    return out, note


def _compose(im: Image.Image) -> float:
    """用内存里的 image 算构图分。

    口径必须与 viewpoint.compose_score 一致，否则「比原来更好」的判断就没意义。
    但主体定位用 _car_box（局部方差）而不是 viewpoint._car_bbox（全局背景色）：
    后者在真实手机拍的图上会把整幅判成主体，分数就没有区分度。
    """
    W, H = im.size
    cb = _car_box(im)
    if not cb:
        return 0.0
    x0, y0, x1, y1 = cb
    x0, x1 = x0 / W, x1 / W
    y0, y1 = y0 / H, y1 / H
    pts = 0.0

    cx = (x0 + x1) / 2
    off = abs(cx - 0.5)
    if off <= 0.06:
        pts += 0.35
    elif off <= 0.15:
        pts += 0.22

    top_gap = y0
    if top_gap >= 0.16:
        pts += 0.30
    elif top_gap >= 0.08:
        pts += 0.18

    bot_gap = 1 - y1
    if bot_gap >= 0.10:
        pts += 0.20
    elif bot_gap >= 0.04:
        pts += 0.12

    edge = 0.01
    if x0 >= edge and x1 <= 1 - edge and y1 <= 1 - edge:
        pts += 0.15
    return round(min(1.0, pts), 2)


# ────────────────────────────────────────────────────────────
# 四、对外入口
# ────────────────────────────────────────────────────────────

def process(path: str, out_dir: str, level: str = DEFAULT_LEVEL,
            reframe: bool | None = None) -> tuple[str, list[str]]:
    """处理一张车图，返回 (新路径, 处理记录)。

    level:
      none  原样返回（不读不写，直接返回原路径）
      light 色阶 + 对比 + 锐化 + 限尺寸，**不动构图**
      full  在 light 之上再加构图重排

    reframe: 显式覆盖「要不要重排构图」（None = 跟 level 走）

    失败一律回退到原图 —— 修图不能成为出图的阻塞点。
    """
    if level not in LEVELS:
        level = DEFAULT_LEVEL
    if level == "none":
        return path, ["原图直传（未处理）"]

    try:
        im = Image.open(path).convert("RGB")
    except Exception as e:
        return path, [f"打开失败（{e}），原图直传"]

    steps: list[str] = []
    orig_size = im.size

    im, note = _limit_size(im)
    if note:
        steps.append(note)

    im, note = _auto_white_balance(im)
    steps.append(note)

    im, note = _auto_levels(im)
    steps.append(note)

    im, note = _contrast_saturation(im)
    steps.append(note)

    im, note = _sharpen(im)
    steps.append(note)

    do_reframe = (level == "full") if reframe is None else reframe
    if do_reframe:
        im2, note = _reframe(im)
        # 硬保险：重排构图后必须比原来更好，否则退回。
        # 几何识别总有误判（背景渐变、阴影、反光都会骗过 _car_bbox），
        # 而「车被切掉」比「车偏一边」严重得多 —— 前者是废图。
        if im2 is not im:
            before = _compose(im)
            after = _compose(im2)
            if after + 0.02 < before:
                steps.append(f"重排后构图分反而下降（{before:.0%}→{after:.0%}），已回退")
                im2 = im
            else:
                steps.append(f"{note}（构图分 {before:.0%}→{after:.0%}）")
        else:
            steps.append(note)
        im = im2

    base = os.path.splitext(os.path.basename(path))[0]
    dst = os.path.join(out_dir, f"{base}_retouch.png")
    try:
        os.makedirs(out_dir, exist_ok=True)
        im.save(dst, "PNG")
    except Exception as e:
        return path, steps + [f"保存失败（{e}），原图直传"]

    if im.size != orig_size:
        steps.append(f"尺寸 {orig_size[0]}×{orig_size[1]} → {im.size[0]}×{im.size[1]}")
    return dst, steps


def process_all(paths: list[str], out_dir: str, level: str = DEFAULT_LEVEL,
                reframe: bool | None = None) -> tuple[list[str], list[tuple[str, list[str]]]]:
    """批量处理，返回 (新路径列表, [(原文件名, 处理记录)])。

    顺序与入参严格一致 —— 调用方（main.py）依赖这个顺序来对齐
    「参考图第 N 张」与提示词里的「第 N 张是 XXX」。
    """
    outs: list[str] = []
    report: list[tuple[str, list[str]]] = []
    for p in paths:
        o, steps = process(p, out_dir, level, reframe)
        outs.append(o)
        report.append((os.path.basename(p), steps))
    return outs, report


def describe(level: str) -> str:
    """给向导/日志用的一句话说明。"""
    return {
        "none": "不处理，原图直传",
        "light": "色彩基础处理（白平衡 / 色阶 / 对比 / 锐化），构图不动",
        "full": "色彩基础处理 + 重排构图（主体居中、上下留出标题与标签区）",
    }.get(level, "")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("usage: retouch.py <img1> [img2 ...] [--level light|full|none] "
              "[--out DIR]", file=sys.stderr)
        sys.exit(2)

    lv = DEFAULT_LEVEL
    out = os.path.join(os.getcwd(), "retouched")
    args = sys.argv[1:]
    if "--level" in args:
        i = args.index("--level")
        lv = args[i + 1]
        del args[i:i + 2]
    if "--out" in args:
        i = args.index("--out")
        out = args[i + 1]
        del args[i:i + 2]

    outs, rep = process_all(args, out, lv)
    print(f"档位：{lv} — {describe(lv)}")
    for name, steps in rep:
        print(f"\n{name}")
        for s in steps:
            print(f"  · {s}")
    print(f"\n输出目录：{out}")
