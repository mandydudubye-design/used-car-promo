#!/usr/bin/env python3
"""hierarchy.py — 信息优先级：什么重要、什么不重要、怎么排

════════════════════════════════════════════════════════════
这个文件解决什么问题
════════════════════════════════════════════════════════════
2026-12-25 用户反馈：「你这些内容哪些是重点哪些不是，
信息怎么排版展示，你要有规则和方案放到 skill 里」

反馈得很准。之前的病根是：**没有一份「信息优先级」的定义**，
于是每个元素该放哪、给多大，都是各函数自己拍脑袋——
  · styles._big_title() 认为「A 级车况」是主标题
  · sellpoints.build() 把「时代祥菱」塞进 title 字符串
  · poster.py 又把 tagline 拆成主副标题
三处各自为政，最后主标题变成了车况，车型被压进数据栏。

这个文件把「谁是主角」写成**一份可读的表**，
所有角色排序、字号决策、提示词文案都从它派生。

════════════════════════════════════════════════════════════
四级信息优先级（核心规则）
════════════════════════════════════════════════════════════
买家刷朋友圈时的判断顺序是：
  「什么车？」→「靠不靠得住？」→「跑了多少？」→「有啥保障？」

所以信息分四级，**级别决定视觉权重，不是反过来**：

  L1 主角  车型名          时代祥菱
      → 画面唯一 black 字重，占宽 62%。别的都不许抢。

  L2 次角  核心卖点短句    提车即干活
      → 52px 强调色，紧贴主标题下。回答「靠不靠得住」。

  L3 数据  里程 + 车况等级  8.15万公里 / A 级
      → 46px / 右上角徽章。回答「跑了多少」。

  L4 细节  参数 标签 保障 免责
      → 34 → 30 → 26px 递减。补充信息，安静地待在底部。

铁律三条（可校验）：
  1. 全画面只有 L1 用 black 字重 + 唯一超大字号
  2. L2/L3/L4 的字号都不超过 L1 的 1/2（面积不超过 1/4）
  3. L4 内部各档必须**拉得开**，不许撞在同一个字号上

════════════════════════════════════════════════════════════
为什么主标题是车型名而不是车况等级
════════════════════════════════════════════════════════════
曾经的错误结论（记在 styles._big_title 的注释里）：
  「用户实测好用的提示词里主标题是 A 级车况，因为买家第一眼要判断
   这车靠不靠得住，车名是第二层信息」

2026-12-25 用户明确纠正：**「标题不是车型吗，应该是时代祥菱」**。

哪个才是对的？想清楚「二手车宣传图在解决什么问题」：
  · 「A 级车况」四个字，任何一台 A 级车都能用 —— 它不构成一条**信息**
  · 「时代祥菱」才是这条信息的**主体**，没有它，图不知道在卖什么
  · 车况等级是**形容词**，形容词不能当主语

类比：一张「iPhone 16 Pro / 全新未拆」的海报，
主标题必然是 iPhone 16 Pro，不会把「全新未拆」放大到 62%。

所以规则定死：**L1 = 车型名。车况等级降为 L3 的徽章。**
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import typemap  # noqa: E402


# ────────────────────────────────────────────────────────────
# 一、四级优先级定义
# ────────────────────────────────────────────────────────────
# 每个级别声明：装什么、用哪个 typemap 角色、放哪、以及「为什么」。
#
# 这是**唯一**的优先级定义。排序、字号、提示词文案全从它派生。

LEVELS = {
    "L1": {
        "name": "主角",
        "holds": "车型名",
        "example": "时代祥菱",
        "role": "title",           # → typemap.ROLES["title"]，占宽 62%
        "slot": "top",             # 顶部安全带
        "why": "买家第一个问题就是「什么车」，它必须独占最大视觉权重",
    },
    "L2": {
        "name": "次角",
        "holds": "核心卖点短句",
        "example": "提车即干活",
        "role": "subtitle",        # 52px 强调色
        "slot": "top",
        "why": "回答「靠不靠得住」，是车型名之后的第二个判断依据",
    },
    "L3": {
        "name": "数据",
        "holds": "里程 + 车况等级",
        "example": "8.15万公里 / A 级",
        "role": "stat",            # 46px
        "slot": "bottom",
        "why": "回答「跑了多少」，用数字给人确定性",
    },
    "L4": {
        "name": "细节",
        "holds": "参数 · 标签 · 保障 · 免责",
        "example": "上牌 2023-07 / 非事故车 / 90 天回购",
        "role": "body",            # 34px 起，逐档递减
        "slot": "bottom",
        "why": "补充与合规，安静地待在底部，不许抢焦",
    },
}

# L4 内部的细分顺序：越靠前的越大，必须拉得开（不能撞同一字号）
L4_ORDER = ["body", "label", "caption"]

# 车况等级在画面上的落位：右上角红徽章（用户 2026-12-25 选定）
GRADE_SLOT = "top_right_badge"

# 车况等级**不再**是主标题。这条写死在代码里，防止再退回去。
GRADE_IS_NOT_TITLE = True


# ────────────────────────────────────────────────────────────
# 二、从数据推出「谁是什么级别」
# ────────────────────────────────────────────────────────────

def resolve(car: dict) -> dict:
    """把一份车辆数据映射成四级内容槽位。

    返回：
      {
        "L1": {"text": "时代祥菱", "role": "title"},
        "L2": {"text": "提车即干活", "role": "subtitle"},
        "L3": {"mileage": "8.15万公里", "grade": "A", "role": "stat"},
        "L4": {"specs": [...], "tags": [...], "warranty": "...", "note": "..."},
      }

    设计原则：**这里只做归类，不编内容**。
    取不到的东西就留空，由渲染层决定「这一栏干脆不画」，
    而不是塞一句假话把版面填满。
    """
    # ── L1 车型名 ──
    # 优先级：显式 name > brand(+具体型号) > title 首段 > 兜底
    l1 = _main_model_name(car)

    # ── L2 核心卖点 ──
    # 取 tagline 里除车况等级以外的段。车况已经挪到徽章，不能再重复出现。
    l2 = _sell_line(car)

    # ── L3 数据 ──
    grade = (car.get("grade") or "").strip()
    l3 = {
        "mileage": (car.get("mileage") or "").strip(),
        "grade": grade,
        "grade_text": f"{grade} 级车况" if grade else "",
        "role": LEVELS["L3"]["role"],
    }

    # ── L4 细节 ──
    l4 = {
        "specs": _specs(car),
        "tags": list(car.get("exclusions") or []),
        "warranty": (car.get("warranty") or "").strip(),
        "note": (car.get("note") or "").strip(),
        "role": LEVELS["L4"]["role"],
    }

    return {
        "L1": {"text": l1, "role": LEVELS["L1"]["role"]},
        "L2": {"text": l2, "role": LEVELS["L2"]["role"]},
        "L3": l3,
        "L4": l4,
    }


# 这些词出现说明不是具体车名，是类别或占位
_GENERIC = {
    "二手车", "二手货车", "货车", "车源", "二手车源", "商用车",
    "轻卡", "微卡", "中卡", "重卡", "卡车", "载货车", "自卸车",
}
# 类别词：不能拼在品牌后面（「时代祥菱 微型」不成话）
_CATEGORY = {
    "微型", "轻型", "中型", "重型", "微卡", "轻卡", "中卡", "重卡",
    "载货车", "厢式", "栏板", "平板", "仓栅", "自卸",
}


def _main_model_name(car: dict) -> str:
    """L1 车型名。这是画面唯一主角。"""
    brand = (car.get("brand") or "").strip()
    level = (car.get("level") or "").strip()

    if brand and brand not in _GENERIC:
        # level 只有是具体型号（M2 / 智蓝）才拼上
        if level and level not in _CATEGORY and level not in _GENERIC:
            return f"{brand} {level}"[:14]
        return brand[:14]

    for k in ("name", "model", "title"):
        v = (car.get(k) or "").strip()
        if not v:
            continue
        head = v.split("·")[0].strip()
        # 「级」是车况的残字，绝不是车名的一部分 —— 剔干净再判断
        head = head.replace("级车况", "").replace("级", "").strip()
        if head and head not in _GENERIC:
            return head[:14]

    return "二手车源"


def _sell_line(car: dict) -> str:
    """L2 核心卖点：一句能回答「靠不靠得住」的短句。

    ⚠️ 必须剔掉车况等级（「A 级车况」），因为它已经作为徽章出现在
    右上角了。不剔的话画面上会同时出现两遍「A 级」，既重复又浪费层级。
    """
    grade = (car.get("grade") or "").strip()
    if grade:
        grade_forms = {f"{grade} 级车况", f"{grade}级车况", f"{grade} 级", f"{grade}级"}
    else:
        # 等级没识别出来时，tagline / title 里仍可能残留「  级」这种残片
        # （历史 bug：f"{grade} 级" 在 grade 为空时会拼出双空格 + 孤字「级」，
        #  这个残串会一路流到主标题上）。这里把不带字母的「级」一律剔掉。
        grade_forms = set()
        _stray = ("级车况", "级")

    raw = (car.get("tagline") or car.get("headline") or "").strip()
    segs = [s.strip() for s in raw.split("·") if s.strip()]
    keep = [s for s in segs if s not in grade_forms]
    if not grade:
        # 剔掉只剩残字的段（「级」/「级车况」/ 空）
        keep = [s for s in keep if s.replace(" ", "") not in _stray]
    out = " · ".join(keep) if keep else ""

    # 太短就补一句结论（「提车即干活」单看是口号）
    concl = car.get("conclusion") or ""
    if out and len(out) <= 7 and "无需整备" in concl and "无需整备" not in out:
        cand = f"{out} · 整车无需整备"
        if len(cand) <= 16:
            return cand
    if out:
        return out[:16]
    if "无需整备" in concl:
        return "整车无需整备"
    return ""


def _specs(car: dict) -> list[tuple[str, str]]:
    """L4 参数栏。只放报告原文里有的数字，不推测。"""
    out = []
    for key, label in (("plate_date", "上牌"), ("fuel", "燃料"),
                       ("emission", "排放"), ("power", "马力"),
                       ("drive", "驱动"), ("level", "级别")):
        v = (car.get(key) or "").strip()
        if v:
            out.append((label, v))
    return out


# ────────────────────────────────────────────────────────────
# 三、字号：从优先级推出，不写死
# ────────────────────────────────────────────────────────────

def sizes(car: dict, canvas_w: int) -> dict:
    """算出每个槽位该用多大字号。全部委托 typemap，不写死数字。

    ⚠️ 历史事故：这里曾经写死 S(104)，结果主标题只占 46%，
    提示词里「占画面六成」成了空话。现在一律走 typemap.fit_size()，
    提示词和代码共用同一份占宽比。
    """
    r = resolve(car)
    out = {"L1": 0, "L2": 0, "L3": 0, "L4": {}}

    if r["L1"]["text"]:
        out["L1"] = typemap.fit_size(r["L1"]["text"], "title", canvas_w)
    if r["L2"]["text"]:
        out["L2"] = typemap.fit_size(r["L2"]["text"], "subtitle", canvas_w)
    if r["L3"]["mileage"]:
        out["L3"] = typemap.fit_size(r["L3"]["mileage"], "stat", canvas_w)
    for role in L4_ORDER:
        out["L4"][role] = typemap.fit_size("参数", role, canvas_w)
    return out


# ────────────────────────────────────────────────────────────
# 四、校验：优先级倒挂了就报错
# ────────────────────────────────────────────────────────────

def check(car: dict, canvas_w: int) -> list[str]:
    """校验优先级是否真的落地了。返回问题列表，空=通过。"""
    problems = []
    r = resolve(car)
    s = sizes(car, canvas_w)

    title_size = s["L1"]
    if not r["L1"]["text"]:
        problems.append("L1 车型名为空 —— 画面上没有主角")
        return problems

    # 铁律 1：主标题必须占够宽
    ink_w = typemap._measure(r["L1"]["text"], typemap.font(title_size, "black"))
    ratio = ink_w / canvas_w
    if ratio < typemap.MIN_TITLE_RATIO:
        problems.append(
            f"L1「{r['L1']['text']}」只占画面宽 {ratio:.1%}，"
            f"低于 {typemap.MIN_TITLE_RATIO:.0%}（车型名过长，压到 14 字内）"
        )

    # 铁律 2：其余不超过主标题一半
    for key in ("L2", "L3"):
        if s[key] > title_size * typemap.MAX_SUB_RATIO:
            problems.append(
                f"{key} 字号 {s[key]}px 超过 L1 {title_size}px 的 "
                f"{typemap.MAX_SUB_RATIO:.0%}，层级会倒挂"
            )
    for role, sz in s["L4"].items():
        if sz > title_size * typemap.MAX_SUB_RATIO:
            problems.append(f"L4/{role} 字号 {sz}px 超过 L1 的一半，层级会倒挂")

    # 铁律 3：L4 内部必须拉得开，不许撞同一字号
    l4_sizes = [s["L4"][k] for k in L4_ORDER]
    if len(set(l4_sizes)) < len(l4_sizes):
        problems.append(
            f"L4 各档字号撞在一起（{l4_sizes}），细节层没有疏密，会显脏"
        )

    # 车况等级不该出现在主标题里（这条曾经错过一次）
    if GRADE_IS_NOT_TITLE and r["L3"]["grade"]:
        if r["L3"]["grade"] in r["L1"]["text"]:
            problems.append(
                f"车况等级「{r['L3']['grade']}」被写进了 L1 主标题 —— "
                f"L1 只能是车型名，等级归 L3 徽章"
            )

    return problems


# ────────────────────────────────────────────────────────────
# 五、给提示词用：把规则翻译成中文
# ────────────────────────────────────────────────────────────

def prompt_block(car: dict) -> str:
    """生成提示词里的「信息层级」段落。

    和 LEVELS / typemap 同源，改常量这里自动跟着变 ——
    不再手写「六成以上」「二分之一」这种会和代码脱钩的数字。
    """
    r = resolve(car)
    t_ratio = round(typemap.ROLES["title"]["ratio"] * 100)
    half = typemap.MAX_SUB_RATIO

    parts = [
        f"全画面只有一个视觉焦点，就是车型名「{r['L1']['text']}」："
        f"它是唯一使用特粗黑体的元素，宽度必须达到画面宽度的 {t_ratio}% 以上，"
        f"无描边无阴影；"
    ]

    if r["L2"]["text"]:
        parts.append(
            f"车型名正下方一行核心卖点「{r['L2']['text']}」，"
            f"字号约为主标题的三分之一，用强调色；"
        )
    if r["L3"]["grade_text"]:
        parts.append(
            f"车况等级「{r['L3']['grade_text']}」做成右上角的小徽章，"
            f"不要写成大字标题；"
        )
    if r["L3"]["mileage"]:
        parts.append(f"里程「{r['L3']['mileage']}」是第二大的数字，放在底部左侧；")

    parts.append(
        f"除车型名外，其余所有文字的字号都不得超过车型名的 {half:.0%}；"
        f"参数、标签、保障、免责这四类小字要一档比一档小，不要挤在同一个字号上；"
        f"整张图只有车型名一个重音，其余全部安静"
    )
    return "".join(parts)


if __name__ == "__main__":
    demo = {
        "brand": "时代祥菱", "level": "M2", "grade": "A",
        "mileage": "8.15万公里", "fuel": "CNG 天然气",
        "conclusion": "车辆整体无需整备，结构驾驶室无损伤，三大总成无修复更换",
        "exclusions": ["非事故车", "非水泡车", "非火烧车", "排除调表"],
        "warranty": "90 天回购保障", "plate_date": "2023-07",
        "emission": "国六", "power": "122", "drive": "4x2",
        "tagline": "A 级车况 · 提车即干活",
    }
    r = resolve(demo)
    print("四级槽位：")
    print(f"  L1 主角 = {r['L1']['text']!r}")
    print(f"  L2 次角 = {r['L2']['text']!r}")
    print(f"  L3 数据 = 里程 {r['L3']['mileage']!r} / 徽章 {r['L3']['grade_text']!r}")
    print(f"  L4 细节 = 参数 {r['L4']['specs']} / 标签 {len(r['L4']['tags'])} 个"
          f" / 保障 {r['L4']['warranty']!r}")
    print()
    s = sizes(demo, 1080)
    print(f"字号（1080 宽）：L1={s['L1']}px  L2={s['L2']}px  L3={s['L3']}px  "
          f"L4={s['L4']}")
    print()
    print("校验：", check(demo, 1080) or "通过 ✅")
    print()
    print("提示词段落：")
    print(" ", prompt_block(demo))
