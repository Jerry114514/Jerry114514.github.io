"""Build the map (default) or war homepage (--home) font from bundled Source Han Sans."""

import argparse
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


HOME_SOURCES = [
    "index.html", "css/home.css", "js/planet-card-effects.js", "js/mo-announce.js",
    "js/forecast.js", "js/regions.js", "js/ownership-changes.js", "js/boot-splash.js",
    "tables/starmap.json", "tables/planet_regions_zh.json", "tables/hd2_variables.json",
    "tables/effect_id_cn.json", "data/campaign_zh.json", "data/reward_types.json",
    "data/translated/official_texts.json", "data.json",
]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", action="store_true", help="Build war-home-text.woff only")
    args = parser.parse_args()
    output = MAP / "assets/fonts/war-home-text.woff" if args.home else OUTPUT
    characters = set(range(0x20, 0x7F))
    for path in (HOME_SOURCES if args.home else TEXT_SOURCES):
        characters.update(map(ord, (MAP / path).read_text(encoding="utf-8-sig")))
    options = subset.Options()
    options.name_IDs = ["*"]  # Retain the original copyright and license metadata.
    font = TTFont(SOURCE, recalcTimestamp=False)
    selection = subset.Subsetter(options=options)
    selection.populate(unicodes=characters)
    selection.subset(font)
    font.flavor = "woff"
    output.parent.mkdir(parents=True, exist_ok=True)
    font.save(output)


if __name__ == "__main__":
    main()
