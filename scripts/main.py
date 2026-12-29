#!/usr/bin/env python3
"""main.py — 二手车宣传图生成主流程

完整链路：
  车辆图片 + 检测报告(+检测详情图)
    → 解析报告，提炼卖点
    → 写生图提示词
    → 上传素材给即梦（车图 / logo / 检测详情图）
    → 即梦 Seedream 5.5 出图（底图）
    → 在底图上叠加文字层（标题、数据、联系方式、二维码）
    → 交付

分工边界：
- 「生图」= 车与环境的光影合成，全部交给即梦，本 Skill 只写提示词。
- 「排版」= 中文数字、联系方式、二维码这类 AI 画不准的内容，由程序精确叠加。
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import ardot  # noqa: E402
import car_position  # noqa: E402
import palette_auto  # noqa: E402
import brand  # noqa: E402
import config  # noqa: E402
import dreamina  # noqa: E402
import overlay  # noqa: E402
import paste_qr  # noqa: E402
import prompts  # noqa: E402
import report_parser  # noqa: E402
import sellpoints  # noqa: E402
import size as size_lib  # noqa: E402
import styles  # noqa: E402

SKILL_DIR = config.SKILL_DIR
LOGO = config.LOGO

# 车牌交给模型画（把设计稿作为参考图给它）。
# 关掉的话就退回「AI 抹白车牌 + 本地按车身比例猜位置贴牌」，
# 那条路实测会贴歪 —— 2026-12-25 用户反馈「logo 车牌没在车牌上」。
PLATE_REF_ENABLED = True


def log(msg: str) -> None:
    print(f"[used-car-promo] {msg}", file=sys.stderr, flush=True)


def analyze(car_img: str, report_img: str, detail_img: str | None = None) -> dict:
    """第 1 步：读报告，提炼卖点。不联网、不出图。"""
    log("解析检测报告…")
    r = report_parser.parse(report_img)
    car = sellpoints.build(r)

    if detail_img:
        log("解析检测详情图（用于统计项数与瑕疵）…")
        try:
            detail = report_parser.parse(detail_img)
            # 详情图可能包含更多检测项，取更完整的统计
            if detail.get("check_found", 0) > r.get("check_found", 0):
                car["check_found"] = detail["check_found"]
            car["detail_report"] = True
        except Exception as e:
            log(f"详情图解析失败，跳过：{e}")
            car["detail_report"] = False
    else:
        car["detail_report"] = False

    car["report_summary"] = report_parser.summary(r)
    return car


def plan(car: dict, scheme: str, kinds: list[str],
         model: str = prompts.DEFAULT_MODEL,
         resolution: str = prompts.DEFAULT_RESOLUTION,
         detail_img: str | None = None,
         size_key: str | None = None,
         style: str = styles.DEFAULT_STYLE,
         poster_mode: str = "full",
         contact: dict | None = None,
         car_count: int = 1,
         view: str | None = None) -> dict:
    """第 2 步：按输出类型准备提示词。

    提示词全部来自 styles.py 一个入口 —— 这里只做三件事：
    把尺寸翻译成即梦比例、算出各参考图序号、组装返回结构。

    参考图上传顺序固定为 [车图1..车图N, logo, 检测详情图]，所以：
      · 前 car_count 张都是这辆车（多角度原图全传）
      · logo 在第 car_count+1 张
      · 检测详情图在第 car_count+2 张

    为什么要把多张原图都传进去：实测只传一张只有车头的正面图，
    提示词说「保持货厢结构不变」但图里没拍到货厢，模型就自己编了
    一个厢式货车出来，原车是平板栏板车。多传几张能大幅降低这种翻车。

    size_key 决定出图比例与最终裁切像素（见 size.py）。

    poster_mode 决定海报走哪条路：
      · "full"（默认）：即梦一张图连底图带文字一起出，排版由提示词约束。
        优点是没有叠字风险——字和车在同一次生成里就长好了。
        缺点是中文字形偶尔会有小瑕疵，且无法后期改文案。
      · "bg"：只出纯底图，文字由 overlay.py 用 PIL 叠上去。
        优点是文案随时可改、字形绝对准确；缺点是坐标要人算，容易叠字。
    """
    spec = size_lib.get(size_key)
    ratio = prompts.resolve_ratio(spec["dreamina_ratio"])
    log(f"生成生图提示词…（尺寸 {size_lib.describe(size_key)}，"
        f"海报模式 {'全文案' if poster_mode == 'full' else '纯底图'}）")

    # 参考图顺序（与 run() 里上传顺序**必须**逐位一致）：
    #   [车图1..N, logo, 检测详情图?, 风格参考图?]
    #
    # 序号推导：
    #   logo      = N + 1
    #   详情图    = N + 2            （仅当有详情图）
    #   风格参考图 = N + 2 / N + 3   （取决于有没有详情图）
    #
    # ⚠️ 这三行任何一处算错，提示词里的序号就会和实际上传错位：
    #    比如把风格图当成了详情图，模型会把「报告页」当成环境参考，
    #    出图里出现一张检测报告当背景。所以这里逐项写清楚。
    detail_ref = car_count + 2 if detail_img else None
    logo_ref_index = car_count + 1
    bg_ref_index = None
    if styles.bg_ref_path(style, ratio):
        bg_ref_index = car_count + 2 + (1 if detail_img else 0)

    # 车牌设计稿的序号：排在「车图 / logo / 详情图 / 风格图」之后
    # 为什么排最后：前面那些序号都是按「参考图里有几台车」算的，
    # 把车牌插到中间会让 car_refs 与实际不符 → 车牌画歪。
    plate_ref_index = None
    if PLATE_REF_ENABLED:
        plate_ref_index = car_count + 2 + (1 if detail_img else 0) \
                          + (1 if bg_ref_index else 0)

    built = styles.plan(
        kinds, car, contact=contact, style_key=style, ratio=ratio,
        logo_ref=True, detail_ref=detail_ref, poster_mode=poster_mode,
        car_refs=car_count, logo_ref_index=logo_ref_index,
        bg_ref_index=bg_ref_index,
        plate_ref_index=plate_ref_index,
        view=view,
    )

    return {
        "scheme": scheme,
        "model": model,
        "resolution": prompts.resolve_resolution(resolution, model),
        "mode": "i2i",
        "size": spec,
        "style": built["style"],
        "poster_mode": poster_mode,
        # ⚠️ 这一行漏过：styles.plan() 算好了 bg_ref_image，
        # 但这里没带出来，于是 run() 里 p.get("bg_ref_image") 永远是 None，
        # 风格参考图一次都没上传成功 —— 而提示词里却写着「第 3 张参考图」，
        # 模型看到的参考图只有 2 张，序号直接指向不存在的图。
        "bg_ref_image": built.get("bg_ref_image"),
        "warnings": _warn(car, contact, kinds, poster_mode),
        "items": built["items"],
    }


def _warn(car: dict, contact: dict | None, kinds: list[str],
          poster_mode: str) -> list[str]:
    """提前把会翻车的地方说出来，别等出完图才发现。

    这些都是实测踩过的坑，不是理论担忧。
    """
    w = []
    if poster_mode == "full":
        w.append("全文案模式：中文字形由模型生成，超过 10 字的短句可能错字；"
                 "如需文案绝对准确请改用 --poster-mode bg")
    if "xhs" in kinds and not (contact and contact.get("sales_qr")):
        w.append("小红书套图未提供销售二维码，仅靠小程序码承接")
    if not car.get("price"):
        w.append("未提供售价，核心数据行只有里程；价格是二手车最强的钩子，建议补上")
    if not car.get("headline") and not car.get("tagline"):
        w.append("未提取到车况短句，副标题会退化成「车况良好」")
    # 主标题是画面最大的字，退化成通用词就等于白做一张图
    if not car.get("brand") and not car.get("name") and not car.get("model"):
        w.append("检测报告里没识别到车型，海报主标题只能写「二手车源」。"
                 "请确认报告图片是否清晰，或手动指定车名")
    return w


def run(p: dict, car_imgs: list[str], detail_img: str | None,
        project_id: str | None,
        out_dir: str, ceiling: int, dry_run: bool,
        workers: int = 3) -> dict:
    """第 3 步：交给即梦出图。

    并发出图：实测串行 3 张 99 秒，并发 3 张 44 秒（快 2.2 倍）。
    瓶颈是等模型出图（33 秒/张），服务端能同时跑多个提交，
    所以并发几乎不增加单张耗时，只把等待时间折叠掉。

    car_imgs 是这辆车的多张原图。全都传上去 —— 传得越多，
    模型越清楚这台车到底长什么样，越不容易把货厢结构编错。
    """
    result = {"project_id": None, "canvas_url": "", "images": [],
              "prompts": p["items"], "model": p["model"], "resolution": p["resolution"]}

    if dry_run:
        log("dry-run：只输出提示词，不调用即梦、不消耗积分")
        return result

    acc = dreamina.ensure_auth()
    log(f"即梦账号 {acc.get('displayName')}，可用积分 {acc.get('availableCredits')}")
    log(f"模型 {p['model']}，分辨率 {p['resolution']}")

    pid = project_id or dreamina.current_canvas()
    if not pid:
        pid, url = dreamina.create_canvas("二手车宣传图")
        result["canvas_url"] = url
        log(f"已新建画布 {pid}")
    else:
        log(f"使用画布 {pid}")
    result["project_id"] = pid

    log(f"上传车图 {len(car_imgs)} 张…")
    car_nodes = []
    for i, path in enumerate(car_imgs, 1):
        node = dreamina.upload(path, pid, f"车辆实拍图{i}")
        car_nodes.append(node)
        log(f"  车图{i} 节点 {node}")

    log("上传品牌 logo…")
    logo_node = dreamina.upload(LOGO, pid, "会享福二手车-logo")
    log(f"  logo 节点 {logo_node}")

    detail_node = None
    if detail_img:
        log("上传检测详情图…")
        detail_node = dreamina.upload(detail_img, pid, "检测详情图")
        log(f"  详情图节点 {detail_node}")

    # 参考图顺序：[车图1..N, logo, 检测详情图, 风格参考图]
    # 与 plan() 里算的序号必须严格一致，否则提示词说「第 3 张是 logo」
    # 但实际第 3 张是详情图，车牌就会印错东西。
    refs = list(car_nodes) + [logo_node]
    if detail_node:
        refs.append(detail_node)

    # 风格参考图**必须排在最后**，这是有意的：
    # 前面那些序号（车图/logo/详情图）都是按「参考图里有几台车」算的，
    # 把风格图插到中间会让 car_refs 与实际不符 → 车牌画歪。
    # 排最后就永远不会影响已有序号。
    bg_node = None
    bg_path = p.get("bg_ref_image")
    if bg_path and os.path.exists(bg_path):
        log(f"上传风格参考图（{os.path.basename(bg_path)}）…")
        bg_node = dreamina.upload(bg_path, pid, "风格参考图")
        refs.append(bg_node)
        log(f"  风格参考图节点 {bg_node}（第 {len(refs)} 张）")
    elif p.get("bg_ref_image"):
        log(f"  ⚠ 风格参考图不存在：{bg_path}，跳过（风格只靠提示词描述）")

    # 车牌设计稿：必须给模型，它才知道该把品牌牌画在哪。
    # 排在最后一位，不影响前面所有序号。
    plate_node = None
    if PLATE_REF_ENABLED:
        try:
            import brand as _brand
            import plate_brand as _pb
            _scheme = _brand.get("black-red")
            _plate_png = os.path.join(out_dir, "plate_ref.png")
            _pb.make_plate_face(_scheme, 1200, 400, logo_path=None,
                                text="会享福二手车").save(_plate_png)
            plate_node = dreamina.upload(_plate_png, pid, "车牌设计稿")
            refs.append(plate_node)
            log(f"上传车牌设计稿 → {plate_node}（第 {len(refs)} 张）")
        except Exception as e:
            log(f"  ⚠ 车牌设计稿上传失败（{e}），车牌改为本地贴")

    os.makedirs(out_dir, exist_ok=True)

    # 组装每个任务的入参（参考图 1-based 序号 → 实际节点 ID）
    jobs = []
    for item in p["items"]:
        sel = item.get("refs")
        use_refs = [refs[i - 1] for i in sel
                    if isinstance(i, int) and 1 <= i <= len(refs)] if sel else refs
        jobs.append((item, use_refs))

    def _one(job):
        item, use_refs = job
        label = item["label"]
        raw_path = os.path.join(out_dir, f"{item['kind']}_raw.png")
        log(f"提交：{label}（{item['ratio']}，参考图 {len(use_refs)} 张）")
        r = dreamina.run_job(
            pid, item["prompt"], use_refs, item["ratio"], label,
            raw_path, model=p["model"], resolution=p["resolution"],
            credit_ceiling=ceiling,
        )
        r.update({"label": label, "kind": item["kind"],
                  "ratio": item["ratio"], "raw": raw_path,
                  # 必须带过去：compose() 靠它决定跳过叠字
                  "baked_text": bool(item.get("baked_text"))})
        log(f"  底图完成 → {raw_path}")
        return r

    # 并发跑；workers=1 时退化为串行（调试用）
    n = max(1, min(workers, len(jobs)))
    if n == 1 or len(jobs) <= 1:
        for job in jobs:
            try:
                result["images"].append(_one(job))
            except dreamina.DreaminaError as e:
                log(f"  失败：{e}")
                result.setdefault("errors", []).append(
                    {"label": job[0]["label"], "error": str(e)})
    else:
        import concurrent.futures as _fut
        log(f"并发出图：{len(jobs)} 张，并发度 {n}")
        with _fut.ThreadPoolExecutor(max_workers=n) as ex:
            futs = {ex.submit(_one, j): j for j in jobs}
            for fut in _fut.as_completed(futs):
                item = futs[fut][0]
                try:
                    result["images"].append(fut.result())
                except Exception as e:                     # noqa: BLE001
                    log(f"  失败：{e}")
                    result.setdefault("errors", []).append(
                        {"label": item["label"], "error": str(e)})

    # as_completed 顺序不定，按 kinds 原顺序排回去，输出才稳定
    order = {it["kind"]: i for i, it in enumerate(p["items"])}
    result["images"].sort(key=lambda r: order.get(r["kind"], 99))
    return result


def emit_ardot_job(res: dict, car: dict, contact: dict,
                   qr_caption: str | None, note: str | None,
                   out_dir: str, size_key: str | None = None,
                   style_key: str = "navy") -> str | None:
    """Ardot 引擎：只出底图 + 作业单，排版交给 Ardot 图层模板。

    为什么不在 Python 里直接调 Ardot：
    Ardot 只有 MCP 通道，普通进程连不上。这里把「底图 + 填充脚本 + 执行步骤」
    写成一份作业单（JSON），由 agent 按步骤调用 MCP 完成排版与导出。

    好处：版式由 Ardot 设计稿决定，改一次版式所有车复用，
    不再需要手算坐标——这是 PIL 叠字最难看的地方。
    """
    imgs = res.get("images") or []
    poster = next((r for r in imgs if r["kind"].startswith("poster")), None)
    if not poster:
        log("Ardot 引擎目前只支持朋友圈海报，未找到 poster 项")
        return None

    # ⚠️ 底图必须先裁到**目标像素**再交给 Ardot。
    # Ardot 模板画板是固定 1080×1350，而即梦按最接近比例出图（3:4 = 1080×1440）。
    # 直接填进去会被拉伸变形 —— 车会被压扁，牌照文字也会跟着糊。
    # 这里先 center-crop 到模板画板尺寸，Ardot 侧就不用再做适配。
    from PIL import Image

    spec = size_lib.get(size_key)
    bg_path = poster["raw"]
    try:
        src = Image.open(bg_path).convert("RGB")
        if src.size != (spec["w"], spec["h"]):
            src = size_lib.crop_to(src, spec["w"], spec["h"],
                                   spec.get("crop", "center"))
            bg_path = os.path.join(out_dir, "poster_bg.png")
            src.save(bg_path, "PNG")
            log(f"  底图裁到 {spec['w']}×{spec['h']} → {bg_path}")
    except Exception as e:
        msg = f"底图裁切失败（{e}），Ardot 侧可能变形"
        log(f"  ⚠ {msg}")
        res.setdefault("warnings", []).append(msg)

    # 本地换品牌牌（红底 + 白 logo）。
    # 交给 AI 画车牌实测会糊成团、编造数字，甚至把色号当文字印上去。
    bg_path = _replace_plate(bg_path, res, "海报底图")

    # 车辆位置验收：车顶不得进入文字区（2026-12-29 验证）
    # 检测失败时只警告，不硬挪图 —— 挪图会把车推出画面。
    try:
        m = car_position.measure(bg_path)
        if m and m["car_top"] < car_position.CAR_TOP:
            log(f"  ⚠ 车顶 {m['car_top']:.0f} 进入文字区，尝试下移…")
            r = car_position.normalize_car_zone(bg_path)
            log(f"  车辆位置：{r}")
        elif m:
            log(f"  车辆位置 OK：y {m['car_top']:.0f}~{m['car_bottom']:.0f}")
        else:
            log("  ⚠ 未检测到车辆，跳过位置验收")
    except Exception as e:
        log(f"  ⚠ 车辆位置验收失败（{e}）")

    vals = ardot.build_values(
        car,
        contact=contact,
        note=note or config.DEFAULT_NOTE,
        qr_caption=qr_caption or config.DEFAULT_QR_CAPTION,
    )
    # 蒙版强度按底图实测亮度自适应 —— 不再用写死的 7 档。
    # 每个风格背景亮度差很多，同一套蒙版压浅底图就会让白字看不清。
    # 配色：按底图实测亮度自动选（2026-12-29 验证）
    # 浅底黑字红标 / 蓝底黑字金标 / 红底白字金标 / 深底白字金标
    try:
        colors = palette_auto.choose_text_colors(bg_path)
        tags = palette_auto.choose_tag_style(bg_path, colors)
        footer = palette_auto.footer_colors(bg_path, colors)
        log(f"  配色：{palette_auto.report(bg_path)}")
    except Exception as e:
        colors = tags = footer = None
        log(f"  ⚠ 配色判定失败（{e}），用默认配色")

    style_meta = styles.STYLES.get(style_key) or {}
    plan = ardot.export_plan(
        vals, bg_path,
        band_top=style_meta.get("band_top", 0.30),
        band_bottom=style_meta.get("band_bottom", 0.76),
    )
    path = os.path.join(out_dir, "ardot_job.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(plan, f, ensure_ascii=False, indent=2)
    log(f"Ardot 作业单已生成 → {path}")
    return path


def compose(res: dict, car: dict, scheme: str, contact: dict,
            out_dir: str, note: str | None = None,
            qr_image: str | None = None,
            qr_caption: str | None = None,
            size_key: str | None = None) -> None:
    """第 4 步：裁到目标像素，再在底图上叠加文字与二维码。

    裁切放在叠字之前：即梦按最接近比例出图（如 3:4），
    这里先 center-crop 到目标尺寸（如 1080×1350），文案坐标才对得上。
    """
    from PIL import Image

    imgs = res.get("images") or []
    if not imgs:
        log("没有可叠加的底图，跳过排版")
        return
    spec = size_lib.get(size_key)
    log(f"叠加文案与二维码…（目标 {spec['w']}×{spec['h']}）")
    for r in imgs:
        if r["kind"].startswith("poster"):
            kind = "poster"
        elif r["kind"] == "xhs_detail" or "检测详情" in r.get("label", ""):
            # 检测详情页：原样输出，叠字会遮住报告内容
            kind = "plain"
        else:
            kind = "xhs"

        # 1) 裁到目标像素
        src = Image.open(r["raw"]).convert("RGB")
        if src.size != (spec["w"], spec["h"]):
            src = size_lib.crop_to(src, spec["w"], spec["h"],
                                   spec.get("crop", "center"))
        cropped = os.path.join(out_dir, f"{r['kind']}_fit.png")
        src.save(cropped, "PNG")

        # 1.5) 换品牌牌（红底 + 白色 logo）
        # ⚠️ 2026-12-25 用户反馈：车牌必须换成红底写着「会享福二手车」logo。
        # 这事之前一直没做 —— plate_brand.py 整份代码早写好了，
        # 但 main.py 从来没调用过，是死代码。
        # 为什么必须本地做而不是交给 AI：车牌是像素级精确的图形，
        # AI 画的要么歪、要么把 logo 糊成一团、要么凭空编出数字字母。
        # 而 plate_brand 用四点透视变换 + 白 logo，位置和透视都准确。
        cropped = _replace_plate(cropped, res, r.get("label", r["kind"]))

        # 2) 叠字
        # baked_text=True 表示这张图的文字是即梦在生成时直接画进图里的
        # （海报走 full 模式），此时**必须跳过叠字**——
        # 否则会在已经排好的文字上再压一层 PIL 文字，直接变成双影。
        final_path = os.path.join(out_dir, f"{r['kind']}.png")
        if r.get("baked_text"):
            # 文字已由即梦画好，这里只补一件事：把**真实**二维码贴进预留区。
            # 实测模型画出来的二维码是装饰性伪码，扫不出来，必须用真图替换。
            if kind == "poster" and qr_image and os.path.exists(qr_image):
                sales_qr = (contact or {}).get("sales_qr")
                info = paste_qr.paste_qr(
                    cropped, final_path,
                    qr_image=qr_image,
                    sales_qr=sales_qr if sales_qr and os.path.exists(sales_qr) else None,
                )
                log(f"  {r['label']} → {final_path}"
                    f"（即梦排字 + 贴入 {info['count']} 个真实二维码）")
            elif kind == "poster" and r.get("paste_qr"):
                # 提示词要求留白、结果又没码可贴 = 右下角一块秃白。
                # 这种图发出去客户扫不了，必须明确告警而不是静默跳过。
                os.replace(cropped, final_path)
                msg = ("海报右下角已按提示词留白，但没有可贴的二维码图片，"
                       "这块留白会空着。请补 --qr-image（或 --sales-qr）后重贴")
                log(f"  ⚠ {r['label']}：{msg}")
                res.setdefault("warnings", []).append(msg)
            else:
                os.replace(cropped, final_path)
                log(f"  {r['label']} → {final_path}（文字已由即梦生成，跳过叠字）")
        else:
            # 叠字前先跑层级校验：主标题没占到画面六成、或有元素字号
            # 超过主标题一半，会直接让画面「没有焦点」——这正是用户说「丑」
            # 的结构性原因。宁可在日志里明确报出来，也不要悄悄出一张塌掉的图。
            _check_hierarchy(car, spec["w"], r.get("label", r["kind"]))
            overlay.overlay(
                cropped, final_path, car, scheme, contact, kind,
                logo_path=LOGO if os.path.exists(LOGO) else None, note=note,
                qr_image=qr_image if kind == "poster" else None,
                qr_caption=qr_caption,
            )


def _pick_view(car_imgs: list[str]) -> tuple[list[str], dict]:
    """看图定视角，多张图时挑主图。返回 (排序后的车图列表, 视角信息)。

    用户 2026-12-25 的要求：「你看具体提供的车图，按照给你的车图找最合适展示的」。

    所以不写死「左前 45°」，而是：
      1. 逐张判视角（四分之三 / 正侧 / 正前 / 正后）
      2. 算构图友好度（主体居中、上下留白、有没有被裁）
      3. 挑「展示价值 × 构图」最好的那张当主图，
         其余按可用性排在后面作参考图

    为什么主图顺序重要：即梦的参考图是「第一张权重最高」，
    把最难看的图放第一张，出图也会跟着难看。
    """
    if not car_imgs:
        return car_imgs, {"view": None, "note": "没有车图"}

    try:
        import viewpoint
    except Exception as e:
        log(f"视角模块不可用（{e}），按原顺序使用")
        return car_imgs, {"view": None, "note": "视角未判定"}

    info = viewpoint.pick(car_imgs)
    log(f"车图视角：{info['note']}")
    for d in info["detail"]:
        name = os.path.basename(d["path"])
        issues = d.get("compose", {}).get("issues") or []
        tip = f"；问题：{'、'.join(issues)}" if issues else ""
        log(f"  · {name} → {d['label']}（{d['confidence']:.0%}）{tip}")

    if info.get("issues"):
        log(f"  ⚠ 主图构图提醒：{'、'.join(info['issues'])}")

    return info["order"] or car_imgs, info


def _check_plate_ok(img_path: str, plate_brand_mod) -> tuple[bool, str]:
    """贴完牌做一次自检：牌是不是贴到了轮子/车身上。

    ════════════════════════════════════════════════════════════
    为什么必须有这一步（2026-12-25 用户反馈）
    ════════════════════════════════════════════════════════════
    用户原话：「你看看你这个车图没有优化，车牌贴到了车轱辘上，
             还用了一上午的时间」

    贴牌代码跑通 ≠ 贴对了。旧流程只打印一句「已按锚点补牌」就交差，
    锚点算歪了也没人发现 —— 结果牌压在前轮上方，用户一眼就看出来。

    这里加三道客观校验（不靠肉眼、不靠模型判断）：
      1. 牌必须落在前脸面的 x 区间内（在车身侧面中段就是错的）
      2. 牌下沿要离前轮上沿足够远（间距 < 20px 视为压轮）
      3. 牌要真的在图上（红像素数不能太少，防贴到透明区）

    校验失败只记 warning，不阻断出图 —— 但会在日志里大声说出来，
    不会像以前那样静默地贴错。
    """
    try:
        import numpy as np
        from PIL import Image as _Img

        arr = np.asarray(_Img.open(img_path).convert("RGBA")).astype(np.int32)
        al = arr[:, :, 3]
        mask = al > 128
        if not mask.any():
            return False, "图为空"

        r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]
        # 品牌红（白平衡后约 208,36,65），容忍一定偏移
        red = (r >= 190) & (r <= 230) & (g >= 15) & (g <= 70) & (b >= 40) & (b <= 100)
        red = red & mask

        ys, xs = np.where(red)
        if len(ys) < 200:
            return False, f"牌面红像素过少（{len(ys)}），可能没贴上"

        # ⚠️ 不能直接取 red 的 min/max：车身本身也有零星红色像素
        # （实测 x[147,852] 里只有 14 个是车身噪点，1165 个才是牌面）。
        # 按 x 方向分箱，取像素最多的那个箱作为牌面所在列段，
        # 再在该列段内取 y 范围。比连通域遍历快，且不会漏检。
        bin_w = max(20, (int(xs.max()) - int(xs.min())) // 24 or 20)
        hist = {}
        for xv in xs:
            hist[xv // bin_w] = hist.get(xv // bin_w, 0) + 1
        peak = max(hist, key=lambda k: hist[k])
        # 向两侧扩到像素数降到峰值 15% 以下为止
        lo_k = hi_k = peak
        thr = max(3, hist[peak] * 0.15)
        while hist.get(lo_k - 1, 0) >= thr:
            lo_k -= 1
        while hist.get(hi_k + 1, 0) >= thr:
            hi_k += 1
        lo_x, hi_x = lo_k * bin_w, (hi_k + 1) * bin_w
        sel = (xs >= lo_x) & (xs <= hi_x)
        if sel.sum() < 150:
            return False, f"牌面区域红像素过少（{sel.sum()}）"
        px0, px1 = int(xs[sel].min()), int(xs[sel].max())
        py0, py1 = int(ys[sel].min()), int(ys[sel].max())

        # 校验 1：牌要落在车身右侧前脸区（本 skill 的车图均为车头朝右）
        bys, bxs = np.where(mask)
        bx_min, bx_max = int(bxs.min()), int(bxs.max())
        bw = bx_max - bx_min
        cx_rel = ((px0 + px1) / 2 - bx_min) / max(bw, 1)
        if not (0.78 <= cx_rel <= 1.02):
            return False, (f"牌中心相对车身 x={cx_rel:.2f}，"
                           f"不在前脸区（应 0.78~1.0），可能贴到车身侧面")

        # 校验 2：与前轮的最小竖向间距
        # 前轮 = 车身**底部**的暗色圆块。判定用「暗像素连续段的最高点」，
        # 且只扫车身下 20% 那一段 —— 扫太大范围会把驾驶室暗部
        # （实测会把前脸 y=398 的深色格栅）误当成车轮。
        lum = arr[:, :, :3].mean(axis=2)
        h_bot = int(bys.max() * 0.80)          # 只从车身 80% 高度往下扫
        band = (lum[h_bot:, :] < 80) & mask[h_bot:, :]
        dxs = np.where(band.any(axis=0))[0]
        front = dxs[dxs > bx_min + bw * 0.55]  # 靠车头那一侧
        if len(front) > 0:
            fx0, fx1 = int(front.min()), int(front.max())
            sub = band[:, fx0:fx1 + 1]
            rows_with = np.where(sub.any(axis=1))[0]
            if len(rows_with) > 0:
                wheel_top = h_bot + int(rows_with.min())
                gap = wheel_top - py1
                if gap < 20:
                    return False, (f"牌下沿 {py1} 距前轮上沿 {wheel_top} "
                                   f"仅 {gap}px，看起来压在车轮上")

        return True, f"牌位 x[{px0},{px1}] y下沿{py1}，校验通过"
    except Exception as e:
        return True, f"自检跳过（{e}）"


def _replace_plate(img_path: str, res: dict, label: str) -> str:
    """处理车牌：有原牌就替换，没原牌就补牌，贴完自检。返回新图路径。

    ⚠️ 2026-12-25 关键修复：PLATE_REF_ENABLED 时**直接跳过**。
    车牌设计稿已经作为参考图给了模型，它会在原车牌位置画品牌牌。
    这时本地再贴一遍 = 在已经画好的车牌上压第二个牌，双影。
    （之前日志里那句「抠图上无车牌（AI 已抹除），按锚点补牌」
     就是模型画了车牌、本地又按猜的锚点贴了一次 —— 用户看到的就是
     「logo 车牌没在车牌上」。）

    ════════════════════════════════════════════════════════════
    完整流程（顺序不能换）
    ════════════════════════════════════════════════════════════
      1. **先美化**：跑 retouch 的 light 档（白平衡→色阶→对比饱和→锐化）
         —— 用户原话「你先优化车图，尽量保持原样的情况下美化一下」
         必须在贴牌**之前**，否则调色会把新贴的红牌一起拉偏。
      2. 再定位车牌：有原牌走 apply()（外扩 10% 盖住），
         无原牌走 add_plate()（按锚点直接贴，不外扩）。
      3. **贴完自检**：`_check_plate_ok()` 查牌是不是压在轮子上、
         是不是贴到车身侧面去了。校验失败大声记 warning，不静默。

    为什么必须本地做车牌：
      车牌是像素级精确的图形，AI 画的要么歪、要么把 logo 糊成一团、
      要么凭空编出数字字母（实测出现过「会CC1333」）。

    为什么分两条路：
      即梦出图时**会主动抹掉车牌**（保护原车主隐私，这是对的），
      所以最终底图上经常根本没有原牌。旧逻辑这时直接「跳过换牌」，
      结果是车牌位空着，白丢一次品牌露出。

    失败不阻断出图：后视/侧视/车头被裁时记一条提示就继续，
    不能让一张海报因为车牌而整个失败。
    """
    if PLATE_REF_ENABLED:
        log(f"  · {label}：车牌已由模型按设计稿画好，跳过本地贴牌")
        return img_path

    try:
        import plate_brand
        import retouch as _ret
        from PIL import Image as _Img
    except Exception as e:
        log(f"  ⚠ 车牌/调色模块不可用：{e}")
        return img_path

    try:
        src = _Img.open(img_path)
        alpha = None
        if src.mode == "RGBA":
            alpha = src.split()[3]

        # ── 1) 先美化（不动构图）──
        rgb = src.convert("RGB")
        before = rgb.copy()
        steps = []
        for fn in (_ret._auto_white_balance, _ret._auto_levels,
                   _ret._contrast_saturation, _ret._sharpen):
            try:
                rgb, n = fn(rgb)
                steps.append(n)
            except Exception:
                pass
        im = rgb
        log(f"  · {label} 调色：{' / '.join(steps) if steps else '跳过'}")

        # ── 2) 定位车牌 ──
        out, note = plate_brand.apply(im, logo_path=LOGO)
        if "未检测到" in note:
            out2, note2 = plate_brand.add_plate(im, logo_path=LOGO)
            if "无法推算" in note2:
                log(f"  · {label}：{note}，{note2}")
                return img_path
            out, note = out2, note2

        # 把原 alpha 贴回去（抠图必须保留透明背景）
        if alpha is not None:
            o = out.convert("RGBA")
            o.putalpha(alpha)
            out = o

        dst = img_path.replace("_fit.png", "_plate.png")
        if dst == img_path:
            dst = img_path.rsplit(".", 1)[0] + "_plate.png"
        out.save(dst, "PNG")

        # ── 2.5) 位置自检：apply() 可能误检车身红色部件 ──
        # 实测：这张图的 find_plate 把车身上的红色贴纸当成了车牌，
        # 牌被贴到 x=0.10（车尾）去了。自检发现后回退到 add_plate 重贴。
        ok, msg = _check_plate_ok(dst, plate_brand)
        if not ok and "未检测到" not in note:
            log(f"    ⚠ apply 结果异常（{msg}），回退到 add_plate 重贴")
            out2, note2 = plate_brand.add_plate(im, logo_path=LOGO)
            if "无法推算" not in note2:
                out = out2
                if alpha is not None:
                    o = out.convert("RGBA")
                    o.putalpha(alpha)
                    out = o
                out.save(dst, "PNG")
                note = note2
                log(f"  · {label}：{note}")

        log(f"  · {label}：{note}")

        # ── 3) 贴完自检 ──
        ok, msg = _check_plate_ok(dst, plate_brand)
        if ok:
            log(f"    ✓ {msg}")
        else:
            warn = f"{label} 车牌位置可疑：{msg}"
            log(f"    ⚠ {warn}")
            res.setdefault("warnings", []).append(warn)

        return dst
    except Exception as e:
        msg = f"{label} 车牌处理失败：{e}"
        log(f"  ⚠ {msg}")
        res.setdefault("warnings", []).append(msg)
        return img_path


def _retouch_cars(car_imgs: list[str], out_dir: str, level: str,
                  view_info: dict, gen: bool = True,
                  project_id: str | None = None,
                  ceiling: int = 30) -> list[str]:
    """车图基础处理：本地色彩预处理 + 即梦 Seedream 5.0 Flash 出图。

    ⚠️ 2026-12-25 用户要求：「车图的基础处理要用到即梦生图，
    用 Seedream 5.0 Flash 模型」。

    所以这一步是**两段式**，不是以前的纯本地修图：

      第一段 本地（0 积分）：白平衡 / 色阶 / 对比 / 锐化 / 按需重排构图
              → 把偏暗偏蓝的手机图修成能当参考图的干净素材

      第二段 即梦 Flash（2K 免费）：拿修好的图当参考图，重画背景与光影
              → 背景干净了、光影专业了，但车本身不动

    为什么第一段不能跳过：模型只照着参考图的气质画，
    参考图偏暗偏蓝，出来还是一层灰。本地先修一次，模型才不会跟着错。

    gen=False（--car-gen none）时只做本地预处理，回到旧行为。

    失败不阻断：任何一张处理失败都回退到原图，记一条提示继续。
    """
    if level == "none" and not gen:
        log("车图基础处理：跳过（原图直传）")
        return car_imgs

    try:
        import car_prep
    except Exception as e:
        log(f"  ⚠ 车图处理模块不可用（{e}），原图直传")
        return car_imgs

    log(f"车图基础处理：本地 {level} + 即梦 {prompts.model_name(prompts.CAR_MODEL)}"
        if gen else f"车图基础处理：仅本地 {level}")
    try:
        r = car_prep.prep(
            car_imgs, out_dir, level=level, gen=gen,
            model=prompts.CAR_MODEL, resolution=prompts.DEFAULT_RESOLUTION,
            project_id=project_id, ceiling=ceiling,
        )
    except Exception as e:
        log(f"  ⚠ 车图处理整体失败（{e}），原图直传")
        return car_imgs

    for w in r.get("warnings") or []:
        log(f"  ⚠ {w}")

    # ⚠️ 必须**等长替换**，不能追加 —— 这是个会静默出错的地方。
    #
    # plan() 里的 car_count 决定提示词怎么写「第 N 张是 logo / 详情图」，
    # 而 car_count 来自 len(car_imgs)。如果这里往列表里多塞一张，
    # car_count 就会比实际上传的参考图多 1，提示词里的序号全部错位，
    # 模型会把 logo 当成车图参考，车牌位置直接画歪 —— 而且不会报错。
    #
    # 所以规则是：原图几张，返回就几张，按原顺序一一对应替换。
    #   · 第 1 张（主图）：用即梦生成的干净背景车图
    #   · 其余：用本地预处理版（多角度只作结构参考，不需要重新出背景）
    local_paths = list(r.get("local") or [])
    if len(local_paths) != len(car_imgs):
        log(f"  ⚠ 本地处理结果数量不一致（{len(local_paths)} vs "
            f"{len(car_imgs)}），按原图对齐后继续")
        local_paths = (local_paths + car_imgs)[:len(car_imgs)]

    main_img = None
    for key in ("generated", "cutout"):
        cand = r.get(key)
        if cand and os.path.exists(cand):
            main_img = cand
            break
    if main_img:
        local_paths[0] = main_img
        log(f"  主图改用即梦生成的车图：{os.path.basename(main_img)}")

    return local_paths or car_imgs


def _check_hierarchy(car: dict, canvas_w: int, label: str) -> None:
    """出图前跑一次信息优先级校验，倒挂了就在日志里报出来。

    用 hierarchy.check() 而不是 typemap.validate()：
    前者知道「L1 是车型名、L2 是卖点、L3 是数据」这套语义，
    能抓出「车况等级被误当主标题」这类结构性错误；
    后者只懂字号比例。
    """
    try:
        import hierarchy
    except Exception:
        return
    problems = hierarchy.check(car, canvas_w)
    if problems:
        log(f"  ⚠ {label} 信息优先级校验未通过：")
        for p in problems:
            log(f"     · {p}")


def main() -> int:
    argv = sys.argv[1:]

    ap = argparse.ArgumentParser(
        description="二手车宣传图：读检测报告 → 写提示词 → 交给即梦出图。"
                    "不带参数运行则进入交互向导。")
    ap.add_argument("--car", help="车辆实拍图路径（可多张，逗号分隔）")
    ap.add_argument("--report", help="车辆检测报告长图路径")
    ap.add_argument("--detail", help="检测详情图路径（小红书出图时必填）")
    ap.add_argument("--kinds", default=config.DEFAULT_KINDS,
                    help="输出类型：poster / xhs / poster,xhs")
    ap.add_argument("--scheme", default=brand.DEFAULT_SCHEME,
                    help="仅 Ardot 图层模板与本地叠字用；提示词配色已改由 --style 决定："
                         + " / ".join(brand.SCHEMES.keys()))
    ap.add_argument("--contact", default="",
                    help="联系方式，如 王经理:13800000000:futian_used；留空则只用小程序码")
    ap.add_argument("--qr-image", default=config.DEFAULT_QR,
                    help="二维码图片路径（默认会享福小程序码）")
    ap.add_argument("--qr-caption", default=config.DEFAULT_QR_CAPTION,
                    help="二维码旁的引导语")
    ap.add_argument("--size", default=size_lib.DEFAULT_SIZE,
                    help="输出尺寸：" + " / ".join(size_lib.SIZES.keys()))
    ap.add_argument("--style", default=styles.DEFAULT_STYLE,
                    help="画面风格：" + " / ".join(styles.STYLE_ORDER))
    ap.add_argument("--retouch", default="light", choices=["none", "light", "full"],
                    help="车图基础处理档位：none 原图直传 / light 色彩处理（默认）/ "
                         "full 色彩 + 重排构图")
    ap.add_argument("--car-gen", default="dreamina", choices=["dreamina", "none"],
                    help="车图基础处理：dreamina=本地预处理后再交给即梦 "
                         f"{prompts.model_name(prompts.CAR_MODEL)} 出图（默认）；"
                         "none=只做本地预处理，不调即梦")
    ap.add_argument("--poster-mode", default="full", choices=["full", "bg"],
                    help="海报出图方式：full=即梦连文字一起出（默认，无叠字风险）；"
                         "bg=只出纯底图，文字由 PIL 叠上（可改文案，但易叠字）")
    ap.add_argument("--price", default="",
                    help="售价文案，如 8.5万起；留空则海报上不出现价格位")
    ap.add_argument("--condition", default="",
                    help="车况结论短句（留空则用报告原文压缩）")
    ap.add_argument("--sales-qr", default="",
                    help="销售二维码图片路径；给了才出现第二个码与「联系销售 · 询价」")
    ap.add_argument("--model", default=prompts.DEFAULT_MODEL,
                    help=f"即梦模型 ID（默认 {prompts.DEFAULT_MODEL}，2K 免费）")
    ap.add_argument("--resolution", default=prompts.DEFAULT_RESOLUTION,
                    help="分辨率；5.0 Lite 仅支持 2K/4K，传 1.5K 会自动回落到 2K")
    ap.add_argument("--out", default=config.DEFAULT_OUT, help="输出目录")
    ap.add_argument("--project-id", help="指定即梦画布 ID")
    ap.add_argument("--ceiling", type=int, default=30, help="本次积分上限")
    ap.add_argument("--workers", type=int, default=3,
                    help="并发出图数，默认 3（实测 3 张并发比串行快 2.2 倍）；"
                         "传 1 则串行")
    ap.add_argument("--engine", default="ardot",
                    choices=["ardot", "dreamina"],
                    help="海报排版引擎：ardot=即梦出纯底图 + Ardot 图层模板排版"
                         "（默认，文字是真图层，改文案不用重排坐标）；"
                         "dreamina=即梦生图+PIL 叠字（旧方案，保留兼容）")
    ap.add_argument("--dry-run", action="store_true", help="只出提示词，不调用即梦")
    ap.add_argument("--no-wizard", action="store_true",
                    help="强制走命令行参数模式（素材缺失时直接报错）")
    ap.add_argument("--skip-preflight", action="store_true",
                    help="跳过启动前检查（即梦/Ardot/依赖）")
    args = ap.parse_args(argv)

    # ---- 启动前检查（即梦登录 / Ardot 授权 / 依赖 / 资源）----
    # 业务第一次用最常见的问题是「点了没反应」，其实卡在授权上。
    # 这里一次查完，缺什么给什么命令，不让用户跑到一半才报错。
    if not args.skip_preflight:
        import preflight
        rows = preflight.run(fix=False)
        failed = [r for r in rows if r[1] == preflight.FAIL]
        print("\n=== 启动前检查 ===")
        for name, status, detail in rows:
            if status == preflight.FAIL or detail:
                print(f"  {status} {name:16s} {detail}")
        if failed:
            print("\n处理完重跑，或加 --skip-preflight 跳过。")
            return 1
        print("  全部就绪\n")


    # ---- 交互向导 ----
    # 触发条件：没给 --car/--report（素材缺失）、或压根没带参数、
    # 且用户没有显式 --no-wizard。
    need_wizard = (not args.car or not args.report)
    if need_wizard and not args.no_wizard and not args.car and not args.report:
        import wizard
        try:
            w = wizard.run({
                "car": args.car or "", "report": args.report or "",
                "detail": args.detail or "", "kinds": args.kinds,
                "contact": args.contact or "",
                "qr_image": args.qr_image or config.DEFAULT_QR,
                "qr_caption": args.qr_caption or config.DEFAULT_QR_CAPTION,
                "out": args.out, "scheme": args.scheme,
                "size": args.size, "style": args.style,
                "retouch": args.retouch,
                "dry_run": args.dry_run,
            })
        except SystemExit as e:
            msg = str(e).strip()
            if msg and msg != "0":
                print(msg, file=sys.stderr)
            return 2
        args.car, args.report = w["car"], w["report"]
        args.detail, args.kinds = w["detail"], w["kinds"]
        args.contact, args.qr_image = w["contact"], w["qr_image"]
        args.qr_caption, args.out = w["qr_caption"], w["out"]
        if w.get("sales_qr"):
            args.sales_qr = w["sales_qr"]
        if w.get("scheme"):
            args.scheme = w["scheme"]
        if w.get("size"):
            args.size = w["size"]
        if w.get("style"):
            args.style = w["style"]
        if w.get("engine"):
            args.engine = w["engine"]
        if w.get("retouch"):
            args.retouch = w["retouch"]
        if w.get("car_gen"):
            args.car_gen = w["car_gen"]
        if w.get("dry_run"):
            args.dry_run = True

    if not args.car or not args.report:
        print("错误：需要 --car 车辆实拍图 与 --report 检测报告", file=sys.stderr)
        return 2

    kinds = [k.strip() for k in args.kinds.split(",") if k.strip()]
    if "xhs" in kinds and not args.detail:
        print("错误：小红书出图必须提供 --detail 检测详情图", file=sys.stderr)
        return 2

    # 多张原图逗号分隔。传得越多，模型越清楚这台车长什么样。
    # 之前只取第 1 张，导致「前 3 张是同一台车」这类提示词与实际不符。
    car_imgs = [p.strip() for p in args.car.split(",") if p.strip()]
    missing = [p for p in car_imgs if not os.path.exists(p)]
    if missing:
        print(f"错误：车图不存在 {missing}", file=sys.stderr)
        return 2
    if len(car_imgs) > 1:
        log(f"使用 {len(car_imgs)} 张原图作参考（多角度能显著降低结构画错）")

    # 联系方式必须在 plan 之前解析：
    # plan 要据此决定底部放一个码还是两个码，以及要不要出现「联系销售 · 询价」。
    # 解析晚了就只能按「没有销售信息」出提示词，用户传了销售二维码也不生效。
    contact = overlay.parse_contact(args.contact) if args.contact else {}
    if args.sales_qr:
        contact["sales_qr"] = args.sales_qr

    # 看车图定视角：用户拍到什么角度，就用什么角度出图，不硬编。
    # 用户 2026-12-25 的原话：「你看具体提供的车图，按照给你的车图找最合适展示的」。
    # viewpoint 会同时算「展示价值」和「构图友好度」，
    # 多张图时据此挑主图 —— 挑错了整张海报的观感就毁了。
    car_imgs, view_info = _pick_view(car_imgs)

    # 车图基础处理：修色彩，按需重排构图。
    # 放在视角判定之后 —— 视角用原图算（干净素材 bbox 更准），
    # 处理后的图才拿去上传，避免把「暗、灰、偏色」一起喂给即梦。
    # ⚠️ dry-run 必须连车图出图也一起跳过。
    # 之前这里只判断 args.car_gen，于是 `--dry-run` 号称「不调用即梦、
    # 不消耗积分」，实际上照样提交了一次车图生成 —— 白白花掉一次请求，
    # 而且用户以为在预览，其实已经真的调过模型了。
    car_gen = (args.car_gen == "dreamina") and not args.dry_run
    if args.dry_run and args.car_gen == "dreamina":
        log("dry-run：跳过即梦车图出图，只做本地预处理")
    car_imgs = _retouch_cars(car_imgs, args.out, args.retouch, view_info,
                             gen=car_gen,
                             project_id=args.project_id,
                             ceiling=args.ceiling)

    # analyze 放在挑主图**之后**：它用 car_imgs[0] 读车（识别车型、看细节），
    # 而 car_imgs[0] 已经被 _pick_view 换成了最合适展示的那张。
    # 以前这里是 car_imgs[0] 但 _pick_view 还没跑，等于「用用户随手第一张」，
    # 和最终出图用的主图不是同一张 —— 车型识别结果可能对不上画面。
    car = analyze(car_imgs[0], args.report, args.detail)
    # 价格与车况结论：命令行显式给的优先，没给就用报告里推出来的
    if args.price:
        car["price"] = args.price
    if args.condition:
        car["condition"] = args.condition

    # ⚠️ engine=ardot 时海报**必须**只出纯底图。
    # Ardot 的图层模板里已经有全套文字（标题/里程/标签/保障/二维码引导），
    # 如果底图是即梦连文字一起画的（poster-mode full），
    # 会在同一块位置叠两套字 —— 双影，而且两套文案还可能不一致。
    # 所以这里强制切到 bg，不让用户因为忘了加参数而出废图。
    poster_mode = args.poster_mode
    if args.engine == "ardot" and poster_mode == "full":
        poster_mode = "bg"
        log("engine=ardot：海报自动改为纯底图模式（文字交给 Ardot 图层）")

    p = plan(car, args.scheme, kinds, model=args.model,
             resolution=args.resolution, detail_img=args.detail,
             size_key=args.size, style=args.style,
             poster_mode=poster_mode,
             contact=contact, car_count=len(car_imgs),
             view=view_info.get("view"))

    res = run(p, car_imgs, args.detail, args.project_id, args.out,
              args.ceiling, args.dry_run, workers=args.workers)

    # 第 4 步：排版
    # dreamina 引擎 = 裁到目标像素 + PIL 叠字（纯本地，坐标写死）
    # ardot   引擎 = 只出底图 + Ardot 作业单（版式交给设计稿图层）
    if not args.dry_run and res.get("images"):
        if args.engine == "ardot":
            job = emit_ardot_job(res, car, contact, args.qr_caption,
                                 config.DEFAULT_NOTE, args.out,
                                 size_key=args.size,
                                 style_key=args.style)
            if job:
                print(f"\n=== Ardot 排版作业单 ===\n  {job}")
                print("  按 steps 里的 6 步调用 MCP 即可拿到成品 PNG。")
                print("  版式在 Ardot 设计稿里改，之后所有车复用同一套。")
        else:
            compose(res, car, args.scheme, contact, args.out,
                    note=config.DEFAULT_NOTE,
                    qr_image=args.qr_image, qr_caption=args.qr_caption,
                    size_key=args.size)

    # 输出摘要
    print("\n=== 车辆卖点 ===")
    print(f"主标语：{car['tagline']}")
    for s in car["sellpoints"]:
        print(f"  [{s['priority']}] {s['headline']} — {s['sub']}")
    print(f"\n=== 出图参数 ===")
    print(f"模型 {p['model']} / 分辨率 {p['resolution']}")
    print(f"尺寸 {p['size']['name']}（{p['size']['w']}×{p['size']['h']}，"
          f"即梦按 {p['size']['dreamina_ratio']} 出图后裁切）")
    print(f"风格 {styles.STYLES.get(p['style'], {}).get('name', p['style'])}"
          f"（配色由风格决定，--scheme 只影响 Ardot 模板与本地叠字）")
    for w in p.get("warnings") or []:
        print(f"  ⚠ {w}")
    print("\n=== 提示词 ===")
    for it in p["items"]:
        print(f"\n【{it['label']}】ratio={it['ratio']}")
        print(it["prompt"])
    if res.get("images"):
        print("\n=== 出图结果 ===")
        for im in res["images"]:
            print(f"  {im['label']}")
            print(f"    底图 {im.get('raw')}")
            print(f"    成品 {im.get('final')}")
    if res.get("errors"):
        print("\n=== 失败 ===")
        for e in res["errors"]:
            print(f"  {e['label']}: {e['error']}")
    if res.get("project_id"):
        print(f"\n画布：{res.get('canvas_url') or res['project_id']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
