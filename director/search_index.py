"""A bounded candidate index for the existing metadata search scorer."""
from functools import lru_cache
from hashlib import blake2b
from unicodedata import unidata_version


MAX_CANDIDATES = 4096
MAX_ANCHORS = 8
# Change the format version if the search fields or word projection change.
INDEX_VERSION = "1:" + unidata_version


@lru_cache(maxsize=8192)
def _key(token):
    # FTS5 needs one literal token per scorer token, including decimal lens
    # values and Unicode. A collision only admits an extra candidate.
    return "w" + blake2b(token.encode("utf-8"), digest_size=8).hexdigest()


def document(tokens):
    return " ".join(sorted({_key(token) for token in tokens}))


def initialize(db, project):
    if not db.execute("SELECT 1 FROM pragma_module_list WHERE name='fts5'").fetchone():
        # A different runtime can still record writes for an existing FTS index.
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='text_search_changes'").fetchone():
            _install_changes(db)
        return False
    db.execute("CREATE TABLE IF NOT EXISTS text_search_version (version TEXT PRIMARY KEY) WITHOUT ROWID")
    if current(db):
        _install_changes(db)
        return True
    db.execute("""CREATE VIRTUAL TABLE IF NOT EXISTS text_search_words USING
        fts5(tokens, content='', detail=none, columnsize=0)""")
    db.execute("""CREATE TABLE IF NOT EXISTS text_search_changes (
        id TEXT PRIMARY KEY, library_order INTEGER, payload TEXT) WITHOUT ROWID""")
    db.execute("INSERT INTO text_search_words(text_search_words) VALUES ('delete-all')")
    rows = db.execute("SELECT library_order, payload FROM active_catalog_shots")
    db.executemany("INSERT INTO text_search_words(rowid,tokens) VALUES (?,?)",
                   ((order, project(payload)) for order, payload in rows))
    _install_changes(db)
    db.execute("DELETE FROM text_search_changes")
    db.execute("DELETE FROM text_search_version")
    db.execute("INSERT INTO text_search_version VALUES (?)", (INDEX_VERSION,))
    return True


def _install_changes(db):
    conflicts = "SELECT id FROM shots WHERE rowid=NEW.rowid OR digest=NEW.digest OR origin=NEW.origin"
    operations = (
        ("insert", "shots", "SELECT NEW.id AS id UNION " + conflicts),
        ("update", "shots", "SELECT OLD.id AS id UNION SELECT NEW.id UNION " + conflicts),
        ("delete", "shots", "SELECT OLD.id AS id"),
        ("insert", "retired_catalog_shots", "SELECT NEW.id AS id"),
        ("update", "retired_catalog_shots", "SELECT OLD.id AS id UNION SELECT NEW.id"),
        ("delete", "retired_catalog_shots", "SELECT OLD.id AS id"),
        ("insert", "shot_lifecycle", "SELECT NEW.id AS id"),
        ("update", "shot_lifecycle", "SELECT OLD.id AS id UNION SELECT NEW.id"),
        ("delete", "shot_lifecycle", "SELECT OLD.id AS id"),
    )
    for operation, table, affected in operations:
        db.execute(f"""CREATE TRIGGER IF NOT EXISTS text_search_{table}_{operation}
            BEFORE {operation} ON {table} BEGIN
                INSERT INTO text_search_changes(id,library_order,payload)
                SELECT candidate.id, active.library_order, active.payload FROM ({affected}) candidate
                LEFT JOIN active_catalog_shots active ON active.id=candidate.id
                WHERE NOT EXISTS (SELECT 1 FROM text_search_changes WHERE id=candidate.id);
            END""")


def has_pending(db):
    return db.execute("SELECT 1 FROM text_search_changes LIMIT 1").fetchone() is not None


def current(db):
    return db.execute("SELECT 1 FROM text_search_version WHERE version=?", (INDEX_VERSION,)).fetchone() is not None


def flush(db, project):
    if not has_pending(db) or not current(db):
        return
    changes = """SELECT c.library_order, c.payload, s.library_order, s.payload
        FROM text_search_changes c LEFT JOIN active_catalog_shots s ON s.id=c.id
        WHERE c.library_order IS NOT s.library_order OR c.payload IS NOT s.payload"""
    # A replace can reuse a rowid. Remove all old entries before adding new ones.
    db.executemany("INSERT INTO text_search_words(text_search_words,rowid,tokens) VALUES ('delete',?,?)",
                   ((order, project(payload)) for order, payload, _, _ in db.execute(changes) if order is not None))
    db.executemany("INSERT INTO text_search_words(rowid,tokens) VALUES (?,?)",
                   ((order, project(payload)) for _, _, order, payload in db.execute(changes) if order is not None))
    db.execute("DELETE FROM text_search_changes")


def candidates(db, query):
    """An ordinary term must occur directly or via its related word group.

    Whole-title and film matches contain the exact anchor token as well. The
    caller still applies all metadata rules and ranking to the candidates.
    """
    tested = set()
    for token, related in query.terms:
        group = frozenset((token, *related))
        if group in tested:
            continue
        if len(tested) >= MAX_ANCHORS:
            break
        tested.add(group)
        expression = " OR ".join(sorted({_key(word) for word in group}))
        orders = [order for order, in db.execute("""SELECT rowid FROM text_search_words
            WHERE text_search_words MATCH ? ORDER BY rowid DESC LIMIT ?""", (expression, MAX_CANDIDATES + 1))]
        if len(orders) <= MAX_CANDIDATES:
            return orders
    return None
