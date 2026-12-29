#!/usr/bin/env python3
"""viewpoint.py — 看车图，判断视角，给出最合适的展示方案

════════════════════════════════════════════════════════════
为什么需要这个文件
════════════════════════════════════════════════════════════
2026-12-25 用户反馈：车图角度不友好。

拆开看是两件事：
  1. 用户拍的车图是什么角度，我们就得用什么角度 —— 不能硬要一个
     原图没拍到的视角，模型只能凭空编，车就变样了（详见 styles._car_lock 的教训）。
  2. 但「拍到的角度」未必是「最适合展示的角度」。同一台车有 4 张：
     右前、正侧、正后、左前 —— 要挑出最能同时展示
     「前脸格栅 + 车身长度 + 货厢形式」的那一张当主图。

所以这个模块干两件事：
  A. 给每张车图打角度标签（front_left / front_right / side / rear / front / unknown）
  B. 据此排序出主图顺序，并生成对应的提示词视角指令

════════════════════════════════════════════════════════════
怎么判断角度（不依赖 AI，纯几何）
════════════════════════════════════════════════════════════
商用货车外观有固定的几何特征，可以算出来：

  1. 车牌位置 —— 车牌永远在车头。车牌中心在画面左半还是右半，
     决定「车头朝左」还是「车头朝右」。
  2. 车牌宽高比 —— 正对车头时车牌接近 3:1（正对，宽），
     侧过来时透视压缩，比例变小。所以车牌宽高比能反映「正对程度」。
  3. 车身外接框的宽高比 —— 正侧拍车身长，框很扁（宽高比 > 2.2）；
     正对车头拍框接近方形（宽高比 ~1.0~1.5）；
     45° 四分之三视角在 1.6~2.2 之间。
  4. 车头占比 —— 车牌距画面边缘的水平距离，越近说明车头越靠边，
     也就是车头朝这一侧。

四个特征加权打分，得到「车头朝向 + 视角类型」。

纯几何有误判风险（照片背景有蓝色杂物、车牌反光、车型特殊），
所以所有结论都带 confidence，低于阈值的降级为 unknown，
调用方拿到 unknown 时走「用户指定」或「按 45° 兜底」。

════════════════════════════════════════════════════════════
视角 → 展示价值排序
════════════════════════════════════════════════════════════
商用货车买家最关心三件事：车头（车型识别/新旧）、车身长度（能拉多少）、
货厢形式（平板/栏板/厢式）。一个视角能同时给到的信息越多，价值越高：

  front_left / front_right  四分之三 — 前脸 + 侧面 + 货厢
      ★★★★★  能同时看到「什么车」和「多长」，唯一能兼顾的视角
  side                      正侧 — 只有长度，看不到前脸
      ★★★☆☆  强调装载能力时可用，通常作第二张
  front                     正前 — 只有前脸，看不到长度
      ★★☆☆☆  适合强调「外观新」，但信息不全
  rear                      正后 — 货厢尾门，几乎不展示车头
      ★☆☆☆☆  价值最低，除非是厢式货车要展示尾门

注：这套排序是「生成提示词」用的权重，不影响原图质量判断。
"""

from __future__ import annotations

import os
import sys

import numpy as np
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


# ────────────────────────────────────────────────────────────
# 一、视角标签与展示价值
# ────────────────────────────────────────────────────────────

# 4 个主力视角 + 2 个退化情况
VIEW_LABELS = {
    "front_left":  "左前四分之三",
    "front_right": "右前四分之三",
    "side":        "正侧",
    "front":       "正前",
    "rear":        "正后",
    "unknown":     "未识别",
}

# 展示价值：越高越适合当主图（五星制）
VIEW_VALUE = {
    "front_left":  5,
    "front_right": 5,
    "side":        3,
    "front":       2,
    "rear":        1,
    "unknown":     0,
}

# 每个视角对应的提示词视角指令（写进即梦提示词的车位描述）
VIEW_PROMPT = {
    "front_left": (
        "车头朝左前方的四分之三视角（左前 45°），"
        "能同时看到前脸格栅、大灯与车身侧面长度，货厢完整入画"
    ),
    "front_right": (
        "车头朝右前方的四分之三视角（右前 45°），"
        "能同时看到前脸格栅、大灯与车身侧面长度，货厢完整入画"
    ),
    "side": (
        "正侧面视角，车身水平居中，"
        "重点展示货厢长度与栏板结构，车头朝左"
    ),
    "front": (
        "正前方视角，车头居中正对镜头，"
        "重点展示前脸格栅与大灯造型"
    ),
    "rear": (
        "正后方视角，货厢尾门居中，"
        "重点展示货厢内部与尾门结构"
    ),
    "unknown": (
        "通用展示视角：车头朝左前方的四分之三视角，"
        "能同时看到前脸与车身侧面，整车完整入画"
    ),
}


# ────────────────────────────────────────────────────────────
# 二、几何特征提取
# ────────────────────────────────────────────────────────────

def _car_bbox(arr: np.ndarray) -> tuple[int, int, int, int] | None:
    """粗估车身外接框（不含背景）。

    ⚠️ 2026-12-25 修正：旧做法「四角取背景色 + 色差 > 60 算主体」
    在真实车图上完全失效 —— 实测三张车图全部被判成「整幅图都是主体」，
    于是构图分永远是 35%，三张图的构图问题全报「车顶离顶部 0%」，
    挑主图等于瞎挑。

    根因：手机拍的图背景是**渐变**（上亮下暗的墙面、天空、地面），
    四个角的颜色本来就不同，用它们的中位数当「背景色」根本对不上，
    整幅图都会与它色差 > 60。

    现在改用**局部高频**：车是硬边（轮廓、格栅、车轮），背景是低频渐变。
    「原图 − 自身高斯模糊」的绝对值大，说明这里是硬边，也就是车。

    这套逻辑在 retouch.py 里已经验证过（框误差 ≤0.10），这里对齐它。
    """
    h, w = arr.shape[:2]
    if h < 16 or w < 16:
        return None

    lum = arr.astype(np.float32).mean(axis=2)

    # 3x3 近似高斯模糊
    k = np.array([[1, 2, 1], [2, 4, 2], [1, 2, 1]], dtype=np.float32) / 16.0
    pad = np.pad(lum, 1, mode="edge")
    blur = np.zeros_like(lum)
    for i in range(3):
        for j in range(3):
            blur += k[i, j] * pad[i:i + h, j:j + w]

    hf = np.abs(lum - blur)

    # 95 分位当阈值：车的边缘在画面里占比不大，
    # 分位取低了会落进噪点（实测 92 分位只有 0.67），取高了漏掉细碎边缘。
    thr = float(np.percentile(hf, 95))
    if thr < 1.5:
        return None              # 整图没有硬边，别硬猜

    mask = hf > thr

    # 行/列投影找主体范围（去掉零星噪点）
    col = mask.sum(axis=0)
    row = mask.sum(axis=1)
    if col.sum() == 0 or row.sum() == 0:
        return None

    xs = np.where(col > max(2, h * 0.03))[0]
    ys = np.where(row > max(2, w * 0.03))[0]
    if len(xs) == 0 or len(ys) == 0:
        return None

    x0, x1 = int(xs[0]), int(xs[-1])
    y0, y1 = int(ys[0]), int(ys[-1])

    # 可信框范围检查：太小的框是纹理误判
    if (x1 - x0) < w * 0.25 or (y1 - y0) < h * 0.12:
        return None

    return x0, y0, x1, y1


def _plate_hint(im: Image.Image) -> tuple[tuple[int, int, int, int] | None, float]:
    """用 plate.find_plate 找车牌，返回 (bbox, 置信度)。

    没有车牌（后视/侧视/被遮挡）是正常情况，返回 (None, 0.0)。
    """
    try:
        import plate as plate_mod
        bb = plate_mod.find_plate(im)
        return (bb, 1.0) if bb else (None, 0.0)
    except Exception:
        return None, 0.0


def _plate_ratio(bb: tuple[int, int, int, int] | None) -> float:
    """车牌 bbox 的宽高比。正对时 ~3.0，侧向透视压缩会变小。"""
    if not bb:
        return 0.0
    bw = bb[2] - bb[0] + 1
    bh = bb[3] - bb[1] + 1
    return bw / max(1, bh)


# ────────────────────────────────────────────────────────────
# 三、视角判定
# ────────────────────────────────────────────────────────────

def judge(path: str, car_only: bool = False) -> dict:
    """判断单张车图的视角。

    返回：
      {
        "path": 原路径,
        "view": "front_left" | ... | "unknown",
        "label": 中文名,
        "value": 展示价值 0~5,
        "confidence": 0.0~1.0,
        "invert": bool,          # 车头朝右 → 出图时是否镜像
        "prompt": 该视角的提示词指令,
        "evidence": 判断依据（调试用）,
      }
    """
    try:
        im = Image.open(path).convert("RGB")
    except Exception:
        return _unknown(path, "图片打不开")

    W, H = im.size
    # 缩到 900 宽以内再算，快且够用
    small = im.resize((min(W, 900), max(1, int(min(W, 900) * H / W))), Image.BILINEAR)
    arr = np.asarray(small)
    sh, sw = arr.shape[:2]

    evidence = {}
    score = {"front_left": 0.0, "front_right": 0.0, "side": 0.0,
             "front": 0.0, "rear": 0.0}

    # ── 特征 1：车牌（车头在哪一侧）──
    bb, plate_conf = _plate_hint(im)
    if bb:
        px0, py0, px1, py1 = bb
        pcx = (px0 + px1) / 2 / max(1, W)
        evidence["plate_center_x"] = round(pcx, 3)
        evidence["plate_ratio"] = round(_plate_ratio(bb), 2)
        # 车牌在左半 → 车头在左 → 从右前看 → front_right
        # 车牌在右半 → 车头在右 → 从左前看 → front_left
        if pcx < 0.42:
            score["front_right"] += 2.0
            evidence["head_side"] = "左"
        elif pcx > 0.58:
            score["front_left"] += 2.0
            evidence["head_side"] = "右"
        else:
            # 居中：可能是正前，也可能是正侧（车牌被透视压扁）
            score["front"] += 1.0
            evidence["head_side"] = "中"
    else:
        evidence["plate"] = "未检测到"

    # ── 特征 2：车身框宽高比 ──
    cb = _car_bbox(arr)
    if cb:
        cx0, cy0, cx1, cy1 = cb
        cw = cx1 - cx0 + 1
        ch = cy1 - cy0 + 1
        ar = cw / max(1, ch)
        evidence["car_bbox"] = [cx0, cy0, cx1, cy1]
        evidence["car_aspect"] = round(ar, 2)

        if ar >= 2.3:
            # 很扁 → 正侧
            score["side"] += 3.0
        elif ar >= 1.6:
            # 中等偏扁 → 四分之三
            score["front_left"] += 1.5
            score["front_right"] += 1.5
        elif ar >= 1.1:
            # 接近方形 → 正前 / 正后
            score["front"] += 1.5
            score["rear"] += 1.0
        else:
            # 比宽还高 → 竖构图，可能是侧拍但裁得紧
            score["side"] += 1.0
        evidence["car_aspect_class"] = (
            "正侧" if ar >= 2.3 else "四分之三" if ar >= 1.6
            else "接近方形" if ar >= 1.1 else "竖长"
        )
    else:
        evidence["car_bbox"] = "未识别"

    # ── 特征 3：车牌宽高比（正对程度）──
    pr = _plate_ratio(bb)
    if pr > 0:
        if pr >= 2.2:
            # 车牌接近正对（宽） → 车头朝镜头 → 正前 或 四分之三
            score["front"] += 1.5
        elif pr >= 1.4:
            score["front_left"] += 1.0
            score["front_right"] += 1.0
        else:
            # 明显变形 → 侧向看 → 正侧
            score["side"] += 1.5
        evidence["plate_face"] = (
            "正对" if pr >= 2.2 else "四分之三" if pr >= 1.4 else "侧向"
        )

    # ── 特征 4：车牌纵向位置（车头在画面下方还是中间）──
    if bb:
        pcy = (bb[1] + bb[3]) / 2 / max(1, H)
        evidence["plate_center_y"] = round(pcy, 3)
        # 车牌在画面下部 → 车头在近处，正对/四分之三都合理；不在下部 → 可能是正侧
        if pcy < 0.35:
            score["side"] += 1.0

    # ── 特征 5：没车牌时，用「车身框的水平重心」推左右 ──
    # 四分之三视角下，车头所占的横向宽度比车尾窄（因为有透视收缩），
    # 所以车身的视觉重心会偏向**车尾**一侧。
    # 车牌检出时这条路不用走（特征 1 更准）。
    if not bb and cb:
        cx0, cy0, cx1, cy1 = cb
        sub = arr[cy0:cy1 + 1, cx0:cx1 + 1]
        if sub.size:
            bg2 = np.median(np.concatenate([
                sub[0:3].reshape(-1, 3), sub[-3:].reshape(-1, 3)], axis=0), axis=0)
            m2 = (np.abs(sub.astype(int) - bg2.astype(int)).sum(axis=2) > 55)
            colw = m2.sum(axis=0).astype(float)
            if colw.sum() > 0:
                idx = np.arange(len(colw))
                centroid = (colw * idx).sum() / colw.sum() / max(1, len(colw))
                evidence["car_centroid_x"] = round(float(centroid), 3)
                # 重心偏右 → 车尾在右 → 车头在左 → 从右前看
                if centroid > 0.56:
                    score["front_right"] += 0.8
                    evidence["head_side"] = "左(推)"
                elif centroid < 0.44:
                    score["front_left"] += 0.8
                    evidence["head_side"] = "右(推)"

    # ── 汇总 ──
    best = max(score, key=lambda k: score[k])
    top = score[best]
    total = sum(score.values()) or 1.0
    conf = round(min(1.0, top / total * 1.5), 2)

    if top < 1.5:
        return _unknown(path, "置信不足", evidence)

    # front_left / front_right 的「左右」是按「车头朝哪」定的，
    # 车牌没检出时无法区分左右，降级到 front 候选里取最高
    # front_left / front_right 靠「车身重心」推出来的左右不够可靠
    # （重心也可能是受背景干扰），所以只在车牌命中的时候才敢定左右。
    # 车牌没检出时，四分之三视角一律降级成「四分之三，方向按构图定」。
    if best in ("front_left", "front_right") and not bb:
        alt = "front"
        if score[alt] >= top * 0.8:
            best = alt

    return {
        "path": path,
        "view": best,
        "label": VIEW_LABELS.get(best, best),
        "value": VIEW_VALUE.get(best, 0),
        "confidence": conf,
        "invert": False,
        "prompt": VIEW_PROMPT.get(best, VIEW_PROMPT["unknown"]),
        "evidence": evidence,
    }


def _unknown(path: str, reason: str, evidence: dict | None = None) -> dict:
    return {
        "path": path,
        "view": "unknown",
        "label": VIEW_LABELS["unknown"],
        "value": 0,
        "confidence": 0.0,
        "invert": False,
        "prompt": VIEW_PROMPT["unknown"],
        "evidence": dict(evidence or {}, reason=reason),
    }


# ────────────────────────────────────────────────────────────
# 三·五、构图友好度：这张图「能不能直接拿来用」
# ────────────────────────────────────────────────────────────
# 用户说「角度不友好」，除了「拍的是什么角度」，还有一层意思是
# 「这张图拍得不好看」：主体偏到一边、上方没留白（标题压上去）、车被裁掉一角。
#
# 这些不是视角问题，是构图问题，但都影响「能不能当主图」，
# 所以和视角一起评估，一起排序。

def compose_score(path: str) -> dict:
    """评估构图的可用性，返回 {score: 0~1, issues: [...], bbox: ...}。

    四项检查：
      1. 主体水平居中度 —— 中心偏离画面中心越大越差
      2. 上方留白 —— 顶部到车顶的距离，够放主标题才行
      3. 下方留白 —— 底部到车底，够放标签区
      4. 是否被裁切 —— 车身框贴到画面边缘说明被裁掉了
    """
    try:
        im = Image.open(path).convert("RGB")
    except Exception:
        return {"score": 0.0, "issues": ["图片打不开"], "bbox": None}

    W, H = im.size
    small = im.resize((min(W, 700), max(1, int(min(W, 700) * H / W))), Image.BILINEAR)
    arr = np.asarray(small)
    sh, sw = arr.shape[:2]
    cb = _car_bbox(arr)
    if not cb:
        return {"score": 0.0, "issues": ["找不到车身主体"], "bbox": None}

    x0, y0, x1, y1 = cb
    issues = []
    pts = 0.0

    # 1. 水平居中（满分 0.35）
    cx = (x0 + x1) / 2 / sw
    off = abs(cx - 0.5)
    if off <= 0.06:
        pts += 0.35
    elif off <= 0.15:
        pts += 0.22
    else:
        issues.append(f"主体偏{'左' if cx < 0.5 else '右'}（重心在 {cx:.0%}）")

    # 2. 上方留白（满分 0.3）—— 顶部安全带要放主标题
    top_gap = y0 / sh
    if top_gap >= 0.16:
        pts += 0.30
    elif top_gap >= 0.08:
        pts += 0.18
    else:
        issues.append(f"车顶离画面顶部太近（{top_gap:.0%}），放不下主标题")

    # 3. 下方留白（满分 0.2）—— 底部要放里程与标签
    bot_gap = (sh - y1) / sh
    if bot_gap >= 0.10:
        pts += 0.20
    elif bot_gap >= 0.04:
        pts += 0.12
    else:
        issues.append(f"车底贴到画面底部（{bot_gap:.0%}），放下标签会被裁")

    # 4. 是否被裁（满分 0.15）
    edge = 0.01
    cut = []
    if x0 / sw < edge:
        cut.append("左侧")
    if x1 / sw > 1 - edge:
        cut.append("右侧")
    if y1 / sh > 1 - edge:
        cut.append("底部")
    if cut:
        issues.append(f"车身在{'、'.join(cut)}被裁切")
    else:
        pts += 0.15

    return {
        "score": round(min(1.0, pts), 2),
        "issues": issues,
        "bbox": [x0, y0, x1, y1],
        "top_gap": round(top_gap, 3),
        "bot_gap": round(bot_gap, 3),
    }


# ────────────────────────────────────────────────────────────
# 四、多图选主图
# ────────────────────────────────────────────────────────────

def pick(car_paths: list[str]) -> dict:
    """给多张车图排序，挑出主图。

    规则（按优先级）：
      1. 展示价值高的当主图（四分之三 > 正侧 > 正前 > 正后）
      2. 价值相同时，构图分高的优先（主体居中、上下留白够、没被裁）
      3. 再相同看视角置信度
      4. 全部 unknown 时保持原顺序（用户传的顺序就是他的偏好）

    返回：
      {
        "main": 主图 path,
        "order": [按可用性排序后的 path],
        "detail": [每张图的判定结果],
        "view": 主图视角,
        "prompt": 主图视角的提示词指令,
        "note": 给用户看的一句话说明,
        "issues": 主图的构图问题（没有就是空列表）,
      }
    """
    if not car_paths:
        return {"main": "", "order": [], "detail": [], "view": "unknown",
                "prompt": VIEW_PROMPT["unknown"], "note": "没有车图",
                "issues": []}

    details = []
    for p in car_paths:
        d = judge(p)
        c = compose_score(p)
        d["compose"] = c
        details.append(d)

    # 排序：价值降序 → 构图分降序 → 置信度降序 → 原顺序
    indexed = list(enumerate(details))
    indexed.sort(key=lambda t: (-t[1]["value"],
                                -t[1]["compose"]["score"],
                                -t[1]["confidence"],
                                t[0]))

    order = [car_paths[i] for i, _ in indexed]
    main_detail = indexed[0][1]

    if main_detail["value"] == 0:
        note = "视角未识别，按你传入的顺序用第一张"
        view = "unknown"
        prompt = VIEW_PROMPT["unknown"]
    else:
        note = (f"识别为「{main_detail['label']}」"
                f"（置信 {main_detail['confidence']:.0%}），"
                f"展示价值 {'★' * main_detail['value']}，"
                f"构图分 {main_detail['compose']['score']:.0%}")
        view = main_detail["view"]
        prompt = main_detail["prompt"]

    return {
        "main": order[0],
        "order": order,
        "detail": details,
        "view": view,
        "prompt": prompt,
        "note": note,
        "issues": main_detail["compose"]["issues"],
    }


# ────────────────────────────────────────────────────────────
# 五、给提示词用：视角指令
# ────────────────────────────────────────────────────────────

def prompt_line(view: str) -> str:
    """把视角转成可拼进提示词的一句话。"""
    return VIEW_PROMPT.get(view, VIEW_PROMPT["unknown"])


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("usage: viewpoint.py <car1.jpg> [car2.jpg ...]", file=sys.stderr)
        sys.exit(2)
    res = pick(sys.argv[1:])
    for d in res["detail"]:
        print(f"{os.path.basename(d['path']):24s} "
              f"{d['label']:8s} value={d['value']} conf={d['confidence']:.2f} "
              f"{d['evidence']}")
    print()
    print("主图：", res["main"])
    print("说明：", res["note"])
    print("提示词视角：", res["prompt"])
