from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from .paths import bundled_source_root

SPECIAL_SEASON_HERO_MIN_ID = 10_000_000
SPECIAL_SEASON_HERO_NAME = "龙兴之地赛季子弟"

# 网易官方配置表增量补齐（防止旧版导出目录缺失新实装战法/宝物）
SUPPLEMENTAL_HEROES: dict[int, str] = {
    100841: "刘秀",
}

SUPPLEMENTAL_SKILLS: dict[int, str] = {
    200302: "光武中兴",
}

SUPPLEMENTAL_GEARS: dict[int, str] = {
    1124: "粗铁钺",
    1125: "坚铁钺",
    1126: "山君",
    1127: "木栻盘",
    1128: "石栻盘",
    1129: "天问",
    1130: "短匕首",
    1131: "雕纹匕首",
    1132: "镂影",
    1133: "粗铁戟",
    1134: "坚铁戟",
    1135: "奋髯",
}


def _read_jsonl(path: Path):
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                continue


@dataclass(slots=True)
class MappingBundle:
    heroes: dict[int, str] = field(default_factory=dict)
    skills: dict[int, str] = field(default_factory=dict)
    gears: dict[int, str] = field(default_factory=dict)
    features: dict[int, str] = field(default_factory=dict)
    inventory_dir: Path | None = None

    def hero(self, hero_id: int) -> str:
        if hero_id in self.heroes:
            return self.heroes[hero_id]
        if hero_id >= SPECIAL_SEASON_HERO_MIN_ID:
            return SPECIAL_SEASON_HERO_NAME
        if hero_id in SUPPLEMENTAL_HEROES:
            return SUPPLEMENTAL_HEROES[hero_id]
        return f"未知({hero_id})"

    def skill(self, skill_id: int) -> str:
        if not skill_id:
            return ""
        if skill_id in self.skills:
            return self.skills[skill_id]
        if skill_id in SUPPLEMENTAL_SKILLS:
            return SUPPLEMENTAL_SKILLS[skill_id]
        return f"未知({skill_id})"

    def gear(self, gear_id: int) -> str:
        if not gear_id:
            return "无"
        if gear_id in self.gears:
            return self.gears[gear_id]
        if gear_id in SUPPLEMENTAL_GEARS:
            return SUPPLEMENTAL_GEARS[gear_id]
        return f"未知({gear_id})"

    def feature(self, feature_id: int) -> str:
        if not feature_id:
            return ""
        return self.features.get(feature_id, f"未知({feature_id})")


def find_inventory_dir(source_root: Path) -> Path | None:
    root = source_root / "msim" / "data" / "inventory"
    if not root.exists():
        return None
    dirs = sorted((p for p in root.iterdir() if p.is_dir()), key=lambda p: p.name, reverse=True)
    for path in dirs:
        if (path / "cfg_hero_map.jsonl").exists():
            return path
    return None


def load_mappings(source_root: Path | None = None) -> MappingBundle:
    # Static lookup tables are safe to fall back independently of local reports.
    inventory = find_inventory_dir(Path(source_root)) if source_root is not None else None
    if inventory is None:
        inventory = find_inventory_dir(bundled_source_root())
    bundle = MappingBundle(inventory_dir=inventory)

    # Hero skins share heroid. Prefer the canonical row, then a non-default fallback.
    if inventory and (inventory / "cfg_hero_map.jsonl").exists():
        fallback: dict[int, str] = {}
        for row in _read_jsonl(inventory / "cfg_hero_map.jsonl"):
            try:
                hero_id = int(row.get("heroid") or 0)
                row_id = int(row.get("id") or 0)
            except (TypeError, ValueError):
                continue
            name = str(row.get("name") or "").strip()
            if hero_id <= 0 or not name or name in {"默认画像", "默认头像"}:
                continue
            if hero_id == row_id:
                bundle.heroes[hero_id] = name
            fallback.setdefault(hero_id, name)
        for hero_id, name in fallback.items():
            bundle.heroes.setdefault(hero_id, name)

    if inventory and (inventory / "cfg_skill_map.jsonl").exists():
        for row in _read_jsonl(inventory / "cfg_skill_map.jsonl"):
            try:
                skill_id = int(row.get("skill_id") or 0)
            except (TypeError, ValueError):
                continue
            if skill_id:
                bundle.skills[skill_id] = str(row.get("name") or f"未知({skill_id})")

    if inventory and (inventory / "cfg_gear_map.jsonl").exists():
        for row in _read_jsonl(inventory / "cfg_gear_map.jsonl"):
            try:
                gear_id = int(row.get("gear_id") or 0)
            except (TypeError, ValueError):
                continue
            if gear_id:
                bundle.gears[gear_id] = str(row.get("name") or f"未知({gear_id})")

    if inventory and (inventory / "cfg_hero_type_feature_map.jsonl").exists():
        for row in _read_jsonl(inventory / "cfg_hero_type_feature_map.jsonl"):
            try:
                feature_id = int(row.get("feature_id") or 0)
            except (TypeError, ValueError):
                continue
            if feature_id:
                name = str(row.get("name") or "").replace(";", " / ")
                bundle.features[feature_id] = name or f"未知({feature_id})"

    for hero_id, name in SUPPLEMENTAL_HEROES.items():
        if hero_id not in bundle.heroes or bundle.heroes[hero_id].startswith("未知("):
            bundle.heroes[hero_id] = name
    for skill_id, name in SUPPLEMENTAL_SKILLS.items():
        if skill_id not in bundle.skills or bundle.skills[skill_id].startswith("未知("):
            bundle.skills[skill_id] = name
    for gear_id, name in SUPPLEMENTAL_GEARS.items():
        if gear_id not in bundle.gears or bundle.gears[gear_id].startswith("未知("):
            bundle.gears[gear_id] = name

    return bundle
