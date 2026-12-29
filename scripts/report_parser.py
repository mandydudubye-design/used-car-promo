#!/usr/bin/env python3
"""report_parser.py — 从二手车检测报告长图中提取结构化字段

流程：切片带坐标 OCR → 行重建 → 键值对提取 → 纠错 → 交叉校验
关键点：报告基本信息是左右两栏表格，必须按坐标配对，纯文本 OCR 会把标签和值拆散。
"""
from __future__ import annotations

import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import layout_ocr  # noqa: E402

# OCR 常见错字（只改明确误识别的词）
OCR_FIX = {
    "修夏": "修复", "驱哭": "驱动桥", "恋速箱": "变速箱", "減震器": "减震器",
    "窒": "室", "排陈": "排除", "密仔细": "需仔细", "好微": "轻微",
    "故陪": "故障", "公生": "公里", "召": "否", "万公生": "万公里",
}

# 检测项目词表：用于统计项数
CHECK_GROUPS = [
    "车体姿态", "前保险杠", "前翻转面板", "导流罩外观", "车身纵梁", "车身横梁",
    "车身地板", "可见的线束", "整车三漏", "前挡风玻璃", "排除重大事故",
    "排除火烧", "排除水泡", "排除调表", "机油",
    "左侧外后视镜", "左侧翼子板", "左侧车身表面", "左侧车身表面面漆",
    "左侧门窗玻璃", "车门遥控", "左侧车门", "左侧车锁",
    "左侧非转向轮胎", "左侧转向轮胎", "左侧钢圈",
    "右侧非转向轮胎", "右侧转向轮胎", "右侧钢圈",
    "右侧外后视镜", "右侧翼子板", "右侧车身表面", "右侧车身表面面漆",
    "车身举升翻转装置", "右侧门窗玻璃", "右侧车门", "右侧车锁",
    "前桥", "减震器", "驾驶室翻转", "排气管/消声器", "变速箱及管路",
    "座椅", "安全带",
    "发动机启动", "发动机性能", "发动机三漏", "发动机尾气",
    "发动机排气管及消声器", "空调", "后处理",
]


def _fix(s: str) -> str:
    for bad, good in OCR_FIX.items():
        s = s.replace(bad, good)
    return s


def parse(report_path: str) -> dict:
    """解析检测报告，返回结构化字典。"""
    rows = layout_ocr.read_rows(report_path)
    kv = layout_ocr.kv_pairs(report_path)
    kv = {_fix(k): _fix(v) for k, v in kv.items()}

    text = "\n".join(rows)
    text = _fix(text)
    flat = re.sub(r"\s+", " ", text)
    d: dict = {}

    # ---- 车况等级 ----
    # 「A 级」的字母常被 OCR 插进结论句中（如「后桥总 A 成」），
    # 因此扫描结论段附近所有孤立单字母，取最靠近「级」字或结论开头的那一个。
    grade = None
    m = re.search(r"(经检测[，,].{10,220}?(?:无需整备|需整备|方可出售))", flat)
    scope = flat
    if m:
        scope = flat[max(0, m.start() - 260): m.end()]
    else:
        mm = re.search(r"经检测", flat)
        if mm:
            scope = flat[max(0, mm.start() - 260): mm.start() + 400]

    # 只认 A~D 的独立大写字母，且排除常见单位/型号上下文
    cands = [
        (mm.start(), mm.group(1))
        for mm in re.finditer(r"(?<![A-Za-z0-9])([ABCD])(?![A-Za-z0-9])", scope)
    ]
    if cands:
        # 若存在「级」字，优先选离它最近的候选
        ji = scope.find("级")
        if ji >= 0:
            cands.sort(key=lambda t: abs(t[0] - ji))
        grade = cands[0][1]
    if not grade:
        m = re.search(r"([ABCD])\s*级", flat)
        if m:
            grade = m.group(1)
    d["grade"] = grade

    # ---- 结论原文 ----
    m = re.search(r"(经检测[，,].{10,220}?(?:无需整备|需整备|方可出售))", flat)
    concl = m.group(1).strip() if m else None
    if concl:
        # 等级字母常被 OCR 插进句中，清掉孤立单字母
        concl = re.sub(r"(?<=[\u4e00-\u9fa5])\s+[ABCD]\s+(?=[\u4e00-\u9fa5])", "", concl)
        concl = re.sub(r"\s+", "", concl)
    d["conclusion"] = concl

    # ---- 排除项 ----
    excl = []
    for kw, label in [
        ("排除重大事故", "非事故车"), ("排除火烧", "非火烧车"),
        ("排除水泡", "非水泡车"), ("排除调表", "排除调表"),
    ]:
        if kw in flat:
            excl.append(label)
    d["exclusions"] = excl

    # ---- 基本信息：优先取键值对，缺失再从全文正则兜底 ----
    def gv(*keys):
        for k in keys:
            v = kv.get(k)
            if v:
                return v
        return None

    d["brand"] = gv("品牌")
    if not d["brand"]:
        m = re.search(r"(时代祥菱|欧曼|欧航|奥铃|图雅诺|风景|智蓝|祥菱)", flat)
        d["brand"] = m.group(1) if m else None

    d["plate"] = gv("车牌号码") or None
    d["vin"] = gv("VIN") or gv("车架号") or None
    d["level"] = gv("车辆级别") or None
    d["power"] = gv("马力") or None
    d["drive"] = gv("驱动形式") or None
    d["mileage"] = gv("行驶里程") or None
    d["factory_date"] = gv("出厂日期") or None
    d["gear"] = gv("变速箱类型") or None
    d["retarder"] = gv("是否是液力缓冲器") or None
    d["model_code"] = gv("品牌型号") or None
    if not d["model_code"] or "BJ" not in d["model_code"]:
        m = re.search(r"(BJ\d{4}[A-Z0-9\-]{4,12})", flat)
        d["model_code"] = m.group(1) if m else d["model_code"]

    # 「2023-07上牌」——注意 OCR 出来常常中间没有空格，
    # 所以不能写 \s*上牌 之外还要求空格，也不能只认「2023-07 上牌」。
    m = re.search(r"(\d{4})[-年.\s]{1,2}(\d{1,2})\s*月?\s*上牌", flat)
    if m:
        d["plate_date"] = f"{m.group(1)}-{int(m.group(2)):02d}"
    else:
        # 退一步：只有「上牌」附近有年月，也接受
        m2 = re.search(r"(\d{4})-(\d{2})(?=\s*上牌)", flat)
        d["plate_date"] = f"{m2.group(1)}-{m2.group(2)}" if m2 else None

    m = re.search(r"(压缩天然气（CNG）|压缩天然气\(CNG\)|CNG|汽油|柴油|纯电动)", flat)
    d["fuel"] = m.group(1) if m else None
    m = re.search(r"(国[六五三四])", flat)
    d["emission"] = m.group(1) if m else None

    # ---- 保障 ----
    m = re.search(r"(享\s*\d+\s*天回购保障[^。\n]{0,30})", flat)
    d["warranty"] = m.group(1).strip() if m else None
    # 去掉误并入的后续结论句
    if d["warranty"]:
        d["warranty"] = re.split(r"经检测|此车|结构", d["warranty"])[0].strip()

    # ---- 检测项目 ----
    hits = [g for g in CHECK_GROUPS if g in flat]
    d["check_total"] = len(CHECK_GROUPS)
    d["check_found"] = len(hits)
    d["check_items"] = sorted(set(hits))

    return d


def summary(d: dict) -> str:
    lines = [f"车况等级：{d.get('grade') or '未识别'}"]
    if d.get("conclusion"):
        lines.append(f"结论：{d['conclusion']}")
    if d.get("exclusions"):
        lines.append("排除项：" + "、".join(d["exclusions"]))
    info = []
    for k, label in [
        ("brand", "品牌"), ("model_code", "公告型号"), ("plate", "车牌"),
        ("mileage", "里程"), ("plate_date", "上牌"), ("level", "级别"),
        ("power", "马力"), ("drive", "驱动"), ("gear", "变速箱"),
        ("fuel", "燃料"), ("emission", "排放"),
    ]:
        if d.get(k):
            info.append(f"{label}={d[k]}")
    if info:
        lines.append("基本信息：" + "，".join(info))
    lines.append(f"检测项目：识别到 {d['check_found']}/{d['check_total']} 项")
    return "\n".join(lines)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("usage: report_parser.py <report.jpg>", file=sys.stderr)
        sys.exit(2)
    import json
    r = parse(sys.argv[1])
    r.pop("check_items", None)
    print(json.dumps(r, ensure_ascii=False, indent=2))
    print("\n--- 摘要 ---")
    print(summary(r))
