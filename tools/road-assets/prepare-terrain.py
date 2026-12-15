#!/usr/bin/env python3
"""生成武隆区域的本地 DEM 网格、地形和影像瓦片；依赖 numpy、rasterio、pyproj 和 Pillow。"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import shutil
import struct
import subprocess

import numpy as np
from PIL import Image
from pyproj import Transformer
import rasterio
from rasterio.enums import Resampling
from rasterio.windows import Window, from_bounds
from rasterio.warp import reproject, transform_bounds

ORIGIN = np.array([107.72, 29.44, 0.0])
CORE_HALF_SIZE = 3000.0
OUTER_HALF_SIZE = 6000.0
GRID_STEP = 30.0
DEM_URL = (
    "https://copernicus-dem-30m.s3.amazonaws.com/"
    "Copernicus_DSM_COG_10_N29_00_E107_00_DEM/"
    "Copernicus_DSM_COG_10_N29_00_E107_00_DEM.tif"
)
GEOID_URL = "https://cdn.proj.org/us_nga_egm08_25.tif"
DEM_CREDIT = "Copernicus DEM GLO-30 © DLR e.V. 2010-2014 and © Airbus Defence and Space GmbH 2014-2018"
IMAGE_CREDIT = "Contains modified Copernicus Sentinel data (2025)"
DEFAULT_SCENE_ID = "S2A_T48RYT_20250613T033926_L2A"
ECEF = Transformer.from_crs(4979, 4978, always_xy=True)
GEODETIC = Transformer.from_crs(4978, 4979, always_xy=True)
EARTH_RADIUS = 6378137.0
ELLIPSOID_RADII = np.array([6378137.0, 6378137.0, 6356752.314245179])


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n")


def download(url: str, path: Path) -> None:
    if path.exists() and path.stat().st_size > 1000:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".part")
    subprocess.run(
        ["curl", "--fail", "--location", "--retry", "3", "--connect-timeout", "15", "--max-time", "180", "--output", str(temporary), url],
        check=True,
    )
    temporary.replace(path)


def enu_frame() -> tuple[np.ndarray, np.ndarray]:
    lon, lat = np.radians(ORIGIN[:2])
    east = [-math.sin(lon), math.cos(lon), 0.0]
    north = [-math.sin(lat) * math.cos(lon), -math.sin(lat) * math.sin(lon), math.cos(lat)]
    up = [math.cos(lat) * math.cos(lon), math.cos(lat) * math.sin(lon), math.sin(lat)]
    return np.array(ECEF.transform(*ORIGIN)), np.array([east, north, up]).T


def geographic_bounds(half_size: float) -> list[float]:
    anchor, frame = enu_frame()
    corners = np.array([[x, y, 0.0] for x in (-half_size, half_size) for y in (-half_size, half_size)])
    xyz = anchor + corners @ frame.T
    lon, lat, _ = GEODETIC.transform(*xyz.T)
    return [float(min(lon)), float(min(lat)), float(max(lon)), float(max(lat))]


class RasterSampler:
    """读取局部栅格窗口，再对像元中心进行双线性采样。"""

    def __init__(self, path: Path, bounds: list[float] | None = None):
        with rasterio.open(path) as source:
            if bounds is None:
                window = Window(0, 0, source.width, source.height)
            else:
                wanted = from_bounds(*bounds, transform=source.transform)
                left = max(0, math.floor(wanted.col_off) - 2)
                top = max(0, math.floor(wanted.row_off) - 2)
                right = min(source.width, math.ceil(wanted.col_off + wanted.width) + 2)
                bottom = min(source.height, math.ceil(wanted.row_off + wanted.height) + 2)
                if right <= left or bottom <= top:
                    raise ValueError(f"Requested sampling window does not overlap {path}")
                window = Window(left, top, right - left, bottom - top)
            self.values = source.read(1, window=window).astype(np.float64)
            self.inverse = ~source.window_transform(window)
            self.nodata = source.nodata
            self.crs = str(source.crs)

    def sample(self, lon: np.ndarray, lat: np.ndarray) -> np.ndarray:
        col = self.inverse.a * lon + self.inverse.b * lat + self.inverse.c - 0.5
        row = self.inverse.d * lon + self.inverse.e * lat + self.inverse.f - 0.5
        valid = (col >= 0) & (row >= 0) & (col <= self.values.shape[1] - 1) & (row <= self.values.shape[0] - 1)
        col = np.clip(col, 0, self.values.shape[1] - 1)
        row = np.clip(row, 0, self.values.shape[0] - 1)
        c0, r0 = np.floor(col).astype(int), np.floor(row).astype(int)
        c1, r1 = np.minimum(c0 + 1, self.values.shape[1] - 1), np.minimum(r0 + 1, self.values.shape[0] - 1)
        fx, fy = col - c0, row - r0
        value = (self.values[r0, c0] * (1 - fx) + self.values[r0, c1] * fx) * (1 - fy)
        value += (self.values[r1, c0] * (1 - fx) + self.values[r1, c1] * fx) * fy
        corners = (self.values[r0, c0], self.values[r0, c1], self.values[r1, c0], self.values[r1, c1])
        for corner in corners:
            valid &= np.isfinite(corner)
            if self.nodata is not None:
                valid &= corner != self.nodata
        return np.where(valid, value, 0.0)


def prepare_grid(source_dir: Path) -> dict:
    download(DEM_URL, source_dir / "copernicus-n29-e107.tif")
    download(GEOID_URL, source_dir / "us_nga_egm08_25.tif")
    sample_bounds = geographic_bounds(OUTER_HALF_SIZE)
    dem = RasterSampler(source_dir / "copernicus-n29-e107.tif", sample_bounds)
    geoid = RasterSampler(source_dir / "us_nga_egm08_25.tif", sample_bounds)
    x = np.arange(-OUTER_HALF_SIZE, OUTER_HALF_SIZE + GRID_STEP / 2, GRID_STEP)
    y = x.copy()
    xx, yy = np.meshgrid(x, y)
    zz = np.zeros_like(xx)
    anchor, frame = enu_frame()
    # 求解地表高程，同时保持导出的规则 ENU 平面网格。
    for _ in range(4):
        local = np.stack((xx, yy, zz), axis=-1)
        xyz = anchor + local @ frame.T
        lon, lat, _ = GEODETIC.transform(*np.moveaxis(xyz, -1, 0))
        orthometric = dem.sample(lon, lat)
        undulation = geoid.sample(lon, lat)
        height = orthometric + undulation
        surface = np.stack(ECEF.transform(lon, lat, height), axis=-1)
        zz = ((surface - anchor) @ frame)[..., 2]
    np.savez_compressed(
        source_dir / "terrain.npz", x=x, y=y, z=zz, origin=ORIGIN,
        lon=lon, lat=lat, ellipsoidHeight=height, orthometricHeight=orthometric,
        geoidUndulation=undulation, gridStep=np.array(GRID_STEP),
    )
    metadata = {
        "origin": ORIGIN.tolist(), "units": "metres", "gridStep": GRID_STEP,
        "shape": list(zz.shape), "xRange": [-6000, 6000], "yRange": [-6000, 6000],
        "rowOrder": "south-to-north", "heightDatum": "WGS84 ellipsoidal height",
        "localHeight": "ENU up from origin at ellipsoidal height zero",
        "sourceHeightDatum": "EGM2008 orthometric height; h=H+N from PROJ EGM2008 grid",
        "coreBounds": geographic_bounds(CORE_HALF_SIZE), "bounds": geographic_bounds(OUTER_HALF_SIZE),
        "minHeight": float(height.min()), "maxHeight": float(height.max()),
        "minLocalHeight": float(zz.min()), "maxLocalHeight": float(zz.max()),
        "geoidUndulationRange": [float(undulation.min()), float(undulation.max())],
        "source": DEM_URL, "geoidSource": GEOID_URL, "credit": DEM_CREDIT,
    }
    write_json(source_dir / "terrain-grid.json", metadata)
    print(f"GRID_READY {source_dir / 'terrain.npz'} {zz.shape} heights {height.min():.2f}..{height.max():.2f} m", flush=True)
    return metadata


def zigzag_delta(values: np.ndarray) -> bytes:
    delta = np.diff(values.astype(np.int64), prepend=0)
    return ((delta << 1) ^ (delta >> 63)).astype("<u2").tobytes()


def oct_encode(normals: np.ndarray) -> bytes:
    normals = normals / np.maximum(np.abs(normals).sum(axis=1, keepdims=True), 1e-12)
    xy = normals[:, :2].copy()
    below = normals[:, 2] < 0
    xy[below] = (1 - np.abs(xy[below, ::-1])) * np.where(xy[below] >= 0, 1, -1)
    return np.clip(np.rint((xy + 1) * 127.5), 0, 255).astype(np.uint8).tobytes()


def quantized_mesh(west: float, south: float, east: float, north: float, heights: np.ndarray) -> bytes:
    """按 quantized-mesh-1.0 编码，保持未压缩二进制。"""
    size = heights.shape[0]
    lon, lat = np.meshgrid(np.linspace(west, east, size), np.linspace(south, north, size))
    xyz_grid = np.stack(ECEF.transform(lon, lat, heights), axis=-1)
    xyz = xyz_grid.reshape(-1, 3)
    # 按顶点首次使用顺序排列，满足高水位索引编码要求。
    triangles = []
    for row in range(size - 1):
        for col in range(size - 1):
            a = row * size + col
            b, c, d = a + 1, a + size, a + size + 1
            triangles.extend(((a, b, c), (b, d, c)))
    remap = np.full(size * size, -1, dtype=np.int32)
    order, indices = [], []
    for triangle in triangles:
        for old in triangle:
            if remap[old] < 0:
                remap[old] = len(order)
                order.append(old)
            indices.append(int(remap[old]))
    order = np.array(order)
    vertex_count = len(order)
    q = np.rint(np.linspace(0, 32767, size)).astype(np.int64)
    uu, vv = np.meshgrid(q, q)
    minimum, maximum = float(heights.min()), float(heights.max())
    if maximum - minimum < 1e-5:
        maximum = minimum + 1e-5
    hh = np.clip(np.rint((heights - minimum) / (maximum - minimum) * 32767), 0, 32767).astype(np.int64)
    sphere_center = xyz.mean(axis=0)
    sphere_radius = float(np.linalg.norm(xyz - sphere_center, axis=1).max()) + 1.0
    scaled = xyz / ELLIPSOID_RADII
    direction = sphere_center / ELLIPSOID_RADII
    direction /= max(np.linalg.norm(direction), 1e-12)
    lengths = np.maximum(np.linalg.norm(scaled, axis=1), 1.0)
    unit = scaled / np.maximum(np.linalg.norm(scaled, axis=1, keepdims=True), 1e-12)
    cos_alpha = unit @ direction
    sin_alpha = np.linalg.norm(np.cross(unit, direction), axis=1)
    cos_beta = 1 / lengths
    sin_beta = np.sqrt(np.maximum(lengths * lengths - 1, 0)) / lengths
    denominator = cos_alpha * cos_beta - sin_alpha * sin_beta
    # 宽根瓦片使用保守地平线点，避免误剔除。
    magnitude = 1e8 if np.any(denominator <= 1e-9) else float((1 / denominator).max())
    horizon = direction * magnitude
    result = bytearray(struct.pack("<3d2f4d3dI", *sphere_center, minimum, maximum, *sphere_center, sphere_radius, *horizon, vertex_count))
    for values in (uu, vv, hh):
        result.extend(zigzag_delta(values.ravel()[order]))
    while len(result) % 2:
        result.append(0)
    highest, codes = 0, []
    for index in indices:
        code = highest - index
        if code < 0:
            raise ValueError("Invalid quantized-mesh high-water-mark vertex order")
        codes.append(code)
        if code == 0:
            highest += 1
    result.extend(struct.pack("<I", len(triangles)))
    result.extend(np.asarray(codes, dtype="<u2").tobytes())
    edges = (
        np.arange(0, size * size, size),
        np.arange(size - 1, -1, -1),
        np.arange(size * size - 1, size - 2, -size),
        np.arange(size * (size - 1), size * size),
    )
    for edge in edges:
        edge = remap[edge]
        result.extend(struct.pack("<I", len(edge)))
        result.extend(edge.astype("<u2").tobytes())
    d_north = np.gradient(xyz_grid, axis=0)
    d_east = np.gradient(xyz_grid, axis=1)
    normals = np.cross(d_east, d_north).reshape(-1, 3)
    normal_length = np.linalg.norm(normals, axis=1, keepdims=True)
    geodetic_normal = xyz / (ELLIPSOID_RADII * ELLIPSOID_RADII)
    geodetic_normal /= np.linalg.norm(geodetic_normal, axis=1, keepdims=True)
    normals = np.where(normal_length > 1e-7, normals / np.maximum(normal_length, 1e-12), geodetic_normal)
    flip = (normals * geodetic_normal).sum(axis=1) < 0
    normals[flip] *= -1
    encoded_normals = oct_encode(normals[order])
    result.extend(struct.pack("<BI", 1, len(encoded_normals)))
    result.extend(encoded_normals)
    return bytes(result)


def terrain_tile_range(bounds: list[float], level: int) -> tuple[int, int, int, int]:
    nx, ny = 2 ** (level + 1), 2 ** level
    west, south, east, north = bounds
    return (
        max(0, int(math.floor((west + 180) / 360 * nx))),
        max(0, int(math.floor((south + 90) / 180 * ny))),
        min(nx - 1, int(math.floor((east + 180) / 360 * nx))),
        min(ny - 1, int(math.floor((north + 90) / 180 * ny))),
    )


def prepare_terrain(source_dir: Path, output_dir: Path, metadata: dict) -> None:
    directory = output_dir / "terrain"
    directory.mkdir(parents=True, exist_ok=True)
    available, count, byte_count = [], 0, 0
    maximum_level, grid_size = 14, 33
    for level in range(maximum_level + 1):
        x0, y0, x1, y1 = terrain_tile_range(metadata["bounds"], level)
        if level == 0:
            x0, x1 = 0, 1  # Cesium 需要两个地理根瓦片。
        available.append([{"startX": x0, "startY": y0, "endX": x1, "endY": y1}])
        nx, ny = 2 ** (level + 1), 2 ** level
        for x in range(x0, x1 + 1):
            for y in range(y0, y1 + 1):
                west, east = -180 + x * 360 / nx, -180 + (x + 1) * 360 / nx
                south, north = -90 + y * 180 / ny, -90 + (y + 1) * 180 / ny
                lon, lat = np.meshgrid(np.linspace(west, east, grid_size), np.linspace(south, north, grid_size))
                inside_source = (lon >= 107) & (lon <= 108) & (lat >= 29) & (lat <= 30)
                heights = np.zeros_like(lon)
                if np.any(inside_source):
                    # 保持低层级源覆盖范围。
                    # 仅读取当前瓦片采样所需的栅格窗口。
                    sample_bounds = [float(lon[inside_source].min()), float(lat[inside_source].min()),
                        float(lon[inside_source].max()), float(lat[inside_source].max())]
                    dem = RasterSampler(source_dir / "copernicus-n29-e107.tif", sample_bounds)
                    geoid = RasterSampler(source_dir / "us_nga_egm08_25.tif", sample_bounds)
                    heights[inside_source] = dem.sample(lon[inside_source], lat[inside_source]) + geoid.sample(lon[inside_source], lat[inside_source])
                payload = quantized_mesh(west, south, east, north, heights)
                path = directory / str(level) / str(x) / f"{y}.terrain"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(payload)
                count += 1
                byte_count += len(payload)
    layer = {
        "tilejson": "2.1.0", "name": "Wulong offline GLO-30 terrain", "version": "1.0.0",
        "format": "quantized-mesh-1.0", "scheme": "tms", "projection": "EPSG:4326",
        "tiles": ["{z}/{x}/{y}.terrain"], "bounds": metadata["bounds"],
        "minzoom": 0, "maxzoom": maximum_level, "available": available,
        "extensions": ["octvertexnormals"], "attribution": DEM_CREDIT,
    }
    write_json(directory / "layer.json", layer)
    write_json(directory / "metadata.json", {**metadata, "format": layer["format"], "maxLevel": maximum_level,
        "tileGridSize": grid_size, "tileCount": count, "bytes": byte_count, "compression": "none",
        "sourceCoverage": [107, 29, 108, 30], "coverage": "12km scene buffer with all parent tiles and both roots"})
    (directory / "SOURCE.md").write_text(
        "# Wulong offline terrain\n\n"
        "The 12km example buffer uses public Copernicus GLO-30 DSM data (approximately 30m source resolution), not engineering road elevations.\n\n"
        f"- DEM: {DEM_URL}\n- Public catalogue: https://registry.opendata.aws/copernicus-dem/\n"
        f"- EGM2008 geoid grid: {GEOID_URL}\n"
        "- Conversion: WGS84 ellipsoidal height h = EGM2008 orthometric height H + geoid undulation N.\n"
        "- Format: quantized-mesh-1.0, geographic TMS, oct-encoded surface normals. Terrain bytes are uncompressed for static HTTP hosting.\n"
        "- Source files, geoid grid and model-authoring NPZ stay in the preparation cache and are not published.\n"
        f"- Attribution: {DEM_CREDIT}.\n"
        "- Licence: https://dataspace.copernicus.eu/explore-data/data-collections/copernicus-contributing-missions/collections-description/COP-DEM\n"
        "- Format specification: https://github.com/CesiumGS/quantized-mesh\n"
    )
    print(f"TERRAIN_READY {count} tiles, {byte_count / 1048576:.2f} MiB", flush=True)


def select_image(source_dir: Path, bounds: list[float], scene_id: str | None = None) -> dict:
    selected_path = source_dir / "sentinel-selected.json"
    if selected_path.exists():
        cached = json.loads(selected_path.read_text())
        if scene_id is None or cached["id"] == scene_id:
            return cached
    search_path = source_dir / "sentinel-search.json"
    if not search_path.exists():
        bbox = ",".join(str(number) for number in bounds)
        query = ("https://earth-search.aws.element84.com/v1/search?collections=sentinel-2-c1-l2a&bbox="
                 f"{bbox}&datetime=2025-05-01T00:00:00Z/2025-10-31T23:59:59Z&limit=100")
        download(query, search_path)
    search = json.loads(search_path.read_text())
    candidates = []
    for feature in search.get("features", []):
        bbox = feature.get("bbox", [])
        if len(bbox) >= 4 and bbox[0] <= bounds[0] and bbox[1] <= bounds[1] and bbox[2] >= bounds[2] and bbox[3] >= bounds[3] and "visual" in feature["assets"]:
            candidates.append(feature)
    if not candidates:
        raise RuntimeError("No public Sentinel-2 RGB COG covers the complete scene buffer")
    if scene_id:
        matching = [feature for feature in candidates if feature["id"] == scene_id]
        if not matching:
            raise RuntimeError(f"Requested Sentinel scene does not cover the scene buffer: {scene_id}")
        chosen = matching[0]
    else:
        chosen = min(candidates, key=lambda feature: feature["properties"].get("eo:cloud_cover", 100))
    write_json(selected_path, chosen)
    return chosen


def prepare_image_crop(source_dir: Path, bounds: list[float], scene_id: str | None = None) -> tuple[Path, dict]:
    selected = select_image(source_dir, bounds, scene_id)
    path = source_dir / f"{selected['id']}-rgb-crop.tif"
    if path.exists():
        shutil.copyfile(path, source_dir / "sentinel-rgb-crop.tif")
        return path, selected
    url = selected["assets"]["visual"]["href"]
    print(f"Reading Sentinel RGB COG window: {selected['id']}", flush=True)
    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", GDAL_HTTP_TIMEOUT="45", GDAL_HTTP_MAX_RETRY="3"):
        with rasterio.open(url) as source:
            projected_bounds = transform_bounds("EPSG:4326", source.crs, *bounds, densify_pts=21)
            wanted = from_bounds(*projected_bounds, transform=source.transform)
            col = max(0, math.floor(wanted.col_off) - 4)
            row = max(0, math.floor(wanted.row_off) - 4)
            right = min(source.width, math.ceil(wanted.col_off + wanted.width) + 4)
            bottom = min(source.height, math.ceil(wanted.row_off + wanted.height) + 4)
            window = Window(col, row, right - col, bottom - row)
            data = source.read((1, 2, 3), window=window)
            profile = source.profile.copy()
            profile.update(driver="GTiff", height=data.shape[1], width=data.shape[2], count=3,
                           transform=source.window_transform(window), dtype="uint8", nodata=0,
                           tiled=True, blockxsize=256, blockysize=256, compress="deflate", predictor=2)
            with rasterio.open(path, "w", **profile) as destination:
                destination.write(data)
    shutil.copyfile(path, source_dir / "sentinel-rgb-crop.tif")
    return path, selected


def xyz_tile_range(bounds: list[float], level: int) -> tuple[int, int, int, int]:
    count = 2 ** level
    west, south, east, north = bounds
    def tile_y(latitude: float) -> int:
        return int(math.floor((1 - math.asinh(math.tan(math.radians(latitude))) / math.pi) / 2 * count))
    return (int(math.floor((west + 180) / 360 * count)), tile_y(north),
            int(math.floor((east + 180) / 360 * count)), tile_y(south))


def inspect_local_clouds(source_dir: Path, selected: dict, metadata: dict) -> dict:
    """根据实际区域的 SCL 分类检查云和云影。"""
    path = source_dir / f"{selected['id']}-scl-crop.tif"
    if not path.exists():
        with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", GDAL_HTTP_TIMEOUT="45", GDAL_HTTP_MAX_RETRY="3"):
            with rasterio.open(selected["assets"]["scl"]["href"]) as source:
                wanted = from_bounds(*transform_bounds("EPSG:4326", source.crs, *metadata["bounds"], densify_pts=21), transform=source.transform)
                window = Window(math.floor(wanted.col_off), math.floor(wanted.row_off), math.ceil(wanted.width), math.ceil(wanted.height))
                values = source.read(1, window=window)
                profile = source.profile.copy()
                profile.update(driver="GTiff", count=1, width=values.shape[1], height=values.shape[0],
                               transform=source.window_transform(window), compress="deflate",
                               tiled=True, blockxsize=256, blockysize=256)
                with rasterio.open(path, "w", **profile) as destination:
                    destination.write(values, 1)
    with rasterio.open(path) as source:
        buffer = source.read(1)
        core_bounds = metadata.get("coreBounds", geographic_bounds(CORE_HALF_SIZE))
        wanted = from_bounds(*transform_bounds("EPSG:4326", source.crs, *core_bounds, densify_pts=21), transform=source.transform)
        core = source.read(1, window=Window(math.floor(wanted.col_off), math.floor(wanted.row_off), math.ceil(wanted.width), math.ceil(wanted.height)))
    return {
        "coreClassifiedCloudShadowFraction": float(np.isin(core, [3, 8, 9, 10, 11]).mean()),
        "bufferClassifiedCloudShadowFraction": float(np.isin(buffer, [3, 8, 9, 10, 11]).mean()),
        "classificationSource": selected["assets"]["scl"]["href"],
        "excludedClasses": [3, 8, 9, 10, 11],
    }


def prepare_imagery(source_dir: Path, output_dir: Path, metadata: dict, scene_id: str | None = None) -> None:
    directory = output_dir / "imagery"
    directory.mkdir(parents=True, exist_ok=True)
    path, selected = prepare_image_crop(source_dir, metadata["bounds"], scene_id)
    cloud_metadata = inspect_local_clouds(source_dir, selected, metadata)
    with rasterio.open(path) as source:
        rgb = source.read((1, 2, 3))
        alpha = np.where(np.any(rgb > 0, axis=0), 255, 0).astype(np.uint8)
        source_rgba = np.concatenate((rgb, alpha[None]), axis=0)
        imagery_bounds = transform_bounds("EPSG:4326", source.crs, *metadata["bounds"], densify_pts=21)
        valid_fraction = float(np.count_nonzero(alpha) / alpha.size)
        if valid_fraction < 0.95:
            raise RuntimeError(f"Sentinel COG window has insufficient valid coverage: {valid_fraction:.1%}")
        # 所有模型块共享北向上的 10 米地表贴图。
        projection = f"+proj=aeqd +lat_0={ORIGIN[1]} +lon_0={ORIGIN[0]} +datum=WGS84 +units=m +no_defs"
        texture = np.zeros((4, 1200, 1200), dtype=np.uint8)
        texture_transform = rasterio.transform.from_bounds(-6000, -6000, 6000, 6000, 1200, 1200)
        for band in range(4):
            reproject(source_rgba[band], texture[band], src_transform=source.transform, src_crs=source.crs,
                      dst_transform=texture_transform, dst_crs=projection, src_nodata=0, dst_nodata=0,
                      resampling=Resampling.nearest if band == 3 else Resampling.bilinear)
        Image.fromarray(np.moveaxis(texture, 0, -1)).save(source_dir / "satellite.png", optimize=True)
        print(f"TEXTURE_READY {source_dir / 'satellite.png'} 1200x1200 north-up ±6000m", flush=True)
        count, byte_count, ranges = 0, 0, []
        full_extent = math.pi * EARTH_RADIUS
        for level in range(8, 15):
            x0, y0, x1, y1 = xyz_tile_range(metadata["bounds"], level)
            ranges.append({"level": level, "startX": x0, "startY": y0, "endX": x1, "endY": y1})
            tile_width = full_extent * 2 / 2 ** level
            for x in range(x0, x1 + 1):
                for y in range(y0, y1 + 1):
                    west, east = -full_extent + x * tile_width, -full_extent + (x + 1) * tile_width
                    north, south = full_extent - y * tile_width, full_extent - (y + 1) * tile_width
                    transform = rasterio.transform.from_bounds(west, south, east, north, 256, 256)
                    tile = np.zeros((4, 256, 256), dtype=np.uint8)
                    for band in range(4):
                        reproject(source_rgba[band], tile[band], src_transform=source.transform, src_crs=source.crs,
                                  dst_transform=transform, dst_crs="EPSG:3857", src_nodata=0, dst_nodata=0,
                                  resampling=Resampling.nearest if band == 3 else Resampling.bilinear)
                    tile_path = directory / str(level) / str(x) / f"{y}.png"
                    tile_path.parent.mkdir(parents=True, exist_ok=True)
                    Image.fromarray(np.moveaxis(tile, 0, -1)).save(tile_path, optimize=True)
                    count += 1
                    byte_count += tile_path.stat().st_size
    image_metadata = {
        "name": "Wulong offline Sentinel-2 true colour", "scheme": "xyz", "projection": "EPSG:3857",
        "url": "{z}/{x}/{y}.png", "tileSize": 256, "minimumLevel": 8, "maximumLevel": 14,
        "minLevel": 8, "maxLevel": 14, "bounds": metadata["bounds"], "origin": ORIGIN.tolist(),
        "sourceResolution": 10, "date": selected["properties"]["datetime"],
        "sceneCloudCover": selected["properties"].get("eo:cloud_cover"), "sceneId": selected["id"],
        "source": selected["assets"]["visual"]["href"], "sourceCrs": str(source.crs),
        "sourceCropBounds": list(imagery_bounds), "validPixelFraction": valid_fraction,
        "tileCount": count, "bytes": byte_count, "available": ranges, "credit": IMAGE_CREDIT,
        "localCloudCheck": "Official SCL cloud/shadow fractions measured over the actual core and buffer; sceneCloudCover describes the whole Sentinel scene.",
        "authoringTexture": "Preparation cache satellite.png; 1200x1200, north-up, scene-plane bounds ±6000m",
        **cloud_metadata,
    }
    write_json(directory / "manifest.json", image_metadata)
    (directory / "SOURCE.md").write_text(
        "# Wulong offline imagery\n\n"
        f"- Scene: {selected['id']}, {selected['properties']['datetime']}.\n"
        f"- RGB COG: {selected['assets']['visual']['href']}\n"
        "- Public catalogue: https://registry.opendata.aws/sentinel-2-c1-l2a/\n"
        "- Search collection: https://earth-search.aws.element84.com/v1/collections/sentinel-2-c1-l2a\n"
        "- Processing: crop the actual 12km scene buffer, GDAL reprojection through rasterio to standard EPSG:3857 XYZ 256px RGBA PNG tiles, zoom 8-14.\n"
        "- Source RGB resolution: 10m. The source COG and model texture are preparation data, not runtime service dependencies.\n"
        f"- Attribution: {IMAGE_CREDIT}.\n"
        "- Licence: https://sentinels.copernicus.eu/documents/247904/690755/Sentinel_Data_Legal_Notice\n"
        "- This is dated satellite imagery for a local visualization example, not a live basemap or engineering survey.\n"
    )
    print(f"IMAGERY_READY {count} tiles, {byte_count / 1048576:.2f} MiB", flush=True)


def write_source_summary(output_dir: Path) -> None:
    image_path = output_dir / "imagery/manifest.json"
    image = json.loads(image_path.read_text()) if image_path.exists() else None
    lines = [
        "# 武隆道路示例资源来源", "",
        "示例中心为 WGS84 经度 107.72、纬度 29.44；三维道路核心为 6×6km，离线地形与影像缓冲范围约 12×12km。",
        "道路、桥梁和贯通隧道为基于真实地形制作的演示设计；它们不表示现实道路的工程测量成果。", "",
        "## 地形", "",
        "- 公开 Copernicus GLO-30 DSM，源分辨率约30m，包含植被和现有地物表面。",
        f"- 源 GeoTIFF：{DEM_URL}",
        "- 开放数据目录：https://registry.opendata.aws/copernicus-dem/",
        "- 高程从 EGM2008 正高通过 h=H+N 转成 WGS84 椭球高，N来自PROJ提供的NGA EGM2008格网。",
        f"- 大地水准面格网：{GEOID_URL}",
        "- 发布格式：quantized-mesh-1.0，EPSG:4326/TMS，0～14级，含根瓦片、父级、availability和八面体编码表面法线；.terrain为未压缩二进制。",
        f"- 标注：{DEM_CREDIT}。",
        "- 许可：https://dataspace.copernicus.eu/explore-data/data-collections/copernicus-contributing-missions/collections-description/COP-DEM", "",
        "## 影像", "",
    ]
    if image:
        lines.extend([
            f"- 公开Sentinel-2 Collection 1 L2A，场景 `{image['sceneId']}`，日期 {image['date'][:10]}，10m RGB COG。",
            f"- 源影像：{image['source']}",
            "- 数据目录：https://registry.opendata.aws/sentinel-2-c1-l2a/",
            "- 检索目录：https://earth-search.aws.element84.com/v1/collections/sentinel-2-c1-l2a",
            "- 根据实际区域的官方SCL分类检查云和云影，避免只依赖整景云量；详细比例保存在imagery/manifest.json。",
            "- 发布格式：EPSG:3857/XYZ，8～14级，256×256 RGBA PNG；由原始公开COG按窗口裁剪并通过GDAL/rasterio重投影生成。",
            f"- 标注：{IMAGE_CREDIT}。",
            "- 许可：https://sentinels.copernicus.eu/documents/247904/690755/Sentinel_Data_Legal_Notice", "",
        ])
    lines.extend([
        "## 重建与运行", "",
        "- 重建脚本：tools/road-assets/prepare-terrain.py；制作时可联网取得公开源数据。",
        "- 源GeoTIFF、格网、NPZ和北朝上的模型贴图保存在源缓存目录，不随网页发布。",
        "- 网页仅请求发布目录内的瓦片、模型和纹理；不调用ion、World Terrain或在线影像服务。",
        "- 通过HTTP静态服务器运行离线包，完整资源及出处分别记录在terrain/metadata.json和imagery/manifest.json。", "",
    ])
    (output_dir / "SOURCE.md").write_text("\n".join(lines))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-dir", type=Path, default=Path("/private/tmp/cesium-road-source"))
    parser.add_argument("--output-dir", type=Path, default=Path(__file__).resolve().parents[2] / "public/road/wulong")
    parser.add_argument("--grid-only", action="store_true")
    parser.add_argument("--terrain-only", action="store_true")
    parser.add_argument("--imagery-only", action="store_true")
    parser.add_argument("--scene-id", default=DEFAULT_SCENE_ID, help="Pin a specific covering Sentinel-2 scene after inspecting the crop for local clouds")
    args = parser.parse_args()
    args.source_dir.mkdir(parents=True, exist_ok=True)
    if not args.imagery_only:
        metadata = prepare_grid(args.source_dir)
    else:
        grid_metadata = args.source_dir / "terrain-grid.json"
        metadata = json.loads(grid_metadata.read_text()) if grid_metadata.exists() else {"bounds": geographic_bounds(OUTER_HALF_SIZE)}
    if args.grid_only:
        return
    if not args.imagery_only:
        prepare_terrain(args.source_dir, args.output_dir, metadata)
    if not args.terrain_only:
        prepare_imagery(args.source_dir, args.output_dir, metadata, args.scene_id)
    write_source_summary(args.output_dir)


if __name__ == "__main__":
    main()
