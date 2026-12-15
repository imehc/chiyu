"""生成 glTF 材质和隧道烘焙贴图，不依赖 Blender。"""
import json
import math
from pathlib import Path
import random
import struct
import zlib

import numpy as np


TUNNEL_MATERIALS = {"tunnel", "tunnel-asphalt"}


def weather_asphalt_albedo(source, target, seed=904):
    """Add subtle tileable, multiscale wear without the old sinusoidal rings."""
    from PIL import Image

    source, target = Path(source), Path(target)
    with Image.open(source) as image:
        rgb = np.asarray(image.convert("RGB"), dtype=np.float32) / 255.0
    height, width = rgb.shape[:2]
    rng = np.random.default_rng(seed)
    weather = np.zeros((height, width), dtype=np.float32)

    # Upscale the center of a 3x3 periodic noise field so each octave wraps
    # seamlessly at the UV tile boundary. The 5–340 px wavelengths read as
    # irregular patch repairs at road scale, not repeating circles or stripes.
    for grid, weight in ((3, 0.58), (8, 0.34), (20, 0.20), (52, 0.12), (128, 0.06)):
        field = rng.normal(size=(grid, grid)).astype(np.float32)
        repeated = np.tile(field, (3, 3))
        image = Image.fromarray(repeated, mode="F")
        enlarged = image.resize((width * 3, height * 3), Image.Resampling.BICUBIC)
        octave = np.array(enlarged.crop((width, height, width * 2, height * 2)), dtype=np.float32)
        octave -= float(octave.mean())
        octave /= max(float(octave.std()), 1e-6)
        weather += octave * weight

    weather /= max(float(weather.std()), 1e-6)
    luminance = rgb.mean(axis=2, keepdims=True)
    rgb = (rgb - luminance) * 1.16 + luminance
    rgb *= np.clip(1.0 + weather[..., None] * 0.027, 0.90, 1.10)
    result = Image.fromarray(np.uint8(np.clip(rgb, 0, 1) * 255), mode="RGB")
    target.parent.mkdir(parents=True, exist_ok=True)
    result.save(target, format="JPEG", quality=92, subsampling=0, optimize=True)
    return target


def prune_unused_textures(models):
    """仅保留导出 GLB 实际引用的纹理。"""
    models = Path(models)
    glbs = list(models.rglob("*.glb"))
    if not glbs:
        raise ValueError("Export models before pruning their textures")
    used = set()
    for path in glbs:
        data = path.read_bytes()
        magic, version, length = struct.unpack_from("<III", data)
        size, kind = struct.unpack_from("<II", data, 12)
        if magic != 0x46546c67 or version != 2 or length != len(data) or kind != 0x4e4f534a:
            raise ValueError(f"Invalid GLB header: {path}")
        document = json.loads(data[20:20 + size])
        for image in document.get("images", []):
            uri = image.get("uri")
            if uri and not uri.startswith("data:"):
                used.add((path.parent / uri).resolve())
    unused = [path for path in (models / "textures").glob("*")
              if path.is_file() and path.suffix.lower() in (".png", ".jpg", ".jpeg")
              and path.resolve() not in used]
    for path in unused:
        path.unlink()
    return [path.name for path in unused]


def bake_tunnel_materials(gltf):
    """隧道使用烘焙颜色贴图，不受室外 PBR 光照影响。"""
    changed = 0
    for material in gltf.get("materials", []):
        if material.get("name") not in TUNNEL_MATERIALS:
            continue
        extensions = material.setdefault("extensions", {})
        extensions["KHR_materials_unlit"] = {}
        extensions.pop("KHR_materials_emissive_strength", None)
        material.pop("emissiveFactor", None)
        material.pop("emissiveTexture", None)
        changed += 1
    if changed:
        used = gltf.setdefault("extensionsUsed", [])
        if "KHR_materials_unlit" not in used:
            used.append("KHR_materials_unlit")
    return changed


def write_asphalt_ambient(destination, size=128):
    """生成带轻微边缘遮蔽的 sRGB 沥青烘焙贴图。"""
    rng = random.Random(481)
    pixels = bytearray()
    for y in range(size):
        pixels.append(0)  # PNG 不使用行过滤。
        for x in range(size):
            u = x / (size - 1)
            ambient = (0.79 + 0.12 * math.sin(math.pi * u)
                       - 0.10 * math.exp(-u * 15) - 0.10 * math.exp(-(1 - u) * 15))
            ambient += rng.gauss(0, 0.018)
            for base in (0.28, 0.30, 0.285):
                pixels.append(round(max(0, min(255, ambient * base * 255))))
            pixels.append(255)
    def chunk(kind, payload):
        return (struct.pack(">I", len(payload)) + kind + payload
                + struct.pack(">I", zlib.crc32(kind + payload) & 0xffffffff))
    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(pixels, 9)) + chunk(b"IEND", b""))
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(png)


def _write_rgb_png(destination, rows, size):
    def chunk(kind, payload):
        return (struct.pack(">I", len(payload)) + kind + payload
                + struct.pack(">I", zlib.crc32(kind + payload) & 0xffffffff))
    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(rows, 9)) + chunk(b"IEND", b""))
    Path(destination).write_bytes(png)


def write_surface_textures(destination, size=256):
    """生成可重复铺设的米制材质贴图。"""
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    for name, bases, roughness in (("asphalt", (82, 86, 86), 0.76),
                                   ("rock", (151, 143, 125), 0.91),
                                   ("gravel", (151, 149, 136), 0.88),
                                   ("concrete", (170, 173, 167), 0.85),
                                   ("white", (218, 215, 199), 0.68),
                                   ("yellow", (220, 169, 38), 0.72)):
        rng = random.Random(1907 + sum(map(ord, name)))
        color, normal, rough = bytearray(), bytearray(), bytearray()
        for y in range(size):
            color.append(0)
            normal.append(0)
            rough.append(0)
            for x in range(size):
                # 使用周期性变化和独立颗粒分布。
                # 贴图沿路线重复时保持连续。
                broad = 4 * math.sin(x * math.tau / size) * math.cos(y * math.tau / size)
                grain = rng.gauss(0, 7 if name == "asphalt" else 11)
                sediment = 8 * math.sin(y * math.tau * 6 / size) if name == "rock" else 0
                for base in bases:
                    color.append(round(max(0, min(255, base + grain + broad + sediment))))
                nx, ny = rng.gauss(0, 0.07), rng.gauss(0, 0.07)
                length = math.sqrt(nx * nx + ny * ny + 1)
                normal.extend(round((component / length * 0.5 + 0.5) * 255) for component in (nx, ny, 1))
                value = round(max(0.55, min(0.98, roughness + grain / 500)) * 255)
                rough.extend((value, value, value))
        for suffix, values in (("albedo", color), ("normal", normal), ("roughness", rough)):
            _write_rgb_png(destination / f"{name}-{suffix}.png", values, size)


def _patch_glb(path, edit):
    """仅重写 GLB 的 JSON，保留二进制数据和访问器偏移。"""
    path = Path(path)
    original = path.read_bytes()
    magic, version, length = struct.unpack_from("<III", original)
    if magic != 0x46546c67 or version != 2 or length != len(original):
        raise ValueError(f"Invalid GLB header: {path}")
    chunks, offset = [], 12
    while offset < len(original):
        size, kind = struct.unpack_from("<II", original, offset)
        end = offset + 8 + size
        if end > len(original):
            raise ValueError(f"Invalid GLB chunk: {path}")
        chunks.append((kind, original[offset + 8:end]))
        offset = end
    if not chunks or chunks[0][0] != 0x4e4f534a:
        raise ValueError(f"Missing GLB JSON: {path}")
    gltf = json.loads(chunks[0][1])
    changed = edit(gltf)
    if not changed:
        return 0
    encoded = json.dumps(gltf, separators=(",", ":")).encode()
    encoded += b" " * ((-len(encoded)) % 4)
    chunks[0] = (0x4e4f534a, encoded)
    body = b"".join(struct.pack("<II", len(data), kind) + data for kind, data in chunks)
    path.write_bytes(struct.pack("<III", magic, version, 12 + len(body)) + body)
    return changed


def patch_glb(path):
    return _patch_glb(path, bake_tunnel_materials)


def rewrite_image_uris(models, renamed):
    """更新 GLB 的外部图片文件名，并保留原有相对路径。"""
    def edit(gltf):
        changed = 0
        for image in gltf.get("images", []):
            uri = image.get("uri", "")
            if uri.startswith("data:"):
                continue
            parent, slash, filename = uri.rpartition("/")
            if filename in renamed:
                name = renamed[filename]
                image["uri"] = parent + slash + name
                if "mimeType" in image:
                    image["mimeType"] = "image/jpeg" if name.lower().endswith((".jpg", ".jpeg")) else "image/png"
                changed += 1
        return changed

    return sum(bool(_patch_glb(path, edit)) for path in Path(models).rglob("*.glb"))


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[2] / "public/road/wulong/models"
    write_asphalt_ambient(root / "textures/tunnel-asphalt-ambient.png")
    counts = [patch_glb(path) for path in sorted((root / "tiles").glob("*.glb"))]
    print(json.dumps({"glbsChecked": len(counts), "glbsUpdated": sum(bool(n) for n in counts),
                      "materialsUpdated": sum(counts)}))
