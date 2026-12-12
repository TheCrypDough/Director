"""Private read state for original JPEGs entering the local ShotDeck collection."""
import json

from . import browse_index
from .catalog import browse_projection, visible_shot


MAX_SEQUENCE = 2**63 - 1
ELIGIBLE = """json_extract(s.payload, '$.provenance_kind') = 'shotdeck_reference'
    AND lower(substr(s.media, -4)) = '.jpg'
    AND instr(s.media, '/') = 0 AND instr(s.media, char(92)) = 0
    AND s.media NOT LIKE 'seed:%'"""


def initialize(catalog):
    with catalog._db() as db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='shotdeck_arrivals'").fetchone():
            return
        db.execute("""CREATE TABLE shotdeck_arrivals (
            sequence INTEGER PRIMARY KEY, active INTEGER NOT NULL, is_read INTEGER NOT NULL DEFAULT 0)""")
        db.execute("CREATE INDEX shotdeck_arrivals_active ON shotdeck_arrivals(sequence) WHERE active=1")
        db.execute("""CREATE INDEX shotdeck_arrivals_unread ON shotdeck_arrivals(sequence)
            WHERE active=1 AND is_read=0""")
        db.execute("""CREATE TABLE shotdeck_arrival_totals (
            id INTEGER PRIMARY KEY CHECK (id=1), active INTEGER NOT NULL, unread INTEGER NOT NULL)""")
        db.execute("INSERT INTO shotdeck_arrival_totals VALUES (1,0,0)")
        db.execute("""CREATE TRIGGER shotdeck_arrivals_insert AFTER INSERT ON shotdeck_arrivals
            WHEN NEW.active=1 BEGIN
                UPDATE shotdeck_arrival_totals SET active=active+1, unread=unread+1-NEW.is_read WHERE id=1;
            END""")
        db.execute("""CREATE TRIGGER shotdeck_arrivals_update AFTER UPDATE ON shotdeck_arrivals
            WHEN OLD.active<>NEW.active OR (NEW.active=1 AND OLD.is_read<>NEW.is_read) BEGIN
                UPDATE shotdeck_arrival_totals SET active=active+NEW.active-OLD.active,
                    unread=unread+NEW.active*(1-NEW.is_read)-OLD.active*(1-OLD.is_read) WHERE id=1;
            END""")
        db.execute(f"""INSERT INTO shotdeck_arrivals (sequence, active)
            SELECT f.sequence, CASE WHEN {ELIGIBLE} THEN 1 ELSE 0 END
            FROM shotdeck_feed f LEFT JOIN active_catalog_shots s ON s.id=f.shot""")
        # The catalog journal observes the final state of imports, promotions, and lifecycle changes.
        db.execute(f"""CREATE TRIGGER shotdeck_arrivals_refresh BEFORE DELETE ON browse_changes BEGIN
            INSERT INTO shotdeck_arrivals (sequence, active)
                SELECT f.sequence, CASE WHEN {ELIGIBLE} THEN 1 ELSE 0 END
                FROM shotdeck_feed f LEFT JOIN active_catalog_shots s ON s.id=f.shot WHERE f.shot=OLD.id
                ON CONFLICT(sequence) DO UPDATE SET active=excluded.active
                WHERE shotdeck_arrivals.active<>excluded.active;
            END""")


def _query_integer(params, name, default, maximum, minimum=0):
    value = params.get(name)
    if value is None:
        return default
    if (not value.isascii() or not value.isdecimal() or len(value) > 19
            or not minimum <= int(value) <= maximum):
        raise ValueError(f"{name} must be an integer between {minimum} and {maximum}.")
    return int(value)


def _counts(db):
    active, unread, latest = db.execute("""SELECT active, unread, COALESCE((
        SELECT sequence FROM shotdeck_arrivals WHERE active=1 ORDER BY sequence DESC LIMIT 1), 0)
        FROM shotdeck_arrival_totals WHERE id=1""").fetchone()
    return {"unread": unread, "latest": latest, "total": active}


def page(catalog, params):
    if params.keys() - {"view", "limit", "before"}:
        raise ValueError("Use view, limit or before to filter arrivals.")
    view = params.get("view", "all")
    if view not in ("all", "unread"):
        raise ValueError("Choose all or unread arrivals.")
    limit = _query_integer(params, "limit", 24, 100)
    before = _query_integer(params, "before", None, MAX_SEQUENCE, minimum=1)
    rows = []
    with catalog._db() as db:
        browse_index.snapshot(db, browse_projection)
        counts = _counts(db)
        if limit:
            predicates = "a.active=1"
            if view == "unread":
                predicates += " AND a.is_read=0"
            args = [limit + 1]
            if before is not None:
                predicates += " AND a.sequence<?"
                args.insert(0, before)
            rows = db.execute(f"""SELECT a.sequence, f.added_at, a.is_read, s.payload
                FROM shotdeck_arrivals a CROSS JOIN shotdeck_feed f ON f.sequence=a.sequence
                CROSS JOIN active_catalog_shots s ON s.id=f.shot
                WHERE {predicates} ORDER BY a.sequence DESC LIMIT ?""", args).fetchall()
    items = [{"sequence": sequence, "added_at": added_at, "read": bool(is_read), "shot": visible_shot(json.loads(raw))}
             for sequence, added_at, is_read, raw in rows[:limit]]
    return dict(counts, items=items, next=items[-1]["sequence"] if len(rows) > limit else None,
                total=counts["unread"] if view == "unread" else counts["total"])


def set_read(catalog, params):
    bulk = params.keys() == {"through"}
    if not bulk and (params.keys() != {"sequence", "read"} or type(params["read"]) is not bool):
        raise ValueError("Choose one arrival and its read state, or supply a through sequence.")
    sequence = params["through" if bulk else "sequence"]
    if type(sequence) is not int or not (0 if bulk else 1) <= sequence <= MAX_SEQUENCE:
        raise ValueError("Choose a valid arrival sequence.")
    with catalog._db() as db:
        browse_index.snapshot(db, browse_projection, write=True)
        if bulk:
            db.execute("UPDATE shotdeck_arrivals SET is_read=1 WHERE active=1 AND is_read=0 AND sequence<=?", (sequence,))
        else:
            if not db.execute("SELECT 1 FROM shotdeck_arrivals WHERE sequence=? AND active=1", (sequence,)).fetchone():
                raise KeyError("Arrival not found.")
            db.execute("UPDATE shotdeck_arrivals SET is_read=? WHERE sequence=? AND is_read<>?",
                       (params["read"], sequence, params["read"]))
        return _counts(db)
