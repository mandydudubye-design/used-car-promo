#!/usr/bin/env python3
"""prompts.py — 即梦模型/比例/分辨率的基础设施（不含任何审美判断）

════════════════════════════════════════════════════════════
这个文件现在只做一件事：把「我们想要的比例/分辨率」翻译成
「即梦真正支持的枚举值」。没有任何提示词构建逻辑。

────────────────────────────────────────────────────────────
为什么把审美逻辑全部搬走了
────────────────────────────────────────────────────────────
之前这里混着两套提示词系统：
  · 一套是「字号阶梯 + 版式预设 + 坐标计算」的老方案（3400 字）
  · 一套是「风格描述 + 内容提示词」的 Ardot 方案（872 字）

两套并存的结果是：改一处不知道会影响另一处，越改越乱。
现在统一收归 styles.py 一个入口，本文件只负责模型参数。

如果以后要加新的出图方式（比如另一家生图服务），
它的提示词也放进 styles.py，参数映射才放这里。
════════════════════════════════════════════════════════════
"""
from __future__ import annotations


# 即梦实际支持的比例枚举（4:5 不在其中，需就近映射）
SUPPORTED_RATIOS = ["1:1", "3:4", "16:9", "4:3", "9:16", "2:3", "3:2", "21:9"]

# 用户口头比例 → 即梦可用比例
RATIO_MAP = {
    "4:5": "3:4",   # 朋友圈竖版：3:4 最接近，且是主流竖版比例
    "1:1": "1:1",
    "3:4": "3:4",
    "9:16": "9:16",
    "2:3": "2:3",
}

# ════════════════════════════════════════════════════════════
# 模型型号 —— 全 Skill 唯一出处，别的地方一律引用这里
# ════════════════════════════════════════════════════════════
# 分工（2026-12-25 用户确定，别再改回去）：
#   车图基础处理  → CAR_MODEL   = Seedream 5.0 Flash
#   海报/底图出图 → DEFAULT_MODEL = Seedream 5.0 Flash
#
# 为什么两处都用 Flash：
#   Flash 在 2K 下是 0 积分（免费），且 1.5K/2K/4K 三档都支持，
#   比 5.0 Lite（只有 2K/4K）灵活。之前文档写 Lite、代码写 5.5，
#   三个地方各说各话，这次统一。
#
# ⚠️ 提示词里不要写型号名 —— 型号只走参数，不进 prompt。
#
# 实测报价（i2i, 3:4, count=1）：
#   Seedream 5.0 Lite @ 2K  → 0 积分（免费）
#   Seedream 5.0 Flash @ 2K → 0 积分（免费）
#   Seedream 4.7 @ 2K       → 0 积分（免费）
#   Seedream 5.5 @ 1.5K     → 4 积分
#   Seedream 5.5 @ 2K       → 6 积分
DEFAULT_MODEL = "high_aes_general_v50_flash"   # 海报/底图出图
CAR_MODEL = "high_aes_general_v50_flash"       # 车图基础处理（脱背景）
DEFAULT_RESOLUTION = "2K"

# 各模型支持的分辨率（以 dreamina model ls 的实时结果为准）
MODEL_RESOLUTIONS = {
    "seedream_5.0_lite": ["2K", "4K"],
    "seedream_5.0_flash": ["1.5K", "2K", "4K"],
    "high_aes_general_v50_flash": ["1.5K", "2K", "4K"],
    "seedream_4.7": ["1K", "2K", "4K"],
    "seedream_5.5": ["1.5K", "2K", "3K"],
    "seedream_5.0_pro": ["1.5K", "2K", "4K"],
}

# 已知免费模型（2K 报价 0 积分）
FREE_MODELS = {
    "seedream_5.0_lite": "Seedream 5.0 Lite",
    "high_aes_general_v50_flash": "Seedream 5.0 Flash",
    "seedream_4.7": "Seedream 4.7",
}


def resolve_ratio(ratio: str) -> str:
    """把目标比例映射到即梦支持的枚举值。"""
    r = RATIO_MAP.get(ratio, ratio)
    return r if r in SUPPORTED_RATIOS else "3:4"


def resolve_resolution(resolution: str, model: str = DEFAULT_MODEL) -> str:
    """把期望分辨率映射到该模型真正支持的档位。

    例如对 5.0 Lite 请求 1.5K，会回落到它支持的 2K；
    对 5.5 请求 2K 则原样保留。
    """
    supported = MODEL_RESOLUTIONS.get(model, ["2K"])
    if resolution in supported:
        return resolution
    order = ["1.5K", "2K", "3K", "4K"]
    try:
        idx = order.index(resolution)
    except ValueError:
        return supported[0]
    for cand in order[idx:]:
        if cand in supported:
            return cand
    return supported[-1]


def assert_no_hex(prompt: str, where: str = "") -> str:
    """检查提示词里没有十六进制色号。

    Seedream 会把 #CC1333 这类色号当成要印上去的文字直接画出来，
    实测在车牌上出现过「会CC1333」。这里做硬性拦截，防止再犯。
    """
    import re
    m = re.search(r"#[0-9A-Fa-f]{3,8}\b", prompt)
    if m:
        raise ValueError(
            f"提示词{where}含十六进制色号 {m.group(0)}，会被模型当成文字画出来。"
            "请改用中文颜色描述（如「高饱和正红色」）。"
        )
    return prompt


# ── 型号能力查询（给 ardot / gen_car_transparent 用，避免各写一份）──
# 支持 background: transparent 直出透明底的模型（background 字段不是 forbidden）
ALPHA_MODELS = {"seedream_5.5", "jm_image_model_gg_bp_3"}


def supports_alpha(model: str) -> bool:
    """该模型能否直接出透明底（省掉本地抠图那一步）。"""
    return model in ALPHA_MODELS


def model_name(model: str) -> str:
    """给人看的型号名。"""
    return FREE_MODELS.get(model, MODEL_RESOLUTIONS.get(model) and model or model)
