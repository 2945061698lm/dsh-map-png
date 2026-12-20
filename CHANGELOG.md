# Changelog

## 0.6.0 — 2026-12-20

- **Cartography choice card + confirmation receipt**: `gis_map_inspect` returns `cartographyChoices` and a ready-to-paste `userFacingChoiceCard`; `gis_map_render` requires `spec.cartography` and `spec.userConfirmation` (`confirmed:true`, non-empty `reply`). Missing receipt returns `user_confirmation_required` instead of rendering.
- **Visible-gap semantics**: `gapXMm` / `gapYMm` now mean the visible gap between adjacent data footprints; structGap = max(0, gap - 2*edgePadMm). Reports `layout.gapActualVisibleMm` / `gapStructuralMm`.
- **Group-level furniture**: in multi-panel grids panel-level scaleBar/northArrow flags are promoted to one figure-level placement; north arrow top-left/top-right corner once, scale bar in a thin bottom band (bottom-right default, bottom-left optional) via `groupFurniture`. Reports `groupFurnitureUsed`, `groupFurniture`, `layout.groupFurnitureBandMm`.
- **Scoped shared legends**: `sharedLegends` accepts `scope:"all"|"row:N"`, `placement:"bottom"|"right"` and `type:"classes"|"colorbar"`; one shared colorbar can be placed below (horizontal) or right (vertical, row centre). Old `sharedLegend` still works.
- **Continuous vector fill**: `style.type:"continuous"` (alias `graduated`) with `field`, palette/colors and optional vmin/vmax; shares the same cmap/norm with the colorbar legend.
- **PDF/SVG export**: top-level `exportFormats:["pdf","svg"]`, paths in `exportFiles`.
- Single-panel furniture auto-placement scans data occupancy; narrow scale bars drop the middle label to avoid text collision.
- Tests: `tests/test_v06_features.py` covers confirmation receipt, visible gap, group furniture, shared legend, continuous vector fill and right/bottom colorbars; previous tests still pass.

## 0.5.0 — 2026-12-20

- Projection choice is now an explicit workflow step. `gis_map_inspect` returns `projectionChoiceRequired: true` and numbered `projectionSuggestions` (crs, name, why, recommended) for geographic data.
- `gis_map_render` refuses to render geographic data without a chosen projection and returns `errorCode: "projection_choice_required"` with the same options and `howToApply`.
- After the user chooses, put the selected `crs` in `spec.crs`; the engine reprojects in memory, keeps the source file untouched, reports `crsInfo.reprojected`, round-trip errors and distance checks, and enables scale bars for projected data.
- Explicit opt-out for purely geographic illustrative maps: `allowGeographic: true` (no automatic scale bar).
- Regression tests cover the projection-choice gate and the aspect fix.

## 0.4.1 — 2026-12-20

- Fixed geographic display aspect: `cellHeight = cellWidth / (degreeAspect / (1/cos(mid-latitude)))`; call `ax.set_aspect(aspectCorrection)` after plotting.
- Prevents high-latitude maps from being horizontally letter-boxed inside their cell and removes the apparent difference in column gaps between provinces.
- `result.layout.aspectCorrection` is reported. Cross-latitude regression test added.

## 0.4.0 — 2026-12-20

- Default `edgePadMm: 1.0` paper-millimetre safety margin around the tight data extent.
- Double-line neatline by default (`double`, `innerGapMm`, `innerLineWidth`).
- Manual label fallback: `labels.only`, `exclude`, `overrides` with `dxPt`, `dyPt`, `leader`; `labelStats.leaders`.

## 0.3.0 — 2026-12-20

- Tight valid-data extent for rasters and vectors after reprojection.
- Legend auto-placement inside a blank corner of a framed map with fallback below.
- Proportional map furniture from the frame short side and `decorScale`.
- Graticule labels outside the frame (latitude vertical on both sides) with ticks; graticule suppresses the north arrow.

## 0.2.0 — 2026-12-20

- Safe CRS choice with `projectionSuggestions`, in-memory reprojection and `crsInfo` round-trip/distance checks.
- Graticule support and collision-aware vector labels.

## 0.1.0

- Initial local Python PNG map-plate engine and DSH bundle integration.
