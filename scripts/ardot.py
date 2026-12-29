#!/usr/bin/env python3
"""ardot.py — 把 Ardot 设计稿当成「可编辑模板」，按车辆数据填充并导出

为什么要有这条路：
即梦出的底图是「照片」，文字层用 PIL 叠上去是位图，改一个字就得重排整块坐标。
Ardot 出的是**真图层**——标题、里程、标签、二维码各是一个节点，
改内容只改节点的 characters，位置和样式不动，导出即成品。

两条路的分工：
  方案 A（即梦生图 + PIL 叠字）：只写提示词，字在程序里算坐标，快但版式硬。
  方案 B（Ardot 图层模板）：版式在设计工具里排一次，之后所有车复用。

────────────────────────────────────────────────────────
Ardot 实测结论（2026-12-24，都是踩过的坑，别再试）
────────────────────────────────────────────────────────
1. **没有 image 节点类型**。图片只能作为 FRAME/RECTANGLE 的 IMAGE fill。
   所以模板里必须先有一个「底图框」，即梦出图后把它填进去。
2. batch_edit 脚本**必须用 const/let 声明变量**，直接 `bg=I(...)` 报
   "Undeclared identifier 'bg'"。
3. 只支持 `for (const x of arr)`，**不支持** `for (let i=0;i<n;i++)`，
   也不支持 forEach/map（报 "Only 'for (... of ...)' loops are supported"）。
4. color 必须 0-1 归一化 {r,g,b}，不能传十六进制，不能传 0-255。
5. batch_edit 里 **不能定义函数**（walk/apply 这种会报 "Unknown operation"）。
   所以模板填充不能靠脚本遍历——改为**固定节点 ID 映射表**，一次性 Update。
6. 填图两步走：register_assets 拿 uploadUrl → curl PUT 上传 →
   upload_images 用 downloadUrl 填到节点。

────────────────────────────────────────────────────────
模板版式（已实测，1080×1350）
────────────────────────────────────────────────────────
底图铺满全画布，上下各压一条渐变蒙版，文字只活在顶部安全带和底部安全带里。
这样即梦出图怎么构图都不会压字——这是这套模板最大的价值。

  顶部：品牌名 / 车况徽章 / 主标题 / 副标题 / 分隔线
  底部：里程 + 参数 / 四个标签 / 保障行 / 免责 / 联系 + 二维码
"""
from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import brand  # noqa: E402
import typemap  # noqa: E402

# 朋友圈海报模板（已改造为占位符版）
POSTER_FILE = "https://ardot.tencent.com/file/761353813402599"
POSTER_FRAME = "2:1"

# ════════════════════════════════════════════════════════════
# 模板字号规格（2026-12-24 优化）
# ════════════════════════════════════════════════════════════
# 用户认可的是 761353813402599 这套**布局方案**（顶部安全带 + 底部安全带、
# 文字不进车区），明确要求「方案你就别改了」。
# 但实测它有三个可量化的问题，这次只调这三处，结构一个像素不动：
#
#   1. 主标题 96px，只占画面宽 36.9%  —— 提示词要的是六成以上
#      96px -> 161px（占 61.8%），层级才真正成立
#
#   2. 字号阶梯 38/34/30/28/28/28 差 2~4px，肉眼分不出
#      拉开成 161/52/84/30/26/24，主标题与标签差 6.2 倍
#
#   3. 保障行 30px 宽 432px = 40%，比主标题还宽 —— 抢了主标题的焦点
#      收窄文案到「90 天回购保障」（202px = 18.7%），长文案留给免责小字
#
# 下面这张表是模板的**权威字号规格**。改版式在 Ardot 里改，改字号改这里。
# 坐标是 1080×1350 画布下的绝对像素，与设计稿一一对应。
TEMPLATE_TYPE_SPEC = {
    # ⚠️ 2026-12-28 重排（用户反馈「排版是乱的」）
    # 版式分三段：顶部安全带（40~330）/ 车辆区（330~1070，不放任何文字）/ 底部信息板（1080~1340）
    # 每个文本框高度 >= 字号×1.5，否则文字会溢出压到相邻行。
    "2:2":  (26, "medium",   64,   48, "品牌名「会享福二手车」"),
    "2:5":  (88, "black",    72,  116, "主标题「时代祥菱」，占画面约六成"),
    "2:6":  (28, "medium",   74,  256, "副标题「提车即干活」"),
    "2:8":  (44, "black",    64, 1098, "里程数字「8.15万公里」"),
    "2:9":  (19, "regular",  64, 1168, "参数两行（上牌 / 燃料）"),
    "2:18": (19, "medium",   64, 1260, "保障行"),
    "2:19": (24, "regular",  64, 1256, "免责小字"),
    "2:22": (14, "medium",  872, 1226, "扫码引导语，单行不折行"),
    "44:3": (40, "black",   392, 1102, "价格「8.5万起」，强调色"),
    "44:4": (19, "regular", 540, 1224, "排放·马力·驱动尾行"),
    # 标签内部文字（四个标签 frame 等宽等距，字号统一）
    "2:11": (26, "medium", None, None, "标签文字"),
    "2:13": (26, "medium", None, None, "标签文字"),
    "2:15": (26, "medium", None, None, "标签文字"),
    "2:17": (26, "medium", None, None, "标签文字"),
    "2:4":  (28, "medium", None, None, "徽章文字「A 级车况」"),
}


def template_script() -> list[str]:
    """生成「把模板字号刷成优化规格」的 Ardot batch_edit 操作列表。

    ⚠️ 2026-12-25 按 Ardot 1.0.1 插件文档修正了四处，旧写法会直接报错：

      1. **不能写 `//` 注释行** —— 每一行必须是单个操作调用，注释会被当语法错误
      2. **不能写 `;` 结尾** —— 操作列表不是普通语句块
      3. `fill` 现在**可以直接传十六进制**（"#FFFFFF"），
         不必再手工换算成 0-1 归一化 {r,g,b}（换算函数保留，做兼容）
      4. 每次 batch_edit **最多 25 个操作**，超过要分批

    字体用 Noto Sans SC（Ardot 侧真实可用），不用 PingFang SC
    —— 后者在 Ardot 里不存在，会被静默替换成别的字体。
    """
    ops = []
    for node_id, (size, weight, x, y, note) in TEMPLATE_TYPE_SPEC.items():
        style = {"black": "Heavy", "medium": "Medium",
                 "regular": "Regular"}[weight]
        props = [f'fontSize: {size}',
                 f'fontName: {{family: "Noto Sans SC", style: "{style}"}}']
        if x is not None:
            props.append(f"x: {x}")
        if y is not None:
            props.append(f"y: {y}")
        ops.append(f'U("{node_id}", {{ {", ".join(props)} }})')
    return ops


# ---- 版式分区（1080×1350）----
# 顶部安全带 40~330   : 品牌名 / 车况徽章 / 主标题 / 副标题 / 分隔线
# 车辆区     330~1070 : 只放车，不放任何文字
# 底部信息板 1080~1340: 里程 / 价格 / 参数 / 保障 / 二维码
LAYOUT_BANDS = {
    "top": (40, 330),
    "vehicle": (330, 1070),
    "footer": (1080, 1340),
}

# 底部信息区的渐变蒙版（2026-12-28 用户要求：不要实心黑块，用渐变更自然）
# 顶部完全透明 → 向下逐渐加深，文字区(1098+)必须压到亮度 <95 才能保证白字可读。
# 面板 y=900 起、高 450，覆盖到底边；文字区实测亮度 15~91，达标。
FOOTER_GRADIENT = {
    "y": 900,
    "height": 450,
    "stops": [(0.00, 0.00), (0.10, 0.34), (0.22, 0.70),
              (0.36, 0.90), (0.55, 0.96), (1.00, 0.98)],
    "color": (0.035, 0.045, 0.06),
}


def footer_gradient_fill() -> str:
    """生成底部信息区渐变 fills（Ardot 的 GRADIENT_LINEAR 写法）。"""
    g = FOOTER_GRADIENT
    r, gg, b = g["color"]
    parts = ", ".join(
        f'{{color:{{r:{r},g:{gg},b:{b},a:{a:.3f}}},position:{p:.3f},boundVariables:{{}}}}'
        for p, a in g["stops"]
    )
    return (f'[{{type:"GRADIENT_LINEAR",gradientStops:[{parts}],'
            'gradientTransform:[[0,1,0],[-1,0,1]],'
            'opacity:1,visible:true,blendMode:"NORMAL"}]')


# ---- 模板节点 ID → 取值键（已实测确认） ----
# 改版式要在 Ardot 里改，这张表跟着设计稿走。
NODE_MAP = {
    "2:4":  "GRADE_BADGE",    # 徽章文字「A 级车况」
    "2:5":  "TAGLINE_MAIN",   # 主标题 96px
    "2:6":  "TAGLINE_SUB",    # 副标题 38px 红
    "2:8":  "MILEAGE",        # 里程 68px
    "2:9":  "SPECS",          # 参数两行 28px
    "2:11": "TAG_1",
    "2:13": "TAG_2",
    "2:15": "TAG_3",
    "2:17": "TAG_4",
    "2:18": "WARRANTY",       # 保障行
    "2:19": "NOTE",           # 免责小字
    "2:22": "QR_CAPTION",     # 扫码引导语（小程序码）
    # 2026-12-25 新增节点（模板里已插入）
    "44:3": "PRICE",          # 价格，强调色大字
    "44:4": "SPECS_2",        # 排放 · 马力 · 驱动
}

# ════════════════════════════════════════════════════════════
# 双码排版（2026-12-25 用户要求）
# ════════════════════════════════════════════════════════════
# 用户原话：「右下角需要支持能放两个码，一个小程序二维码是固定的，
#            另外一个是销售联系方式二维码，你要预留出排版」
#
# 所以模板右下角要能同时放两个码：
#   码 1（固定）：会享福小程序码 + 「扫码查看更多二手车源」
#   码 2（可选）：销售联系方式二维码 + 「联系销售 · 询价」
#
# 两个码左右并排，等宽等高，中间留 32px 间隙。
# 没有销售码时，码 1 居中占满，不留空位（避免右边一块秃白）。
#
# 坐标基于 1080×1350 画板、右下角安全区（y 约 1120~1290）。
QR_CARD_SIZE = 132          # 每个码的卡片边长
QR_GAP = 32                 # 两码之间的间隙
QR_RIGHT_PAD = 64           # 距画板右边缘
QR_TOP = 1132               # 卡片顶部 y
QR_CAPTION_GAP = 12         # 卡片底到引导语的间距
# 模板里已经摆好的两个码卡节点（保持与设计稿一致）
QR_NODE_1 = "2:20"          # 会享福小程序码（固定）
QR_NODE_2 = "44:6"          # 销售联系方式二维码（可选）

# 模板里现有的码卡节点（只有一个位，第二个码运行时动态插入）
QR_NODE_1 = "2:20"
QR_CAPTION_1 = "2:22"
QR_CAPTION_2 = "2:23"       # 复用为第二个码的引导语


def qr_layout(has_sales_qr: bool, canvas_w: int = 1080) -> list[dict]:
    """算出右下角每个码的位置与引导语。

    返回 [{key, x, y, size, caption, caption_y}]，按从左到右排列。
    has_sales_qr=False 时只有一个码，居中偏右放，不留空位。
    """
    if not has_sales_qr:
        size = QR_CARD_SIZE + 8       # 单个码可以略大一点
        x = canvas_w - QR_RIGHT_PAD - size
        return [{
            "key": "mini", "x": x, "y": QR_TOP, "size": size,
            "caption": "扫码查看更多二手车源",
            "caption_y": QR_TOP + size + QR_CAPTION_GAP,
        }]

    total = QR_CARD_SIZE * 2 + QR_GAP
    x0 = canvas_w - QR_RIGHT_PAD - total
    return [
        {
            "key": "mini", "x": x0, "y": QR_TOP, "size": QR_CARD_SIZE,
            "caption": "扫码看车源",
            "caption_y": QR_TOP + QR_CARD_SIZE + QR_CAPTION_GAP,
        },
        {
            "key": "sales", "x": x0 + QR_CARD_SIZE + QR_GAP,
            "y": QR_TOP, "size": QR_CARD_SIZE,
            "caption": "联系销售 · 询价",
            "caption_y": QR_TOP + QR_CARD_SIZE + QR_CAPTION_GAP,
        },
    ]


# 底图节点与渐变蒙版节点（填图时用）
BG_NODE = "44:1"
SCRIM_NODE = "44:2"

# 模板里保留的占位符（给人在 Ardot 里看，方便核对）
PLACEHOLDERS = {
    "{{TAGLINE_MAIN}}": "主标题，tagline 的 · 之前",
    "{{TAGLINE_SUB}}":  "副标题，tagline 的 · 之后",
    "{{GRADE}}":        "车况等级，如 A",
    "{{MILEAGE}}":      "里程，如 8.15万公里",
    "{{SPEC_1}}":       "参数第一行，如 上牌 2023-07",
    "{{SPEC_2}}":       "参数第二行，如 燃料 CNG 天然气",
    "{{TAG_1}}":        "排除项 1",
    "{{TAG_2}}":        "排除项 2",
    "{{TAG_3}}":        "排除项 3",
    "{{TAG_4}}":        "排除项 4",
    "{{WARRANTY}}":     "保障文案",
    "{{NOTE}}":         "合规免责小字",
    "{{QR_CAPTION}}":   "二维码引导语",
    "{{CONTACT}}":      "联系文案",
}


def to_color(hex_str: str) -> dict:
    """十六进制 → Ardot 要求的 0-1 归一化颜色对象。

    Ardot 只认 {r,g,b} 且每个分量在 0-1 之间。
    传 0-255 报 "number must be <= 1"，传 "#RRGGBB" 被类型检查拒绝。
    """
    h = (hex_str or "#FFFFFF").lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    return {
        "r": round(int(h[0:2], 16) / 255.0, 2),
        "g": round(int(h[2:4], 16) / 255.0, 2),
        "b": round(int(h[4:6], 16) / 255.0, 2),
    }


def build_values(car: dict, contact: dict | None = None,
                 note: str | None = None,
                 qr_caption: str = "扫码查看更多二手车源") -> dict:
    """把车辆数据映射成节点取值。键与 NODE_MAP 的值一致。

    ⚠️ 2026-12-25 修了两个 bug，别再改回去：

    1. 主标题曾经取 `tagline.split("·")[0]`，而 tagline 的首段是车况等级
       （「A 级车况 · 提车即干活」），于是主标题变成「A 级车况」——
       这正是用户明确纠正过的错误。现在改走 hierarchy.resolve()，
       与提示词、PIL 叠字、字号校验共用同一份优先级定义。
       修前：TAGLINE_MAIN = 'A 级车况'
       修后：TAGLINE_MAIN = '时代祥菱'

    2. 里程曾经读 `specs.get("里程")`，但 specs 是 [(名, 值)] 列表里
       没有「里程」这个键（里程是 car["mileage"]），结果永远是空字符串。
       模板里里程是最大数字之一，空了整张图就塌了。
    """
    contact = contact or {}

    # 主/副标题一律从 hierarchy 取，不自己拆 tagline
    try:
        import hierarchy as _h
        _r = _h.resolve(car)
        main = _r["L1"]["text"]
        sub = _r["L2"]["text"]
        grade_text = _r["L3"].get("grade_text") or "车况"
        mileage = _r["L3"].get("mileage") or ""
        tags = list(_r["L4"].get("tags") or [])
        warranty = _r["L4"].get("warranty") or ""
    except Exception:
        # hierarchy 不可用时退回旧逻辑，但要保证主标题不含车况等级
        grade = car.get("grade", "") or ""
        tagline = car.get("tagline", "") or ""
        segs = [s.strip() for s in tagline.split("·")
                if s.strip() and not s.strip().startswith(f"{grade} 级")]
        main = (car.get("brand") or (segs[0] if segs else ""))
        sub = segs[1] if len(segs) > 1 else ""
        grade_text = f"{grade} 级车况" if grade else "车况"
        mileage = car.get("mileage") or ""
        tags = (car.get("exclusions") or [])[:4]
        warranty = car.get("warranty", "") or ""

    specs = dict(car.get("specs") or [])
    # ⚠️ 2026-12-25 用户反馈：「很多关键信息没有展示」。
    # 原来只取 2 行（模板只有两行位），「国六 / 122马力 / 4×2」全被截掉，
    # 买家最关心的排放和马力反而看不到。
    # 现在拆两段：SPECS 放上牌+燃料（模板原位两行），
    # SPECS_2 放排放+马力+驱动（单独一行小字）。
    line1 = [f"上牌 {specs['上牌']}"] if specs.get("上牌") else []
    line2 = [f"燃料 {specs['燃料']}"] if specs.get("燃料") else []
    spec_text = "\n".join(line1 + line2)

    tail = []
    for k in ("排放", "马力", "驱动"):
        if specs.get(k):
            tail.append(str(specs[k]).replace("排放", "").strip())
    spec_tail = " · ".join([t for t in tail if t])

    cl = [contact.get(k) for k in ("name", "phone", "wechat") if contact.get(k)]
    contact_text = " · ".join(cl) if cl else ""

    # 双码：有没有销售码决定右下角排几个
    has_sales = bool((contact or {}).get("sales_qr"))

    vals = {
        "GRADE_BADGE": grade_text,
        "TAGLINE_MAIN": main,
        "TAGLINE_SUB": sub,
        "MILEAGE": mileage,
        "SPECS": spec_text,
        "SPECS_2": spec_tail,
        "PRICE": (car.get("price") or "").strip(),
        "CONDITION": (car.get("condition") or "").strip(),
        "WARRANTY": warranty,
        "NOTE": note or "检测依据 GB7258-2017 · 以门店书面协议为准",
        "QR_CAPTION": qr_caption or "扫码查看更多二手车源",
        "QR_CAPTION_2": "联系销售 · 询价" if has_sales else "",
        "HAS_SALES_QR": "1" if has_sales else "",
        "CONTACT": contact_text,
    }
    tags = tags[:4]
    for i in range(1, 5):
        vals[f"TAG_{i}"] = tags[i - 1] if len(tags) >= i else ""
    return vals


def _js(v: str) -> str:
    """转成 JS 字符串字面量。中文用 json.dumps 保证转义正确。"""
    return json.dumps(v, ensure_ascii=False)


def build_fill_ops(values: dict) -> list[str]:
    """生成 batch_edit 操作列表：按固定节点 ID 把文字填进去。

    为什么不用遍历：模板只有一个，改版式时改 NODE_MAP 就行，
    写死节点 ID 比和 Ardot 的脚本语法较劲可靠得多。

    空值必须**显式写空字符串**，否则模板会留着上一次那台车的旧文字。
    """
    ops = []
    for nid, key in NODE_MAP.items():
        v = values.get(key, "") or ""
        ops.append(f'U("{nid}", {{content: {_js(v)}}})')
    return ops


def measure_bands(bg_path: str, band_top: float, band_bottom: float) -> dict:
    """量底图三条安全带的平均亮度。蒙版强度靠它决定。

    ⚠️ 2026-12-25 用户反馈：「海报的配色还有文字都不清晰」。
    实测坐实了：副标题区底色 #676064（亮度 98.5）、
    里程区 #8B7975（亮度 125.9），白字压上去基本看不清。

    根因不是蒙版写错了，是**蒙版强度写死了**：
    固定 7 档透明度（0.9 / 0.55 / 0 / ... ），但每个风格的背景亮度差很多
    （物流园区风天空是工业蓝，展厅风是暖白木饰）。
    同一套蒙版压深底图刚好，压浅底图就不够。

    所以先量再压：底图越亮，蒙版越重。
    """
    from PIL import Image
    import numpy as np

    a = np.asarray(Image.open(bg_path).convert("RGB"), dtype=np.float32)
    H = a.shape[0]
    lum = a.mean(axis=2)

    def band(y0, y1):
        lo, hi = int(H * y0), max(int(H * y1), int(H * y0) + 1)
        return float(lum[lo:hi].mean())

    return {
        "top": band(0.0, band_top),
        "mid": band(band_top, band_bottom),
        "bottom": band(band_bottom, 1.0),
    }


def _scrim_alpha(lum: float, target: float = 55.0, floor: float = 0.35,
                 ceil: float = 0.98) -> float:
    """按底色亮度反推需要多少黑色才能把亮度压到 target。

    黑色蒙版后亮度 ≈ lum * (1 - alpha)，所以 alpha = 1 - target/lum。
    再加下限保护：浅底至少要压 0.35，否则白字发灰。
    """
    if lum <= target:
        return floor            # 底本来就够暗，保底压一点防止局部亮点
    need = 1.0 - target / lum
    return max(floor, min(ceil, need))


def build_scrim_ops(bg_path: str | None = None,
                    band_top: float = 0.30,
                    band_bottom: float = 0.76) -> list[str]:
    """上下渐变蒙版。强度按底图实测亮度自适应。

    bg_path 为 None 时退回旧的一组固定值（兼容没有底图的调用）。

    蒙版分布（沿用模板的安全带划分）：
      顶部 0~band_top      压暗，放品牌名 / 主标题 / 副标题
      中段 band_top~bottom 完全透明，让车完整露出来
      底部 band_bottom~1.0 压暗，放里程 / 参数 / 标签 / 二维码
    """
    if bg_path:
        b = measure_bands(bg_path, band_top, band_bottom)
        a_top = _scrim_alpha(b["top"])
        a_bot = _scrim_alpha(b["bottom"])
    else:
        a_top, a_bot = 0.90, 0.97

    # 渐隐过渡：顶带在 band_top 处淡到 0，底带在 band_bottom 处淡入
    t0 = max(0.0, band_top - 0.10)
    t1 = band_top
    b0 = band_bottom
    b1 = min(1.0, band_bottom + 0.12)

    stops = [
        (0.00, a_top),
        (t0,   a_top * 0.62),
        (t1,   0.00),
        (b0,   0.00),
        (b0 + (b1 - b0) * 0.45, a_bot * 0.78),
        (b1,   a_bot),
        (1.00, min(1.0, a_bot * 1.03)),
    ]
    parts = []
    for pos, a in stops:
        parts.append(
            f'{{color: {{r: 0.05, g: 0.05, b: 0.06, a: {a:.3f}}}, '
            f'position: {pos:.3f}, boundVariables: {{}}}}'
        )
    grad = (
        f'[{{type: "GRADIENT_LINEAR", gradientStops: [{", ".join(parts)}], '
        'gradientTransform: [[0, 1, 0], [-1, 0, 1]], '
        'opacity: 1, visible: true, blendMode: "NORMAL"}]'
    )
    return [f'U("{SCRIM_NODE}", {{fills: {grad}}})']


# Ardot 每次 batch_edit 的操作上限（插件文档硬限制）
MAX_OPS_PER_CALL = 25


def full_script(values: dict, repaint_scrim: bool = True,
                bg_path: str | None = None,
                band_top: float = 0.30,
                band_bottom: float = 0.76) -> list[str]:
    """完整操作列表 = 蒙版重压 + 文字填充。

    14 个操作（1 蒙版 + 13 文字）在 25 上限之内，一次能发完。
    以后节点变多超过 25 时，chunk_ops() 会自动分批。
    """
    ops = list(build_fill_ops(values))
    if repaint_scrim:
        ops = list(build_scrim_ops(bg_path, band_top, band_bottom)) + ops
    return ops


def chunk_ops(ops: list[str], size: int = MAX_OPS_PER_CALL) -> list[list[str]]:
    """把操作列表切成每批不超过 size 个，交给多次 batch_edit。

    超过 25 个一次性发，Ardot 会截断或报错，所以必须分批。
    """
    return [ops[i:i + size] for i in range(0, len(ops), size)]


def export_plan(values: dict, raw_path: str,
                file_url: str | None = None,
                band_top: float = 0.30,
                band_bottom: float = 0.76) -> dict:
    """输出「Ardot 排版作业单」，交给 MCP 执行。

    为什么是作业单而不是直接跑：
    Ardot 只有 MCP 通道，普通 Python 进程连不上。
    所以这里产出结构化作业单，由 agent 按 steps 逐步调用 MCP，最后拿到 PNG。

    ⚠️ 2026-12-25 按插件文档修正：
      · 操作列表不再是带注释的脚本文本，而是**纯操作数组**
      · 每次 batch_edit 最多 25 个操作，超过自动分批（batches）
      · fill 可直接传十六进制，不再强制 0-1 换算

    返回：
      {
        "file": 设计稿地址, "frame": 画板 ID,
        "bg_node": 底图节点, "scrim_node": 蒙版节点,
        "batches": [[操作...], [...]],   # 每批 ≤25 个
        "steps": 人类/agent 可读的执行步骤,
        "local_raw": 底图本地路径,
      }
    """
    ops = full_script(values, repaint_scrim=True, bg_path=raw_path,
                      band_top=band_top, band_bottom=band_bottom)
    batches = chunk_ops(ops)
    return {
        "file": file_url or POSTER_FILE,
        "frame": POSTER_FRAME,
        "bg_node": BG_NODE,
        "scrim_node": SCRIM_NODE,
        "ops_count": len(ops),
        "batches": batches,
        "local_raw": raw_path,
        "steps": [
            "1. 确认 Ardot MCP 已授权，并 open_design 打开上面的 file",
            "2. 上传底图拿 downloadUrl（本地图片需要先转成远程可访问 URL）",
            f"3. 填图：把底图写到节点 {BG_NODE} 的 image fill",
            f"4. batch_edit 执行文字填充（共 {len(ops)} 个操作，"
            f"分 {len(batches)} 批，每批 ≤{MAX_OPS_PER_CALL}）",
            f"5. export_nodes 导出画板 {POSTER_FRAME}（png, scale=2）",
            "6. 下载导出 URL → 成品 PNG",
        ],
    }


def describe_template() -> str:
    """给人看的模板说明。"""
    lines = [
        "Ardot 海报模板（朋友圈 1080×1350）",
        f"文件：{POSTER_FILE}",
        f"画板：{POSTER_FRAME}",
        "",
        "版式：底图铺满 + 上下渐变蒙版，文字只活在顶部/底部安全带",
        "",
        "节点 → 占位符对照：",
    ]
    ph_for = {
        "GRADE_BADGE": "{{GRADE}} 级车况", "TAGLINE_MAIN": "{{TAGLINE_MAIN}}",
        "TAGLINE_SUB": "{{TAGLINE_SUB}}", "MILEAGE": "{{MILEAGE}}",
        "SPECS": "{{SPEC_1}}\\n{{SPEC_2}}", "WARRANTY": "{{WARRANTY}}",
        "NOTE": "{{NOTE}}", "QR_CAPTION": "{{QR_CAPTION}}",
        "CONTACT": "{{CONTACT}}",
    }
    for nid, key in NODE_MAP.items():
        ph = ph_for.get(key, f"{{{{{key}}}}}")
        lines.append(f"  {nid:6s} {key:14s} ← {ph}")
    lines += [
        "",
        f"底图节点：{BG_NODE}（即梦出图填这里）",
        f"蒙版节点：{SCRIM_NODE}（压暗上下，保证文字可读）",
        "",
        "用法：",
        "  1) 即梦出底图 → 上传到 Ardot → 填进 " + BG_NODE,
        "  2) full_script(车辆数据) → batch_edit 执行",
        "  3) export_nodes 导出 PNG",
    ]
    return "\n".join(lines)


if __name__ == "__main__":
    print(describe_template())
    print("\n--- 填充脚本示例 ---")
    demo = {
        "tagline": "A 级车况 · 提车即干活", "grade": "A",
        "specs": [("里程", "8.15万公里"), ("上牌", "2023-07"),
                  ("燃料", "CNG 天然气")],
        "exclusions": ["非事故车", "非水泡车", "非火烧车", "排除调表"],
        "warranty": "90 天回购保障 · 激活可享终身",
    }
    ops = full_script(build_values(demo, {"name": "联系销售 · 询价"}),
                      repaint_scrim=False)
    print(f"操作数：{len(ops)}（上限 {MAX_OPS_PER_CALL}）")
    for line in ops:
        print(" ", line)


# ════════════════════════════════════════════════════════════
# 安全带自动推导（2026-12-25 新增）
# ════════════════════════════════════════════════════════════
# 为什么需要：蒙版的 band_top / band_bottom 以前是写死的 0.30 / 0.76，
# 但模板里的文字实际分布是 4.7%~96% —— 车况结论在 31.9%、里程在 67%，
# 全落在「透明区」里，白字压在亮度 198 的底上，根本看不清。
#
# 所以不能再写死，必须**从模板实际文字位置反推**：
#   · 顶部文字 = y 在上半部分的节点
#   · 底部文字 = y 在下半部分的节点
#   · band_top   = 顶部文字的下沿（再留一点余量）
#   · band_bottom = 底部文字的上沿（再留一点余量）
# 这样蒙版必然覆盖所有文字，中段留白给车。
#
# 车露出来的区域就是 band_top ~ band_bottom。

def bands_from_nodes(nodes: list[dict], canvas_h: int = 1350) -> tuple[float, float]:
    """从模板文字节点的 y 位置反推安全带。

    nodes: [{y, height, name}] —— 只传文字类节点，别传底图/蒙版。
    返回 (band_top, band_bottom)，都是 0~1 的比例。

    兜底：节点太少或分布异常时返回 (0.30, 0.76)（旧值）。
    """
    if not nodes or canvas_h <= 0:
        return 0.30, 0.76

    tops, bots = [], []
    for n in nodes:
        y = n.get("y")
        h = n.get("height")
        if not isinstance(y, (int, float)):
            continue
        if not isinstance(h, (int, float)) or h <= 0:
            h = 40
        y0 = y / canvas_h
        y1 = (y + h) / canvas_h
        # 中线以上算顶部，以下算底部
        mid = (y0 + y1) / 2
        (tops if mid < 0.5 else bots).append((y0, y1))

    if not tops or not bots:
        return 0.30, 0.76

    band_top = max(t[1] for t in tops) + 0.02     # 顶部文字下沿 + 余量
    band_bottom = min(b[0] for b in bots) - 0.02  # 底部文字上沿 - 余量

    # 合理范围保护：车区不能太窄
    band_top = max(0.05, min(0.55, band_top))
    band_bottom = max(band_top + 0.10, min(0.95, band_bottom))
    return round(band_top, 3), round(band_bottom, 3)
