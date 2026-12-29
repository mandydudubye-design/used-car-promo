#!/usr/bin/env python3
"""car_prep.py — 车图基础处理：本地色彩预处理 + 即梦 Seedream 5.0 Flash 出图

════════════════════════════════════════════════════════════
这个模块解决什么问题
════════════════════════════════════════════════════════════
2026-12-25 用户明确要求：**车图的基础处理要用即梦生图，用 Seedream 5.0 Flash**。

而之前的 `retouch.py` 只做纯本地像素调整（白平衡 / 色阶 / 锐化），
根本没过模型。问题是本地调整只能修「颜色偏、发灰、糊」，
修不了「背景杂乱、地面难看、角度平淡」—— 这些必须靠生图模型重画背景与光影。

所以现在是**两段式**：

  第一段 retouch.py（本地，0 积分）
      白平衡 → 色阶 → 对比饱和 → 锐化 → 按需重排构图
      目的：把「素材」修成「能喂给模型的干净参考图」。
      为什么不跳过这段：模型只会照着参考图的气质画，
      参考图偏暗偏蓝，出来还是一层灰。本地修一次，模型才不会跟着错。

  第二段 即梦 Seedream 5.0 Flash（生图，2K 免费）
      用修好的图当参考图，出「干净背景 + 专业光影」的车图。
      这是用户要的那一步：背景换成影棚/户外，车本身不动。

════════════════════════════════════════════════════════════
铁律：车辆绝不交给 AI 重绘
════════════════════════════════════════════════════════════
参考图必须是**实拍图**，提示词里必须锁死「保持造型、比例、细节不变」。
格栅、车标、货厢比例一旦被改，客户到店对不上，信任直接崩。

所以提示词（styles.car_only_prompt）做三件事：
  1. 声明「这是同一台车」，逐项列出不能变的部位
  2. 只允许改背景与光影，不允许改车
  3. 车牌留空白色块，等本地 plate_brand 贴品牌牌
     （AI 画车牌实测会糊成团、编造数字、甚至把色号当文字印上去）

════════════════════════════════════════════════════════════
车牌处理：默认不交给 AI
════════════════════════════════════════════════════════════
默认 `plate_ref=True` —— 额外挂一张车牌设计稿给模型，
让它把品牌牌画在**原车牌的真实位置**上。

为什么默认走这条路（2026-12-25 用户反馈修正）：
  旧做法是「让 AI 把车牌抹白 → 本地按车身比例猜位置贴牌」。
  抹牌的同时把「车牌在哪、什么透视」也抹掉了，本地只能猜，
  车图角度一变就贴歪（用户原话：logo 车牌没在车牌上）。

现在模型同时拿到「车图 + 车牌设计稿」，
位置/尺寸/透视/倾斜全部由它从车图里判断，不需要任何锚点。

用法：
    # 单张
    python3 car_prep.py 车图.jpg

    # 多张（同一台车的多个角度，一起作参考能显著降低结构画错）
    python3 car_prep.py 车1.jpg 车2.jpg 车3.jpg

    # 指定输出目录 / 关掉即梦这一步（只做本地修图）
    python3 car_prep.py 车图.jpg --out output --no-gen
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import prompts  # noqa: E402
import retouch  # noqa: E402
import styles  # noqa: E402

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_OUT = os.path.join(SKILL_DIR, "output")


def _log(msg: str) -> None:
    print(f"[car-prep] {msg}", file=sys.stderr, flush=True)


def prep(car_imgs: list[str], out_dir: str, level: str = "light",
         gen: bool = True, model: str | None = None,
         resolution: str | None = None, ratio: str = "3:4",
         plate_ref: bool = True, ceiling: int = 30,
         project_id: str | None = None) -> dict:
    """车图基础处理主流程。返回 {local, generated, cutout, ...}。

    car_imgs：同一台车的多张原图（第一张是主图）
    level   ：本地预处理档位 none / light / full
    gen     ：是否再交给即梦出图（False = 只做本地修图）
    model   ：默认 prompts.CAR_MODEL（Seedream 5.0 Flash）
    """
    model = model or prompts.CAR_MODEL
    resolution = resolution or prompts.DEFAULT_RESOLUTION
    os.makedirs(out_dir, exist_ok=True)

    result: dict = {"model": model, "resolution": resolution,
                    "local": [], "generated": None, "cutout": None,
                    "warnings": []}

    # ── 第一段：本地预处理 ──
    _log(f"本地预处理：{retouch.describe(level)}")
    local_paths: list[str] = []
    for i, p in enumerate(car_imgs):
        if not os.path.exists(p):
            raise FileNotFoundError(f"车图不存在：{p}")
        is_main = (i == 0)
        reframe = None if level != "full" else is_main
        try:
            o, steps = retouch.process(p, os.path.join(out_dir, "car_src"),
                                       level, reframe=reframe)
        except Exception as e:
            _log(f"  ⚠ {os.path.basename(p)} 本地处理失败（{e}），原图直传")
            local_paths.append(p)
            continue
        local_paths.append(o)
        tag = "主图" if is_main else f"参考{i + 1}"
        _log(f"  · {tag} {os.path.basename(p)} → {os.path.basename(o)}")
        for s in steps:
            _log(f"      {s}")
    result["local"] = local_paths

    if not gen:
        _log("已关闭即梦出图（--no-gen），只用本地预处理结果")
        return result

    # ── 第二段：即梦 Seedream 5.0 Flash 出图 ──
    import dreamina

    acc = dreamina.ensure_auth()
    _log(f"即梦账号 {acc.get('displayName')}，可用积分 {acc.get('availableCredits')}")
    _log(f"模型 {model}（{prompts.model_name(model)}），分辨率 {resolution}")

    pid = project_id or dreamina.current_canvas()
    if not pid:
        pid, url = dreamina.create_canvas("车图基础处理")
        result["canvas_url"] = url
        _log(f"已新建画布 {pid}")
    else:
        _log(f"使用画布 {pid}")
    result["project_id"] = pid

    ref_nodes = []
    for i, p in enumerate(local_paths, 1):
        nid = dreamina.upload(p, pid, f"车辆实拍图{i}")
        ref_nodes.append(nid)
        _log(f"  上传 车图{i} → {nid}")

    # 车牌设计稿默认挂上（plate_ref=True）：
    # 模型从车图里认出原车牌位置，再照设计稿把它画成品牌牌。
    # 这样位置和透视都由模型判断，不再依赖硬编码锚点。
    car_ref_count = len(ref_nodes)
    if plate_ref:
        import brand
        import plate_brand
        scheme = brand.get("black-red")
        plate_png = os.path.join(out_dir, "plate_ref.png")
        plate_brand.make_plate_face(scheme, 1200, 400, logo_path=None,
                                    text="会享福二手车").save(plate_png)
        pnid = dreamina.upload(plate_png, pid, "车牌设计稿")
        ref_nodes.append(pnid)
        _log(f"  上传 车牌设计稿 → {pnid}")
        # 2026-12-25 用户要求：车牌必须画在原车牌位置。
        # 只有让模型拿到车牌设计稿，它才知道该画在哪 ——
        # 本地贴牌是「按车身比例猜位置」，角度一变就歪。
        _log(f"  车牌交给模型画（参考图第 {len(ref_nodes)} 张）")

    prompt = styles.car_only_prompt(
        car_refs=car_ref_count,
        keep_plate_text=False,
        bg="white",              # Flash 不支持 background 字段，走绿幕 + 本地抠图
        plate_ref=plate_ref,
    )
    _log(f"提示词 {len(prompt)} 字")

    raw_path = os.path.join(out_dir, "car_raw.png")
    _log("提交即梦…")
    job = dreamina.run_job(
        project_id=pid, prompt=prompt, refs=ref_nodes, ratio=ratio,
        title="车图基础处理", out_path=raw_path, model=model,
        resolution=resolution, credit_ceiling=ceiling,
        background="transparent" if prompts.supports_alpha(model) else None,
    )
    result["generated"] = job["path"]
    result["resource_id"] = job.get("resourceId")
    _log(f"  出图完成 → {job['path']}")

    # ── 透明底：能直出就直接校验，不能就本地抠 ──
    if prompts.supports_alpha(model):
        from PIL import Image
        im = Image.open(job["path"])
        if im.mode in ("RGBA", "LA"):
            result["cutout"] = job["path"]
            _log("  ✓ 模型直出透明底，无需抠图")
            return result

    import gray_cutout
    _log("本地抠图（绿幕底，按色相判断，与亮度解耦）…")
    cut_path = os.path.join(out_dir, "car_cutout.png")
    try:
        r = gray_cutout.cutout(job["path"], cut_path, tol=26.0,
                               shadow_tol=55.0, mode="auto")
        result["cutout"] = cut_path
        _log(f"  背景色 {r['bg']}　透明占比 {r['transparent_ratio']:.1%}")
    except Exception as e:
        msg = f"抠图失败（{e}），保留绿幕底图 car_raw.png"
        _log(f"  ⚠ {msg}")
        result["warnings"].append(msg)

    return result


def main() -> int:
    import argparse
    ap = argparse.ArgumentParser(
        description="车图基础处理：本地色彩预处理 + 即梦 Seedream 5.0 Flash 出图")
    ap.add_argument("car", nargs="+", help="车辆实拍图（可多张，同一台车的不同角度）")
    ap.add_argument("--out", default=DEFAULT_OUT, help="输出目录")
    ap.add_argument("--level", default="light", choices=["none", "light", "full"],
                    help="本地预处理档位：none / light（默认）/ full")
    ap.add_argument("--model", default=prompts.CAR_MODEL,
                    help=f"即梦模型（默认 {prompts.CAR_MODEL}）")
    ap.add_argument("--resolution", default=prompts.DEFAULT_RESOLUTION)
    ap.add_argument("--ratio", default="3:4")
    ap.add_argument("--ceiling", type=int, default=30, help="本次积分上限")
    ap.add_argument("--project-id", help="指定即梦画布 ID")
    ap.add_argument("--plate-ref", action="store_true",
                    help="额外传一张车牌设计稿让模型画（默认关闭，车牌本地贴）")
    ap.add_argument("--no-gen", action="store_true",
                    help="只做本地预处理，不调即梦")
    a = ap.parse_args()

    r = prep(a.car, a.out, level=a.level, gen=not a.no_gen,
             model=a.model, resolution=a.resolution, ratio=a.ratio,
             plate_ref=a.plate_ref, ceiling=a.ceiling,
             project_id=a.project_id)
    print(f"\n本地预处理：{len(r['local'])} 张")
    for p in r["local"]:
        print(f"  {p}")
    if r.get("generated"):
        print(f"即梦出图：{r['generated']}")
    if r.get("cutout"):
        print(f"透明底：{r['cutout']}")
    for w in r.get("warnings") or []:
        print(f"  ⚠ {w}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
