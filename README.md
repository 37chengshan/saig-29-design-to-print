<p align="center"><img src="docs/icon.svg" width="64" alt=""></p>
<h1 align="center">设计稿一键出印刷文件</h1>

[在线体验](https://print.citygenius.top/?tab=prepress) · [数命平台总站](https://hub.citygenius.top/) · [演示视频](https://c.wss.ink/f/mrd20r52q6l) · [架构图](docs/architecture.png) · [一页说明](docs/一页说明.md)

设计师把图稿和物料规格配对，按编号生成可交给印厂的 PDF。

## 江岸区蜂鸟创意的使用需求

1. 图稿与尺寸。按物料编号匹配 10 张示例设计稿及尺寸表。客户原稿在本地服务处理，不上传至公开演示站。

2. 印刷文件。按成品尺寸排版，镜像延展出血，绘制裁切线并标注材质。10 份样例的出血为 3 至 10 毫米，嵌入图像的有效分辨率均不低于 300 DPI。

3. 编号与交付。文件名包含物料编号、名称、成品尺寸、出血、材质和数量。可按编号下载单份文件，也可整批导出。

## 多人同时访问

单件出图使用独立的临时目录，可同时操作。批量样例共用输出目录，同名文件会被覆盖；如需重新生成整批样例，请由一人操作，其余人等生成完成后再下载。

## 交付内容

[设计稿](fixtures/designs/) · [物料尺寸表](fixtures/materials_spec.csv) · [10 份成品 PDF](outputs/pdfs/)

## 使用示例

![十份成品](docs/screenshots/01.png)

![出血和裁切框](docs/screenshots/02.png)

![材质与工艺](docs/screenshots/03.png)

![自定义出图](docs/screenshots/04.png)

![手机端](docs/screenshots/05.png)

## 架构

![设计稿一键出印刷文件架构图](docs/architecture.png)

[下载交互图源](docs/architecture.html)（保存后用浏览器打开）

- 前端：原生网页提供物料预览、单件上传与批量下载。
- 后端：FastAPI 通过 `/api/prepress/` 调用 `engine/prepress.py`，用 Pillow、ReportLab、pypdf 和 PyMuPDF 出图与核验。
- 数据：示例图在 `fixtures/designs/`，批量 PDF 和清单保存在 `outputs/pdfs/`。
- 印刷文件在本机生成，无需模型服务。

## 快速开始

准备 Python 3.12。可配置 `HOST`、`PORT` 和 `OFFLINE_MODE`，建议保持离线模式。变量名及示例见 [.env.example](.env.example)。

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
bash start.sh
```

打开 [本地页面](http://127.0.0.1:4194/?tab=prepress)。先检查 M01 预览，再核对 M01 至 M10 的批量文件。用自己的稿件时按实际成品尺寸填写，查看有效 DPI 后再送印。

## 目录与测试

`server/` 提供接口，`engine/` 包含核算和印前处理，`web/` 是网页，`fixtures/` 存放样例，`tests/` 存放测试。

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt pytest ruff
ruff check .
python -m pytest -q
```

## 大幅印刷样稿

M08 展架和 M10 签到墙的成品 PDF 可直接下载。首次批量出图时，程序会用仓库里的底图、字体和尺寸表在本地排版，补齐两张 310 DPI 设计稿。生成需要一些时间和约 400 MB 磁盘空间，再次出图会复用已生成的文件。
