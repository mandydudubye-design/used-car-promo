#!/usr/bin/env python3
"""typemap.py — 海报排版的**唯一标尺**（single source of truth）

════════════════════════════════════════════════════════════
为什么需要这个文件
════════════════════════════════════════════════════════════
2026-12-24 实测发现一个结构性错误：

  styles.py 的提示词写着「主标题占画面宽度六成以上」，
  overlay.py 却把主标题写死成 S(104) —— 4 字标题实际只占 46%。

  **提示词和代码各说各话，最后是代码说了算。**
  结果是：提示词里那些「唯一超大标题」「其余不超过标题四分之一」
  全部落空，画面没有层级，所以丑。

这个文件的职责：把「每个元素该占画面多少比例」写成一份数据，
提示词从它读（生成中文描述），代码从它读（算字号）。
两边共用同一份数字，**结构上不可能再脱钩**。

════════════════════════════════════════════════════════════
核心概念：宽度比（width_ratio）而不是字号
════════════════════════════════════════════════════════════
字号是手段，占宽是目的。

「A 级车况」4 字和「时代祥菱 · 无需整备」12 字，
要达到同样的视觉权重，字号必须不同。写死字号必然顾此失彼。

所以每个角色只声明 **target_ratio（目标占画面宽的比例）**，
由 `fit_size()` 反解出该用多大字号。
无论标题几个字，都占同样比例的宽度 —— 这才是「层级」的定义。

════════════════════════════════════════════════════════════
层级铁律（硬约束，超了直接报错）
════════════════════════════════════════════════════════════
  1. 主标题占画面宽 >= 0.60        —— 六成以上，一眼就是它
  2. 其余文字 <= 主标题的 1/4 面积  —— 约等于字号 <= 主标题的 1/2
  3. 全画面只有一个视觉焦点        —— 只有主标题用 black 字重 + 最大字号
  4. 字重最多 3 档拉开            —— black / medium / regular，不要 4 档以上

这三条是 2026-12-24 用户提供的黄金标准提示词里的原话，
现在从「提示词里的一句话」变成「代码里能校验的规则」。
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from PIL import Image, ImageDraw, ImageFont

# ════════════════════════════════════════════════════════════
# 一、字体：真实可用性优先，绝不静默回退
# ════════════════════════════════════════════════════════════
# ⚠️ 实测踩坑（2026-12-24，这台 Mac）：
#   /System/Library/Fonts/PingFang.ttc  **不存在**
#   旧 overlay.py 的 _font() 找不到就 ImageFont.load_default()，
#   也就是 PIL 的 10px 位图字体，然后被放大到 104px ——
#   **整张海报的字其实都是放大的像素字体**，这才是「丑」的最大根因。
#
# 现在改成：按字重逐档探测真实 face，探测不到就**明确报错**，
# 不允许静默降级。宁可报错，也不要悄悄产出一张丑图。
#
# (路径, ttc 内的 index, 期望家族名, 期望样式名)
_FACE_CANDIDATES = {
    "black": [
        ("/System/Library/Fonts/Hiragino Sans GB.ttc", 2, "Hiragino Sans GB", "W6"),
        ("/System/Library/Fonts/STHeiti Medium.ttc", 1, "Heiti SC", "Medium"),
    ],
    "medium": [
        ("/System/Library/Fonts/Hiragino Sans GB.ttc", 2, "Hiragino Sans GB", "W6"),
        ("/System/Library/Fonts/STHeiti Medium.ttc", 1, "Heiti SC", "Medium"),
    ],
    "regular": [
        ("/System/Library/Fonts/Hiragino Sans GB.ttc", 0, "Hiragino Sans GB", "W3"),
        ("/System/Library/Fonts/STHeiti Light.ttc", 1, "Heiti SC", "Light"),
    ],
}

# 黑体合成特黑用的描边比例。
# Hiragino W6 已经比较粗，再叠 2.2% 描边就接近「特黑」的观感，
# 这是在没有真 Black 字重时唯一能让主标题「压得住」的办法。
# 实测 4.2% 会糊边，2.2% 是能看出加粗又不脏的上限。
STROKE_RATIO = {
    "black": 0.022,
    "medium": 0.0,
    "regular": 0.0,
}

_cache: dict[tuple[str, int], ImageFont.FreeTypeFont] = {}
_resolved: dict[str, tuple[str, int, str]] = {}


def _resolve_weight(weight: str) -> tuple[str, int, str]:
    """探测某字重真实可用的 face。找不到就抛错，不静默降级。"""
    if weight in _resolved:
        return _resolved[weight]

    for path, idx, want_fam, want_sty in _FACE_CANDIDATES.get(weight, []):
        if not os.path.exists(path):
            continue
        try:
            f = ImageFont.truetype(path, 20, index=idx)
        except Exception:
            continue
        fam, sty = f.getname()
        # 家族名和样式名都要对得上，避免索引漂移拿错字重
        if want_fam.lower() in fam.lower() and want_sty.lower() == sty.lower():
            _resolved[weight] = (path, idx, f"{fam} {sty}")
            return _resolved[weight]

    raise RuntimeError(
        f"找不到可用的中文字体 face（字重 {weight}）。\n"
        f"候选路径：{[c[0] for c in _FACE_CANDIDATES.get(weight, [])]}\n"
        f"⚠️ 不要回退到 load_default()——那是 10px 位图字体，放大后必然丑。\n"
        f"请安装 Hiragino Sans GB 或 STHeiti，或修改 _FACE_CANDIDATES。"
    )


def font(size: int, weight: str = "regular") -> ImageFont.FreeTypeFont:
    """取字体。size 会被夹到 >=1。"""
    size = max(1, int(size))
    key = (weight, size)
    if key in _cache:
        return _cache[key]
    path, idx, _ = _resolve_weight(weight)
    f = ImageFont.truetype(path, size, index=idx)
    _cache[key] = f
    return f


def describe() -> str:
    """当前实际用到的字体，写日志用。"""
    out = []
    for w in ("black", "medium", "regular"):
        try:
            _, _, name = _resolve_weight(w)
            out.append(f"{w}={name}")
        except RuntimeError:
            out.append(f"{w}=缺失")
    return " / ".join(out)


def assert_fonts_ok() -> None:
    """启动时自检。字体缺失就直接抛错，不要跑到一半出丑图。"""
    missing = []
    for w in ("black", "medium", "regular"):
        try:
            _resolve_weight(w)
        except RuntimeError:
            missing.append(w)
    if missing:
        raise RuntimeError(
            f"字体自检失败：缺少字重 {missing}。\n"
            f"海报必须用真实黑体渲染，回退到位图字体一定难看。\n"
            f"当前探测到的：{describe()}"
        )


# ════════════════════════════════════════════════════════════
# 二、字号阶梯：以「占画面宽的比例」为单位
# ════════════════════════════════════════════════════════════
# 每个角色 = 目标占宽比 + 字重 + 用途。
# fit_size() 会按实际字符串反解字号，让不同字数的标题占同样宽度。
#
# 数值来源：用户 2026-12-24 提供的黄金标准提示词
#   · 主标题占画面宽度六成以上        -> title 0.62
#   · 其余文字不超过主标题的四分之一  -> 0.62/2.2 ≈ 0.28（面积比 1/4 ≈ 宽比 1/2）
#   · 副标题约为主标题的三分之一      -> 0.62/3 ≈ 0.21
# ⚠️ 三轮实测踩坑（2026-12-24），结论记死，别再犯：
#
# 踩坑一：只用 ratio 会塌层级。
#   「A 级车况」(5 字) 和「提车即干活 · 整车无需整备」(14 字) 都按 0.10 占宽反解，
#   短句 26px、长句被压到 18px 下限 —— body/label/caption 三档全塌到 18px。
#   → 对策：加 cap 绝对上限。
#
# 踩坑二：给正文类用 ratio 本身就是设计错误。
#   正文是按「绝对字号」设计的（参数栏就是 34px），不该「占画面 10%」。
#   → 对策：ratio=None 表示纯磅值。
#
# 踩坑三（最隐蔽）：副标题也不能纯按 ratio。
#   14 字副标题按 0.21 占宽反解，目标宽只有 227px，直接压到 18px 下限，
#   比正文还小，层级彻底塌掉。副标题本来就该占一行宽度。
#   → 对策：只有主标题用纯比例，副标题/主数据以磅值为准、比例只作下限参考。
#
# 一句话：**主标题看比例，其余看磅值。**
ROLES = {
    # ── 主标题：纯比例驱动，无 cap。字少了就该更大，这是「占满」的定义 ──
    "title": {
        "ratio": 0.62,
        "cap": None,
        "weight": "black",
        "desc": "画面唯一超大标题，占画面宽度六成以上",
    },
    # ── 以下全部以 cap 磅值为准，ratio 只作下限参考 ──
    "subtitle": {
        "ratio": 0.21,
        "cap": 52,
        "weight": "medium",
        "desc": "副标题，字号约为主标题的三分之一",
    },
    "stat": {
        "ratio": 0.19,
        "cap": 46,
        "weight": "black",
        "desc": "核心数据大数字，字号略小于副标题",
    },
    "body": {
        "ratio": None,
        "cap": 34,
        "weight": "regular",
        "desc": "次要数据与参数，明显小于主数据",
    },
    "label": {
        "ratio": None,
        "cap": 30,
        "weight": "medium",
        "desc": "标签与保障行，小字",
    },
    "caption": {
        "ratio": None,
        "cap": 26,
        "weight": "regular",
        "desc": "品牌名与免责小字，最小一档",
    },
}

# 硬约束：主标题最低占宽。低于这个值说明排版塌了。
MIN_TITLE_RATIO = 0.60
# 硬约束：非主标题元素相对主标题的最大字号倍数
MAX_SUB_RATIO = 0.5


# 设计基准宽。cap 值都是按这个宽度定的，换画布要等比缩放。
BASE_W = 1080


def _measure(text: str, f: ImageFont.FreeTypeFont) -> int:
    d = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    bb = d.textbbox((0, 0), text, font=f)
    return max(0, bb[2] - bb[0])


def fit_size(text: str, role: str, canvas_w: int,
             min_size: int = 18, max_size: int = 400,
             max_w: int | None = None) -> int:
    """取字号。核心规则：**大字看比例，小字看磅值。**

    title（唯一）—— 比例驱动，无 cap：
        按目标占宽 62% 反解。「A 级车况」5 字得 161px（占 61.8%），
        「时代祥菱 · 无需整备」12 字得 69px（同样 61.8%）。
        字数不同但视觉权重相同，这才是层级。主标题就是要占满，不设上限。

    subtitle / stat —— 磅值为主，比例兜底：
        先取 cap（1080 基准下 52 / 46px），再检查是否超宽，超了才缩。
        ⚠️ 教训（2026-12-24）：这里曾经纯按 0.21 占宽反解，
        14 字副标题的目标宽只有 227px，直接被压到 18px 下限，
        比正文还小 —— 层级彻底塌掉。副标题本来就该占一行宽度，
        不该被「占画面 21%」这个比例绑死。

    body / label / caption —— 纯磅值：
        ratio=None，直接返回 cap。

    两条路径都保证返回值落在 [min_size, max_size]。
    """
    if not text:
        return min_size
    spec = ROLES.get(role, ROLES["body"])
    weight = spec["weight"]
    cap = spec.get("cap")
    ratio = spec.get("ratio")

    # ── 磅值基准：cap 按设计基准宽等比缩放 ──
    base_size = (max(min_size, int(round(cap * canvas_w / BASE_W)))
                 if cap else min_size)

    # ── 纯磅值驱动（正文类）──
    if ratio is None:
        size = base_size
    # ── 主标题：纯比例驱动，无 cap ──
    elif cap is None:
        target = canvas_w * ratio
        lo, hi = min_size, max_size
        size = min_size
        while lo <= hi:
            mid = (lo + hi) // 2
            if _measure(text, font(mid, weight)) <= target:
                size = mid
                lo = mid + 1
            else:
                hi = mid - 1
    # ── 副标题/主数据：磅值为主，比例只做下限参考 ──
    else:
        size = base_size

    # ── 超宽兜底：任何角色都不许超出可用宽度 ──
    limit = max_w if max_w is not None else canvas_w
    while size > min_size and _measure(text, font(size, weight)) > limit:
        size = int(size * 0.94)
    return max(min_size, min(size, max_size))


def fit_size_capped(text: str, role: str, canvas_w: int,
                    cap_role: str, cap_text: str,
                    min_size: int = 18) -> int:
    """按 role 的目标占宽取字号，但不超过 cap_role 实际字号的 MAX_SUB_RATIO 倍。

    用途：副标题、数据等所有非主标题元素。
    主标题可能因为字数太少而被反解出极大字号，
    此时副标题若也按自己的 ratio 走，可能反而比主标题还大。
    这里做一次相对约束，保证层级永远不会倒挂。
    """
    base = fit_size(text, role, canvas_w, min_size=min_size)
    cap_size = fit_size(cap_text, cap_role, canvas_w, min_size=min_size)
    ceiling = max(min_size, int(cap_size * MAX_SUB_RATIO))
    return min(base, ceiling)


def role_spec() -> dict:
    """给提示词用的角色规格（中文描述 + 占宽比 + 字号上限）。

    styles.py 从这里读，保证提示词里写的比例和代码算的一致。
    """
    return {
        k: {
            "ratio": v.get("ratio"),
            "percent": (round(v["ratio"] * 100)
                        if v.get("ratio") is not None else None),
            "cap": v.get("cap"),
            "weight": v["weight"],
            "desc": v["desc"],
        }
        for k, v in ROLES.items()
    }


def hierarchy_text() -> str:
    """生成「层级铁律」的中文段落，直接拼进提示词。

    这段文字和 ROLES / MAX_SUB_RATIO 同源，改常量这里自动跟着变 ——
    不再手写「二分之一」这种会和代码脱钩的数字。
    """
    t = ROLES["title"]
    frac = {0.5: "二分之一", 0.4: "五分之二", 0.33: "三分之一"}.get(
        MAX_SUB_RATIO, f"{MAX_SUB_RATIO:.0%}"
    )
    return (
        f"画面只允许一个视觉焦点，就是主标题："
        f"{t['desc']}，实际宽度必须达到画面宽度的 {round(t['ratio'] * 100)}% 以上；"
        f"主标题是全画面唯一使用特粗字重的元素，无描边、无阴影；"
        f"除主标题外，其余所有文字的字号都不得超过主标题的{frac}，"
        f"其中副标题约为主标题的三分之一，"
        f"数据与参数再小一档，标签与免责小字最小；"
        f"字重最多只出现三档，不要四档以上；"
        f"整张图只有主标题一个重音，其余全部安静"
    )


def validate(title: str, canvas_w: int,
             other_texts: list[str] | list[tuple[str, str]] | None = None) -> list[str]:
    """校验层级是否成立。返回问题列表，空列表=通过。

    这是「提示词里的铁律」变成「能跑的测试」。
    出图前跑一次，层级塌了当场就知道，不用等看图才发现丑。

    other_texts 可以传纯字符串（默认按 body 角色量），
    也可以传 (文案, 角色) 二元组，按各自角色量字号 —— 后者更准。
    """
    problems = []
    if not title:
        return ["主标题为空"]

    t_size = fit_size(title, "title", canvas_w)
    t_w = _measure(title, font(t_size, "black"))
    t_ratio = t_w / canvas_w if canvas_w else 0

    if t_ratio < MIN_TITLE_RATIO:
        problems.append(
            f"主标题「{title}」只占画面宽 {t_ratio:.1%}，"
            f"低于 {MIN_TITLE_RATIO:.0%} 的铁律"
            f"（{len(title)} 字太长，主标题压到 12 字内才撑得起来）"
        )

    for item in (other_texts or []):
        if isinstance(item, tuple):
            s, role = item
        else:
            s, role = item, "body"
        if not s:
            continue
        s_size = fit_size(s, role, canvas_w)
        if s_size > t_size * MAX_SUB_RATIO:
            problems.append(
                f"{role}「{s}」字号 {s_size}px 超过主标题 {t_size}px 的 "
                f"{MAX_SUB_RATIO:.0%}，层级会倒挂"
            )
    return problems


if __name__ == "__main__":
    assert_fonts_ok()
    print("字体：", describe())
    print()
    print("字号阶梯（1080 宽画布，按真实文案实测）")
    print(f"  {'角色':10s} {'驱动':6s} {'短文案(5字)':>14s} {'长文案(13字)':>14s}  字重")
    print("  " + "-" * 62)
    for role, spec in ROLES.items():
        drive = "占宽" if spec.get("ratio") is not None else "磅值"
        cells = []
        for sample in ("A 级车况", "时代祥菱 · 无需整备"):
            sz = fit_size(sample, role, 1080)
            cells.append(f"{sz:3d}px")
        print(f"  {role:10s} {drive:6s} {cells[0]:>14s} {cells[1]:>14s}  {spec['weight']}")
    print()
    print("层级铁律：")
    print(" ", hierarchy_text())
    print()
    t = fit_size("A 级车况", "title", 1080)
    subs = ["提车即干活 · 整车无需整备", "国六 · 122 马力 · 4×2"]
    print(f"校验（主标题 {t}px）：", validate("A 级车况", 1080, subs) or "通过 ✅")
    print(f"校验（主标题过长）：", validate("时代祥菱 · 无需整备 · 精品", 1080, subs) or "通过")
