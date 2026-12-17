from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from .constants import (
    ATTACK_POSITIONS,
    DEFEND_POSITIONS,
    DRAW_RESULTS,
    LOSS_RESULTS,
    POSITION_NAMES,
    RESULT_NAMES,
    WIN_RESULTS,
)
from .mappings import MappingBundle


# profile_layouts.json declares attack_hp/defend_hp as System.Int32.
# This is an encoding bound, NOT a claimed gameplay troop limit.
MAX_ENCODED_TROOPS = (1 << 31) - 1


def valid_troop_value(value: int, *, allow_zero: bool = False) -> bool:
    return (0 if allow_zero else 1) <= value <= MAX_ENCODED_TROOPS


def high_troop_side_verified(side, raw_total: Any) -> bool:
    """Do not assume 10,000 is a game cap. Require independent side-total
    corroboration for high-troop profiles, retaining legacy <=10k handling.
    Missing totals and inconsistent CSV positions must never imply approval.
    """
    if not any(u.troops > 10000 for u in side.units):
        return True
    if isinstance(raw_total, bool):
        return False
    if not isinstance(raw_total, (str, int)):
        return False
    text = str(raw_total).strip()
    if not text.isascii() or not text.isdecimal():
        return False
    total = int(text)
    return valid_troop_value(total) and total == sum(u.troops for u in side.units)


def split_semi_rows(raw: str) -> list[list[str]]:
    if not raw:
        return []
    rows: list[list[str]] = []
    for chunk in raw.strip().rstrip(";").split(";"):
        chunk = chunk.strip()
        if not chunk:
            continue
        rows.append([item.strip() for item in chunk.split(",")])
    return rows


def parse_ints(items: list[str]) -> list[int]:
    out: list[int] = []
    for item in items:
        if not item:
            out.append(0)
            continue
        try:
            out.append(int(item))
        except ValueError:
            out.append(0)
    return out


@dataclass(slots=True)
class UnitData:
    pos: int
    slot_order: int
    hero_id: int
    hero_name: str
    level: int
    troops: int
    max_troops: int
    wounded: int
    red: int
    awaken: int
    type_id: int
    type_advance: int
    skills: list[tuple[int, str, int]] = field(default_factory=list)  # (skill_id, name, level)
    gear: tuple[int, str, int, int] | None = None  # (gear_id, name, level, feature_id)
    traits: list[tuple[int, str]] = field(default_factory=list)  # (feature_id, name)


@dataclass(slots=True)
class TeamSideData:
    side: str
    team_key: str
    ordered_key: str
    team_name: str
    core_name: str
    hero_ids: list[int]
    positions: list[int]
    player_name: str
    union_name: str
    role_id: str
    help_id: str
    troops: int
    red_sum: int
    awakened_count: int
    type_advance_count: int
    complete_team: int
    trait_complete: int
    result_code: int
    outcome: int  # 1=win, 0=loss, 6=draw, -1=other
    config_skill: str
    config_gear: str
    config_trait: str
    config_skill_gear: str
    config_all: str
    config_dict: dict[str, Any]
    min_hero_troops: int = 0
    min_hero_level: int = 0
    # 战后剩余兵力：逐将 h_row[3]（历史命名 max_troops，实为战后剩余）之和
    remaining_troops: int = -1
    units: list[UnitData] = field(default_factory=list)


@dataclass(slots=True)
class BattleData:
    battle_id: str
    time: int
    time_text: str
    wid: str
    wid_name: str
    scene: int
    result: int
    result_name: str
    npc: int
    is_ai: int
    fight_type: int
    garrison: int
    attack_name: str
    defend_name: str
    attack_union: str
    defend_union: str
    attack_role_id: str
    defend_role_id: str
    attack_help_id: str
    defend_help_id: str
    attack_hp: int
    defend_hp: int
    attack_fight_event_count: int
    defend_fight_event_count: int
    has_detail: int
    source_profile: str
    is_strict_qualify: int = 0
    qualify_status: str = "excluded"
    review_reason: str = ""
    raw_sha256: str = ""
    normalized_sha256: str = ""
    attack_side: TeamSideData | None = None
    defend_side: TeamSideData | None = None


def _format_time(timestamp: int) -> str:
    if timestamp <= 0:
        return ""
    try:
        dt = datetime.fromtimestamp(timestamp, timezone.utc).astimezone()
        return dt.strftime("%Y-%m-%d %H:%M:%S")
    except (OSError, OverflowError, ValueError):
        return str(timestamp)


def parse_profile_entry(entry: dict[str, Any], mappings: MappingBundle, source_name: str = "") -> BattleData | None:
    raw_data = entry.get("data")
    if not isinstance(raw_data, dict):
        return None

    ids = [str(value).strip() for value in (
        entry.get("key"), raw_data.get("<battle_id>k__BackingField"), raw_data.get("battle_id")
    ) if value is not None and str(value).strip()]
    if not ids:
        return None
    if len(set(ids)) != 1:
        raise ValueError(f"battle key/internal id conflict: {ids}")
    battle_id = ids[0]

    # Detail-only frames (report / brief_report without summary fields) are not profile entries.
    if ("report" in raw_data or "brief_report" in raw_data) and not any(
        raw_data.get(k) not in (None, "")
        for k in ("attack_all_hero_info", "defend_all_hero_info", "time", "result", "attack_name", "defend_name")
    ):
        return None

    # Qualification must use actual, valid profile fields, not tolerant defaults.
    profile_valid = all(raw_data.get(key) is not None for key in ("npc", "is_ai"))
    for key in ("npc", "is_ai"):
        try:
            profile_valid = profile_valid and int(str(raw_data.get(key))) in (0, 1)
        except (TypeError, ValueError):
            profile_valid = False

    timestamp = int(raw_data.get("time") or 0)
    wid_val = raw_data.get("<wid>k__BackingField") or raw_data.get("wid") or ""
    wid = str(wid_val).strip()
    wid_name = str(raw_data.get("wid_name") or "").strip()
    scene = int(raw_data.get("battle_scenes") or 0)
    result = int(raw_data.get("result") if raw_data.get("result") is not None else -1)
    result_name = RESULT_NAMES.get(result, f"代码{result}")
    npc = parse_ints([str(raw_data.get("npc") or 0)])[0]
    is_ai = parse_ints([str(raw_data.get("is_ai") or 0)])[0]
    fight_type = int(raw_data.get("fight_type") or 0)
    garrison = int(raw_data.get("garrison") or 0)

    attack_name = str(raw_data.get("attack_name") or "").strip()
    defend_name = str(raw_data.get("defend_name") or "").strip()
    attack_union = str(raw_data.get("attack_union_name") or "").strip()
    defend_union = str(raw_data.get("defend_union_name") or "").strip()
    attack_role_id = str(raw_data.get("attack_role_id") or "").strip()
    defend_role_id = str(raw_data.get("defend_role_id") or "").strip()
    attack_help_id = str(raw_data.get("attack_help_id") or "").strip()
    defend_help_id = str(raw_data.get("defend_help_id") or "").strip()

    attack_hp = int(raw_data.get("attack_hp") or 0)
    defend_hp = int(raw_data.get("defend_hp") or 0)
    attack_fec = int(raw_data.get("attack_fight_event_count") or 0)
    defend_fec = int(raw_data.get("defend_fight_event_count") or 0)

    # Parse all_skill_info map: pos -> list of (skill_id, lv)
    skills_by_pos: dict[int, list[tuple[int, int]]] = {}
    for row in split_semi_rows(raw_data.get("all_skill_info") or ""):
        int_row = parse_ints(row)
        if not int_row:
            continue
        pos = int_row[0]
        pairs: list[tuple[int, int]] = []
        for i in range(1, len(int_row), 2):
            sid = int_row[i]
            slv = int_row[i + 1] if i + 1 < len(int_row) else 0
            pairs.append((sid, slv))
        skills_by_pos[pos] = pairs

    # Helper to parse one side
    def parse_side(side: str) -> TeamSideData | None:
        is_attack = side == "attack"
        hero_rows = split_semi_rows(raw_data.get("attack_all_hero_info" if is_attack else "defend_all_hero_info") or "")
        adv_rows = split_semi_rows(raw_data.get("attack_advance" if is_attack else "defend_advance") or "")
        gear_rows = split_semi_rows(raw_data.get("attacker_gear_info" if is_attack else "defender_gear_info") or "")
        type_str = str(raw_data.get("attack_hero_type" if is_attack else "defend_hero_type") or "").strip(",")
        type_adv_str = str(raw_data.get("attack_hero_type_advance" if is_attack else "defend_hero_type_advance") or "").strip(",")

        type_list = parse_ints([x for x in type_str.split(",") if x.strip()])
        type_adv_list = parse_ints([x for x in type_adv_str.split(",") if x.strip()])

        positions = ATTACK_POSITIONS if is_attack else DEFEND_POSITIONS
        # Only three normal heroes are supported. Ignore 子弟 rows (>= 1e7),
        # but never substitute a later row for a missing/invalid normal slot.
        if len(hero_rows) < 3:
            return None
        for row in hero_rows[3:]:
            parsed = parse_ints(row)
            if not parsed or parsed[0] < 10_000_000:
                return None
        valid_side = True

        units: list[UnitData] = []
        for slot_idx, pos in enumerate(positions):
            hero_idx = pos - 1 if is_attack else 6 - pos
            row = hero_rows[hero_idx]
            try:
                h_row = [int(value) for value in row]
            except (TypeError, ValueError):
                valid_side = False
                h_row = parse_ints(row)
            if len(h_row) < 3:
                valid_side = False
            hero_id = h_row[0] if len(h_row) > 0 else 0
            if hero_id <= 0:
                valid_side = False
                continue
            # A 10,000,000+ id in a core slot is a 子弟/特殊武将, not an extra
            # row.  Keep the unit for evidence, but never call the battle strict.
            level = h_row[1] if len(h_row) > 1 else 0
            troops = h_row[2] if len(h_row) > 2 else 0
            # 战后剩余兵力（历史命名 max_troops，实为战后剩余）：仅在字段存在且 >= 0 时赋值，缺失记为 -1 防误判
            max_troops = h_row[3] if (len(h_row) > 3 and h_row[3] >= 0) else -1
            wounded = h_row[4] if len(h_row) > 4 else 0

            # Attacker raw arrays have a leading placeholder. Defender raw
            # arrays have a trailing placeholder; the client reverses them then
            # reads [7-pos]. On a four-row raw array this equals [pos-4].
            config_idx = pos if is_attack else pos - 4
            adv_row = parse_ints(adv_rows[config_idx]) if config_idx < len(adv_rows) else []
            red = adv_row[0] if len(adv_row) > 0 else 0
            awaken = 1 if (len(adv_row) > 2 and (adv_row[2] in (1, 2) or adv_row[1] == 1)) else 0

            # Use the same side-aware raw index for troop class and upgrade.
            type_id = type_list[config_idx] if config_idx < len(type_list) else 0
            type_advance = 1 if (config_idx < len(type_adv_list) and type_adv_list[config_idx] == 1) else 0

            # Skills
            unit_skills: list[tuple[int, str, int]] = []
            for sid, slv in skills_by_pos.get(pos, []):
                unit_skills.append((sid, mappings.skill(sid), slv))

            # Defender gear raw rows run 4,5,6 (no leading dummy), while
            # defender heroes run 6,5,4. These two layouts are not interchangeable.
            gear_tuple: tuple[int, str, int, int] | None = None
            gear_idx = pos if is_attack else pos - 4
            if gear_idx < len(gear_rows):
                g_row = parse_ints(gear_rows[gear_idx])
                gid = g_row[0] if len(g_row) > 0 else 0
                glv = g_row[1] if len(g_row) > 1 else 0
                gfeat = g_row[2] if len(g_row) > 2 else 0
                if gid > 0:
                    gear_tuple = (gid, mappings.gear(gid), glv, gfeat)

            resolved_hero_name = mappings.hero(hero_id)
            if hero_id >= 10_000_000:
                extra_key = "attacker_hero_extra_info" if is_attack else "defender_hero_extra_info"
                raw_extra = raw_data.get(extra_key)
                if raw_extra:
                    try:
                        import json as _json
                        extra_arr = _json.loads(raw_extra) if isinstance(raw_extra, str) else raw_extra
                        if isinstance(extra_arr, list):
                            for item in extra_arr:
                                if isinstance(item, list) and len(item) >= 2 and int(item[0]) == hero_id:
                                    tpl_id = int(item[1])
                                    tpl_name = mappings.hero(tpl_id)
                                    if tpl_name and not tpl_name.startswith("未知("):
                                        resolved_hero_name = tpl_name
                                    break
                    except Exception:
                        pass

            units.append(
                UnitData(
                    pos=pos,
                    slot_order=slot_idx,
                    hero_id=hero_id,
                    hero_name=resolved_hero_name,
                    level=level,
                    troops=troops,
                    max_troops=max_troops,
                    wounded=wounded,
                    red=red,
                    awaken=awaken,
                    type_id=type_id,
                    type_advance=type_advance,
                    skills=unit_skills,
                    gear=gear_tuple,
                )
            )

        if len(units) != 3 or not valid_side or len({u.hero_id for u in units}) != 3:
            return None

        # Build signatures
        sorted_ids = sorted(u.hero_id for u in units)
        team_key = "-".join(str(x) for x in sorted_ids)
        # 攻守原始编号是镜像（进攻 1/2/3，防守 6/5/4），但角色同为
        # 大营/中军/前锋。分组键按角色归一，避免同一站位被拆成两队。
        role_order = {"大营": 1, "中军": 2, "前锋": 3}
        ordered_key = "-".join(
            f"{role_order[POSITION_NAMES[u.pos]]}:{u.hero_id}" for u in units
        )
        team_name = " + ".join(f"{POSITION_NAMES[u.pos]}:{u.hero_name}" for u in units)
        core_name = " + ".join(u.hero_name for u in units)

        # Config signatures
        skill_parts: list[str] = []
        gear_parts: list[str] = []
        for u in units:
            s_tok = ",".join(f"{s[0]}:{s[2]}" for s in u.skills)
            skill_parts.append(f"{u.pos}:{s_tok}")
            if u.gear:
                gear_parts.append(f"{u.pos}:{u.gear[0]}:{u.gear[2]}:{u.gear[3]}")
            else:
                gear_parts.append(f"{u.pos}:0:0:0")
        config_skill = ";".join(skill_parts)
        config_gear = ";".join(gear_parts)
        config_skill_gear = f"S[{config_skill}]|G[{config_gear}]"
        config_trait = ""  # Populated when detail atom 205 is attached
        config_all = f"{config_skill_gear}|T[]"

        # Side outcome
        if result in WIN_RESULTS:
            outcome = 1 if is_attack else 0
        elif result in LOSS_RESULTS:
            outcome = 0 if is_attack else 1
        elif result in DRAW_RESULTS:
            outcome = 6
        else:
            outcome = -1

        config_dict = {
            "team_key": team_key,
            "ordered_key": ordered_key,
            "side": side,
            "units": [
                {
                    "pos": u.pos,
                    "pos_name": POSITION_NAMES[u.pos],
                    "hero_id": u.hero_id,
                    "hero_name": u.hero_name,
                    "level": u.level,
                    "troops": u.troops,
                    "red": u.red,
                    "awaken": u.awaken,
                    "type_advance": u.type_advance,
                    "skills": [{"id": s[0], "name": s[1], "level": s[2]} for s in u.skills],
                    "gear": (
                        {"id": u.gear[0], "name": u.gear[1], "level": u.gear[2], "feature_id": u.gear[3]}
                        if u.gear
                        else None
                    ),
                    "traits": [],
                }
                for u in units
            ],
        }

        return TeamSideData(
            side=side,
            team_key=team_key,
            ordered_key=ordered_key,
            team_name=team_name,
            core_name=core_name,
            hero_ids=[u.hero_id for u in units],
            positions=[u.pos for u in units],
            player_name=attack_name if is_attack else defend_name,
            union_name=attack_union if is_attack else defend_union,
            role_id=attack_role_id if is_attack else defend_role_id,
            help_id=attack_help_id if is_attack else defend_help_id,
            troops=sum(u.troops for u in units),
            red_sum=sum(u.red for u in units),
            awakened_count=sum(u.awaken for u in units),
            type_advance_count=sum(u.type_advance for u in units),
            complete_team=1,
            trait_complete=0,
            result_code=result,
            outcome=outcome,
            config_skill=config_skill,
            config_gear=config_gear,
            config_trait=config_trait,
            config_skill_gear=config_skill_gear,
            config_all=config_all,
            config_dict=config_dict,
            min_hero_troops=min((u.troops for u in units), default=0),
            min_hero_level=min((u.level for u in units), default=0),
            remaining_troops=(
                sum(u.max_troops for u in units)
                if all(u.max_troops >= 0 for u in units)
                else -1
            ),
            units=units,
        )

    attack_side = parse_side("attack")
    defend_side = parse_side("defend")

    # Evaluate strict qualification
    is_strict_qualify = 0
    qualify_status = "excluded"
    review_reason = ""

    if attack_side and defend_side:
        if len(attack_side.units) == 3 and len(defend_side.units) == 3:
            all_units = attack_side.units + defend_side.units
            min_trp = min(u.troops for u in all_units)
            min_lvl = min(u.level for u in all_units)
            special_hero = any(u.hero_id >= 10_000_000 for u in all_units)
            if (not profile_valid or min_trp <= 0 or min_lvl <= 0
                    or any(u.level > 50 or not valid_troop_value(u.troops) for u in all_units)):
                qualify_status = "needs_review"
                review_reason = "PvP标记、武将战前初始兵力或等级缺失/异常"
            elif not all(high_troop_side_verified(side, raw_data.get(key)) for side, key in (
                    (attack_side, "attack_hp"), (defend_side, "defend_hp"))):
                qualify_status = "needs_review"
                review_reason = "高兵力队伍总兵力缺失或与三将战前兵力之和不一致"
            elif special_hero:
                qualify_status = "needs_review"
                review_reason = "含子弟/特殊武将，保留战报但不进入严格拟合池"
            elif npc == 0 and is_ai == 0 and min_trp >= 5000 and min_lvl >= 40:
                is_strict_qualify = 1
                qualify_status = "strict_qualified"
            else:
                qualify_status = "excluded"
                if min_trp < 5000:
                    review_reason = f"存在<5000兵力武将(最低{min_trp})"
                elif min_lvl < 40:
                    review_reason = f"存在<40级武将(最低{min_lvl}级)"
                elif npc != 0 or is_ai != 0:
                    review_reason = "NPC或AI对局"
        else:
            qualify_status = "non_standard"
            review_reason = f"非标准对局: 攻方{len(attack_side.units)}将, 守方{len(defend_side.units)}将"
    else:
        qualify_status = "non_standard"
        review_reason = "缺失完整攻守队伍信息"

    return BattleData(
        battle_id=battle_id,
        time=timestamp,
        time_text=_format_time(timestamp),
        wid=wid,
        wid_name=wid_name,
        scene=scene,
        result=result,
        result_name=result_name,
        npc=npc,
        is_ai=is_ai,
        fight_type=fight_type,
        garrison=garrison,
        attack_name=attack_name,
        defend_name=defend_name,
        attack_union=attack_union,
        defend_union=defend_union,
        attack_role_id=attack_role_id,
        defend_role_id=defend_role_id,
        attack_help_id=attack_help_id,
        defend_help_id=defend_help_id,
        attack_hp=attack_hp or (attack_side.troops if attack_side else 0),
        defend_hp=defend_hp or (defend_side.troops if defend_side else 0),
        attack_fight_event_count=attack_fec,
        defend_fight_event_count=defend_fec,
        has_detail=0,
        source_profile=source_name,
        is_strict_qualify=is_strict_qualify,
        qualify_status=qualify_status,
        review_reason=review_reason,
        attack_side=attack_side,
        defend_side=defend_side,
    )


def extract_traits_from_atoms(atoms: list[dict[str, Any]], mappings: MappingBundle) -> dict[int, list[tuple[int, str]]]:
    """Accept only known 205 layouts; 366 has different semantics.

    Layout: pos,level,hp,(skill,level)*3,feature,feature,tail*2;
    the 14-field variant has one reserved (possibly empty) field at 11.
    Unknown/truncated layouts and contradictory initializers fail closed.
    """
    traits_by_pos: dict[int, list[tuple[int, str]]] = {}
    conflicts: set[int] = set()
    for atom in atoms:
        if atom.get("action") != 205:
            continue
        parts = str(atom.get("raw") or "").split(",")
        # Live reports carry 19 fields (gear-skill pairs + additional info);
        # older/decoded fixtures may carry 13/14.  Only the first 11 fields are
        # the stable identity/feature prefix.  Other widths are ambiguous and
        # are rejected rather than guessed.
        if len(parts) not in (13, 14, 19):
            continue
        try:
            values = [int(p.strip()) for p in parts[:11]]
            tail = parts[11:]
            if any(p.strip() and int(p.strip()) < 0 for p in tail):
                continue
        except ValueError:
            continue
        pos, level, hp = values[:3]
        if pos not in range(1, 7) or not 1 <= level <= 50 or not valid_troop_value(hp, allow_zero=True):
            continue
        if any(not (sid == 0 or 200000 <= sid < 10000000) or not 0 <= lv <= 10
               for sid, lv in zip(values[3:9:2], values[4:9:2])):
            continue
        if any(fid < 0 or (fid > 0 and fid not in mappings.features
                           and not 3000 <= fid < 4000) for fid in values[9:11]):
            continue
        pair = [(fid, mappings.feature(fid)) for fid in values[9:11] if fid > 0]
        if pos in traits_by_pos and traits_by_pos[pos] != pair:
            conflicts.add(pos)
        traits_by_pos[pos] = pair
    return {pos: pair for pos, pair in traits_by_pos.items() if pos not in conflicts and pair}


def extract_traits_from_raw_report_text(raw_text: str, mappings: MappingBundle) -> dict[int, list[tuple[int, str]]]:
    """从原始率土详情原子流文本 (以 '#' 分割) 中提取 205 (5p) 初始化行的兵种特性。"""
    atoms = [{"action": 205, "raw": chunk.strip()[2:]}
             for chunk in raw_text.split("#") if chunk.strip().startswith("5p")]
    return extract_traits_from_atoms(atoms, mappings)


def attach_detail_traits(
    battle: BattleData, traits_by_pos: dict[int, list[tuple[int, str]]],
    *, mark_detail: bool = True,
) -> None:
    # mark_detail retains the legacy caller contract. Decoded JSONL import must
    # pass False: traits alone are not evidence of a captured raw report.
    if not traits_by_pos:
        return
    if mark_detail:
        battle.has_detail = 1
    for side_data in (battle.attack_side, battle.defend_side):
        if not side_data:
            continue
        has_all_traits = True
        trait_parts: list[str] = []
        for u in side_data.units:
            t_list = traits_by_pos.get(u.pos, [])
            u.traits = t_list
            if not t_list:
                has_all_traits = False
            t_tok = ",".join(str(t[0]) for t in t_list)
            trait_parts.append(f"{u.pos}:{t_tok}")
            # Update json config
            for u_dict in side_data.config_dict.get("units", []):
                if u_dict.get("pos") == u.pos:
                    u_dict["traits"] = [{"id": t[0], "name": t[1]} for t in t_list]
        side_data.config_trait = ";".join(trait_parts)
        side_data.config_all = f"{side_data.config_skill_gear}|T[{side_data.config_trait}]"
        side_data.trait_complete = 1 if (has_all_traits and len(side_data.units) == 3) else 0
