#!/usr/bin/env python3
"""核对发布车道与真实 WGS84 道路中心线的坐标。"""
import argparse
import json
from pathlib import Path

import numpy as np
from pyproj import Transformer
from shapely.geometry import LineString, Point
from shapely.ops import transform, unary_union


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("public/road/wulong"))
    args = parser.parse_args()
    manifest = json.loads((args.root / "manifest.json").read_text())
    source = json.loads((args.root / "roads.geojson").read_text())
    assert source["source"]["coordinateSystem"] == "EPSG:4326"
    features = {f["id"]: f for f in source["features"]}
    origin = manifest["origin"]
    lon, lat = np.radians(origin[:2])
    frame = np.array([
        [-np.sin(lon), np.cos(lon), 0],
        [-np.sin(lat)*np.cos(lon), -np.sin(lat)*np.sin(lon), np.cos(lat)],
        [np.cos(lat)*np.cos(lon), np.cos(lat)*np.sin(lon), np.sin(lat)],
    ])
    forward = Transformer.from_crs(4979, 4978, always_xy=True)
    inverse = Transformer.from_crs(4978, 4979, always_xy=True)
    centre = np.array(forward.transform(*origin))
    expected = np.eye(4)
    expected[:3, :3], expected[:3, 3] = frame.T, centre
    for key in ("models", "surfaceModels"):
        tileset = json.loads((args.root / manifest[key]["url"]).read_text())
        actual = np.array(tileset["root"]["transform"]).reshape(4, 4).T
        assert np.allclose(actual, expected, rtol=0, atol=1e-7), key
    metric = Transformer.from_crs(
        4326, f"+proj=aeqd +lat_0={origin[1]} +lon_0={origin[0]} +datum=WGS84 +units=m", always_xy=True,
    )
    report = []
    for uri in manifest["routes"]:
        route = json.loads((args.root / uri).read_text())
        line = unary_union([
            transform(metric.transform, LineString(features[i]["geometry"]["coordinates"]))
            for i in route["sourceFeatureIds"]
        ])
        local = np.array([[p[k] for k in ("x", "y", "z")] for p in route["points"]])
        geographic = inverse.transform(*(local @ frame + centre).T)
        x, y = metric.transform(*geographic[:2])
        errors = np.array([line.distance(Point(a, b)) for a, b in zip(x, y)])
        # 相机沿车道刻意偏移 1.5 米。
        assert errors.max() < 3.0, (route["id"], errors.max())
        report.append({"route": route["id"], "sourceFeatureIds": route["sourceFeatureIds"],
                       "laneOffsetMeters": 1.5, "maxDistanceToSourceMeters": round(float(errors.max()), 3)})
    print(json.dumps({"status": "passed", "modelFrames": "WGS84 ENU", "routes": report}, ensure_ascii=False))


if __name__ == "__main__":
    main()
