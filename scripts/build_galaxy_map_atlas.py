"""Build the map texture with Pillow, or verify the checked-in files using --check."""
import argparse
import hashlib
import io
import json
import math
import struct
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "HD2-Galatic_war-Map/assets/planet-icons"


def layout():
    names = sorted(set(json.loads((ROOT / "index.json").read_bytes()).values()))
    sizes = {}
    versions = {}
    signature = hashlib.sha256()
    for name in names:
        if Path(name).name != name or "/" in name or "\\" in name or not name.endswith(".png"):
            raise ValueError(f"Invalid icon filename: {name}")
        source = (ROOT / name).read_bytes()
        if source[:8] != b"\x89PNG\r\n\x1a\n" or source[12:16] != b"IHDR":
            raise ValueError(f"Invalid PNG: {name}")
        sizes[name] = struct.unpack(">II", source[16:24])
        digest = hashlib.sha256(source)
        versions[name] = digest.hexdigest()[:16]
        signature.update(name.encode() + b"\0" + digest.digest())
    if not sizes:
        raise ValueError("Planet icon index is empty")
    cell = max(max(size) for size in sizes.values())
    columns = math.ceil(math.sqrt(len(names)))
    dimensions = (columns * cell, math.ceil(len(names) / columns) * cell)
    regions = {name: [i % columns * cell, i // columns * cell, *sizes[name], versions[name]]
               for i, name in enumerate(names)}
    return dimensions, regions, signature.hexdigest()


def image_name(contents):
    return "planets-" + hashlib.sha256(contents).hexdigest()[:16] + ".png"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    dimensions, regions, signature = layout()
    dest = ROOT / "atlas"
    if args.check:
        manifest = json.loads((dest / "index.json").read_bytes())
        filename = manifest["image"]
        if (Path(filename).name != filename or manifest.get("sources") != signature
                or manifest["icons"] != regions or filename != image_name((dest / filename).read_bytes())):
            raise SystemExit("Stale planet atlas. Run python scripts/build_galaxy_map_atlas.py")
        print(f"Verified {len(regions)} planet textures.")
        return

    from PIL import Image

    texture = Image.new("RGBA", dimensions)
    for name, (x, y, _, _, _) in regions.items():
        with Image.open(ROOT / name) as icon:
            texture.paste(icon.convert("RGBA"), (x, y))

    encoded = io.BytesIO()
    texture.save(encoded, "PNG", optimize=True)
    contents = encoded.getvalue()
    filename = image_name(contents)
    dest.mkdir(exist_ok=True)
    (dest / filename).write_bytes(contents)
    manifest = {"image": filename, "icons": regions, "sources": signature}
    (dest / "index.json").write_bytes((json.dumps(manifest, separators=(",", ":")) + "\n").encode())
    print(f"{len(regions)} icons, {texture.width}x{texture.height}, {len(contents):,} bytes")


if __name__ == "__main__":
    main()
