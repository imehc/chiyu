#!/usr/bin/env python3
"""按区域只读检查和裁剪 DEM，保留原始高程；依赖 numpy、rasterio 和 pyproj。"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import numpy as np
from pyproj import Geod, Transformer
import rasterio
from rasterio.windows import Window
from rasterio.warp import transform_bounds


def geographic_bounds(origin: list[float], half_size: float) -> list[float]:
    lon, lat = np.radians(origin)
    frame = np.array([
        [-math.sin(lon), math.cos(lon), 0],
        [-math.sin(lat) * math.cos(lon), -math.sin(lat) * math.sin(lon), math.cos(lat)],
        [math.cos(lat) * math.cos(lon), math.cos(lat) * math.sin(lon), math.sin(lat)],
    ]).T
    ecef = Transformer.from_crs(4979, 4978, always_xy=True)
    geographic = Transformer.from_crs(4978, 4979, always_xy=True)
    anchor = np.array(ecef.transform(*origin, 0))
    corners = np.array([[x, y, 0] for x in (-half_size, half_size) for y in (-half_size, half_size)])
    lon, lat, _ = geographic.transform(*(anchor + corners @ frame.T).T)
    return [float(lon.min()), float(lat.min()), float(lon.max()), float(lat.max())]


def statistics(values: np.ndarray) -> dict:
    values = np.asarray(values, dtype=float)
    values = values[np.isfinite(values)]
    if not values.size:
        return {"count": 0}
    return {"count": int(values.size), "min": float(values.min()), "max": float(values.max()),
        "mean": float(values.mean()), "std": float(values.std()),
        "p05": float(np.percentile(values, 5)), "p50": float(np.percentile(values, 50)),
        "p95": float(np.percentile(values, 95))}


def requested_pixel_bounds(source, bounds: list[float]) -> tuple[np.ndarray, np.ndarray]:
    projected = transform_bounds(4326, source.crs, *bounds, densify_pts=21)
    inverse = ~source.transform
    corners = [inverse * (x, y) for x in projected[::2] for y in projected[1::2]]
    return tuple(np.array(corners).T)


def regional_window(source, bounds: list[float], padding: int = 2) -> Window:
    cols, rows = requested_pixel_bounds(source, bounds)
    left, top = max(0, math.floor(cols.min()) - padding), max(0, math.floor(rows.min()) - padding)
    right = min(source.width, math.ceil(cols.max()) + padding)
    bottom = min(source.height, math.ceil(rows.max()) + padding)
    if right <= left or bottom <= top:
        raise ValueError("The requested scene does not overlap this DEM")
    return Window(left, top, right - left, bottom - top)


def sample_window(values: np.ndarray, transform, crs, lon: np.ndarray, lat: np.ndarray) -> np.ndarray:
    x, y = Transformer.from_crs(4326, crs, always_xy=True).transform(lon, lat)
    inverse = ~transform
    col = inverse.a * x + inverse.b * y + inverse.c - 0.5
    row = inverse.d * x + inverse.e * y + inverse.f - 0.5
    valid = np.isfinite(col) & np.isfinite(row)
    valid &= (col >= 0) & (row >= 0) & (col <= values.shape[1] - 1) & (row <= values.shape[0] - 1)
    col = np.clip(np.nan_to_num(col), 0, values.shape[1] - 1)
    row = np.clip(np.nan_to_num(row), 0, values.shape[0] - 1)
    c0, r0 = np.floor(col).astype(int), np.floor(row).astype(int)
    c1, r1 = np.minimum(c0 + 1, values.shape[1] - 1), np.minimum(r0 + 1, values.shape[0] - 1)
    fx, fy = col - c0, row - r0
    corners = values[r0, c0], values[r0, c1], values[r1, c0], values[r1, c1]
    for corner in corners:
        valid &= np.isfinite(corner)
    result = (corners[0] * (1 - fx) + corners[1] * fx) * (1 - fy)
    result += (corners[2] * (1 - fx) + corners[3] * fx) * fy
    return np.where(valid, result, np.nan)


def compare(values, transform, crs, reference, half_size, origin) -> dict:
    required = {"lon", "lat", "x", "y", "origin"}
    if not required.issubset(reference.files):
        raise ValueError(f"Comparison NPZ requires {sorted(required)}")
    if not np.allclose(reference["origin"][:2], origin, atol=1e-9, rtol=0):
        raise ValueError("Comparison NPZ uses a different scene origin")
    sampled = sample_window(values, transform, crs, reference["lon"], reference["lat"])
    selected = (np.abs(reference["x"])[None, :] <= half_size) & (np.abs(reference["y"])[:, None] <= half_size)
    result = {"note": "Raw DEM values are compared directly; this does not identify their vertical datum."}
    for field in ("orthometricHeight", "ellipsoidHeight"):
        if field not in reference.files:
            continue
        previous = reference[field]
        valid = selected & np.isfinite(sampled) & np.isfinite(previous)
        if not np.any(valid):
            result[field] = {"count": 0}
            continue
        current, old = sampled[valid], previous[valid]
        delta = current - old
        correlation = float(np.corrcoef(current, old)[0, 1]) if current.std() and old.std() else None
        result[field] = {"newRawMinusReference": statistics(delta), "rmse": float(np.sqrt(np.mean(delta**2))),
            "correlation": correlation, "referenceStatistics": statistics(old), "sampledRawStatistics": statistics(current)}
    return result


def inspect(args) -> dict:
    args.output_dir.mkdir(parents=True, exist_ok=True)
    reference = np.load(args.compare_grid) if args.compare_grid else None
    try:
        with rasterio.open(args.dem, "r") as source:
            if source.crs is None:
                raise ValueError("DEM has no declared CRS; a geographic crop cannot be located")
            if source.count != 1:
                raise ValueError("Expected a single-band elevation raster")
            geographic = Transformer.from_crs(source.crs, 4326, always_xy=True)
            projected = Transformer.from_crs(4326, source.crs, always_xy=True)
            center = projected.transform(*args.origin)
            col, row = (~source.transform) * center
            p0 = geographic.transform(*(source.transform * (col, row)))
            pe = geographic.transform(*(source.transform * (col + 1, row)))
            pn = geographic.transform(*(source.transform * (col, row + 1)))
            geod = Geod(ellps="WGS84")
            report = {"source": {"path": str(args.dem.resolve()), "bytes": args.dem.stat().st_size,
                "crs": str(source.crs), "crsWkt": source.crs.to_wkt(), "shape": [source.height, source.width],
                "bounds": list(source.bounds), "wgs84Bounds": list(transform_bounds(source.crs, 4326, *source.bounds)),
                "transform": list(source.transform)[:6], "pixelMetersAtOrigin": [geod.inv(*p0, *pe)[2], geod.inv(*p0, *pn)[2]],
                "dtype": source.dtypes[0], "nodata": source.nodata if source.nodata is None or np.isfinite(source.nodata) else str(source.nodata), "units": list(source.units),
                "scales": list(source.scales), "offsets": list(source.offsets), "blockShapes": list(source.block_shapes),
                "compression": str(source.compression), "overviews": source.overviews(1),
                "tags": source.tags(), "bandTags": source.tags(1)},
                "origin": args.origin, "heightPolicy": "No scale, offset, geoid or vertical datum conversion is applied; raw values are preserved.",
                "caution": "Pixel spacing alone does not establish native resolution or height accuracy. Confirm the source height units and vertical datum before generating terrain.", "regions": {}}
            for name, half_size in (("core", 3000), ("outer", 6000)):
                bounds = geographic_bounds(args.origin, half_size)
                cols, rows = requested_pixel_bounds(source, bounds)
                fully_covered = bool(cols.min() >= 0 and rows.min() >= 0 and cols.max() <= source.width and rows.max() <= source.height)
                window = regional_window(source, bounds)
                raw = source.read(1, window=window, masked=True)
                values = raw.astype(float).filled(np.nan)
                transform = source.window_transform(window)
                path = args.output_dir / f"{name}-native-dem.tif"
                if path.resolve() == args.dem.resolve():
                    raise ValueError("Crop output must not overwrite the source")
                profile = source.profile.copy()
                profile.update(width=int(window.width), height=int(window.height), transform=transform,
                    tiled=True, blockxsize=128, blockysize=128, compress="deflate",
                    predictor=3 if np.issubdtype(raw.dtype, np.floating) else 2)
                with rasterio.open(path, "w", **profile) as target:
                    target.write(raw.data, 1)
                    target.write_mask((np.isfinite(values) * 255).astype(np.uint8))
                    target.scales, target.offsets = source.scales, source.offsets
                    target.units = source.units
                    target.update_tags(**source.tags())
                    target.update_tags(source_file=args.dem.name, height_processing="NONE - original raw values and CRS preserved")
                    # 整幅源数据的统计值不适用于当前裁剪区域。
                    target.update_tags(1, **{k: v for k, v in source.tags(1).items() if not k.startswith("STATISTICS_")})
                region = {"requestedWgs84Bounds": bounds, "requestedRegionFullyCovered": fully_covered,
                    "cropWgs84Bounds": list(transform_bounds(source.crs, 4326, *rasterio.windows.bounds(window, source.transform))),
                    "window": list(window.flatten()), "shape": list(raw.shape), "invalidFraction": float((~np.isfinite(values)).mean()),
                    "rawHeightStatistics": statistics(values), "path": str(path.resolve()), "bytes": path.stat().st_size}
                if reference is not None:
                    region["comparison"] = compare(values, transform, source.crs, reference, half_size, args.origin)
                report["regions"][name] = region
            return report
    finally:
        if reference is not None:
            reference.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dem", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, default=Path("/private/tmp/road-dem-inspect"))
    parser.add_argument("--origin", type=float, nargs=2, default=[107.72, 29.44], metavar=("LON", "LAT"))
    parser.add_argument("--compare-grid", type=Path, help="Optional existing terrain.npz with geographic samples and height fields")
    args = parser.parse_args()
    if not (-180 <= args.origin[0] <= 180 and -90 < args.origin[1] < 90):
        parser.error("--origin requires a longitude in [-180, 180] and latitude in (-90, 90)")
    report = inspect(args)
    report_path = args.output_dir / "audit.json"
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + "\n")
    print(json.dumps({"report": str(report_path.resolve()), "regions": report["regions"]}, indent=2, ensure_ascii=False, allow_nan=False))


if __name__ == "__main__":
    main()
