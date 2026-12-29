#!/usr/bin/env python3
"""gen_car_transparent.py — 用原车图作参考，出脱背景车图素材

用法：
    python3 gen_car_transparent.py <ref1> [ref2] [ref3] ...

两条路，按模型能力自动选：
  A. 透明底直出：模型支持 --background transparent（5.5 / N-3.0）
     出图自带 alpha 通道，边缘最干净，不用再抠。
  B. 白底 + 本地抠图：模型不支持该参数（5.0 Flash / 5.0 Lite / 4.7）
     出纯白底图，再跑 vision.cutout() 抠成透明 PNG。

⚠️ 5.0 Flash 的 background 字段在服务端是 forbidden，
   传了会直接报参数非法 —— 所以走 B 路，不是「加了参数没生效」。
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import dreamina
import prompts
import styles
import vision
from PIL import Image


OUT_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "output")

# 支持真透明底直出的模型 —— 统一从 prompts 取，别在这里再写一份
ALPHA_MODELS = prompts.ALPHA_MODELS


def check_alpha(path: str) -> tuple[bool, str]:
    """校验产出是否真的有透明背景。"""
    im = Image.open(path)
    if im.mode not in ("RGBA", "LA"):
        return False, f"mode={im.mode}，没有 alpha 通道"
    a = im.getchannel("A")
    hist = a.histogram()
    total = im.size[0] * im.size[1]
    n0 = hist[0] / total
    n255 = hist[255] / total
    msg = f"{im.size} mode={im.mode}　全透明 {n0:.1%}　全不透明 {n255:.1%}"
    if n0 < 0.05:
        return False, msg + "　⚠ 透明像素过少"
    return True, msg


def main() -> int:
    if len(sys.argv) < 2:
        print("用法：python3 gen_car_transparent.py <ref1> [ref2] ...")
        return 2

    # 模型与分辨率可用环境变量覆盖，默认 5.0 Flash
    model = os.environ.get("CAR_MODEL", prompts.CAR_MODEL)
    resolution = os.environ.get("CAR_RES", "2K")
    ratio = os.environ.get("CAR_RATIO", "3:4")

    use_alpha = model in ALPHA_MODELS
    bg_mode = "transparent" if use_alpha else "white"

    refs_local = sys.argv[1:]

    acc = dreamina.ensure_auth()
    print(f"账号：{acc.get('displayName')}　积分：{acc.get('availableCredits')}")
    print(f"模型：{model}　分辨率：{resolution}　比例：{ratio}")
    print(f"路径：{'A 透明底直出' if use_alpha else 'B 白底出图 + 本地抠图'}")

    # ── 建画布 ──
    proj, url = dreamina.create_canvas("车图素材-脱背景")
    print(f"画布：{proj}\n  {url}")

    # ── 上传参考图 ──
    ref_nodes = []
    for p in refs_local:
        nid = dreamina.upload(p, proj)
        ref_nodes.append(nid)
        print(f"  上传 {os.path.basename(p)} → {nid}")

    # ── 车牌设计稿（排在所有车图之后，让模型把它画进车里）──
    # 用 plate_brand.make_plate_face() 现生成，保证色值/字体和本地贴牌完全一致
    use_plate_ref = os.environ.get("CAR_PLATE_REF", "1") != "0"
    car_ref_count = len(ref_nodes)
    if use_plate_ref:
        import brand
        import plate_brand
        scheme = brand.get(os.environ.get("CAR_PLATE_SCHEME", "black-red"))
        plate_png = os.path.join(OUT_DIR, "plate_ref.png")
        plate_brand.make_plate_face(scheme, 1200, 400,
                                    logo_path=None,
                                    text="会享福二手车").save(plate_png)
        pnid = dreamina.upload(plate_png, proj)
        ref_nodes.append(pnid)
        print(f"  上传 plate_ref.png（车牌设计稿）→ {pnid}")

    # ── 拼提示词 ──
    prompt = styles.car_only_prompt(car_refs=car_ref_count,
                                    keep_plate_text=False, bg=bg_mode,
                                    plate_ref=use_plate_ref)
    print(f"\n提示词 {len(prompt)} 字")

    # ── 出图 ──
    raw_path = os.path.join(OUT_DIR, "car_raw.png")
    print("\n提交即梦...")
    job = dreamina.run_job(
        project_id=proj,
        prompt=prompt,
        refs=ref_nodes,
        ratio=ratio,
        title="车图素材-脱背景",
        out_path=raw_path,
        model=model,
        resolution=resolution,
        credit_ceiling=30,
        background="transparent" if use_alpha else None,
    )
    print(f"  完成：{job['path']}")

    # ── A 路：直接校验 alpha ──
    if use_alpha:
        ok, msg = check_alpha(job["path"])
        print(f"\n{msg}")
        print("  ✓ 透明底有效" if ok else "  ⚠ 透明底有问题，建议改走 B 路抠图")
        return 0 if ok else 1

    # ── B 路：本地抠图 ──
    # ⚠️ 用 gray_cutout 而不是 vision.cutout（2026-12-25 踩坑）：
    #    macOS Vision 的主体分割对「白车 + 浅色底」这种低对比场景不稳定，
    #    抠出来带白毛边、车窗糊成一片。
    # 现在提示词出的是**绿幕底**，抠图按色相判断（G 显著高于 R、B），
    # 与亮度完全解耦，白车/黑车/银车都能稳定抠。
    print("\n本地抠图...")
    import gray_cutout
    cut_path = os.path.join(OUT_DIR, "car_cutout.png")
    r = gray_cutout.cutout(job["path"], cut_path, tol=26.0,
                           shadow_tol=55.0, mode="auto")
    print(f"  背景色 {r['bg']}　透明占比 {r['transparent_ratio']:.1%}")
    ok, msg = check_alpha(cut_path)
    print(f"  {msg}")
    print("  ✓ 抠图完成" if ok else "  ⚠ 抠图结果可疑，请检查")

    # 顺便裁掉透明空白边，方便后续排版
    trimmed = os.path.join(OUT_DIR, "car_cutout_trim.png")
    im = Image.open(cut_path)
    bbox = im.getchannel("A").getbbox()
    if bbox:
        im.crop(bbox).save(trimmed)
        print(f"  裁边后：{Image.open(trimmed).size} → {trimmed}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
