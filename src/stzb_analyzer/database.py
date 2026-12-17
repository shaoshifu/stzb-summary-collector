from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import contextmanager, nullcontext
from dataclasses import fields
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator

from .mappings import MappingBundle
from .parser import BattleData, parse_profile_entry

SCHEMA_VERSION = 1

SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS source_file (
    path TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    size INTEGER NOT NULL,
    mtime REAL NOT NULL,
    sha256 TEXT NOT NULL,
    imported_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS battle (
    battle_id TEXT PRIMARY KEY,
    time INTEGER NOT NULL,
    time_text TEXT NOT NULL,
    wid TEXT,
    wid_name TEXT,
    scene INTEGER DEFAULT 0,
    result INTEGER DEFAULT -1,
    result_name TEXT,
    npc INTEGER DEFAULT 0,
    is_ai INTEGER DEFAULT 0,
    fight_type INTEGER DEFAULT 0,
    garrison INTEGER DEFAULT 0,
    attack_name TEXT,
    defend_name TEXT,
    attack_union TEXT,
    defend_union TEXT,
    attack_role_id TEXT,
    defend_role_id TEXT,
    attack_help_id TEXT,
    defend_help_id TEXT,
    attack_hp INTEGER DEFAULT 0,
    defend_hp INTEGER DEFAULT 0,
    attack_fight_event_count INTEGER DEFAULT 0,
    defend_fight_event_count INTEGER DEFAULT 0,
    has_detail INTEGER DEFAULT 0,
    source_profile TEXT,
    is_strict_qualify INTEGER DEFAULT 0,
    qualify_status TEXT DEFAULT 'excluded',
    review_reason TEXT DEFAULT '',
    raw_sha256 TEXT DEFAULT '',
    normalized_sha256 TEXT DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_battle_time ON battle(time);
CREATE INDEX IF NOT EXISTS idx_battle_wid_time ON battle(wid, time);
CREATE INDEX IF NOT EXISTS idx_battle_attack_help ON battle(attack_help_id, time);
CREATE INDEX IF NOT EXISTS idx_battle_defend_help ON battle(defend_help_id, time);

CREATE TABLE IF NOT EXISTS team_side (
    battle_id TEXT NOT NULL,
    side TEXT NOT NULL,
    team_key TEXT NOT NULL,
    ordered_key TEXT NOT NULL,
    team_name TEXT NOT NULL,
    core_name TEXT NOT NULL,
    hero_ids TEXT NOT NULL,
    positions TEXT NOT NULL,
    player_name TEXT,
    union_name TEXT,
    role_id TEXT,
    help_id TEXT,
    troops INTEGER DEFAULT 0,
    remaining_troops INTEGER DEFAULT -1,
    red_sum INTEGER DEFAULT 0,
    awakened_count INTEGER DEFAULT 0,
    type_advance_count INTEGER DEFAULT 0,
    complete_team INTEGER DEFAULT 0,
    trait_complete INTEGER DEFAULT 0,
    result_code INTEGER DEFAULT -1,
    outcome INTEGER DEFAULT -1,
    config_skill TEXT,
    config_gear TEXT,
    config_trait TEXT,
    config_skill_gear TEXT,
    config_all TEXT,
    config_json TEXT,
    min_hero_troops INTEGER DEFAULT 0,
    min_hero_level INTEGER DEFAULT 0,
    PRIMARY KEY (battle_id, side),
    FOREIGN KEY (battle_id) REFERENCES battle(battle_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_team_key ON team_side(team_key);
CREATE INDEX IF NOT EXISTS idx_team_side_result ON team_side(side, outcome);
CREATE INDEX IF NOT EXISTS idx_team_config ON team_side(team_key, config_skill_gear);
CREATE INDEX IF NOT EXISTS idx_team_config_all ON team_side(team_key, config_all);
CREATE INDEX IF NOT EXISTS idx_team_help_time ON team_side(help_id, battle_id);

CREATE TABLE IF NOT EXISTS unit (
    battle_id TEXT NOT NULL,
    side TEXT NOT NULL,
    pos INTEGER NOT NULL,
    slot_order INTEGER NOT NULL,
    hero_id INTEGER NOT NULL,
    hero_name TEXT,
    level INTEGER DEFAULT 0,
    troops INTEGER DEFAULT 0,
    max_troops INTEGER DEFAULT 0,
    wounded INTEGER DEFAULT 0,
    red INTEGER DEFAULT 0,
    awaken INTEGER DEFAULT 0,
    type_id INTEGER DEFAULT 0,
    type_advance INTEGER DEFAULT 0,
    PRIMARY KEY (battle_id, side, pos),
    FOREIGN KEY (battle_id) REFERENCES battle(battle_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_unit_hero ON unit(hero_id);

CREATE TABLE IF NOT EXISTS unit_skill (
    battle_id TEXT NOT NULL,
    side TEXT NOT NULL,
    pos INTEGER NOT NULL,
    slot INTEGER NOT NULL,
    skill_id INTEGER NOT NULL,
    skill_name TEXT,
    level INTEGER DEFAULT 0,
    PRIMARY KEY (battle_id, side, pos, slot),
    FOREIGN KEY (battle_id) REFERENCES battle(battle_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS unit_gear (
    battle_id TEXT NOT NULL,
    side TEXT NOT NULL,
    pos INTEGER NOT NULL,
    gear_id INTEGER NOT NULL,
    gear_name TEXT,
    level INTEGER DEFAULT 0,
    feature_id INTEGER DEFAULT 0,
    PRIMARY KEY (battle_id, side, pos),
    FOREIGN KEY (battle_id) REFERENCES battle(battle_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS unit_trait (
    battle_id TEXT NOT NULL,
    side TEXT NOT NULL,
    pos INTEGER NOT NULL,
    slot INTEGER NOT NULL,
    feature_id INTEGER NOT NULL,
    feature_name TEXT,
    PRIMARY KEY (battle_id, side, pos, slot),
    FOREIGN KEY (battle_id) REFERENCES battle(battle_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_trait_feature ON unit_trait(feature_id);

CREATE TABLE IF NOT EXISTS import_error (
    source TEXT,
    message TEXT,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS capture_profile (
    battle_id TEXT PRIMARY KEY,
    entry_json TEXT,
    identity_sha256 TEXT
);

CREATE TABLE IF NOT EXISTS detail_capture (
    battle_id TEXT PRIMARY KEY,
    raw_path TEXT,
    raw_sha256 TEXT,
    normalized_sha256 TEXT,
    quality_json TEXT,
    network_verified INTEGER,
    identity_verified INTEGER,
    structural_complete INTEGER,
    hp_verified INTEGER,
    round_count INTEGER,
    sealed INTEGER,
    fit_approved INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS sealed_battle (
    battle_id TEXT PRIMARY KEY
);
"""


class _Connection(sqlite3.Connection):
    def __exit__(self, exc_type, exc_value, traceback):
        try:
            return super().__exit__(exc_type, exc_value, traceback)
        finally:
            self.close()


class Database:
    """SQLite persistence layer compatible with the shared summary schema."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def connect(self, *, timeout: float = 5.0) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, factory=_Connection, timeout=timeout)
        conn.row_factory = sqlite3.Row
        conn.execute(f"PRAGMA busy_timeout={int(max(timeout, 15.0) * 1000)}")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA temp_store=MEMORY")
        conn.execute("PRAGMA cache_size=-32768")
        return conn

    def initialize(self) -> None:
        with self.connect() as conn:
            conn.executescript(SCHEMA_SQL)
            ts_cols = [r["name"] for r in conn.execute("PRAGMA table_info(team_side)").fetchall()]
            if "min_hero_troops" not in ts_cols:
                conn.execute("ALTER TABLE team_side ADD COLUMN min_hero_troops INTEGER DEFAULT 0")
            if "min_hero_level" not in ts_cols:
                conn.execute("ALTER TABLE team_side ADD COLUMN min_hero_level INTEGER DEFAULT 0")
            if "remaining_troops" not in ts_cols:
                conn.execute("ALTER TABLE team_side ADD COLUMN remaining_troops INTEGER DEFAULT -1")

            conn.execute("CREATE INDEX IF NOT EXISTS idx_battle_strict ON battle(is_strict_qualify)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_battle_time ON battle(time)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_team_battle ON team_side(battle_id, side)")
            conn.execute(
                "INSERT INTO meta(key, value) VALUES('schema_version', ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (str(SCHEMA_VERSION),),
            )
            conn.commit()

    @staticmethod
    def _upsert(conn: sqlite3.Connection, table: str, values: dict[str, Any], keys: tuple[str, ...]) -> None:
        columns = list(values)
        updates = [f"{column}=excluded.{column}" for column in columns if column not in keys]
        conn.execute(
            f"INSERT INTO {table} ({','.join(columns)}) VALUES ({','.join('?' for _ in columns)}) "
            f"ON CONFLICT({','.join(keys)}) DO UPDATE SET {','.join(updates)}",
            tuple(values[column] for column in columns),
        )

    @staticmethod
    def _identity(battle: BattleData) -> str:
        """Profile identity excludes translated labels and optional detail traits."""
        names = (
            "battle_id", "time", "wid", "scene", "result", "npc", "is_ai",
            "fight_type", "attack_role_id", "defend_role_id", "attack_help_id",
            "defend_help_id", "attack_hp", "defend_hp",
        )
        payload: dict[str, Any] = {name: getattr(battle, name) for name in names}
        payload["units"] = []
        for side in (battle.attack_side, battle.defend_side):
            if side:
                for unit in sorted(side.units, key=lambda unit: unit.pos):
                    payload["units"].append([
                        side.side, unit.pos, unit.hero_id, unit.level, unit.troops,
                        unit.max_troops, unit.wounded, unit.red, unit.awaken,
                        unit.type_id, unit.type_advance,
                        [[sid, lv] for sid, _, lv in unit.skills],
                        [unit.gear[0], unit.gear[2], unit.gear[3]] if unit.gear else None,
                    ])
        return hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        ).hexdigest()

    def _stored_identity(self, conn: sqlite3.Connection, battle_id: str) -> str | None:
        row = conn.execute("SELECT * FROM battle WHERE battle_id=?", (battle_id,)).fetchone()
        if row is None:
            return None
        from types import SimpleNamespace
        values = dict(row)
        for side_name in ("attack", "defend"):
            units = []
            for unit_row in conn.execute(
                "SELECT * FROM unit WHERE battle_id=? AND side=? ORDER BY pos", (battle_id, side_name)
            ):
                unit = dict(unit_row)
                unit["skills"] = [
                    tuple(r) for r in conn.execute(
                        "SELECT skill_id, skill_name, level FROM unit_skill "
                        "WHERE battle_id=? AND side=? AND pos=? ORDER BY slot",
                        (battle_id, side_name, unit["pos"]),
                    )
                ]
                gear = conn.execute(
                    "SELECT gear_id, gear_name, level, feature_id FROM unit_gear "
                    "WHERE battle_id=? AND side=? AND pos=?",
                    (battle_id, side_name, unit["pos"]),
                ).fetchone()
                unit["gear"] = tuple(gear) if gear else None
                units.append(SimpleNamespace(**unit))
            values[f"{side_name}_side"] = SimpleNamespace(side=side_name, units=units) if units else None
        return self._identity(SimpleNamespace(**values))

    def upsert_battle(
        self,
        battle: BattleData,
        entry: dict[str, Any] | None = None,
        *,
        connection: sqlite3.Connection | None = None,
        entry_verified: bool = False,
    ) -> None:
        """Atomically persist summary battle, teams, units, skills, gears, and raw profile."""
        identity = self._identity(battle)
        if entry is not None and not entry_verified:
            parsed = parse_profile_entry(entry, MappingBundle())
            if parsed is None or self._identity(parsed) != identity:
                raise ValueError(f"profile entry identity mismatch: {battle.battle_id}")
        with (self.transaction() if connection is None else nullcontext(connection)) as conn:
            server_ids = {
                h.rsplit("@", 1)[1].strip()
                for h in (battle.attack_help_id, battle.defend_help_id)
                if h and "@" in h
            }
            if len(server_ids) == 1 and "|" not in str(battle.battle_id):
                cloud_id = next(iter(server_ids)) + "|" + str(battle.battle_id)
                shadow = conn.execute(
                    "SELECT source_profile, has_detail FROM battle WHERE battle_id=?", (cloud_id,)
                ).fetchone()
                if shadow and shadow["source_profile"] == "cloud_summary" and not shadow["has_detail"]:
                    for table in ("unit_trait", "unit_gear", "unit_skill", "unit", "team_side"):
                        conn.execute(f"DELETE FROM {table} WHERE battle_id=?", (cloud_id,))
                    conn.execute("DELETE FROM battle WHERE battle_id=?", (cloud_id,))

            profile = conn.execute(
                "SELECT identity_sha256 FROM capture_profile WHERE battle_id=?", (battle.battle_id,)
            ).fetchone()
            old = conn.execute("SELECT * FROM battle WHERE battle_id=?", (battle.battle_id,)).fetchone()
            stored_identity = (
                profile[0] if profile else (self._stored_identity(conn, battle.battle_id) if old is not None else None)
            )
            capture = conn.execute(
                "SELECT * FROM detail_capture WHERE battle_id=?", (battle.battle_id,)
            ).fetchone()
            has_existing_units = (
                conn.execute("SELECT 1 FROM unit WHERE battle_id=? LIMIT 1", (battle.battle_id,)).fetchone() is not None
                if (old is not None or capture is not None)
                else False
            )
            unpopulated_stub = (
                (old is None and capture is not None and not capture["identity_verified"])
                or (old is not None and old["time"] == 0 and old["result"] == -1 and not has_existing_units)
            )
            legacy_profile_only = profile is None and capture is None and entry is not None
            if not legacy_profile_only and not unpopulated_stub and (
                (stored_identity is not None and stored_identity != identity)
                or (capture and stored_identity is None)
            ):
                raise ValueError(f"battle configuration identity conflict: {battle.battle_id}")

            values = {
                f.name: getattr(battle, f.name)
                for f in fields(BattleData)
                if f.name not in ("attack_side", "defend_side")
            }
            if old:
                for key in ("has_detail", "raw_sha256", "normalized_sha256"):
                    if old[key]:
                        values[key] = old[key]
            self._upsert(conn, "battle", values, ("battle_id",))
            if entry is not None:
                self._upsert(
                    conn,
                    "capture_profile",
                    {
                        "battle_id": battle.battle_id,
                        "entry_json": json.dumps(entry, ensure_ascii=False, sort_keys=True),
                        "identity_sha256": identity,
                    },
                    ("battle_id",),
                )
            for side in (battle.attack_side, battle.defend_side):
                if side is None:
                    continue
                team = {
                    f.name: getattr(side, f.name)
                    for f in fields(side)
                    if f.name not in ("units", "config_dict")
                }
                team.update(
                    battle_id=battle.battle_id,
                    hero_ids=json.dumps(side.hero_ids),
                    positions=json.dumps(side.positions),
                    config_json=json.dumps(side.config_dict, ensure_ascii=False),
                )
                previous = conn.execute(
                    "SELECT * FROM team_side WHERE battle_id=? AND side=?", (battle.battle_id, side.side)
                ).fetchone()
                if previous and not side.config_trait and (previous["config_trait"] or previous["trait_complete"]):
                    team["trait_complete"] = previous["trait_complete"]
                    team["config_trait"] = previous["config_trait"] or ""
                    team["config_all"] = f"{side.config_skill_gear}|T[{team['config_trait']}]"
                    try:
                        prev_cfg = json.loads(previous["config_json"] or "{}")
                        prev_traits_by_pos = {
                            int(u.get("pos")): u.get("traits", [])
                            for u in prev_cfg.get("units", [])
                            if isinstance(u, dict) and u.get("pos") is not None
                        }
                    except (TypeError, ValueError):
                        prev_traits_by_pos = {}
                    merged_cfg = dict(side.config_dict)
                    merged_units = []
                    for u_dict in side.config_dict.get("units", []):
                        u_copy = dict(u_dict)
                        u_pos = int(u_copy.get("pos") or 0)
                        if u_pos in prev_traits_by_pos and prev_traits_by_pos[u_pos]:
                            u_copy["traits"] = prev_traits_by_pos[u_pos]
                        merged_units.append(u_copy)
                    merged_cfg["units"] = merged_units
                    team["config_json"] = json.dumps(merged_cfg, ensure_ascii=False)

                self._upsert(conn, "team_side", team, ("battle_id", "side"))
                for unit in side.units:
                    base = {"battle_id": battle.battle_id, "side": side.side, "pos": unit.pos}
                    unit_values = {
                        f.name: getattr(unit, f.name)
                        for f in fields(unit)
                        if f.name not in ("skills", "gear", "traits")
                    }
                    self._upsert(conn, "unit", {**base, **unit_values}, ("battle_id", "side", "pos"))
                    for slot, (sid, name, level) in enumerate(unit.skills):
                        self._upsert(
                            conn,
                            "unit_skill",
                            {**base, "slot": slot, "skill_id": sid, "skill_name": name, "level": level},
                            ("battle_id", "side", "pos", "slot"),
                        )
                    conn.execute(
                        "DELETE FROM unit_skill WHERE battle_id=? AND side=? AND pos=? AND slot>=?",
                        (*base.values(), len(unit.skills)),
                    )
                    if unit.gear:
                        gid, name, level, feature_id = unit.gear
                        self._upsert(
                            conn,
                            "unit_gear",
                            {**base, "gear_id": gid, "gear_name": name, "level": level, "feature_id": feature_id},
                            ("battle_id", "side", "pos"),
                        )
                    else:
                        conn.execute(
                            "DELETE FROM unit_gear WHERE battle_id=? AND side=? AND pos=?", tuple(base.values())
                        )

    def upsert_battles_batch(
        self,
        items: Iterable[tuple[BattleData, dict[str, Any]]],
        *,
        verified_entry: bool = False,
    ) -> dict[str, str]:
        """Commit one batch of summary battles in a single SQLite transaction."""
        errors: dict[str, str] = {}
        with self.transaction() as conn:
            for battle, entry in items:
                conn.execute("SAVEPOINT profile_row")
                try:
                    self.upsert_battle(
                        battle,
                        entry,
                        connection=conn,
                        entry_verified=verified_entry,
                    )
                except Exception as error:
                    conn.execute("ROLLBACK TO profile_row")
                    errors[battle.battle_id] = str(error)
                finally:
                    conn.execute("RELEASE profile_row")
        return errors

    def set_sealed_ids(self, ids: Iterable[str]) -> None:
        with self.transaction() as conn:
            for bid in {str(bid).strip() for bid in ids if str(bid).strip()}:
                conn.execute("INSERT INTO sealed_battle(battle_id) VALUES(?) ON CONFLICT DO NOTHING", (bid,))

    def meta(self, key: str, default: str | None = None) -> str | None:
        with self.connect() as conn:
            row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
            return row["value"] if row else default

    def set_meta(self, key: str, value: str) -> None:
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO meta(key, value) VALUES(?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )
            conn.commit()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        conn = self.connect()
        try:
            conn.execute("BEGIN")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def has_data(self) -> bool:
        try:
            with self.connect() as conn:
                row = conn.execute("SELECT COUNT(*) AS n FROM battle").fetchone()
                return bool(row and row["n"])
        except sqlite3.Error:
            return False
