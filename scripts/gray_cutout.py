#!/usr/bin/env python3
"""gray_cutout.py — 针对「纯灰底车图」的抠图

为什么不用 vision.cutout()：
  macOS Vision 的主体分割在白车贴白底时会失效 —— 车身和背景颜色几乎一致，
  分割模型找不到边界，结果是一圈白毛边、车窗糊成一片。

原理（三步）：
  1. 取图像四边像素，用中位数估计背景灰
  2. 从四边做 BFS 洪泛填充，只吸收「与背景色足够接近」的像素 → 背景区
  3. 处理车底的地面投影：阴影在车身轮廓**外面**，用连通性区分
     （车身上的暗部被亮部包住，从图像边到不了）

为什么不直接用阈值：
  灰底车图里，车窗玻璃的灰可能和背景接近，一刀切会把车窗挖空。
  BFS 是从**边上**扩散的，车窗在车身内部、四周被车身包住，
  洪泛填充到不了 —— 这就是连通域比阈值可靠的地方。

⚠️ 三个踩过的坑（2026-12-25，别重犯）：
  坑1 白车贴白底 → 车身和背景无法区分，抠出一圈白毛边。
      对策：提示词改成「中性灰底」，让白车身有对比。
  坑2 加「比背景暗也算背景」→ 轮胎侧壁（lum 52）被吃掉，车轮出现黑洞。
      对策：颜色判断只用于第 1 步，阴影单独处理。
  坑3 阴影的亮度实际**低于**背景（贴车处 lum~99，背景 139），
      早期采样坐标写反了，一度以为阴影比背景亮。
      对策：阴影判定用「背景亮度 - shadow_tol」作下界。
"""
from __future__ import annotations

import sys
from collections import deque

import numpy as np
from PIL import Image, ImageFilter


def _bg_color(rgb: np.ndarray, band: int = 12) -> np.ndarray:
    """从图像四边取一圈像素，用中位数估计背景色。

    用中位数不用均值：车身边缘可能压在边上，均值会被车身拉偏。
    """
    h, w, _ = rgb.shape
    edges = np.concatenate([
        rgb[:band, :, :].reshape(-1, 3),
        rgb[-band:, :, :].reshape(-1, 3),
        rgb[:, :band, :].reshape(-1, 3),
        rgb[:, -band:, :].reshape(-1, 3),
    ])
    return np.median(edges, axis=0)


def _flood(candidate: np.ndarray, seeds: list[tuple[int, int]]) -> np.ndarray:
    """从给定种子点做四连通洪泛填充，返回布尔掩码。"""
    h, w = candidate.shape
    reach = np.zeros((h, w), dtype=bool)
    q = deque()
    for y, x in seeds:
        if 0 <= y < h and 0 <= x < w and candidate[y, x] and not reach[y, x]:
            reach[y, x] = True
            q.append((y, x))
    while q:
        y, x = q.popleft()
        for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            ny, nx = y + dy, x + dx
            if 0 <= ny < h and 0 <= nx < w and not reach[ny, nx]:
                if candidate[ny, nx]:
                    reach[ny, nx] = True
                    q.append((ny, nx))
    return reach


def _border_seeds(h: int, w: int) -> list[tuple[int, int]]:
    """图像四条边上的所有像素，作为洪泛起点。"""
    seeds = [(0, x) for x in range(w)] + [(h - 1, x) for x in range(w)]
    seeds += [(y, 0) for y in range(h)] + [(y, w - 1) for y in range(h)]
    return seeds


def _area_filter(candidate: np.ndarray, greenness: np.ndarray,
                 min_mean: float = 60.0) -> np.ndarray:
    """按连通块的**平均绿度**过滤绿幕区。

    ⚠️ 为什么用平均绿度而不是面积（2026-12-25 实测）：
       一开始用面积（保留 ≥ 最大块 1% 的块），失败 ——
       货厢后面的透绿块面积只有 14,480，远小于阈值 27,308，
       被当成「车身绿标」保留下来，抠完还能看到一块绿。

       改用平均绿度后彻底分开（实测各块数据）：
         块 6   面积 14480  greenness 144  → 背景透绿，删
         块 11  面积 36215  greenness  87  → 背景透绿，删
         块 13  面积 10872  greenness  84  → 背景透绿，删
         块 57  面积  1690  greenness  28  → CNG 标识，留
         块 8/16 面积 ~1200 greenness 17~21 → 车身边缘，留

       背景绿幕的平均 greenness 都在 84 以上（纯背景 167），
       车身真实绿色（浅绿 CNG 标）只有 28 上下，min_mean=60 能干净切开。
       面积和绿度在这里是正交的两件事，绿度才是本质判据。

    greenness：与 candidate 同形状的「G - max(R,B)」数组。
    min_mean：块平均 greenness 的下限，达到即视为绿幕，整块删除。
    """
    if not candidate.any():
        return candidate.copy()

    try:
        import cv2
        n, labels, stats, _ = cv2.connectedComponentsWithStats(
            candidate.astype(np.uint8), connectivity=4)
        if n <= 1:
            return candidate.copy()
        drop = []
        for i in range(1, n):
            m = labels == i
            if float(greenness[m].mean()) >= min_mean:
                drop.append(i)
        if not drop:
            return np.zeros_like(candidate)
        return np.isin(labels, drop)
    except ImportError:
        pass

    # ── 无 cv2 的兜底：BFS 逐块统计面积与绿度均值 ──
    h, w = candidate.shape
    labels = np.zeros((h, w), dtype=np.int32)
    means: list[float] = [0.0]
    cur = 0
    for y0 in range(h):
        for x0 in range(w):
            if candidate[y0, x0] and labels[y0, x0] == 0:
                cur += 1
                q = deque([(y0, x0)])
                labels[y0, x0] = cur
                total, n = 0.0, 0
                while q:
                    y, x = q.popleft()
                    total += greenness[y, x]
                    n += 1
                    for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                        ny, nx = y + dy, x + dx
                        if 0 <= ny < h and 0 <= nx < w:
                            if candidate[ny, nx] and labels[ny, nx] == 0:
                                labels[ny, nx] = cur
                                q.append((ny, nx))
                means.append(total / max(n, 1))
    drop = [i for i, m in enumerate(means) if i > 0 and m >= min_mean]
    if not drop:
        return np.zeros_like(candidate)
    return np.isin(labels, drop)


def _kill_ground_shadow(rgb: np.ndarray, shadow_zone: np.ndarray,
                        greenness: np.ndarray) -> np.ndarray:
    """清掉绿幕出图时模型偷偷画的地面阴影。

    ⚠️ 为什么绿幕也需要这步（2026-12-25 实测）：
       提示词已经硬写「车底不得有任何投影」，模型还是在车轮下面画了一片灰。
       那片灰是**中性灰**（RGB 122,123,107，绿度均值仅 2.0），
       不是绿幕色，所以色相判断完全抓不到它 —— 抠完车底拖着一层灰影，
       贴到深色背景上非常明显。

       判据（三个条件同时成立）：
         1. 位置在画面下部（车身最低点往下 25% 区域）
         2. 颜色是中性灰（绿度 < 15，且 R、G、B 三通道接近）
         3. 亮度介于纯黑轮胎与亮车身之间（60~170）
       排除项：
         · 轮胎本身很暗（lum < 60），不会被误删
         · 白色车漆很亮（lum > 200），不会被误删
         · 车身上的贴纸、金属件都带色相或高光，不在灰区

    rgb：原始像素（float32, H×W×3）
    shadow_zone：当前已判定为背景的掩码（会被就地扩展）
    greenness：G - max(R,B)
    """
    h, w = shadow_zone.shape
    lum = rgb.mean(axis=2)

    # ⚠️ 怎么定位「轮胎底部」（2026-12-25 调试了两版才对）：
    #
    #   试错1：用「车身最低点」→ 错。阴影本身已被算进车身，
    #          body_bottom 就是阴影底部，往上找没意义。
    #   试错2：用「最暗像素的最低点」→ 错。阴影里也有 lum<60 的深色块，
    #          实测算出来 1686，正好是阴影底，完全没起到分界作用。
    #   正解：看**逐行宽度**。轮胎是宽的，阴影是窄的一条，
    #         两者交界处宽度会断崖式下跌。
    #         实测：y=1590 时宽 678，y=1600 时宽 453（跌 33%），
    #         之后一路窄到 87，到 1690 直接归零 —— 那就是阴影。
    #         取「宽度比上方再缩水 30% 以上」的第一行作为轮胎底部。
    #         必须**从上往下**扫：从下往上会先撞到阴影末端（本来就很窄）。
    body = ~shadow_zone
    if not body.any():
        return shadow_zone
    row_w = body.sum(axis=1).astype(np.float64)
    bys, _ = np.where(body)
    body_bottom = int(bys.max())
    tire_bottom = body_bottom
    for y in range(max(0, body_bottom - int(h * 0.35)), body_bottom):
        if row_w[y] == 0:
            continue
        ref = row_w[max(0, y - 15):y].max() if y > 15 else row_w[y]
        if ref > 0 and row_w[y] < ref * 0.70:
            tire_bottom = y
            break

    # 从轮胎底部略上方开始扫，留一点重叠以免切掉轮胎下沿
    y0 = max(0, tire_bottom - int(h * 0.015))
    band = np.zeros((h, w), dtype=bool)
    band[y0:, :] = True

    # 饱和度门槛 20 → 35 → 55（2026-12-25 三次实测调整）：
    # 模型画的地面阴影不是纯灰，它沾了绿幕的一点色偏：
    #   饱和度 20 时漏掉主阴影（实测 RGB(151,156,132)、均值 24.8）；
    #   35 时仍残留 3120 像素，其中 1029 个落在 [35,50) 区间；
    #   55 能覆盖 99%+ 的残留。
    # 上限是安全的：车身有色部件饱和度都在 60 以上
    # （红白反光条、蓝标、浅绿 CNG 标），55 不会碰到它们。
    neutral = (rgb.max(axis=2) - rgb.min(axis=2)) < 55
    mid_lum = (lum > 60) & (lum < 170)                    # 不黑不亮
    not_green = greenness < 20

    cand = band & neutral & mid_lum & not_green

    # 直接删，不做连通性限制。
    # ⚠️ 试过「只删与背景连通的灰」，seeds 恒为 0、完全无效 ——
    #    因为这片阴影本身已经被算进车身，它上方和左右都是车身，
    #    背景区根本不与它相邻，没有可用的种子。
    #    这里能放心直删的原因：三个条件已经把范围压得很窄，
    #    而轮胎（lum<60）、白漆（lum>200）、任何有色部件都被排除在外。
    return shadow_zone | cand


def _keep_main_body(shadow_zone: np.ndarray,
                    min_ratio: float = 0.005) -> np.ndarray:
    """只保留车身的最大连通块，其余小块一律判为背景。

    ⚠️ 为什么需要这一步（2026-12-25 踩的坑）：
    色相/绿度判据有一个根本盲区 —— **越暗的像素绿度越小**。
    绿度 = G - max(R,B)，像素趋近纯黑（如 RGB(1,6,0)）时三项都接近 0，
    绿度也接近 0。而模型在车底画的投影正好是「极暗的绿」，
    亮度掉到 10 上下，绿度只剩 5~20，任何绿度阈值都抓不到它。

    实测数据（当前这张图）：
      车身主体块      1,170,970 px  占 100%
      其余 65 块合计       2,286 px  占 0.14%
      其中车底黑色锯齿     1,652 px（位置 833,1606）
    差 500 倍以上，用「保留最大块」能一次性清干净，
    且车身本体是一整块（前脸、驾驶室、货厢、轮胎全部连通），不会误伤。

    min_ratio 默认 0.005（最大块的 0.5%）：低于这个比例的块直接丢。
    目前所有残留块都 < 0.15%，阈值留了一倍余量。
    """
    try:
        import cv2
    except ImportError:
        return shadow_zone          # 无 cv2 时跳过，不影响主流程

    body = (~shadow_zone).astype(np.uint8)
    n, labels, stats, _ = cv2.connectedComponentsWithStats(body, connectivity=8)
    if n <= 1:
        return shadow_zone
    # 最大块
    areas = stats[1:, cv2.CC_STAT_AREA]
    main = int(np.argmax(areas)) + 1
    total = float(stats[main, cv2.CC_STAT_AREA])
    keep = np.zeros_like(body, dtype=bool)
    for i in range(1, n):
        if float(stats[i, cv2.CC_STAT_AREA]) >= total * min_ratio:
            keep |= labels == i
    if not keep.any():
        return shadow_zone
    return ~keep


def cutout(src: str, dst: str, tol: float = 26.0,
           shadow_tol: float = 55.0, feather: bool = True,
           dispill_px: int = 3, mode: str = "auto") -> dict:
    """把纯色底车图抠成透明 PNG。支持绿幕与灰底两种模式。

    mode：
      "green" → 绿幕。按**色相**判断（G 明显高于 R、B），与亮度解耦，
                白车/黑车/银车都能稳定抠。首选，比灰底可靠得多。
      "gray"  → 灰底。按 RGB 距离 + 亮度阴影处理，是绿幕方案之前的做法。
      "auto"  → 看背景色的 G-R、G-B 差值，自动选（默认）。

    tol：与背景色的容差。绿幕模式下是 G-R、G-B 的最小差值阈值（默认 26 够用）；
         灰底模式下是 RGB 欧氏距离（建议 20~35）。
    shadow_tol：车底阴影的亮度下界 = 背景亮度 - shadow_tol。
         设 0 关闭阴影处理（图本身没阴影时才用）。
         绿幕模式下意义不大（绿底阴影仍是绿的，色相判断已能覆盖）。
    dispill_px：边缘去污向外扩散的圈数。
         羽化时模糊核会采样到边界外侧，那里原本是背景色，
         不处理就会在车身边缘留一圈背景色边（灰底实测亮度差 42，很显眼）。
         这里先把车身色向外膨胀几圈，再羽化，模糊采到的就都是车身色。
         设 0 关闭（图本身边缘很干净、不需要羽化时才用）。
    """
    im = Image.open(src).convert("RGB")
    rgb = np.array(im, dtype=np.float32)
    h, w, _ = rgb.shape

    bg = _bg_color(rgb)
    bg_lum = float(bg.mean())
    lum = rgb.mean(axis=2)
    r_ch, g_ch, b_ch = rgb[:, :, 0], rgb[:, :, 1], rgb[:, :, 2]

    # 自动判模式：绿幕的 G 通道显著高于 R、B
    if mode == "auto":
        g_excess = min(float(bg[1] - bg[0]), float(bg[1] - bg[2]))
        mode = "green" if g_excess > 15 else "gray"

    if mode == "green":
        # ── 绿幕：色相候选 + 面积过滤 ──
        # ⚠️ 三个方案都试过（2026-12-25 实测），最后用方案3：
        #
        #   方案1「只从图像边洪泛」：车窗里的绿去不掉。
        #       前挡风玻璃半透明，背景绿透过玻璃显现在车窗内
        #       （实测 greenness 166，与纯背景 167 一致）。
        #       这块绿被车身包围，从边洪泛到不了。
        #
        #   方案2「全局阈值，不加过滤」：车窗绿能去掉，但会误伤车身。
        #       车身上的绿色标识（CNG 绿标）与背景绿幕色相相同，
        #       一刀切会把它们一起抠掉。
        #
        #   方案3（现在用的）：全局阈值出候选 → 按连通块**面积**过滤。
        #       实测连通块共 119 个，大小分布极两极化：
        #         背景主块 2,730,845 像素（一块占 97%）
        #         最大的残留块 36,215 像素
        #         车身绿标等小块 8,411 像素（115 块合计）
        #       相差 75 倍，所以阈值取「主块面积的 1%」就能干净切开：
        #       大于阈值的（背景 + 大片透绿）删掉，小的（车身标识）保留。
        #       为什么用面积不用「是否连到图像边」：
        #       货厢侧板后面的透绿区与边缘在像素上不连通（被车身框住），
        #       但它面积大（36215），用面积能识别出来，用连通性不能。
        greenness = g_ch - np.maximum(r_ch, b_ch)
        candidate = greenness > tol
        shadow_zone = _area_filter(candidate, greenness, min_mean=60.0)
        # 绿幕色相抓不到模型偷画的中性灰地面阴影，单独清一次
        shadow_zone = _kill_ground_shadow(rgb, shadow_zone, greenness)
        # 最后收一道：只留最大连通块（见函数注释，这步解决黑色锯齿）
        shadow_zone = _keep_main_body(shadow_zone)
    else:
        # ── 第 1 步：颜色判断 + 从四边洪泛 ──
        dist = np.sqrt(((rgb - bg) ** 2).sum(axis=2))
        bg_zone = _flood(dist <= tol, _border_seeds(h, w))

        # ── 第 2 步：车底阴影 ──
        # 阴影的特征：比背景暗、颜色是同色系灰、且**在车身轮廓外面**。
        # 关键洞察：轮胎/格栅的暗部被车身亮部包住，从图像边洪泛到不了；
        #           地面投影则与背景区直接相连，洪泛能走到。
        # 所以把「亮度在 [bg_lum - shadow_tol, bg_lum] 且接近灰」的像素
        # 也作为候选，再从**背景区**出发洪泛一次 —— 只吃掉与背景连通的部分。
        shadow_zone = bg_zone.copy()
        grayish = (rgb.max(axis=2) - rgb.min(axis=2)) < 24   # 饱和度低
        if shadow_tol > 0:
            lo = max(0.0, bg_lum - shadow_tol)
            darker = (lum >= lo) & (lum <= bg_lum + 3)
        else:
            darker = np.zeros_like(bg_zone)   # 关闭阴影处理

        # 候选 = 原本的背景区 ∪ 灰色暗部
        candidate = (dist <= tol) | (grayish & darker)

        # ⚠️ 种子只取背景区的**内侧边界像素**（背景区里、紧邻非背景区的那一圈），
        #    不是全部背景像素 —— 全部背景有几十万个点，重复入队会慢一个数量级。
        #    用 numpy 位移做边界检测，比逐点循环快得多。
        b = bg_zone
        nb = ~b
        edge = np.zeros_like(b)
        edge[1:, :] |= b[1:, :] & nb[:-1, :]
        edge[:-1, :] |= b[:-1, :] & nb[1:, :]
        edge[:, 1:] |= b[:, 1:] & nb[:, :-1]
        edge[:, :-1] |= b[:, :-1] & nb[:, 1:]

        # 边界上确实落在候选区里的点，才是有效种子
        seed_mask = edge & candidate
        seeds = [(int(y), int(x)) for y, x in zip(*np.where(seed_mask))]

        shadow_zone = b | _flood(candidate, seeds)

    alpha = np.where(shadow_zone, 0, 255).astype(np.uint8)

    # ── 边缘去污（despill）──
    # ⚠️ 不做这步，羽化会把灰色背景混进边缘，白车身周围出现一圈灰边
    #    （实测边缘带亮度 115，车身内部 157，差了 42，肉眼很明显）。
    # 做法：把车身颜色向外「膨胀」几圈覆盖住边缘像素，
    #      再做羽化 —— 这样模糊采样到的都是车身色，不再是背景灰。
    rgb_arr = np.array(im, dtype=np.float32).copy()
    body = ~shadow_zone
    if body.any():
        from collections import deque as _dq
        # 距离变换的简化版：从车身边界向外 BFS 扩散，最多 dispill_px 圈
        filled = body.copy()
        cur = body.copy()
        for _ in range(int(dispill_px)):
            nb = np.zeros_like(filled)
            nb[1:, :] |= cur[:-1, :]
            nb[:-1, :] |= cur[1:, :]
            nb[:, 1:] |= cur[:, :-1]
            nb[:, :-1] |= cur[:, 1:]
            grow = nb & ~filled
            if not grow.any():
                break
            # 新长出来的像素取「周围已填充像素」的均值
            for c in range(3):
                ch = rgb_arr[:, :, c]
                acc = np.zeros_like(ch)
                cnt = np.zeros_like(ch)
                for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                    src = np.roll(np.roll(ch, dy, axis=0), dx, axis=1)
                    m = np.roll(np.roll(filled, dy, axis=0), dx, axis=1)
                    acc += np.where(m, src, 0.0)
                    cnt += m
                avg = np.where(cnt > 0, acc / np.maximum(cnt, 1), ch)
                rgb_arr[:, :, c] = np.where(grow, avg, ch)
            filled |= grow
            cur = grow

    # ── 绿幕专用：去绿（despill）──
    # 绿幕拍摄/合成时，车身边缘会沾到背景绿光（color spill），
    # 表现为边缘一圈发绿。不做这步，抠完的白车贴到深色背景上
    # 会看到明显的绿边（实测边缘带 greenness 均值 21.7，肉眼可见）。
    # 做法：对车身体像素，把 G 通道压到不超过 max(R,B) 太多 —— 即
    #      只允许 G 略微高于 R、B，超出的部分按比例压回去，保留明度。
    if mode == "green":
        body_mask = ~shadow_zone
        gr = rgb_arr[:, :, 1] - np.maximum(rgb_arr[:, :, 0], rgb_arr[:, :, 2])
        spill = (gr > 0) & body_mask
        if spill.any():
            cap = np.maximum(rgb_arr[:, :, 0], rgb_arr[:, :, 2])
            # 压回去的量按 spill 强度成比例，避免把车身正常色也一起改
            new_g = np.where(spill, cap + gr * 0.15, rgb_arr[:, :, 1])
            rgb_arr[:, :, 1] = new_g

    out = Image.fromarray(
        np.dstack([rgb_arr.astype(np.uint8), alpha]), "RGBA")

    if feather:
        # 0.6px 轻微模糊，只作用在边界上，消除硬锯齿。
        # 此时边缘外侧已经是车身色，模糊不会带出灰边。
        out.putalpha(out.getchannel("A").filter(ImageFilter.GaussianBlur(0.6)))

    out.save(dst)

    return {
        "bg": tuple(int(v) for v in bg),
        "transparent_ratio": float(shadow_zone.sum()) / (h * w),
        "size": (w, h),
        "path": dst,
    }


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("用法：python3 gray_cutout.py <src> <dst> [tol] [shadow_tol] [mode]")
        print("  mode: green / gray / auto（默认 auto，按背景色自动判）")
        raise SystemExit(2)
    tol = float(sys.argv[3]) if len(sys.argv) > 3 else 26.0
    shadow = float(sys.argv[4]) if len(sys.argv) > 4 else 55.0
    mode = sys.argv[5] if len(sys.argv) > 5 else "auto"
    r = cutout(sys.argv[1], sys.argv[2], tol, shadow, mode=mode)
    print(f"模式 {mode}　背景色 {r['bg']}　透明占比 {r['transparent_ratio']:.1%}　"
          f"{r['size'][0]}×{r['size'][1]} → {r['path']}")
