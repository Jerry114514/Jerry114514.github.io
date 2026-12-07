"""Build the galaxy map's local UI/label font from the bundled Source Han Sans."""

from pathlib import Path

from fontTools import subset
from fontTools.ttLib import TTFont


ROOT = Path(__file__).resolve().parents[1]
MAP = ROOT / "HD2-Galatic_war-Map"
SOURCE = ROOT / "HD2_Wiki/assets/fonts/SourceHanSansCN-Medium.otf"
OUTPUT = MAP / "assets/fonts/galaxy-map-text.woff"
TEXT_SOURCES = [
    "galaxy-map-v2.html",
    "tables/starmap.json",
    "tables/planet_regions_zh.json",
    "js/tactical.js",
    "js/regions.js",
    "js/boot-splash.js",
]


def main():
    characters = set(range(0x20, 0x7F))
    for path in TEXT_SOURCES:
        characters.update(map(ord, (MAP / path).read_text(encoding="utf-8-sig")))
    options = subset.Options()
    options.name_IDs = ["*"]  # Retain the original copyright and license metadata.
    font = TTFont(SOURCE, recalcTimestamp=False)
    selection = subset.Subsetter(options=options)
    selection.populate(unicodes=characters)
    selection.subset(font)
    font.flavor = "woff"
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    font.save(OUTPUT)


if __name__ == "__main__":
    main()
