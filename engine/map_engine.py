#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""dsh-map-png rendering engine.

Reads a JSON request and writes a JSON result:
    python map_engine.py request.json result.json

The engine has two actions:
  * inspect : read a raster/vector file (CRS, bounds, fields, sampled value range)
  * render  : build a figure from a declarative spec, then export a PNG

Design notes
------------
* Layout is derived from the actual data extent.  There is no template with
  hard-coded empty space: cell width is allocated from page width, cell height
  follows the data aspect ratio, and page height follows the content.
* All output uses local Python packages only (rasterio, geopandas, matplotlib,
  numpy).  Nothing is uploaded.
* Unsupported cartographic extras fail loudly or add a warning; they never
  silently claim to have drawn something.
"""
from __future__ import annotations

import json
import math
import os
import re
import sys
import time
import traceback
import unicodedata
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
PALETTE_FILE = HERE / "palettes.json"

RASTER_SUFFIXES = {".tif", ".tiff", ".vrt", ".img", ".jp2", ".asc", ".dem"}


# ---------------------------------------------------------------------------
# small utilities
# ---------------------------------------------------------------------------

def _write_result(path: str | Path, payload: dict) -> None:
    Path(path).write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=_json_default), encoding="utf-8")


def _json_default(o):
    if isinstance(o, (np.floating, np.integer)):
        return o.item()
    if isinstance(o, np.ndarray):
        return o.tolist()
    return str(o)


def _load_palettes():
    data = json.loads(PALETTE_FILE.read_text(encoding="utf-8"))
    return {p["id"]: p for p in data.get("palettes", [])}


def _hex_to_rgb(h: str):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))


def _resolve_path(p: str, base_dir: Path) -> Path:
    pp = Path(os.path.expandvars(os.path.expanduser(str(p))))
    if not pp.is_absolute():
        pp = base_dir / pp
    return pp.resolve()


def _short_error(e: Exception) -> str:
    return f"{type(e).__name__}: {e}"


def _proj_crs(c):
    """Turn a rasterio/pyproj CRS-like object into a pyproj.CRS."""
    try:
        from pyproj import CRS as ProjCRS
        if c is None:
            return None
        if hasattr(c, "to_wkt"):
            return ProjCRS.from_wkt(c.to_wkt())
        return ProjCRS.from_user_input(c)
    except Exception:
        return None


def _crs_summary(c):
    pc = _proj_crs(c)
    if pc is None:
        return {"name": str(c) if c is not None else None, "authority": None, "isProjected": False, "unit": None}
    try:
        auth = pc.to_authority()
        authority = f"{auth[0]}:{auth[1]}" if auth else None
    except Exception:
        authority = None
    unit = None
    try:
        if pc.axis_info:
            unit = pc.axis_info[0].unit_name
    except Exception:
        pass
    return {"name": pc.name, "authority": authority, "isProjected": bool(pc.is_projected), "unit": unit}


def _projection_suggestions(lon, lat):
    """Safe, explicit projected-CRS candidates for geographic data around lon/lat.

    The caller must still put the chosen CRS into spec.crs explicitly.  These are
    suggestions only; the engine never reprojects silently.
    """
    out = []
    try:
        if lon is None or lat is None or not (math.isfinite(lon) and math.isfinite(lat)):
            return out
        from pyproj import CRS as ProjCRS
        zone = int(math.floor((lon + 180.0) / 6.0)) + 1
        epsg = (32600 if lat >= 0 else 32700) + zone
        try:
            utm = ProjCRS.from_epsg(epsg)
            out.append({"crs": f"EPSG:{epsg}", "name": utm.name,
                        "why": "UTM 分带投影：局地/省域常用；单位米；适合自动比例尺"})
        except Exception:
            pass
        if 70 <= lon <= 140 and 15 <= lat <= 56:
            z = int(math.floor(lon / 3.0 + 0.5))
            if 25 <= z <= 45:
                code = 4488 + z
                try:
                    cgk = ProjCRS.from_epsg(code)
                    out.append({"crs": f"EPSG:{code}", "name": cgk.name,
                                "why": "CGCS2000 3°带高斯-克吕格：国内数据常用；单位米；按经度选带"})
                except Exception:
                    pass
            try:
                albers = ProjCRS.from_proj4(
                    "+proj=aea +lat_1=25 +lat_2=47 +lat_0=0 +lon_0=105 +x_0=0 +y_0=0 "
                    "+datum=WGS84 +units=m +no_defs +type=crs")
                out.append({"crs": albers.to_proj4(), "name": "China Albers Equal Area (WGS84)",
                            "why": "中国范围 Albers 等积投影：跨带/全国专题图常用；单位米；比例尺随位置略有变化"})
            except Exception:
                pass
    except Exception:
        pass
    for i, item in enumerate(out, 1):
        item["option"] = i
        item["recommended"] = (i == 1)
    return out


def _cartography_choices():
    """The map-form menu shown before rendering (v0.6).

    It is deliberately separate from the projection menu: projection is a
    correctness choice, while orientation/frame/scale bar are cartographic
    expression choices that belong to the person making the map.
    """
    return {
        "orientation": [
            {"id": "graticule", "label": "经纬网式",
             "means": "图框 + 框外经纬度数字；不画指北针", "recommended": True,
             "requires": "frame=double 或 single"},
            {"id": "north-arrow", "label": "指北针式",
             "means": "画指北针、不画经纬网；图框可选", "recommended": False},
            {"id": "none", "label": "无方向元素",
             "means": "不画经纬网也不画指北针，仅用于示意图", "recommended": False},
        ],
        "frame": [
            {"id": "double", "label": "双线图廓", "recommended": True},
            {"id": "single", "label": "单线图廓", "recommended": False},
            {"id": "none", "label": "无图框", "recommended": False},
        ],
        "scaleBar": [
            {"id": True, "label": "要比例尺", "recommended": True,
             "note": "只有投影坐标系、单位米时才绘制"},
            {"id": False, "label": "不要比例尺", "recommended": False},
        ],
        "howToApply": "给使用者报编号/名称后，把选择写成 spec.cartography = {\"orientation\":\"graticule\",\"frame\":\"double\",\"scaleBar\":true}；若各 panel 要不同形式，用 panels[i].cartography 覆盖。",
    }


def _choice_card_markdown(is_projected, projection_suggestions=None):
    """A ready-to-paste card; the assistant must show this and wait for a reply."""
    cc = _cartography_choices()
    lines = ["【制图方案确认】请使用者一次选完（或回复“用推荐方案”）："]
    if is_projected:
        lines.append("- 投影：数据已是投影坐标，默认沿用原 CRS（如要改带，可另外指定 spec.crs）。")
    else:
        lines.append("- 投影（选一个）：")
        for o in projection_suggestions or []:
            rec = "【推荐】" if o.get("recommended") else ""
            lines.append(f"  {o.get('option')}. {o.get('name')}（{o.get('crs')}）{rec} — {o.get('why')}")
    lines.append("- 方向表达（选一个）：")
    for i, o in enumerate(cc["orientation"], 1):
        rec = "【推荐】" if o.get("recommended") else ""
        lines.append(f"  {i}. {o['label']} {o['id']} {rec} — {o['means']}")
    lines.append("- 图框（选一个）：" + " / ".join(
        (f"{i}. {o['label']} {o['id']}" + ("【推荐】" if o.get("recommended") else ""))
        for i, o in enumerate(cc["frame"], 1)))
    lines.append("- 比例尺（选一个）：" + " / ".join(
        (f"{i}. {o['label']}" + ("【推荐】" if o.get("recommended") else ""))
        for i, o in enumerate(cc["scaleBar"], 1)))
    lines.append("可以回复如“投影1，经纬网式，双线图框，要比例尺”。没有明确回复前不要替使用者写 spec.crs / spec.cartography，也不要出图。")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# inspect
# ---------------------------------------------------------------------------

def _sample_raster(src, band=1, max_side=512):
    """Read a quick overview and return percentile statistics."""
    import rasterio
    h, w = src.height, src.width
    scale = min(1.0, max_side / max(h, w))
    oh, ow = max(1, int(round(h * scale))), max(1, int(round(w * scale)))
    # Nearest avoids averaging valid cells with NaNs (the source files contain
    # both a NoData sentinel and NaN holes); it is also noticeably faster.
    masked = src.read(band, out_shape=(oh, ow), resampling=rasterio.enums.Resampling.nearest, masked=True)
    arr = np.asarray(masked.filled(np.nan), dtype="float64").ravel()
    nodata = src.nodata
    valid = np.isfinite(arr)
    if nodata is not None:
        try:
            valid &= ~np.isclose(arr, float(nodata), equal_nan=False)
        except Exception:
            pass
    vals = arr[valid]
    if vals.size == 0:
        return {"validFraction": 0.0}
    q = np.percentile(vals, [0, 2, 50, 98, 100])
    out = {
        "min": float(q[0]), "p2": float(q[1]), "p50": float(q[2]),
        "p98": float(q[3]), "max": float(q[4]), "mean": float(vals.mean()),
        "validFraction": float(vals.size / max(1, arr.size)),
        "sampleSize": int(arr.size),
    }
    return out


def inspect_raster(path: Path):
    import rasterio
    warnings = []
    try:
        with rasterio.open(path) as src:
            crs = src.crs
            b = src.bounds
            extent = [float(b.left), float(b.bottom), float(b.right), float(b.top)]
            width, height = extent[2] - extent[0], extent[3] - extent[1]
            stats = _sample_raster(src, 1)
            crs_summary = _crs_summary(crs)
            res = {
                "ok": True,
                "kind": "raster",
                "path": str(path),
                "name": path.name,
                "width": src.width,
                "height": src.height,
                "bands": src.count,
                "dtype": src.dtypes[0] if src.dtypes else None,
                "crs": crs.to_string() if crs else None,
                "crsName": crs_summary.get("name"),
                "crsAuthority": crs_summary.get("authority"),
                "isProjected": bool(crs and crs.is_projected),
                "extent": extent,
                "extentWidth": width,
                "extentHeight": height,
                "aspect": width / height if height else None,
                "resolution": [abs(float(src.transform.a)), abs(float(src.transform.e))],
                "nodata": src.nodata,
                "sampleStats": stats,
                "suggestedRange": [stats.get("p2"), stats.get("p98")] if "p2" in stats else None,
                "warnings": warnings,
            }
            if crs is None:
                warnings.append("数据没有坐标系（CRS 为空）；出图前需要在 spec.crs 中指定坐标系，否则无法和其它图层对齐。")
            elif not crs.is_projected:
                cx, cy = (extent[0] + extent[2]) / 2, (extent[1] + extent[3]) / 2
                opts = _projection_suggestions(cx, cy)
                res["projectionChoiceRequired"] = True
                res["projectionSuggestions"] = opts
                res["projectionPrompt"] = ("数据是地理坐标系（度）。请让使用者从 projectionSuggestions 中选一个投影（按 option 编号列出名称/单位/理由并推荐 recommended）；把选中的 crs 写入 spec.crs 后重新调用 gis_map_render。若明确只要经纬度示意图、不要比例尺，可在 spec 中设置 allowGeographic:true。")
                warnings.append("这是地理坐标系（单位为度）。出图前请先从 projectionSuggestions 选择投影并写入 spec.crs；引擎会在内存中重投影，不改源文件。（若只要经纬度示意图，要明确设置 allowGeographic:true。）")
            res["cartographyChoiceRequired"] = True
            res["cartographyChoices"] = _cartography_choices()
            res["cartographyPrompt"] = ("还要让使用者选制图形式：orientation（经纬网式 / 指北针式 / 无方向元素）、frame（双线 / 单线 / 无图框）、scaleBar（要 / 不要）。把选择写成 spec.cartography 对象；投影和形式可以在同一张方案卡里一次问完。")
            res["userFacingChoiceCard"] = _choice_card_markdown(
                bool(crs and getattr(crs, "is_projected", False)), res.get("projectionSuggestions"))
            if "validFraction" in stats and stats["validFraction"] < 0.2:
                warnings.append("采样范围内有效像元较少，请确认 NoData 或范围。")
            return res
    except Exception as e:
        return {"ok": False, "kind": "raster", "path": str(path), "error": _short_error(e)}


def inspect_vector(path: Path, layer=None):
    warnings = []
    try:
        import geopandas as gpd
        from pyogrio import list_layers
        read_kw = {}
        if layer:
            read_kw["layer"] = layer
        else:
            try:
                layers = list_layers(path)
                # list_layers returns an (N, 2) array of layer name / geometry type
                names = [str(r[0]) for r in layers]
                if len(names) > 1:
                    warnings.append(f"GeoPackage/Package 有多个图层：{names}；默认读取第一个，可用 layer 参数指定。")
            except Exception:
                pass
        gdf = gpd.read_file(path, **read_kw)
        crs = gdf.crs
        b = gdf.total_bounds.astype(float)
        extent = [float(b[0]), float(b[1]), float(b[2]), float(b[3])]
        width, height = extent[2] - extent[0], extent[3] - extent[1]
        if not np.isfinite([width, height]).all() or width <= 0 or height <= 0:
            return {"ok": False, "kind": "vector", "path": str(path), "error": "无效的数据范围（几何为空或退化）"}
        fields = []
        for col in gdf.columns:
            if col == gdf.geometry.name:
                continue
            s = gdf[col].dropna()
            f = {"name": str(col), "dtype": str(gdf[col].dtype)}
            try:
                import pandas as pd
                if pd.api.types.is_numeric_dtype(gdf[col]):
                    if len(s):
                        f["min"] = float(s.min()); f["max"] = float(s.max())
                    f["sampleValues"] = [float(v) for v in s.head(8).tolist()]
                else:
                    vc = s.astype(str).value_counts().head(12)
                    f["uniqueSampleCount"] = int(s.nunique())
                    f["sampleValues"] = vc.index.tolist()
                    f["sampleCounts"] = [int(v) for v in vc.values]
            except Exception:
                f["sampleValues"] = [str(v) for v in s.head(8).tolist()]
            fields.append(f)
        geomtypes = sorted(set(str(x) for x in gdf.geom_type.dropna().unique()))
        crs_str = crs.to_string() if crs else None
        crs_summary = _crs_summary(crs)
        res = {
            "ok": True, "kind": "vector", "path": str(path), "name": path.name,
            "crs": crs_str, "crsName": crs_summary.get("name"),
            "crsAuthority": crs_summary.get("authority"),
            "isProjected": bool(crs and crs.is_projected),
            "extent": extent, "extentWidth": width, "extentHeight": height,
            "aspect": width / height if height else None,
            "featureCount": int(len(gdf)), "geometryTypes": geomtypes,
            "fields": fields, "warnings": warnings,
        }
        if len(gdf) == 0:
            res["warnings"].append("图层没有要素。")
        if crs is None:
            res["warnings"].append("数据没有坐标系（CRS 为空）；出图前需要在 spec.crs 中指定坐标系。")
        elif not crs.is_projected:
            opts = _projection_suggestions((extent[0] + extent[2]) / 2, (extent[1] + extent[3]) / 2)
            res["projectionChoiceRequired"] = True
            res["projectionSuggestions"] = opts
            res["projectionPrompt"] = ("数据是地理坐标系（度）。请让使用者从 projectionSuggestions 中选一个投影（按 option 编号列出名称/单位/理由并推荐 recommended）；把选中的 crs 写入 spec.crs 后重新调用 gis_map_render。若明确只要经纬度示意图、不要比例尺，可在 spec 中设置 allowGeographic:true。")
            res["warnings"].append("这是地理坐标系（单位为度）。出图前请先从 projectionSuggestions 选择投影并写入 spec.crs；引擎会在内存中重投影，不改源文件。（若只要经纬度示意图，要明确设置 allowGeographic:true。）")
        res["cartographyChoiceRequired"] = True
        res["cartographyChoices"] = _cartography_choices()
        res["cartographyPrompt"] = ("还要让使用者选制图形式：orientation（经纬网式 / 指北针式 / 无方向元素）、frame（双线 / 单线 / 无图框）、scaleBar（要 / 不要）。把选择写成 spec.cartography 对象；投影和形式可以在同一张方案卡里一次问完。")
        res["userFacingChoiceCard"] = _choice_card_markdown(
            bool(crs and getattr(crs, "is_projected", False)), res.get("projectionSuggestions"))
        return res
    except Exception as e:
        return {"ok": False, "kind": "vector", "path": str(path), "error": _short_error(e)}


def action_inspect(req):
    path = Path(req["path"])
    if not path.exists():
        return {"ok": False, "error": f"文件不存在：{path}"}
    suffix = "".join(path.suffixes[-2:]).lower() if path.suffix.lower() == ".gz" else path.suffix.lower()
    if path.suffix.lower() in RASTER_SUFFIXES:
        return inspect_raster(path)
    return inspect_vector(path, req.get("layer"))


# ---------------------------------------------------------------------------
# rendering helpers
# ---------------------------------------------------------------------------

DEFAULT_STYLE = {
    "font": "Times New Roman",
    "cjkFont": "Microsoft YaHei",
    "textColor": "#111111",
    "columnHeaderPt": 13,
    "rowHeaderPt": 9.5,
    "tagPt": 8.5,
    "captionPt": 8.5,
    "titlePt": 12,
    "legendPt": 7,
    "legendTitlePt": 7.5,
    "scaleBarPt": 6,
    "northArrowPt": 7,
    "graticulePt": 6.2,
}


def _wrap_by_em(text: str, pt: float, max_mm: float):
    """Greedy mixed CJK/Latin wrap using approximate em widths."""
    if not text:
        return []
    em_mm = pt * 0.352778
    max_units = max_mm / em_mm
    out = []
    for para in str(text).split("\n"):
        cur, units = "", 0.0
        for ch in para:
            w = 1.0 if unicodedata.east_asian_width(ch) in ("W", "F") else 0.53
            if units + w > max_units and cur:
                out.append(cur.rstrip())
                cur, units = "", 0.0
            cur += ch
            units += w
        out.append(cur.rstrip())
    return out or [""]


def _fmt(v):
    try:
        return format(float(v), ".4g")
    except Exception:
        return str(v)


def _nice_length(max_len):
    if max_len <= 0 or not np.isfinite(max_len):
        return None
    exp = math.floor(math.log10(max_len))
    mag = 10 ** exp
    for m in (1, 2, 5, 10):
        if m * mag >= max_len * 0.55:
            # choose the largest "nice" value <= max_len
            if m * mag <= max_len:
                return m * mag
    for m in (1, 2, 5, 10):
        if m * mag <= max_len:
            return m * mag
    return mag


def _expand_extent_to_aspect(extent, aspect):
    xmin, ymin, xmax, ymax = map(float, extent)
    w, h = xmax - xmin, ymax - ymin
    cx, cy = (xmin + xmax) / 2, (ymin + ymax) / 2
    if w / h > aspect:
        h = w / aspect
    else:
        w = h * aspect
    return [cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2]


def _crs_label(crs):
    try:
        return crs.to_string()
    except Exception:
        return str(crs)


def _safe_close(layer):
    try:
        if layer.get("src"):
            layer["src"].close()
    except Exception:
        pass


def _choose_graticule_step(span):
    """A nice lon/lat step producing roughly 3–6 intervals."""
    for s in (0.001, 0.002, 0.005, 0.01, 0.02, 0.05, 0.1, 0.2, 0.25, 0.5, 1, 2, 5, 10, 20):
        if span / s <= 5:
            return s
    return 0.001


def _lon_text(v):
    if abs(v) < 1e-9:
        return "0°"
    return f"{abs(v):g}°{'E' if v > 0 else 'W'}"


def _lat_text(v):
    if abs(v) < 1e-9:
        return "0°"
    return f"{abs(v):g}°{'N' if v > 0 else 'S'}"


def _draw_graticule_on_axes(ax, cfg, target_pc, final_extent, style, warnings, pkey, bg,
                            cell_w_mm=None, cell_h_mm=None):
    """Draw lon/lat graticule lines transformed into the map's projection.

    v0.3: degree labels sit OUTSIDE the neatline, longitude on top+bottom and
    latitude on left+right (vertical).  Short ticks connect the frame to the
    labels.  The caller reserves ``grat_margin`` mm around the frame.
    """
    from pyproj import Transformer
    out = []
    if not isinstance(cfg, dict):
        cfg = {}
    geo = target_pc.geodetic_crs
    if geo is None:
        warnings.append(f"{pkey}: 目标 CRS 没有可用的地理/大地基准，跳过经纬网")
        return out
    try:
        to_geo = Transformer.from_crs(target_pc, geo, always_xy=True)
        to_tgt = Transformer.from_crs(geo, target_pc, always_xy=True)
        x0, y0, x1, y1 = map(float, final_extent)
        ts = np.linspace(0, 1, 41)
        bx = np.concatenate([x0 + (x1 - x0) * ts, np.full_like(ts, x1),
                             x0 + (x1 - x0) * ts[::-1], np.full_like(ts, x0)])
        by = np.concatenate([np.full_like(ts, y0), y0 + (y1 - y0) * ts,
                             np.full_like(ts, y1), y0 + (y1 - y0) * ts[::-1]])
        lons, lats = to_geo.transform(bx, by)
        lons, lats = np.asarray(lons), np.asarray(lats)
        valid = np.isfinite(lons) & np.isfinite(lats)
        if not valid.any():
            warnings.append(f"{pkey}: 无法把地图范围换算成经纬度，跳过经纬网")
            return out
        lon_min, lon_max = float(np.min(lons[valid])), float(np.max(lons[valid]))
        lat_min, lat_max = float(np.min(lats[valid])), float(np.max(lats[valid]))
        if lon_max - lon_min > 180 or lat_max - lat_min > 90:
            warnings.append(f"{pkey}: 经纬度跨度异常（跨日界线或极点附近），跳过经纬网")
            return out
        step = cfg.get("step")
        if step is None:
            step = _choose_graticule_step(max(lon_max - lon_min, lat_max - lat_min))
        step = float(step)
        if not (step > 0 and math.isfinite(step)):
            raise ValueError("graticule.step 必须是正数")
        lon_values = np.arange(math.ceil(lon_min / step - 1e-9) * step, lon_max + step * 1e-6, step)
        lat_values = np.arange(math.ceil(lat_min / step - 1e-9) * step, lat_max + step * 1e-6, step)
        if len(lon_values) > 25 or len(lat_values) > 25:
            warnings.append(f"{pkey}: 经纬网线太多（{len(lon_values)}×{len(lat_values)}），请增大 step")
            return out
        lc = cfg.get("color", "#5F6B66")
        lw = float(cfg.get("lineWidth", 0.32))
        la = float(cfg.get("alpha", 0.55))
        ls = cfg.get("linestyle", "-")
        do_labels = bool(cfg.get("labels", True))
        lpt = float(cfg.get("labelPt", style.get("graticulePt", 6.2)))
        tick_mm = float(cfg.get("tickLengthMm", 0.9))
        tick_dx = (x1 - x0) * tick_mm / max(1e-9, cell_w_mm or 100.0)
        tick_dy = (y1 - y0) * tick_mm / max(1e-9, cell_h_mm or 100.0)
        tcol = cfg.get("tickColor", lc)
        tlw = float(cfg.get("tickWidth", max(0.5, lw * 1.4)))

        def _inside(X, Y):
            return np.isfinite(X) & np.isfinite(Y) & (X >= x0) & (X <= x1) & (Y >= y0) & (Y <= y1)

        def _txt(text, x, y, label_x, label_y, ha, va, rot, offx, offy):
            return ax.annotate(
                text, xy=(x, y), xytext=(offx, offy), textcoords="offset points",
                ha=ha, va=va, rotation=rot, rotation_mode="anchor",
                fontsize=lpt, color=lc, zorder=61, annotation_clip=False, clip_on=False)

        # meridians (longitude labels: horizontal, top + bottom)
        lat_s = np.linspace(lat_min - step, lat_max + step, 241)
        for lon in lon_values:
            X, Y = to_tgt.transform(np.full_like(lat_s, float(lon)), lat_s)
            X, Y = np.asarray(X), np.asarray(Y)
            ax.plot(X, Y, color=lc, linewidth=lw, alpha=la, linestyle=ls, zorder=24, clip_on=True)
            inside = _inside(X, Y)
            if not inside.any():
                continue
            idxs = np.where(inside)[0]
            itop, ibot = int(idxs[np.argmax(Y[idxs])]), int(idxs[np.argmin(Y[idxs])])
            xtop, xbot = float(X[itop]), float(X[ibot])
            # ticks outward
            ax.plot([xtop, xtop], [y1, y1 + tick_dy], color=tcol, linewidth=tlw, zorder=46,
                    clip_on=False, solid_capstyle="butt")
            ax.plot([xbot, xbot], [y0, y0 - tick_dy], color=tcol, linewidth=tlw, zorder=46,
                    clip_on=False, solid_capstyle="butt")
            if not do_labels:
                continue
            xf = (xtop - x0) / max(1e-12, x1 - x0)
            if 0.025 < xf < 0.975:
                out.append(_txt(_lon_text(float(lon)), xtop, y1, xtop, y1, "center", "bottom", 0, 0, 3.0))
            xb = (xbot - x0) / max(1e-12, x1 - x0)
            if 0.025 < xb < 0.975:
                out.append(_txt(_lon_text(float(lon)), xbot, y0, xbot, y0, "center", "top", 0, 0, -3.0))

        # parallels (latitude labels: vertical, left + right)
        lon_s = np.linspace(lon_min - step, lon_max + step, 241)
        for lat in lat_values:
            X, Y = to_tgt.transform(lon_s, np.full_like(lon_s, float(lat)))
            X, Y = np.asarray(X), np.asarray(Y)
            ax.plot(X, Y, color=lc, linewidth=lw, alpha=la, linestyle=ls, zorder=24, clip_on=True)
            inside = _inside(X, Y)
            if not inside.any():
                continue
            idxs = np.where(inside)[0]
            iright, ileft = int(idxs[np.argmax(X[idxs])]), int(idxs[np.argmin(X[idxs])])
            yright, yleft = float(Y[iright]), float(Y[ileft])
            ax.plot([x0, x0 - tick_dx], [yleft, yleft], color=tcol, linewidth=tlw, zorder=46,
                    clip_on=False, solid_capstyle="butt")
            ax.plot([x1, x1 + tick_dx], [yright, yright], color=tcol, linewidth=tlw, zorder=46,
                    clip_on=False, solid_capstyle="butt")
            if not do_labels:
                continue
            yr = (yright - y0) / max(1e-12, y1 - y0)
            if 0.025 < yr < 0.975:
                out.append(_txt(_lat_text(float(lat)), x1, yright, x1, yright, "center", "center", 90, 12.0, 0))
            yl = (yleft - y0) / max(1e-12, y1 - y0)
            if 0.025 < yl < 0.975:
                out.append(_txt(_lat_text(float(lat)), x0, yleft, x0, yleft, "center", "center", 90, -12.0, 0))
    except Exception as e:
        warnings.append(f"{pkey}: 经纬网生成失败，已跳过：{_short_error(e)}")
    return out


def _label_anchor(geom):
    """Return (anchor_xy, polygon_part_or_None) for a label."""
    from shapely.geometry import Point
    try:
        gt = geom.geom_type.lower()
        if "polygon" in gt:
            part = geom
            if "multi" in gt:
                part = max(geom.geoms, key=lambda g: g.area)
            try:
                from shapely.ops import polylabel
                minx, miny, maxx, maxy = part.bounds
                p = polylabel(part, tolerance=max(maxx - minx, maxy - miny) * 0.02)
                if not part.contains(p):
                    p = part.representative_point()
            except Exception:
                p = part.representative_point()
            return (float(p.x), float(p.y)), part
        if "point" in gt and "multi" not in gt:
            return (float(geom.x), float(geom.y)), None
        if "line" in gt:
            p = geom.interpolate(0.5, normalized=True)
            return (float(p.x), float(p.y)), None
        p = geom.representative_point()
        return (float(p.x), float(p.y)), None
    except Exception:
        return None, None


def _place_labels_on_axes(ax, jobs, obstacle_artists, renderer, dpi, style, warnings, pkey):
    """Greedy collision-aware placement for polygon/point label text.

    It measures real text bounding boxes in display pixels, tries candidate
    boxes in a deterministic order, and skips a label (rather than drawing it
    on top of something) when every candidate is occupied.  It is a pragmatic
    label placer, not a general typographic optimizer.
    """
    import matplotlib.patheffects as pe
    from shapely.geometry import Point
    active = []
    filtered_out = 0
    for job in jobs:
        c = job.get("cfg", {})
        txt = str(job.get("text", ""))
        only_vals = c.get("only")
        ex_vals = c.get("exclude")
        if only_vals is not None and txt not in [str(x) for x in only_vals]:
            filtered_out += 1
            continue
        if ex_vals is not None and txt in [str(x) for x in ex_vals]:
            filtered_out += 1
            continue
        active.append(job)
    jobs = active
    stats = {"total": len(jobs), "placed": 0, "skipped": 0, "leaders": 0,
             "filteredOut": filtered_out, "skippedSamples": []}
    if not jobs:
        return stats
    axbb = ax.get_window_extent(renderer)
    obstacles = []
    for a in obstacle_artists or []:
        try:
            bb = a.get_window_extent(renderer)
            if bb.width > 0 and bb.height > 0:
                obstacles.append((bb.x0 - 1.0, bb.y0 - 1.0, bb.x1 + 1.0, bb.y1 + 1.0))
        except Exception:
            pass
    inv = ax.transData.inverted()

    def _job_key(item):
        idx, job = item
        cfg = job["cfg"]
        g = job["geom"]
        try:
            area = g.area if "polygon" in g.geom_type.lower() else 0.0
        except Exception:
            area = 0.0
        if str(cfg.get("priority", "area")).lower() == "input":
            area = 0.0
        return (-area, idx)

    ordered = [j for _, j in sorted(enumerate(jobs), key=_job_key)]

    def _blocked(box):
        l, b, r, t = box
        for ob in obstacles:
            if l < ob[2] and r > ob[0] and b < ob[3] and t > ob[1]:
                return True
        return False

    for job in ordered:
        cfg = job["cfg"]
        geom = job["geom"]
        text = job["text"]
        fs = float(cfg.get("size", style.get("labelPt", 7.0)))
        extra_kw = {}
        if cfg.get("italic"):
            extra_kw["fontstyle"] = "italic"
        if cfg.get("bold"):
            extra_kw["fontweight"] = "bold"
        # measure in display pixels with the same font settings as the final text
        tmp = ax.text(0, 0, text, fontsize=fs, alpha=0.0, **extra_kw)
        bb = tmp.get_window_extent(renderer)
        tmp.remove()
        w = max(1.0, float(bb.width))
        h = max(1.0, float(bb.height))
        anchor, part = _label_anchor(geom)
        if anchor is None:
            stats["skipped"] += 1
            if len(stats["skippedSamples"]) < 8:
                stats["skippedSamples"].append(text)
            continue
        axp, ayp = ax.transData.transform(anchor)
        gt = geom.geom_type.lower()
        ovmap = cfg.get("overrides") or {}
        ov = ovmap.get(text) if isinstance(ovmap, dict) else None
        is_only = cfg.get("only") is not None
        candidates = []  # (box, inside_poly_ok, needs_leader, is_manual)
        if isinstance(ov, dict):
            odx = float(ov.get("dxPt", 0.0)) * dpi / 72.0
            ody = float(ov.get("dyPt", 0.0)) * dpi / 72.0
            ocx, ocy = axp + odx, ayp + ody
            candidates.append(((ocx - w / 2, ocy - h / 2, ocx + w / 2, ocy + h / 2),
                               True, bool(ov.get("leader")), True))
        if part is not None:
            # centre, then small vertical / horizontal shifts inside the polygon
            for fx, fy in ((0, 0), (0, 0.55), (0, -0.55), (0.3, 0), (-0.3, 0),
                           (0.3, 0.55), (-0.3, 0.55), (0.3, -0.55), (-0.3, -0.55)):
                cx, cy = axp + fx * w, ayp + fy * h
                box = (cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)
                try:
                    dx, dy = inv.transform((cx, cy))
                    inside_poly = part.contains(Point(dx, dy))
                except Exception:
                    inside_poly = True
                candidates.append((box, inside_poly, False, False))
        else:
            gap = 3.0 * dpi / 72.0
            centers = [
                (axp + gap + w / 2, ayp), (axp - gap - w / 2, ayp),
                (axp, ayp + gap + h / 2), (axp, ayp - gap - h / 2),
                (axp + gap + w / 2, ayp + gap + h / 2), (axp + gap + w / 2, ayp - gap - h / 2),
                (axp - gap - w / 2, ayp + gap + h / 2), (axp - gap - w / 2, ayp - gap - h / 2),
            ]
            candidates += [((cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2), True, False, False)
                           for cx, cy in centers]
        accepted = None
        need_leader = False
        used_fallback = False
        for box, inside_poly, req_leader, _manual in candidates:
            l, b, r, t = box
            if not inside_poly:
                continue
            if l < axbb.x0 + 1.2 or r > axbb.x1 - 1.2 or b < axbb.y0 + 1.2 or t > axbb.y1 - 1.2:
                continue
            if bool(cfg.get("avoid", True)) and _blocked((l - 0.8, b - 0.8, r + 0.8, t + 0.8)):
                continue
            accepted = box
            need_leader = req_leader
            break
        # Manual fallback: labels named in `only` (or an override with
        # leader:true) get a ring search around the anchor and a thin leader.
        if accepted is None and (is_only or (isinstance(ov, dict) and bool(ov.get("leader")))):
            ring_pt = (6, 12, 20, 30, 45, 62, 82, 105)
            angles = (0, 180, 90, -90, 45, -45, 135, -135,
                      22.5, -22.5, 67.5, -67.5, 112.5, -112.5, 157.5, -157.5)
            for rpt in ring_pt:
                rr = rpt * dpi / 72.0
                for ang in angles:
                    cxx = axp + rr * math.cos(math.radians(ang))
                    cyy = ayp + rr * math.sin(math.radians(ang))
                    box = (cxx - w / 2, cyy - h / 2, cxx + w / 2, cyy + h / 2)
                    l, b, r, t = box
                    if l < axbb.x0 + 1.2 or r > axbb.x1 - 1.2 or b < axbb.y0 + 1.2 or t > axbb.y1 - 1.2:
                        continue
                    if bool(cfg.get("avoid", True)) and _blocked((l - 0.8, b - 0.8, r + 0.8, t + 0.8)):
                        continue
                    accepted = box
                    need_leader = True
                    used_fallback = True
                    break
                if accepted is not None:
                    break
        if accepted is None:
            stats["skipped"] += 1
            if len(stats["skippedSamples"]) < 8:
                stats["skippedSamples"].append(text)
            continue
        l, b, r, t = accepted
        dx, dy = inv.transform(((l + r) / 2, (b + t) / 2))
        kwargs = dict(ha="center", va="center", fontsize=fs,
                      color=cfg.get("color", style.get("textColor", "#222222")),
                      zorder=55, clip_on=False, **extra_kw)
        halo = cfg.get("halo", "#ffffff")
        if halo:
            kwargs["path_effects"] = [pe.withStroke(linewidth=float(cfg.get("haloWidth", 2.2)), foreground=halo)]
        ax.text(dx, dy, text, **kwargs)
        if need_leader or used_fallback:
            ccx, ccy = (l + r) / 2, (b + t) / 2
            vx, vy = axp - ccx, ayp - ccy
            if abs(vx) > 1e-9 or abs(vy) > 1e-9:
                tx = (w / 2) / abs(vx) if abs(vx) > 1e-9 else float("inf")
                ty = (h / 2) / abs(vy) if abs(vy) > 1e-9 else float("inf")
                tt = min(tx, ty, 1.0)
                ex, ey = ccx + vx * tt, ccy + vy * tt
                adx, ady = inv.transform((ex, ey))
                ax.plot([anchor[0], adx], [anchor[1], ady],
                        color=cfg.get("leaderColor", "#555555"),
                        linewidth=float(cfg.get("leaderWidth", 0.5)),
                        zorder=54, solid_capstyle="round")
                stats["leaders"] += 1
        obstacles.append((l - 1.0, b - 1.0, r + 1.0, t + 1.0))
        stats["placed"] += 1
    if stats["skipped"]:
        sample = "、".join(stats["skippedSamples"][:5])
        warnings.append(f"{pkey}: 标注已放 {stats['placed']} 个，跳过 {stats['skipped']} 个（位置不足）：{sample}")
    return stats


# ---------------------------------------------------------------------------
# main renderer
# ---------------------------------------------------------------------------

def action_render(req):
    import matplotlib
    matplotlib.use("Agg", force=True)
    import matplotlib.pyplot as plt
    import matplotlib as mpl
    import matplotlib.patches as mpatches
    from matplotlib.colors import LinearSegmentedColormap, Normalize, BoundaryNorm
    from matplotlib.colorbar import ColorbarBase
    from matplotlib.cm import ScalarMappable
    from PIL import Image
    import rasterio
    import geopandas as gpd
    from rasterio.warp import reproject, transform_bounds, Resampling
    from rasterio.transform import from_bounds
    from pyproj import Transformer, Geod

    warnings = []
    t0 = time.time()
    spec_path = Path(req["specPath"]).expanduser().resolve()
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    base_dir = spec_path.parent
    out_path = _resolve_path(req.get("outPath") or spec.get("outPath") or (spec_path.stem + ".png"), base_dir)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    canvas = spec.get("canvas", {})
    layout = spec.get("layout", {})
    style_in = spec.get("style", {})
    style = {**DEFAULT_STYLE, **style_in}

    W_mm = float(canvas.get("widthMm", 180))
    margin_mm = float(canvas.get("marginMm", 3))
    bg = canvas.get("background", "#ffffff")
    dpi = int(req.get("dpi") or canvas.get("dpi", 300))
    if dpi < 60 or dpi > 900:
        raise ValueError("dpi 应在 60–900 之间")
    panels = spec.get("panels") or []
    if not panels:
        raise ValueError("spec.panels 为空，至少需要一个地图框")

    # --- expand panel list if a row/col grid helper was used in the future ---
    rows = int(layout.get("rows") or 0)
    cols = int(layout.get("columns") or 0)
    if rows <= 0:
        rows = max(int(p.get("row", 0)) for p in panels) + 1
    if cols <= 0:
        cols = max(int(p.get("col", 0)) for p in panels) + 1
    grid = {}
    for i, p in enumerate(panels):
        r, c = int(p.get("row", 0)), int(p.get("col", 0))
        if not (0 <= r < rows and 0 <= c < cols):
            raise ValueError(f"panel #{i}: row={r}, col={c} 超出 {rows}×{cols} 网格")
        if (r, c) in grid:
            raise ValueError(f"panel #{i}: 网格位置 ({r},{c}) 重复")
        grid[(r, c)] = p
    panels_by_pos = grid
    # v0.6 scoped shared legends.  The old single sharedLegend stays valid;
    # sharedLegends is a list for e.g. one colorbar per row (scope row:N).
    shared_legends = []
    if spec.get("sharedLegends") is not None:
        if not isinstance(spec.get("sharedLegends"), list):
            raise ValueError("sharedLegends 必须是数组")
        shared_legends.extend([dict(x) for x in spec.get("sharedLegends") or []])
    if spec.get("sharedLegend"):
        if not isinstance(spec.get("sharedLegend"), dict):
            raise ValueError("sharedLegend 需要是对象")
        _old_sl = dict(spec.get("sharedLegend"))
        _old_sl.setdefault("scope", "all")
        shared_legends.append(_old_sl)
    for _sl in shared_legends:
        _pl = str(_sl.get("placement", _sl.get("side", "bottom"))).lower()
        if _pl in ("bottom", "below", "under"):
            _sl["placement"] = "bottom"
        elif _pl in ("right", "right-side", "side"):
            _sl["placement"] = "right"
        else:
            raise ValueError("sharedLegend placement 目前支持 bottom / right")
        _sl.setdefault("type", "classes")
        if _sl["placement"] == "right" and _sl["type"] != "colorbar":
            raise ValueError("sharedLegends 的 placement:'right' 只支持 type:'colorbar'")
    shared_legend_on = bool(shared_legends)
    if shared_legend_on:
        dropped_legends = [k for k, pp in panels_by_pos.items() if pp.get("legend")]
        for pp in panels_by_pos.values():
            pp["legend"] = None
        if dropped_legends:
            warnings.append("sharedLegend/sharedLegends 已启用：已忽略各 panel 的独立 legend，统一使用共享图例。")

    styles = spec.get("styles", {})

    def resolve_style(s):
        if isinstance(s, str):
            if s not in styles:
                raise ValueError(f"未知样式引用：{s}")
            return styles[s]
        return s or {}

    # --- load layers (we keep rasters open until the end of this request) ---
    loaded = {}
    try:
        for (r, c), p in panels_by_pos.items():
            entry_layers = []
            for j, ent in enumerate(p.get("layers", [])):
                lp = _resolve_path(ent["path"], base_dir)
                if not lp.exists():
                    raise FileNotFoundError(f"图层文件不存在：{lp}")
                st = dict(resolve_style(ent.get("style")))
                suffix = lp.suffix.lower()
                if suffix in RASTER_SUFFIXES:
                    src = rasterio.open(lp)
                    entry_layers.append({
                        "kind": "raster", "src": src, "path": lp, "style": st,
                        "band": int(st.get("band", 1)), "name": ent.get("name") or lp.name,
                    })
                else:
                    kw = {"layer": ent["layer"]} if ent.get("layer") else {}
                    gdf = gpd.read_file(lp, **kw)
                    entry_layers.append({
                        "kind": "vector", "gdf": gdf, "path": lp, "style": st,
                        "name": ent.get("name") or lp.name,
                    })
            if not entry_layers:
                raise ValueError(f"panel ({r},{c}) 没有任何图层")
            loaded[(r, c)] = entry_layers

        # --- target CRS and shared extent (actual data bounds) ---
        all_layers = [ly for ls in loaded.values() for ly in ls]
        first_crs = None
        for ly in all_layers:
            c = ly["src"].crs if ly["kind"] == "raster" else ly["gdf"].crs
            if c is not None:
                first_crs = c
                break
        crs_ref = spec.get("crs")
        if crs_ref:
            target_crs = rasterio.crs.CRS.from_user_input(crs_ref)
        elif first_crs is not None:
            target_crs = first_crs
        else:
            raise ValueError("所有数据都没有坐标系，请在 spec.crs 中指定（如 EPSG:4326）")

        def layer_crs(ly):
            return ly["src"].crs if ly["kind"] == "raster" else ly["gdf"].crs

        for ly in all_layers:
            if layer_crs(ly) is None:
                raise ValueError(f"图层缺少坐标系，无法叠加：{ly['path']}")

        target_pc = _proj_crs(target_crs)

        def layer_bounds_in_target(ly):
            """Tight bounds of the real data footprint in the target CRS.

            For rasters we sample the valid (non-NoData / non-NaN) mask and
            transform the valid sample coordinates instead of transforming the
            full rectangular frame.  This removes the ghost border left after
            reprojection (for the sample it recovers ~30% of the frame).
            """
            lcrs = layer_crs(ly)
            same = _proj_crs(lcrs) == target_pc
            if ly["kind"] == "raster":
                src = ly["src"]
                try:
                    scale = min(1.0, 480.0 / max(src.height, src.width))
                    oh, ow = max(1, int(round(src.height * scale))), max(1, int(round(src.width * scale)))
                    sm = src.read(1, out_shape=(oh, ow), resampling=Resampling.nearest, masked=True)
                    sa = np.asarray(sm.filled(np.nan), dtype="float64")
                    valid_mask = np.isfinite(sa)
                    if src.nodata is not None:
                        valid_mask &= ~np.isclose(sa, float(src.nodata))
                    rr, cc = np.where(valid_mask)
                    if rr.size:
                        T = src.transform
                        xs = T.c + (cc + 0.5) * (src.width / ow) * T.a
                        ys = T.f + (rr + 0.5) * (src.height / oh) * T.e
                        if not same:
                            tr = Transformer.from_crs(_proj_crs(lcrs).to_wkt(), target_pc.to_wkt(), always_xy=True)
                            xs, ys = tr.transform(xs, ys)
                        xs = np.asarray(xs, dtype=float)
                        ys = np.asarray(ys, dtype=float)
                        ok = np.isfinite(xs) & np.isfinite(ys)
                        if ok.any():
                            xs, ys = xs[ok], ys[ok]
                            ly["_valid_xy"] = (xs, ys)
                            return (float(xs.min()), float(ys.min()), float(xs.max()), float(ys.max()))
                except Exception:
                    pass
                # fallback: transformed source frame
                b = src.bounds
                b = (b.left, b.bottom, b.right, b.top)
                if same:
                    return b
                return tuple(transform_bounds(lcrs, target_crs, *b, densify_pts=21))
            else:
                # vector: transform the real geometries, not their old bbox corners
                if same:
                    b = tuple(float(x) for x in ly["gdf"].total_bounds)
                else:
                    b = tuple(float(x) for x in ly["gdf"].to_crs(target_crs).total_bounds)
                return b

        extent_is_explicit = bool(spec.get("extent"))
        if extent_is_explicit:
            extent = [float(x) for x in spec["extent"]]
            if len(extent) != 4:
                raise ValueError("spec.extent 需要 [xmin, ymin, xmax, ymax]")
        else:
            bs = [layer_bounds_in_target(ly) for ly in all_layers]
            extent = [min(x[0] for x in bs), min(x[1] for x in bs), max(x[2] for x in bs), max(x[3] for x in bs)]
        if extent[2] <= extent[0] or extent[3] <= extent[1]:
            raise ValueError("数据范围无效")

        # v0.5 projection choice + v0.6 map-form choice.  Return both menus
        # together so one cartography plan card can be shown and answered once.
        def _merged_cartography(p):
            cfg = dict(spec.get("cartography") or {}) if isinstance(spec.get("cartography"), dict) else {}
            if isinstance(p.get("cartography"), dict):
                cfg.update(p["cartography"])
            return cfg

        def _cartography_complete(p):
            c = _merged_cartography(p)
            return (c.get("orientation") in ("graticule", "north-arrow", "none")
                    and c.get("frame") in ("double", "single", "none"))

        need_proj = bool(target_pc.is_geographic and not bool(spec.get("allowGeographic", False)))
        need_form = any(not _cartography_complete(p) for p in panels_by_pos.values())
        if need_proj or need_form:
            opts = _projection_suggestions(
                (extent[0] + extent[2]) / 2.0, (extent[1] + extent[3]) / 2.0) if need_proj else []
            msg_parts = []
            if need_proj:
                lines_s = "；".join(
                    f"option {o.get('option')}: {o.get('crs')} — {o.get('name')}（{o.get('why')}）"
                    for o in opts)
                pmsg = ("此制图单的目标坐标系仍是地理坐标系（度），不能直接生成可靠的比例尺。"
                        "请先让使用者从下列投影选项中选一个，把选中的 crs 写入 spec.crs 后重新调用 gis_map_render；"
                        "引擎会在内存中做投影转换，不改源文件。")
                if lines_s:
                    pmsg += " 可选投影：" + lines_s
                else:
                    pmsg += " 当前范围无法自动生成候选，请手动指定投影坐标系。"
                pmsg += " 若明确只要经纬度示意图、不需要比例尺，可在 spec 中设 allowGeographic:true。"
                msg_parts.append(pmsg)
            if need_form:
                cc = _cartography_choices()
                ori_s = " / ".join(f"{o['id']}（{o['label']}）" for o in cc["orientation"])
                frm_s = " / ".join(f"{o['id']}（{o['label']}）" for o in cc["frame"])
                sb_s = " / ".join(f"{str(o['id']).lower()}（{o['label']}）" for o in cc["scaleBar"])
                msg_parts.append(
                    "还要请使用者选择制图形式并写入 spec.cartography，例如 "
                    "{\"orientation\":\"graticule\",\"frame\":\"double\",\"scaleBar\":true}："
                    f"orientation = {ori_s}；frame = {frm_s}；scaleBar = {sb_s}。"
                    "orientation 为 graticule 时必须有 double 或 single 图框；north-arrow 时不要再设 graticule。"
                )
            return {
                "ok": False,
                "error": " ".join(msg_parts),
                "errorCode": "projection_choice_required" if need_proj else "cartography_choice_required",
                "projectionChoiceRequired": need_proj,
                "cartographyChoiceRequired": need_form,
                "projectionSuggestions": opts,
                "cartographyChoices": _cartography_choices() if need_form else None,
                "howToApply": "把选中的 crs 写进 spec.crs，并把选择写成 spec.cartography = {\"orientation\":..., \"frame\":..., \"scaleBar\":...}；两者可一次回填，然后重新调用 gis_map_render。引擎在内存中重投影，不改源文件。",
            }

        # A populated spec is not proof that the user ever saw the choices.
        # v0.6 therefore requires an explicit confirmation receipt written only
        # after the user's reply.  This is a workflow guard, not a cryptographic
        # attestation: never fabricate reply text or confirm on the user's behalf.
        _uc = spec.get("userConfirmation")
        _uc_ok = (isinstance(_uc, dict) and _uc.get("confirmed") is True
                  and isinstance(_uc.get("reply"), str) and bool(_uc.get("reply").strip()))
        if not _uc_ok:
            return {
                "ok": False,
                "errorCode": "user_confirmation_required",
                "error": ("spec.crs / spec.cartography 已有值，但缺少使用者确认记录 userConfirmation。"
                          "请先把制图方案卡（投影 + 方向表达 + 图框 + 比例尺）完整展示给使用者并等其明确回答；"
                          "不能把“风格和论文一致”之类的模糊偏好当成已选。收到回答后在 spec 顶层写 "
                          "userConfirmation: {\"confirmed\": true, \"reply\": \"用户的原话或勾选结果\"}，再重新调用 gis_map_render。"),
                "userConfirmationRequired": True,
                "cartographyChoiceRequired": True,
                "cartographyChoices": _cartography_choices(),
                "userFacingChoiceCard": _choice_card_markdown(
                    bool(target_pc.is_projected),
                    _projection_suggestions((extent[0] + extent[2]) / 2.0, (extent[1] + extent[3]) / 2.0)
                    if target_pc.is_geographic else None),
                "howToApply": "先给用户看 userFacingChoiceCard（投影+方向+图框+比例尺），等待用户明确选择；然后把选择写进 spec.crs / spec.cartography，并加 userConfirmation:{\"confirmed\":true,\"reply\":\"用户原话\"}，再调用 gis_map_render。",
            }

        # Apply the chosen map form to the low-level panel fields so the
        # existing drawing code stays single-source-of-truth.  Conflicting
        # legacy switches (e.g. both graticule and northArrow) cannot survive.
        cartography_used = {}
        for (r, c), p in panels_by_pos.items():
            cfg = _merged_cartography(p)
            ori = str(cfg.get("orientation", "")).lower()
            fstyle = str(cfg.get("frame", "")).lower()
            if ori not in ("graticule", "north-arrow", "none"):
                raise ValueError(f"panel ({r},{c}) cartography.orientation 必须是 graticule / north-arrow / none")
            if fstyle not in ("double", "single", "none"):
                raise ValueError(f"panel ({r},{c}) cartography.frame 必须是 double / single / none")
            if ori == "graticule" and fstyle == "none":
                raise ValueError(f"panel ({r},{c})：经纬网式必须配 double 或 single 图框（经纬度数字需要图廓）")
            if ori == "graticule":
                if not isinstance(p.get("graticule"), dict):
                    p["graticule"] = {}
                p["northArrow"] = False
            elif ori == "north-arrow":
                p["graticule"] = None
                p["northArrow"] = True
            else:
                p["graticule"] = None
                p["northArrow"] = False
            fbase = p.get("frame")
            fdict = dict(fbase) if isinstance(fbase, dict) else {}
            if fstyle == "none":
                p["frame"] = False
            else:
                fdict["enabled"] = True
                fdict["double"] = (fstyle == "double")
                p["frame"] = fdict
            p["scaleBar"] = bool(cfg.get("scaleBar", p.get("scaleBar", False)))
            cartography_used[f"{r},{c}"] = {
                "orientation": ori, "frame": fstyle, "scaleBar": p["scaleBar"],
            }

        # --- CRS provenance + independent round-trip / distance checks ---
        # These checks are cheap, always recorded in the result, and give the
        # user a concrete audit trail whenever a CRS change is requested.
        target_s = _crs_summary(target_crs)
        if target_pc is None:
            raise ValueError("目标坐标系无法解析")
        src_unique = {}
        for ly in all_layers:
            c = layer_crs(ly)
            key = c.to_wkt() if hasattr(c, "to_wkt") else str(c)
            if key not in src_unique:
                src_unique[key] = (c, ly)
        crs_reprojected = any(_proj_crs(c) != target_pc for c, _ in src_unique.values())
        roundtrips = []
        for key, (sc, ly) in src_unique.items():
            spc = _proj_crs(sc)
            if spc is None:
                continue
            if ly["kind"] == "raster":
                sb = ly["src"].bounds
                b = (sb.left, sb.bottom, sb.right, sb.top)
            else:
                b = tuple(float(x) for x in ly["gdf"].total_bounds)
            bw, bh = b[2] - b[0], b[3] - b[1]
            pts = [(b[0] + bw / 2, b[1] + bh / 2),
                   (b[0] + bw * 0.15, b[1] + bh * 0.15),
                   (b[0] + bw * 0.85, b[1] + bh * 0.15),
                   (b[0] + bw * 0.15, b[1] + bh * 0.85),
                   (b[0] + bw * 0.85, b[1] + bh * 0.85)]
            try:
                fwd = Transformer.from_crs(spc.to_wkt(), target_pc.to_wkt(), always_xy=True)
                inv = Transformer.from_crs(target_pc.to_wkt(), spc.to_wkt(), always_xy=True)
                errs = []
                for px, py in pts:
                    tx, ty = fwd.transform(px, py)
                    bx, by = inv.transform(tx, ty)
                    if all(math.isfinite(v) for v in (tx, ty, bx, by)):
                        errs.append(math.hypot(bx - px, by - py))
                    else:
                        errs.append(float("inf"))
                max_err = max(errs) if errs else float("inf")
                unit = "degree" if spc.is_geographic else "source CRS linear unit"
                roundtrips.append({
                    "source": _crs_summary(sc),
                    "sampleCount": len(pts),
                    "maxRoundTripError": float(max_err) if math.isfinite(max_err) else None,
                    "unit": unit,
                    "reprojected": bool(spc != target_pc),
                })
                if not math.isfinite(max_err) or (spc.is_geographic and max_err > 1e-6) or ((not spc.is_geographic) and max_err > 1e-3):
                    warnings.append(f"CRS 往返自检误差偏大（{max_err:.3g} {unit}），请先不要使用成图。")
            except Exception as e:
                roundtrips.append({"source": _crs_summary(sc), "error": _short_error(e)})
                warnings.append(f"CRS 往返自检失败：{e}")

        dist_info = None
        try:
            sc, ly = next(iter(src_unique.values()))
            spc = _proj_crs(sc)
            if ly["kind"] == "raster":
                sb = ly["src"].bounds
                b = (sb.left, sb.bottom, sb.right, sb.top)
            else:
                b = tuple(float(x) for x in ly["gdf"].total_bounds)
            cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
            d = (b[2] - b[0]) * 0.20
            p1, p2 = (cx - d, cy), (cx + d, cy)
            fwd = Transformer.from_crs(spc.to_wkt(), target_pc.to_wkt(), always_xy=True)
            to_ll = Transformer.from_crs(spc.to_wkt(), spc.geodetic_crs.to_wkt(), always_xy=True)
            ll1, ll2 = to_ll.transform(*p1), to_ll.transform(*p2)
            geod = Geod(ellps="WGS84")
            _, _, d_geo = geod.inv(ll1[0], ll1[1], ll2[0], ll2[1])
            q1, q2 = fwd.transform(*p1), fwd.transform(*p2)
            d_plan = math.hypot(q2[0] - q1[0], q2[1] - q1[1])
            if target_pc.is_projected and d_geo > 0:
                ratio = d_plan / d_geo
                dist_info = {
                    "geodesicDistanceM": round(float(d_geo), 1),
                    "targetPlanarDistanceM": round(float(d_plan), 1),
                    "ratio": round(float(ratio), 4),
                    "note": "两条线段的粗略核对，不是控制测量；投影变形会让 ratio 略偏离 1。",
                }
                if ratio < 0.95 or ratio > 1.05:
                    warnings.append(f"CRS 距离自检偏差较大：目标平面距离/大地线距离 = {ratio:.3f}，请先检查所选投影。")
        except Exception:
            dist_info = None

        crs_info = {
            "source": [v[1] and _crs_summary(v[0]) for v in src_unique.values()],
            "target": target_s,
            "reprojected": crs_reprojected,
            "roundTrip": roundtrips,
            "distanceCheck": dist_info,
        }

        # --- geometry/layout in millimetres (v0.3: data-footprint driven) ---
        decor_scale = float(spec.get("decorScale", 1.0))
        if not (0.3 <= decor_scale <= 3.0):
            raise ValueError("decorScale 应在 0.3–3.0 之间")

        def graticule_enabled(p):
            g = p.get("graticule")
            return g is not None and g is not False

        def frame_enabled(p):
            fs = p.get("frame", None)
            if fs is None:
                return graticule_enabled(p)
            if isinstance(fs, dict):
                return bool(fs.get("enabled", True))
            return bool(fs)

        any_grat = any(graticule_enabled(p) for p in panels_by_pos.values())
        grat_margin = 0.0
        if any_grat:
            manual_gm = [float(p.get("graticule", {}).get("marginMm", 7.0))
                         for p in panels_by_pos.values()
                         if graticule_enabled(p) and isinstance(p.get("graticule"), dict)]
            grat_margin = (max(manual_gm) if manual_gm else 7.0) * decor_scale
            grat_margin = max(3.5, grat_margin)

        # v0.6: gapXMm / gapYMm are the VISIBLE gap between adjacent map
        # footprints.  The 1 mm safety edge inside each cell used to add
        # another 2*edgePad on top of the requested gap; subtract it from the
        # structural gutter here so "3.5 mm" really means 3.5 mm on paper.
        gap_x_visible = float(layout.get("gapXMm", 4.0))
        gap_y_visible = float(layout.get("gapYMm", 6.0))
        _pad_nominal = float(spec.get("edgePadMm", 1.0)) if not extent_is_explicit else 0.0
        gap_x = max(0.0, gap_x_visible - 2.0 * _pad_nominal)
        gap_y = max(0.0, gap_y_visible - 2.0 * _pad_nominal)
        col_headers = spec.get("columnHeaders") or []
        row_headers = spec.get("rowHeaders") or []
        has_col_headers = any(str(h).strip() for h in col_headers)
        has_row_headers = any(str(h).strip() for h in row_headers)
        col_header_h = float(layout.get("columnHeaderHeightMm", max(8.0, style["columnHeaderPt"] * 0.352778 * 1.8 + 2.0))) if has_col_headers else 0.0
        row_header_w = float(layout.get("rowHeaderWidthMm", 11.0)) if has_row_headers else 0.0
        shared_right_specs = [s for s in shared_legends if s.get("placement") == "right"] if shared_legend_on else []
        shared_right_w = float(layout.get("sharedRightLegendWidthMm", 18.0)) if shared_right_specs else 0.0
        cell_w = (W_mm - 2 * margin_mm - row_header_w - shared_right_w - gap_x * (cols - 1) - cols * 2 * grat_margin) / cols
        if cell_w <= 5:
            raise ValueError(f"网格太挤：按当前页宽计算地图框宽={cell_w:.2f} mm；请加宽页面或减少列数")

        # v0.4: safety margin is a paper-millimetre constant, not a percentage
        # of the data range.  Solve the small aspect feedback loop so that the
        # gap between the tight data bounds and the neatline is edge_pad_mm on
        # all four sides after the final frame aspect is chosen.
        edge_pad_mm = float(spec.get("edgePadMm", 1.0))
        if not (0.0 <= edge_pad_mm <= 5.0):
            raise ValueError("edgePadMm 应在 0–5 mm 之间")
        # GeoPandas sets a latitude-aware display aspect (1/cos(lat)) for
        # geographic CRS.  The layout must use the same display aspect, or the
        # map gets letter-boxed inside its cell (Liaoning cos 41N vs Hunan
        # cos 27N looked like very different column gaps in v0.4.0).
        aspect_corr = 1.0
        if target_pc.is_geographic:
            cos_midlat = math.cos(math.radians((extent[1] + extent[3]) / 2.0))
            if cos_midlat > 1e-6:
                aspect_corr = 1.0 / cos_midlat
        edge_pad_x_mm = edge_pad_y_mm = 0.0
        if (not extent_is_explicit) and edge_pad_mm > 0:
            if 2 * edge_pad_mm >= cell_w:
                raise ValueError("edgePadMm 太大：2×edgePadMm 必须小于地图框宽")
            ew0, eh0 = extent[2] - extent[0], extent[3] - extent[1]
            cx0, cy0 = (extent[0] + extent[2]) / 2, (extent[1] + extent[3]) / 2
            Wd, Hd = ew0, eh0
            for _ in range(12):
                fh = aspect_corr * cell_w * Hd / Wd
                if 2 * edge_pad_mm >= fh:
                    raise ValueError("edgePadMm 太大：地图框高度不足以留这个安全边")
                Wn = ew0 / (1.0 - 2 * edge_pad_mm / cell_w)
                Hn = eh0 / (1.0 - 2 * edge_pad_mm / fh)
                if abs(Wn - Wd) < 1e-12 * max(1.0, Wd) and abs(Hn - Hd) < 1e-12 * max(1.0, Hd):
                    Wd, Hd = Wn, Hn
                    break
                Wd, Hd = Wn, Hn
            extent = [cx0 - Wd / 2, cy0 - Hd / 2, cx0 + Wd / 2, cy0 + Hd / 2]
            edge_pad_x_mm = (Wd - ew0) / 2 * cell_w / Wd
            edge_pad_y_mm = (Hd - eh0) / 2 * (aspect_corr * cell_w * Hd / Wd) / Hd

        data_aspect = ((extent[2] - extent[0]) / (extent[3] - extent[1])) / aspect_corr
        if layout.get("cellHeightMm"):
            cell_h = float(layout["cellHeightMm"])
            panel_aspect = aspect_corr * cell_w / cell_h
            final_extent = _expand_extent_to_aspect(extent, panel_aspect)
        else:
            cell_h = cell_w / data_aspect
            final_extent = list(extent)

        # ----- proportional map furniture: one setting, derived from frame size S -----
        S = min(cell_w, cell_h)

        def _auto_pt(value, lo, hi, factor, explicit_key):
            if explicit_key in style_in:
                return float(style_in[explicit_key]) * decor_scale
            return max(lo, min(hi, value * factor)) * decor_scale

        style["legendPt"] = _auto_pt(S, 6.5, 10.0, 0.050, "legendPt")
        style["legendTitlePt"] = _auto_pt(S, 7.0, 10.5, 0.054, "legendTitlePt")
        style["scaleBarPt"] = _auto_pt(S, 6.0, 8.5, 0.043, "scaleBarPt")
        style["northArrowPt"] = _auto_pt(S, 6.5, 9.0, 0.043, "northArrowPt")
        scale_bar_h_mm = max(0.9, min(1.6, S * 0.008)) * decor_scale
        arrow_h_mm = max(5.2, min(8.0, S * 0.045)) * decor_scale

        # Decide whether a framed panel's legend goes into a free inside corner.
        # The occupancy grid uses the real valid samples / real geometries.
        panel_occ = {}
        legend_layout = {}
        # Occupancy is shared by the legend-placement solver and the
        # scale-bar / north-arrow furniture placement solver.
        need_occ = True
        if need_occ:
            gw, gh = 220, max(40, int(round(220 * (extent[3] - extent[1]) / (extent[2] - extent[0]))))
            ex0, ey0, ex1, ey1 = map(float, extent)

            def fraction(occ, x0f, y0f, wf, hf):
                c0 = max(0, int(math.floor(x0f * gw)))
                c1 = min(gw, int(math.ceil((x0f + wf) * gw)))
                r0 = max(0, int(math.floor((1.0 - (y0f + hf)) * gh)))
                r1 = min(gh, int(math.ceil((1.0 - y0f) * gh)))
                if c1 <= c0 or r1 <= r0:
                    return 1.0
                return float(occ[r0:r1, c0:c1].mean())

            for key, p in panels_by_pos.items():
                occ = np.zeros((gh, gw), dtype=bool)
                for ly in loaded[key]:
                    if ly["kind"] == "raster":
                        xy = ly.get("_valid_xy")
                        if xy is not None:
                            ux, uy = xy
                            ix = np.clip(((ux - ex0) / (ex1 - ex0) * gw).astype(int), 0, gw - 1)
                            iy = np.clip(((ey1 - uy) / (ey1 - ey0) * gh).astype(int), 0, gh - 1)
                            occ[iy, ix] = True
                    else:
                        try:
                            from rasterio.features import rasterize
                            gg = ly["gdf"].to_crs(target_crs) if _proj_crs(ly["gdf"].crs) != target_pc else ly["gdf"]
                            geoms = [g for g in gg.geometry if g is not None and not g.is_empty]
                            if geoms:
                                mm = rasterize([(g, 1) for g in geoms], out_shape=(gh, gw),
                                               transform=from_bounds(ex0, ey0, ex1, ey1, gw, gh),
                                               fill=0, all_touched=True, dtype="uint8")
                                occ |= mm.astype(bool)
                        except Exception:
                            pass
                if occ.any():
                    o = occ.copy()
                    o[1:, :] |= occ[:-1, :]; o[:-1, :] |= occ[1:, :]
                    o[:, 1:] |= occ[:, :-1]; o[:, :-1] |= occ[:, 1:]
                    occ = o
                panel_occ[key] = occ

        for key, p in panels_by_pos.items():
            lg = p.get("legend")
            if not lg:
                continue
            placement = str(lg.get("placement", "auto")).lower()
            if placement not in ("auto", "inside", "below"):
                raise ValueError(f"panel {key}: legend.placement 必须是 auto/inside/below")
            if placement == "below" or not frame_enabled(p) or key not in panel_occ:
                legend_layout[key] = {"placement": "below"}
                continue
            occ = panel_occ[key]
            ltype = lg.get("type", "colorbar")
            if ltype == "colorbar":
                bar_h_est = float(lg.get("barHeightMm", max(2.4, min(3.6, S * 0.016))))
                label_est = (style["legendTitlePt"] * 0.3528 * 1.25 + 0.55) if lg.get("label", "") else 0.0
                tick_est = style["legendPt"] * 0.3528 * 1.25 + 0.5
                bh_est = 1.0 + label_est + bar_h_est + tick_est + 0.8
                lw_est = float(lg.get("widthMm", max(32.0, min(68.0, cell_w * 0.40))))
            else:
                bh_est = float(lg.get("heightMm", max(8.0, style["legendPt"] * 0.3528 * 3.0 + 1.8)))
                lw_est = float(lg.get("widthMm", max(32.0, min(cell_w * 0.5, 80.0))))
            wf_est = min(lw_est, cell_w - 4.0) / cell_w + 0.02
            hf_est = bh_est / cell_h + 0.02
            bl_y0 = 0.105 if p.get("scaleBar") else 0.045
            boxes = {
                "bottom-left": (0.03, bl_y0, wf_est, hf_est),
                "bottom-right": (1.0 - 0.03 - wf_est, 0.045, wf_est, hf_est),
                "top-right": (1.0 - 0.03 - wf_est, 1.0 - 0.045 - hf_est, wf_est, hf_est),
                "top-left": (0.03, 1.0 - 0.07 - hf_est, wf_est, hf_est),
            }
            order = ["bottom-left", "bottom-right", "top-right", "top-left"]
            manual_corner = lg.get("corner")
            if manual_corner is not None and manual_corner not in boxes:
                raise ValueError(f"panel {key}: legend.corner 必须是 {', '.join(order)}")
            if manual_corner is not None:
                x0f, y0f, wf, hf = boxes[manual_corner]
                best = (fraction(occ, x0f, y0f, wf, hf), order.index(manual_corner), manual_corner)
                forced = True
            else:
                cands = []
                for name in order:
                    x0f, y0f, wf, hf = boxes[name]
                    cands.append((fraction(occ, x0f, y0f, wf, hf), order.index(name), name))
                best = min(cands) if cands else None
                forced = False
            if best is not None and (forced or placement == "inside" or best[0] <= 0.04):
                legend_layout[key] = {"placement": "inside", "corner": best[2], "occupancy": round(best[0], 4)}
            else:
                legend_layout[key] = {"placement": "below"}

        # --- automatic placement of the scale bar + north arrow (v0.6) ---
        # They are one furniture block.  Unlike the old hard-coded bottom-left
        # anchor, evaluate positions along both side rails on the data
        # occupancy grid, prefer the emptiest block, then the highest (least
        # bottom-hugging) one, then the left side.
        furniture_layout = {}
        unit_name_t = (str(target_pc.axis_info[0].unit_name).lower()
                       if getattr(target_pc, "axis_info", None) else "")
        scale_unit_ok = bool(target_pc.is_projected and unit_name_t in ("metre", "meter", "m"))

        # v0.6 group-level furniture: in an m×n figure the north arrow and
        # scale bar describe the whole group, not one panel's local corner.
        # Any panel-level northArrow/scaleBar flag is promoted once; the
        # scale bar is moved to a thin band at the bottom-left/right of the
        # whole grid so it can never land in an interior corner.
        _gcfg_raw = spec.get("groupFurniture")
        _multi = len(panels_by_pos) > 1
        _has_arrow_flag = any(bool(p.get("northArrow")) for p in panels_by_pos.values())
        _has_scale_flag = any(bool(p.get("scaleBar")) for p in panels_by_pos.values())
        group_mode = bool(_gcfg_raw is not None or (_multi and (_has_arrow_flag or _has_scale_flag)))
        group_furniture = {}
        if group_mode:
            _gcfg = _gcfg_raw if isinstance(_gcfg_raw, dict) else {}
            _ga = _gcfg.get("northArrow", "auto" if _has_arrow_flag else False)
            _gs = _gcfg.get("scaleBar", "auto" if _has_scale_flag else False)
            if _ga is True:
                _ga = "auto"
            if _ga is False or _ga is None or str(_ga).lower() in ("none", "no", "off"):
                _ga = None
            elif str(_ga).lower() in ("top-left", "top-right"):
                _ga = str(_ga).lower()
            elif str(_ga).lower() == "auto":
                _ga = "top-left"
            else:
                raise ValueError("groupFurniture.northArrow 只支持 top-left / top-right / auto / false")
            if _gs is True:
                _gs = "auto"
            if _gs is False or _gs is None or str(_gs).lower() in ("none", "no", "off"):
                _gs = None
            elif str(_gs).lower() in ("bottom-left", "bottom-right"):
                _gs = str(_gs).lower()
            elif str(_gs).lower() == "auto":
                _gs = "bottom-right"
            else:
                raise ValueError("groupFurniture.scaleBar 只支持 bottom-left / bottom-right / auto / false")
            for _p in panels_by_pos.values():
                _p["scaleBar"] = False
                _p["northArrow"] = False
            _arrow_panel = None
            if _ga:
                if _ga == "top-right":
                    _arrow_panel = min(panels_by_pos, key=lambda k: (k[0], -k[1]))
                else:
                    _arrow_panel = min(panels_by_pos, key=lambda k: (k[0], k[1]))
                _pa = panels_by_pos[_arrow_panel]
                if graticule_enabled(_pa):
                    warnings.append("groupFurniture：指北针与经纬网互斥，已省略指北针。")
                else:
                    _pa["northArrow"] = True
            group_furniture = {
                "northArrow": _ga,
                "northArrowPanel": list(_arrow_panel) if _arrow_panel is not None else None,
                "scaleBar": _gs,
            }

        # ---- v0.6.1 scale-bar style and size (shared by single-panel and group band)
        # Size basis is the SINGLE map cell, never the whole page:
        #   length target = 0.36 * cell width, snapped to 1/2/2.5/5 x 10^n;
        #   font/bar thickness follow S=min(cell_w,cell_h) from decorScale.
        # The unit sits separately AFTER the right end of the bar.
        sb_style_in = spec.get("scaleBarStyle") or {}
        if not isinstance(sb_style_in, dict):
            raise ValueError("scaleBarStyle 必须是对象")
        sb_label_pos = str(sb_style_in.get("labelPosition", "below")).lower()
        if sb_label_pos not in ("above", "below"):
            raise ValueError("scaleBarStyle.labelPosition 只支持 above / below")
        _seg_raw = sb_style_in.get("segments", "auto")
        if isinstance(_seg_raw, str) and _seg_raw.lower() == "auto":
            sb_seg_pref = None
        else:
            try:
                sb_seg_pref = int(_seg_raw)
            except Exception:
                raise ValueError("scaleBarStyle.segments 只支持 auto / 2 / 4")
            if sb_seg_pref not in (2, 4):
                raise ValueError("scaleBarStyle.segments 只支持 auto / 2 / 4")
        _len_raw = sb_style_in.get("length", "auto")
        sb_len_manual = None
        if isinstance(_len_raw, (int, float)) and not isinstance(_len_raw, bool):
            sb_len_manual = float(_len_raw)
            if sb_len_manual <= 0:
                raise ValueError("scaleBarStyle.length 必须为正数（地图单位）")
        elif str(_len_raw).lower() != "auto":
            raise ValueError("scaleBarStyle.length 支持 auto 或数值（地图单位）")
        sb_unit_pref = str(sb_style_in.get("unit", "auto")).lower()
        if sb_unit_pref not in ("auto", "km", "m"):
            raise ValueError("scaleBarStyle.unit 只支持 auto / km / m")

        _sb_font_mm = float(style["scaleBarPt"]) * 0.3528
        _sb_label_h_mm = _sb_font_mm * 1.35
        _sb_label_gap_mm = 0.45
        _sb_unit_gap_mm = 0.6

        def _sb_text_mm(text):
            return max(0.32, 0.56 * len(str(text)) * _sb_font_mm)

        def _sb_make_plan(ext_w_p):
            target = ext_w_p * 0.36
            if sb_len_manual is not None:
                cands = [sb_len_manual]
            else:
                mag = 10.0 ** math.floor(math.log10(max(target, 1e-12)))
                vals = sorted(v for v in (0.5 * mag, mag, 2.0 * mag, 2.5 * mag, 5.0 * mag, 10.0 * mag)
                              if 0 < v <= ext_w_p * 0.52)
                if not vals:
                    vals = [target]
                cands = sorted(vals, key=lambda v: abs(v - target))
            fallback = None
            for bl in cands:
                if sb_unit_pref == "auto":
                    unit = "km" if bl >= 1000 else "m"
                else:
                    unit = sb_unit_pref
                denom = 1000.0 if unit == "km" else 1.0
                end_txt = _fmt(bl / denom)
                mid_txt = _fmt(bl / 2.0 / denom)
                wmm = bl / ext_w_p * cell_w
                w0 = max(0.32, 0.32 * _sb_font_mm)  # "0"
                wm = _sb_text_mm(mid_txt)
                we = _sb_text_mm(end_txt)
                show_mid = bool((0.5 * wmm - wm / 2.0 - w0 >= 0.8)
                                and (wmm - we - (0.5 * wmm + wm / 2.0) >= 0.8))
                if sb_seg_pref is None:
                    segs = 4 if wmm >= 14.0 else 2
                else:
                    segs = sb_seg_pref
                plan = {
                    "barLen": float(bl), "barWidthMm": float(wmm), "barFrac": wmm / cell_w,
                    "unit": unit, "unitWidthMm": _sb_text_mm(unit), "unitGapMm": _sb_unit_gap_mm,
                    "segments": segs, "showMid": show_mid, "startText": "0",
                    "midText": mid_txt, "endText": end_txt,
                    "labelPosition": sb_label_pos, "labelGapMm": _sb_label_gap_mm,
                }
                if sb_len_manual is not None:
                    return plan
                if fallback is None:
                    fallback = plan
                if show_mid:
                    return plan
            if fallback is None:
                raise ValueError(f"无法为范围宽度 {ext_w_p} 选出合适比例尺长度")
            return fallback

        for key, p in panels_by_pos.items():
            sb_req = bool(p.get("scaleBar", False))
            arrow_on = bool(p.get("northArrow", False)) and not graticule_enabled(p)
            sb_ok = bool(sb_req and scale_unit_ok)
            ext_w_p = final_extent[2] - final_extent[0]
            sb_plan = _sb_make_plan(ext_w_p) if sb_ok else None
            if sb_ok and not (sb_plan and sb_plan["barLen"] > 0):
                sb_ok = False
            if not (sb_ok or arrow_on):
                continue
            ah = arrow_h_mm / cell_h if arrow_on else 0.0
            aw = (arrow_h_mm * 0.36) / cell_w if arrow_on else 0.0
            ntext = (style["northArrowPt"] * 0.3528 * 1.3 / cell_h + 0.012) if arrow_on else 0.0
            _label_zone = (_sb_label_gap_mm + _sb_label_h_mm) / cell_h if sb_ok else 0.0
            _below_zone = _label_zone if (sb_ok and sb_label_pos == "below") else 0.0
            _above_zone = _label_zone if (sb_ok and sb_label_pos == "above") else 0.0
            _gap_arrow = ((style["scaleBarPt"] * 0.3528 * 1.3 + 1.8) / cell_h) if (sb_ok and arrow_on) else 0.0
            _bar_h_frac_p = (scale_bar_h_mm / cell_h) if sb_ok else 0.0
            _arrow_base_y = _below_zone + _bar_h_frac_p + _above_zone + _gap_arrow
            block_h = _arrow_base_y + ((ah + ntext) if arrow_on else 0.0)
            _bar_block_frac = 0.0
            if sb_ok:
                _bar_block_frac = sb_plan["barFrac"] + (sb_plan["unitWidthMm"] + sb_plan["unitGapMm"]) / cell_w
            block_w = max(_bar_block_frac, (2 * aw) if arrow_on else 0.0)
            pad_x, pad_y = 0.045, 0.036
            top_pad = pad_y
            if p.get("tag"):
                top_pad = max(top_pad, style["tagPt"] * 0.3528 * 1.2 / cell_h + 0.018)
            ymin = pad_y
            ymax = 1.0 - top_pad - block_h
            if ymax < ymin:
                ymax = ymin
            ys = [ymin + (ymax - ymin) * i / 11.0 for i in range(12)]
            xleft = pad_x
            xright = 1.0 - pad_x - block_w
            if xright < xleft:
                xright = xleft
            leg_in = legend_layout.get(key, {})
            leg_corner = leg_in.get("corner") if leg_in.get("placement") == "inside" else None
            occ = panel_occ.get(key)
            _group_arrow_side = None
            if group_mode and group_furniture.get("northArrowPanel") == [r, c]:
                _group_arrow_side = "left" if group_furniture.get("northArrow") == "top-left" else "right"
            cands = []
            for side, x0 in (("left", xleft), ("right", xright)):
                if _group_arrow_side and side != _group_arrow_side:
                    continue
                for y0 in ys:
                    center_y = y0 + block_h / 2.0
                    if leg_corner:
                        same_side = leg_corner.endswith(side)
                        same_vert = (center_y >= 0.5) == leg_corner.startswith("top")
                        if same_side and same_vert:
                            continue
                    score = fraction(occ, x0, y0, block_w, block_h) if occ is not None else 0.0
                    cands.append((score, -y0, 0 if side == "left" else 1, x0, y0, side))
            if not cands:
                cands = [(1.0, 0.0, 0, xleft, ymax, "left")]
            score_b, _, _, bx, by, bside = min(cands)
            fp_record = {
                "scaleBar": sb_ok,
                "northArrow": bool(arrow_on),
                "barLen": float(sb_plan["barLen"]) if sb_ok else None,
                "corner": ("top" if (by + block_h / 2.0) >= 0.57 else "bottom") + "-" + bside,
                "x0": bx,
                "y0": by + _below_zone,
                "arrowBaseY": (by + _arrow_base_y) if arrow_on else None,
                "block": [round(bx, 4), round(by, 4), round(block_w, 4), round(block_h, 4)],
                "occupancy": round(float(score_b), 4),
                "barFrac": round((sb_plan["barFrac"] if sb_ok else 0.0), 4),
                "blockBottom": by,
            }
            if sb_ok:
                fp_record.update({
                    "barWidthMm": sb_plan["barWidthMm"], "unit": sb_plan["unit"],
                    "unitWidthMm": sb_plan["unitWidthMm"], "unitGapMm": sb_plan["unitGapMm"],
                    "segments": sb_plan["segments"], "showMid": sb_plan["showMid"],
                    "startText": sb_plan["startText"], "midText": sb_plan["midText"],
                    "endText": sb_plan["endText"], "labelPosition": sb_plan["labelPosition"],
                    "labelGapMm": sb_plan["labelGapMm"],
                })
            furniture_layout[key] = fp_record

        any_below_legend = any(v.get("placement") == "below" for v in legend_layout.values())
        legend_h = float(layout.get("panelLegendHeightMm", 12.5)) if any_below_legend else 0.0
        legend_gap = float(layout.get("panelLegendGapMm", 1.2)) if any_below_legend else 0.0
        row_extra = legend_gap + legend_h
        total_cell_w = cell_w + 2 * grat_margin
        total_cell_h = cell_h + 2 * grat_margin
        row_step = total_cell_h + row_extra + gap_y

        # Figure-level scale bar band (multi-panel group furniture).
        group_scale_on = bool(group_furniture.get("scaleBar") and scale_unit_ok)
        if group_furniture.get("scaleBar") and not scale_unit_ok:
            warnings.append("groupFurniture.scaleBar：目标坐标系不是投影米制，已省略整版比例尺。")
        group_furniture_band_h = 0.0
        group_furniture_gap = 0.0
        group_furniture_top = None
        group_scale_plan = None
        if group_scale_on:
            group_scale_plan = _sb_make_plan(final_extent[2] - final_extent[0])
            _gf_default_band = max(7.0, 0.4 + scale_bar_h_mm + _sb_label_gap_mm + _sb_label_h_mm + 0.4)
            if "groupFurnitureBandMm" in layout:
                group_furniture_band_h = float(layout["groupFurnitureBandMm"])
            elif "groupFurnitureHeightMm" in layout:
                group_furniture_band_h = float(layout["groupFurnitureHeightMm"])
            else:
                group_furniture_band_h = _gf_default_band
            if group_furniture_band_h <= 0:
                raise ValueError("layout.groupFurnitureBandMm 必须为正数（毫米）")
            group_furniture_gap = float(layout.get("groupFurnitureGapMm", 2.0))

        title = spec.get("title") or ""
        title_lines = _wrap_by_em(title, style["titlePt"], W_mm - 2 * margin_mm) if title else []
        title_h = (len(title_lines) * style["titlePt"] * 0.352778 * 1.28 + 2.0) if title_lines else 0.0
        caption = spec.get("caption") or ""
        caption_lines = _wrap_by_em(caption, style["captionPt"], W_mm - 2 * margin_mm - 4) if caption else []
        caption_h = (len(caption_lines) * style["captionPt"] * 0.352778 * 1.34) if caption_lines else 0.0

        # shared legends below the grid: one or several bands (v0.6)
        shared_bottom_specs = [sl for sl in shared_legends if sl.get("placement") == "bottom"] if shared_legend_on else []
        shared_bottom_heights = []
        shared_legend_h = 0.0
        shared_legend_gap = 0.0
        shared_legend_top = None
        if shared_bottom_specs:
            shared_legend_gap = float(layout.get("sharedLegendGapMm", 3.0))
            for _sl in shared_bottom_specs:
                _sl_type = _sl.get("type", "classes")
                if _sl_type == "classes":
                    n_items_sl = len(_sl.get("items") or [])
                    ncol_sl = int(_sl.get("ncol", max(1, min(6, n_items_sl or 1))))
                    nrow_sl = int(math.ceil(n_items_sl / max(1, ncol_sl))) if n_items_sl else 1
                    _lpt = float(style["legendPt"])
                    _base = nrow_sl * _lpt * 0.3528 * 1.42 + max(0, nrow_sl - 1) * _lpt * 0.3528 * 0.35
                    _h_sl = float(_sl.get("heightMm", max(8.0, _base + 2.2)))
                elif _sl_type == "colorbar":
                    _bt = float(_sl.get("barHeightMm", 2.8))
                    _th = (float(style["legendTitlePt"]) * 0.3528 * 1.35) if _sl.get("label") else 0.0
                    _h_sl = float(_sl.get("heightMm", 1.5 + _th + 0.6 + _bt + float(style["legendPt"]) * 0.3528 * 1.35 + 0.8))
                else:
                    raise ValueError("sharedLegends.type 目前支持 classes / colorbar")
                _sl["_heightMm"] = _h_sl
                shared_bottom_heights.append(_h_sl)
            shared_legend_h = sum(shared_bottom_heights) + 2.0 * max(0, len(shared_bottom_heights) - 1)

        y_cursor = margin_mm
        if title_lines:
            title_top = y_cursor
            y_cursor += title_h + 1.0
        else:
            title_top = None
        grid_top = y_cursor + col_header_h
        grid_bottom = grid_top + rows * row_step - gap_y
        after_grid = grid_bottom
        if group_scale_on:
            group_furniture_top = after_grid + group_furniture_gap
            after_grid = group_furniture_top + group_furniture_band_h
        if shared_bottom_specs:
            shared_legend_top = after_grid + shared_legend_gap
            after_grid = shared_legend_top + shared_legend_h
        caption_top = after_grid + 3.0 if caption_lines else None
        H_mm = (caption_top + caption_h + margin_mm) if caption_lines else (after_grid + margin_mm)
        if H_mm > 1200:
            raise ValueError("版面高度超过 1200 mm，请减小单元格或减少行数")
        px_w, px_h = int(round(W_mm / 25.4 * dpi)), int(round(H_mm / 25.4 * dpi))

        # --- matplotlib global style ---
        mpl.rcParams.update({
            "font.family": [style["font"], style["cjkFont"]],
            "text.color": style["textColor"],
            "axes.unicode_minus": False,
            "figure.facecolor": bg,
            "savefig.facecolor": bg,
        })
        fig = plt.figure(figsize=(W_mm / 25.4, H_mm / 25.4), dpi=dpi, facecolor=bg)
        text_color = style["textColor"]

        def add_mm(left, top, width, height):
            return fig.add_axes([left / W_mm, 1.0 - (top + height) / H_mm, width / W_mm, height / H_mm])

        # optional title
        if title_lines:
            fig.text(0.5, 1.0 - title_top / H_mm, "\n".join(title_lines), ha="center", va="top",
                     fontsize=style["titlePt"], color=text_color, linespacing=1.28)
        # column headers
        if has_col_headers:
            for c in range(cols):
                h = str(col_headers[c]) if c < len(col_headers) else ""
                if not h.strip():
                    continue
                cx = margin_mm + row_header_w + c * (total_cell_w + gap_x) + grat_margin + cell_w / 2
                fig.text(cx / W_mm, 1.0 - (grid_top - col_header_h / 2) / H_mm, h,
                         ha="center", va="center", fontsize=style["columnHeaderPt"], color=text_color,
                         linespacing=1.15)
        # row headers
        if has_row_headers:
            for r in range(rows):
                h = str(row_headers[r]) if r < len(row_headers) else ""
                if not h.strip():
                    continue
                cy = grid_top + r * row_step + grat_margin + cell_h / 2
                fig.text((margin_mm + row_header_w * 0.50) / W_mm, 1.0 - cy / H_mm, h,
                         ha="center", va="center", rotation=90, fontsize=style["rowHeaderPt"],
                         color=text_color, linespacing=1.15)
        # caption
        if caption_lines:
            fig.text(0.5, 1.0 - caption_top / H_mm, "\n".join(caption_lines), ha="center", va="top",
                     fontsize=style["captionPt"], color=text_color, linespacing=1.34)

        palette_map = _load_palettes()

        def resolve_colors(ref):
            if isinstance(ref, str):
                if ref not in palette_map:
                    raise ValueError(f"未知配色 id：{ref}（可用 id 见 palettes.json）")
                return list(palette_map[ref]["colors"])
            if isinstance(ref, list) and len(ref) >= 2:
                return list(ref)
            raise ValueError("配色需要是调色板 id 或至少 2 个 hex 的数组")

        draw_info = {}
        used_palettes = []
        axes_by_pos = {}
        deco_by_pos = {}
        label_jobs_by_pos = {}

        for (r, c), p in panels_by_pos.items():
            top = grid_top + r * row_step + grat_margin
            left = margin_mm + row_header_w + c * (total_cell_w + gap_x) + grat_margin
            ax = add_mm(left, top, cell_w, cell_h)
            ax.set_xlim(final_extent[0], final_extent[2])
            ax.set_ylim(final_extent[1], final_extent[3])
            ax.set_facecolor(bg)
            ax.set_axis_off()
            p_info = {}
            deco = []
            axes_by_pos[(r, c)] = ax
            # ------------- layers bottom → top -------------
            for ly in loaded[(r, c)]:
                st = ly["style"]
                if ly["kind"] == "raster":
                    pal_ref = st.get("palette") or st.get("colors") or "seq-qingbo-05"
                    if isinstance(pal_ref, str):
                        used_palettes.append(pal_ref)
                    colors = resolve_colors(pal_ref)
                    if st.get("reverse"):
                        colors = list(reversed(colors))
                    src = ly["src"]
                    stats = _sample_raster(src, ly["band"])
                    vmin = st.get("vmin", (st.get("range") or [None, None])[0])
                    vmax = st.get("vmax", (st.get("range") or [None, None])[1])
                    if vmin is None: vmin = stats.get("p2")
                    if vmax is None: vmax = stats.get("p98")
                    if vmin is None or vmax is None:
                        raise ValueError(f"无法从栅格得到值域，也无法为 {ly['path'].name} 自动分级")
                    vmin, vmax = float(vmin), float(vmax)
                    if vmax <= vmin:
                        vmax = vmin + 1.0
                    breaks = st.get("breaks")
                    if breaks:
                        norm = BoundaryNorm([float(x) for x in breaks], len(colors), clip=True)
                        n_colors = len(colors)
                        cmap = LinearSegmentedColormap.from_list("map_cmap", colors, N=max(2, n_colors))
                    else:
                        norm = Normalize(vmin=vmin, vmax=vmax, clip=True)
                        cmap = LinearSegmentedColormap.from_list("map_cmap", colors, N=256)
                    cmap = cmap.copy()
                    cmap.set_bad((0, 0, 0, 0))
                    # reproject/resample straight into the output pixel grid
                    wpx = max(1, int(round(cell_w / 25.4 * dpi)))
                    hpx = max(1, int(round(cell_h / 25.4 * dpi)))
                    sb = src.bounds
                    same_grid = (
                        src.crs == target_crs
                        and abs(sb.left - final_extent[0]) <= 1e-6 * max(1.0, abs(sb.left))
                        and abs(sb.bottom - final_extent[1]) <= 1e-6 * max(1.0, abs(sb.bottom))
                        and abs(sb.right - final_extent[2]) <= 1e-6 * max(1.0, abs(sb.right))
                        and abs(sb.top - final_extent[3]) <= 1e-6 * max(1.0, abs(sb.top))
                    )
                    if same_grid:
                        # Fast path: GDAL resamples directly to the figure's
                        # pixel grid (and uses overviews where present).
                        read = src.read(ly["band"], out_shape=(hpx, wpx),
                                        resampling=Resampling.nearest, masked=True)
                        arr = np.ma.masked_invalid(read.filled(np.nan).astype("float32"))
                    else:
                        dst = np.full((hpx, wpx), np.nan, dtype="float32")
                        dst_transform = from_bounds(final_extent[0], final_extent[1], final_extent[2], final_extent[3], wpx, hpx)
                        reproject(
                            source=rasterio.band(src, ly["band"]), destination=dst,
                            src_transform=src.transform, src_crs=src.crs,
                            dst_transform=dst_transform, dst_crs=target_crs,
                            src_nodata=src.nodata, dst_nodata=np.nan,
                            resampling=Resampling.nearest,
                        )
                        arr = np.ma.masked_invalid(dst)
                    im = ax.imshow(arr, extent=(final_extent[0], final_extent[2], final_extent[1], final_extent[3]),
                                   cmap=cmap, norm=norm, origin="upper", interpolation="nearest",
                                   zorder=1 + len(p_info))
                    p_info["color_mappable"] = im
                    p_info["vmin"] = vmin
                    p_info["vmax"] = vmax
                else:
                    gdf = ly["gdf"]
                    lcrs = gdf.crs
                    if _proj_crs(lcrs) != target_pc:
                        gdf = gdf.to_crs(target_crs)
                    stype = st.get("type", "single")
                    edge = st.get("edge", st.get("stroke", "#ffffff"))
                    alpha = float(st.get("alpha", 0.95))
                    if stype == "categorical" or (stype == "auto" and st.get("field") in gdf.columns and gdf[st["field"]].dtype == object):
                        field = st["field"]
                        colors_map = st.get("colors", {})
                        other = st.get("other", "#D9D9D9")
                        vals = gdf[field].astype(str).map(lambda x: colors_map.get(x, other))
                        gdf.plot(ax=ax, color=vals.tolist(), edgecolor=edge,
                                 linewidth=float(st.get("edgeWidth", st.get("lineWidth", 0.4))), alpha=alpha)
                    elif stype in ("continuous", "graduated"):
                        field = st.get("field")
                        if not field or field not in gdf.columns:
                            raise ValueError(f"panel ({r},{c}) 连续填色需要存在的数值字段 field")
                        s_vals = gdf[field]
                        try:
                            vals = s_vals.astype(float).to_numpy(dtype=float)
                        except Exception:
                            raise ValueError(f"panel ({r},{c}) 字段 {field!r} 不是可转成数值的连续字段")
                        pal_ref = st.get("palette") or st.get("colors") or "seq-qingbo-05"
                        colors = resolve_colors(pal_ref)
                        if isinstance(pal_ref, str):
                            used_palettes.append(pal_ref)
                        if st.get("reverse"):
                            colors = list(reversed(colors))
                        vmin = st.get("vmin", (st.get("range") or [None, None])[0])
                        vmax = st.get("vmax", (st.get("range") or [None, None])[1])
                        finite = vals[np.isfinite(vals)]
                        if vmin is None:
                            vmin = float(finite.min()) if finite.size else 0.0
                        if vmax is None:
                            vmax = float(finite.max()) if finite.size else 1.0
                        vmin, vmax = float(vmin), float(vmax)
                        if vmax <= vmin:
                            vmax = vmin + 1.0
                        cmap = LinearSegmentedColormap.from_list("map_cmap", colors, N=256)
                        norm = Normalize(vmin=vmin, vmax=vmax, clip=True)
                        c_list = []
                        for vv in vals:
                            if not np.isfinite(vv):
                                c_list.append(st.get("other", "#D9D9D9"))
                            else:
                                c_list.append(cmap(norm(float(vv))))
                        gdf.plot(ax=ax, color=c_list, edgecolor=edge,
                                 linewidth=float(st.get("edgeWidth", st.get("lineWidth", 0.4))), alpha=alpha)
                        p_info["color_mappable"] = ScalarMappable(norm=norm, cmap=cmap)
                        p_info["vmin"] = float(vmin)
                        p_info["vmax"] = float(vmax)
                    else:
                        color = st.get("color", "#BDBDBD")
                        geom_types = set(str(x).lower() for x in gdf.geom_type.dropna().unique())
                        if any("polygon" in x for x in geom_types):
                            gdf.plot(ax=ax, color=color, edgecolor=edge,
                                     linewidth=float(st.get("edgeWidth", st.get("lineWidth", 0.5))), alpha=alpha)
                        elif any("line" in x for x in geom_types):
                            gdf.plot(ax=ax, color=st.get("lineColor", color),
                                     linewidth=float(st.get("lineWidth", 1.0)), alpha=alpha)
                        else:
                            gdf.plot(ax=ax, color=color, markersize=float(st.get("markersize", 10)),
                                     edgecolor=st.get("markerEdge", edge), linewidth=float(st.get("markerEdgeWidth", 0.3)), alpha=alpha)
                    if st.get("labels"):
                        lb = st["labels"]
                        fx = lb.get("field")
                        if fx and fx in gdf.columns:
                            for geom_obj, txt in zip(gdf.geometry, gdf[fx].tolist()):
                                if geom_obj is None or geom_obj.is_empty:
                                    continue
                                if txt is None:
                                    continue
                                try:
                                    if isinstance(txt, float) and math.isnan(txt):
                                        continue
                                except Exception:
                                    pass
                                text = str(txt).strip()
                                if text:
                                    label_jobs_by_pos.setdefault((r, c), []).append(
                                        {"geom": geom_obj, "text": text, "cfg": lb})

            ax.set_xlim(final_extent[0], final_extent[2])
            ax.set_ylim(final_extent[1], final_extent[3])
            # gdf.plot()/imshow() may reset the aspect; enforce the same
            # latitude-aware aspect used when computing cell height.
            ax.set_aspect(aspect_corr)

            # ------------- graticule (经纬网) -------------
            if p.get("graticule") is not None and p.get("graticule") is not False:
                deco.extend(_draw_graticule_on_axes(
                    ax, p["graticule"], target_pc, final_extent, style,
                    warnings, f"panel ({r},{c})", bg, cell_w, cell_h))

            # ------------- neatline / 图框 -------------
            # A graticule without a frame looks unfinished: when graticule is
            # on, draw a neatline by default.  A panel can override it with
            # frame:false or frame:{color,lineWidth}.
            frame_spec = p.get("frame", None)
            if frame_spec is None:
                frame_on = bool(p.get("graticule") is not None and p.get("graticule") is not False)
                frame_cfg = {}
            elif isinstance(frame_spec, dict):
                frame_on = bool(frame_spec.get("enabled", True))
                frame_cfg = frame_spec
            else:
                frame_on = bool(frame_spec)
                frame_cfg = {}
            if frame_on:
                ax.add_patch(mpatches.Rectangle(
                    (0, 0), 1, 1, transform=ax.transAxes, fill=False,
                    edgecolor=frame_cfg.get("color", "#222222"),
                    linewidth=float(frame_cfg.get("lineWidth", 0.75)),
                    zorder=46, clip_on=False))
                if bool(frame_cfg.get("double", True)):
                    gap_mm = float(frame_cfg.get("innerGapMm", 0.8))
                    gx, gy = gap_mm / cell_w, gap_mm / cell_h
                    if 0.0 < gx < 0.2 and 0.0 < gy < 0.2:
                        ax.add_patch(mpatches.Rectangle(
                            (gx, gy), 1.0 - 2 * gx, 1.0 - 2 * gy,
                            transform=ax.transAxes, fill=False,
                            edgecolor=frame_cfg.get("color", "#222222"),
                            linewidth=float(frame_cfg.get("innerLineWidth", 0.4)),
                            zorder=46, clip_on=False))

            # ------------- tag -------------
            tag = p.get("tag")
            if tag:
                deco.append(ax.text(0.012, 0.985, str(tag), transform=ax.transAxes, ha="left", va="top",
                                    fontsize=style["tagPt"], color=text_color, zorder=30))

            # ------------- scale bar -------------
            fp = furniture_layout.get((r, c))
            scale_bar_drawn = False
            if p.get("scaleBar", False):
                if not target_pc.is_projected:
                    warnings.append(f"panel ({r},{c})：地图是地理坐标系，未画自动比例尺；可在 spec.crs 选择投影坐标系（可用 gis_map_inspect 的 projectionSuggestions）")
                elif (not target_pc.axis_info) or (str(target_pc.axis_info[0].unit_name).lower() not in ("metre", "meter", "m")):
                    warnings.append(f"panel ({r},{c})：投影坐标单位不是米，未画自动比例尺（避免把英尺等单位误标成 km/m）")
                elif fp and fp.get("scaleBar"):
                    frac = fp["barFrac"]
                    x0, y0 = fp["x0"], fp["y0"]
                    bar_h_frac = scale_bar_h_mm / cell_h
                    scale_bar_drawn = True
                    _segs = int(fp["segments"])
                    _sub = frac / _segs
                    for _si in range(_segs):
                        _face = "#111111" if _si % 2 == 0 else "#FFFFFF"
                        deco.append(ax.add_patch(mpatches.Rectangle((x0 + _si * _sub, y0), _sub, bar_h_frac,
                                                                    transform=ax.transAxes, facecolor=_face,
                                                                    edgecolor="#111111", linewidth=0.5,
                                                                    zorder=40, clip_on=True)))
                    _labs = [(0.0, fp["startText"], "left")]
                    if fp.get("showMid"):
                        _labs.append((0.5, fp["midText"], "center"))
                    _labs.append((1.0, fp["endText"], "right"))
                    if fp["labelPosition"] == "below":
                        _lab_y = y0 - fp["labelGapMm"] / cell_h
                        _lab_va = "top"
                    else:
                        _lab_y = y0 + bar_h_frac + fp["labelGapMm"] / cell_h
                        _lab_va = "bottom"
                    for _fx, _lab, _align in _labs:
                        deco.append(ax.text(x0 + frac * _fx, _lab_y, _lab, transform=ax.transAxes,
                                            ha=_align, va=_lab_va, fontsize=style["scaleBarPt"],
                                            color=text_color, zorder=41))
                    # Unit is a separate token AFTER the right end of the bar,
                    # never attached to the last numeric label.
                    _unit_x = x0 + frac + fp["unitGapMm"] / cell_w
                    _unit_y = y0 + bar_h_frac / 2.0
                    deco.append(ax.text(_unit_x, _unit_y, fp["unit"], transform=ax.transAxes,
                                        ha="left", va="center", fontsize=style["scaleBarPt"],
                                        color=text_color, zorder=41))
            # ------------- north arrow -------------
            arrow_on = bool(p.get("northArrow", False)) and not graticule_enabled(p)
            if p.get("northArrow", False) and graticule_enabled(p):
                warnings.append(f"panel ({r},{c})：已开启经纬网，指北针按规则省略（方向由经纬网表达）")
            if arrow_on:
                ah = arrow_h_mm / cell_h
                aw = (arrow_h_mm * 0.36) / cell_w   # half-width in axes fraction
                base_y = fp["arrowBaseY"] if (fp and fp.get("arrowBaseY") is not None) else 0.036
                cx = (fp["x0"] if fp else 0.045) + aw
                apex = (cx, base_y + ah)
                notch = (cx, base_y + ah * 0.28)
                right_pt = (cx + aw, base_y)
                left_pt = (cx - aw, base_y)
                deco.append(ax.add_patch(mpatches.Polygon([apex, right_pt, notch], closed=True, transform=ax.transAxes,
                                                           facecolor="#111111", edgecolor="#111111", linewidth=0.6, zorder=42, clip_on=True)))
                deco.append(ax.add_patch(mpatches.Polygon([apex, left_pt, notch], closed=True, transform=ax.transAxes,
                                                           facecolor="#FFFFFF", edgecolor="#111111", linewidth=0.6, zorder=43, clip_on=True)))
                deco.append(ax.text(cx, base_y + ah + 0.012, "N", transform=ax.transAxes, ha="center", va="bottom",
                                    fontsize=style["northArrowPt"], fontweight="bold", color=text_color, zorder=44))

            # ------------- per-panel legend (below the map) -------------
            legend = p.get("legend")
            leg_place = legend_layout.get((r, c)) if legend else None
            if legend and leg_place and leg_place.get("placement") == "inside":
                corner = leg_place.get("corner", "top-left")
                ltype = legend.get("type", "colorbar")
                label = legend.get("label", "")
                title_pt = float(style["legendTitlePt"])
                lpt = float(style["legendPt"])
                bar_h_mm = float(legend.get("barHeightMm", max(2.4, min(3.6, S * 0.016))))
                if "widthMm" in legend:
                    lw_mm = float(legend["widthMm"])
                elif ltype == "colorbar":
                    lw_mm = max(32.0, min(68.0, cell_w * 0.40))
                else:
                    lw_mm = max(32.0, min(cell_w * 0.5, 80.0))
                pad_top = 1.0
                if ltype == "colorbar":
                    label_h = (title_pt * 0.3528 * 1.25 + 0.55) if label else 0.0
                    tick_h = lpt * 0.3528 * 1.25 + 0.5
                    bh_mm = pad_top + label_h + bar_h_mm + tick_h + 0.8
                else:
                    bh_mm = float(legend.get("heightMm", max(8.0, lpt * 0.3528 * 3.0 + 1.8)))
                lw_mm = min(lw_mm, cell_w - 4.0)
                bh_mm = min(bh_mm, cell_h * 0.45)
                inset_x = max(2.0, cell_w * 0.03)
                if corner == "top-left":
                    x_mm = inset_x
                    top_off_mm = max(cell_h * 0.07, style["tagPt"] * 0.3528 * 2.6)
                    y0f = 1.0 - (top_off_mm + bh_mm) / cell_h
                elif corner == "top-right":
                    x_mm = cell_w - inset_x - lw_mm
                    y0f = 1.0 - (max(cell_h * 0.045, inset_x) + bh_mm) / cell_h
                elif corner == "bottom-right":
                    x_mm = cell_w - inset_x - lw_mm
                    y0f = 0.045
                else:
                    x_mm = inset_x
                    y0f = 0.105 if p.get("scaleBar") else 0.045
                xf, wf, hf = x_mm / cell_w, lw_mm / cell_w, bh_mm / cell_h
                lax = ax.inset_axes([xf, y0f, wf, hf], transform=ax.transAxes, zorder=70)
                lax.set_facecolor((1, 1, 1, 0.90))
                lax.set_xticks([])
                lax.set_yticks([])
                for sp in lax.spines.values():
                    sp.set_visible(False)
                if ltype == "colorbar":
                    if "color_mappable" not in p_info:
                        warnings.append(f"panel ({r},{c}) 的 colorbar 图例没有可用的栅格图层，已跳过")
                    else:
                        if label:
                            lax.text(0.03, 0.96, label, transform=lax.transAxes, ha="left", va="top",
                                     fontsize=title_pt, color=text_color)
                        bar_bottom_frac = (tick_h + 0.4) / bh_mm
                        cax = lax.inset_axes([0.045, bar_bottom_frac, 0.91, bar_h_mm / bh_mm])
                        cb = ColorbarBase(cax, cmap=p_info["color_mappable"].get_cmap(),
                                          norm=p_info["color_mappable"].norm, orientation="horizontal")
                        cb.outline.set_linewidth(0.45)
                        cb.outline.set_edgecolor("#333333")
                        vmin, vmax = p_info.get("vmin"), p_info.get("vmax")
                        ticks = legend.get("ticks")
                        if ticks is None and vmin is not None and vmax is not None:
                            ticks = [vmin, (vmin + vmax) / 2, vmax]
                        if ticks:
                            cb.set_ticks([float(x) for x in ticks])
                            if legend.get("tickLabels"):
                                cb.set_ticklabels([str(x) for x in legend["tickLabels"]])
                            else:
                                cb.set_ticklabels([_fmt(x) for x in ticks])
                        cb.ax.tick_params(labelsize=lpt, length=2.2, width=0.4, pad=1.2)
                        tl = cb.ax.get_xticklabels()
                        if len(tl) >= 2:
                            tl[0].set_ha("left")
                            tl[-1].set_ha("right")
                elif ltype == "classes":
                    items = legend.get("items") or []
                    handles = [mpatches.Patch(facecolor=it.get("color", "#cccccc"),
                                              edgecolor=it.get("edge", "#666666"), linewidth=0.4,
                                              label=str(it.get("label", ""))) for it in items]
                    if handles:
                        ncol = int(legend.get("ncol", min(len(handles), 3)))
                        lax.legend(handles=handles, loc="center", ncol=ncol, frameon=False,
                                   fontsize=lpt, handlelength=1.15, handleheight=0.85,
                                   handletextpad=0.45, columnspacing=1.0, borderaxespad=0.3)
                else:
                    warnings.append(f"panel ({r},{c}) 的图例类型 {ltype!r} 暂不支持，已跳过")
                deco.append(lax)  # keep later labels away from the inset legend block
                legend = None  # skip the below-frame legend path
            if legend:
                legend_top = top + cell_h + legend_gap
                lx = left
                lt = legend_top
                lw_full = cell_w
                ltype = legend.get("type", "colorbar")
                if ltype == "colorbar":
                    if "color_mappable" not in p_info:
                        warnings.append(f"panel ({r},{c}) 的 colorbar 图例没有可用的栅格图层，已跳过")
                    else:
                        label = legend.get("label", "")
                        title_pt = float(style["legendTitlePt"])
                        label_h = (title_pt * 0.352778 * 1.35) if label else 0.0
                        if label:
                            fig.text(lx / W_mm, 1.0 - lt / H_mm, label, ha="left", va="top",
                                     fontsize=title_pt, color=text_color)
                        bar_top = lt + label_h + 0.45
                        bar_h = float(legend.get("barHeightMm", 2.5))
                        bar_w = float(legend.get("widthMm", min(cell_w, 58.0)))
                        cax = fig.add_axes([lx / W_mm, 1.0 - (bar_top + bar_h) / H_mm, bar_w / W_mm, bar_h / H_mm])
                        cb = ColorbarBase(cax, cmap=p_info["color_mappable"].get_cmap(),
                                          norm=p_info["color_mappable"].norm, orientation="horizontal")
                        cb.outline.set_linewidth(0.45)
                        cb.outline.set_edgecolor("#333333")
                        vmin, vmax = p_info.get("vmin"), p_info.get("vmax")
                        ticks = legend.get("ticks")
                        if ticks is None and vmin is not None and vmax is not None:
                            ticks = [vmin, (vmin + vmax) / 2, vmax]
                        if ticks:
                            cb.set_ticks([float(x) for x in ticks])
                            if legend.get("tickLabels"):
                                cb.set_ticklabels([str(x) for x in legend["tickLabels"]])
                            else:
                                cb.set_ticklabels([_fmt(x) for x in ticks])
                        cb.ax.tick_params(labelsize=float(style["legendPt"]), length=2, width=0.4, pad=1.5)
                        # Keep the first/last tick labels inside the page
                        # instead of letting them stick out beyond the cell.
                        tl = cb.ax.get_xticklabels()
                        if len(tl) >= 2:
                            tl[0].set_ha("left")
                            tl[-1].set_ha("right")
                elif ltype == "classes":
                    lax = add_mm(lx, lt, lw_full, legend_h)
                    lax.set_axis_off()
                    items = legend.get("items") or []
                    handles = [mpatches.Patch(facecolor=it.get("color", "#cccccc"),
                                              edgecolor=it.get("edge", "#666666"), linewidth=0.4,
                                              label=str(it.get("label", ""))) for it in items]
                    if handles:
                        ncol = int(legend.get("ncol", min(len(handles), 6)))
                        lax.legend(handles=handles, loc=legend.get("loc", "center left"),
                                   ncol=ncol, frameon=False, fontsize=float(style["legendPt"]),
                                   handlelength=1.1, handleheight=0.8, handletextpad=0.45,
                                   columnspacing=1.2, borderaxespad=0.0, labelspacing=0.6)
                else:
                    warnings.append(f"panel ({r},{c}) 的图例类型 {ltype!r} 暂不支持，已跳过")

            deco_by_pos[(r, c)] = deco
            draw_info[(r, c)] = p_info

        # --- collision-aware vector labels (after all panels are drawn once) ---
        label_stats = {"total": 0, "placed": 0, "skipped": 0, "leaders": 0,
                       "filteredOut": 0, "skippedSamples": []}
        if any(label_jobs_by_pos.values()):
            fig.canvas.draw()
            renderer = fig.canvas.get_renderer()
            for (r, c), jobs in label_jobs_by_pos.items():
                st = _place_labels_on_axes(
                    axes_by_pos[(r, c)], jobs, deco_by_pos.get((r, c), []), renderer,
                    dpi, style, warnings, f"panel ({r},{c})")
            label_stats["total"] += st["total"]
            label_stats["placed"] += st["placed"]
            label_stats["skipped"] += st["skipped"]
            label_stats["leaders"] += st.get("leaders", 0)
            label_stats["filteredOut"] += st.get("filteredOut", 0)
            label_stats["skippedSamples"].extend(st["skippedSamples"])
            label_stats["skippedSamples"] = label_stats["skippedSamples"][:12]

        # --- save ---------------------------------------------------------
        # --- figure-level scale-bar band (v0.6 group furniture) ---------
        if group_scale_on and group_scale_plan:
            gp = group_scale_plan
            gf_total_w = W_mm - 2 * margin_mm
            gf_ax = add_mm(margin_mm, group_furniture_top, gf_total_w, group_furniture_band_h)
            gf_ax.set_axis_off()
            _gf_bar_w_mm = gp["barWidthMm"]
            _gf_block_w = _gf_bar_w_mm + gp["unitGapMm"] + gp["unitWidthMm"]
            _gf_x0 = ((gf_total_w - _gf_block_w) if group_furniture.get("scaleBar") == "bottom-right" else 0.0) / gf_total_w
            _gf_frac = _gf_bar_w_mm / gf_total_w
            _gf_bar_h_frac = scale_bar_h_mm / group_furniture_band_h
            if gp["labelPosition"] == "below":
                _gf_y0 = 1.0 - (0.4 + scale_bar_h_mm) / group_furniture_band_h
                _gf_lab_y = _gf_y0 - gp["labelGapMm"] / group_furniture_band_h
                _gf_lab_va = "top"
            else:
                _gf_content = scale_bar_h_mm + gp["labelGapMm"] + _sb_label_h_mm
                _gf_top0 = max(0.35, (group_furniture_band_h - _gf_content) / 2.0)
                _gf_y0 = 1.0 - (_gf_top0 + _sb_label_h_mm + gp["labelGapMm"] + scale_bar_h_mm) / group_furniture_band_h
                _gf_lab_y = _gf_y0 + _gf_bar_h_frac + gp["labelGapMm"] / group_furniture_band_h
                _gf_lab_va = "bottom"
            _gf_segs = int(gp["segments"])
            _gf_sub = _gf_frac / _gf_segs
            for _gsi in range(_gf_segs):
                _gf_face = "#111111" if _gsi % 2 == 0 else "#FFFFFF"
                gf_ax.add_patch(mpatches.Rectangle((_gf_x0 + _gsi * _gf_sub, _gf_y0), _gf_sub, _gf_bar_h_frac,
                                                    transform=gf_ax.transAxes, facecolor=_gf_face,
                                                    edgecolor="#111111", linewidth=0.5, zorder=40))
            _gf_labs = [(0.0, gp["startText"], "left")]
            if gp.get("showMid"):
                _gf_labs.append((0.5, gp["midText"], "center"))
            _gf_labs.append((1.0, gp["endText"], "right"))
            for _gf_frac_x, _gf_lab, _gf_ha in _gf_labs:
                gf_ax.text(_gf_x0 + _gf_frac * _gf_frac_x, _gf_lab_y, _gf_lab, transform=gf_ax.transAxes,
                           ha=_gf_ha, va=_gf_lab_va, fontsize=style["scaleBarPt"], color=text_color, zorder=41)
            # Unit is a separate token after the bar's right end (not with the numbers).
            gf_ax.text(_gf_x0 + _gf_frac + gp["unitGapMm"] / gf_total_w,
                       _gf_y0 + _gf_bar_h_frac / 2.0, gp["unit"], transform=gf_ax.transAxes,
                       ha="left", va="center", fontsize=style["scaleBarPt"], color=text_color, zorder=41)
            group_furniture.update({
                "barLen": float(gp["barLen"]), "barWidthMm": round(_gf_bar_w_mm, 2),
                "bandTopMm": round(group_furniture_top, 2),
                "bandHeightMm": round(group_furniture_band_h, 2),
                "labelPosition": gp["labelPosition"], "segments": gp["segments"],
                "showMid": bool(gp.get("showMid")), "unit": gp["unit"],
                "unitWidthMm": round(gp["unitWidthMm"], 2),
                "labels": [gp["startText"]] + ([gp["midText"]] if gp.get("showMid") else []) + [gp["endText"]],
            })

        # --- shared legends (v0.6) --------------------------------------
        def _shared_row_index(sl):
            sc = sl.get("scope", "all")
            if isinstance(sc, dict):
                if str(sc.get("by", "")).lower() == "row":
                    return int(sc.get("index", 0))
                return None
            if isinstance(sc, str):
                ss = sc.lower().replace(" ", "")
                if ss.startswith("row:"):
                    return int(ss.split(":", 1)[1])
                if ss == "row":
                    return int(sl.get("index", sl.get("row", 0)))
            return None

        def _shared_source_key(sl):
            src = sl.get("sourcePanel")
            if src is not None:
                if isinstance(src, str):
                    try:
                        return tuple(int(x.strip()) for x in src.replace(" ", "").split(","))
                    except Exception:
                        return None
                if isinstance(src, dict):
                    return (int(src.get("row", 0)), int(src.get("col", 0)))
                if isinstance(src, (list, tuple)) and len(src) == 2:
                    return (int(src[0]), int(src[1]))
                return None
            row_idx = _shared_row_index(sl)
            keys_here = list(draw_info.keys())
            if row_idx is not None:
                keys_here = [k for k in keys_here if k[0] == row_idx]
            return next((k for k in keys_here if "color_mappable" in draw_info.get(k, {})), None)

        def _shared_set_ticks(cb, sl, sinfo, default_count=3):
            ticks = sl.get("ticks")
            if ticks is None and sinfo.get("vmin") is not None and sinfo.get("vmax") is not None:
                vmin_s, vmax_s = float(sinfo["vmin"]), float(sinfo["vmax"])
                if default_count <= 1:
                    ticks = [vmin_s]
                else:
                    ticks = [vmin_s + (vmax_s - vmin_s) * i / (default_count - 1) for i in range(default_count)]
            if ticks:
                cb.set_ticks([float(x) for x in ticks])
                if sl.get("tickLabels"):
                    cb.set_ticklabels([str(x) for x in sl["tickLabels"]])
                else:
                    cb.set_ticklabels([_fmt(x) for x in ticks])

        # bottom shared legends: stacked bands under the grid / group scale bar
        if shared_bottom_specs:
            _sl_cursor = shared_legend_top
            for sl in shared_bottom_specs:
                sltype = sl.get("type", "classes")
                sl_h = float(sl["_heightMm"])
                sl_top = _sl_cursor
                if sltype == "classes":
                    sl_items = sl.get("items") or []
                    sl_handles = [mpatches.Patch(facecolor=it.get("color", "#cccccc"),
                                                 edgecolor=it.get("edge", "#666666"), linewidth=0.4,
                                                 label=str(it.get("label", ""))) for it in sl_items]
                    if sl_handles:
                        sl_ax = add_mm(margin_mm, sl_top, W_mm - 2 * margin_mm, sl_h)
                        sl_ax.set_axis_off()
                        sl_ncol = int(sl.get("ncol", max(1, min(6, len(sl_handles)))))
                        sl_ax.legend(handles=sl_handles, loc=sl.get("loc", "center"), ncol=sl_ncol,
                                     frameon=False, fontsize=float(style["legendPt"]),
                                     handlelength=1.15, handleheight=0.85,
                                     handletextpad=0.5, columnspacing=1.4,
                                     borderaxespad=0.0, labelspacing=0.55)
                elif sltype == "colorbar":
                    src_key = _shared_source_key(sl)
                    if src_key not in draw_info or "color_mappable" not in draw_info.get(src_key, {}):
                        warnings.append("sharedLegends: colorbar 找不到可用的色带来源，已跳过；可设 sourcePanel 或 scope 指明来源 panel。")
                    else:
                        src_info = draw_info[src_key]
                        sl_label = sl.get("label", "")
                        sl_title_pt = float(style["legendTitlePt"])
                        sl_pt = float(style["legendPt"])
                        sl_label_h = (sl_title_pt * 0.3528 * 1.35) if sl_label else 0.0
                        if sl_label:
                            fig.text(0.5, 1.0 - (sl_top + 0.5) / H_mm, sl_label, ha="center", va="top",
                                     fontsize=sl_title_pt, color=text_color)
                        sl_bar_h = float(sl.get("barHeightMm", 2.8))
                        sl_bar_w = float(sl.get("widthMm", min(W_mm - 2 * margin_mm - 30.0, 90.0)))
                        sl_bar_top = sl_top + 1.0 + sl_label_h
                        sl_cax = fig.add_axes([(W_mm - sl_bar_w) / 2.0 / W_mm,
                                               1.0 - (sl_bar_top + sl_bar_h) / H_mm,
                                               sl_bar_w / W_mm, sl_bar_h / H_mm])
                        sl_cb = ColorbarBase(sl_cax, cmap=src_info["color_mappable"].get_cmap(),
                                             norm=src_info["color_mappable"].norm, orientation="horizontal")
                        sl_cb.outline.set_linewidth(0.45)
                        sl_cb.outline.set_edgecolor("#333333")
                        _shared_set_ticks(sl_cb, sl, src_info, default_count=3)
                        sl_cb.ax.tick_params(labelsize=sl_pt, length=2.2, width=0.4, pad=1.2)
                        sl_tls = sl_cb.ax.get_xticklabels()
                        if len(sl_tls) >= 2:
                            sl_tls[0].set_ha("left")
                            sl_tls[-1].set_ha("right")
                _sl_cursor += sl_h + 2.0

        # right-side vertical colorbars: one can be centred on its scoped row
        if shared_right_specs:
            _right_band_left = W_mm - margin_mm - shared_right_w
            for sl in shared_right_specs:
                src_key = _shared_source_key(sl)
                if src_key not in draw_info or "color_mappable" not in draw_info.get(src_key, {}):
                    warnings.append("sharedLegends(右): colorbar 找不到可用的色带来源，已跳过；可设 sourcePanel 或 scope 指明来源 panel。")
                    continue
                src_info = draw_info[src_key]
                row_idx = _shared_row_index(sl)
                if row_idx is not None:
                    if not (0 <= row_idx < rows):
                        warnings.append(f"sharedLegends(右): scope row:{row_idx} 超出行数，已跳过。")
                        continue
                    _cy = grid_top + row_idx * row_step + total_cell_h / 2.0
                else:
                    _cy = (grid_top + grid_bottom) / 2.0
                _len = float(sl.get("lengthMm", min(60.0, max(24.0, total_cell_h * 0.55))))
                if total_cell_h > 2.0:
                    _len = min(_len, total_cell_h - 2.0)
                _rtop = _cy - _len / 2.0
                _bw = float(sl.get("barWidthMm", 3.2))
                _rx = _right_band_left + 2.0
                _rcax = fig.add_axes([_rx / W_mm, 1.0 - (_rtop + _len) / H_mm,
                                      _bw / W_mm, _len / H_mm])
                _rcb = ColorbarBase(_rcax, cmap=src_info["color_mappable"].get_cmap(),
                                    norm=src_info["color_mappable"].norm, orientation="vertical")
                _rcb.outline.set_linewidth(0.45)
                _rcb.outline.set_edgecolor("#333333")
                _shared_set_ticks(_rcb, sl, src_info, default_count=5)
                _rcb.ax.tick_params(labelsize=float(style["legendPt"]), length=2.2, width=0.4, pad=1.2)
                if sl.get("label"):
                    _rcb.set_label(sl["label"], fontsize=float(style["legendTitlePt"]), labelpad=2.0)

        # --- save ---------------------------------------------------------
        export_request = spec.get("exportFormats") or []
        if isinstance(export_request, str):
            export_request = [export_request]
        export_formats = []
        for _fmt_item in export_request:
            _f = str(_fmt_item).lower().strip().lstrip(".")
            if _f in ("png", ""):
                continue
            if _f not in ("pdf", "svg"):
                raise ValueError(f"exportFormats 暂只支持 pdf / svg（收到 {_fmt_item!r}）")
            if _f not in export_formats:
                export_formats.append(_f)
        fig.savefig(out_path, dpi=dpi, facecolor=bg, metadata={"Software": "dsh-map-png"})
        export_files = {}
        for _f in export_formats:
            _ep = out_path.with_suffix("." + _f)
            fig.savefig(_ep, facecolor=bg)
            export_files[_f] = str(_ep)
        plt.close(fig)
        with Image.open(out_path) as im:
            wpx_out, hpx_out = im.size
        elapsed = time.time() - t0
        result = {
            "ok": True,
            "png": str(out_path),
            "widthPx": wpx_out,
            "heightPx": hpx_out,
            "widthMm": round(W_mm, 2),
            "heightMm": round(H_mm, 2),
            "dpi": dpi,
            "layout": {
                "rows": rows, "columns": cols,
                "cellWidthMm": round(cell_w, 2), "cellHeightMm": round(cell_h, 2),
                "gapXMm": round(gap_x_visible, 2), "gapYMm": round(gap_y_visible, 2),
                "gapMode": "visible-footprint",
                "gapStructuralMm": {"x": round(gap_x, 2), "y": round(gap_y, 2)},
                "gapActualVisibleMm": {
                    "x": round(gap_x + 2 * _pad_nominal, 2),
                    "y": round(gap_y + 2 * _pad_nominal, 2),
                },
                "legendBandMm": legend_h if any_below_legend else 0,
                "sharedLegendHeightMm": round(shared_legend_h if shared_legend_on else 0.0, 2),
                "sharedRightLegendWidthMm": round(shared_right_w, 2),
                "groupFurnitureBandMm": round(group_furniture_band_h if group_scale_on else 0.0, 2),
                "graticuleMarginMm": round(grat_margin, 2),
                "edgePadMm": round(edge_pad_mm, 2) if not extent_is_explicit else 0,
                "edgePadActualMm": {"x": round(edge_pad_x_mm, 2), "y": round(edge_pad_y_mm, 2)},
                "extent": [round(x, 6) for x in final_extent],
                "aspectFromData": round(data_aspect, 4),
                "aspectCorrection": round(aspect_corr, 4),
                "extentSource": "spec.extent" if spec.get("extent") else "tight valid-data footprint",
            },
            "furniture": {
                "decorScale": decor_scale,
                "baseShortSideMm": round(S, 2),
                "legendPt": round(style["legendPt"], 2),
                "legendTitlePt": round(style["legendTitlePt"], 2),
                "scaleBarPt": round(style["scaleBarPt"], 2),
                "northArrowPt": round(style["northArrowPt"], 2),
                "scaleBarHeightMm": round(scale_bar_h_mm, 2),
                "northArrowHeightMm": round(arrow_h_mm, 2),
            },
            "legendLayout": {f"{r},{c}": v for (r, c), v in legend_layout.items()},
            "cartographyUsed": cartography_used,
            "userConfirmation": spec.get("userConfirmation"),
            "furniturePlacement": {
                f"{r},{c}": {
                    "corner": v.get("corner"),
                    "occupancy": v.get("occupancy"),
                    "block": v.get("block"),
                    "scaleBar": bool(v.get("scaleBar")),
                    "northArrow": bool(v.get("northArrow")),
                    "barLen": v.get("barLen"),
                    "barWidthMm": v.get("barWidthMm"),
                    "unit": v.get("unit"),
                    "labels": ([v.get("startText"), v.get("midText"), v.get("endText")]
                               if v.get("scaleBar") and v.get("showMid") else
                               [v.get("startText"), v.get("endText")] if v.get("scaleBar") else None),
                    "labelPosition": v.get("labelPosition"),
                    "segments": v.get("segments"),
                } for (r, c), v in furniture_layout.items()
            },
            "scaleBarStyleUsed": {
                "labelPosition": sb_label_pos,
                "segments": sb_seg_pref if sb_seg_pref is not None else "auto",
                "length": sb_len_manual if sb_len_manual is not None else "auto",
                "unit": sb_unit_pref,
            },
            "sharedLegendUsed": shared_legend_on,
            "sharedLegendsUsed": len(shared_legends),
            "groupFurnitureUsed": bool(group_mode),
            "groupFurniture": group_furniture if group_mode else None,
            "exportFormats": export_formats,
            "exportFiles": export_files,
            "crs": _crs_label(target_crs),
            "crsName": target_s.get("name"),
            "crsInfo": crs_info,
            "panels": len(panels),
            "palettesUsed": sorted(set(used_palettes)),
            "labelStats": label_stats,
            "warnings": warnings,
            "elapsedSec": round(elapsed, 2),
        }
        return result
    finally:
        for ls in loaded.values():
            for ly in ls:
                _safe_close(ly)


# ---------------------------------------------------------------------------
# entry point
# ---------------------------------------------------------------------------

def run(req_path: str, result_path: str) -> None:
    try:
        req = json.loads(Path(req_path).read_text(encoding="utf-8"))
        action = req.get("action")
        if action == "inspect":
            result = action_inspect(req)
        elif action == "render":
            result = action_render(req)
        else:
            result = {"ok": False, "error": f"未知 action: {action!r}"}
    except Exception as e:
        result = {"ok": False, "error": _short_error(e), "trace": traceback.format_exc()[-3000:]}
    _write_result(result_path, result)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("usage: map_engine.py <request.json> <result.json>", file=sys.stderr)
        sys.exit(2)
    run(sys.argv[1], sys.argv[2])
