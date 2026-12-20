# dsh-map-png：本地纯 Python 出 PNG 地图

当你需要把本机的矢量/栅格数据出成 **单幅专题图** 或 **m×n 连排图**（例如：同一研究区的 2×2 指标连排、1×3 因子对比）时使用本技能。

## 工作流（按顺序做）

1. **先查数据**：对每个输入调用 `gis_map_inspect(path=...)`。记下 `crs`、`extent`、`extentWidth/extentHeight`、`aspect`、`fields`、`sampleStats`、`suggestedRange`。不要凭文件名猜范围。若 `isProjected=false`（地理坐标系、单位是度），inspect 还会返回 `projectionSuggestions`（UTM、CGCS2000 3°带高斯-克吕格、中国 Albers 等候选）——要画自动比例尺时先把候选的 `crs` 告诉用户并获确认，再把选中的写进 `spec.crs`。**不要偷偷重投影。**
2. **写制图单 JSON**（用文件写入工具写到工作目录，例如 `map-spec.json`）。格式看下面。
3. **先出预览**：`gis_map_render(specPath=..., dpi=120–150, outPath=...preview.png)`。
4. **看预览图**：读 PNG 检查是否被裁切、图例/数字是否越界、经纬网和标注有没有打架、是否过散、字是否太小。有问题只改制图单 JSON 再渲，不要改 Python。若用了 `spec.crs`，同时看返回的 `crsInfo.reprojected`、`crsInfo.roundTrip`、`crsInfo.distanceCheck`；有 `warnings` 或往返误差偏大就先别交付。
5. **成图**：确认后再 `gis_map_render(specPath=..., dpi=300, outPath=...png)`。向用户报告 PNG 绝对路径、像素尺寸、毫米尺寸、所用的 CRS/是否重投影、标注放置/跳过数量、数据来源和仍存在的限制。

当前 0.4 的版式是“数据占用驱动”的：投影后按有效数据收紧图框，再四周固定留 1 mm 纸面安全冗余（`edgePadMm`）；有图框时图例优先放进框内空白；有经纬网时度数字在图框外、两侧纬度竖排并自动加图框（默认双线）；比例尺/图例/指北针大小按图框短边统一换算（`decorScale` 可整体缩放）；**经纬网和指北针只保留一个：有经纬网自动省略指北针**。0.4 还给标注加了点名保留、手动偏移和引线。引擎返回的 `warnings` 要转告用户。

## 自动排版规则（引擎自己算，不要手摆像素）

- 画布只给 **毫米宽** 和 DPI：`canvas.widthMm`（默认 180）、`canvas.dpi`、`canvas.marginMm`。
- `layout.rows / layout.columns` 定义 m×n 网格；每个 panel 用 `row`、`col`（从 0 开始）落位。
- **数据范围**默认取所有图层**有效数据的紧外接范围**（栅格用非 NoData/非 NaN 采样坐标，矢量用真实几何转目标 CRS 后的 bounds；不是投影前矩形的影子）。再在图框内四周各扩 **1.0 mm 的纸面安全冗余**（顶层 `edgePadMm`，默认 1.0，0–5；按最终比例反算坐标单位，x/y 都是 1.0 mm，结果 layout.edgePadActualMm 可核对）。显式 `extent` 时不再自动加。`aspect = (xmax−xmin)/(ymax−ymin)`。
- 有经纬网时，每个地图框外还要预留约 7 mm 的度数字/刻度带（`graticule.marginMm` 可改；会乘以 `decorScale`）。引擎先算：
  `mapFrameWidth = (widthMm − 2×marginMm − rowHeaderWidth − gapXMm×(columns−1) − columns×2×gratMargin) / columns`
  再算 `mapFrameHeight = mapFrameWidth / aspect`。**页面高度 = 由内容自动生成**；不要写死 `heightMm`（不支持）。若硬要改高宽比，可设 `layout.cellHeightMm`，引擎会给范围补对称留白。
- **图例位置**：有图框且空白够时，`legend.placement:"auto"` 会自动把图例放进框内空白角（检查 220 列的数据占位网格，`result.legendLayout` 报告 chosen corner 与 occupancy）；放不下会自动退回“框外下方”。`placement:"inside"|"below"` 可手动指定，`corner:"bottom-left|bottom-right|top-right|top-left"` 可手动固定角落（请先渲染看预览）。只有真的退回框外下方的 panel 才需要 `layout.panelLegendHeightMm`（默认 12.5）＋`panelLegendGapMm`（默认 1.2）预留图例带。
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
| `canvas.dpi` | 可被 `gis_map_render(dpi=…)` 覆盖；预览 120–150，成图 300 |
| `canvas.marginMm` | 页边距（毫米），默认 3 |
| `layout.rows` / `layout.columns` | 行列数 |
| `layout.gapXMm` / `gapYMm` | 列间隙 / 行间隙（毫米）；默认 4 / 6 |
| `layout.panelLegendHeightMm` / `panelLegendGapMm` | 图例带高度 / 地图到图例的间隙 |
| `layout.cellHeightMm` | 可选：强制格子高度；否则 = cellWidth / 数据宽高比 |
| `columnHeaders` / `rowHeaders` | 可选字符串数组；行标题旋转 90° |
| `title` / `caption` | 可选；自动居中、自动估算换行 |
| `extent` | 可选 `[xmin,ymin,xmax,ymax]`（默认取所有图层范围并集） |
| `crs` | 可选目标坐标系；**不写 = 保持第一个数据的原 CRS，不重投影**。不同坐标系的图层只在内存中转到它，源文件不动 |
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
2. 地理坐标（度）要自动比例尺时：看 `gis_map_inspect` 返回的 `projectionSuggestions`，向用户说明候选名称/理由，确认后在 `spec.crs` 写 `EPSG:xxxx` 或 proj 串。**只有写上 spec.crs 才会重投影**；推荐先预览，满意再出成图。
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
- 结果 `legendLayout` 会写 `{ "0,0": {"placement":"inside","corner":"bottom-left","occupancy":0.0} }` 之类；如果 occupancy 高或退回 below，要接受它的结果或改写 `placement/corner` 再预览。占位网格是近似（220 列），不是像素级保证。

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

## 已知限制（当前 0.4 版，必须如实对用户说明）

- 只支持**规则 rows×columns 网格**；不支持大小不一的自由拼版、位置示意图/inset。
- 只做 **PNG**，不交付 QGIS/ArcGIS 工程。
- 图例支持每格框内（自动/指定）或框外下方；尚不支持顶部共享横向图例或每行一套图例。
- 双线图廓默认内缩 0.8 mm；如果手动把 `edgePadMm` 调得比 `innerGapMm` 小，数据可能压到边框带——这两个值要一起调。没有齿形刻度带；经纬网度数字已在框外。图框若设 `frame:false` 就没有边框。
- 经纬度（地理）坐标系默认保持原 CRS；不换投影时自动比例尺仍会跳过并 warning（经纬网可以直接画）。换投影必须通过 `spec.crs` 显式指定；不会自动替用户决定。跨投影的栅格重采样/单位不是米的情况仍需看 warning 并人工复核。
- 标签避让是贪心候选框方案（polygon+point）；被跳过的标注会在 `labelStats`/warning 里报告。0.4 的手动兜底才画引线，自动标注默认没有引线；没有沿线标、没有像素级“无重叠”认证，必须看预览。地市级/县级密集区可能需调小字号、选 priority、only 或减少标签。
- 框内图例的占位检测基于低分辨率有效样本栅格化（220 列），不是逐像素；尤其尖细小数据块可能漏判。若恰压到细碎数据，请改用 `placement:"below"` 或换 `corner`。
- 只要任一 panel 有经纬网，所有 panel 都会统一预留同样宽度的坐标刻度带（保持网格对齐）。
- 没有单独的设置面板；在 DSH 对话中由助手调用工具。不需要 QGIS/ArcGIS，纯本机 Python。

## 引擎返回

`gis_map_render` 返回 JSON：`ok`、`png`（绝对路径）、`widthPx`、`heightPx`、`widthMm`、`heightMm`、`dpi`、`layout`（含 `cellWidthMm/cellHeightMm` 是地图框尺寸、`graticuleMarginMm`、`edgePadMm`、`edgePadActualMm`、`extentSource`）、`furniture`（decorScale、S、实际字号/条高）、`legendLayout`、`crs`、`crsName`、`crsInfo`、`labelStats`（含 placed/skipped/leaders/filteredOut）、`panels`、`palettesUsed`、`warnings`、`elapsedSec`。
失败时是工具错误（非零/异常信息）；不要编造成功。
