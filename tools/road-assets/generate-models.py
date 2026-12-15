#!/usr/bin/env python3
"""使用 Blender 生成武隆道路、山体、隧道和分级瓦片；真实路线高程由 DEM 估算。"""
import argparse
import bisect
import json
import math
import os
from pathlib import Path
import shutil
import struct
import sys
import tempfile
import time

import bpy
import bmesh
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

sys.path.insert(0, str(Path(__file__).resolve().parent))
from model_materials import (bake_tunnel_materials, prune_unused_textures, rewrite_image_uris,
                             write_asphalt_ambient, write_surface_textures)
from road_geometry import (resample_path, smooth_vertical_profile, along_distance, metric_mask,
                           smooth_guardrail, roadside_line)
from road_signs import sign_mesh, warning_signs


ROOT = Path(__file__).resolve().parents[2]
ORIGIN = [107.72, 29.44, 0.0]
MATERIALS = {}
SOURCE = None
OUTPUT = None
DEM_X = DEM_Y = DEM_Z = None
DEMO_ROUTES = {}
CONTEXT_ROADS = {}
HIGHWAY_AXIS = None
PORTAL_INTERVAL = None
TEXTURE = None
SHARED_TEXTURES = []
EXPORTED_TEXTURES = set()
DETAIL_SOURCE = None
VEGETATION = {}
VEGETATION_POINTS = []
VEGETATION_RADII = {}
VEGETATION_SAFETY = {}
# 每个植被变体的三级网格：0 近景原样，1 中景，2 远景；元素为按材质拆分的部件。
VEGETATION_LODS = {}
VEGETATION_EXTENTS = {}
# 各级部件的目标三角形数（中景、远景）；0 表示该距离不再绘制。
FOLIAGE_LOD_TARGETS = {("tree", "twigs"): (900, 140), ("tree", "dead"): (150, 0),
                       ("tree", "branches"): (400, 40), ("shrub", "leaves"): (350, 60),
                       ("grass", "leaves"): (150, 0)}
# 植被四叉树每一级使用的网格级别和抽稀步长；None 表示该级不放这类植被。
VEGETATION_LEVELS = ({"tree": (2, 4)}, {"tree": (2, 2)}, {"tree": (2, 1), "shrub": (2, 3)},
                     {"tree": (2, 1), "shrub": (2, 1)},
                     {"tree": (1, 1), "shrub": (1, 1), "grass": (1, 2)},
                     {"tree": (0, 1), "shrub": (0, 1), "grass": (0, 1)})
# 几何误差按“屏幕误差 8 像素、1080 像素高、60° 水平视角”折算切换距离：距离 ≈ 误差 × 208。
# 植被依次在约 4500 / 2000 / 900 / 350 / 90 米处换成下一级。
VEGETATION_ERRORS = (21.7, 9.6, 4.3, 1.7, 0.43, 0)
# 道路与设施在约 3000 / 1500 / 600 米处换级；各级山体网格相同，误差只反映设施细节。
MODEL_ERRORS = (14.4, 7.2, 2.9, 0)
# 地表几何很轻，换级距离由在线影像的像素密度决定：约 6500 / 3000 米。
SURFACE_ERRORS = (31, 14.4, 5, 0)
# 贴图边长上限：按 1080p 车内视角下最近处的纹素密度确定，更大的贴图在屏幕上分辨不出来。
TEXTURE_LIMITS = (("steel-", 512), ("_nor_gl_", 512), ("_arm_", 512), ("", 1024))


def arguments():
    args = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path("/private/tmp/cesium-road-source/terrain.npz"))
    parser.add_argument("--output", type=Path, default=ROOT / "public/road/wulong")
    parser.add_argument("--texture", type=Path)
    parser.add_argument("--max-level", type=int, default=3)
    parser.add_argument("--vegetation-max-level", type=int, default=5)
    parser.add_argument("--skip-booleans", action="store_true", help="Diagnostic only; never use for final assets")
    parser.add_argument("--preview", action="store_true")
    parser.add_argument("--actual-routes", type=Path)
    parser.add_argument("--vegetation-source", type=Path)
    parser.add_argument("--detail-source", type=Path, help="CC0 photo PBR maps prepared by prepare-detail-assets.py")
    return parser.parse_args(args)


def height(x, y):
    ix = np.clip(np.searchsorted(DEM_X, x) - 1, 0, len(DEM_X) - 2)
    iy = np.clip(np.searchsorted(DEM_Y, y) - 1, 0, len(DEM_Y) - 2)
    tx = np.clip((x - DEM_X[ix]) / (DEM_X[ix + 1] - DEM_X[ix]), 0.0, 1.0)
    ty = np.clip((y - DEM_Y[iy]) / (DEM_Y[iy + 1] - DEM_Y[iy]), 0.0, 1.0)
    return ((1 - tx) * (1 - ty) * DEM_Z[iy, ix] + tx * (1 - ty) * DEM_Z[iy, ix + 1]
            + (1 - tx) * ty * DEM_Z[iy + 1, ix] + tx * ty * DEM_Z[iy + 1, ix + 1])


def triangulated_terrain_height(x, y):
    """与 terrain_mesh 的两三角形插值一致，避免植被按双线性 DEM 高度浮空。"""
    ix = int(np.clip(np.searchsorted(DEM_X, x) - 1, 0, len(DEM_X) - 2))
    iy = int(np.clip(np.searchsorted(DEM_Y, y) - 1, 0, len(DEM_Y) - 2))
    tx = float(np.clip((x - DEM_X[ix]) / (DEM_X[ix + 1] - DEM_X[ix]), 0.0, 1.0))
    ty = float(np.clip((y - DEM_Y[iy]) / (DEM_Y[iy + 1] - DEM_Y[iy]), 0.0, 1.0))
    z00, z10 = DEM_Z[iy, ix], DEM_Z[iy, ix + 1]
    z01, z11 = DEM_Z[iy + 1, ix], DEM_Z[iy + 1, ix + 1]
    if ty <= tx:
        return float(z00 + (z10 - z00) * tx + (z11 - z10) * ty)
    return float(z00 + (z11 - z01) * tx + (z01 - z00) * ty)


def resample(points, spacing=20):
    points = np.asarray(points, dtype=float)
    ds = np.linalg.norm(np.diff(points[:, :2], axis=0), axis=1)
    cumulative = np.r_[0, np.cumsum(ds)]
    target = np.linspace(0, cumulative[-1], max(2, math.ceil(cumulative[-1] / spacing) + 1))
    return np.stack([np.interp(target, cumulative, points[:, i]) for i in range(points.shape[1])], axis=1)


def smooth(values, window=7):
    return np.convolve(np.pad(values, window // 2, mode="edge"), np.ones(window) / window, mode="valid")


def normals(points):
    tangents = np.gradient(points[:, :2], axis=0)
    tangents /= np.maximum(np.linalg.norm(tangents, axis=1)[:, None], 1e-8)
    return np.column_stack((-tangents[:, 1], tangents[:, 0]))


def limit_grade(points, z, grade=0.105):
    # 双向约束保持高程连续，避免地形突变产生断坡。
    distances = np.linalg.norm(np.diff(points[:, :2], axis=0), axis=1)
    z = z.copy()
    for _ in range(4):
        for i in range(1, len(z)):
            z[i] = np.clip(z[i], z[i - 1] - grade * distances[i - 1], z[i - 1] + grade * distances[i - 1])
        for i in range(len(z) - 2, -1, -1):
            z[i] = np.clip(z[i], z[i + 1] - grade * distances[i], z[i + 1] + grade * distances[i])
    return z


def make_highway():
    global HIGHWAY_AXIS, PORTAL_INTERVAL
    # 选择谷口较平缓的真实 DEM 山脊。
    candidates = []
    for angle in np.linspace(-math.pi / 2, math.pi / 2, 13):
        direction = np.array([math.cos(angle), math.sin(angle)])
        left = np.array([-direction[1], direction[0]])
        for offset in (-1000, -500, 0, 500, 1000):
            t = np.linspace(-2450, 2450, 246)
            xy = t[:, None] * direction + offset * left
            if np.max(np.abs(xy)) > 2720:
                continue
            ground = height(xy[:, 0], xy[:, 1])
            baseline = np.linspace(ground[0] + 5, ground[-1] + 5, len(t))
            hidden = ground > baseline + 20
            # 检查连续岩层覆盖，避免隧道贯穿整个区域。
            runs = []
            start = None
            for i, is_hidden in enumerate(hidden):
                if is_hidden and start is None:
                    start = i
                if start is not None and (not is_hidden or i == len(hidden) - 1):
                    end = i if is_hidden else i - 1
                    if 24 <= end - start <= 155:
                        runs.append((start, end))
                    start = None
            for a, b in runs:
                score = (t[b] - t[a]) * min(250, float(np.max(ground[a:b] - baseline[a:b])))
                score -= 1500 * abs(float(ground[-1] - ground[0]))
                candidates.append((score, xy, ground, a, b))
    if not candidates:
        raise RuntimeError("DEM has no suitable covered ridge for the tunnel demonstration")
    _, xy, ground, a, b = max(candidates, key=lambda item: item[0])
    a, b = max(1, a - 2), min(len(xy) - 2, b + 2)
    old_distances = along_distance(xy)
    portal_distances = old_distances[[a, b]]
    xy = resample_path(xy, spacing=5.0)
    distances = along_distance(xy)
    a, b = [int(np.argmin(np.abs(distances - value))) for value in portal_distances]
    ground = height(xy[:, 0], xy[:, 1])
    # 洞口贴合地表，隧道按两端洞口的高程生成纵坡。
    z = smooth(ground, 29) + 2.0
    z[a:b + 1] = np.linspace(ground[a] - 3.0, ground[b] - 3.0, b - a + 1)
    z = smooth_vertical_profile(xy, z, max_grade=0.065, vertical_radius=1800,
                                fixed_interval=(a, b))
    axis = np.column_stack((xy, z))
    HIGHWAY_AXIS = axis
    PORTAL_INTERVAL = (a, b)
    kinds = ["surface"] * len(axis)
    for i in range(a, b + 1):
        kinds[i] = "tunnel"
    for i in range(len(axis)):
        if kinds[i] != "tunnel" and z[i] - ground[i] > 8:
            kinds[i] = "bridge"
    right_bore = axis.copy()
    right_bore[:, :2] -= normals(axis) * 7.2
    driving = right_bore.copy()
    driving[:, :2] -= normals(axis) * 1.75
    driving[:, 2] += 0.18 - 0.02 * 1.75
    return {"axis": axis, "points": driving, "kind": kinds, "width": 9.8,
            "id": "highway", "name": "山岭高速 · 双洞穿山示范线", "speedKph": 60,
            "portalIndices": [a, b], "ground": ground}


def make_mountain():
    # 按真实地形评估路线，避免选择最陡的坡面。
    # 否则限坡后会产生过高岩壁，应优先选择切填方较小的线路。
    choices = []
    radius, half_run = 85.0, 480.0
    for cx in (-1800, -1200, -600, 600, 1200, 1800):
        for cy in (-1800, -1200, -600, 600, 1200, 1800):
            gx = float(height(cx + 150, cy) - height(cx - 150, cy))
            gy = float(height(cx, cy + 150) - height(cx, cy - 150))
            angle = math.atan2(gy, gx)
            for correction in (-0.35, 0.0, 0.35):
                uphill = np.array([math.cos(angle + correction), math.sin(angle + correction)])
                across = np.array([uphill[1], -uphill[0]])
                center = np.array([cx, cy])
                path = []
                for row in range(5):
                    v = -4 * radius + row * 2 * radius
                    start, end = (-half_run, half_run) if row % 2 == 0 else (half_run, -half_run)
                    path.extend(center + across * u + uphill * v for u in np.linspace(start, end, 193))
                    if row < 4:
                        sign = 1 if row % 2 == 0 else -1
                        path.extend(center + across * (sign * (half_run + radius * math.cos(a)))
                                    + uphill * (v + radius + radius * math.sin(a))
                                    for a in np.linspace(-math.pi / 2, math.pi / 2, 55)[1:])
                coarse = np.asarray(path)
                if np.max(np.abs(coarse)) > 2800:
                    continue
                ground = height(coarse[:, 0], coarse[:, 1])
                estimate = limit_grade(coarse, smooth(ground, 25), grade=0.095)
                earthworks = np.abs(estimate - ground)
                relief = float(np.ptp(estimate))
                score = float(np.percentile(earthworks, 95) + 0.3 * np.max(earthworks)
                              + 0.05 * max(0, 75 - relief))
                choices.append((score, coarse))
    if not choices:
        raise RuntimeError("No suitable hillside in core DEM")
    _, path = min(choices, key=lambda item: item[0])
    xy = resample_path(path, spacing=5.0)
    ground = height(xy[:, 0], xy[:, 1])
    z = smooth_vertical_profile(xy, smooth(ground, 25), max_grade=0.10,
                                vertical_radius=700) + 0.4
    axis = np.column_stack((xy, z))
    driving = axis.copy()
    driving[:, :2] -= normals(axis) * 1.6
    driving[:, 2] += 0.18 - 0.02 * 1.6
    return {"axis": axis, "points": driving, "kind": ["surface"] * len(xy), "width": 7.6,
            "id": "mountain", "name": "盘山公路 · 连续发卡弯示范线", "speedKph": 30,
            "ground": ground}


def material(name, color, roughness=0.85, metallic=0.0):
    result = bpy.data.materials.new(name)
    result.diffuse_color = (*color, 1)
    result.use_nodes = True
    principled = next(node for node in result.node_tree.nodes if node.type == "BSDF_PRINCIPLED")
    principled.inputs["Base Color"].default_value = (*color, 1)
    principled.inputs["Roughness"].default_value = roughness
    principled.inputs["Metallic"].default_value = metallic
    MATERIALS[name] = result
    return result


def setup_materials(texture):
    material("terrain", (0.17, 0.25, 0.12))
    material("rock", (0.43, 0.43, 0.35))
    material("asphalt", (0.09, 0.095, 0.095), 0.76)
    material("tunnel-asphalt", (0.09, 0.098, 0.096), 0.96)
    material("shoulder", (0.23, 0.24, 0.21))
    material("concrete", (0.42, 0.44, 0.40))
    material("tunnel", (0.31, 0.33, 0.32))
    material("white", (0.84, 0.82, 0.69), 0.72)
    material("yellow", (0.86, 0.63, 0.10), 0.75)
    material("steel", (0.56, 0.60, 0.62), 0.42, metallic=0.85)
    material("asphalt-crack", (0.025, 0.028, 0.027), 0.98)
    material("reflector-red", (0.62, 0.035, 0.022), 0.3)
    warning = material("sign-yellow", (1, .68, .008), .65)
    bsdf = warning.node_tree.nodes.get("Principled BSDF")
    bsdf.inputs["Emission Color"].default_value = (.33, .21, 0, 1)
    bsdf.inputs["Emission Strength"].default_value = 1
    material("sign-black", (.006, .006, .006), .9)
    material("cable", (0.035, 0.038, 0.034), 0.72, metallic=0.25)
    material("pole", (0.32, 0.30, 0.25), 0.9)
    lamp = material("lamp", (0.91, 0.86, 0.62))
    bsdf = next(node for node in lamp.node_tree.nodes if node.type == "BSDF_PRINCIPLED")
    bsdf.inputs["Emission Color"].default_value = (0.91, 0.86, 0.64, 1)
    bsdf.inputs["Emission Strength"].default_value = 1.4
    if texture:
        terrain = MATERIALS["terrain"]
        tex = terrain.node_tree.nodes.new("ShaderNodeTexImage")
        tex.image = bpy.data.images.load(str(texture), check_existing=True)
        terrain.node_tree.links.new(tex.outputs["Color"], next(node for node in terrain.node_tree.nodes if node.type == "BSDF_PRINCIPLED").inputs["Base Color"])
    texture_dir = OUTPUT / "models/textures"
    write_surface_textures(texture_dir)
    for name, surface in (("asphalt", "asphalt"), ("rock", "rock"),
                          ("shoulder", "gravel"), ("concrete", "concrete"), ("steel", "steel"),
                          ("white", "white"), ("yellow", "yellow")):
        mat = MATERIALS[name]
        nodes, links = mat.node_tree.nodes, mat.node_tree.links
        bsdf = next(node for node in nodes if node.type == "BSDF_PRINCIPLED")
        for suffix, socket in (("albedo", "Base Color"), ("roughness", "Roughness")):
            tex = nodes.new("ShaderNodeTexImage")
            photo = DETAIL_SOURCE / f"{surface}-{suffix}.jpg" if DETAIL_SOURCE else None
            source_map = photo if photo and photo.exists() else texture_dir / f"{surface}-{suffix}.png"
            if not source_map.exists():continue
            tex.image = bpy.data.images.load(str(source_map), check_existing=True)
            if suffix == "roughness":
                tex.image.colorspace_settings.name = "Non-Color"
                separate = nodes.new("ShaderNodeSeparateColor")
                links.new(tex.outputs["Color"], separate.inputs["Color"])
                links.new(separate.outputs["Red"], bsdf.inputs[socket])
            else:
                links.new(tex.outputs["Color"], bsdf.inputs[socket])
        tex = nodes.new("ShaderNodeTexImage")
        photo = DETAIL_SOURCE / f"{surface}-normal.jpg" if DETAIL_SOURCE else None
        source_map = photo if photo and photo.exists() else texture_dir / f"{surface}-normal.png"
        if not source_map.exists():continue
        tex.image = bpy.data.images.load(str(source_map), check_existing=True)
        tex.image.colorspace_settings.name = "Non-Color"
        normal = nodes.new("ShaderNodeNormalMap")
        normal.inputs["Strength"].default_value = 0.18 if name in ("white", "yellow") else 0.45 if name != "steel" else 0.22
        links.new(tex.outputs["Color"], normal.inputs["Color"])
        links.new(normal.outputs["Normal"], bsdf.inputs["Normal"])
    # 隧道烘焙贴图保存固定环境光和遮蔽。
    # 发布材质使用 KHR_materials_unlit，Blender 预览通过少量自发光补亮。
    rng = np.random.default_rng(281)
    w, h = 128, 128
    u = np.linspace(0, 1, w)[None, :]
    v = np.linspace(0, 1, h)[:, None]
    ambient = 0.62 + 0.14 * np.sin(math.pi * u) - 0.17 * np.exp(-u * 15) - 0.17 * np.exp(-(1 - u) * 15)
    texture_values = np.clip(ambient + rng.normal(0, 0.035, (h, w)), 0.3, 0.9)
    texture_values *= 1 - 0.15 * (np.cos(v * math.pi * 8) > 0.995)
    rgba = np.ones((h, w, 4), dtype=np.float32)
    rgba[:, :, :3] = texture_values[:, :, None] * np.array([0.56, 0.58, 0.55])
    image = bpy.data.images.new("tunnel-concrete-ao", width=w, height=h)
    image.pixels.foreach_set(rgba.ravel())
    image.filepath_raw = "/private/tmp/cesium-road-source/tunnel-concrete-ao.png"
    image.file_format = "PNG"
    image.save()
    tunnel = MATERIALS["tunnel"]
    tex = tunnel.node_tree.nodes.new("ShaderNodeTexImage")
    tex.image = image
    bsdf = next(node for node in tunnel.node_tree.nodes if node.type == "BSDF_PRINCIPLED")
    tunnel.node_tree.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
    tunnel.node_tree.links.new(tex.outputs["Color"], bsdf.inputs["Emission Color"])
    bsdf.inputs["Emission Strength"].default_value = 0.28
    floor_path = Path("/private/tmp/cesium-road-source/tunnel-asphalt-ambient.png")
    write_asphalt_ambient(floor_path)
    floor_image = bpy.data.images.load(str(floor_path), check_existing=True)
    floor = MATERIALS["tunnel-asphalt"]
    tex = floor.node_tree.nodes.new("ShaderNodeTexImage")
    tex.image = floor_image
    bsdf = next(node for node in floor.node_tree.nodes if node.type == "BSDF_PRINCIPLED")
    floor.node_tree.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
    floor.node_tree.links.new(tex.outputs["Color"], bsdf.inputs["Emission Color"])
    bsdf.inputs["Emission Strength"].default_value = 0.8
    for name in ("white", "yellow"):
        bsdf = next(node for node in MATERIALS[name].node_tree.nodes if node.type == "BSDF_PRINCIPLED")
        bsdf.inputs["Emission Color"].default_value = MATERIALS[name].diffuse_color
        bsdf.inputs["Emission Strength"].default_value = 0.035


def mesh_object(name, vertices, faces, mat="terrain", material_indices=None):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(vertices, [], faces)
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    mesh.materials.append(MATERIALS[mat])
    if material_indices:
        mesh.materials.append(MATERIALS["rock"])
        for polygon, index in zip(mesh.polygons, material_indices):
            polygon.material_index = index
    return obj


def terrain_mesh(bounds, spacing):
    xmin, ymin, xmax, ymax = bounds
    xs = np.linspace(xmin, xmax, round((xmax - xmin) / spacing) + 1)
    ys = np.linspace(ymin, ymax, round((ymax - ymin) / spacing) + 1)
    xx, yy = np.meshgrid(xs, ys)
    zz = height(xx, yy)
    nx, ny = len(xs), len(ys)
    vertices = list(zip(xx.ravel().tolist(), yy.ravel().tolist(), zz.ravel().tolist()))
    faces, indices = [], []
    for iy in range(ny - 1):
        for ix in range(nx - 1):
            a = iy * nx + ix
            # DEM 网格通常不共面，布尔切割前先三角化。
            # 避免切割后的大多边形横跨曲面并遮挡道路。
            faces.extend(((a, a + 1, a + nx + 1), (a, a + nx + 1, a + nx)))
            indices.extend((0, 0))
    # 封闭山体和深裙边用于生成真实的隧道空腔。
    boundary = list(range(nx)) + [iy * nx + nx - 1 for iy in range(1, ny)]
    boundary += list(range(nx * ny - 2, nx * (ny - 1) - 1, -1))
    boundary += [iy * nx for iy in range(ny - 2, 0, -1)]
    bottom = float(np.min(DEM_Z)) - 500
    bottom_start = len(vertices)
    vertices.extend([(vertices[i][0], vertices[i][1], bottom) for i in boundary])
    for i in range(len(boundary)):
        j = (i + 1) % len(boundary)
        faces.append((boundary[j], boundary[i], bottom_start + i, bottom_start + j))
        indices.append(1)
    faces.append(tuple(reversed(range(bottom_start, len(vertices)))))
    indices.append(1)
    obj = mesh_object("DEM terrain", vertices, faces, material_indices=indices)
    uv = obj.data.uv_layers.new(name="UVMap")
    for polygon in obj.data.polygons:
        for loop_index in polygon.loop_indices:
            p = obj.data.vertices[obj.data.loops[loop_index].vertex_index].co
            uv.data[loop_index].uv = ((p.x - DEM_X[0]) / (DEM_X[-1] - DEM_X[0]),
                                     (p.y - DEM_Y[0]) / (DEM_Y[-1] - DEM_Y[0]))
    for polygon in obj.data.polygons:
        polygon.use_smooth = polygon.material_index == 0
    return obj


def intersects(a, b, bounds, margin=20):
    xmin, ymin, xmax, ymax = bounds
    return (max(a[0], b[0]) >= xmin - margin and min(a[0], b[0]) <= xmax + margin
            and max(a[1], b[1]) >= ymin - margin and min(a[1], b[1]) <= ymax + margin)


def sweep(points, section, name, mat, bounds=None, capped=False, mask=None, roadside=None):
    faces = []
    n = len(section)
    if roadside is not None:
        vertices = np.stack([roadside(x, z) for x, z in section], axis=1).reshape(-1, 3)
    else:
        ns = normals(points)
        vertices = [(point[0] + ns[i, 0] * x, point[1] + ns[i, 1] * x, point[2] + z)
                    for i, point in enumerate(points) for x, z in section]
    for i in range(len(points) - 1):
        if mask is not None and not mask[i]:
            continue
        if bounds and not intersects(points[i], points[i + 1], bounds, margin=30):
            continue
        for j in range(n if capped else n - 1):
            k = (j + 1) % n
            faces.append((i * n + j, i * n + k, (i + 1) * n + k, (i + 1) * n + j))
    if capped:
        faces.append(tuple(reversed(range(n))))
        faces.append(tuple((len(points) - 1) * n + j for j in range(n)))
    if not faces:
        return None
    # 导出前移除未使用的路线顶点，控制小瓦片体积。
    used = sorted(set(v for face in faces for v in face))
    remap = {old: new for new, old in enumerate(used)}
    obj = mesh_object(name, [vertices[i] for i in used], [tuple(remap[i] for i in face) for face in faces], mat)
    if mat in ("tunnel", "tunnel-asphalt", "asphalt", "shoulder", "concrete", "steel"):
        distances = np.r_[0, np.cumsum(np.linalg.norm(np.diff(points, axis=0), axis=1))]
        uv = obj.data.uv_layers.new(name="UVMap")
        for loop in obj.data.loops:
            original = used[loop.vertex_index]
            i, j = divmod(original, n)
            if mat == "tunnel":
                uv.data[loop.index].uv = (j / (n - 1), distances[i] / 25)
            elif mat == "tunnel-asphalt":
                uv.data[loop.index].uv = (j / (n - 1), distances[i] / 25)
            else:
                scale = {"steel": .7, "asphalt": 8, "concrete": 2}.get(mat, 3)
                uv.data[loop.index].uv = (section[j][0] / scale, distances[i] / scale)
    if mat in ("tunnel", "steel", "asphalt", "shoulder"):
        for polygon in obj.data.polygons:
            polygon.use_smooth = mat in ("tunnel", "steel") or polygon.normal.z > 0.4
        if mat == "steel": obj.data.set_sharp_from_angle(angle=.65)
    return obj


def cut_volume(points, halfwidth, roof, name, extension=30.0):
    if extension:
        a = points[1] - points[0]
        b = points[-1] - points[-2]
        points = np.vstack((points[0] - a / np.linalg.norm(a[:2]) * extension,
                            points, points[-1] + b / np.linalg.norm(b[:2]) * extension))
    section = [(-halfwidth, -0.12), (halfwidth, -0.12), (halfwidth, roof), (-halfwidth, roof)]
    return sweep(points, section, name, "rock", capped=True)


def arch(radius=6, floor=-1.2, center=2.0, count=16):
    return [(-radius, floor), (-radius, center)] + [
        (radius * math.cos(a), center + radius * math.sin(a))
        for a in np.linspace(math.pi, 0, count + 1)[1:]
    ] + [(radius, floor)]


def apply_difference(terrain, cutter):
    bpy.context.view_layer.objects.active = terrain
    mod = terrain.modifiers.new("Cut actual road and tunnel void", "BOOLEAN")
    mod.operation = "DIFFERENCE"
    mod.solver = "EXACT"
    # 按材质对象匹配切割体的岩石材质。
    # 按槽位复制会让新岩壁错误地使用卫星贴图。
    mod.material_mode = "TRANSFER"
    mod.object = cutter
    bpy.ops.object.modifier_apply(modifier=mod.name)


def repair_boolean_mesh(terrain):
    # 公共瓦片边界的布尔切割可能残留重复顶点和孤立边。
    # 按毫米精度清理，保留米级隧道和切填方形状。
    bm = bmesh.new()
    bm.from_mesh(terrain.data)
    bmesh.ops.remove_doubles(bm, verts=list(bm.verts), dist=0.001)
    bmesh.ops.dissolve_degenerate(bm, edges=list(bm.edges), dist=0.0001)
    wires = [edge for edge in bm.edges if not edge.link_faces]
    if wires:
        bmesh.ops.delete(bm, geom=wires, context="EDGES")
    lone_vertices = [vertex for vertex in bm.verts if not vertex.link_faces]
    if lone_vertices:
        bmesh.ops.delete(bm, geom=lone_vertices, context="VERTS")
    boundary = [edge for edge in bm.edges if edge.is_boundary]
    if boundary and len(boundary) <= 16 and max(edge.calc_length() for edge in boundary) < 0.02:
        bmesh.ops.holes_fill(bm, edges=boundary, sides=0)
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    bm.to_mesh(terrain.data)
    bm.free()
    terrain.data.update()


def finish_terrain_surface(obj):
    """统一瓦片边界的 DEM 梯度法线，并设置切坡面的米制纹理坐标。"""
    mesh = obj.data
    uv = mesh.uv_layers.active or mesh.uv_layers.new(name="UVMap")
    mesh.update()
    corner_normals = [tuple(value.vector) for value in mesh.corner_normals]
    for polygon in mesh.polygons:
        is_top = polygon.material_index == 0 and polygon.normal.z > 0.4
        polygon.use_smooth = is_top
        for loop_index in polygon.loop_indices:
            vertex = mesh.vertices[mesh.loops[loop_index].vertex_index].co
            if is_top:
                dx = float(height(vertex.x + 15, vertex.y) - height(vertex.x - 15, vertex.y)) / 30
                dy = float(height(vertex.x, vertex.y + 15) - height(vertex.x, vertex.y - 15)) / 30
                normal = Vector((-dx, -dy, 1)).normalized()
                corner_normals[loop_index] = tuple(normal)
                uv.data[loop_index].uv = ((vertex.x - DEM_X[0]) / (DEM_X[-1] - DEM_X[0]),
                                         (vertex.y - DEM_Y[0]) / (DEM_Y[-1] - DEM_Y[0]))
            else:
                corner_normals[loop_index] = tuple(polygon.normal)
                if polygon.material_index == 1:
                    uv.data[loop_index].uv = ((vertex.y if abs(polygon.normal.x) > abs(polygon.normal.y)
                                               else vertex.x) / 6, vertex.z / 6)
    mesh.normals_split_custom_set(corner_normals)


def clip_objects_to_tile(objects, bounds):
    """沿公共边界裁剪设施，避免相邻瓦片重叠。"""
    xmin, ymin, xmax, ymax = bounds
    for obj in objects:
        bm = bmesh.new()
        bm.from_mesh(obj.data)
        for point, normal in (((xmin, 0, 0), (1, 0, 0)), ((xmax, 0, 0), (-1, 0, 0)),
                              ((0, ymin, 0), (0, 1, 0)), ((0, ymax, 0), (0, -1, 0))):
            geometry = list(bm.verts) + list(bm.edges) + list(bm.faces)
            if geometry:
                bmesh.ops.bisect_plane(bm, geom=geometry, dist=0.00001, plane_co=point,
                                      plane_no=normal, clear_inner=True, clear_outer=False)
        bm.to_mesh(obj.data)
        bm.free()
        obj.data.update()


def separate_ground_surface(terrain, bounds, divisions):
    """将地表拆为空间片段加载在线影像，道路和岩壁保留独立材质。"""
    xmin, ymin, xmax, ymax = bounds
    groups = {}
    for polygon in terrain.data.polygons:
        if polygon.material_index == 0:
            ix = min(divisions - 1, max(0, int((polygon.center.x - xmin) / (xmax - xmin) * divisions)))
            iy = min(divisions - 1, max(0, int((polygon.center.y - ymin) / (ymax - ymin) * divisions)))
            key = (ix, iy)
        else:
            key = "rock"
        groups.setdefault(key, []).append(polygon)
    surfaces, rock = [], None
    for key, polygons in groups.items():
        used = sorted({i for polygon in polygons for i in polygon.vertices})
        remap = {old: new for new, old in enumerate(used)}
        vertices = [tuple(terrain.data.vertices[i].co) for i in used]
        faces = [tuple(remap[i] for i in polygon.vertices) for polygon in polygons]
        obj = mesh_object(f"Ground imagery {key}" if key != "rock" else "Cut rock", vertices, faces,
                          material_indices=[polygon.material_index for polygon in polygons])
        finish_terrain_surface(obj)
        if key == "rock":
            rock = obj
        else:
            surfaces.append(obj)
    return surfaces, rock


def road_clearance_index(cell_size=50):
    """将所有主路和支路线段放入空间网格，植被不能只看当前路线。"""
    grid = {}
    for route in [*DEMO_ROUTES.values(), *CONTEXT_ROADS.values()]:
        axis = resample(route["axis"], spacing=5)
        for start, end in zip(axis[:-1], axis[1:]):
            segment = (float(start[0]), float(start[1]), float(end[0]), float(end[1]),
                       float(start[2]), float(end[2]), float(route["width"]) / 2, route["id"])
            min_x, max_x = sorted((start[0], end[0])); min_y, max_y = sorted((start[1], end[1]))
            for ix in range(math.floor(min_x / cell_size), math.floor(max_x / cell_size) + 1):
                for iy in range(math.floor(min_y / cell_size), math.floor(max_y / cell_size) + 1):
                    grid.setdefault((ix, iy), []).append(segment)

    def nearest(x, y):
        ix, iy = math.floor(x / cell_size), math.floor(y / cell_size)
        best = None
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for ax, ay, bx, by, az, bz, half_width, route_id in grid.get((ix + dx, iy + dy), []):
                    vx, vy = bx - ax, by - ay
                    fraction = float(np.clip(((x - ax) * vx + (y - ay) * vy) / max(vx * vx + vy * vy, 1e-8), 0, 1))
                    distance = math.hypot(x - (ax + fraction * vx), y - (ay + fraction * vy))
                    if best is None or distance < best[0]:
                        best = (distance, half_width, az + fraction * (bz - az), route_id)
        return best

    return nearest


def sanitize_vegetation():
    """按完整树冠保护全部道路，并将根部落在实际三角地表的局部低点。"""
    global VEGETATION_POINTS, VEGETATION_SAFETY
    nearest_road = road_clearance_index()
    accepted = []
    rejected = {"roadCanopy": 0, "steepGround": 0}
    minimum_clearance = {kind: float("inf") for kind in VEGETATION_RADII}
    maximum_ground_adjustment = 0.0
    for original_index, item in enumerate(VEGETATION_POINTS):
        x, y, old_z = item["position"]
        kind = item["kind"]
        scale = item["scale"] * item.get("widthScale", 1.0)
        radius = VEGETATION_RADII[kind][item["variant"]] * scale
        if kind == "tree":
            # 多数乔木还叠加阔叶树冠，按两种树冠的较大半径检查。
            shrub_variant = item["variant"] % len(VEGETATION_RADII["shrub"])
            radius = max(radius, VEGETATION_RADII["shrub"][shrub_variant] * scale * .5)
        road = nearest_road(x, y)
        distance, half_width = road[:2] if road else (float("inf"), 0.0)
        road_margin = {"tree": 3.0, "shrub": 1.5, "grass": .6}[kind]
        clearance = distance - half_width - radius
        if clearance < road_margin:
            rejected["roadCanopy"] += 1
            continue
        root_radius = {"tree": .75, "shrub": .45, "grass": .25}[kind]
        ground_samples = [triangulated_terrain_height(x + dx, y + dy)
                          for dx, dy in ((0, 0), (-root_radius, 0), (root_radius, 0),
                                         (0, -root_radius), (0, root_radius))]
        slope = (max(ground_samples) - min(ground_samples)) / (2 * root_radius)
        if slope > {"tree": .58, "shrub": .85, "grass": 1.0}[kind]:
            rejected["steepGround"] += 1
            continue
        ground = min(ground_samples)
        embed = (min(.7, max(.18, item["scale"] * .04)) if kind == "tree"
                 else min(.25, max(.08, item["scale"] * .06)) if kind == "shrub" else .08)
        item["position"] = [x, y, ground - embed]
        item["lodKey"] = original_index
        item["hasCanopy"] = kind == "tree" and original_index % 4 != 0
        maximum_ground_adjustment = max(maximum_ground_adjustment, abs(old_z - item["position"][2]))
        minimum_clearance[kind] = min(minimum_clearance[kind], clearance)
        accepted.append(item)
    VEGETATION_POINTS = accepted
    VEGETATION_SAFETY = {
        "rejected": rejected,
        "minimumRoadEdgeClearanceMeters": {kind: round(value, 3) if math.isfinite(value) else None
                                             for kind, value in minimum_clearance.items()},
        "maximumGroundAdjustmentMeters": round(maximum_ground_adjustment, 3),
        "method": "Exact distance to every main/context road segment; full crown radius plus margin; triangulated DEM root grounding",
    }


def setup_vegetation(source):
    """准备可复用的 CC0 植被网格，实例共享几何。"""
    global VEGETATION_POINTS
    tree = "fir_sapling_medium" if (source/"fir_sapling_medium").exists() else "pine_sapling_small"
    for asset, kind, target in ((tree,"tree",5500),("shrub_02","shrub",1800),("grass_medium_02","grass",600)):
        path=next((source/asset).glob("*.gltf"))
        previous=set(bpy.data.objects)
        bpy.ops.import_scene.gltf(filepath=str(path))
        imported=[obj for obj in bpy.data.objects if obj not in previous]
        meshes=[obj for obj in imported if obj.type=="MESH"]
        prepared=[]
        for obj in meshes:
            obj.data.transform(obj.matrix_world)
            obj.matrix_world.identity()
        for obj in meshes:
            # 源对象包含并排放置的完整植被变体。
            # 分别归一化原点，保持树干与叶片对齐。
            coords=np.array([tuple(v.co) for v in obj.data.vertices])
            base=np.array([(coords[:,0].min()+coords[:,0].max())/2,(coords[:,1].min()+coords[:,1].max())/2,coords[:,2].min()])
            for vertex in obj.data.vertices: vertex.co-=Vector(base)
            if kind == "tree":
                # 不同植被变体高度不同，先统一归一化。
                # 再通过实例缩放恢复树冠尺寸。
                scale = max(coords[:,2].max()-coords[:,2].min(), .01)
                for vertex in obj.data.vertices:vertex.co/=scale
            # 实例化前按材质拆分网格。
            # 避免导出器遗漏多材质实例的部分材质。
            components=[]
            for slot,mat in enumerate(obj.data.materials):
                polygons=[p for p in obj.data.polygons if p.material_index==slot]
                if not polygons:continue
                used=sorted({i for p in polygons for i in p.vertices}); remap={old:new for new,old in enumerate(used)}
                mesh=bpy.data.meshes.new(f"{asset} reusable mesh")
                mesh.from_pydata([tuple(obj.data.vertices[i].co) for i in used],[],[tuple(remap[i] for i in p.vertices) for p in polygons])
                mesh.materials.append(mat)
                # 保留源叶片和树干纹理的 UV 坐标。
                source_uv=obj.data.uv_layers.active
                if source_uv:
                    uv=mesh.uv_layers.new(name="UVMap")
                    for old,new in zip(polygons,mesh.polygons):
                        for a,b in zip(old.loop_indices,new.loop_indices):uv.data[b].uv=source_uv.data[a].uv
                proto=bpy.data.objects.new(f"{asset} prototype",mesh); bpy.context.collection.objects.link(proto)
                bpy.context.view_layer.objects.active=proto
                if len(mesh.polygons)>target:
                    mod=proto.modifiers.new("Foliage LOD","DECIMATE"); mod.ratio=target/len(mesh.polygons)
                    bpy.ops.object.modifier_apply(modifier=mod.name)
                for p in proto.data.polygons:p.use_smooth=True
                proto.hide_set(True); proto.hide_render=True
                components.append(proto)
            prepared.append(components)
        VEGETATION_RADII[kind] = [max((math.hypot(vertex.co.x, vertex.co.y)
                                      for component in components for vertex in component.data.vertices), default=0.0)
                                 for components in prepared]
        for obj in imported:
            if obj.name in bpy.data.objects:bpy.data.objects.remove(obj,do_unlink=True)
        VEGETATION[kind]=prepared
    rng=np.random.default_rng(721)
    for route in DEMO_ROUTES.values():
        axis=route["axis"]; station=along_distance(axis[:,:2]); ns=normals(axis)
        for kind,spacing,offset,scale in (("tree",20,13,9.0),("shrub",6,4.5,1.45),("grass",3,1.2,2.0)):
            for distance in np.arange(0,station[-1],spacing):
                index=min(len(axis)-1,int(np.searchsorted(station,distance)))
                if route["kind"][index]!="surface":continue
                point=np.array([np.interp(distance,station,axis[:,i]) for i in range(3)])
                normal=np.array([np.interp(distance,station,ns[:,i]) for i in range(2)])
                for side in (-1,1):
                    lateral=route["width"]/2+offset+rng.uniform(0,offset*0.8)
                    xy=point[:2]+normal*side*lateral
                    if np.max(np.abs(xy))>2980:continue
                    z=float(height(*xy))
                    gradient=max(abs(float(height(xy[0]+4,xy[1])-height(xy[0]-4,xy[1]))),abs(float(height(xy[0],xy[1]+4)-height(xy[0],xy[1]-4))))/8
                    if gradient>0.75:continue
                    VEGETATION_POINTS.append({"kind":kind,"position":[*xy,z-0.07],"scale":scale*rng.uniform(.75,1.25),"widthScale":float(rng.uniform(.95,1.48)),"rotation":float(rng.uniform(0,math.tau)),"variant":int(rng.integers(len(VEGETATION[kind])))})
    # 在路侧近距离绿化带之外补充错落林带，消除只有单排树木的“盆景感”。
    for route in DEMO_ROUTES.values():
        axis=route["axis"]; station=along_distance(axis[:,:2]); ns=normals(axis)
        for distance in np.arange(18,station[-1],18):
            index=min(len(axis)-1,int(np.searchsorted(station,distance)))
            if route["kind"][index]!="surface":continue
            point=np.array([np.interp(distance,station,axis[:,i]) for i in range(3)])
            normal=np.array([np.interp(distance,station,ns[:,i]) for i in range(2)])
            for side in (-1,1):
                if rng.random()<.30:continue
                offset=rng.uniform(22,155)
                xy=point[:2]+normal*side*offset
                if np.max(np.abs(xy))>2960:continue
                z=float(height(*xy))
                gradient=max(abs(float(height(xy[0]+5,xy[1])-height(xy[0]-5,xy[1]))),abs(float(height(xy[0],xy[1]+5)-height(xy[0],xy[1]-5))))/10
                if gradient>.72:continue
                VEGETATION_POINTS.append({"kind":"tree","position":[*xy,z-.09],"scale":float(rng.uniform(8.5,15.5)),"widthScale":float(rng.uniform(1.05,1.62)),"rotation":float(rng.uniform(0,math.tau)),"variant":int(rng.integers(len(VEGETATION["tree"])))})
    # 用不同高度的阔叶灌木填补针叶树之间的空隙，近景形成连续但不整齐的绿带。
    for route in DEMO_ROUTES.values():
        axis=route["axis"]; station=along_distance(axis[:,:2]); ns=normals(axis)
        for distance in np.arange(12,station[-1],24):
            index=min(len(axis)-1,int(np.searchsorted(station,distance)))
            if route["kind"][index]!="surface" or rng.random()<.18:continue
            point=np.array([np.interp(distance,station,axis[:,i]) for i in range(3)])
            normal=np.array([np.interp(distance,station,ns[:,i]) for i in range(2)])
            side=int(rng.choice((-1,1))); offset=rng.uniform(10,95)
            for _ in range(2):
                xy=point[:2]+normal*side*(offset+rng.uniform(-5,5))+rng.uniform(-4,4)
                if np.max(np.abs(xy))>2960:continue
                z=float(height(*xy))
                VEGETATION_POINTS.append({"kind":"shrub","position":[*xy,z-.08],"scale":float(rng.uniform(1.8,3.5)),"widthScale":float(rng.uniform(.9,1.3)),"rotation":float(rng.uniform(0,math.tau)),"variant":int(rng.integers(len(VEGETATION["shrub"])))})
    # 支路两侧采用较稀疏的灌木和乔木，保持真实道路网络的视觉连续性。
    for route in CONTEXT_ROADS.values():
        axis=route["axis"]; station=along_distance(axis[:,:2]); ns=normals(axis)
        for distance in np.arange(25,station[-1],45):
            if rng.random()<.38:continue
            index=min(len(axis)-1,int(np.searchsorted(station,distance)))
            point=axis[index]; normal=ns[index]; side=int(rng.choice((-1,1)))
            xy=point[:2]+normal*side*(route["width"]/2+rng.uniform(7,24))
            if np.max(np.abs(xy))>2960:continue
            z=float(height(*xy)); kind="tree" if rng.random()<.55 else "shrub"
            scale=rng.uniform(7,11) if kind=="tree" else rng.uniform(.8,1.5)
            VEGETATION_POINTS.append({"kind":kind,"position":[*xy,z-.07],"scale":float(scale),"widthScale":float(rng.uniform(.8,1.2)),"rotation":float(rng.uniform(0,math.tau)),"variant":int(rng.integers(len(VEGETATION[kind])))})
    sanitize_vegetation()
    print("VEGETATION",json.dumps({"instances":len(VEGETATION_POINTS),"safety":VEGETATION_SAFETY,"prototypes":{k:sum(len(p.data.polygons) for variant in v for p in variant) for k,v in VEGETATION.items()}}),flush=True)


def foliage_part(kind, material_name):
    if kind != "tree":
        return "leaves"
    name = material_name.lower()
    return "twigs" if "twig" in name else "dead" if "dead" in name else "branches"


def triangle_count(mesh):
    return sum(len(polygon.vertices) - 2 for polygon in mesh.polygons)


def simplify_foliage(proto, target, seed):
    """生成远处使用的植被网格：零散叶簇随机抽稀并放大以保持树冠体量，连通枝干做边折叠。"""
    if target <= 0:
        return None
    mesh = proto.data.copy()
    obj = bpy.data.objects.new(proto.name + " lod", mesh)
    bpy.context.collection.objects.link(obj)
    total = triangle_count(mesh)
    if total <= target:
        obj.hide_set(True); obj.hide_render = True
        return obj
    bm = bmesh.new()
    bm.from_mesh(mesh)
    bm.verts.ensure_lookup_table()
    seen, islands = set(), []
    for vertex in bm.verts:
        if vertex.index in seen:
            continue
        stack, faces = [vertex], set()
        seen.add(vertex.index)
        while stack:
            current = stack.pop()
            faces.update(current.link_faces)
            for edge in current.link_edges:
                other = edge.other_vert(current)
                if other.index not in seen:
                    seen.add(other.index)
                    stack.append(other)
        if faces:
            islands.append(list(faces))
    sizes = [sum(len(face.verts) - 2 for face in faces) for faces in islands]
    if len(islands) >= 40 and max(sizes) <= max(target, 12):
        rng = np.random.default_rng(seed)
        areas = np.array([sum(face.calc_area() for face in faces) for faces in islands])
        # 优先保留面积大的叶簇，远看轮廓变化最小。
        order = np.argsort(-(areas / max(float(areas.max()), 1e-9) + rng.uniform(0, .6, len(islands))))
        kept, triangles = [], 0
        for index in order:
            if triangles >= target:
                break
            kept.append(int(index)); triangles += sizes[index]
        keep = set(kept)
        scale = min(2.6, math.sqrt(float(areas.sum()) / max(float(areas[kept].sum()), 1e-9)))
        for index in kept:
            vertices = {vertex for face in islands[index] for vertex in face.verts}
            centre = sum((vertex.co for vertex in vertices), Vector()) / len(vertices)
            for vertex in vertices:
                vertex.co = centre + (vertex.co - centre) * scale
        doomed = [face for index, faces in enumerate(islands) if index not in keep for face in faces]
        bmesh.ops.delete(bm, geom=doomed, context="FACES")
        bm.to_mesh(mesh)
        bm.free()
    else:
        bm.free()
        bpy.context.view_layer.objects.active = obj
        modifier = obj.modifiers.new("Foliage distance LOD", "DECIMATE")
        modifier.ratio = target / total
        bpy.ops.object.modifier_apply(modifier=modifier.name)
    for polygon in obj.data.polygons:
        polygon.use_smooth = True
    obj.hide_set(True); obj.hide_render = True
    return obj if len(obj.data.polygons) else None


def build_vegetation_lods():
    report = {}
    for kind, variants in VEGETATION.items():
        VEGETATION_LODS[kind] = []
        VEGETATION_EXTENTS[kind] = []
        for variant, components in enumerate(variants):
            lods = [list(components), [], []]
            for part_index, proto in enumerate(components):
                part = foliage_part(kind, proto.data.materials[0].name if proto.data.materials else "")
                for lod, target in enumerate(FOLIAGE_LOD_TARGETS[(kind, part)], start=1):
                    simplified = simplify_foliage(proto, target, 4409 + 97 * variant + 13 * part_index + lod)
                    if simplified:
                        lods[lod].append(simplified)
            VEGETATION_LODS[kind].append(lods)
            vertices = [vertex.co for group in lods for proto in group for vertex in proto.data.vertices]
            VEGETATION_EXTENTS[kind].append((
                max(math.hypot(v.x, v.y) for v in vertices),
                min(v.z for v in vertices), max(v.z for v in vertices)))
            report[f"{kind}-{variant}"] = [sum(triangle_count(obj.data) for obj in group) for group in lods]
    print("VEGETATION_LODS", json.dumps(report), flush=True)
    return report


def vegetation_instances(item, lod):
    """返回一株植被需要的（原型键，实例变换）；乔木多数叠加一层阔叶树冠。"""
    x, y, z = item["position"]
    width = item["scale"] * item.get("widthScale", 1.0)
    result = [((item["kind"], item["variant"], lod), (x, y, z, item["rotation"], width, width, item["scale"]))]
    if item.get("hasCanopy"):
        crown = item["scale"]
        width_scale = item.get("widthScale", 1.0)
        result.append((("shrub", item["variant"] % len(VEGETATION_LODS["shrub"]), lod),
                       (x, y, z + crown * .32, item["rotation"] + 1.1,
                        crown * .50 * width_scale, crown * .50 * width_scale, crown * .60)))
    return result


def export_vegetation(max_level, temp):
    """植被单独成瓦片集：所有瓦片引用同一份原型网格，各自只保存实例变换。

    原型放在共享的外部缓冲区里，Cesium 按“缓冲区地址 + 字节范围”缓存显存对象，
    因此无论加载多少块植被瓦片，每个原型在显存里只有一份。
    """
    directory = OUTPUT / "models/vegetation-tiles"
    directory.mkdir(parents=True)
    temp.mkdir()
    bpy.ops.object.select_all(action="DESELECT")
    exported = []
    for kind, variants in VEGETATION_LODS.items():
        for variant, lods in enumerate(variants):
            for lod, components in enumerate(lods):
                for part, obj in enumerate(components):
                    obj.name = f"veg|{kind}|{variant}|{lod}|{part}"
                    obj.hide_set(False); obj.hide_render = False
                    obj.select_set(True)
                    exported.append(obj)
    bpy.context.view_layer.objects.active = exported[0]
    bpy.ops.export_scene.gltf(filepath=str(temp / "prototypes.gltf"), export_format="GLTF_SEPARATE", use_selection=True,
                              export_apply=True, export_yup=True, export_normals=True, export_texcoords=True,
                              export_draco_mesh_compression_enable=True, export_draco_mesh_compression_level=6,
                              export_draco_position_quantization=16, export_draco_normal_quantization=10,
                              export_draco_texcoord_quantization=12,
                              export_gpu_instances=False,
                              export_materials="EXPORT", export_cameras=False, export_lights=False)
    for obj in exported:
        obj.hide_set(True); obj.hide_render = True
    source = json.loads((temp / "prototypes.gltf").read_text())
    if len(source.get("buffers", [])) != 1:
        raise RuntimeError("Expected one exported vegetation buffer")
    shared = (temp / source["buffers"][0]["uri"]).read_bytes()
    (directory / "prototypes.bin").write_bytes(shared)
    for mat in source.get("materials", []):
        if mat.get("alphaMode") == "BLEND":
            mat["alphaMode"] = "MASK"
            mat["alphaCutoff"] = 0.20 if "fir_sapling" in mat.get("name", "") else 0.24
    texture_dir = OUTPUT / "models/textures"
    texture_dir.mkdir(parents=True, exist_ok=True)
    for image in source.get("images", []):
        source_path = temp / image["uri"]
        target = texture_dir / source_path.name
        if target.name not in EXPORTED_TEXTURES:
            shutil.copyfile(source_path, target)
            EXPORTED_TEXTURES.add(target.name)
        image["uri"] = "../textures/" + target.name
    prototypes = {}
    for node in source["nodes"]:
        name = node.get("name", "")
        if name.startswith("veg|") and "mesh" in node:
            _, kind, variant, lod, _part = name.split("|")
            prototypes.setdefault((kind, int(variant), int(lod)), []).append(node["mesh"])
    def write_tile(path, groups):
        out = {"asset": {"version": "2.0", "generator": "Wulong road vegetation instancer"},
               "extensionsUsed": ["EXT_mesh_gpu_instancing"], "extensionsRequired": ["EXT_mesh_gpu_instancing"],
               "scene": 0, "scenes": [{"nodes": []}], "nodes": [], "meshes": [], "accessors": [],
               "bufferViews": [], "buffers": [], "materials": [], "textures": [], "images": [], "samplers": []}
        maps = {key: {} for key in ("accessors", "bufferViews", "materials", "textures", "images", "samplers")}

        def remap(kind, index, fix=None):
            if index not in maps[kind]:
                value = json.loads(json.dumps(source[kind][index]))
                maps[kind][index] = len(out[kind])
                out[kind].append(value)
                if fix:
                    fix(value)
            return maps[kind][index]

        def fix_view(view):
            view["buffer"] = 1

        def fix_accessor(accessor):
            if "bufferView" in accessor:
                accessor["bufferView"] = remap("bufferViews", accessor["bufferView"], fix_view)

        def fix_texture(texture):
            if "source" in texture:
                texture["source"] = remap("images", texture["source"])
            if "sampler" in texture:
                texture["sampler"] = remap("samplers", texture["sampler"])

        def fix_material(value):
            if isinstance(value, dict):
                for key, child in value.items():
                    if key.endswith("Texture") and isinstance(child, dict) and "index" in child:
                        child["index"] = remap("textures", child["index"], fix_texture)
                    fix_material(child)
            elif isinstance(value, list):
                for child in value:
                    fix_material(child)

        binary = bytearray()

        def instance_accessor(values, kind, bounds=False):
            values = np.ascontiguousarray(values, dtype="<f4")
            out["bufferViews"].append({"buffer": 0, "byteOffset": len(binary), "byteLength": values.nbytes})
            binary.extend(values.tobytes())
            accessor = {"bufferView": len(out["bufferViews"]) - 1, "componentType": 5126,
                        "count": len(values), "type": kind}
            if bounds:
                accessor["min"] = values.min(axis=0).tolist()
                accessor["max"] = values.max(axis=0).tolist()
            out["accessors"].append(accessor)
            return len(out["accessors"]) - 1

        triangles = 0
        for key in sorted(groups):
            primitives = []
            for mesh_index in prototypes.get(key, []):
                for primitive in source["meshes"][mesh_index]["primitives"]:
                    primitive = json.loads(json.dumps(primitive))
                    primitive["attributes"] = {name: remap("accessors", index, fix_accessor)
                                               for name, index in primitive["attributes"].items()}
                    if "indices" in primitive:
                        index = primitive["indices"]
                        primitive["indices"] = remap("accessors", index, fix_accessor)
                        triangles += source["accessors"][index]["count"] // 3 * len(groups[key])
                    if "material" in primitive:
                        primitive["material"] = remap("materials", primitive["material"], fix_material)
                    draco = primitive.get("extensions", {}).get("KHR_draco_mesh_compression")
                    if draco:
                        draco["bufferView"] = remap("bufferViews", draco["bufferView"], fix_view)
                    primitives.append(primitive)
            if not primitives:
                continue
            rows = np.asarray(groups[key], dtype=float)
            # Blender Z 轴向上转为 glTF Y 轴向上：(x, y, z) → (x, z, -y)，绕 Z 旋转变为绕 Y 旋转。
            translation = np.column_stack((rows[:, 0], rows[:, 2], -rows[:, 1]))
            half = rows[:, 3] / 2
            rotation = np.column_stack((np.zeros(len(rows)), np.sin(half), np.zeros(len(rows)), np.cos(half)))
            scale = np.column_stack((rows[:, 4], rows[:, 6], rows[:, 5]))
            out["meshes"].append({"name": "-".join(map(str, key)), "primitives": primitives})
            out["nodes"].append({"name": "Foliage " + "-".join(map(str, key)), "mesh": len(out["meshes"]) - 1,
                                 "extensions": {"EXT_mesh_gpu_instancing": {"attributes": {
                                     "TRANSLATION": instance_accessor(translation, "VEC3", bounds=True),
                                     "ROTATION": instance_accessor(rotation, "VEC4"),
                                     "SCALE": instance_accessor(scale, "VEC3")}}}})
            out["scenes"][0]["nodes"].append(len(out["nodes"]) - 1)
        if not out["nodes"]:
            return 0
        used = {extension for material in out["materials"] for extension in material.get("extensions", {})}
        used.update(extension for mesh in out["meshes"] for primitive in mesh["primitives"]
                    for extension in primitive.get("extensions", {}))
        out["extensionsUsed"].extend(sorted(used))
        out["extensionsRequired"].extend(sorted(used.intersection(source.get("extensionsRequired", []))))
        binary.extend(b"\x00" * ((-len(binary)) % 4))
        out["buffers"] = [{"byteLength": len(binary)}, {"uri": "prototypes.bin", "byteLength": len(shared)}]
        for key in [key for key, value in out.items() if value == []]:
            del out[key]
        packed = json.dumps(out, separators=(",", ":")).encode()
        packed += b" " * ((-len(packed)) % 4)
        path.write_bytes(struct.pack("<III", 0x46546C67, 2, 12 + 8 + len(packed) + 8 + len(binary))
                         + struct.pack("<II", len(packed), 0x4E4F534A) + packed
                         + struct.pack("<II", len(binary), 0x004E4942) + bytes(binary))
        return triangles

    statistics = {"tiles": 0, "bytes": 0, "trianglesByLevel": {}, "instancesByLevel": {}}

    def build(level, x, y, items):
        size = 6000 / 2 ** level
        xmin, ymin = -3000 + x * size, -3000 + y * size
        inside = [item for item in items
                  if xmin <= item["position"][0] < xmin + size and ymin <= item["position"][1] < ymin + size]
        if not inside:
            return None
        groups, count = {}, 0
        for item in inside:
            choice = VEGETATION_LEVELS[level].get(item["kind"])
            if not choice or item["lodKey"] % choice[1]:
                continue
            count += 1
            for key, transform in vegetation_instances(item, choice[0]):
                groups.setdefault(key, []).append(transform)
        limits = []
        for item in inside:
            for (kind, variant, _), (px, py, pz, _, sx, sy, sz) in vegetation_instances(item, 0):
                radius, low, high = VEGETATION_EXTENTS[kind][variant]
                radius *= max(sx, sy)
                limits.append((px - radius, py - radius, pz + low * sz,
                               px + radius, py + radius, pz + high * sz))
        node = {"boundingVolume": box_from_extents(np.min(limits, axis=0)[:3], np.max(limits, axis=0)[3:]),
                "geometricError": VEGETATION_ERRORS[min(level, len(VEGETATION_ERRORS) - 1)] if level < max_level else 0,
                "refine": "REPLACE"}
        name = f"{level}-{x}-{y}.glb"
        triangles = write_tile(directory / name, groups) if groups else 0
        if triangles:
            node["content"] = {"uri": "vegetation-tiles/" + name}
            statistics["tiles"] += 1
            statistics["bytes"] += (directory / name).stat().st_size
            statistics["trianglesByLevel"][level] = statistics["trianglesByLevel"].get(level, 0) + triangles
            statistics["instancesByLevel"][level] = statistics["instancesByLevel"].get(level, 0) + count
        if level < max_level:
            children = [child for child in (build(level + 1, 2 * x + dx, 2 * y + dy, inside)
                                            for dy in (0, 1) for dx in (0, 1)) if child]
            if children:
                node["children"] = children
        return node

    root = build(0, 0, 0, VEGETATION_POINTS)
    if root is None:
        raise RuntimeError("No vegetation instances inside the region")
    root["transform"] = enu_transform(ORIGIN)
    tileset = {"asset": {"version": "1.1", "generator": "Blender / Copernicus DEM road demonstration"},
               "geometricError": 100, "root": root}
    (OUTPUT / "models/vegetation-tileset.json").write_text(json.dumps(tileset, separators=(",", ":")))
    statistics["sharedPrototypeBytes"] = len(shared)
    print("VEGETATION_TILES", json.dumps(statistics), flush=True)
    return statistics


def optimize_textures(models):
    """按屏幕上能分辨的纹素密度收缩贴图，并把不含透明信息的大 PNG 改存为 JPEG。"""
    renamed, report = {}, {}
    for path in sorted((models / "textures").iterdir()):
        if path.suffix.lower() not in (".png", ".jpg", ".jpeg"):
            continue
        image = bpy.data.images.load(str(path), check_existing=False)
        width, height = image.size
        limit = next(size for marker, size in TEXTURE_LIMITS if marker in path.name)
        opaque_png = False
        color_map = path.stem == "satellite" or path.stem.endswith("-albedo") or "_diff_" in path.stem
        if path.suffix.lower() == ".png" and color_map and max(width, height) >= 512:
            pixels = np.empty(width * height * 4, dtype=np.float32)
            image.pixels.foreach_get(pixels)
            opaque_png = float(pixels[3::4].min()) > 0.999
        if max(width, height) <= limit and not opaque_png:
            bpy.data.images.remove(image)
            continue
        before = path.stat().st_size
        if max(width, height) > limit:
            ratio = limit / max(width, height)
            image.scale(max(1, round(width * ratio)), max(1, round(height * ratio)))
        jpeg = path.with_suffix(".jpg")
        target = jpeg if opaque_png and not jpeg.exists() else path
        image.file_format = "PNG" if target.suffix.lower() == ".png" else "JPEG"
        image.filepath_raw = str(target)
        image.save(filepath=str(target), quality=90)
        report[target.name] = {"from": [width, height], "to": list(image.size), "bytes": [before, target.stat().st_size]}
        bpy.data.images.remove(image)
        if target != path:
            path.unlink()
            renamed[path.name] = target.name
    patched = rewrite_image_uris(models, renamed) if renamed else 0
    print("TEXTURES", json.dumps({"optimized": report, "renamed": renamed, "glbsPatched": patched}), flush=True)
    return report


def box_from_extents(low, high):
    center = [(a + b) / 2 for a, b in zip(low, high)]
    x, y, z = [(b - a) / 2 + .1 for a, b in zip(low, high)]
    return {"box": center + [x, 0, 0, 0, y, 0, 0, 0, z]}


def model_bounds(objects, children):
    corners = [list(obj.matrix_world @ Vector(corner)) for obj in objects for corner in obj.bound_box]
    for child in children:
        box = child["boundingVolume"]["box"]
        for sign in (-1, 1):
            corners.append([box[i] + sign * box[4 * i + 3] for i in range(3)])
    return box_from_extents(np.min(corners, axis=0).tolist(), np.max(corners, axis=0).tolist())


def thin(points, step):
    if step <= 1:
        return points
    indices = list(range(0, len(points), step))
    if indices[-1] != len(points) - 1:
        indices.append(len(points) - 1)
    return points[indices]


def build_cutters():
    if any("sourceFeatureIds" in route for route in DEMO_ROUTES.values()):
        result = []
        max_height = float(np.max(DEM_Z)) + 200
        for route in DEMO_ROUTES.values():
            axis = route["axis"]
            portal = route.get("portalIndices")
            if portal:
                a,b=portal
                bore = axis[max(0,a-2):min(len(axis),b+3)].copy()
                # 选定路线可能在隧道内结束，因此延长切割体。
                # 避免端盖处的山体残留穿过车道。
                if a < 2:
                    tangent = bore[1] - bore[0]
                    bore = np.vstack((bore[0] - tangent / np.linalg.norm(tangent[:2]) * 12, bore))
                if b + 3 >= len(axis):
                    tangent = bore[-1] - bore[-2]
                    bore = np.vstack((bore, bore[-1] + tangent / np.linalg.norm(tangent[:2]) * 12))
                result.append(sweep(bore, list(reversed(arch(5.0))), "Actual tunnel void", "rock", capped=True))
                segments=(axis[:a+1],axis[b:])
            else:
                segments=(axis,)
            for segment in segments:
                if len(segment)>1:
                    # 切填方延伸到路线端点之外。
                    # 避免首尾路面断面上方残留 DEM。
                    result.append(cut_volume(segment,route["width"]/2+0.8,max_height,"Actual road earthworks",extension=12))
        for obj in result:
            obj.hide_render=True
            obj.hide_set(True)
        return result
    cutters = []
    highway = DEMO_ROUTES["highway"]
    axis = highway["axis"]
    a, b = PORTAL_INTERVAL
    ns = normals(axis)
    max_height = float(np.max(DEM_Z)) + 200
    for direction in (-1, 1):
        bore = axis.copy()
        bore[:, :2] += ns * (direction * 7.2)
        # 延长洞口切割体，保证隧道与坡面之间贯通。
        cutters.append(sweep(bore[max(0, a - 2):min(len(bore), b + 3)], list(reversed(arch(6.1))), "Tunnel CSG", "rock", capped=True))
        for segment in (bore[:a + 1], bore[b:]):
            if len(segment) > 1:
                cutters.append(cut_volume(segment, 5.3, max_height, "Highway earthworks CSG", extension=0))
    mountain = DEMO_ROUTES["mountain"]
    cutters.append(cut_volume(mountain["axis"], mountain["width"] / 2 + 0.7, max_height, "Mountain road earthworks CSG"))
    for obj in cutters:
        obj.hide_render = True
        obj.hide_set(True)
    return cutters


def boxes(name, specs, mat):
    vertices, faces = [], []
    for center, dimensions in specs:
        x, y, z = center
        dx, dy, dz = np.array(dimensions) / 2
        base = len(vertices)
        vertices.extend([(x + sx * dx, y + sy * dy, z + sz * dz) for sz in (-1, 1) for sy in (-1, 1) for sx in (-1, 1)])
        faces.extend([tuple(base + i for i in face) for face in ((0, 2, 3, 1), (4, 5, 7, 6),
                       (0, 1, 5, 4), (2, 6, 7, 3), (0, 4, 6, 2), (1, 3, 7, 5))])
    return mesh_object(name, vertices, faces, mat) if faces else None


def oriented_boxes(name, specs, mat):
    """生成随道路方向旋转的设施，规格为中心、尺寸、横轴和纵轴。"""
    vertices, faces = [], []
    for center, dimensions, axis_x, axis_y in specs:
        center=np.asarray(center,dtype=float)
        x=np.asarray(axis_x,dtype=float); x=np.array([x[0],x[1],x[2] if len(x)>2 else 0.0]); x/=max(np.linalg.norm(x),1e-8)
        y=np.asarray(axis_y,dtype=float); y=np.array([y[0],y[1],y[2] if len(y)>2 else 0.0]); y/=max(np.linalg.norm(y),1e-8)
        z=np.cross(x,y); z/=max(np.linalg.norm(z),1e-8)
        if z[2]<0:z=-z
        axes=(x,y,z); half=np.asarray(dimensions,dtype=float)/2
        base=len(vertices)
        vertices.extend([tuple(center+sx*half[0]*axes[0]+sy*half[1]*axes[1]+sz*half[2]*axes[2])
                         for sz in (-1,1) for sy in (-1,1) for sx in (-1,1)])
        faces.extend([tuple(base+i for i in face) for face in ((0,2,3,1),(4,5,7,6),
                       (0,1,5,4),(2,6,7,3),(0,4,6,2),(1,3,7,5))])
    return mesh_object(name,vertices,faces,mat) if faces else None


def alignment_frame(points, distances, distance):
    index=min(len(points)-1,int(np.searchsorted(distances,distance)))
    point=np.array([np.interp(distance,distances,points[:,axis]) for axis in range(3)])
    a=max(0,index-1); b=min(len(points)-1,index+1)
    tangent=points[b,:2]-points[a,:2]; tangent/=max(np.linalg.norm(tangent),1e-8)
    normal=np.array([-tangent[1],tangent[0]])
    return point,tangent,normal


def marking_path(points, dash=6.0, gap=9.0):
    """插入精确标线端点，不改变道路中心线。"""
    distances = along_distance(points)
    chunks = []
    for start in np.arange(0, distances[-1], dash + gap):
        end = min(start + dash, distances[-1])
        samples = np.r_[start, distances[(distances > start) & (distances < end)], end]
        chunks.append(np.column_stack([np.interp(samples, distances, points[:, axis]) for axis in range(3)]))
    output, mask = [], []
    for chunk in chunks:
        if output:
            mask.append(False)
        output.extend(chunk)
        mask.extend([True] * (len(chunk) - 1))
    return np.asarray(output), mask


def add_planar_surface_uv(obj):
    if obj.data.uv_layers:
        return
    uv = obj.data.uv_layers.new(name="UVMap")
    for polygon in obj.data.polygons:
        for index in polygon.loop_indices:
            p = obj.data.vertices[obj.data.loops[index].vertex_index].co
            if abs(polygon.normal.z) > 0.5:
                uv.data[index].uv = (p.x / 6, p.y / 6)
            else:
                uv.data[index].uv = ((p.y if abs(polygon.normal.x) > abs(polygon.normal.y) else p.x) / 6,
                                     p.z / 6)


def metal_cylinders(name, records, mat="steel"):
    vertices, faces = [], []
    for centre, axis, radius, depth, sides in records:
        axis = np.asarray(axis, dtype=float)
        axis /= np.linalg.norm(axis)
        tangent = np.cross(axis, [0,0,1] if abs(axis[2]) < .9 else [0,1,0])
        tangent /= np.linalg.norm(tangent)
        other = np.cross(axis, tangent)
        offset = len(vertices)
        for sign in (-1,1):
            for angle in np.arange(sides)*math.tau/sides:
                vertices.append(tuple(np.asarray(centre)+sign*axis*depth/2+radius*(tangent*math.cos(angle)+other*math.sin(angle))))
        faces.extend((offset+i,offset+(i+1)%sides,offset+sides+(i+1)%sides,offset+sides+i) for i in range(sides))
        faces.append(tuple(offset+i for i in reversed(range(sides))))
        faces.append(tuple(offset+sides+i for i in range(sides)))
    if not vertices:return None
    obj=mesh_object(name, vertices, faces, mat)
    if name.startswith("Tubular"):
        for polygon in obj.data.polygons:polygon.use_smooth=len(polygon.vertices)==4
        obj.data.set_sharp_from_angle(angle=.7)
    return obj


def surrounding_roads(bounds, level):
    """绘制真实 OSM 周边支路，并在主路走廊内留出让位，避免交叉口重面。"""
    if level==0:return []
    result=[]
    for route in CONTEXT_ROADS.values():
        axis=route["axis"]; width=route["width"]
        mid=(axis[:-1,:2]+axis[1:,:2])/2
        corridor=np.zeros(len(mid),dtype=bool)
        for primary in DEMO_ROUTES.values():
            main=primary["axis"][:,:2]
            if (np.max(mid[:,0])<np.min(main[:,0])-20 or np.min(mid[:,0])>np.max(main[:,0])+20
                    or np.max(mid[:,1])<np.min(main[:,1])-20 or np.min(mid[:,1])>np.max(main[:,1])+20):
                continue
            distance2=np.sum((mid[:,None,:]-main[None,:,:])**2,axis=2)
            corridor|=np.min(distance2,axis=1)<(width/2+primary["width"]/2+.8)**2
        visible=~corridor
        if not np.any(visible):continue
        edge=.14-.015*width/2
        pavement=[(width/2,0),(width/2,edge),(0,.14),(-width/2,edge),(-width/2,0)]
        result.append(sweep(axis,pavement,"OSM secondary road asphalt","asphalt",bounds,mask=visible))
        if level>=2 and width>=5:
            for offset in (-width/2+.22,width/2-.22):
                result.append(sweep(axis,[(offset+.055,.153-.015*abs(offset)),(offset-.055,.153-.015*abs(offset))],
                                    "Secondary road edge paint","white",bounds,mask=visible))
            marked,dashed=marking_path(axis,dash=4,gap=6)
            middle=(marked[:-1,:2]+marked[1:,:2])/2
            exclusion=np.zeros(len(middle),dtype=bool)
            for primary in DEMO_ROUTES.values():
                main=primary["axis"][:,:2]
                distance2=np.sum((middle[:,None,:]-main[None,:,:])**2,axis=2)
                exclusion|=np.min(distance2,axis=1)<(width/2+primary["width"]/2+.8)**2
            result.append(sweep(marked,[(.055,.157),(-.055,.157)],"Secondary road centre paint","yellow",bounds,
                                mask=np.asarray(dashed)&~exclusion))
        if level>=3 and width>=5.5:
            for side in (-1,1):
                section=sorted([(side*(width/2+.02),edge-.01),(side*(width/2+.42),edge-.09)],reverse=True)
                result.append(sweep(axis,section,"Secondary road gravel shoulder","shoulder",bounds,mask=visible))
    return result


def roadside_details(base, route, bounds, level, roadside):
    """补充近景路面磨损、排水、弯道警示和带垂弧的通信杆线。"""
    if level<2:return []
    result=[]; width=route["width"]; distances=along_distance(base)
    rng=np.random.default_rng(910+sum(map(ord,route["id"])))
    if level>=3:
        distance = float(rng.uniform(35, 70))
        while distance < distances[-1]:
            point,tangent,normal=alignment_frame(base,distances,distance)
            index=min(len(base)-1,int(np.searchsorted(distances,distance)))
            if route["kind"][index]=="surface" and rng.random()<.62 and intersects(point,point,bounds):
                # Short, broken hairlines are much less conspicuous than a
                # repeated full-width transverse mark at fixed intervals.
                center=float(rng.uniform(-width*.22,width*.22))
                span=float(rng.uniform(.35,1.25))
                laterals=np.linspace(center-span/2,center+span/2,4)
                crack=[]
                for lateral in laterals:
                    jitter=float(rng.uniform(-.10,.10))
                    xy=point[:2]+normal*lateral+tangent*jitter
                    crack.append([xy[0],xy[1],point[2]+.194-.02*abs(lateral)])
                result.append(sweep(np.asarray(crack),[(-.009,0),(.009,0)],"Asphalt hairline crack","asphalt-crack",bounds))
            distance += float(rng.uniform(68, 118))
        if route["id"]=="mountain":
            surface=[kind=="surface" for kind in route["kind"][:-1]]
            offset=width/2+.72
            ditch=[(offset-.24,-.25),(offset-.24,.015),(offset-.17,.015),(offset-.17,-.13),
                   (offset+.17,-.13),(offset+.17,.015),(offset+.24,.015),(offset+.24,-.25)]
            result.append(sweep(base,ditch,"Open concrete roadside drainage","concrete",bounds,mask=surface,roadside=roadside))
    panels = {}
    posts = []
    for pole, forward, kind in warning_signs(base, width, route["kind"], height):
        if not intersects(pole, pole, bounds, margin=0):
            continue
        posts.append((pole + [0, 0, 1], (0, 0, 1), .045, 2.2, 10))
        for material_name, polygon in sign_mesh(pole, forward, kind):
            vertices, faces = panels.setdefault(material_name, ([], []))
            faces.append(tuple(range(len(vertices), len(vertices) + len(polygon))))
            vertices.extend(polygon)
    for material_name, (vertices, faces) in panels.items():
        result.append(mesh_object("Warning signs", vertices, faces, material_name))
    if posts:
        result.append(metal_cylinders("Warning sign posts", posts))
    # 杆线只经过露天且切填方较小的路段，避免穿过隧道和高架结构。
    poles=[]; arms=[]; insulators=[]; wire_anchors=[]
    for distance in np.arange(12,distances[-1],58):
        point,tangent,normal=alignment_frame(base,distances,distance)
        index=min(len(base)-1,int(np.searchsorted(distances,distance)))
        if route["kind"][index]!="surface":continue
        xy=point[:2]+normal*(width/2+4.4); ground=float(height(*xy))
        if abs(ground-point[2])>5.5:continue
        if intersects([*xy,ground],[*xy,ground],bounds):
            poles.append(((xy[0],xy[1],ground+3.35),(0,0,1),.105,6.7,12))
            arms.append(((xy[0],xy[1],ground+6.18),(1.35,.11,.11),normal,tangent))
            for offset in (-.48,0,.48):
                p=np.array([xy[0],xy[1],ground+6.36])+np.array([normal[0]*offset,normal[1]*offset,0])
                insulators.append((tuple(p),(0,0,1),.045,.20,10))
        wire_anchors.append((distance,xy,ground,normal))
    if poles:result.append(metal_cylinders("Roadside utility poles",poles,"concrete"))
    if arms:result.append(oriented_boxes("Utility pole cross arms",arms,"pole"))
    if insulators:result.append(metal_cylinders("Ceramic utility insulators",insulators,"white"))
    for a,b in zip(wire_anchors,wire_anchors[1:]):
        if b[0]-a[0]>75:continue
        middle_index=min(len(base)-1,int(np.searchsorted(distances,(a[0]+b[0])/2)))
        if route["kind"][middle_index]!="surface":continue
        for offset in (-.48,0,.48):
            points=[]
            for t in np.linspace(0,1,10):
                xy=(1-t)*a[1]+t*b[1]+((1-t)*a[3]+t*b[3])*offset
                z=(1-t)*(a[2]+6.36)+t*(b[2]+6.36)-.42*math.sin(math.pi*t)
                points.append([xy[0],xy[1],z])
            result.append(sweep(np.asarray(points),[(-.016,0),(0,.016),(.016,0),(0,-.016)],
                                "Sagging roadside utility wire","cable",bounds,capped=True))
    return result


def roads(bounds, level=3):
    result = []
    for route_id, route in DEMO_ROUTES.items():
        source = route["axis"]
        width = route["width"]
        bases = []
        if route_id == "highway" and route.get("dualBore", True):
            ns = normals(source)
            for sign in (-1, 1):
                base = source.copy()
                base[:, :2] += ns * (7.2 * sign)
                bases.append(base)
        else:
            bases.append(source)
        for base in bases:
            ns = normals(base)
            rails = {}
            for side in (-1, 1):
                rail = base.copy()
                rail[:, :2] += ns * side * (width / 2 + .22)
                axis, stations = smooth_guardrail(base, rail)
                changed = np.any(rail != axis, axis=1)
                directions = np.where(changed[:, None], normals(axis), ns)
                rails[side] = (axis, stations, directions, changed)

            def roadside(lateral, vertical):
                return roadside_line(base, ns, rails, width / 2, lateral, vertical)

            edge_height = 0.18 - 0.02 * width / 2
            pavement = [(width / 2, 0), (width / 2, edge_height), (0, 0.18),
                        (-width / 2, edge_height), (-width / 2, 0)]
            if route_id == "highway" or route.get("portalIndices"):
                tunnel_mask = [kind == "tunnel" for kind in route["kind"][:-1]]
                result.append(sweep(base, pavement, "Tunnel illuminated asphalt", "tunnel-asphalt", bounds, mask=tunnel_mask))
                result.append(sweep(base, pavement, route_id + " asphalt", "asphalt", bounds,
                                    mask=[not v for v in tunnel_mask], roadside=roadside))
            else:
                result.append(sweep(base, pavement, route_id + " asphalt", "asphalt", bounds, roadside=roadside))
            for offset in (-width / 2 + 0.3, width / 2 - 0.3):
                result.append(sweep(base, [(offset + 0.075, 0.191 - 0.02 * abs(offset + 0.075)),
                                          (offset - 0.075, 0.191 - 0.02 * abs(offset - 0.075))],
                                    "Edge markings", "white", bounds, roadside=roadside))
            marked, dashed = marking_path(base)
            result.append(sweep(marked, [(0.065, 0.194), (-0.065, 0.194)], "Lane markings",
                                "white" if route.get("dualBore", True) and route_id == "highway" else "yellow", bounds, mask=dashed))
            for side in (-1, 1):
                section = sorted([(side * (width / 2 + 0.025), edge_height - 0.015),
                                  (side * (width / 2 + 0.65), edge_height - 0.13)], reverse=True)
                surface_mask = [kind == "surface" for kind in route["kind"][:-1]]
                result.append(sweep(base, section, "Gravel shoulder", "shoulder", bounds, mask=surface_mask, roadside=roadside))
            for side in (-1, 1):
                offset = side * (width / 2 + 0.22)
                front = [(offset + side*d, z) for d,z in ((0,.58),(.015,.61),(.065,.66),(.065,.69),(.015,.74),(.065,.79),(.065,.82),(.015,.87),(0,.90))]
                section = front + [(x+side*.003,z) for x,z in reversed(front)]
                result.append(sweep(base, section, "Corrugated W-beam guardrail", "steel", bounds,
                                    capped=True, roadside=roadside))
            if route_id == "highway":
                bridge_mask = [kind == "bridge" for kind in route["kind"][:-1]]
                deck = [(-width / 2, -1.4), (width / 2, -1.4), (width / 2, -0.05), (-width / 2, -0.05), (-width / 2, -1.4)]
                result.append(sweep(base, deck, "Bridge concrete deck", "concrete", bounds, mask=bridge_mask))
            # 补充切填方支撑面，封闭陡坡处道路与地形之间的空隙。
            for side in (-1, 1):
                verts, faces = [], []
                edge = roadside(side * width / 2, 0)
                for i in range(len(base) - 1):
                    if not intersects(base[i], base[i + 1], bounds):
                        continue
                    if route["kind"][i] in ("tunnel", "bridge"):
                        continue
                    indices = []
                    for j in (i, i + 1):
                        p = edge[j, :2]
                        top = edge[j, 2]
                        bottom = min(top - 0.8, float(height(*p)) - 0.5)
                        indices.extend([len(verts), len(verts) + 1])
                        verts.extend([(p[0], p[1], top), (p[0], p[1], bottom)])
                    face = (indices[0], indices[1], indices[3], indices[2])
                    faces.append(face if side < 0 else tuple(reversed(face)))
                if faces:
                    result.append(mesh_object("Road retaining wall", verts, faces, "concrete"))
            supports = []
            rail_posts = []
            rail_bolts = []
            rail_blockouts = []
            rail_joints = []
            reflectors = []
            red_reflectors = []
            distances = along_distance(base)
            post_distances = np.arange(0, distances[-1] + 0.01, 4.0)
            for distance in post_distances:
                i = min(len(base) - 1, int(np.searchsorted(distances, distance)))
                p = np.array([np.interp(distance, distances, base[:, axis]) for axis in range(3)])
                if not intersects(p, p, bounds):
                    continue
                clearance = p[2] - float(height(p[0], p[1]))
                if (route_id == "highway" and route["kind"][i] == "bridge" and clearance > 8
                        and distance % 32 < 0.1):
                    supports.append(((p[0], p[1], p[2] - clearance / 2), (1.8, 2.4, clearance)))
                for side in (-1, 1):
                    rail, stations, directions, changed = rails[side]
                    normal = np.array([np.interp(distance, stations, col) for col in directions.T])
                    normal /= max(np.linalg.norm(normal), 1e-8)
                    if np.interp(distance, stations, changed):
                        anchor = np.array([np.interp(distance, stations, col) for col in rail.T])
                        xy, z_rail = anchor[:2], anchor[2]
                        foot = min(z_rail, float(height(*xy)) - .02)
                    else:
                        xy = p[:2] + normal * side * (width / 2 + 0.22)
                        foot = z_rail = p[2]
                    top = z_rail + .9
                    rail_posts.append(((xy[0], xy[1], (foot + top) / 2), (0,0,1), .07, top - foot, 12 if level >= 2 else 8))
                    tangent=np.array([-normal[1],normal[0]])
                    if level>=2:
                        rail_blockouts.append(((xy[0]+normal[0]*side*.075,xy[1]+normal[1]*side*.075,z_rail+.69),
                                               (.15,.16,.30),normal,tangent))
                        rail_blockouts.append(((xy[0],xy[1],foot+.035),(.24,.20,.035),normal,tangent))
                        if distance%12<.1:
                            rail_joints.append(((xy[0]-normal[0]*side*.01,xy[1]-normal[1]*side*.01,z_rail+.735),
                                                (.16,.34,.23),normal,tangent))
                    if level >= 2:
                        for z in (.665,.81):
                            head=xy-normal*side*.006
                            axis=(-normal[0]*side,-normal[1]*side,0)
                            rail_bolts.append(((head[0],head[1],z_rail+z),axis,.022,.004,12))
                            head=xy-normal*side*.012
                            rail_bolts.append(((head[0],head[1],z_rail+z),axis,.014,.014,6))
                        if distance % 16 < .1:
                            head=xy-normal*side*.035
                            target=red_reflectors if side<0 else reflectors
                            target.append(((head[0],head[1],z_rail+.88),(.055,.035,.14)))
            if supports:
                result.append(boxes("Bridge piers", supports, "concrete"))
            if rail_posts:
                result.append(metal_cylinders("Tubular guardrail posts", rail_posts))
            if rail_blockouts:
                result.append(oriented_boxes("Guardrail blockouts and base plates",rail_blockouts,"steel"))
            if rail_joints:
                result.append(oriented_boxes("Guardrail overlapping joint plates",rail_joints,"steel"))
            if rail_bolts:
                result.append(metal_cylinders("Hex bolts and washers", rail_bolts))
            if reflectors:
                result.append(boxes("Guardrail white reflector plates", reflectors, "white"))
            if red_reflectors:
                result.append(boxes("Guardrail red reflector plates",red_reflectors,"reflector-red"))
            result.extend(roadside_details(base,route,bounds,level,roadside))
        if route.get("portalIndices"):
            a, b = route["portalIndices"]
            for base in bases:
                tunnel = base[a:b + 1]
                # 内壁拱面两端开放，背面保留岩石材质。
                section = arch(5.75 if route.get("dualBore", True) else 4.7, floor=-0.9)
                result.append(sweep(tunnel, section, "Open tunnel lining", "tunnel", bounds))
                lamps = []
                for p in tunnel[::16]:
                    if intersects(p, p, bounds):
                        lamp_height=7.5 if route.get("dualBore",True) else 6.4
                        lamps.append(((p[0], p[1], p[2] + lamp_height), (1.5, 0.45, 0.08)))
                if lamps:
                    result.append(boxes("Tunnel light fixtures", lamps, "lamp"))
    result.extend(surrounding_roads(bounds,level))
    objects = [obj for obj in result if obj]
    for obj in objects:
        add_planar_surface_uv(obj)
    clip_objects_to_tile(objects, bounds)
    return [obj for obj in objects if len(obj.data.polygons)]


def merge_static_materials(objects):
    """按材质合并静态设施，减少绘制调用。"""
    groups = {}
    result = []
    for obj in objects:
        if obj.type != "MESH" or obj.parent is not None:
            result.append(obj)
            continue
        key = tuple(mat.name if mat else "" for mat in obj.data.materials)
        groups.setdefault(key, []).append(obj)
    for group in groups.values():
        if len(group) > 1:
            bpy.ops.object.select_all(action="DESELECT")
            for obj in group:
                obj.hide_set(False)
                obj.select_set(True)
            bpy.context.view_layer.objects.active = group[0]
            bpy.ops.object.join()
        result.append(group[0])
    return result


def save_glb(objects, destination, temp):
    # GLB 引用共享外部纹理，避免每块重复嵌入卫星图。
    # 先导出 glTF，再将缓冲区打包为 GLB。
    intermediate = temp / "tile.gltf"
    bpy.ops.object.select_all(action="DESELECT")
    for obj in objects:
        obj.hide_set(False)
        obj.select_set(True)
    bpy.context.view_layer.objects.active = objects[0]
    bpy.ops.export_scene.gltf(filepath=str(intermediate), export_format="GLTF_SEPARATE", use_selection=True,
                              export_apply=True, export_yup=True, export_normals=True, export_texcoords=True,
                              export_draco_mesh_compression_enable=True, export_draco_mesh_compression_level=6,
                              export_draco_position_quantization=20, export_draco_normal_quantization=14,
                              export_draco_texcoord_quantization=18,
                              export_gpu_instances=False,
                              export_materials="EXPORT", export_cameras=False, export_lights=False)
    data = json.loads(intermediate.read_text())
    bake_tunnel_materials(data)
    if len(data.get("buffers", [])) != 1:
        raise RuntimeError("Expected one exported glTF buffer")
    buffer = (temp / data["buffers"][0].pop("uri")).read_bytes()
    for image in data.get("images", []):
        if "uri" in image:
            source_path = temp / image["uri"]
            texture_dir = OUTPUT / "models/textures"
            texture_dir.mkdir(parents=True, exist_ok=True)
            target = texture_dir / source_path.name
            if target.name not in EXPORTED_TEXTURES:
                shutil.copyfile(source_path, target)
                EXPORTED_TEXTURES.add(target.name)
            image["uri"] = "../textures/" + target.name
    packed_json = json.dumps(data, separators=(",", ":")).encode()
    packed_json += b" " * ((-len(packed_json)) % 4)
    buffer += b"\x00" * ((-len(buffer)) % 4)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(struct.pack("<III", 0x46546C67, 2, 12 + 8 + len(packed_json) + 8 + len(buffer))
                            + struct.pack("<II", len(packed_json), 0x4E4F534A) + packed_json
                            + struct.pack("<II", len(buffer), 0x004E4942) + buffer)


def enu_transform(origin):
    lon, lat, h = math.radians(origin[0]), math.radians(origin[1]), origin[2]
    a, e2 = 6378137.0, 6.69437999014e-3
    n = a / math.sqrt(1 - e2 * math.sin(lat) ** 2)
    tx, ty, tz = ((n + h) * math.cos(lat) * math.cos(lon), (n + h) * math.cos(lat) * math.sin(lon),
                  (n * (1 - e2) + h) * math.sin(lat))
    return [-math.sin(lon), math.cos(lon), 0, 0,
            -math.sin(lat) * math.cos(lon), -math.sin(lat) * math.sin(lon), math.cos(lat), 0,
            math.cos(lat) * math.cos(lon), math.cos(lat) * math.sin(lon), math.sin(lat), 0,
            tx, ty, tz, 1]


def route_json(route, tiles):
    points = route["points"]
    distances = np.r_[0, np.cumsum(np.linalg.norm(np.diff(points, axis=0), axis=1))]
    output_points = []
    for i, (point, distance) in enumerate(zip(points, distances)):
        speed = route["speedKph"]
        if route["id"] == "mountain" and 0 < i < len(points) - 1:
            a, b = points[i, :2] - points[i - 1, :2], points[i + 1, :2] - points[i, :2]
            angle = math.acos(np.clip(np.dot(a, b) / max(np.linalg.norm(a) * np.linalg.norm(b), 1e-8), -1, 1))
            speed = 18 if angle > 0.05 else 30
        output_points.append({"distance": round(float(distance), 3), "x": round(float(point[0]), 3),
                              "y": round(float(point[1]), 3), "z": round(float(point[2]), 3),
                              "kind": route["kind"][i], "speedKph": speed})
    chunks = []
    for start in np.arange(0, distances[-1], 250):
        selection = points[(distances >= max(0, start - 40)) & (distances <= min(distances[-1], start + 300))]
        uris = []
        for tile in tiles:
            if any(intersects(point, point, tile["bounds"], margin=80) for point in selection):
                uris.append("models/tiles/" + tile["name"])
        chunks.append({"start": round(float(start), 2), "end": round(float(min(start + 250, distances[-1])), 2),
                       "uris": sorted(set(uris))})
    return {"id": route["id"], "name": route["name"], "length": round(float(distances[-1]), 3),
            "speedKph": route["speedKph"], "points": output_points, "prefetch": chunks,
            "sourceFeatureIds": route.get("sourceFeatureIds"), "heightSource": "Shared DEM; approximate road elevation"}


def cleanup(objects):
    for obj in objects:
        mesh = obj.data
        bpy.data.objects.remove(obj, do_unlink=True)
        if mesh is not None and mesh.users == 0:
            bpy.data.meshes.remove(mesh)


def validate_driving_clearance(terrain, bounds):
    """检查车辆前向通行及整幅路面上方净空。"""
    bvh = BVHTree.FromObject(terrain, bpy.context.evaluated_depsgraph_get())
    checked = overhead_checked = 0
    for route in DEMO_ROUTES.values():
        for index, (a, b) in enumerate(zip(route["points"], route["points"][1:])):
            if not intersects(a, b, bounds, margin=0):
                continue
            eye = Vector((a[0], a[1], a[2] + 1.6))
            next_eye = Vector((b[0], b[1], b[2] + 1.6))
            delta = next_eye - eye
            hit = bvh.ray_cast(eye, delta.normalized(), delta.length)
            if hit[0] is not None:
                bpy.ops.wm.save_as_mainfile(filepath="/private/tmp/road-realism-candidate/clearance-failure.blend")
                polygon = terrain.data.polygons[hit[2]]
                raise RuntimeError(f"Terrain blocks {route['id']} eye-level segment {index} in {bounds}; "
                                   f"eye={tuple(eye)}, next={tuple(next_eye)}, hit={tuple(hit[0])}, normal={tuple(hit[1])}, "
                                   f"material={polygon.material_index}, vertices={[tuple(terrain.data.vertices[i].co) for i in polygon.vertices]}")
            checked += 1
        ns = normals(route["axis"])
        for index, point in enumerate(route["axis"]):
            for lateral in np.linspace(-route["width"] / 2 + .35, route["width"] / 2 - .35, 5):
                x, y = point[:2] + ns[index] * lateral
                if not (bounds[0] + .001 < x < bounds[2] - .001
                        and bounds[1] + .001 < y < bounds[3] - .001):
                    continue
                base = Vector((float(x), float(y), float(point[2]) + .25))
                # 隧道顶面需保留乘用车净空。
                # 普通道路切坡需保持整幅路面上方开放。
                clearance = 3.2 if route["kind"][index] == "tunnel" else 4.5
                hit = bvh.ray_cast(base, Vector((0, 0, 1)), clearance)
                if hit[0] is not None:
                    raise RuntimeError(f"Terrain overhangs {route['id']} road section {index}, "
                                       f"lateral={lateral:.2f}m, height={hit[0].z - point[2]:.2f}m in {bounds}")
                overhead_checked += 1
    bm = bmesh.new()
    bm.from_mesh(terrain.data)
    invalid_edges = [edge for edge in bm.edges if not edge.is_manifold]
    non_manifold = len(invalid_edges)
    diagnostic = [{"length": round(edge.calc_length(), 5), "faces": len(edge.link_faces),
                   "vertices": [list(vertex.co) for vertex in edge.verts]} for edge in invalid_edges[:8]]
    bm.free()
    if non_manifold:
        raise RuntimeError(f"Terrain CSG contains {non_manifold} non-manifold edges in {bounds}: {diagnostic}")
    return {"segmentsChecked": checked, "overheadChecks": overhead_checked}


def generate(args, temp):
    global SOURCE, OUTPUT, DEM_X, DEM_Y, DEM_Z, TEXTURE, SHARED_TEXTURES, DETAIL_SOURCE, CONTEXT_ROADS
    SOURCE, OUTPUT = args.source.resolve(), args.output.resolve()
    DETAIL_SOURCE = args.detail_source.resolve() if args.detail_source else None
    data = np.load(SOURCE)
    DEM_X, DEM_Y, DEM_Z = data["x"].astype(float), data["y"].astype(float), data["z"].astype(float)
    if DEM_Z.shape != (len(DEM_Y), len(DEM_X)) or not np.all(np.isfinite(DEM_Z)):
        raise RuntimeError("Invalid DEM axes, shape or non-finite heights")
    if min(DEM_X) > -3000 or max(DEM_X) < 3000 or min(DEM_Y) > -3000 or max(DEM_Y) < 3000:
        raise RuntimeError("DEM must cover the full 6km core")
    if not 0 <= args.max_level < len(MODEL_ERRORS) or not 0 <= args.vegetation_max_level < len(VEGETATION_LEVELS):
        raise ValueError("Unsupported model or vegetation detail level")
    models = OUTPUT / "models"
    for name in ("tiles", "surface-tiles", "vegetation-tiles", "textures"):
        directory = models / name
        if directory.exists():
            shutil.rmtree(directory)
    (models / "vegetation-tileset.json").unlink(missing_ok=True)
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)
    setup_materials(args.texture)
    if args.actual_routes:
        actual=json.loads(args.actual_routes.read_text())
        for route in actual["routes"]:
            for field in ("axis", "points", "ground"):
                route[field]=np.asarray(route[field],dtype=float)
            DEMO_ROUTES[route["id"]]=route
        for route in actual.get("contextRoads",[]):
            # 盘山线 59% 左弯没有建模路口，支路 303 会在连续护栏外形成断头路。
            if route.get("sourceFeatureIds") == [303]:
                continue
            route["axis"]=np.asarray(route["axis"],dtype=float)
            CONTEXT_ROADS[route["id"]]=route
        global PORTAL_INTERVAL
        PORTAL_INTERVAL=next((tuple(r["portalIndices"]) for r in DEMO_ROUTES.values() if r.get("portalIndices")),(0,0))
    else:
        DEMO_ROUTES["highway"] = make_highway()
        DEMO_ROUTES["mountain"] = make_mountain()
    foliage = {}
    if args.vegetation_source:
        setup_vegetation(args.vegetation_source)
        foliage["prototypeTriangles"] = build_vegetation_lods()
        foliage.update(export_vegetation(args.vegetation_max_level, temp / "vegetation"))
    cutters = build_cutters()
    print("ROUTES", json.dumps({key: {"points": len(value["points"]), "portalIndices": value.get("portalIndices"),
                                    "heights": [float(np.min(value["axis"][:, 2])), float(np.max(value["axis"][:, 2]))]}
                                for key, value in DEMO_ROUTES.items()}), flush=True)
    tiles = []
    clearance_checks = []
    started = time.time()

    def tile(level, x, y):
        size = 6000 / 2 ** level
        xmin, ymin = -3000 + x * size, -3000 + y * size
        bounds = [xmin, ymin, xmin + size, ymin + size]
        name = f"{level}-{x}-{y}.glb"
        # 地表和岩壁分别加载，可能选择不同细节层级。
        # 各层必须保持相同的 DEM 和切割几何。
        # 否则父级地表会悬在子级岩壁上方。
        spacing = 30
        terrain = terrain_mesh(bounds, spacing)
        for cutter in cutters:
            if args.skip_booleans:
                break
            box = [cutter.matrix_world @ Vector(corner) for corner in cutter.bound_box]
            if max(p.x for p in box) < xmin or min(p.x for p in box) > xmin + size:
                continue
            if max(p.y for p in box) < ymin or min(p.y for p in box) > ymin + size:
                continue
            apply_difference(terrain, cutter)
        if not args.skip_booleans:
            repair_boolean_mesh(terrain)
            clearance_checks.append({"tile": name, **validate_driving_clearance(terrain, bounds)})
        surface_objects, rock = separate_ground_surface(terrain, bounds, 2 if level == 0 else 4)
        objs = merge_static_materials(([rock] if rock else []) + roads(bounds, level))
        save_glb(objs, models / "tiles" / name, temp)
        save_glb(surface_objects, models / "surface-tiles" / name, temp)
        if level == 0 and args.preview:
            bpy.ops.wm.save_as_mainfile(filepath=str(SOURCE.parent / "road-preview.blend"))
        print(f"TILE {name}: {len(terrain.data.polygons)} terrain faces, {(models / 'tiles' / name).stat().st_size:,} bytes, elapsed {time.time() - started:.1f}s", flush=True)
        boxes = [model_bounds(objects, []) for objects in (objs, surface_objects)]
        cleanup(objs + surface_objects + [terrain])
        if level == args.max_level:
            tiles.append({"name": name, "bounds": bounds})
        children = []
        if level < args.max_level:
            children = [tile(level + 1, 2 * x + dx, 2 * y + dy) for dy in (0, 1) for dx in (0, 1)]
        result = []
        for i, (directory, errors) in enumerate((("tiles", MODEL_ERRORS), ("surface-tiles", SURFACE_ERRORS))):
            descendants = [pair[i] for pair in children]
            content_box = boxes[i]
            node = {"boundingVolume": model_bounds([], [{"boundingVolume": content_box}, *descendants]),
                    "geometricError": errors[level] if descendants else 0, "refine": "REPLACE",
                    "content": {"uri": f"{directory}/{name}", "boundingVolume": content_box}}
            if descendants:
                node["children"] = descendants
            result.append(node)
        return result

    for filename, root in zip(("tileset.json", "surface-tileset.json"), tile(0, 0, 0)):
        root["transform"] = enu_transform(ORIGIN)
        tileset = {"asset": {"version": "1.1", "generator": "Blender / Copernicus DEM road demonstration"},
                   "geometricError": 320, "root": root}
        (models / filename).write_text(json.dumps(tileset, separators=(",", ":")))
    print("PRUNED_TEXTURES", json.dumps(prune_unused_textures(models)), flush=True)
    optimize_textures(models)
    SHARED_TEXTURES = ["models/textures/" + path.name for path in sorted((models / "textures").iterdir())]
    TEXTURE = next((uri for uri in SHARED_TEXTURES if Path(uri).stem == "satellite"), None)
    (OUTPUT / "routes").mkdir(parents=True, exist_ok=True)
    for route in DEMO_ROUTES.values():
        (OUTPUT / "routes" / (route["id"] + ".json")).write_text(json.dumps(route_json(route, tiles), ensure_ascii=False, separators=(",", ":")))
    total = sum(path.stat().st_size for path in (OUTPUT / "models").rglob("*") if path.is_file())
    metadata = {"origin": ORIGIN, "coreBounds": [-3000, -3000, 3000, 3000], "sourceGridMeters": 30,
                "terrain": "Copernicus GLO-30, EGM2008 corrected to WGS84 ellipsoid then ENU",
                "roads": "OpenStreetMap source centerlines; road elevations estimated from shared DEM" if args.actual_routes else "Demonstration alignments derived from terrain; not surveyed existing roads",
                "tileCount": sum(4 ** level for level in range(args.max_level + 1)), "modelBytes": total,
                "lodCellMeters": [6000 / 2 ** level for level in range(args.max_level + 1)],
                "actualTunnelVoids": not args.skip_booleans,
                "interiorLighting": "KHR_materials_unlit with baked local ambient/AO textures",
                "clearanceChecks": clearance_checks,
                "tunnelPortalIndices": list(PORTAL_INTERVAL), "sharedTexture": TEXTURE, "sharedTextures": SHARED_TEXTURES,
                "axisConvention": "Blender Z-up -> glTF Y-up once; tileset transform is ENU only",
                "surfaceDetail": "Poly Haven CC0 photo PBR; neutralized metal micrograin; corrugated W-beam, tubular posts, hex bolts and washers" if DETAIL_SOURCE else "Shared metre-scale albedo, tangent normal and roughness textures",
                "geometryCompression": "KHR_draco_mesh_compression, 20-bit positions, locally hosted Cesium decoder",
                "groundImagery": "Separate surface tileset, 2x2 root and 4x4 child primitives for streamed imagery draping",
                "vegetation": {"instances":len(VEGETATION_POINTS),"source":"Poly Haven CC0 fir_sapling_medium/shrub_02/grass_medium_02; estimated roadside placement" if args.vegetation_source and (args.vegetation_source/"fir_sapling_medium").exists() else "Poly Haven CC0 trees, shrubs and grass; estimated roadside placement","instancing":"EXT_mesh_gpu_instancing","placementSafety":VEGETATION_SAFETY, **foliage},
                "roadGeometry": "5m horizontal sampling, constrained vertical curves, 2% crown, worn metric paint, asphalt cracks, 4m guardrail posts with blockouts, joints and red/white reflectors",
                "surroundingRoads": {"count":len(CONTEXT_ROADS),"source":"OpenStreetMap secondary/tertiary/minor road centerlines; shared DEM draping","details":"Real surrounding alignments, LOD-aware asphalt, shoulders and lane paint"},
                "roadsideEnvironment": "Open drainage, curved-road warning boards, utility poles with sagging wires, varied multi-row tree and shrub belts",
                "terrainLodGridMeters": [30] * (args.max_level + 1),
                "tileSeams": "Identical 30m DEM/cut geometry across LODs; shared gradient normals and exact plane clipping"}
    (OUTPUT / "models/metadata.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2))
    if total > 120 * 1024 * 1024:
        raise RuntimeError(f"Models exceed 120 MiB budget: {total}")
    manifest_path = OUTPUT / "manifest.json"
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text())
        if foliage:
            manifest["vegetationModels"] = {"url": "models/vegetation-tileset.json"}
        else:
            manifest.pop("vegetationModels", None)
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
    print("COMPLETE", json.dumps(metadata), flush=True)


def main():
    with tempfile.TemporaryDirectory(prefix="wulong-models-") as temp:
        generate(arguments(), Path(temp))


if __name__ == "__main__":
    main()
