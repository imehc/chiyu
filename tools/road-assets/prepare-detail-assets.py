#!/usr/bin/env python3
"""缓存道路使用的 CC0 实拍 PBR 材质。"""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
from PIL import Image, ImageFilter, ImageChops
from model_materials import weather_asphalt_albedo

SURFACES = {"asphalt": "clean_asphalt", "steel": "metal_plate_02",
            "concrete": "concrete_wall_007", "rock": "rock_boulder_dry"}


def download(url, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        subprocess.run(["curl", "--fail", "--location", "--silent", "--show-error",
                        "--max-time", "90", url, "--output", str(path)], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("/private/tmp/road-detail-source"))
    parser.add_argument("--vegetation-output", type=Path)
    args = parser.parse_args()
    sources = []
    for surface, asset in SURFACES.items():
        metadata = args.output / "cache" / f"{asset}.json"
        download(f"https://api.polyhaven.com/files/{asset}", metadata)
        data = json.loads(metadata.read_text())
        for suffix, channel in (("albedo", "Diffuse"), ("normal", "nor_gl"), ("roughness", "Rough")):
            entry = data[channel]["2k"]["jpg"]
            original = args.output / "cache" / Path(entry["url"]).name
            download(entry["url"], original)
            assert hashlib.md5(original.read_bytes()).hexdigest() == entry["md5"]
            image = Image.open(original).convert("RGB")
            if surface == "steel" and suffix == "albedo":
                # 保留实拍微粒，去除大尺度锈迹。
                # 避免把板材接缝重复铺到镀锌护栏上。
                gray = image.convert("L")
                detail = ImageChops.subtract(gray, gray.filter(ImageFilter.GaussianBlur(20)), scale=1, offset=128)
                gray = detail.point(lambda p: max(0, min(255, 170+(p-128)*.5)))
                image = Image.merge("RGB", (gray,gray,gray))
            elif surface == "steel" and suffix == "roughness":
                gray = image.convert("L").point(lambda p: int(80+p*.22))
                image = Image.merge("RGB", (gray,gray,gray))
            target = args.output / f"{surface}-{suffix}.jpg"
            if surface == "asphalt" and suffix == "albedo":
                weather_asphalt_albedo(original, target)
            else:
                image.save(target, quality=92, subsampling=0)
            sources.append({"surface": surface, "channel": suffix, "asset": asset,
                            "url": entry["url"], "license": "CC0", "resolution": list(image.size)})
    (args.output / "SOURCE.json").write_text(json.dumps(sources, indent=2))
    for asset, alpha_channel in (("fir_sapling_medium", "twigs_alpha"), ("shrub_02", "Alpha"),
                                 ("grass_medium_02", "Alpha")) if args.vegetation_output else ():
        metadata = args.output / "cache" / f"{asset}.json"
        download(f"https://api.polyhaven.com/files/{asset}", metadata)
        data = json.loads(metadata.read_text())
        entry = data["gltf"]["1k"]["gltf"]
        root = args.vegetation_output / asset
        model = root / f"{asset}_1k.gltf"
        download(entry["url"], model)
        for relative, item in entry["include"].items():
            target = root / relative
            download(item["url"], target)
            assert hashlib.md5(target.read_bytes()).hexdigest() == item["md5"]
        # 当前 glTF 下载包使用 RGB JPEG。将独立遮罩合并到颜色图后才能保留叶片轮廓。
        document = json.loads(model.read_text())
        for material in document["materials"]:
            if material.get("alphaMode") not in ("MASK", "BLEND"):
                continue
            texture = material["pbrMetallicRoughness"]["baseColorTexture"]["index"]
            image = document["images"][document["textures"][texture]["source"]]
            color = root / image["uri"]
            if "A" in Image.open(color).getbands():
                continue
            mask = data[alpha_channel]["1k"]["png"]
            alpha = args.output / "cache" / Path(mask["url"]).name
            download(mask["url"], alpha)
            assert hashlib.md5(alpha.read_bytes()).hexdigest() == mask["md5"]
            with Image.open(color) as source, Image.open(alpha) as opacity:
                rgba = source.convert("RGBA")
                rgba.putalpha(opacity.convert("L"))
                target = color.with_suffix(".png")
                rgba.save(target)
            image["uri"] = target.relative_to(root).as_posix()
            if "mimeType" in image:
                image["mimeType"] = "image/png"
        model.write_text(json.dumps(document, indent=2) + "\n")
        (root / "SOURCE.json").write_text(json.dumps({"asset": asset, "license": "CC0", "url": entry["url"]}, indent=2))
    print(json.dumps({"maps": len(sources), "bytes": sum(p.stat().st_size for p in args.output.glob("*.jpg"))}))


if __name__ == "__main__":
    main()
