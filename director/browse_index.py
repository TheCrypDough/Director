"""Durable counts and facets for browsing the newest shots."""
from collections import Counter
from functools import lru_cache


SCOPES = {None: 0, "shotdeck_reference": 1, "director_original": 2}
SCHEMA = (
    """CREATE TABLE IF NOT EXISTS browse_totals (
        scope INTEGER PRIMARY KEY, amount INTEGER NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS browse_terms (
        term INTEGER PRIMARY KEY, field TEXT NOT NULL, value TEXT NOT NULL, UNIQUE(field, value))""",
    """CREATE TABLE IF NOT EXISTS browse_members (
        scope INTEGER NOT NULL, term INTEGER NOT NULL, library_order INTEGER NOT NULL,
        amount INTEGER NOT NULL, position INTEGER NOT NULL,
        PRIMARY KEY(scope, term, library_order)) WITHOUT ROWID""",
    """CREATE TABLE IF NOT EXISTS browse_facets (
        scope INTEGER NOT NULL, term INTEGER NOT NULL, amount INTEGER NOT NULL,
        PRIMARY KEY(scope, term)) WITHOUT ROWID""",
    """CREATE TABLE IF NOT EXISTS browse_changes (
        id TEXT PRIMARY KEY, library_order INTEGER, payload TEXT) WITHOUT ROWID""",
)


def _track_sql(condition):
    # Save the previously visible state once for each affected ID across a transaction.
    return f"""
        INSERT INTO browse_changes (id, library_order, payload)
        SELECT candidate.id, active.library_order, active.payload FROM ({condition}) candidate
        LEFT JOIN active_catalog_shots active ON active.id = candidate.id
        WHERE NOT EXISTS (SELECT 1 FROM browse_changes WHERE id = candidate.id);
    """


def _install_change_tracking(db):
    operations = (
        ("insert", "shots", """SELECT NEW.id AS id UNION SELECT id FROM shots
                                WHERE rowid = NEW.rowid OR digest = NEW.digest OR origin = NEW.origin"""),
        ("update", "shots", """SELECT OLD.id AS id UNION SELECT NEW.id UNION SELECT id FROM shots
                                WHERE rowid = NEW.rowid OR digest = NEW.digest OR origin = NEW.origin"""),
        ("delete", "shots", "SELECT OLD.id AS id"),
        ("insert", "retired_catalog_shots", "SELECT NEW.id AS id"),
        ("update", "retired_catalog_shots", "SELECT OLD.id AS id UNION SELECT NEW.id"),
        ("delete", "retired_catalog_shots", "SELECT OLD.id AS id"),
    )
    for operation, table, condition in operations:
        db.execute(f"""CREATE TRIGGER IF NOT EXISTS browse_{table}_{operation}
            BEFORE {operation} ON {table} BEGIN {_track_sql(condition)} END""")


def _term_ids(db):
    @lru_cache(maxsize=4096)
    def get(field, value):
        db.execute("INSERT OR IGNORE INTO browse_terms(field, value) VALUES (?, ?)", (field, value))
        return db.execute("SELECT term FROM browse_terms WHERE field=? AND value=?", (field, value)).fetchone()[0]
    return get


def _scopes(provenance):
    specific = SCOPES.get(provenance, 0) if isinstance(provenance, str) else 0
    return (0, specific) if specific else (0,)


def initialize(db, project):
    """Backfill existing workspaces once, in the same transaction as the index installation."""
    for statement in SCHEMA:
        db.execute(statement)
    if db.execute("SELECT 1 FROM browse_totals WHERE scope=0").fetchone() is None:
        term_id = _term_ids(db)
        counts = dict.fromkeys(SCOPES.values(), 0)
        source = db.execute("SELECT library_order, payload FROM active_catalog_shots")

        def memberships():
            for order, payload in source:
                provenance, terms = project(payload)
                for scope in _scopes(provenance):
                    counts[scope] += 1
                    for (field, value), (amount, position) in terms.items():
                        yield scope, term_id(field, value), order, amount, position

        db.executemany("INSERT INTO browse_members VALUES (?, ?, ?, ?, ?)", memberships())
        db.execute("""INSERT INTO browse_facets
            SELECT scope, term, sum(amount) FROM browse_members GROUP BY scope, term""")
        db.executemany("INSERT INTO browse_totals VALUES (?, ?)", counts.items())
    _install_change_tracking(db)


def _changes(db, project, *, adding):
    changes = db.execute("""
        SELECT c.library_order, c.payload, s.library_order, s.payload
        FROM browse_changes c LEFT JOIN active_catalog_shots s ON s.id = c.id""")
    for old_order, old_payload, new_order, new_payload in changes:
        if (old_order, old_payload) == (new_order, new_payload):
            continue
        old_source, old_terms = project(old_payload) if old_payload is not None else (None, {})
        new_source, new_terms = project(new_payload) if new_payload is not None else (None, {})
        before = _scopes(old_source) if old_order is not None else ()
        after = _scopes(new_source) if new_order is not None else ()
        if adding:
            order, terms, current, other = new_order, new_terms, after, before
            other_terms = old_terms
        else:
            order, terms, current, other = old_order, old_terms, before, after
            other_terms = new_terms
        for scope in current:
            same_order = scope in other and old_order == new_order
            relevant = ((key, value) for key, value in terms.items()
                        if not same_order or value != other_terms.get(key))
            yield scope, order, scope not in other, relevant


def flush(db, project):
    """Apply committed older-writer changes or changes in the current write transaction."""
    if db.execute("SELECT 1 FROM browse_changes LIMIT 1").fetchone() is None:
        return
    term_id = _term_ids(db)
    totals = Counter()
    # Remove old memberships first so a deleted/reused SQLite rowid is safe.
    for scope, order, leaves_scope, terms in _changes(db, project, adding=False):
        totals[scope] -= int(leaves_scope)
        for (field, value), (amount, _) in terms:
            term = term_id(field, value)
            db.execute("DELETE FROM browse_members WHERE scope=? AND term=? AND library_order=?", (scope, term, order))
            db.execute("UPDATE browse_facets SET amount=amount-? WHERE scope=? AND term=?", (amount, scope, term))
            db.execute("DELETE FROM browse_facets WHERE scope=? AND term=? AND amount=0", (scope, term))
    for scope, order, joins_scope, terms in _changes(db, project, adding=True):
        totals[scope] += int(joins_scope)
        for (field, value), (amount, position) in terms:
            term = term_id(field, value)
            db.execute("INSERT INTO browse_members VALUES (?, ?, ?, ?, ?)", (scope, term, order, amount, position))
            db.execute("""INSERT INTO browse_facets VALUES (?, ?, ?)
                ON CONFLICT(scope, term) DO UPDATE SET amount=amount+excluded.amount""", (scope, term, amount))
    db.executemany("UPDATE browse_totals SET amount=amount+? WHERE scope=?",
                   ((change, scope) for scope, change in totals.items() if change))
    db.execute("DELETE FROM browse_changes")


def snapshot(db, project):
    """Keep the index and the page on the same SQLite snapshot."""
    db.execute("BEGIN")
    if db.execute("SELECT 1 FROM browse_changes LIMIT 1").fetchone() is not None:
        db.rollback()
        db.execute("BEGIN IMMEDIATE")
        flush(db, project)


def count(db, provenance):
    return db.execute("SELECT amount FROM browse_totals WHERE scope=?", (SCOPES[provenance],)).fetchone()[0]


def rows(db, provenance):
    # Newest row and first position in that row reproduce the original ordering
    # between distinct display labels whose Python casefolds are equal.
    return db.execute("""
        SELECT t.field, t.value, f.amount,
            (SELECT library_order FROM browse_members m WHERE m.scope=f.scope AND m.term=f.term
             ORDER BY library_order DESC LIMIT 1) AS newest,
            (SELECT position FROM browse_members m WHERE m.scope=f.scope AND m.term=f.term
             ORDER BY library_order DESC LIMIT 1) AS first_position
        FROM browse_facets f JOIN browse_terms t USING (term)
        WHERE f.scope=?
        ORDER BY newest DESC, first_position""", (SCOPES[provenance],))
