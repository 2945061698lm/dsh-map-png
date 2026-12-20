<div align="center">

# dsh-map-png

**把本地地理数据，直接排成能放进论文的地图。**

DeepSeek Harness 的本地、纯 Python 出图插件：给一份矢量或栅格数据，自动完成数据范围、投影、连排版式、图例、比例尺、经纬网和标注避让。

[![Release](https://img.shields.io/github/v/release/2945061698lm/dsh-map-png?display_name=tag)](https://github.com/2945061698lm/dsh-map-png/releases/latest)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.10%E2%80%933.13-3776AB)](https://www.python.org/)
[![DSH plugin](https://img.shields.io/badge/DeepSeek%20Harness-plugin-5b5bd6)](https://github.com/2945061698lm/dsh-map-png)

</div>

![合成行政区示例](examples/demo-admin-150dpi.png)

<p align="center"><sub>仓库自带示例：合成行政区（甲区—己区），不是真实行政区；由本插件生成。</sub></p>

## 为什么用它

出地图往往不是难在“画一个多边形”，而是难在一份研究图要同时满足很多规矩：范围要贴数据、格与格要一样大、图例要占空白角、比例尺不能挤、经纬度要放框外、县名不能互相压住。

`dsh-map-png` 把这些做成一套**可复现、可选择的制图流程**：

| 你会遇到的问题 | 插件怎么做 |
| --- | --- |
| 数据范围带一堆投影空白 | 取有效数据的紧边界，四周只留 1 mm 纸面安全边 |
| 研究图由助手随便选风格 | 先把投影和制图形式给你选；没有你的确认，不渲染 |
| m×n 连排每格都重复图例和比例尺 | 支持整组共享图例、整版一次比例尺/指北针 |
| 连续指标不知道该放什么图例 | 连续色带（下方或右侧，支持按行），颜色与数值同一映射 |
| 改一版就要重新手摆一遍 | 数据 + 制图单 JSON 就能重现同一张图 |
| 数据不能上传 | 全部本地运行，不改源文件，不联网 |

## 三步成图

```text
gis_map_inspect
  │  数据事实 + projectionSuggestions + cartographyChoices
  │  + userFacingChoiceCard（可直接发给你看的中文方案卡）
  ▼
你选择：投影 · 方向表达 · 图框 · 比例尺
  │
  ▼
gis_map_render
  │  检查 spec.cartography + spec.userConfirmation
  ▼
PNG 300 dpi ／ 可选 PDF、SVG
```

直接把数据交给助手，说一句即可：

> 用 dsh-map-png，把这份数据出成一张带经纬网的 300 dpi 地图。

或者做复杂一点：

> 用 dsh-map-png，把这 56 个县的三期指标做成 3×2 连排；每行一套连续色带，整版一个比例尺。

### 制图权在你手里

`gis_map_inspect` 会返回一张中文**制图方案卡**，包括：

- 若是地理坐标：3 个投影候选（UTM / CGCS2000 3°带 / 中国 Albers），带推荐和理由；
- 所有数据都有：**方向表达**（经纬网式 / 指北针式 / 无方向元素）、**图框**（双线 / 单线 / 无图框）、**比例尺**（要 / 不要）。

你回复一次后，助手才把选择写成 `spec.cartography`，并写入确认回执：

```json
{
  "userConfirmation": {
    "confirmed": true,
    "reply": "用户的原话或勾选结果"
  }
}
```

没有确认回执，`gis_map_render` 返回 `user_confirmation_required` 和完整选项，不会因为助手自己把 JSON 填满就出图。**方案确认后直接成最终图，不再自动跑一轮低清预览让你审核。**

## 能做什么

- **单幅 & m×n 连排**：规则网格自动排版；页面高度由内容自动计算，不手摆像素。
- **安全投影**：地理坐标先给候选投影，选定后在内存中重投影（`crsInfo.reprojected`），并报告往返误差和距离核对；源文件不动。
- **紧数据范围**：有效数据的真实边界 + `edgePadMm` 安全冗余；地理坐标显示时修正 `1/cos(中纬度)` 纵横比。
- **经纬网 / 图框**：度数字在框外，左右纬度竖排；经纬网与指北针互斥；双线图廓可选。
- **图例**：`legend.placement:"auto"` 会用数据占位网格找框内空白角；`sharedLegend` / `sharedLegends` 支持整组共用的离散分类图例、连续色带，以及按行放在下方或右侧的色带。
- **连续数据**：矢量 `type:"continuous"` 连续填色，色带与数据使用同一 cmap / 数值范围。
- **比例尺（0.6.1）**：`km` 单独放在条形右端之后，数字可整体放在条上方或下方；长度按**单幅格宽**取圆整值，字号和条高按单格短边缩放；整版位置默认右下 / 可左下。
- **标注避让**：按真实文字包围盒避开面、点、图例和其它标注；可 `only` / `exclude` / `overrides` 手动点名、偏移、加引线。
- **输出**：PNG 300 dpi；`exportFormats:["pdf","svg"]` 再输出矢量 PDF/SVG。
- **可核对**：返回 `warnings`、`crsInfo`、`labelStats`、`gapActualVisibleMm`、`groupFurniture`、`scaleBarStyleUsed`、`legendLayout` 等，不靠猜。

### 比例尺：位置按整版，大小按单幅

```json
{
  "scaleBarStyle": {
    "labelPosition": "below",
    "segments": "auto",
    "length": "auto",
    "unit": "auto"
  }
}
```

```text
       0        100        200
  ██████████░░░░░░░░░░ km
```

- `labelPosition: "below" | "above"` 控制数字在条形下方或上方；
- **单位 `km` / `m` 是独立文字，只放在条形右端之后**，不并进最后一个刻度数字；
- 长度目标 = 单幅格子宽度的 36%，再取 `1 / 2 / 2.5 / 5 × 10ⁿ` 的圆整值；
- `segments: "auto"` 够宽时画四段交替黑白条，标 `0 / 中点 / 端点`；
- 字号、条高、指北针大小仍按单幅短边 `S = min(cell_w, cell_h)` × `decorScale`——**整版只决定比例尺的位置，不用整页宽度决定它的大小**。

## 安装

### 1. 准备 Python 环境

需要 Python 3.10–3.13（Windows + Python 3.13 已实测）。建议新建一个虚拟环境：

```powershell
git clone https://github.com/2945061698lm/dsh-map-png.git
cd dsh-map-png
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

依赖是常见的 Python 地理栈：`geopandas`、`shapely`、`pyproj`、`rasterio`、`matplotlib`、`Pillow`、`pandas`、`numpy`。

### 2. 装进 DeepSeek Harness

在 DSH 的**插件管理**里选择“本地 bundle / 添加插件”，指向整个 `dsh-map-png` 目录（不是只复制 `index.js`）。它包含：

- `package.json` 中的 `dsh.bundle` 声明；
- 工具 `gis_map_inspect`、`gis_map_render`；
- 技能 `dsh-map-png`。

目录式安装是链接到该目录的：**移动、改名或删除目录会让插件失效**。

如果系统里有多个 Python，设置 `PNGMAP_PYTHON` 指向装了依赖的那个 `python.exe` 最稳：

```powershell
setx PNGMAP_PYTHON "C:\Path\to\venv\Scripts\python.exe"
```

设置后重新打开 DSH。

## 用示例快速验证

仓库自带合成数据（不含任何真实研究区）：

```powershell
python -X utf8 engine/map_engine.py request.json result.json
```

`request.json`：

```json
{
  "action": "render",
  "specPath": "examples/demo-admin.json",
  "outPath": "demo-admin-150dpi.png",
  "dpi": 150
}
```

`outPath` 相对制图单所在目录解析；省略时会写到制图单同目录的同名 PNG。运行后看 `result.json` 的 `ok` / `png` / `warnings`。

也可直接看 [`examples/demo-admin.json`](examples/demo-admin.json)：一份完整制图单，演示合成行政区、经纬网、双线图廓、图例、比例尺、确认回执和整版附件。

**完整参数与边界条件**在 [`skill/SKILL.md`](skill/SKILL.md)；变化记录在 [`CHANGELOG.md`](CHANGELOG.md)。

## 常用输出核对

```text
ok: true
warnings: []                         ← 有 warning 要先看
layout.gapActualVisibleMm             ← 看得见的格间距，不是结构空隙
crsInfo.reprojected / roundTrip      ← 是否重投影、误差多少
legendLayout / groupFurniture        ← 图例、比例尺实际在哪
labelStats.placed / skipped          ← 标注放了多少、跳过多少
exportFiles                           ← PDF / SVG 路径（若请求）
```

## 已知限制

- 只支持**规则 rows×columns 网格**；不支持不规则自由拼版、位置示意图 / inset。
- 一个整版只有一个共用比例尺；不支持每个 panel 各自不同比例尺。
- 右侧色带栏统一宽度（默认 18 mm），同一行建议只放一条。
- 标注避让是贪心算法，不是全局最优；自动标注不加引线；没有沿线标注。
- 框内图例占位、单幅附件选位用 220 列数据占位网格，不是逐像素保证；可用 `placement` / `corner` 手动兜底。
- 无齿形刻度带；双线图廓内缩 0.8 mm，`edgePadMm` 调得比它小可能压到边框带。
- 无交互式地图、无 Web 界面；它是在 DSH 对话里调用的**地图排版引擎**，不是 GIS 编辑器。

## 开发与测试

```powershell
python -X utf8 tests/test_v06_features.py
python -X utf8 tests/test_geographic_aspect.py
```

- `engine/map_engine.py`：渲染内核（`inspect` + `render`）。
- `skill/SKILL.md`：给助手的制图规范，也是完整制图单参考。
- `index.js` / `cordis.patch.yml`：DSH 插件入口。
- `examples/`：合成示例数据、制图单、示例图。
- `tests/`：确认回执、投影/形式门禁、可见间距、整版附件、比例尺、共享图例、连续色带、PDF/SVG 回归。

欢迎在 [GitHub Issues](https://github.com/2945061698lm/dsh-map-png/issues) 报问题、给建议。

## 许可

**MIT**，见 [LICENSE](LICENSE)。第三方 Python 包遵循各自许可证；`engine/reference-palettes.json` 中记录了参考色表的公开来源，使用前请核对原规范。

---

<sub>dsh-map-png · v0.6.1 · local · pure Python · built for maps that need to be taken seriously.</sub>
