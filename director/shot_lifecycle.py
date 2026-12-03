"""Reversible owner visibility for individual shots."""
import json


STATES = {"archive": "archived", "trash": "trashed", "restore": "active"}


def initialize(db):
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='shot_lifecycle'").fetchone():
        return
    db.execute("""CREATE TABLE shot_lifecycle (
        id TEXT PRIMARY KEY,
        state TEXT NOT NULL CHECK (state IN ('archived','trashed')),
        changed_at TEXT NOT NULL) WITHOUT ROWID""")
    db.execute("CREATE INDEX shot_lifecycle_state ON shot_lifecycle(state, changed_at DESC, id)")
    db.execute("DROP VIEW active_catalog_shots")
    db.execute("""CREATE VIEW active_catalog_shots AS
        SELECT rowid AS library_order, * FROM shots
        WHERE id NOT IN (SELECT id FROM retired_catalog_shots)
          AND id NOT IN (SELECT id FROM shot_lifecycle)""")


def transition(db, params, changed_at):
    action = params.get("action")
    if not isinstance(action, str) or action not in STATES:
        raise ValueError("Choose archive, trash or restore.")
    ids = params.get("ids")
    if (not isinstance(ids, list) or not 1 <= len(ids) <= 100
            or any(not isinstance(sid, str) or not sid.strip() or len(sid) > 512 for sid in ids)):
        raise ValueError("Choose 1 to 100 valid shot IDs.")
    ids = list(dict.fromkeys(ids))
    markers = ",".join("?" for _ in ids)
    current = dict(db.execute(f"""SELECT shots.id, shot_lifecycle.state
        FROM shots LEFT JOIN shot_lifecycle ON shot_lifecycle.id=shots.id
        WHERE shots.id IN ({markers})""", ids))
    if len(current) != len(ids):
        raise KeyError("One or more selected shots no longer exist.")

    state = STATES[action]
    changes = [sid for sid in ids if (current[sid] or "active") != state]
    if state == "active":
        db.executemany("DELETE FROM shot_lifecycle WHERE id=?", ((sid,) for sid in changes))
    else:
        db.executemany("""INSERT INTO shot_lifecycle(id, state, changed_at) VALUES (?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET state=excluded.state, changed_at=excluded.changed_at""",
                       ((sid, state, changed_at) for sid in changes))
    return {"ids": ids, "state": state, "changed": len(changes)}


def with_state(shot, state, changed_at):
    if state:
        shot.update(lifecycle_state=state, lifecycle_at=changed_at)
    return shot


def page(db, params, visible_shot):
    state = params.get("state")
    if state not in ("archived", "trashed"):
        raise ValueError("Choose archived or trashed shots.")
    try:
        page_number = max(1, int(params.get("page", 1)))
        limit = max(1, min(100, int(params.get("page_size", 36))))
    except (ValueError, TypeError):
        raise ValueError("Page and page_size must be numbers.") from None
    # A normal shot writer can replace metadata without affecting owner visibility.
    # Join to the catalog so a legacy workspace's orphaned state cannot appear as a shot.
    counts = {"archived": 0, "trashed": 0}
    counts.update(db.execute("""SELECT lifecycle.state, count(*) FROM shot_lifecycle AS lifecycle
        CROSS JOIN shots ON shots.id=lifecycle.id GROUP BY lifecycle.state"""))
    total = counts[state]
    offset = (page_number - 1) * limit
    shots = []
    if offset < total:
        rows = db.execute("""SELECT shots.payload, lifecycle.changed_at
            FROM shot_lifecycle AS lifecycle CROSS JOIN shots ON shots.id=lifecycle.id
            WHERE lifecycle.state=? ORDER BY lifecycle.changed_at DESC, lifecycle.id LIMIT ? OFFSET ?""",
                          (state, limit, offset))
        shots = [with_state(visible_shot(json.loads(payload)), state, changed_at) for payload, changed_at in rows]
    return dict(state=state, shots=shots, total=total, page=page_number, page_size=limit,
                pages=(total + limit - 1) // limit, counts=counts)
