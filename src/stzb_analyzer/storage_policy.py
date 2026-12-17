"""Versioned compact live-capture storage. Never purges historical evidence.

Only rows explicitly created as lightweight by this module may be upgraded.
Review payloads are bounded and expire; their lightweight battle remains for
chronology. A changed payload is always allowed to be assessed again.
"""
from __future__ import annotations
import hashlib
import json
import time
import zlib
from dataclasses import fields
from pathlib import Path
import sqlite3

POLICY_VERSION = 'compact-v1'
REVIEW_TTL = 7*86400
REVIEW_MAX_ROWS = 1000
REVIEW_MAX_BYTES = 16*1024*1024
REVIEW_ITEM_BYTES = 256*1024
SCHEMA = '''
CREATE TABLE IF NOT EXISTS capture_receipt (
 battle_id TEXT PRIMARY KEY, canonical_id TEXT NOT NULL, payload_sha TEXT NOT NULL,
 tier TEXT NOT NULL, reason TEXT NOT NULL, version TEXT NOT NULL,
 updated_at REAL NOT NULL, managed INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS capture_review (
 battle_id TEXT PRIMARY KEY, payload_z BLOB NOT NULL, expires_at REAL NOT NULL);
'''


def payload_digest(entry):
    raw=json.dumps(entry,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode('utf-8')
    return hashlib.sha256(raw).hexdigest(),raw


def tier_for(battle):
    if battle.npc == 1 or battle.is_ai == 1:
        return 'receipt'
    if battle.is_strict_qualify == 1:
        return 'full'
    if battle.qualify_status == 'needs_review' or battle.attack_side is None or battle.defend_side is None:
        return 'review'
    return 'light'


def canonical_id(b):
    servers={s.rsplit('@',1)[1].strip() for s in (b.attack_help_id,b.defend_help_id) if s and '@' in s}
    return (next(iter(servers)) if len(servers)==1 else '?')+'|'+str(b.battle_id)


class CompactCaptureStore:
    def __init__(self,db):
        self.db=db
        with db.connect() as c:
            c.executescript(SCHEMA)
            self._digests={r['battle_id']:(r['payload_sha'],r['version']) for r in c.execute(
                'SELECT battle_id,payload_sha,version FROM capture_receipt')}

    def pending_ids(self):
        with self.db.connect() as c:
            return {r[0] for r in c.execute("SELECT battle_id FROM capture_receipt WHERE tier IN ('light','review','receipt')")}

    def eligible(self,entry):
        """Equal bodies skip; IDs with different evidence must not be sealed."""
        sha,_=payload_digest(entry)
        r=self._digests.get(str(entry.get('key','')))
        return not r or r!=(sha,POLICY_VERSION)

    def store_batch(self,items,*,force_full=False,verified_entry=False):
        items=list(items)
        errors,tiers={},{}
        with self.db.transaction() as c:
            for b,e in items:
                c.execute('SAVEPOINT compact_row')
                try:
                    tiers[b.battle_id]=self._store(c,b,e,force_full=force_full,verified_entry=verified_entry)
                except Exception as exc:
                    c.execute('ROLLBACK TO compact_row')
                    errors[b.battle_id]=str(exc)
                finally:c.execute('RELEASE compact_row')
            self._trim_reviews(c)
            updated={bid:(r['payload_sha'],r['version']) for bid in tiers if bid not in errors
                     if (r:=c.execute('SELECT payload_sha,version FROM capture_receipt WHERE battle_id=?',(bid,)).fetchone())}
        # Only ACK fingerprints after transaction commit.
        self._digests.update(updated)
        return errors,tiers

    def _store(self,c,b,e,*,force_full=False,verified_entry=False):
        sha,raw=payload_digest(e);now=time.time();bid=str(b.battle_id);tier='full' if force_full else tier_for(b)
        previous=c.execute('SELECT * FROM capture_receipt WHERE battle_id=?',(bid,)).fetchone()
        old=c.execute('SELECT has_detail,source_profile FROM battle WHERE battle_id=?',(bid,)).fetchone()
        identity=canonical_id(b)
        if c.execute('SELECT 1 FROM sealed_battle WHERE battle_id=?',(bid,)).fetchone():
            return 'protected'
        if previous and previous['canonical_id']!=identity:
            before_server=previous['canonical_id'].split('|',1)[0]
            after_server=identity.split('|',1)[0]
            if before_server!='?' and after_server!='?' and before_server!=after_server:
                raise ValueError('区服/身份冲突，拒绝覆盖')
            if after_server=='?':identity=previous['canonical_id']
        if previous and previous['payload_sha']==sha and previous['version']==POLICY_VERSION and not (force_full and previous['tier']!='full'):
            return previous['tier']
        # Historical rows, captured details, cloud shadows, and full profiles are
        # protected. Never clear them just to satisfy a lower-quality scan.
        managed=bool(previous and previous['managed'] and previous['tier'] in ('light','review'))
        protected=old and (not managed or old['has_detail'] or c.execute(
            'SELECT 1 FROM detail_capture WHERE battle_id=?',(bid,)).fetchone() or c.execute(
            'SELECT 1 FROM capture_profile WHERE battle_id=?',(bid,)).fetchone() or c.execute(
            'SELECT 1 FROM unit WHERE battle_id=?',(bid,)).fetchone())
        if protected:
            if not previous:
                return 'protected'
            if previous['tier']=='full':
                return 'full'  # immutable full identity; do not downgrade
            c.execute("UPDATE capture_receipt SET payload_sha=?,tier='protected',managed=0,version=?,updated_at=? WHERE battle_id=?",
                      (sha,POLICY_VERSION,now,bid))
            return 'protected'
        tier_rank={'receipt':0,'review':1,'light':2,'full':3}
        if managed and tier_rank.get(tier,0)<tier_rank.get(previous['tier'],0):
            # A later partial response must not overwrite a stronger chronology.
            c.execute('UPDATE capture_receipt SET payload_sha=?,version=?,updated_at=? WHERE battle_id=?',
                      (sha,POLICY_VERSION,now,bid))
            return previous['tier']
        if tier=='full':
            if managed:
                # Only our lightweight hierarchy has no units/traits/evidence.
                c.execute('DELETE FROM team_side WHERE battle_id=?',(bid,))
                c.execute('DELETE FROM battle WHERE battle_id=?',(bid,))
            self.db.upsert_battle(b,e,connection=c,entry_verified=verified_entry)
            c.execute('DELETE FROM capture_review WHERE battle_id=?',(bid,))
        elif tier in ('light','review'):
            values={f.name:getattr(b,f.name) for f in fields(b) if f.name not in ('attack_side','defend_side')}
            self.db._upsert(c,'battle',values,('battle_id',))
            if managed:c.execute('DELETE FROM team_side WHERE battle_id=?',(bid,))
            for s in (b.attack_side,b.defend_side):
                if s is None:continue
                values={f.name:getattr(s,f.name) for f in fields(s) if f.name not in ('units','config_dict')}
                values.update(battle_id=bid,hero_ids=json.dumps(s.hero_ids),positions=json.dumps(s.positions),
                              config_json='{}',config_skill='',config_gear='',config_trait='',
                              config_skill_gear='',config_all='')
                self.db._upsert(c,'team_side',values,('battle_id','side'))
            if tier=='review' and len(raw)<=REVIEW_ITEM_BYTES:
                c.execute('INSERT INTO capture_review VALUES(?,?,?) ON CONFLICT(battle_id) DO UPDATE SET '
                          'payload_z=excluded.payload_z,expires_at=excluded.expires_at',
                          (bid,zlib.compress(raw),now+REVIEW_TTL))
            else:c.execute('DELETE FROM capture_review WHERE battle_id=?',(bid,))
        c.execute('INSERT INTO capture_receipt VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(battle_id) DO UPDATE SET '
                  'canonical_id=excluded.canonical_id,payload_sha=excluded.payload_sha,tier=excluded.tier,'
                  'reason=excluded.reason,version=excluded.version,updated_at=excluded.updated_at,managed=excluded.managed',
                  (bid,identity,sha,tier,str(b.review_reason or '')[:240],POLICY_VERSION,now,int(tier in ('light','review'))))
        return tier

    @staticmethod
    def _trim_reviews(c):
        # Only expires this feature's explicitly temporary payloads, never
        # battle/team_side/capture_profile/archive/other historical records.
        c.execute('DELETE FROM capture_review WHERE expires_at<?',(time.time(),))
        total=0
        for i,r in enumerate(c.execute('SELECT battle_id,LENGTH(payload_z) size FROM capture_review ORDER BY expires_at DESC,battle_id').fetchall()):
            total+=r['size']
            if i>=REVIEW_MAX_ROWS or total>REVIEW_MAX_BYTES:
                c.execute('DELETE FROM capture_review WHERE battle_id=?',(r['battle_id'],))


def storage_audit(path):
    """Read-only dry run: logical payload sizes != guaranteed physical savings."""
    path=Path(path)
    from contextlib import closing
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True)) as c:
        c.row_factory=sqlite3.Row
        c.execute('PRAGMA query_only=ON')
        tables={r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        groups=[dict(r) for r in c.execute('SELECT qualify_status,COUNT(*) n FROM battle GROUP BY qualify_status')]
        profiles=[]
        if 'capture_profile' in tables:
            profiles=[dict(r) for r in c.execute('SELECT b.qualify_status,COUNT(*) n,SUM(LENGTH(CAST(p.entry_json AS BLOB))) bytes '
                       'FROM capture_profile p JOIN battle b USING(battle_id) GROUP BY b.qualify_status')]
        protected=c.execute('SELECT COUNT(*) FROM battle WHERE has_detail=1').fetchone()[0]
        page=c.execute('PRAGMA page_size').fetchone()[0]
        free=c.execute('PRAGMA freelist_count').fetchone()[0]*page
        candidate=c.execute("SELECT COUNT(*),COALESCE(SUM(LENGTH(CAST(p.entry_json AS BLOB))),0) FROM capture_profile p "
            "JOIN battle b USING(battle_id) WHERE b.is_strict_qualify=0 AND b.has_detail=0 "
            "AND b.qualify_status IN ('excluded','non_standard') "
            "AND NOT EXISTS(SELECT 1 FROM detail_capture d WHERE d.battle_id=b.battle_id)").fetchone() if 'capture_profile' in tables and 'detail_capture' in tables else (0,0)
        review=c.execute('SELECT COUNT(*),COALESCE(SUM(LENGTH(payload_z)),0) FROM capture_review').fetchone() if 'capture_review' in tables else (0,0)
    files={}
    for name in ('captures','logs','detail_archive'):
        folder=path.parent/name;total=count=0;truncated=False
        if folder.is_dir():
            for p in folder.rglob('*'):
                if count>=10000:truncated=True;break
                try:
                    if p.is_file() and not p.is_symlink():total+=p.stat().st_size;count+=1
                except OSError:pass
        files[name]={'bytes':total,'files':count,'truncated':truncated}
    return {'db_bytes':path.stat().st_size,'wal_bytes':Path(str(path)+'-wal').stat().st_size if Path(str(path)+'-wal').exists() else 0,
            'free_bytes':free,'groups':groups,'profile_groups':profiles,'protected':protected,
            'candidate_count':candidate[0],'candidate_payload_bytes':candidate[1],
            'review_count':review[0],'review_bytes':review[1],'folders':files}


def audit_text(r):
    mib=lambda n:f'{n/1048576:.2f} MiB'
    lines=['存储体检 / 清理预览（只读，不删除、不VACUUM）',
           f"数据库 {mib(r['db_bytes'])}｜WAL {mib(r['wal_bytes'])}｜库内可复用空闲页 {mib(r['free_bytes'])}",
           f"已有详情证据 {r['protected']} 场，默认保护",'', '资格数量：']
    lines += [f"  {g['qualify_status']}: {g['n']:,}" for g in r['groups']]
    lines += ['', '原始概要正文逻辑字节（不含索引，不等于文件缩小量）：']
    lines += [f"  {g['qualify_status']}: {g['n']:,}份 / {mib(g['bytes'] or 0)}" for g in r['profile_groups']]
    lines += [f"\n可讨论精简候选：{r['candidate_count']:,}份非主力且无详情概要正文 / {mib(r['candidate_payload_bytes'])}",
              '影响：清理正文后将失去原始复核、修复回算及重放/导出能力；本版不执行清理。',
              f"待核验临时区：{r['review_count']:,}份 / {mib(r['review_bytes'])}（仅新精简采集创建；7天/1000份/16MiB上限）",'', '附属文件：']
    lines += [f"  {n}: {v['files']}文件 / {mib(v['bytes'])}"+('（扫描截断）' if v['truncated'] else '') for n,v in r['folders'].items()]
    lines += ['\n精简采集：合格主力完整保存；非主力仅轻摘要；待核验短期压缩；确定NPC/AI仅指纹。',
              '既有战报不因选择精简模式被清除；新数据省空间，旧数据库不会立刻缩小。']
    return '\n'.join(lines)
