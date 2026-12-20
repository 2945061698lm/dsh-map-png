# dsh-map-png

DeepSeek Harness 的本地纯 Python 地图出图插件。给一份矢量/栅格数据和一张“制图单” JSON，它会按真实数据范围自动排版、配色、加图例/比例尺/经纬网并输出 PNG。

- 纯本机处理，不联网、不上传数据；不需要 QGIS / ArcGIS。
- 输出 PNG（预览 120–150 dpi，成图 300 dpi）。
- 当前版本 **0.5.0**，许可证 **MIT**。

![合成行政区示例](examples/demo-admin-150dpi.png)

*仓库自带示例为合成数据（甲区—己区），不是真实行政区。*

**0.5 投影选择流程**：数据是地理坐标系时，`gis_map_inspect` 返回 `projectionChoiceRequired:true` 与带编号的 `projectionSuggestions`（crs、name、why、recommended），供使用者选择；没有设置 `spec.crs` 的 `gis_map_render` 会返回 `errorCode:"projection_choice_required"` 和同一组选项，不会悄悄出图。把选中的 crs 写入 `spec.crs` 后，引擎在内存中重投影并生成比例尺（`crsInfo.reprojected:true`）。只有明确只要经纬度示意图时才设 `allowGeographic:true`。

## 安装

### 1. Python 依赖

需要 Python 3.10–3.13（在 Windows / Python 3.13 上实测）。在插件目录执行：

```powershell
python -m pip install -r requirements.txt
```

引擎会优先找环境变量 `PNGMAP_PYTHON` 指向的 `python.exe`；没有的话会在 Windows 的常见用户 Python 路径里找，仍找不到就调用 PATH 里的 `python`。如果有多套 Python，设 `PNGMAP_PYTHON` 最稳：

```powershell
setx PNGMAP_PYTHON "C:\Path\to\python.exe"
```

（设置后重开 DSH。）

### 2. 安装到 DeepSeek Harness

把整个 `dsh-map-png-0.5.0` 文件夹解压到固定位置（不要只复制 `index.js`）。它的 `package.json` 已声明 `dsh.bundle.patch`；在 DSH 的插件管理里用本地 bundle 安装/选择这个目录，并确认它已启用：

- `gis_map_inspect`
- `gis_map_render`
- 技能 `dsh-map-png`

也可以在 DSH 里让助手调用插件管理，目标目录用解压后的绝对路径。目录式安装是链接到该目录的：**移动、改名或删掉目录会让插件失效**。

安装后在对话里直接说，例如：

> 用地图出图插件，把这份数据出一张带经纬网的 300 dpi 地图。

## 最小示例（仓库自带合成数据）

`examples/demo-admin.json` 使用同目录的 `examples/demo-admin.geojson`，可用下面的方式重出：

```powershell
# request.json: {"action":"render","specPath":"...\\examples\\demo-admin.json","dpi":150}
python -X utf8 engine/map_engine.py request.json result.json
```

制图单核心字段：

```json
{
  "canvas": { "widthMm": 150, "dpi": 150, "marginMm": 4 },
  "edgePadMm": 1.0,
  "crs": "EPSG:32651",
  "decorScale": 1.0,
  "panels": [{
    "row": 0, "col": 0, "tag": "(a)",
    "layers": [{ "path": "demo-admin.geojson", "style": "..." }],
    "graticule": { "step": 0.5 },
    "scaleBar": true,
    "legend": { "type": "classes", "placement": "auto", "items": [] }
  }]
}
```

完整规则见 `skill/SKILL.md`（安装后以 `dsh-map-png` 技能出现）。要点：

- **范围**：先取栅格有效像元或矢量真实几何的紧边界，再四周固定留 `edgePadMm`（默认 1 mm）的纸面安全冗余；图框线不会压到数据。投影后不再留投影前矩形的影子空白。
- **投影**：地理坐标不再默默按原 CRS 出图——`gis_map_inspect` / `gis_map_render` 返回带编号的 `projectionSuggestions`，使用者选定后把 `crs` 写进 `spec.crs` 才会在内存中重投影。结果 `crsInfo` 有往返误差与距离核对。
- **排版**：给定页宽、数据高宽比、经纬网刻度带后自动算每格地图框和页高；支持单幅和 m×n 规则网格。
- **图面附件比例**：`decorScale` 统一缩放；图例、比例尺、指北针字号/尺寸由地图框短边 S 的比例自动算。
- **图例**：有图框且空白够时，`legend.placement:"auto"` 自动放进框内空白角；否则退回框外下方。框内图例使用半透明白底。
- **经纬网与图框**：`graticule` 开启默认双线图廓；经/纬度数字在框外（左右纬度竖排）并带短刻度线。**有经纬网自动省略指北针**。`frame:{double:false,...}` 可改单线。
- **标注避让**：矢量 `labels` 用真实文字包围盒做贪心避让；`only` / `exclude` / `overrides`（`dxPt`、`dyPt`、`leader:true`）可点名保留、手动偏移并画引线，`labelStats` 报告 placed/skipped/leaders。
- **配色**：`engine/palettes.json` 提供 10 套自选色卡；`engine/reference-palettes.json` 附公开来源的参考色表（出处和状态各有说明，使用前请自行核对原规范）。

## 已知限制

- 只支持规则 rows×columns 网格；不支持自由拼版、位置示意图/inset、顶部共享图例。
- 只出 PNG，不交付 QGIS/ArcGIS 工程文件。
- 双线图廓的内缩默认 0.8 mm；若把 `edgePadMm` 调到比它小，数据可能压到边框带。
- 经纬网外置刻度带目前对所有 panel 统一预留；`edgePadMm` 的 1 mm 是实测默认值，大图/小图可自行在 0–5 内调。
- 标注是贪心框避让，不是全局最优；没有沿线标注。框内图例的占位检测是 220 列低分辨率栅格化，必须看预览。
- 0.4.1 修复了地理坐标（未指定投影）的显示纵横比：格高按 `1/cos(中纬度)` 修正，不会再出现高纬省地图在格内被横向压窄、相邻图看似间距更大的问题。`layout.aspectCorrection` 会报告修正系数。`crs` 仍为 EPSG:4326 时，全省形状的显示比例按中纬度近似。

## 文件说明

| 路径 | 内容 |
|---|---|
| `index.js` / `cordis.patch.yml` / `package.json` | DSH 插件入口和 bundle 声明 |
| `engine/map_engine.py` | 本机 Python 渲染内核（inspect + render） |
| `engine/palettes.json`、`reference-palettes.json` | 自选色卡与带出处的参考色表 |
| `skill/SKILL.md` | 给助手看的制图单规范 |
| `locale/*.json`、`icon.svg` | 插件管理里的标题/描述/图标 |
| `examples/demo-admin.*` | 合成数据、制图单、示例成图 |

## 许可证

代码、文档和自带合成示例按 **MIT** 许可发布，见 `LICENSE`。参考色表文件里记录了各自公开来源和状态；它们不表示对原数据集/规范享有任何额外权利，使用前请遵循原来源要求。第三方 Python 包遵循各自许可证。

