"""Regression tests for the v0.4.1 geographic-aspect fix.

The bug: for a degree-based CRS, GeoPandas sets the display aspect to
1/cos(mid-latitude).  The layout used the raw degree aspect, so high-latitude
maps were horizontally letter-boxed inside their cells (Liaoning looked more
widely spaced than Hunan although both used cellWidth=84mm, gapXMm=4mm).

This test renders the same synthetic polygon at two latitudes and checks that
the layout uses the display aspect and that the rendered polygon actually
fills the cell width at both latitudes.
"""
from __future__ import annotations

import json
import math
import subprocess
import sys
import tempfile
from pathlib import Path

import geopandas as gpd
import numpy as np
from PIL import Image
from shapely.geometry import box


ENGINE = Path(__file__).resolve().parents[1] / "engine" / "map_engine.py"


def run_case(lat: float) -> tuple[float, float]:
    with tempfile.TemporaryDirectory(prefix="dsh-map-png-aspect-") as tmp:
        td = Path(tmp)
        gdf = gpd.GeoDataFrame(
            {"name": ["cell"]},
            geometry=[box(0.0, lat, 2.0, lat + 1.0)],
            crs="EPSG:4326",
        )
        gdf.to_file(td / "poly.geojson", driver="GeoJSON")
        spec = {
            "canvas": {"widthMm": 120, "dpi": 100, "marginMm": 3},
            "edgePadMm": 0,
            "allowGeographic": True,  # only this test wants a degree-based display
            "cartography": {"orientation": "none", "frame": "none", "scaleBar": False},
            "userConfirmation": {"confirmed": True, "reply": "测试：无方向、无图框、不要比例尺"},
            "panels": [{
                "row": 0, "col": 0,
                "layers": [{
                    "path": "poly.geojson",
                    "style": {
                        "kind": "vector", "type": "single",
                        "color": "#1A9850", "edge": "#1A9850", "edgeWidth": 0.2,
                    },
                }],
            }],
        }
        spec_path = td / "spec.json"
        out_path = td / "out.png"
        req_path = td / "req.json"
        res_path = td / "res.json"
        spec_path.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
        req_path.write_text(json.dumps({
            "action": "render", "specPath": str(spec_path),
            "outPath": str(out_path), "dpi": 100,
        }), encoding="utf-8")
        subprocess.run(
            [sys.executable, "-X", "utf8", str(ENGINE), str(req_path), str(res_path)],
            check=True, timeout=180,
        )
        result = json.loads(res_path.read_text(encoding="utf-8"))
        assert result.get("ok"), result
        layout = result["layout"]
        midlat = lat + 0.5
        expected_corr = 1.0 / math.cos(math.radians(midlat))
        assert abs(layout["aspectCorrection"] - expected_corr) < 0.002, layout
        # display aspect = (2 degrees / 1 degree) * cos(midlat)
        expected_cell_h = layout["cellWidthMm"] / (2.0 * math.cos(math.radians(midlat)))
        assert abs(layout["cellHeightMm"] - expected_cell_h) < 0.01, layout

        arr = np.asarray(Image.open(out_path).convert("RGB"))
        colored = (arr.max(2).astype(int) - arr.min(2).astype(int)) > 20
        cols = np.where(colored.any(axis=0))[0]
        assert len(cols), "no coloured polygon pixels found"
        measured_mm = (cols.max() - cols.min() + 1) / 100.0 * 25.4
        cell_w_mm = layout["cellWidthMm"]
        # The polygon spans the full extent.  A letter-boxed rendering would
        # measure only cos(midlat) of the cell width (~49% at 60.5N).
        assert measured_mm > 0.98 * cell_w_mm, (lat, measured_mm, cell_w_mm)
        assert measured_mm < 1.02 * cell_w_mm, (lat, measured_mm, cell_w_mm)
        return layout["aspectCorrection"], measured_mm


def test_projection_choice_gate() -> None:
    """v0.5: render on a geographic CRS first returns a projection choice."""
    with tempfile.TemporaryDirectory(prefix="dsh-map-png-project-") as tmp:
        td = Path(tmp)
        gdf = gpd.GeoDataFrame({"name": ["cell"]}, geometry=[box(120, 40, 122, 41)], crs="EPSG:4326")
        gdf.to_file(td / "poly.geojson", driver="GeoJSON")
        spec = {
            "canvas": {"widthMm": 120, "dpi": 80, "marginMm": 3},
            "panels": [{"row": 0, "col": 0, "layers": [{
                "path": "poly.geojson",
                "style": {"kind": "vector", "type": "single", "color": "#1A9850"},
            }]}],
        }
        sp, rq, rs = td / "spec.json", td / "req.json", td / "res.json"
        out = td / "out.png"
        sp.write_text(json.dumps(spec), encoding="utf-8")
        rq.write_text(json.dumps({"action": "render", "specPath": str(sp), "outPath": str(out)}), encoding="utf-8")
        subprocess.run([sys.executable, "-X", "utf8", str(ENGINE), str(rq), str(rs)], check=True, timeout=180)
        first = json.loads(rs.read_text(encoding="utf-8"))
        assert not first["ok"] and first.get("errorCode") == "projection_choice_required", first
        options = first.get("projectionSuggestions") or []
        assert options and "option 1:" in first["error"], first.get("error")
        assert first.get("cartographyChoiceRequired") is True, first
        assert (first.get("cartographyChoices") or {}).get("orientation"), first

        spec["crs"] = options[0]["crs"]
        spec["cartography"] = {"orientation": "none", "frame": "none", "scaleBar": False}
        spec["userConfirmation"] = {"confirmed": True, "reply": "测试：选投影1、无方向、无图框、无比例尺"}
        sp.write_text(json.dumps(spec), encoding="utf-8")
        subprocess.run([sys.executable, "-X", "utf8", str(ENGINE), str(rq), str(rs)], check=True, timeout=180)
        second = json.loads(rs.read_text(encoding="utf-8"))
        assert second["ok"] and second["crsInfo"]["reprojected"], second.get("error") or second["crsInfo"]
        assert out.exists()
    print("projection choice gate PASS:", options[0]["crs"])


def main() -> None:
    for lat in (0.0, 30.0, 60.0):
        corr, measured = run_case(lat)
        print(f"midlat ~{lat + 0.5:g}N: aspectCorrection={corr:.4f}, "
              f"rendered width={measured:.2f}mm (fills cell)")
    print("geographic aspect regression PASS")
    test_projection_choice_gate()


if __name__ == "__main__":
    main()
