# dsh-map-png

DeepSeek Harness 的本地纯 Python 地图出图插件。给一份矢量/栅格数据和一张“制图单” JSON，它会按真实数据范围自动排版、配色、加图例/比例尺/经纬网并输出 PNG（可选 PDF/SVG）。

- 纯本机处理，不联网、不上传数据；不需要 QGIS / ArcGIS。
- 按地图框短边与 `decorScale` 统一缩放图例/比例尺/指北针；经纬网、矢量标注避让、紧数据范围 + 1 mm 安全冗余、双线图廓。
- 输出 PNG 300 dpi；`exportFormats:["pdf","svg"]` 时额外导出矢量文件。
- 当前版本 **0.6.1**，许可证 **MIT**。

![合成行政区示例](examples/demo-admin-150dpi.png)

*仓库自带示例为合成数据（甲区—己区），不是真实行政区。*

## 怎么用（一次确认，直接成图）

助手先调用 `gis_map_inspect` 查数据。返回里包括：

1. **投影选项**（仅地理坐标）：`projectionSuggestions`，每项带 `option` 编号、`crs`、`name`、`why`、`recommended`。
2. **制图形式**（所有数据）：`cartographyChoices`——`orientation`（经纬网式 / 指北针式 / 无方向元素）、`frame`（双线 / 单线 / 无图框）、`scaleBar`（要 / 不要）。
3. **`userFacingChoiceCard`**：可直接贴给使用者看的中文方案卡。

助手必须把方案卡展示给使用者，等到**明确回复**后，才在制图单里写选择并记下确认回执：

```json
{
  "crs": "EPSG:32651",
  "cartography": { "orientation": "graticule", "frame": "double", "scaleBar": true },
  "userConfirmation": { "confirmed": true, "reply": "用户的原话或勾选结果" }
}
```

然后直接调用 `gis_map_render` 出最终图（默认 300 dpi）。**不再自动先出预览做第二轮审核**；用户主动要求“先看预览”才出低 dpi。

门禁：没选投影/形式时返回 `projection_choice_required` / `cartography_choice_required`；两者都填了但没有合法 `userConfirmation` 时返回 `user_confirmation_required`——不会因为助手自己把值写进 JSON 就放行。确认回执是流程留痕，不是密码学证明：**不能伪造用户回复，也不能把“风格和论文一致”之类的模糊偏好当成已选。**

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

把整个 `dsh-map-png-0.6.1` 文件夹解压到固定位置（不要只复制 `index.js`）。它的 `package.json` 已声明 `dsh.bundle.patch`；在 DSH 的插件管理里用本地 bundle 安装/选择这个目录，并确认它已启用：

- `gis_map_inspect`
- `gis_map_render`
- 技能 `dsh-map-png`

也可以在 DSH 里让助手调用插件管理，目标目录用解压后的绝对路径。目录式安装是链接到该目录的：**移动、改名或删掉目录会让插件失效**。

安装后在对话里直接说，例如：

> 用地图出图插件，把这份数据出一张带经纬网的 300 dpi 地图。

## 0.6.1：比例尺规范化

- 新增顶层 `scaleBarStyle`：`labelPosition: "below" | "above"`（默认 below）、`segments: "auto" | 2 | 4`、`length: "auto" | 数值（地图单位）`、`unit: "auto" | "km" | "m"`。
- **单位不再并进最后数字**：`km` / `m` 单独放在条形右端之后；数字只写 `0 / 100 / 200`，可整体放条形上方或下方，全图统一。
- **位置按整版，大小按单幅**：多图的整版锚点决定比例尺放在整组下方左下/右下；条形长度以单幅地图格宽 `cell_w` 的 36% 为目标，从 `1 / 2 / 2.5 / 5 × 10ⁿ` 选圆整值（例如 4×3 小图选 200 km ≈ 16.6 mm）；字体、条高、指北针仍按单格短边 `S=min(cell_w,cell_h)` 与 `decorScale` 算，不按整页宽度放大。
- `segments:"auto"` 在足够宽时画四段交替黑白条，并标 `0 / 中点 / 端点`；若标签放不下会再选更合适的圆整长度，而不是硬把文字挤在一起。
- 修复 `layout.groupFurnitureBandMm` 不生效：现在优先读取 `groupFurnitureBandMm`（兼容旧的 `groupFurnitureHeightMm`）。结果 `groupFurniture` 增加 `labels / unit / segments / labelPosition / unitWidthMm`，并返回 `scaleBarStyleUsed`。

## 0.6 新增

- **制图方案卡 / 形式门禁 + 用户确认回执**：`spec.cartography` 与 `spec.userConfirmation` 必填。`orientation`、`frame`、`scaleBar` 一起确定；经纬网式必须有单线/双线图框且不再画指北针；指北针式不画经纬网；不能同时开。
- **间距改为可见空白口径**：`gapXMm / gapYMm` 是相邻地图数据 footprint 之间的可见间隙。引擎用 `structGap=max(0, gap−2×edgePadMm)` 反推结构空隙，所以写 `gapXMm:3.5` 就是 3.5 mm，不再变成 5.5 mm。`layout.gapActualVisibleMm` / `gapStructuralMm` 可核对；`edgePadMm` 默认 1 mm 的安全冗余不变。
- **整版级比例尺 / 指北针 `groupFurniture`**：多 panel 时 panel 级 `northArrow` / `scaleBar` 标记自动提升为整版只出一次。指北针在整版左上/右上角格一次；比例尺移出 panel，放在整组下方独立附件带（在 shared legend 上方），默认右下、可左下。可显式 `"groupFurniture":{"northArrow":"top-left","scaleBar":"bottom-right"}`。结果 `groupFurnitureUsed` / `groupFurniture` 可查。单一比例尺只适用于各 panel 同范围、同比例。
- **共享图例升级 `sharedLegends`**：旧的 `sharedLegend` 仍支持 classes 或 colorbar，整组下方一套。新增列表写法，支持 `scope:"all"` 或 `scope:"row:0"`、`placement:"bottom"|"right"`：可给每行各一条连续色带，横向放整组下方，或纵向放整组最右侧（自动预留右栏宽度）。`colorbar` 从来源 panel 的同一 cmap/norm 取色，带 `label`、`ticks`、`tickLabels` 可选。
- **矢量连续填色**：`style.type:"continuous"`（或 `graduated`）+ `field` + `palette/colors` + 可选 `vmin/vmax`；与 `colorbar` 图例共用映射。离散分级仍用 `categorical` + `classes`。
- **PDF / SVG 导出**：顶层 `"exportFormats": ["pdf", "svg"]`，路径见 `exportFiles`。
- **单幅比例尺 + 指北针自动选位**：单 panel 时仍在数据空白里自动选 block（占用率最低、其次更高、再左侧，并避开框内图例角）。结果 `furniturePlacement` 给 corner / occupancy / block。
- **地理坐标显示纵横比修复（0.4.1 起）**：格高按 `1/cos(中纬度)` 修正；`layout.aspectCorrection` 可查。

## 其它功能

- **投影**：`gis_map_inspect` 对地理坐标返回 `projectionSuggestions`（UTM / CGCS2000 3°带 / 中国 Albers）；选定的 `crs` 写进 `spec.crs` 后，引擎在内存中重投影（不改源文件），结果 `crsInfo` 有 `reprojected`、往返误差、距离核对。只有明确要经纬度示意图时才 `allowGeographic:true`。
- **自动排版**：有效数据紧范围 + 1 mm 纸面安全冗余（`edgePadMm`）；经纬网外刻度带；图例优先放框内空白角（`legend.placement:"auto"`）；按数据宽高比算格高、页面高度自动。
- **形式与细节**：双线图廓、经纬网度数字在图框外（左右纬度竖排）、标注避让与手动 `only/exclude/overrides` 引线、`decorScale` 统一缩放。

## 已知限制

- 只支持规则 rows×columns 网格；不支持自由拼版、位置示意图/inset。
- 只有一个整版共用比例尺；不支持每个 panel 各自不同比例尺的混合摆放。
- 右侧色带栏统一宽度（`layout.sharedRightLegendWidthMm`，默认 18 mm），同一行建议只放一条；不支持每行不同宽度右栏。
- 标注是贪心框避让，非全局最优；自动标注不加引线。没有沿线标注。
- 图例框内占位和单幅 furniture 选位基于 220 列低分辨率栅格化，不是逐像素保证。
- 双线图廓内缩 0.8 mm；若 `edgePadMm` 小于它，数据可能压到边框带。没有齿形刻度带。
- 已实测平台 Windows + Python 3.13；其他系统需设 `PNGMAP_PYTHON` 指向带依赖的 Python。

## 开发与测试

- 引擎：`engine/map_engine.py`；技能规范：`skill/SKILL.md`。
- 回归测试：`tests/test_geographic_aspect.py`（地理纵横比 + 投影/形式门禁）、`tests/test_v06_features.py`（确认回执、可见间距、整版附件、比例尺单位/上下列表/单格基准、共享图例、连续色带、PDF/SVG）。
- 示例：`examples/demo-admin.json` 与同目录合成数据 `demo-admin.geojson`；`tests/` 用临时合成的格子数据测试全部功能。
- 公开开源仓库：https://github.com/2945061698lm/dsh-map-png （MIT）。
