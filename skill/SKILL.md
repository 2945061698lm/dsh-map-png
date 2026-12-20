# dsh-map-png：本地纯 Python 出 PNG 地图

当你需要把本机的矢量/栅格数据出成 **单幅专题图** 或 **m×n 连排图**（例如：同一研究区的 2×2 指标连排、1×3 因子对比）时使用本技能。

## 工作流（按顺序做）

1. **先查数据**：对每个输入调用 `gis_map_inspect(path=...)`。记下 `crs`、`extent`、`aspect`、`fields`、`sampleStats` 等。返回里还带：
   - 地理坐标时 `projectionSuggestions`（带 option 编号、crs、name、why、recommended）；
   - 所有数据都有 `cartographyChoices`：`orientation`（经纬网式 / 指北针式 / 无方向元素）、`frame`（双线 / 单线 / 无图框）、`scaleBar`（要 / 不要），带 recommended；
   - `userFacingChoiceCard`：可直接贴给使用者看的完整方案卡。**必须把这张卡发到给使用者可见的回复里，等其明确回答。** 不能把“风格和论文一致”之类的模糊偏好当作已选；也不能只把选项留在工具 JSON 里让用户自己去翻。
2. **收到用户明确选择后写制图单 JSON**：把选择写进 `spec.crs` 和 `spec.cartography`（例如 `{"orientation":"graticule","frame":"double","scaleBar":true}`），并在顶层写确认回执：
   `"userConfirmation": {"confirmed": true, "reply": "用户的原话或勾选结果"}`。
   可配 `exportFormats:["pdf","svg"]`、`sharedLegend` / `sharedLegends`、`groupFurniture` 等。
3. **直接出成图**：确认后调用一次 `gis_map_render(specPath=..., dpi=300, outPath=...png)`。**不要自动出 120 dpi 预览做第二轮审核**（用户主动说“先给我看预览”才出低 dpi）。若返回 `projection_choice_required` / `cartography_choice_required`，把选项交使用者；若返回 `user_confirmation_required`，说明你还没有拿到明确回复：展示 `userFacingChoiceCard`，等用户回答后才补 `userConfirmation` 再重试。不要绕过。
4. **自己检查结果**：读 `warnings`、`crsInfo.roundTrip/distanceCheck`、`labelStats.skipped`、`furniturePlacement`、`groupFurniture` 等；有不合理先处理再交付。非关键 warning 如实附注，不需要为此再问一轮。
5. **交付**：向用户报告 PNG 绝对路径、像素/毫米尺寸、所用 CRS/是否重投影、制图形式摘要、标注放置/跳过数量与仍存在的限制。PDF/SVG 在 `exportFiles`。用户之后要改样式，只改制图单重渲染。

### 制图方案卡与运行机制（0.6）

- `gis_map_inspect` 对地理坐标返回 `projectionChoiceRequired:true` 和 `projectionSuggestions`；对任何数据都返回 `cartographyChoiceRequired:true`、`cartographyChoices`（orientation / frame / scaleBar，均带 recommended）和 `userFacingChoiceCard`（中文方案卡，直接贴给用户）。
- **制图形式 `spec.cartography` 必填**（顶层作用于所有 panel；`panels[i].cartography` 可覆盖）：`orientation`=`graticule` / `north-arrow` / `none`；`frame`=`double` / `single` / `none`（graticule 必须有 double 或 single 图框）；`scaleBar`=`true|false`。
- **确认回执 `spec.userConfirmation` 必填**：只有把方案卡展示给使用者、并拿到明确回答后，才写 `"userConfirmation": {"confirmed": true, "reply": "用户原话或勾选结果"}`。模型自己从“风格和论文一致”猜出来、或把选项只放在工具 JSON 里，都不算确认。
- 门禁返回：没选投影/形式时返回 `projection_choice_required` / `cartography_choice_required`；两者都填了但没有合法 `userConfirmation` 时返回 `user_confirmation_required`（都带 `cartographyChoices`、`userFacingChoiceCard`、`howToApply`）。把选项交给使用者、等回复再写回；**不得伪造 reply 或替用户确认**。
- 选定后引擎在内存重投影（不改源文件），结果 `cartographyUsed` 回显实际形式。`allowGeographic:true` 仅在使用者明确只要经纬度示意图、不要比例尺时可用。
- **不要自动预览审核**：方案卡确认后直接出最终图；只有用户主动要求“先给我看预览”才另渲低 dpi。结果里的 warnings、crsInfo、labelStats 由助手自己检查并在交付时如实报告异常。
- **整版附件 `groupFurniture`（多 panel 自动启用）**：多图时，任何 panel 上的 `northArrow` / `scaleBar` 标记自动提升为整版只出一次；`groupFurniture` 可显式设 `{"northArrow":"top-left"|"top-right"|"auto"|false, "scaleBar":"bottom-right"|"bottom-left"|"auto"|false}`。指北针只画在整版左上/右上的角格一次；比例尺移出所有 panel，放在整组下方独立的附件带（`layout.groupFurnitureBandMm`，在 shared legend 上方），默认右下、可左下。结果 `groupFurnitureUsed`、`groupFurniture`（barLen/bandTopMm 等）可查。单一比例尺只适用于各 panel 同范围/同比例；本版不提供各 panel 不同比例尺的混合摆放。
- **比例尺规范（0.6.1）**：顶层 `scaleBarStyle` 支持 `{"labelPosition":"below"|"above","segments":"auto"|2|4,"length":"auto"|数值(地图单位),"unit":"auto"|"km"|"m"}`。数字只写 0/中点/端点，**单位 km/m 是单独的文字，放条形右端之后**，不并进末值也不和数字同列；数字可整体在上或在下。长度以单幅格宽 `cell_w` 的 36% 为目标，从 `1/2/2.5/5×10^n` 取圆整值；字号/条高/指北针仍按 `S=min(cell_w,cell_h)×decorScale`；**整版只决定位置，不用整页宽决定大小**。`segments:"auto"` 够宽时四等分并标 0/中点/端点；标签放不下先换圆整长度。`layout.groupFurnitureBandMm` 可设整版比例尺带高度（兼容 `groupFurnitureHeightMm`）。结果 `groupFurniture.labels/unit/labelPosition/segments` 与 `scaleBarStyleUsed` 可核对。
- **共享图例**：旧的 `sharedLegend` 仍然有效（下方整组共用一套 classes/colorbar）。多变量 m×n 连排用新 `sharedLegends` 数组：
  - `scope`: `"all"`（默认）或 `"row:0"`、`"row:1"`（或 `scope:"row", index:0`）——按来源 panel 的行选色带；
  - `placement`: `"bottom"`（默认，整组下方横向）或 `"right"`（整组最右侧的纵向色带栏，预留 `layout.sharedRightLegendWidthMm`，默认 18 mm；按行居中，长度 `lengthMm`、宽 `barWidthMm`，默认长度约 row 高 55%）；
  - `type`: `"classes"`（+`items`+`ncol`）或 `"colorbar"`（+`label` + 可选 `ticks` / `tickLabels` / `sourcePanel:"0,0"`；没有 sourcePanel 时按 scope 选该行首个有 cmap/norm 的 panel）。多行常写成两条 colorbar：row:0 单产、row:1 总产量；不能把两个连续变量混进一条共用色带。
  - 启用任一共享图例后会**忽略各 panel 自己的 legend**；下方多条依次堆叠。结果 `sharedLegendUsed`、`sharedLegendsUsed`、`layout.sharedLegendHeightMm` / `sharedRightLegendWidthMm` 可查。
- **矢量连续填色（给色带用）**：`style.type:"continuous"`（或 `graduated`），必填 `field`；`palette` 或 `colors`、可选 `vmin/vmax`（缺省取字段最小/最大）、`range:[lo,hi]`、`reverse`、`edge`、`edgeWidth`、`alpha`。颜色与 `legend.type:"colorbar"` 共用同一个 cmap/norm。分类仍用 `categorical`。
- **PDF/SVG 导出**：顶层 `exportFormats:["pdf","svg"]`；结果 `exportFiles` 给出路径。文字、边框、矢量图形保持矢量，栅格底图仍为栅格。
- **单幅图的自动附件选位**：单 panel 时比例尺+指北针仍是同一 furniture block，在数据占位（220 列）上下扫描，优先占用率最低、其次更高、再左侧，并避开框内图例角。结果 `furniturePlacement` 可核对（多 panel 的整版比例尺见 `groupFurniture`，不在此表）。

## 自动排版规则（引擎自己算，不要手摆像素）

- 画布只给 **毫米宽** 和 DPI：`canvas.widthMm`（默认 180）、`canvas.dpi`、`canvas.marginMm`。
- `layout.rows / layout.columns` 定义 m×n 网格；每个 panel 用 `row`、`col`（从 0 开始）落位。
- **数据范围**默认取所有图层**有效数据的紧外接范围**（栅格用非 NoData/非 NaN 采样坐标，矢量用真实几何转目标 CRS 后的 bounds；不是投影前矩形的影子）。再在图框内四周各扩 **1.0 mm 的纸面安全冗余**（顶层 `edgePadMm`，默认 1.0，0–5；按最终比例反算坐标单位，x/y 都是 1.0 mm，结果 layout.edgePadActualMm 可核对）。显式 `extent` 时不再自动加。`aspect = (xmax−xmin)/(ymax−ymin)`。**0.4.1：当地理坐标系（target CRS 是度）时，显示纵横比要再除 `aspectCorrection = 1/cos(中纬度)`（GeoPandas 的 1/cos 纬度惯例），`cellHeight = cellWidth / aspect` 用这个显示纵横比；绘制后强制 `ax.set_aspect(aspectCorrection)`。** 所以不要再拿未经 cos 修正的经纬度跨度直接算格高或判“间距不对”。结果 `layout.aspectCorrection` 会报告这个系数。要量测/比例尺仍应显式选投影 CRS。
- **间距口径（v0.6）**：`gapXMm / gapYMm` 现在是相邻地图数据（外接 footprint）之间的**可见空白**，不是 cell 之间的结构空隙。引擎先算 `structGap = max(0, gap − 2×edgePadMm)`；写 `gapXMm:3.5` 实际看到就是 3.5 mm，不再是 5.5 mm。`layout.gapActualVisibleMm` / `gapStructuralMm` 可核对；`edgePadMm` 原来 1 mm 的安全冗余仍在（显式 `extent` 时不加）。有经纬网外刻度带时它是额外占位，不属于这个 gap。
- 有经纬网时，每个地图框外还要预留约 7 mm 的度数字/刻度带（`graticule.marginMm` 可改；会乘以 `decorScale`）。引擎先算：
  `mapFrameWidth = (widthMm − 2×marginMm − rowHeaderWidth − sharedRightLegendWidthMm − structGapX×(columns−1) − columns×2×gratMargin) / columns`
  再算 `mapFrameHeight = mapFrameWidth / aspect`。**页面高度 = 由内容自动生成**；不要写死 `heightMm`（不支持）。若硬要改高宽比，可设 `layout.cellHeightMm`，引擎会给范围补对称留白。
- **图例位置**：有图框且空白够时，`legend.placement:"auto"` 会自动把图例放进框内空白角（检查 220 列的数据占位网格，`result.legendLayout` 报告 chosen corner 与 occupancy）；放不下会自动退回“框外下方”。`placement:"inside"|"below"` 可手动指定，`corner:"bottom-left|bottom-right|top-right|top-left"` 可手动固定角落（请先用小尺寸试渲确认）。只有真的退回框外下方的 panel 才需要 `layout.panelLegendHeightMm`（默认 12.5）＋`panelLegendGapMm`（默认 1.2）预留图例带。
- `columnHeaders`、`rowHeaders`（自动预留顶部/左侧带）；`caption`、`title` 自动占高度。
- **图面附件比例 `decorScale`（顶层，默认 1.0，0.3–3.0）**：以地图框短边 `S=min(mapFrameW,mapFrameH)` 统一算字号/尺寸，再乘 `decorScale`。
  - 自动值：legend 文字 `clamp(6.5,10,0.050×S)` pt；legend 标题 `clamp(7,10.5,0.054×S)`；比例尺字 `clamp(6,8.5,0.043×S)`；指北针字类似；比例尺条高 `clamp(0.9,1.6,0.008×S)` mm；指北针高 `clamp(5.2,8,0.045×S)` mm。
  - 想统一再大一点就设 `"decorScale":1.2`；0.9 更小。若在 `style` 显式写了 `legendPt/legendTitlePt/scaleBarPt/northArrowPt`，则以显式值为准，并同样乘 `decorScale`（一般不用写）。
  - 结果 `furniture` 字段会报告 S、实际字号、decorScale，便于核对。
- 因此：**不要把间距留在你不知道的地方**。默认 gapXMm=4、gapYMm=6，想更紧凑就调小 gap；不要再手写坐标。本版只支持规则网格（不支持任意的自由拼版/位置示意图）。
- 要减少“看起来空”：先看 `result.layout.extent` 是否为 `tight valid-data footprint` —— 投影后不应再有矩形影子空白；内部凹角空白由 `legendLayout` 自动利用。不要为了填满去改数据范围或拉伸比例。

## 制图单 JSON 结构

最小可运行例子（单张）：

```json
{
  "canvas": { "widthMm": 180, "dpi": 300, "marginMm": 4, "background": "#ffffff" },
  "layout": { "rows": 1, "columns": 2, "gapXMm": 4, "gapYMm": 5,
              "panelLegendHeightMm": 12.5, "panelLegendGapMm": 1.0 },
  "style": { "font": "Times New Roman", "cjkFont": "Microsoft YaHei" },
  "columnHeaders": ["1990", "2020"],
  "caption": "图 1　示例：两期连排",
  "panels": [
    {
      "row": 0, "col": 0, "tag": "(a)",
      "layers": [{ "path": "D:/data/a.tif",
                   "style": { "kind": "raster", "palette": "seq-qingbo-05" } }],
      "legend": { "type": "colorbar", "label": "指标 A" },
      "northArrow": true, "scaleBar": true
    },
    {
      "row": 0, "col": 1, "tag": "(b)",
      "layers": [{ "path": "D:/data/b.tif",
                   "style": { "kind": "raster", "palette": "seq-linshen-05" } }],
      "legend": { "type": "colorbar", "label": "指标 B" },
      "northArrow": true, "scaleBar": true
    }
  ]
}
```

### 顶层字段

| 字段 | 说明 |
|---|---|
| `canvas.widthMm` | 内容宽（毫米），默认 180 |
| `canvas.dpi` | 可被 `gis_map_render(dpi=…)` 覆盖；试渲 120–150，成图 300 |
| `canvas.marginMm` | 页边距（毫米），默认 3 |
| `layout.rows` / `layout.columns` | 行列数 |
| `layout.gapXMm` / `gapYMm` | 相邻地图的可见间隙（毫米）；默认 4 / 6；结构空隙 = `max(0, gap − 2×edgePadMm)`；有右侧色带栏时再扣 `sharedRightLegendWidthMm`（默认 18） |
| `layout.panelLegendHeightMm` / `panelLegendGapMm` | 图例带高度 / 地图到图例的间隙 |
| `layout.cellHeightMm` | 可选：强制格子高度；否则 = cellWidth / 数据宽高比 |
| `columnHeaders` / `rowHeaders` | 可选字符串数组；行标题旋转 90° |
| `title` / `caption` | 可选；自动居中、自动估算换行 |
| `extent` | 可选 `[xmin,ymin,xmax,ymax]`（默认取所有图层范围并集） |
| `crs` | 用户选定的目标投影坐标系（写 `projectionSuggestions[].crs`）。不同坐标系的图层只在内存中转到它，源文件不动。不写时：若原 CRS 已是投影则沿用；若原 CRS 是地理坐标、v0.5 会返回投影选择门禁而不是继续出图（除非 `allowGeographic:true`） |
| `allowGeographic` | 可选，默认 false。只有使用者明确要经纬度示意图、不要比例尺时才设 true；否则地理坐标的 render 会被投影选择门禁拦住并返回选项 |
| `cartography` | 必填制图形式：`{"orientation":"graticule"|"north-arrow"|"none","frame":"double"|"single"|"none","scaleBar":true|false}`。顶层用同一个形式；`panels[i].cartography` 可覆盖。缺失时 render 返回 `cartography_choice_required` + `cartographyChoices` |
| `userConfirmation` | 必填确认回执：`{"confirmed":true,"reply":"用户明确回复的原话或勾选结果"}`；只有把方案卡展示给用户并等到回复后才能填写。缺失/空 reply 时 render 返回 `user_confirmation_required`，不出图 |
| `groupFurniture` | 多 panel 整版附件：`{"northArrow":"top-left"|"top-right"|"auto"|false,"scaleBar":"bottom-right"|"bottom-left"|"auto"|false}`；默认自动把 panel 级标记提升为整版一次。比例尺在整组下方附件带（`layout.groupFurnitureBandMm`），不再占末格左上角 |
| `scaleBarStyle` | 全局比例尺样式：`labelPosition:"below"|"above"`、`segments:"auto"|2|4`、`length:"auto"|数值（地图单位）`、`unit:"auto"|"km"|"m"`。长度按单格宽 36% 选圆整值；单位单独放条右端后 |
| `sharedLegend` | 可选，整组共用一套图例（同 panel legend 格式；colorbar 可加 `sourcePanel:"0,0"`）。启用后忽略各 panel 的 legend，在整组下方留共享图例带 |
| `sharedLegends` | 可选数组（多色带/按行）：每项 `type:"colorbar"|"classes"`、`scope:"all"|"row:0"`、`placement:"bottom"|"right"`，色带可用 `label`/`ticks`/`tickLabels`/`sourcePanel`/`lengthMm`/`barWidthMm`；下方多条依次堆叠，右侧沿行居中 |
| `exportFormats` | 可选，`["pdf","svg"]`：在 PNG 外再导出矢量 PDF/SVG，路径见 `exportFiles` |
| `decorScale` | 可选图面附件总倍率（默认 1.0，0.3–3.0）；比例尺/图例/指北针按图框短边 S 的比例自动算，再乘它 |
| `styles` | 可选样式字典；layer 的 `style` 可写 id 引用它 |
| `panels` | 必填；每个 panel 见下 |

### panel

```json
{
  "row": 0, "col": 0,
  "tag": "(a)",
  "layers": [
    { "path": "D:/data/main.tif", "style": "raster_a" },
    { "path": "D:/data/boundary.shp", "style": { "kind": "vector", "type": "single", "color": "none", "edge": "#333333", "edgeWidth": 0.4 } }
  ],
  "legend": { "type": "colorbar", "label": "DEM (m)" },
  "graticule": { "step": 1, "labels": true },
  "frame": true,
  "northArrow": true,
  "scaleBar": true
}
```

- `layers` 顺序：数组前面是底下，后面覆盖在上面。
- `legend`（可选）：仅本 panel 的地图下方图例。`type:"colorbar"`（栅格连续色带）或 `type:"classes"`。
- `northArrow`、`scaleBar`：**默认 false，需要就显式设 true**。比例尺只在单位是米的投影坐标系（如 Albers/UTM/CGCS2000 GK）自动生成；地理坐标系或非米制投影会跳过并给 warning。**panel 开启 `graticule` 时，指北针自动不画（经纬网优先），即使写了 `northArrow:true` 也忽略并给 warning；比例尺不受影响。**
- `graticule`（可选）：`true`、`{}` 或 `{ "step": 1, "labels": true }`，会给这一格画经纬网；详见下文。
- `frame`（可选）：`true` 或 `{ "enabled": true, "color": "#222222", "lineWidth": 0.75 }`。**开启 `graticule` 时默认自动加图框**；`frame:false` 可关。0.4 默认 **双线图廓**：外框用 `lineWidth`，内框默认向内缩 `innerGapMm`=0.8 mm、线宽 `innerLineWidth`=0.4；要单线就写 `"double": false`。内缩默认 < `edgePadMm`，所以数据不会压到双线边框带里。
- 图层路径可相对制图单所在目录，建议绝对路径。

### 栅格样式

```json
{ "kind": "raster", "palette": "seq-nuanxia-05",
  "vmin": 0.044, "vmax": 0.147, "band": 1, "reverse": false }
```

- `palette` 可以是 `palettes.json` 里的 id，或直接 `colors: ["#...", "..."]` 至少 2 个 hex。
- 不写 `vmin/vmax`：用抽样统计的 `p2/p98`（建议先 inspect 看 `suggestedRange`）。`range:[lo,hi]` 等价于分别写 `vmin/vmax`。
- 原文件没有 NoData 的透明值或全为空的像元：当前按掩膜（masked）处理，不凭空补值。
- 嵌套字段等其它栅格数据类型、离散分类栅格（`breaks`）属于实验性支持；先用连续值图验收。
- 计算上：默认采用 `rasterio` 读入并按地图框像素分辨率重采样（Nearest）。NoData/NaN 显示为白色透明。

### 矢量样式

```json
{ "kind": "vector", "type": "single", "color": "#E3BBA3", "edge": "#FFFFFF",
  "edgeWidth": 0.4, "alpha": 0.95 }
```

```json
{ "kind": "vector", "type": "categorical", "field": "land_use",
  "colors": { "耕地": "#F5D465", "林地": "#057748", "草地": "#A4E2C6",
              "水体": "#0F95B0", "建设用地": "#DC3023", "未利用地": "#C09878" },
  "other": "#D9D9D9", "edge": "#FFFFFF", "edgeWidth": 0.25 }
```

- 分类字段的示例唯一值看 `gis_map_inspect` 的 `fields[].sampleValues`；用它来填 `colors` 的键。
- **连续的数值字段**用 `type:"continuous"`（也可写 `graduated`），并让 `legend.type:"colorbar"` / `sharedLegends` 的 colorbar 从同一映射取色：

```json
{ "kind": "vector", "type": "continuous", "field": "yield_2024",
  "palette": "seq-nuanxia-05", "vmin": 2.12, "vmax": 11.01,
  "edge": "#FFFFFF", "edgeWidth": 0.3 }
```

  `palette` 或 `colors` 至少两个 hex；`vmin/vmax` 缺省取该字段有限值的最小/最大，`range:[lo,hi]` 等价；`reverse`、`alpha`、`edge`、`edgeWidth` 同分类。连续填色与色带图例共用同一个 cmap/norm。若数据本身是五个分级标签，应继续用 `categorical` + `classes`，不要硬做一个色带。
- 点/线单色：`color`、`lineColor`、`lineWidth`、`markersize`。
- 可选 `labels: { "field": "名称", "size": 7, "color": "#111111", "halo": "#ffffff", "haloWidth": 2.2, "priority": "area", "avoid": true }`。行政区面用内部中心（polylabel）作锚点，点要素试 8 个方向，逐个按**真实文字包围盒**检查并避开已有标注、指北针、比例尺、tag、经纬网刻度字和框内图例。放不下就跳过并上报，不会硬压上去。
  面要素默认按面积从大到小优先（`priority:"input"` 按输入顺序）；`avoid:false` 关闭避让。返回的 `labelStats` 有 `placed/skipped/skippedSamples`。线要素暂不做沿线标注。

### 标注手动兜底（0.4）

在 `labels` 配置里可选加：

```json
"labels": {
  "field": "name", "only": ["沈阳市", "本溪市"], "exclude": ["某示范区"],
  "overrides": { "沈阳市": { "dxPt": 12, "dyPt": 6, "leader": true } }
}
```

- `only`：只放列出的名称（string 完全匹配），其他不计入 `labelStats.total`，只计入 `filteredOut`。`only` 里的标签若在正常候选位置都撞车，会再向外环形找空位并用**引线**连回原锚点，能放下就放，仍放不下才跳过并 warning。`exclude` 排除指定名称。
- `overrides`：按标签文字微调。`dxPt`/`dyPt` 是相对默认锚点的**点**偏移（右/上为正）；`leader:true` 从锚点到文字框边缘画细引线。`leaderColor`、`leaderWidth` 可调。手动偏移后的文字不再要求落在面内，但仍要避开障碍、在坐标轴内。
- `labelStats` 0.4 起有 `leaders` 和 `filteredOut` 计数。全部仍是贪心算法；不能保证只在名单里的每个名称都一定放得下。

### 坐标系与安全重投影

1. 默认永远用数据的原 CRS，不改源文件、不改原数据。多个图层 CRS 不同时只把它们在内存里转到主 CRS；`crsInfo.source` 会列出来源 CRS。
2. 地理坐标（度）：必须先从 `gis_map_inspect` 返回的 `projectionSuggestions` 让使用者选投影，再把选中的 crs 写进 `spec.crs`；没选会被 render 的 `projection_choice_required` 拦住（除非明确设 `allowGeographic:true`）。引擎只在内存中重投影，不改源文件。
3. 引擎用 pyproj/PROJ（always_xy=True）投影，结果里 `crsInfo` 会报告：`source`、`target`、`reprojected`、`roundTrip[].maxRoundTripError`（源 CRS→目标→源，5 个点）、`distanceCheck`（大地线距离 vs 目标平面距离的 ratio）。自检有 warning 时先别把成图给用户。
4. `crsInfo.distanceCheck` 是粗略核对、不是控制测量；等积/等角投影的 ratio 接近 1，一般投影可能略偏。

### 经纬网 `graticule`（0.3）

```json
"graticule": { "step": 1, "labels": true, "labelPt": 6.2, "lineWidth": 0.32,
               "alpha": 0.55, "color": "#5F6B66", "tickLengthMm": 0.9, "marginMm": 7.0 }
```

- `step` 单位为度（经纬度同一步长）；省略会用约 3–4 个间隔的整齐步长。`labels:false` 只画线不写度数字。
- 在投影地图里经纬线是从地理坐标加密取样后变换出来的**曲线**，不是画直线；基准用目标 CRS 的 geodetic CRS。
- **度数字在图框外**：经度在顶边和底边（横排），纬度在左边和右边（**竖排、rotated 90°**）；经线/纬线到框边的交点画短刻度线。顶/底、左/右各留约 7 mm 的 `marginMm` 给刻度和文字（乘 `decorScale`）。度数字不再占框内，也不作为框内标注的障碍物。
- 网格线叠在栅格上，用细线/低透明度；觉得密就增大 `step` 或 `labels:false`。
- **有经纬网就默认有图框**：图框是地图范围的四边细线，经纬线止于图框；度数字在框外。可用 `frame:{...}` 调颜色/线宽，或 `frame:false` 强制关；单独设 `frame:true` 也能给没有经纬网的图加框。左上角留给 tag。

### 图例

```json
"legend": { "type": "colorbar", "label": "CV（变异系数）",
            "widthMm": 58, "barHeightMm": 2.5,
            "ticks": [0.044, 0.096, 0.147], "tickLabels": ["0.044", "0.096", "0.147"] }
```

不写 `ticks` 就默认 min / mid / max；数值默认按 `.4g` 格式。`ticks` 和 `tickLabels` 必须等长。

```json
"legend": { "type": "classes", "ncol": 3,
            "items": [ { "label": "耕地", "color": "#F5D465" },
                       { "label": "林地", "color": "#057748" } ] }
```

分类图例要自己给 `items` 的 label/color（应与图层分类颜色一致）。

### 图例在框内还是框外（0.3）

```json
"legend": { "type": "colorbar", "label": "CV（变异系数）", "placement": "auto" }
```

- `placement:"auto"`（默认）：有图框（`frame:true` 或开启 `graticule`）时，用 220 列的有效数据占位网格试左下、右下、右上、左上四个候选框；若最空的角占用率 ≤0.04 就把图例放进框内（半透明白底、字放大、页面高度不再预留框外图例带）；否则退回框外下方。无图框的 panel 默认仍在下方。
- `placement:"inside"`：强制进框内，自动选占用率最低的角（可加 `corner` 指定）。`"below"`：强制在图框外下方。
- `corner` 可选 `bottom-left|bottom-right|top-right|top-left`。左下角若有比例尺，框内图例自动放在比例尺上方；有指北针（没有经纬网时）自动不把左下角当候选。左上角会给 tag 留位置。
- 结果 `legendLayout` 会写 `{ "0,0": {"placement":"inside","corner":"bottom-left","occupancy":0.0} }` 之类；如果 occupancy 高或退回 below，要接受它的结果或改写 `placement/corner` 再小尺寸试渲。占位网格是近似（220 列），不是像素级保证。

## 可选配色（`engine/palettes.json`，`gis_map_render` 可识别这些 id）

| 用途 | palette id | 颜色（低→高 或 无序） |
|---|---|---|
| 顺序 | `seq-qingbo-05` 清波 | `#70F3FF #4ED5F8 #2EB0CD #228C99 #226B68` |
| 顺序 | `seq-linshen-05` 林深 | `#BCE672 #74C04D #139D4F #146D42 #253D24` |
| 顺序 | `seq-mailang-05` 麦浪 | `#FCEA8E #F2CD55 #DCB41B #B39C25 #A78E44` |
| 顺序 | `seq-nuanxia-05` 暖霞 | `#FCEA8E #F0C239 #F39639 #F16339 #DC143C` |
| 顺序 | `seq-yanlan-05` 烟岚 | `#D4C4B7 #99BCAC #6CA8AF #509296 #5E7987` |
| 顺序 | `seq-chunye-05` 春野 | `#FCEA8E #D4E040 #9ACE49 #2BAC51 #057748` |
| 分类 | `cat-landuse-06` 土地覆被 6 类 | `#F5D465 #057748 #A4E2C6 #0F95B0 #DC3023 #C09878` |
| 分类 | `cat-vivid-06` 明快 6 色 | `#0F95B0 #F36838 #F5D465 #346B2D #C71585 #A8C0E0` |
| 分类 | `cat-morandi-06` 莫兰迪 6 色 | `#D8BFD8 #E3BBA3 #88A8D0 #80A492 #A08060 #5E7987` |
| 发散 | `div-qinghong-07` 青红·冷暖 | `#0F95B0 #6CA8AF #A4C9CC #F5F2EC #F5D465 #F36838 #DC143C` |

顺序色阶默认低→高浅→深；分类色卡的顺序不代表大小。全部完整数据在 `engine/palettes.json`。`engine/reference-palettes.json` 是规范/经典参考色表（CLCD、国土空间规划等），**本版 renderer 还没把这些规范色表包装成 palette id**；如要使用，把对应 hex 写进图层样式或 `styles` 即可。

## 已知限制（当前 0.6 版，必须如实对用户说明）

- 只支持**规则 rows×columns 网格**；不支持大小不一的自由拼版、位置示意图/inset。
- 主交付是 **PNG**，可选再导出 PDF/SVG；不交付 QGIS/ArcGIS 工程。
- 图例支持每格框内（自动/指定）、框外下方、`sharedLegend` 全图一套，或 `sharedLegends` 按 all/row scope 的底部/右侧色带；右侧色带统一只留一条右栏（同一行建议只放一条），不支持每行不同宽度的右栏。
- 双线图廓默认内缩 0.8 mm；如果手动把 `edgePadMm` 调得比 `innerGapMm` 小，数据可能压到边框带——这两个值要一起调。没有齿形刻度带；经纬网度数字已在框外。图框若设 `frame:false` 就没有边框。
- 地理坐标必须先从 `projectionSuggestions` 选定并写入 `spec.crs`（或明确设 `allowGeographic:true` 只要经纬度示意）；`allowGeographic` 时自动比例尺仍跳过并 warning。跨投影的栅格重采样/单位不是米的情况仍需看 warning 并人工复核。
- 标签避让是贪心候选框方案（polygon+point）；被跳过的标注会在 `labelStats`/warning 里报告。0.4 的手动兜底才画引线，自动标注默认没有引线；没有沿线标、没有像素级“无重叠”认证，必须检查生成结果。地市级/县级密集区可能需调小字号、选 priority、only 或减少标签。
- 框内图例的占位检测基于低分辨率有效样本栅格化（220 列），不是逐像素；尤其尖细小数据块可能漏判。若恰压到细碎数据，请改用 `placement:"below"` 或换 `corner`。
- 只要任一 panel 有经纬网，所有 panel 都会统一预留同样宽度的坐标刻度带（保持网格对齐）。
- 没有单独的设置面板；在 DSH 对话中由助手调用工具。不需要 QGIS/ArcGIS，纯本机 Python。

## 引擎返回

`gis_map_render` 返回 JSON：`ok`、`png`、`widthPx`、`heightPx`、`widthMm`、`heightMm`、`dpi`、`layout`（含 `gapActualVisibleMm`、`gapStructuralMm`、`sharedLegendHeightMm`、`sharedRightLegendWidthMm`、`groupFurnitureBandMm` 等）、`cartographyUsed`、`userConfirmation`、`groupFurnitureUsed`、`groupFurniture`（0.6.1 增 labels/unit/labelPosition/unitWidthMm）、`scaleBarStyleUsed`、`furniturePlacement`（单幅自动选位 corner/occupancy/block）、`legendLayout`、`sharedLegendUsed`、`sharedLegendsUsed`、`exportFiles`、`crs`、`crsName`、`crsInfo`、`labelStats`、`panels`、`palettesUsed`、`warnings`、`elapsedSec`。失败时返回 `ok:false`、`errorCode`、`projectionSuggestions` / `cartographyChoices` / `userFacingChoiceCard` 等；不要编造成功。
