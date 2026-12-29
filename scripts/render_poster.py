#!/usr/bin/env python3
"""render_poster.py — 朋友圈海报渲染（HTML/CSS + Chrome headless 出图）

设计约束（来自实际反馈，勿轻易改动）：
- 只允许一个视觉焦点：抠图车 + 唯一超大标题。
- 车辆必须是实拍抠图，绝不交给 AI 重绘（格栅/车标/货厢比例改了对不上车）。
- 除主标题外所有文字不超过标题的 1/4 大小。
- 右下角必须放联系方式（联系人/手机号/微信号 + 二维码，至少一项）。
"""
from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import tempfile
from string import Template

from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import brand  # noqa: E402

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
FONT = ("-apple-system,BlinkMacSystemFont,'PingFang SC','Hiragino Sans GB',"
        "'Microsoft YaHei',sans-serif")


def b64(path: str) -> str:
    """把本地图片转成 data URI，避免 Chrome 读取本地文件的权限问题。"""
    ext = os.path.splitext(path)[1].lower().lstrip(".") or "png"
    mime = {"jpg": "jpeg", "jpeg": "jpeg", "png": "png", "webp": "webp"}.get(ext, "png")
    with open(path, "rb") as f:
        return f"data:image/{mime};base64," + base64.b64encode(f.read()).decode()


def trim_transparent(src: str, dst: str, pad: int = 2) -> str:
    """裁掉透明 PNG 的空白边，让车辆填满可用空间。"""
    with Image.open(src) as im:
        im = im.convert("RGBA")
        bbox = im.getbbox()
        if not bbox:
            im.save(dst)
            return dst
        x0, y0, x1, y1 = bbox
        x0 = max(0, x0 - pad)
        y0 = max(0, y0 - pad)
        x1 = min(im.width, x1 + pad)
        y1 = min(im.height, y1 + pad)
        im.crop((x0, y0, x1, y1)).save(dst)
    return dst


def make_qr(data: str, dst: str, box: int = 10) -> str:
    """生成二维码 PNG。data 可为微信号、手机号或链接。"""
    import qrcode
    qr = qrcode.QRCode(box_size=box, border=2,
                       error_correction=qrcode.constants.ERROR_CORRECT_M)
    qr.add_data(data)
    qr.make(fit=True)
    qr.make_image(fill_color="black", back_color="white").save(dst)
    return dst


TEMPLATE = Template("""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<style>
*{margin:0;padding:0;box-sizing:border-box}
html,body{width:${W}px;height:${H}px;overflow:hidden}
body{font-family:${FONT};background:${BG_BOTTOM}}
.page{position:relative;width:${W}px;height:${H}px;overflow:hidden;
  padding:${PT}px ${PX}px ${PB}px;display:flex;flex-direction:column}
.bg{position:absolute;inset:0;z-index:0;
  background:radial-gradient(120% 70% at 50% 8%,${BG_TOP} 0%,${BG_MID} 46%,${BG_BOTTOM} 100%)}
.bgimg{position:absolute;inset:0;z-index:1;width:100%;height:100%;
  object-fit:cover;opacity:.94}
.veil{position:absolute;inset:0;z-index:2;
  background:linear-gradient(180deg,${VEIL_T} 0%,${VEIL_M} 34%,
  ${VEIL_M2} 62%,${VEIL_B} 100%)}
.c{position:relative;z-index:5;display:flex;flex-direction:column;height:100%}

.hd{display:flex;align-items:center;justify-content:space-between}
.brand{display:flex;align-items:center}
.brand img{display:block;height:${LGH}px;width:auto;filter:${LOGO_FILTER}}
.seal{display:flex;align-items:center;gap:8px;padding:6px 16px;border-radius:999px;
  border:2px solid ${ACCENT};color:${SEAL_C};background:${SEAL_BG};
  font-size:${SFS}px;font-weight:800;letter-spacing:.06em;white-space:nowrap}

.car{position:relative;flex:1 1 auto;min-height:0;display:flex;
  align-items:flex-end;justify-content:center;margin-top:${CMT}px}
.car img{display:block;max-width:100%;max-height:100%;width:auto;height:auto;
  object-fit:contain;
  filter:drop-shadow(0 ${SHY}px ${SHR}px rgba(0,0,0,.62))}
.ground{position:absolute;left:50%;bottom:${GB}px;transform:translateX(-50%);
  width:${GW}%;height:${GH}px;
  background:radial-gradient(50% 50% at 50% 50%,rgba(0,0,0,.7) 0%,
  rgba(0,0,0,.3) 46%,transparent 76%);
  filter:blur(${GBL}px)}

.hero{margin-top:${HMT}px}
.hero .h1{font-size:${H1}px;line-height:1.02;font-weight:900;color:${TEXT};
  letter-spacing:-.01em;white-space:nowrap}
.hero .h1 em{font-style:normal;color:${ACCENT}}
.hero .sub{margin-top:${SMT}px;font-size:${SUB}px;line-height:1.3;
  font-weight:600;color:${TEXT_DIM};letter-spacing:.02em}

.stat{margin-top:${STT}px;display:flex;align-items:flex-end;gap:${STG}px}
.stat .big{font-size:${STN}px;line-height:1;font-weight:900;color:${TEXT};
  letter-spacing:-.02em;white-space:nowrap}
.stat .big small{font-size:${STU}px;font-weight:700;margin-left:4px}
.stat .div{width:1px;height:${STDH}px;background:${DIV_C}}
.stat .side{font-size:${STS}px;line-height:1.5;color:${TEXT_DIM};
  font-weight:500;padding-bottom:6px}

.pl{margin-top:${PTT}px;display:flex;gap:${PG}px;flex-wrap:nowrap}
.pl span{flex:0 0 auto;padding:7px 15px;border-radius:7px;
  border:1.4px solid ${PILL_BORDER};color:${PILL_TEXT};
  background:${PILL_BG};
  font-size:${PFS}px;font-weight:700;letter-spacing:.02em;white-space:nowrap}

.ft{margin-top:auto;padding-top:${FPT}px;display:flex;align-items:flex-end;
  justify-content:space-between;gap:16px}
.ft .l{flex:1 1 auto;min-width:0}
.ft .rule{height:2px;background:linear-gradient(90deg,${ACCENT},
  ${ACCENT_FADE});margin-bottom:${RMB}px}
.ft .w{font-size:${WFS}px;font-weight:800;color:${ACCENT_2};line-height:1.35}
.ft .n{margin-top:6px;font-size:${NFS}px;color:${NOTE_C};line-height:1.4}

.ct{flex:0 0 auto;display:flex;align-items:center;gap:${CQG}px}
.ct .txt{text-align:right}
.ct .who{font-size:${CNF}px;font-weight:700;color:${TEXT};line-height:1.35;
  white-space:nowrap}
.ct .tel{font-size:${CTF}px;font-weight:900;color:${ACCENT};line-height:1.25;
  white-space:nowrap;letter-spacing:.01em}
.ct .wx{font-size:${CNF}px;color:${TEXT_DIM};line-height:1.35;
  white-space:nowrap}
.ct .qr{flex:0 0 auto;padding:6px;background:#fff;border-radius:8px;
  border:2px solid ${ACCENT}}
.ct .qr img{display:block;width:${QRS}px;height:${QRS}px}
</style></head>
<body><div class="page">
  <div class="bg"></div>
  ${BGIMG}
  <div class="veil"></div>
  <div class="c">
    <div class="hd">
      <div class="brand">${BRANDHTML}</div>
      ${SEAL}
    </div>

    <div class="car">
      <div class="ground"></div>
      <img src="${CARIMG}" alt="car">
    </div>

    <div class="hero">
      <div class="h1">${H1HTML}</div>
      <div class="sub">${SUBHTML}</div>
    </div>

    <div class="stat">
      <div class="big">${STAT_BIG}</div>
      <div class="div"></div>
      <div class="side">${STAT_SIDE}</div>
    </div>

    <div class="pl">${PILLS}</div>

    <div class="ft">
      <div class="l">
        <div class="rule"></div>
        <div class="w">${WARRANTY}</div>
        <div class="n">${NOTE}</div>
      </div>
      <div class="ct">
        <div class="txt">${CONTACT}</div>
        <div class="qr"><img src="${QRIMG}" alt="qr"></div>
      </div>
    </div>
  </div>
</div></body></html>""")


def _hex2rgba(h: str, a: float) -> str:
    h = h.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return f"rgba({r},{g},{b},{a})"


def _mix(h1: str, h2: str, t: float) -> str:
    """两个十六进制色按 t 线性混合。"""
    a = [int(h1.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4)]
    b = [int(h2.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4)]
    return "#" + "".join("%02X" % int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def build_html(
    car: dict, car_png: str, out_html: str,
    layout: str = "4:5", bg_png: str | None = None,
    contact: dict | None = None, scheme: str = "brand-red",
    logo_path: str | None = None, brand_text: str = "会享福二手车",
    note: str = "检测依据 GB7258-2017 等国家标准 · 以门店书面协议为准",
) -> str:
    """生成海报 HTML。contact 至少含一种联系方式。"""
    contact = contact or {}
    who = contact.get("name") or ""
    tel = contact.get("phone") or ""
    wx = contact.get("wechat") or ""
    qr_data = contact.get("qr_data") or wx or tel
    if not (tel or wx):
        raise ValueError("必须提供至少一种联系方式（phone 或 wechat）")

    pal = brand.get(scheme)
    bg_top, bg_bot = pal["bg_top"], pal["bg_bottom"]
    is_light = pal["key"] == "brand-light"

    # 遮罩层：深底压暗、浅底提亮，保证文字对比度
    if is_light:
        veil = dict(VEIL_T=_hex2rgba("#FFFFFF", .35), VEIL_M=_hex2rgba("#FFFFFF", .10),
                    VEIL_M2=_hex2rgba("#FFFFFF", .25), VEIL_B=_hex2rgba("#FFFFFF", .72))
    else:
        veil = dict(VEIL_T=_hex2rgba(bg_bot, .55), VEIL_M=_hex2rgba(bg_bot, .12),
                    VEIL_M2=_hex2rgba(bg_bot, .35), VEIL_B=_hex2rgba(bg_bot, .92))

    # 尺寸与字号
    if layout == "4:5":
        W, H = 1080, 1350
        P = dict(PT=52, PX=56, PB=44, SFS=24, CMT=8,
                 H1=126, SUB=34, STN=78, STU=32, STS=26, STDH=72, STT=22, STG=26,
                 PFS=27, PTT=20, PG=12, HMT=6, SMT=14,
                 FPT=22, RMB=14, WFS=30, NFS=19, CQG=18, CNF=23, CTF=34, QRS=132,
                 LGH=46,
                 SHY=26, SHR=44, GB=6, GW=76, GH=40, GBL=26)
    elif layout == "1:1":
        W, H = 1080, 1080
        P = dict(PT=40, PX=50, PB=34, SFS=21, CMT=4,
                 H1=76, SUB=29, STN=62, STU=27, STS=23, STDH=60, STT=16, STG=22,
                 PFS=24, PTT=15, PG=10, HMT=2, SMT=11,
                 FPT=16, RMB=11, WFS=26, NFS=17, CQG=15, CNF=21, CTF=29, QRS=116,
                 LGH=38,
                 SHY=22, SHR=38, GB=4, GW=72, GH=32, GBL=22)
    else:
        raise ValueError("layout 只支持 4:5 或 1:1")

    hero_h = car["tagline"].split("·")[0].strip()
    hero_sub = car["tagline"].split("·")[1].strip() if "·" in car["tagline"] else "检测认证 · 车况透明"
    h1html = hero_h

    specs = dict(car["specs"])
    mileage = specs.get("里程", "")
    stat_big = mileage
    side_bits = []
    for k in ("上牌", "燃料", "排放", "马力", "驱动"):
        if specs.get(k):
            side_bits.append(f"{k} {specs[k]}")
    stat_side = "<br>".join(side_bits[:3])

    pills = "".join(f"<span>{x}</span>" for x in (car.get("exclusions") or [])[:4])

    tmpd = tempfile.mkdtemp(prefix="pos_")
    trimmed = os.path.join(tmpd, "car_trim.png")
    trim_transparent(car_png, trimmed)

    car_uri = b64(trimmed)
    bg_uri = f'<img class="bgimg" src="{b64(bg_png)}" alt="">' if bg_png and os.path.exists(bg_png) else ""
    qr_png = os.path.join(tmpd, "qr.png")
    make_qr(qr_data, qr_png, box=10)
    qr_uri = b64(qr_png)

    # 页眉：优先用品牌 logo 图片，缺图时退回文字
    lp = logo_path or os.path.join(SKILL_DIR, "assets", "会享福二手车.png")
    if os.path.exists(lp):
        brandhtml = f'<img src="{b64(lp)}" alt="{brand_text}">'
    else:
        brandhtml = f'<span style="font-size:{P["LGH"]*0.56:.0f}px;font-weight:800;color:{pal["text"]}">{brand_text}</span>'

    seal = f'<div class="seal">{car["grade"]} 级车况</div>' if car.get("grade") else ""

    contact_html = ""
    if who:
        contact_html += f'<div class="who">{who}</div>'
    if tel:
        contact_html += f'<div class="tel">{tel}</div>'
    if wx:
        contact_html += f'<div class="wx">微信 {wx}</div>'

    html = TEMPLATE.substitute(
        W=W, H=H, FONT=FONT,
        BG_TOP=bg_top, BG_MID=_mix(bg_top, bg_bot, .45), BG_BOTTOM=bg_bot,
        TEXT=pal["text"], TEXT_DIM=pal["text_dim"],
        ACCENT=pal["accent"], ACCENT_2=pal["accent_2"],
        ACCENT_FADE=_hex2rgba(pal["accent"], 0),
        PILL_BORDER=pal["pill_border"], PILL_TEXT=pal["pill_text"],
        PILL_BG=_hex2rgba(pal["pill_border"], .10),
        DIV_C=_hex2rgba(pal["text"], .22),
        NOTE_C=_hex2rgba(pal["text"], .46),
        SEAL_C=pal["accent"], SEAL_BG=_hex2rgba(pal["accent"], .12),
        LOGO_FILTER="none" if not is_light else "invert(1) brightness(0.15)",
        BRANDHTML=brandhtml, SEAL=seal,
        BGIMG=bg_uri, CARIMG=car_uri, QRIMG=qr_uri,
        H1HTML=h1html, SUBHTML=hero_sub,
        STAT_BIG=stat_big, STAT_SIDE=stat_side, PILLS=pills,
        WARRANTY=car.get("warranty") or "90 天回购保障",
        NOTE=note, CONTACT=contact_html,
        **veil, **P,
    )
    with open(out_html, "w", encoding="utf-8") as f:
        f.write(html)
    return out_html


def shoot(html_path: str, out_png: str, width: int, height: int, scale: int = 2) -> str:
    """Chrome headless 截图，再降采样到目标尺寸。"""
    tmp = out_png + ".raw.png"
    cmd = [
        CHROME, "--headless=new", "--disable-gpu", "--no-sandbox",
        "--hide-scrollbars", "--force-device-scale-factor=%d" % scale,
        "--run-all-compositor-stages-before-draw",
        "--virtual-time-budget=4000",
        f"--window-size={width},{height}",
        f"--screenshot={tmp}",
        "file://" + os.path.abspath(html_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    if not os.path.exists(tmp):
        raise RuntimeError("截图失败：" + (proc.stderr or "")[:500])
    with Image.open(tmp) as im:
        im = im.convert("RGB")
        if im.size != (width, height):
            im = im.resize((width, height), Image.LANCZOS)
        im.save(out_png, quality=95)
    os.remove(tmp)
    return out_png


if __name__ == "__main__":
    # 调试入口：python3 render_poster.py car.png out.png 4:5 [bg.png]
    car_png = sys.argv[1]
    out = sys.argv[2]
    layout = sys.argv[3] if len(sys.argv) > 3 else "4:5"
    bg = sys.argv[4] if len(sys.argv) > 4 else None
    demo = {
        "tagline": "A 级车况 · 提车即干活", "grade": "A",
        "specs": [("里程", "8.15万公里"), ("上牌", "2023 年 07 月"),
                  ("燃料", "CNG 天然气"), ("排放", "国六"),
                  ("马力", "122 马力"), ("驱动", "4×2")],
        "exclusions": ["非事故车", "非水泡车", "非火烧车", "排除调表"],
        "warranty": "90 天回购保障 · 激活可享终身",
    }
    h = build_html(demo, car_png, out + ".html", layout=layout, bg_png=bg,
                   contact={"name": "王经理", "phone": "138-0000-0000",
                            "wechat": "futian-used"})
    wh = (1080, 1350) if layout == "4:5" else (1080, 1080)
    shoot(h, out, *wh)
    print("ok", out)
