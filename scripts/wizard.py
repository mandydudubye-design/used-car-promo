#!/usr/bin/env python3
"""wizard.py — Skill 启动时的交互向导

按约定询问用户三件事：
  1. 车图 / 检测报告 / 检测详情图（小红书必填）在哪里
  2. 出什么类型（朋友圈海报 / 小红书套图 / 都要）
  3. 是否要更换二维码和联系方式

不更换 → 朋友圈海报右下角固定用会享福小程序码，旁边写「扫码查看更多二手车源」。
支持 --yes 一键全默认（素材放默认目录时用），支持 --dry-run 只出提示词。
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import brand  # noqa: E402
import config  # noqa: E402
import prompts  # noqa: E402
import size as size_lib  # noqa: E402
import styles  # noqa: E402
from size import parse_size  # noqa: E402

# 常见图片后缀
IMG_EXT = (".jpg", ".jpeg", ".png", ".webp", ".heic", ".bmp")

BANNER = """
╭──────────────────────────────────────────────╮
│  会享福二手车 · 单车宣传图生成                 │
│  车图 + 检测报告 → 朋友圈海报 / 小红书套图      │
╰──────────────────────────────────────────────╯
"""


# ---------------- 输入小工具 ----------------

def _ask(prompt: str, default: str = "") -> str:
    """问一句，允许直接回车取默认值。"""
    suffix = f"（回车＝{default}）" if default else ""
    try:
        ans = input(f"{prompt}{suffix}: ").strip()
    except (EOFError, KeyboardInterrupt):
        print()
        raise SystemExit("已取消")
    return ans or default


def _pick_scheme(current: str = "") -> str:
    """选配色方案：输编号或方案名都行，回车取默认。"""
    opts = brand.choices()
    print("\n配色方案（每套都是固定搭配好的，选一套就行）：")
    for i, (key, name, desc) in enumerate(opts, 1):
        mark = "（默认）" if key == brand.DEFAULT_SCHEME else ""
        print(f"  {i}) {name}{mark}")
        print(f"     {desc}")

    default_key = current or brand.DEFAULT_SCHEME
    default_no = next((str(i) for i, (k, _, _) in enumerate(opts, 1)
                       if k == default_key), "1")
    ans = _ask("选哪个配色", default_no).strip().lower()

    if ans.isdigit():
        idx = int(ans) - 1
        if 0 <= idx < len(opts):
            return opts[idx][0]
    for key, _, _ in opts:
        if ans == key:
            return key
    return default_key


def _pick_style(current: str = "") -> str:
    """选画面风格：决定构图、布光、调性、配色和**车辆视角**。

    这是「好看」的总开关 —— 同一张车图，选不同风格出来的质感完全不同。
    每套风格自带完整配色，不再额外问配色方案。

    ⚠️ 2026-12-25 用户反馈「海报风格需要能支持有几种来选择，现在只有一个」。
    查下来风格表里五套都在，但这里只列出了名字和一句话，
    用户看不出差别，回车就取了默认值，实际等于只有一种。
    现在把每套的「适合什么场景」和「强调色」都摆出来，选之前能判断。
    """
    opts = styles.choices()
    print("\n画面风格（决定构图、布光、调性、配色）：")
    for i, (key, name, desc) in enumerate(opts, 1):
        st = styles.STYLES.get(key, {})
        mark = "  ← 默认" if key == styles.DEFAULT_STYLE else ""
        print(f"\n  {i}) {name}{mark}")
        # desc 和 best_for 常是同一句话，重复时只印一遍
        best = (st.get("best_for") or "").strip()
        if best and best not in desc:
            print(f"     {desc}")
            print(f"     适合：{best}")
        else:
            print(f"     {desc}")
        if st.get("palette"):
            # 只取配色描述的第一句，太长看不出重点
            first = st["palette"].split("；")[0].rstrip("。")
            print(f"     配色：{first}")

    default_key = current or styles.DEFAULT_STYLE
    default_no = next((str(i) for i, (k, _, _) in enumerate(opts, 1)
                       if k == default_key), "1")
    ans = _ask("选哪个风格", default_no).strip().lower()
    if ans.isdigit():
        idx = int(ans) - 1
        if 0 <= idx < len(opts):
            return opts[idx][0]
    for key, _, _ in opts:
        if ans == key:
            return key
    return default_key


def _pick_engine(current: str = "") -> str:
    """选排版引擎：决定文字层怎么排上去。

    dreamina：PIL 按写死的坐标叠字，纯本地、一次跑完，但版式不能微调。
    ardot   ：把底图填进 Ardot 图层模板，版式在设计工具里排，可改可复用。
    两者的车图都来自即梦，差别只在「文字怎么落到图上」。
    """
    opts = [
        ("ardot", "Ardot 图层模板（默认）",
         "即梦只出纯底图，文字进设计稿图层：改文案不用重排坐标，"
         "版式在 Ardot 里改一次、所有车复用"),
        ("dreamina", "程序叠字（旧方案）",
         "出图后本地按写死坐标叠字，一次跑完最快；版式固定，挪一个标签就得改代码"),
    ]
    print("\n排版方式（车图都由即梦出，这里只决定文字怎么落上去）：")
    for i, (k, name, desc) in enumerate(opts, 1):
        print(f"  {i}) {name}")
        print(f"     {desc}")

    default_key = current or "ardot"
    default_no = next((str(i) for i, (k, _, _) in enumerate(opts, 1)
                       if k == default_key), "1")
    ans = _ask("选哪个", default_no).strip().lower()
    if ans.isdigit():
        idx = int(ans) - 1
        if 0 <= idx < len(opts):
            return opts[idx][0]
    for k, _, _ in opts:
        if ans == k:
            return k
    return default_key


def _ask_yes(prompt: str, default: bool = True) -> bool:
    """是/否。回车取默认。"""
    d = "Y/n" if default else "y/N"
    ans = _ask(f"{prompt} [{d}]", "").lower()
    if not ans:
        return default
    return ans in ("y", "yes", "是", "1", "对", "好", "要")


def _pick_size(current: str = "", kinds: str = "poster") -> str:
    """选尺寸：先问「发哪儿」（场景），再给该场景的具体尺寸。

    为什么不直接甩 1080×1920 让人自己算：
    用户关心的是「我要发朋友圈」，不是像素。所以先按场景收敛，
    每个场景第一个选项标 ★ 就是该平台的最佳尺寸，回车即用它。

    ★ 也支持用户直接报像素：输入「1080x1920」「1080×1350」「1080*1920」
      会被解析成自定义尺寸（见 parse_size），不再强制从选项里挑。
    """
    # 默认场景跟着输出类型走
    guess = "xhs" if ("xhs" in kinds and "poster" not in kinds) else "moments"
    cur = size_lib.get(current) if current else None
    if cur and cur["scene"]:
        guess = cur["scene"]

    scenes = size_lib.choices_for_wizard()
    print("\n发到哪儿？")
    for i, (sk, name, desc, rec) in enumerate(scenes, 1):
        mark = "（推荐）" if sk == guess else ""
        print(f"  {i}) {name}{mark} —— {desc}")
    print("  也可以直接输入尺寸，如 1080x1920")

    default_no = next((str(i) for i, (sk, _, _, _) in enumerate(scenes, 1)
                       if sk == guess), "1")
    ans = _ask("选哪个场景 / 直接填尺寸", default_no).strip().lower()

    # 用户直接给了像素：跳过场景，走自定义尺寸
    custom = parse_size(ans)
    if custom:
        return custom

    scene = guess
    if ans.isdigit():
        idx = int(ans) - 1
        if 0 <= idx < len(scenes):
            scene = scenes[idx][0]
    else:
        for sk, name, _, _ in scenes:
            if ans in (sk, name):
                scene = sk
                break

    # 该场景下的尺寸，第一个是推荐
    opts = size_lib.for_scene(scene)
    print(f"\n  {size_lib.SCENES[scene]['name']}的尺寸：")
    for i, (k, v) in enumerate(opts, 1):
        star = " ★推荐" if k == size_lib.recommend(scene) else ""
        print(f"   {i}) {v['name']}  {v['w']}×{v['h']}{star}")
        print(f"      {v['desc']}")
    print("      直接输入像素也行，如 1080x1920")

    default_pick = "1"
    if current:
        default_pick = next((str(i) for i, (k, _) in enumerate(opts, 1)
                             if k == current), "1")
    pick = _ask("用哪个尺寸", default_pick).strip().lower()
    custom = parse_size(pick)
    if custom:
        return custom
    if pick.isdigit():
        idx = int(pick) - 1
        if 0 <= idx < len(opts):
            return opts[idx][0]
    for k, _ in opts:
        if pick == k:
            return k
    return size_lib.recommend(scene)


# 自定义尺寸直接登记进 size_lib.SIZES（parse_size 里做的），
# 所以这里不需要额外缓存，size_lib.get() 就能取到。
def size_spec(key: str) -> dict:
    """取尺寸规格（含用户自定义）。给 main 用。"""
    return size_lib.get(key)


def _clean_path(p: str) -> str:
    """去掉用户从访达复制路径时带上的引号和空格，并展开 ~。"""
    p = (p or "").strip().strip("'\"“”‘’").strip()
    return os.path.expanduser(p)


def _check_image(p: str, what: str, required: bool = True) -> str:
    """校验图片路径存在且后缀像图片。返回清洗后的路径（可为空）。"""
    p = _clean_path(p)
    if not p:
        if required:
            raise SystemExit(f"缺少{what}路径")
        return ""
    if not os.path.exists(p):
        raise SystemExit(f"{what}不存在：{p}")
    if not p.lower().endswith(IMG_EXT):
        raise SystemExit(f"{what}不是图片文件（支持 {'/'.join(IMG_EXT)}）：{p}")
    return p


# ---------------- 主流程 ----------------

def run(defaults: dict | None = None, assume_yes: bool = False) -> dict:
    """走一遍问答，返回可直接交给 main 的参数 dict。

    defaults 里已有的键会被当作默认值（方便「上次的选择」复用）。
    assume_yes=True 时全部取默认值，不打扰用户。
    """
    d = dict(defaults or {})

    if not assume_yes:
        print(BANNER)

    # --- 1. 尺寸与场景 ---
    # 为什么排第一：尺寸决定画布比例，进而决定「文字安全带」有多高、
    # 主标题能占多宽。先定尺寸，后面的风格和排版才有依据。
    # 用户也可以直接报像素（1080×1920），不必从选项里挑。
    size_key = d.get("size", "")
    if assume_yes:
        size_key = size_key or size_lib.DEFAULT_SIZE
    else:
        print("【1/8】尺寸与场景")
        size_key = _pick_size(size_key, d.get("kinds", config.DEFAULT_KINDS))
        print(f"\n  → 画布「{size_lib.describe(size_key)}」")

    # --- 2. 车图 ---
    car = d.get("car", "")
    if assume_yes and car:
        car = _check_image(car, "车图")
    else:
        if not assume_yes:
            print("\n【2/8】素材")
        car = _check_image(
            _ask("车辆实拍图路径（可多张，英文逗号分隔）", car), "车图")

    # --- 2.5 车图基础处理 ---
    # 用户 2026-12-25 原话：「车图你好歹做个基础处理」。
    # 手机拍的原图普遍偏暗、发灰、偏色，直接喂给即梦，出图也是一层灰。
    # 这一步问一句就够 —— 默认 light（只调色不动构图），
    # 因为构图重排会改画面比例，有人不希望动。
    retouch = d.get("retouch", "light")
    # 车图是否再交给即梦出图（默认要）；--yes 走默认时也要有值
    car_gen = d.get("car_gen", "dreamina")
    if not assume_yes:
        print("\n【3/8】车图基础处理")
        print("  分两段：先本地调色，再交给即梦 Seedream 5.0 Flash 重画背景与光影。")
        print("  （Flash 在 2K 下免费；车本身不动，只换背景与光）")
        print("  1) 调色 + 即梦出图（构图不动）—— 推荐")
        print("  2) 调色 + 补留白 + 即梦出图（车偏一边时自动补齐标题与标签区）")
        print("  3) 只本地调色，不调即梦（省时间，背景保持原样）")
        _r = _ask("选哪个", "1")
        retouch = {"1": "light", "2": "full", "3": "light"}.get(_r, "light")
        # 第 3 项：本地调色但不调即梦
        car_gen = "none" if _r == "3" else "dreamina"

    # --- 3. 检测报告 ---
    report = d.get("report", "")
    if assume_yes and report:
        report = _check_image(report, "检测报告")
    else:
        report = _check_image(
            _ask("车辆检测报告长图路径", report), "检测报告")

    # --- 4. 检测详情图 ---
    detail = d.get("detail", "")
    if assume_yes:
        detail = _check_image(detail, "检测详情图", required=False)
    else:
        detail = _check_image(
            _ask("检测详情图路径（选填；小红书套图必填，回车跳过）", detail),
            "检测详情图", required=False)

    # --- 5. 输出类型 ---
    kinds = d.get("kinds", config.DEFAULT_KINDS)
    if not assume_yes:
        print("\n【4/8】输出类型")
        print("  1) 朋友圈海报（右下角带小程序码）")
        print("  2) 小红书套图（5 张，需检测详情图）")
        print("  3) 两种都要")
        choice = _ask("选哪个", "1")
        kinds = {"1": "poster", "2": "xhs", "3": "poster,xhs"}.get(
            choice, config.DEFAULT_KINDS)

    # 小红书必须有详情图
    if "xhs" in kinds and not detail:
        if assume_yes:
            print("提示：小红书套图需要检测详情图，本次跳过小红书", file=sys.stderr)
            kinds = "poster"
        else:
            print("\n小红书套图必须提供检测详情图（要展示检测情况）。")
            detail = _check_image(_ask("检测详情图路径"), "检测详情图")
            if not detail:
                raise SystemExit("没有检测详情图，无法出小红书套图")

    # --- 6. 画面风格（已含整套配色，不再单独问配色方案）---
    # 为什么合并：以前配色和风格分开问，但两者必须搭配才好看。
    # 现在每套风格自带一套完整自洽的配色（见 styles.py 的 palette 字段），
    # 用户只选一次，就不会选出「深色影棚 + 浅灰底」这种互相打架的组合。
    style = d.get("style", "")
    if assume_yes:
        style = style or styles.DEFAULT_STYLE
    else:
        print("\n【5/8】画面风格（已含整套配色）")
        style = _pick_style(style)
    # scheme 保留给 Ardot 图层模板与旧参数兼容，提示词不再用它
    scheme = d.get("scheme", "") or brand.DEFAULT_SCHEME

    # --- 7. 二维码与联系方式 ---
    qr_image = d.get("qr_image", config.DEFAULT_QR)
    qr_caption = d.get("qr_caption", config.DEFAULT_QR_CAPTION)
    contact_spec = d.get("contact", "")
    sales_qr = d.get("sales_qr", "")
    use_default_qr = True

    if not assume_yes and "poster" in kinds:
        print("\n【6/8】二维码与联系方式")
        print("  默认：海报右下角放「会享福二手车」官方小程序码，")
        print(f"        旁边写「{config.DEFAULT_QR_CAPTION}」")
        use_default_qr = _ask_yes("二维码和联系方式用默认的吗（不更换）", True)

    if not use_default_qr:
        # 换码
        new_qr = _ask("你自己的二维码图片路径（回车＝仍用小程序码）", "")
        if new_qr:
            qr_image = _check_image(new_qr, "二维码图片")
        new_cap = _ask("二维码旁的引导语", config.DEFAULT_QR_CAPTION)
        qr_caption = new_cap or config.DEFAULT_QR_CAPTION

        # 销售二维码：与小程序码并排放在同一张白卡里
        print("\n  要不要再加一个销售的个人二维码？")
        print("  两个码会并排放在右下角同一张白卡里，左边小程序码、右边销售码。")
        new_sales = _ask("销售二维码图片路径（回车＝不加）", "")
        if new_sales:
            sales_qr = _check_image(new_sales, "销售二维码")

        # 联系方式：三档
        # 注意「联系销售 · 询价」是固定文案，不能当成联系人名塞进 who，
        # 否则提示词里会出现「联系销售 · 询价　联系销售 · 询价」的重复。
        print("\n  二维码上方加什么字？")
        print("  1) 只写「联系销售 · 询价」（不暴露手机号，推荐）")
        print("  2) 写具体联系人/电话/微信")
        print("  3) 什么都不加，只有二维码和引导语")
        pick = _ask("选哪个", "1").strip()

        if pick == "1":
            # 用一个占位标记表示「有销售信息，但只放固定文案」
            contact_spec = "联系销售"
        elif pick == "2":
            who = _ask("联系人（可空）", "")
            tel = _ask("手机号（可空）", "")
            wx = _ask("微信号（可空）", "")
            if who or tel or wx:
                contact_spec = ":".join([who, tel, wx])
            else:
                print("  三项都没填，只保留二维码")
                contact_spec = ""
        else:
            contact_spec = ""
    elif not assume_yes and contact_spec:
        if not _ask_yes(f"保留已传的联系方式（{contact_spec}）", True):
            contact_spec = ""

    # --- 6. 排版引擎 ---
    engine = d.get("engine", "dreamina")
    if assume_yes:
        engine = engine or "dreamina"
    else:
        print("\n【7/8】排版方式")
        engine = _pick_engine(engine)

    # --- 7. 确认 ---
    params = {
        "car": car,
        "report": report,
        "detail": detail,
        "kinds": kinds,
        "qr_image": qr_image,
        "qr_caption": qr_caption,
        "sales_qr": sales_qr,
        "contact": contact_spec,
        "scheme": scheme,
        "style": style,
        "retouch": retouch,
        "car_gen": car_gen,
        "size": size_key,
        "engine": engine,
        "model": d.get("model", ""),
        "resolution": d.get("resolution", ""),
        "out": d.get("out", config.DEFAULT_OUT),
        "dry_run": d.get("dry_run", False),
    }

    if not assume_yes:
        sp = size_lib.get(size_key)
        print("\n【8/8】确认")
        print(f"  车图      {params['car']}")
        _rt = {"none": "不处理（原图直传）",
               "light": "只调色（白平衡/色阶/对比/锐化）",
               "full": "调色 + 补留白"}.get(params.get("retouch", ""), "")
        print(f"  车图处理  {_rt}")
        print(f"  检测报告  {params['report']}")
        print(f"  检测详情  {params['detail'] or '（未提供）'}")
        print(f"  输出      {params['kinds']}")
        print(f"  画面风格  {styles.STYLES.get(style, {}).get('name', style)}")
        print(f"  尺寸      {sp['name']}  {sp['w']}×{sp['h']}")
        print(f"            （即梦按 {sp['dreamina_ratio']} 出图，程序裁到目标尺寸）")
        print(f"  车图出图  {'即梦 ' + prompts.model_name(prompts.CAR_MODEL) if car_gen == 'dreamina' else '跳过（仅本地调色）'}")
        print(f"  海报排版  {'Ardot 图层模板' if engine == 'ardot' else '程序叠字'}")
        if "poster" in kinds:
            qr_name = os.path.basename(params["qr_image"] or "")
            print(f"  二维码    {qr_name or '按联系方式生成'}")
            if params.get("sales_qr"):
                print(f"  销售码    {os.path.basename(params['sales_qr'])}")
            print(f"  引导语    {params['qr_caption']}")
        print(f"  联系文案  {params['contact'] or '（只有二维码）'}")
        if not _ask_yes("\n开始生成吗", True):
            raise SystemExit("已取消")

    return params


def main() -> int:
    import argparse
    ap = argparse.ArgumentParser(description="二手车宣传图 · 交互向导")
    ap.add_argument("--yes", action="store_true", help="全默认，不提问")
    ap.add_argument("--car")
    ap.add_argument("--report")
    ap.add_argument("--detail")
    ap.add_argument("--kinds")
    ap.add_argument("--contact")
    ap.add_argument("--qr-image")
    ap.add_argument("--size")
    ap.add_argument("--style")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    d = {k: v for k, v in {
        "car": a.car, "report": a.report, "detail": a.detail,
        "kinds": a.kinds, "contact": a.contact, "qr_image": a.qr_image,
        "size": a.size, "style": a.style, "dry_run": a.dry_run,
    }.items() if v}
    print(run(d, assume_yes=a.yes))
    return 0


if __name__ == "__main__":
    sys.exit(main())
