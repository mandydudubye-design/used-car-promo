# 福田会享福二手车宣传图 Skill

用车辆实拍图与检测报告生成二手车朋友圈海报 / 小红书套图。

- 车图基础处理与主题底图：即梦 Seedream 5.0 Flash
- 海报图层排版：Ardot
- 默认朋友圈尺寸：1080×1920（9:16）
- 支持 10 套日常 / 节日主题
- 支持有价格 / 无价格两种信息密度
- 车辆位置、文字区、二维码区有独立安全区规则
- 文字颜色按背景实测对比度自动选择

## 给业务同事的安装

```bash
git clone https://github.com/mandydudubye-design/used-car-promo.git
cd used-car-promo
python3 scripts/preflight.py
```

缺 Python 依赖时：

```bash
python3 -m pip install Pillow numpy opencv-python-headless
# 只有需要从联系方式生成二维码时才需要
python3 -m pip install qrcode
```

## 登录与授权

### 即梦 CLI（必须登录业务自己的账号）

```bash
dreamina-canvas auth login
dreamina-canvas auth account
```

即梦 CLI 使用当前电脑当前用户的登录态；谁登录，出图就使用谁的账号和积分。

### Ardot（必须授权）

```bash
python3 scripts/preflight.py --fix
```

按提示在浏览器完成 Ardot OAuth 授权，完成后再次运行 `python3 scripts/preflight.py`，看到“全部就绪”即可。

## 生成海报

交互向导：

```bash
python3 scripts/main.py
```

命令行示例：

```bash
python3 scripts/main.py \
  --car /path/to/car-front45.jpg,/path/to/car-side.jpg,/path/to/car-rear.jpg \
  --report /path/to/inspection-report.jpg \
  --style showroom-light \
  --size moments-9x16 \
  --engine ardot
```

带价格：

```bash
python3 scripts/main.py --car /path/to/car.jpg --report /path/to/report.jpg --price 8.5万起 --style logistics-park --engine ardot
```

只看提示词、不消耗即梦积分：

```bash
python3 scripts/main.py --car /path/to/car.jpg --report /path/to/report.jpg --dry-run
```

## 主题

`showroom-light`、`highway`、`flagship-warm`、`logistics-park`、`concrete`、`fest-year-end`、`fest-midautumn`、`fest-labor`、`fest-cny-stage`、`fest-cny-red`。

## 注意

- 不要把 output、token、日志、原始客户素材或授权文件提交到仓库。
- 海报默认使用项目内固定的小程序码；销售二维码可通过参数传入。
- 正式出图前必须确认当前即梦 CLI 已登录业务自己的账号。
