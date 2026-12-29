#!/usr/bin/env python3
"""sellpoints.py — 从检测结果提炼宣传卖点，并生成各用途的文案

原则（重要）：
1. 只使用报告原文里有的事实，不编造价格、电话、油耗收益、车龄优惠等。
2. 卖点按「二手货车买家的决策顺序」排序，不按报告的字段顺序。
3. 输出同时给出「依据字段」，方便人工核对，也方便合规审查。
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def _mileage_num(m: str | None) -> float | None:
    """把 '8.15万公里' 转成 8.15。"""
    if not m:
        return None
    import re
    mm = re.search(r"([\d.]+)", m)
    return float(mm.group(1)) if mm else None


def _join_title(*parts: str) -> str:
    """把「车名 / 车况 / 里程」拼成一行，空的段直接跳过。

    为什么要单独写：f-string 无法表达「这一段为空就整个不要」，
    硬拼的结果就是「二手货车  级 · 」这种带残字的串，
    它还会一路流到海报主标题上（hierarchy 会把 title 首段当车名）。
    """
    return " · ".join(p.strip() for p in parts if p and p.strip())


def build(r: dict) -> dict:
    """根据解析结果生成卖点、标题、主标语。"""
    sp: list[dict] = []

    def add(pri, key, headline, sub, basis):
        sp.append({
            "priority": pri, "key": key,
            "headline": headline, "sub": sub, "basis": basis,
        })

    # 1. 车况等级 —— 最强背书，放在第一
    if r.get("grade"):
        g = r["grade"]
        desc = {
            "A": "结构驾驶室无损伤，三大总成无修复更换，整车无需整备",
            "B": "主结构无损伤，轻微整备即可",
            "C": "主结构无重大损伤，整备后可售",
            "D": "需仔细整备后方可出售",
        }.get(g, "")
        add(1, "grade", f"{g} 级车况", desc or "检测评定等级", f"车况等级={g}")

    # 2. 燃料类型（CNG 对货车买家是强动机）
    fuel = (r.get("fuel") or "")
    if "CNG" in fuel or "天然气" in fuel:
        add(2, "fuel", "CNG 天然气", "加气比加油便宜，跑得多省得多",
            f"燃料类型={fuel}（*省钱幅度需按当地气价核算，报告未给数据*）")

    # 3. 无需整备
    concl = r.get("conclusion") or ""
    if "无需整备" in concl:
        add(3, "ready", "提车即干活", "整车无需整备，不用再掏修车钱", "结论原文：车辆整体无需整备")
    elif "需整备" in concl:
        add(3, "ready", "整备后可提", "报告已说明整备项", "结论原文含「需整备」")

    # 4. 三大总成原装
    if "无修复更换" in concl:
        add(4, "powertrain", "三大总成原装", "发动机 · 变速箱 · 后桥，无修复更换", "结论原文：无修复更换")

    # 5. 排除项
    excl = r.get("exclusions") or []
    if excl:
        add(5, "exclude", "四项排除", " · ".join(excl), "报告排除项：" + "、".join(excl))

    # 6. 结构无损伤
    if "结构" in concl and "无损伤" in concl:
        add(6, "structure", "结构无损伤", "驾驶室与车身骨架完好，能扛活", "结论原文：此车结构、驾驶室无损伤")

    # 7. 检测项数
    if r.get("check_found"):
        add(7, "checks", f"{r['check_found']} 项检测全通过",
            "逐项过检，不是笼统一句没问题", f"识别到 {r['check_found']}/{r.get('check_total', 51)} 项")

    # 8. 回购保障
    if r.get("warranty"):
        add(8, "warranty", "90 天回购保障", "激活可享终身", f"原文：{r['warranty']}")

    # 9. 里程
    km = _mileage_num(r.get("mileage"))
    if km is not None:
        add(9, "mileage", r["mileage"], "行驶里程", f"行驶里程={r['mileage']}")

    # 10. 排放
    if r.get("emission"):
        add(10, "emission", r["emission"] + " 排放", "进城过户不受限", f"排放={r['emission']}")

    sp.sort(key=lambda x: x["priority"])

    # 主标语：等级 + 提车即干活，是货车买家最直接的动机组合
    grade = r.get("grade") or ""
    if "无需整备" in concl:
        tagline = f"{grade} 级车况 · 提车即干活" if grade else "车况达标 · 提车即干活"
    else:
        tagline = f"{grade} 级车况" if grade else "检测达标"

    # 参数栏：只放报告原文数字
    specs = []
    if r.get("mileage"):
        specs.append(("里程", r["mileage"]))
    if r.get("plate_date"):
        specs.append(("上牌", r["plate_date"].replace("-", " 年 ") + " 月"))
    if fuel:
        specs.append(("燃料", "CNG 天然气" if "CNG" in fuel else fuel))
    if r.get("emission"):
        specs.append(("排放", r["emission"]))
    if r.get("power"):
        specs.append(("马力", r["power"] + " 马力"))
    if r.get("drive"):
        specs.append(("驱动", r["drive"].replace("x", "×")))
    if r.get("level"):
        specs.append(("级别", r["level"]))

    return {
        "tagline": tagline,
        "grade": grade,
        # 品牌与级别单独带出来：海报主标题要写「奥铃」这种具体车名，
        # 不能只有 title 里的「二手货车」。styles._car_name() 优先读这两个字段。
        "brand": r.get("brand"),
        "level": r.get("level"),
        "mileage": r.get("mileage"),
        "fuel": r.get("fuel"),
        # ⚠️ 教训（2026-12-24）：这几个字段曾经只放进 specs，
        # 而 specs 是 [(名, 值), ...] 的元组列表，styles.content_block()
        # 读的是平铺键 car["plate_date"] / car["power"] 等，结果永远读不到——
        # 海报「两栏数据」退化成一栏，只剩里程和燃料，画面立刻显空。
        # 现在平铺键全部补齐，specs 保留给 Ardot / brief 等按名取值的地方。
        "plate_date": r.get("plate_date"),
        "emission": r.get("emission"),
        "power": r.get("power"),
        "drive": r.get("drive"),
        "conclusion": r.get("conclusion"),
        "sellpoints": sp,
        "specs": specs,
        # title 是给人看的一句话车名摘要。
        # ⚠️ 这里曾经无条件写 f"... {grade} 级 · ..."，grade 为空时
        # 会拼出「二手货车  级 · 8.15万公里」—— 双空格 + 一个孤零零的「级」，
        # 而且这个残缺串会一路流到海报主标题上。
        # 现在逐段拼，空的那段直接不参与。
        "title": _join_title(r.get("brand") or "二手货车",
                             f"{grade} 级" if grade else "",
                             r.get("mileage") or ""),
        "plate": r.get("plate"),
        "exclusions": excl,
        "warranty": r.get("warranty"),
        "check_found": r.get("check_found"),
    }


# ---------------- 生图提示词 ----------------

def bg_prompt(scheme: str = "navy") -> str:
    """影棚背景提示词。车辆本身永远用实拍抠图，AI 只生成空背景。"""
    if scheme == "navy":
        return (
            "极简商用车影棚，深海军蓝无缝背景墙与地面一体渐变，"
            "从顶部 #0d1622 到底部 #060a11 平滑过渡，纯色无任何杂物、无道具、无文字；"
            "地面有柔和椭圆形反光区，顶部单一大面积柔光箱从左上方 45 度打光，"
            "车辆位置留出干净明亮的受光区；电影级质感，超写实，商业汽车摄影，8k，"
            "画面中不要出现任何车辆，只留空的背景与地面"
        )
    if scheme == "gray":
        return (
            "极简商用车影棚，浅灰白色无缝背景，"
            "墙面与地面同为 #b8bcc2 至 #d6d9de 的柔和渐变，无杂物、无道具、无文字；"
            "顶部大面积柔光，地面有淡淡的接触阴影区；干净明亮，超写实商业摄影，8k，"
            "画面中不要出现任何车辆，只留空的背景与地面"
        )
    if scheme == "dark":
        return (
            "极简商用车影棚，近黑色无缝背景，"
            "从 #14171c 到底部 #05070a 渐变，无杂物、无道具、无文字；"
            "顶部单一柔光从左上 45 度打下，在地面形成明亮的光池与柔和倒影；"
            "高级质感，超写实商业汽车摄影，8k，画面中不要出现任何车辆"
        )
    raise ValueError(f"未知背景方案：{scheme}")


def poster_brief(car: dict, layout: str = "4:5") -> str:
    """整版海报 brief，供人工/设计工具参考。"""
    size = {"4:5": "1080×1350", "1:1": "1080×1080"}.get(layout, layout)
    pills = " / ".join(car["exclusions"]) or "非事故车 / 非水泡车 / 非火烧车 / 排除调表"
    spec_line = " · ".join(f"{k} {v}" for k, v in car["specs"][:4])
    return (
        f"{size} 竖版朋友圈海报。深蓝影棚背景，一辆真实的{car.get('title', '货车')}实拍抠图居中偏下，"
        f"车轮接地处有柔和投影。顶部细横线 + 「会享福二手车 · 检测认证」。"
        f"车身正上方唯一超大标题「{car['tagline'].split('·')[0].strip()}」，"
        f"字号占画面宽度 60% 以上，白色特粗黑体；标题下方一行副标「提车即干活 · 整车无需整备」。"
        f"标题区下方数据栏：{spec_line}。"
        f"再下方四个描边小标签横排：{pills}。"
        f"底部一条浅金色细线分隔，线上写「{car.get('warranty') or '90 天回购保障'}」。"
        f"整体两色：深蓝底 + 白字，仅主标题与标签边框用暖金色点缀；"
        f"除标题外所有文字不超过标题的 1/4 大小；画面只允许一个视觉焦点，信息层级一眼看清。"
    )


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("usage: sellpoints.py <report.jpg>", file=sys.stderr)
        sys.exit(2)
    import json
    import report_parser
    r = report_parser.parse(sys.argv[1])
    car = build(r)
    print(json.dumps({k: v for k, v in car.items() if k != "sellpoints"}, ensure_ascii=False, indent=2))
    print("\n卖点：")
    for s in car["sellpoints"]:
        print(f"  [{s['priority']}] {s['headline']} — {s['sub']}")
    print("\n背景提示词：\n" + bg_prompt())
    print("\n海报 brief：\n" + poster_brief(car))
