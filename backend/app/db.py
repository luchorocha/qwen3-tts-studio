"""SQLite persistence layer (stdlib sqlite3, no ORM)."""
from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator

from .config import DATA_DIR

DB_PATH = DATA_DIR / "app.db"

SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS voices (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    speaker_name TEXT NOT NULL DEFAULT '',
    language TEXT NOT NULL DEFAULT 'Spanish',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS voice_references (
    id TEXT PRIMARY KEY,
    voice_id TEXT NOT NULL REFERENCES voices(id) ON DELETE CASCADE,
    original_filename TEXT NOT NULL DEFAULT '',
    original_path TEXT NOT NULL DEFAULT '',
    wav_path TEXT NOT NULL,
    duration_sec REAL NOT NULL DEFAULT 0,
    sample_rate INTEGER NOT NULL DEFAULT 24000,
    transcript TEXT NOT NULL DEFAULT '',
    emotion_tag TEXT NOT NULL DEFAULT '',
    delivery_tag TEXT NOT NULL DEFAULT '',
    is_default INTEGER NOT NULL DEFAULT 0,
    x_vector_only INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_refs_voice ON voice_references(voice_id);

CREATE TABLE IF NOT EXISTS generations (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL DEFAULT 'single',
    project_id TEXT,
    line_id TEXT,
    voice_id TEXT,
    reference_id TEXT,
    preset_speaker TEXT NOT NULL DEFAULT '',
    model_id TEXT NOT NULL,
    device TEXT NOT NULL DEFAULT 'cpu',
    text TEXT NOT NULL,
    language TEXT NOT NULL DEFAULT 'Spanish',
    emotion TEXT NOT NULL DEFAULT '',
    delivery TEXT NOT NULL DEFAULT '',
    effective_instruction TEXT NOT NULL DEFAULT '',
    params_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'queued',
    progress REAL NOT NULL DEFAULT 0,
    stage TEXT NOT NULL DEFAULT 'queued',
    error TEXT,
    audio_path TEXT,
    duration_sec REAL,
    load_ms REAL,
    prompt_ms REAL,
    talker_ms REAL,
    decode_ms REAL,
    total_ms REAL,
    rtf REAL,
    tokens INTEGER,
    peak_rss_mb REAL,
    seed INTEGER,
    created_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_gen_status ON generations(status, created_at);
CREATE INDEX IF NOT EXISTS idx_gen_project ON generations(project_id);
CREATE INDEX IF NOT EXISTS idx_gen_line ON generations(line_id);

CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    base_model_id TEXT NOT NULL DEFAULT '',
    silence_sec REAL NOT NULL DEFAULT 0.6,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS characters (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    voice_id TEXT REFERENCES voices(id) ON DELETE SET NULL,
    preset_speaker TEXT NOT NULL DEFAULT '',
    color TEXT NOT NULL DEFAULT '#6366f1',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chars_project ON characters(project_id);

CREATE TABLE IF NOT EXISTS lines (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    position INTEGER NOT NULL DEFAULT 0,
    character_id TEXT REFERENCES characters(id) ON DELETE SET NULL,
    text TEXT NOT NULL DEFAULT '',
    language TEXT NOT NULL DEFAULT 'Spanish',
    emotion TEXT NOT NULL DEFAULT '',
    delivery TEXT NOT NULL DEFAULT '',
    params_json TEXT NOT NULL DEFAULT '{}',
    model_id TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',
    progress REAL NOT NULL DEFAULT 0,
    stage TEXT NOT NULL DEFAULT 'idle',
    current_generation_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_lines_project ON lines(project_id, position);

CREATE TABLE IF NOT EXISTS project_exports (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    file_path TEXT NOT NULL,
    zip_path TEXT NOT NULL DEFAULT '',
    silence_sec REAL NOT NULL DEFAULT 0.6,
    duration_sec REAL NOT NULL DEFAULT 0,
    manifest_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_exports_project ON project_exports(project_id);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def new_id() -> str:
    return uuid.uuid4().hex


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with connect() as conn:
        conn.executescript(SCHEMA)


def get_setting(key: str, default: str | None = None) -> str | None:
    with connect() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(key: str, value: str) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO settings(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )


def _row(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


def _rows(rows: list[sqlite3.Row]) -> list[dict[str, Any]]:
    return [dict(r) for r in rows]


# --------------------------------------------------------------------------
# Voices & references
# --------------------------------------------------------------------------

def list_voices() -> list[dict]:
    with connect() as conn:
        voices = _rows(conn.execute("SELECT * FROM voices ORDER BY created_at DESC").fetchall())
        for v in voices:
            refs = _rows(
                conn.execute(
                    "SELECT * FROM voice_references WHERE voice_id=? ORDER BY is_default DESC, created_at ASC",
                    (v["id"],),
                ).fetchall()
            )
            v["references"] = refs
    return voices


def get_voice(voice_id: str) -> dict | None:
    with connect() as conn:
        v = _row(conn.execute("SELECT * FROM voices WHERE id=?", (voice_id,)).fetchone())
        if not v:
            return None
        v["references"] = _rows(
            conn.execute(
                "SELECT * FROM voice_references WHERE voice_id=? ORDER BY is_default DESC, created_at ASC",
                (voice_id,),
            ).fetchall()
        )
    return v


def create_voice(name: str, description: str = "", speaker_name: str = "", language: str = "Spanish") -> dict:
    vid = new_id()
    ts = now_iso()
    with connect() as conn:
        conn.execute(
            "INSERT INTO voices(id,name,description,speaker_name,language,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
            (vid, name, description, speaker_name or name, language, ts, ts),
        )
    return get_voice(vid)  # type: ignore[return-value]


def update_voice(voice_id: str, fields: dict) -> dict | None:
    allowed = {"name", "description", "speaker_name", "language"}
    sets, vals = [], []
    for key in allowed:
        if key in fields and fields[key] is not None:
            sets.append(f"{key}=?")
            vals.append(fields[key])
    if not sets:
        return get_voice(voice_id)
    sets.append("updated_at=?")
    vals.append(now_iso())
    vals.append(voice_id)
    with connect() as conn:
        cur = conn.execute(f"UPDATE voices SET {', '.join(sets)} WHERE id=?", vals)
        if cur.rowcount == 0:
            return None
    return get_voice(voice_id)


def delete_voice(voice_id: str) -> bool:
    with connect() as conn:
        cur = conn.execute("DELETE FROM voices WHERE id=?", (voice_id,))
        return cur.rowcount > 0


def list_references(voice_id: str) -> list[dict]:
    with connect() as conn:
        return _rows(
            conn.execute(
                "SELECT * FROM voice_references WHERE voice_id=? ORDER BY is_default DESC, created_at ASC",
                (voice_id,),
            ).fetchall()
        )


def get_reference(ref_id: str) -> dict | None:
    with connect() as conn:
        return _row(conn.execute("SELECT * FROM voice_references WHERE id=?", (ref_id,)).fetchone())


def create_reference(voice_id: str, data: dict) -> dict:
    rid = new_id()
    ts = now_iso()
    with connect() as conn:
        if data.get("is_default"):
            conn.execute("UPDATE voice_references SET is_default=0 WHERE voice_id=?", (voice_id,))
        count = conn.execute(
            "SELECT COUNT(*) AS c FROM voice_references WHERE voice_id=?", (voice_id,)
        ).fetchone()["c"]
        is_default = 1 if (data.get("is_default") or count == 0) else 0
        conn.execute(
            """INSERT INTO voice_references
            (id,voice_id,original_filename,original_path,wav_path,duration_sec,sample_rate,transcript,
             emotion_tag,delivery_tag,is_default,x_vector_only,created_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                rid,
                voice_id,
                data.get("original_filename", ""),
                data.get("original_path", ""),
                data["wav_path"],
                data.get("duration_sec", 0),
                data.get("sample_rate", 24000),
                data.get("transcript", ""),
                data.get("emotion_tag", ""),
                data.get("delivery_tag", ""),
                is_default,
                int(bool(data.get("x_vector_only", False))),
                ts,
            ),
        )
        conn.execute("UPDATE voices SET updated_at=? WHERE id=?", (ts, voice_id))
    return get_reference(rid)  # type: ignore[return-value]


def update_reference(ref_id: str, fields: dict) -> dict | None:
    ref = get_reference(ref_id)
    if not ref:
        return None
    allowed = {"transcript", "emotion_tag", "delivery_tag", "x_vector_only"}
    sets, vals = [], []
    for key in allowed:
        if key in fields and fields[key] is not None:
            sets.append(f"{key}=?")
            vals.append(int(bool(fields[key])) if key == "x_vector_only" else fields[key])
    with connect() as conn:
        if "is_default" in fields and fields["is_default"] is not None:
            if fields["is_default"]:
                conn.execute("UPDATE voice_references SET is_default=0 WHERE voice_id=?", (ref["voice_id"],))
                sets.append("is_default=?")
                vals.append(1)
            else:
                # Only clear if another default exists.
                other = conn.execute(
                    "SELECT COUNT(*) AS c FROM voice_references WHERE voice_id=? AND id<>? AND is_default=1",
                    (ref["voice_id"], ref_id),
                ).fetchone()["c"]
                if other:
                    sets.append("is_default=?")
                    vals.append(0)
        if sets:
            vals.append(ref_id)
            conn.execute(f"UPDATE voice_references SET {', '.join(sets)} WHERE id=?", vals)
            conn.execute("UPDATE voices SET updated_at=? WHERE id=?", (now_iso(), ref["voice_id"]))
    return get_reference(ref_id)


def delete_reference(ref_id: str) -> dict | None:
    ref = get_reference(ref_id)
    if not ref:
        return None
    with connect() as conn:
        conn.execute("DELETE FROM voice_references WHERE id=?", (ref_id,))
        if ref["is_default"]:
            nxt = conn.execute(
                "SELECT id FROM voice_references WHERE voice_id=? ORDER BY created_at ASC LIMIT 1",
                (ref["voice_id"],),
            ).fetchone()
            if nxt:
                conn.execute("UPDATE voice_references SET is_default=1 WHERE id=?", (nxt["id"],))
        conn.execute("UPDATE voices SET updated_at=? WHERE id=?", (now_iso(), ref["voice_id"]))
    return ref


def select_reference(voice_id: str, emotion: str = "", delivery: str = "") -> tuple[dict | None, bool]:
    """Pick the best reference for requested direction.

    Returns (reference, matched_direction). Direction-tagged variants win over
    the default reference; otherwise the default is used with matched=False.
    """
    refs = list_references(voice_id)
    if not refs:
        return None, False
    emo = (emotion or "").strip().lower()
    dele = (delivery or "").strip().lower()
    best = None
    best_score = -1
    best_matched = False
    for ref in refs:
        score = 0
        matched = False
        rt_emo = (ref.get("emotion_tag") or "").strip().lower()
        rt_del = (ref.get("delivery_tag") or "").strip().lower()
        if emo and rt_emo == emo:
            score += 4
            matched = True
        if dele and rt_del == dele:
            score += 4
            matched = True
        if ref.get("is_default"):
            score += 1
        if score > best_score:
            best, best_score, best_matched = ref, score, matched
    return best, best_matched


# --------------------------------------------------------------------------
# Generations / job queue
# --------------------------------------------------------------------------

class LineConflict(Exception):
    """The line changed or another request claimed it before enqueue."""


def create_generation(data: dict, line: dict | None = None) -> dict:
    gid = new_id()
    ts = now_iso()
    with connect() as conn:
        conn.execute(
            """INSERT INTO generations
            (id,kind,project_id,line_id,voice_id,reference_id,preset_speaker,model_id,device,text,language,
             emotion,delivery,effective_instruction,params_json,status,progress,stage,seed,created_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                gid,
                data.get("kind", "single"),
                data.get("project_id"),
                data.get("line_id"),
                data.get("voice_id"),
                data.get("reference_id"),
                data.get("preset_speaker", ""),
                data["model_id"],
                data.get("device", "cpu"),
                data["text"],
                data.get("language", "Spanish"),
                data.get("emotion", ""),
                data.get("delivery", ""),
                data.get("effective_instruction", ""),
                json.dumps(data.get("params", {}), ensure_ascii=False),
                "queued",
                0,
                "queued",
                data.get("seed"),
                ts,
            ),
        )
        if line is not None:
            # The insert holds SQLite's writer lock. Roll it back if the snapshot
            # used to prepare this job is stale, even if the other job finished.
            claim = conn.execute(
                """UPDATE lines SET current_generation_id=?, status='queued',
                          progress=0, stage='queued', updated_at=?
                   WHERE id=? AND project_id=? AND status NOT IN ('queued','generating')
                     AND current_generation_id IS ? AND character_id=?
                     AND text=? AND language=? AND emotion=? AND delivery=? AND params_json=?
                     AND EXISTS (SELECT 1 FROM characters c
                                 WHERE c.id=lines.character_id AND c.project_id=lines.project_id
                                   AND c.voice_id IS ? AND c.preset_speaker=?)""",
                (gid, ts, line["id"], data["project_id"], line["current_generation_id"],
                 line["character_id"], line["text"], line["language"], line["emotion"],
                 line["delivery"], line["params_json"], data.get("voice_id"), data["preset_speaker"]),
            )
            if not claim.rowcount:
                raise LineConflict("Line changed or is already being generated")
    return get_generation(gid)  # type: ignore[return-value]


def get_generation(gen_id: str) -> dict | None:
    with connect() as conn:
        return _row(conn.execute("SELECT * FROM generations WHERE id=?", (gen_id,)).fetchone())


def list_generations(
    limit: int = 50,
    offset: int = 0,
    kind: str | None = None,
    status: str | None = None,
    voice_id: str | None = None,
    project_id: str | None = None,
    line_id: str | None = None,
    model_id: str | None = None,
    q: str | None = None,
) -> tuple[list[dict], int]:
    where, vals = [], []
    for key, val in [
        ("kind", kind),
        ("status", status),
        ("voice_id", voice_id),
        ("project_id", project_id),
        ("line_id", line_id),
        ("model_id", model_id),
    ]:
        if val:
            where.append(f"{key}=?")
            vals.append(val)
    if q:
        # instr() keeps user input out of LIKE-pattern semantics (%/_).
        where.append("instr(lower(text), lower(?)) > 0")
        vals.append(q)
    clause = f"WHERE {' AND '.join(where)}" if where else ""
    with connect() as conn:
        total = conn.execute(f"SELECT COUNT(*) AS c FROM generations {clause}", vals).fetchone()["c"]
        rows = _rows(
            conn.execute(
                f"SELECT * FROM generations {clause} ORDER BY created_at DESC, rowid DESC LIMIT ? OFFSET ?",
                [*vals, limit, offset],
            ).fetchall()
        )
    return rows, total


def update_generation(gen_id: str, fields: dict | None = None, **kwargs) -> None:
    allowed = {
        "status", "progress", "stage", "error", "audio_path", "duration_sec", "load_ms",
        "prompt_ms", "talker_ms", "decode_ms", "total_ms", "rtf", "tokens", "peak_rss_mb",
        "started_at", "finished_at", "reference_id", "effective_instruction", "device", "seed",
    }
    merged = dict(fields or {})
    merged.update(kwargs)
    sets, vals = [], []
    for key, val in merged.items():
        if key in allowed:
            sets.append(f"{key}=?")
            vals.append(val)
    if not sets:
        return
    vals.append(gen_id)
    with connect() as conn:
        conn.execute(f"UPDATE generations SET {', '.join(sets)} WHERE id=?", vals)


def next_queued_generation(prefer_model: str | None = None) -> dict | None:
    with connect() as conn:
        if prefer_model:
            row = conn.execute(
                "SELECT * FROM generations WHERE status='queued' AND model_id=? ORDER BY created_at ASC, rowid ASC LIMIT 1",
                (prefer_model,),
            ).fetchone()
            if row:
                return dict(row)
        row = conn.execute(
            "SELECT * FROM generations WHERE status='queued' ORDER BY created_at ASC, rowid ASC LIMIT 1"
        ).fetchone()
        return _row(row)


def recover_interrupted() -> list[str]:
    """Mark in-flight jobs as interrupted on startup; queued jobs stay queued."""
    interrupted: list[str] = []
    ts = now_iso()
    with connect() as conn:
        rows = conn.execute("SELECT id, line_id FROM generations WHERE status='generating'").fetchall()
        for row in rows:
            interrupted.append(row["id"])
            conn.execute(
                "UPDATE generations SET status='error', error=?, stage='interrupted', finished_at=? WHERE id=?",
                ("Interrupted by application restart", ts, row["id"]),
            )
            if row["line_id"]:
                conn.execute(
                    "UPDATE lines SET status='error', stage='interrupted', progress=0 WHERE id=? AND current_generation_id=?",
                    (row["line_id"], row["id"]),
                )
        # Lines marked queued/generating whose generation no longer exists as queued.
        conn.execute(
            """UPDATE lines SET status='pending', stage='idle', progress=0
               WHERE status IN ('queued','generating')
                 AND (current_generation_id IS NULL OR current_generation_id NOT IN
                      (SELECT id FROM generations WHERE status='queued'))"""
        )
        # Older releases could attach a historical take to an edited line.
        conn.execute(
            """UPDATE lines SET current_generation_id=NULL, status='pending',
                      stage='idle', progress=0, updated_at=?
               WHERE EXISTS (
                   SELECT 1 FROM generations g LEFT JOIN characters c ON c.id=lines.character_id
                   WHERE g.id=lines.current_generation_id AND (
                       g.text<>lines.text OR g.language<>lines.language OR
                       g.emotion<>lines.emotion OR g.delivery<>lines.delivery OR
                       g.voice_id IS NOT c.voice_id OR g.preset_speaker IS NOT c.preset_speaker
                   )
               )""",
            (ts,),
        )
    return interrupted


def cancel_generation(gen_id: str) -> dict | None:
    """Cancel a still-queued generation. Returns None if it does not exist.

    Raises ValueError when the job has already been claimed by the worker
    (status no longer `queued`) so callers can answer 409. The conditional
    UPDATE is what makes the cancel/claim race safe: exactly one side wins.
    """
    gen = get_generation(gen_id)
    if not gen:
        return None
    if gen["status"] != "queued":
        raise ValueError(
            f"Generation is {gen['status']} and can no longer be cancelled"
            + ("; wait for it to finish, then delete it" if gen["status"] == "generating" else "")
        )
    with connect() as conn:
        cur = conn.execute(
            "UPDATE generations SET status='error', stage='cancelled', error='Cancelled by user', "
            "finished_at=? WHERE id=? AND status='queued'",
            (now_iso(), gen_id),
        )
        if not cur.rowcount:
            raise ValueError("Generation was claimed by the worker before it could be cancelled")
        if gen.get("line_id"):
            conn.execute(
                "UPDATE lines SET current_generation_id=NULL, status='pending', progress=0, stage='idle', "
                "updated_at=? WHERE id=? AND current_generation_id=?",
                (now_iso(), gen["line_id"], gen_id),
            )
    return get_generation(gen_id)


def delete_generation(gen_id: str) -> dict | None:
    gen = get_generation(gen_id)
    if not gen:
        return None
    if gen["status"] in ("queued", "generating"):
        raise ValueError("Cannot delete an active generation")
    with connect() as conn:
        conn.execute("DELETE FROM generations WHERE id=?", (gen_id,))
        conn.execute(
            "UPDATE lines SET current_generation_id=NULL, status='pending', progress=0, stage='idle' WHERE current_generation_id=?",
            (gen_id,),
        )
    return gen


# --------------------------------------------------------------------------
# Projects, characters, lines, exports
# --------------------------------------------------------------------------

def list_projects() -> list[dict]:
    with connect() as conn:
        projects = _rows(conn.execute("SELECT * FROM projects ORDER BY updated_at DESC").fetchall())
        for p in projects:
            p["character_count"] = conn.execute(
                "SELECT COUNT(*) AS c FROM characters WHERE project_id=?", (p["id"],)
            ).fetchone()["c"]
            p["line_count"] = conn.execute(
                "SELECT COUNT(*) AS c FROM lines WHERE project_id=?", (p["id"],)
            ).fetchone()["c"]
            p["done_count"] = conn.execute(
                "SELECT COUNT(*) AS c FROM lines WHERE project_id=? AND status='done'", (p["id"],)
            ).fetchone()["c"]
    return projects


def get_project(project_id: str) -> dict | None:
    with connect() as conn:
        p = _row(conn.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone())
        if not p:
            return None
        p["characters"] = _rows(
            conn.execute("SELECT * FROM characters WHERE project_id=? ORDER BY created_at ASC", (project_id,)).fetchall()
        )
        p["lines"] = _rows(
            conn.execute("SELECT * FROM lines WHERE project_id=? ORDER BY position ASC, created_at ASC", (project_id,)).fetchall()
        )
        p["exports"] = _rows(
            conn.execute("SELECT * FROM project_exports WHERE project_id=? ORDER BY created_at DESC", (project_id,)).fetchall()
        )
    return p


def create_project(title: str, description: str = "", base_model_id: str = "", silence_sec: float = 0.6) -> dict:
    pid = new_id()
    ts = now_iso()
    with connect() as conn:
        conn.execute(
            "INSERT INTO projects(id,title,description,base_model_id,silence_sec,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
            (pid, title, description, base_model_id, silence_sec, ts, ts),
        )
    return get_project(pid)  # type: ignore[return-value]


def update_project(project_id: str, fields: dict) -> dict | None:
    allowed = {"title", "description", "base_model_id", "silence_sec"}
    sets, vals = [], []
    for key in allowed:
        if key in fields and fields[key] is not None:
            sets.append(f"{key}=?")
            vals.append(fields[key])
    if sets:
        sets.append("updated_at=?")
        vals.append(now_iso())
        vals.append(project_id)
        with connect() as conn:
            conn.execute(f"UPDATE projects SET {', '.join(sets)} WHERE id=?", vals)
    return get_project(project_id)


def delete_project(project_id: str) -> dict | None:
    project = get_project(project_id)
    if not project:
        return None
    with connect() as conn:
        conn.execute(
            "UPDATE generations SET project_id=NULL, line_id=NULL WHERE project_id=?", (project_id,)
        )
        conn.execute("DELETE FROM projects WHERE id=?", (project_id,))
    return project


def get_character(char_id: str) -> dict | None:
    with connect() as conn:
        return _row(conn.execute("SELECT * FROM characters WHERE id=?", (char_id,)).fetchone())


def create_character(
    project_id: str, name: str, voice_id: str | None = None, preset_speaker: str = "", color: str = "#6366f1"
) -> dict:
    cid = new_id()
    with connect() as conn:
        conn.execute(
            "INSERT INTO characters(id,project_id,name,voice_id,preset_speaker,color,created_at) VALUES(?,?,?,?,?,?,?)",
            (cid, project_id, name, voice_id or None, preset_speaker or "", color, now_iso()),
        )
        conn.execute("UPDATE projects SET updated_at=? WHERE id=?", (now_iso(), project_id))
    return get_character(cid)  # type: ignore[return-value]


def update_character(char_id: str, fields: dict) -> dict | None:
    fields = dict(fields)
    if fields.get("voice_id"):
        fields["preset_speaker"] = ""
    elif fields.get("preset_speaker"):
        fields["voice_id"] = None
    if "preset_speaker" in fields:
        fields["preset_speaker"] = fields["preset_speaker"] or ""
    if "voice_id" in fields:
        fields["voice_id"] = fields["voice_id"] or None
    allowed = {"name", "voice_id", "preset_speaker", "color"}
    sets, vals = [], []
    for key in allowed:
        if key in fields:
            sets.append(f"{key}=?")
            vals.append(fields[key])
    if sets:
        vals.append(char_id)
        with connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            old = conn.execute(
                "SELECT voice_id, preset_speaker FROM characters WHERE id=?", (char_id,)
            ).fetchone()
            if old is None:
                return None
            conn.execute(f"UPDATE characters SET {', '.join(sets)} WHERE id=?", vals)
            if any(key in fields and fields[key] != old[key] for key in old.keys()):
                conn.execute(
                    """UPDATE lines SET current_generation_id=NULL, status='pending',
                              progress=0, stage='idle', updated_at=? WHERE character_id=?""",
                    (now_iso(), char_id),
                )
    return get_character(char_id)


def delete_character(char_id: str) -> bool:
    with connect() as conn:
        cur = conn.execute("DELETE FROM characters WHERE id=?", (char_id,))
        return cur.rowcount > 0


def get_line(line_id: str) -> dict | None:
    with connect() as conn:
        return _row(conn.execute("SELECT * FROM lines WHERE id=?", (line_id,)).fetchone())


def list_lines(project_id: str) -> list[dict]:
    with connect() as conn:
        return _rows(
            conn.execute(
                "SELECT * FROM lines WHERE project_id=? ORDER BY position ASC, created_at ASC", (project_id,)
            ).fetchall()
        )


def create_line(project_id: str, character_id: str | None, text: str, language: str, emotion: str, delivery: str, params: dict | None = None, model_id: str = "") -> dict:
    lid = new_id()
    ts = now_iso()
    with connect() as conn:
        pos = conn.execute(
            "SELECT COALESCE(MAX(position), -1) + 1 AS p FROM lines WHERE project_id=?", (project_id,)
        ).fetchone()["p"]
        conn.execute(
            """INSERT INTO lines(id,project_id,position,character_id,text,language,emotion,delivery,params_json,
               model_id,status,progress,stage,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                lid, project_id, pos, character_id, text, language, emotion, delivery,
                json.dumps(params or {}, ensure_ascii=False), model_id, "pending", 0, "idle", ts, ts,
            ),
        )
        conn.execute("UPDATE projects SET updated_at=? WHERE id=?", (ts, project_id))
    return get_line(lid)  # type: ignore[return-value]


def update_line(line_id: str, fields: dict, clear_audio: bool = False) -> dict | None:
    allowed = {"character_id", "text", "language", "emotion", "delivery", "params_json",
               "model_id", "status", "progress", "stage", "current_generation_id", "position"}
    sets, vals = [], []
    for key in allowed:
        if key in fields:
            sets.append(f"{key}=?")
            vals.append(fields[key])
    if clear_audio:
        sets.extend(["current_generation_id=NULL", "status='pending'", "progress=0", "stage='idle'"])
    if sets:
        sets.append("updated_at=?")
        vals.append(now_iso())
        vals.append(line_id)
        with connect() as conn:
            conn.execute(f"UPDATE lines SET {', '.join(sets)} WHERE id=?", vals)
    return get_line(line_id)


def delete_line(line_id: str) -> bool:
    line = get_line(line_id)
    if not line:
        return False
    with connect() as conn:
        conn.execute("DELETE FROM lines WHERE id=?", (line_id,))
        others = conn.execute(
            "SELECT id FROM lines WHERE project_id=? ORDER BY position ASC, created_at ASC", (line["project_id"],)
        ).fetchall()
        for idx, row in enumerate(others):
            conn.execute("UPDATE lines SET position=? WHERE id=?", (idx, row["id"]))
        conn.execute("UPDATE projects SET updated_at=? WHERE id=?", (now_iso(), line["project_id"]))
    return True


def reorder_lines(project_id: str, line_ids: list[str]) -> list[dict]:
    existing = {l["id"] for l in list_lines(project_id)}
    if set(line_ids) != existing or len(line_ids) != len(existing):
        raise ValueError("line_ids must contain exactly the lines of the project")
    with connect() as conn:
        for idx, lid in enumerate(line_ids):
            conn.execute("UPDATE lines SET position=? WHERE id=? AND project_id=?", (idx, lid, project_id))
        conn.execute("UPDATE projects SET updated_at=? WHERE id=?", (now_iso(), project_id))
    return list_lines(project_id)


def create_export(project_id: str, file_path: str, zip_path: str, silence_sec: float, duration_sec: float, manifest: dict, export_id: str | None = None) -> dict:
    eid = export_id or new_id()
    with connect() as conn:
        conn.execute(
            "INSERT INTO project_exports(id,project_id,file_path,zip_path,silence_sec,duration_sec,manifest_json,created_at) VALUES(?,?,?,?,?,?,?,?)",
            (eid, project_id, file_path, zip_path, silence_sec, duration_sec, json.dumps(manifest, ensure_ascii=False), now_iso()),
        )
    return get_export(eid)  # type: ignore[return-value]


def get_export(export_id: str) -> dict | None:
    with connect() as conn:
        return _row(conn.execute("SELECT * FROM project_exports WHERE id=?", (export_id,)).fetchone())


def list_exports(project_id: str) -> list[dict]:
    with connect() as conn:
        return _rows(
            conn.execute("SELECT * FROM project_exports WHERE project_id=? ORDER BY created_at DESC", (project_id,)).fetchall()
        )


def queue_counts() -> dict[str, int]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT status, COUNT(*) AS c FROM generations GROUP BY status"
        ).fetchall()
    return {r["status"]: r["c"] for r in rows}
