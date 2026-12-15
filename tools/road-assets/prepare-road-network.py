#!/usr/bin/env python3
"""从 OpenFreeMap 提取真实 OSM 路网，保留 WGS84 坐标和瓦片量化信息。"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import math
from pathlib import Path
import subprocess

import mapbox_vector_tile
from shapely.geometry import LineString, box, mapping
from shapely.ops import linemerge, unary_union


def read_url(url, path):
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["curl", "--fail", "--location", "--silent", "--show-error", "--max-time", "35", url, "--output", str(path)], check=True)
    return path.read_bytes()


def tile_xy(lon, lat, zoom):
    n = 2 ** zoom
    return int((lon + 180) / 360 * n), int((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n)


def geographic(x, y, zoom, extent, point):
    gx, gy = (x + point[0] / extent) / 2 ** zoom, (y + point[1] / extent) / 2 ** zoom
    return [gx * 360 - 180, math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * gy))))]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=Path("/private/tmp/road-network-source"))
    parser.add_argument("--output", type=Path, default=Path("public/road/wulong/roads.geojson"))
    parser.add_argument("--bounds", type=float, nargs=4, default=[107.6581, 29.3858, 107.7819, 29.4942])
    args = parser.parse_args()
    source = json.loads(read_url("https://tiles.openfreemap.org/planet", args.cache / "source.json"))
    template, zoom = source["tiles"][0], min(14, source["maxzoom"])
    west, south, east, north = args.bounds
    xmin, ymin = tile_xy(west, north, zoom)
    xmax, ymax = tile_xy(east, south, zoom)
    extent = box(west, south, east, north)
    groups = {}
    def load(tile):
        x, y = tile
        url = template.format(z=zoom, x=x, y=y)
        content = read_url(url, args.cache / str(zoom) / str(x) / f"{y}.pbf")
        return x, y, mapbox_vector_tile.decode(content, default_options={"y_coord_down": True})
    tasks = [(x,y) for x in range(xmin,xmax+1) for y in range(ymin,ymax+1)]
    with ThreadPoolExecutor(max_workers=4) as pool:
        for x, y, tile in pool.map(load, tasks):
            layer = tile.get("transportation", {})
            for feature in layer.get("features", []):
                properties = feature["properties"]
                if properties.get("class") not in {"motorway", "trunk", "primary", "secondary", "tertiary", "minor", "service"}:
                    continue
                geometry = feature["geometry"]
                paths = [geometry["coordinates"]] if geometry["type"] == "LineString" else geometry["coordinates"] if geometry["type"] == "MultiLineString" else []
                key = json.dumps(properties, sort_keys=True)
                for path in paths:
                    line = LineString([geographic(x, y, zoom, layer["extent"], point) for point in path]).intersection(extent)
                    if not line.is_empty:
                        groups.setdefault(key, []).append(line)
    features = []
    for key, lines in sorted(groups.items()):
        merged = unary_union(lines)
        if merged.geom_type == "MultiLineString":
            merged = linemerge(merged)
        parts = [merged] if merged.geom_type == "LineString" else list(merged.geoms)
        for line in parts:
            if line.geom_type == "LineString" and len(line.coords) >= 2:
                features.append({"type": "Feature", "id": len(features), "properties": json.loads(key), "geometry": mapping(line)})
    result = {"type": "FeatureCollection", "source": {"provider":"OpenFreeMap / OpenMapTiles / OpenStreetMap contributors",
        "tileTemplate": template, "zoom": zoom, "bounds": args.bounds,
        "coordinateSystem": "EPSG:4326", "license": "ODbL 1.0", "copyright": "https://www.openstreetmap.org/copyright",
        "precision": "Vector tile centerlines, approximately 0.5m quantization at this latitude; source/simplification accuracy varies",
        "heights": "No measured road elevation is provided"}, "features": features}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    print(json.dumps({"features":len(features),"tiles":len(tasks),"classes":sorted({f["properties"]["class"] for f in features}),"output":str(args.output)}), flush=True)


if __name__ == "__main__":
    main()
