"""v0.6 feature tests: cartography gate, shared legend, PDF/SVG export."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

import geopandas as gpd
from shapely.geometry import box


ENGINE = Path(__file__).resolve().parents[1] / "engine" / "map_engine.py"


def _run(spec, td, tag="x"):
    spec_path, req_path, res_path = td / f"{tag}_spec.json", td / f"{tag}_req.json", td / f"{tag}_res.json"
    out_path = td / f"{tag}.png"
    spec_path.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
    req_path.write_text(json.dumps({
        "action": "render", "specPath": str(spec_path), "outPath": str(out_path), "dpi": 100,
    }), encoding="utf-8")
    subprocess.run([sys.executable, "-X", "utf8", str(ENGINE), str(req_path), str(res_path)],
                   check=True, timeout=180)
    return json.loads(res_path.read_text(encoding="utf-8")), out_path


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="dsh-map-png-v06-") as tmp:
        td = Path(tmp)
        boxes = [box(120 + c, 41.0 - 0.6 * r, 121 + c, 41.0 - 0.6 * (r - 1)) for r, c in
                 [(1, 0), (1, 1), (2, 0), (2, 1)]]
        gdf = gpd.GeoDataFrame({"cat": ["甲", "乙", "甲", "乙"]}, geometry=boxes, crs="EPSG:4326")
        gdf.to_file(td / "grid.geojson", driver="GeoJSON")
        layer = {
            "path": "grid.geojson",
            "style": {
                "kind": "vector", "type": "categorical", "field": "cat",
                "colors": {"甲": "#1A9850", "乙": "#F4D35E"}, "edge": "#FFFFFF", "edgeWidth": 0.4,
            },
        }
        base = {
            "canvas": {"widthMm": 150, "dpi": 100, "marginMm": 3},
            "crs": "EPSG:32651",
        }
        # 1) projected data without cartography form -> form gate
        gated = {**base, "panels": [{"row": 0, "col": 0, "layers": [layer]}]}
        r0, _ = _run(gated, td, "gated")
        assert not r0["ok"] and r0.get("errorCode") == "cartography_choice_required", r0
        assert r0.get("cartographyChoiceRequired") and r0.get("cartographyChoices"), r0
        assert r0.get("projectionChoiceRequired") is False
        print("cartography form gate PASS")

        form = {"orientation": "north-arrow", "frame": "none", "scaleBar": True}
        spec = {
            **base,
            "layout": {"gapXMm": 3.5, "gapYMm": 4.5, "groupFurnitureBandMm": 9.25},
            "cartography": form,
            "userConfirmation": {"confirmed": True, "reply": "测试：指北针式、无图框、要比例尺"},
            "sharedLegend": {
                "type": "classes", "ncol": 2,
                "items": [{"label": "甲类", "color": "#1A9850"}, {"label": "乙类", "color": "#F4D35E"}],
            },
            "exportFormats": ["pdf", "svg"],
            "panels": [
                {"row": 0, "col": 0, "layers": [layer]},
                {"row": 0, "col": 1, "layers": [layer]},
            ],
        }
        no_conf = json.loads(json.dumps(spec))
        no_conf.pop("userConfirmation")
        rnc, _ = _run(no_conf, td, "no_conf")
        assert not rnc["ok"] and rnc.get("errorCode") == "user_confirmation_required", rnc
        assert rnc.get("userFacingChoiceCard") and rnc.get("cartographyChoices")
        print("user confirmation receipt gate PASS")

        r1, out1 = _run(spec, td, "shared")
        assert r1["ok"], r1.get("error")
        assert r1.get("sharedLegendUsed") is True
        assert r1["layout"]["legendBandMm"] == 0 and r1["layout"]["sharedLegendHeightMm"] > 0
        assert r1["layout"]["gapActualVisibleMm"] == {"x": 3.5, "y": 4.5}
        assert set(r1.get("exportFiles", {})) == {"pdf", "svg"}
        assert Path(r1["exportFiles"]["pdf"]).exists() and Path(r1["exportFiles"]["svg"]).exists()
        assert Path(r1["exportFiles"]["pdf"]).read_bytes()[:5] == b"%PDF-"
        assert "<svg" in Path(r1["exportFiles"]["svg"]).read_text(encoding="utf-8")[:1000]
        assert r1.get("groupFurnitureUsed") is True
        assert r1["groupFurniture"]["scaleBar"] == "bottom-right"
        assert r1["layout"]["groupFurnitureBandMm"] > 0
        assert r1["layout"]["groupFurnitureBandMm"] == 9.25
        assert sum(1 for v in r1["furniturePlacement"].values() if v["northArrow"]) == 1
        assert not any(v["scaleBar"] for v in r1["furniturePlacement"].values())
        gf = r1["groupFurniture"]
        assert gf["barWidthMm"] > 0 and gf["showMid"] is True and gf["segments"] in (2, 4)
        assert gf["unit"] == "km" and all("km" not in t for t in gf["labels"])
        assert abs(gf["barLen"] / (r1["layout"]["extent"][2] - r1["layout"]["extent"][0]) - 0.36) <= 0.08
        assert abs(gf["barWidthMm"] - gf["barLen"] /
                   (r1["layout"]["extent"][2] - r1["layout"]["extent"][0]) *
                   r1["layout"]["cellWidthMm"]) < 0.02
        print("visible gap + group furniture + shared legend + PDF/SVG export PASS")

        # 1b) numbers above the bar, unit still separate after the bar
        spec_above = json.loads(json.dumps(spec))
        spec_above["scaleBarStyle"] = {"labelPosition": "above"}
        r1a, _ = _run(spec_above, td, "above")
        assert r1a["ok"], r1a.get("error")
        assert r1a["groupFurniture"]["labelPosition"] == "above"
        assert r1a["scaleBarStyleUsed"]["labelPosition"] == "above"
        assert "km" not in " ".join(r1a["groupFurniture"]["labels"])
        print("scale-bar labels above + unit after bar PASS")

        # 1c) single-panel path still draws a styled, unit-separated scale bar
        single_spec = {
            **base,
            "cartography": {"orientation": "north-arrow", "frame": "none", "scaleBar": True},
            "userConfirmation": {"confirmed": True, "reply": "测试：单幅，指北针，比例尺"},
            "panels": [{"row": 0, "col": 0, "layers": [layer]}],
        }
        r1s, _ = _run(single_spec, td, "single_scale")
        assert r1s["ok"], r1s.get("error")
        fp0 = r1s["furniturePlacement"]["0,0"]
        assert fp0["scaleBar"] and fp0["unit"] == "km" and fp0["labels"]
        assert all("km" not in str(t) for t in fp0["labels"])
        print("single-panel styled scale bar PASS")

        # 2) vector continuous fill + right-side row colorbar / bottom colorbar
        gdf_cont = gdf.copy()
        gdf_cont["v"] = [1.0, 2.0, 3.0, 4.0]
        gdf_cont.to_file(td / "cont.geojson", driver="GeoJSON")
        cont_layer = {
            "path": "cont.geojson",
            "style": {"kind": "vector", "type": "continuous", "field": "v",
                      "palette": "seq-nuanxia-05", "vmin": 1.0, "vmax": 4.0,
                      "edge": "#FFFFFF", "edgeWidth": 0.4},
        }
        cont_spec = {
            **base,
            "cartography": {"orientation": "none", "frame": "none", "scaleBar": False},
            "userConfirmation": {"confirmed": True, "reply": "测试：连续填色，右侧色带"},
            "sharedLegends": [{
                "type": "colorbar", "placement": "right", "scope": "row:0",
                "label": "测试指标", "lengthMm": 30.0, "barWidthMm": 3.0,
            }],
            "panels": [{"row": 0, "col": 0, "layers": [cont_layer]}],
        }
        r3, _ = _run(cont_spec, td, "cont_right")
        assert r3["ok"], r3.get("error")
        assert r3.get("sharedLegendsUsed") == 1 and r3["layout"]["sharedRightLegendWidthMm"] > 0
        assert r3["layout"]["sharedLegendHeightMm"] == 0
        print("vector continuous fill + right colorbar PASS")

        cont_spec["sharedLegends"][0]["placement"] = "bottom"
        r4, _ = _run(cont_spec, td, "cont_bottom")
        assert r4["ok"], r4.get("error")
        assert r4["layout"]["sharedLegendHeightMm"] > 0 and r4["layout"]["sharedRightLegendWidthMm"] == 0
        print("bottom colorbar PASS")

        # 3) legacy form switches alone (no cartography object) are not used
        #    to bypass the form gate when frame/orientation are not explicitly chosen.
        legacy = {**base, "panels": [{"row": 0, "col": 0, "layers": [layer], "northArrow": True}]}
        r2, _ = _run(legacy, td, "legacy")
        assert not r2["ok"] and r2.get("errorCode") == "cartography_choice_required"
        print("legacy-switch fallback gate PASS")


if __name__ == "__main__":
    main()
