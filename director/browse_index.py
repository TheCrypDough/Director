"""Durable counts and facets for browsing shots."""
import hashlib
import json
from collections import Counter
from functools import lru_cache, partial
from unicodedata import unidata_version

from .camera_fields import CAMERA_FIELDS, normalize_camera_field


SCOPES = {None: 0, "shotdeck_reference": 1, "director_original": 2}
MISSING_SIZE = "Needs shot type"
FOLD_VERSION = "1:" + unidata_version
SCHEMA = (
    """CREATE TABLE IF NOT EXISTS browse_totals (
        scope INTEGER PRIMARY KEY, amount INTEGER NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS browse_terms (
        term INTEGER PRIMARY KEY, field TEXT NOT NULL, value TEXT NOT NULL, folded TEXT,
        UNIQUE(field, value))""",
    """CREATE TABLE IF NOT EXISTS browse_members (
        scope INTEGER NOT NULL, term INTEGER NOT NULL, library_order INTEGER NOT NULL,
        amount INTEGER NOT NULL, position INTEGER NOT NULL,
        PRIMARY KEY(scope, term, library_order)) WITHOUT ROWID""",
    """CREATE TABLE IF NOT EXISTS browse_facets (
        scope INTEGER NOT NULL, term INTEGER NOT NULL, amount INTEGER NOT NULL,
        PRIMARY KEY(scope, term)) WITHOUT ROWID""",
    """CREATE TABLE IF NOT EXISTS browse_changes (
        id TEXT PRIMARY KEY, library_order INTEGER, payload TEXT) WITHOUT ROWID""",
    """CREATE TABLE IF NOT EXISTS browse_fold_version (
        version TEXT PRIMARY KEY) WITHOUT ROWID""",
    """CREATE TABLE IF NOT EXISTS browse_shotdeck_revision (
        id INTEGER PRIMARY KEY CHECK (id=1), revision INTEGER NOT NULL)""",
)
CAMERA_SCHEMA = (
    """CREATE TABLE browse_camera_members (
        scope INTEGER NOT NULL, term INTEGER NOT NULL, library_order INTEGER NOT NULL,
        PRIMARY KEY(scope, term, library_order)) WITHOUT ROWID""",
    """CREATE INDEX browse_camera_members_by_order ON browse_camera_members(library_order)""",
    """CREATE TABLE browse_camera_facets (
        scope INTEGER NOT NULL, term INTEGER NOT NULL, amount INTEGER NOT NULL,
        PRIMARY KEY(scope, term)) WITHOUT ROWID""",
    """CREATE TABLE browse_camera_changes (
        id TEXT PRIMARY KEY, library_order INTEGER) WITHOUT ROWID""",
    """CREATE TRIGGER browse_camera_changed AFTER INSERT ON browse_changes BEGIN
        INSERT OR IGNORE INTO browse_camera_changes VALUES (NEW.id, NEW.library_order);
    END""",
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
        ("insert", "shot_lifecycle", "SELECT NEW.id AS id"),
        ("update", "shot_lifecycle", "SELECT OLD.id AS id UNION SELECT NEW.id"),
        ("delete", "shot_lifecycle", "SELECT OLD.id AS id"),
    )
    for operation, table, condition in operations:
        db.execute(f"""CREATE TRIGGER IF NOT EXISTS browse_{table}_{operation}
            BEFORE {operation} ON {table} BEGIN {_track_sql(condition)} END""")
    # The journal retains the first visible state until the index is flushed.
    # Compare it with the final visible state, even when another version flushes it.
    db.execute("""CREATE TRIGGER IF NOT EXISTS browse_shotdeck_changed
        BEFORE DELETE ON browse_changes WHEN EXISTS (
            SELECT 1 FROM (SELECT OLD.id AS id) AS changed
            LEFT JOIN active_catalog_shots AS active ON active.id=changed.id
            WHERE (OLD.library_order IS NOT active.library_order OR OLD.payload IS NOT active.payload)
              AND (json_extract(OLD.payload, '$.provenance_kind')='shotdeck_reference'
                OR json_extract(active.payload, '$.provenance_kind')='shotdeck_reference')
        ) BEGIN
            UPDATE browse_shotdeck_revision SET revision=revision+1 WHERE id=1;
        END""")


def _term_ids(db):
    compatible = _current_fold(db)

    @lru_cache(maxsize=4096)
    def get(field, value):
        db.execute("INSERT OR IGNORE INTO browse_terms(field, value, folded) VALUES (?, ?, ?)",
                   (field, value, value.casefold() if compatible else None))
        return db.execute("SELECT term FROM browse_terms WHERE field=? AND value=?", (field, value)).fetchone()[0]
    return get


def _scopes(provenance):
    specific = SCOPES.get(provenance, 0) if isinstance(provenance, str) else 0
    return (0, specific) if specific else (0,)


def initialize(db, project):
    """Backfill existing workspaces once, in the same transaction as the index installation."""
    for statement in SCHEMA:
        db.execute(statement)
    db.execute("INSERT OR IGNORE INTO browse_shotdeck_revision VALUES (1, 0)")
    if not any(column[1] == "folded" for column in db.execute("PRAGMA table_info(browse_terms)")):
        db.execute("ALTER TABLE browse_terms ADD COLUMN folded TEXT")
    db.execute("CREATE INDEX IF NOT EXISTS browse_terms_folded ON browse_terms(field, folded)")
    db.execute("CREATE INDEX IF NOT EXISTS browse_terms_unfolded ON browse_terms(term) WHERE folded IS NULL")
    if not _current_fold(db):
        db.execute("UPDATE browse_terms SET folded=NULL WHERE folded IS NOT NULL")
        db.execute("DELETE FROM browse_fold_version")
        db.execute("INSERT INTO browse_fold_version VALUES (?)", (FOLD_VERSION,))
    _fold_older_terms(db)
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
    _initialize_camera_index(db)


def _initialize_camera_index(db):
    # Keep camera memberships and their journal apart from the older browse tables.
    # Older writers can flush their own journal without dropping these changes.
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='browse_camera_changes'").fetchone():
        return
    for statement in CAMERA_SCHEMA:
        db.execute(statement)
    has_camera = " OR ".join(f"json_type(payload, '$.{field}') IS NOT NULL" for field in CAMERA_FIELDS)
    db.execute(f"INSERT INTO browse_camera_changes (id) SELECT id FROM active_catalog_shots WHERE {has_camera}")
    _flush_camera_index(db)


def _camera_changes_pending(db):
    return db.execute("SELECT 1 FROM browse_camera_changes LIMIT 1").fetchone() is not None


def _flush_camera_index(db):
    if not _camera_changes_pending(db):
        return
    term_id = _term_ids(db)
    counts = Counter()
    affected = "library_order IN (SELECT library_order FROM browse_camera_changes WHERE library_order IS NOT NULL)"
    for scope, term, amount in db.execute(f"""SELECT scope, term, count(*) FROM browse_camera_members
        WHERE {affected} GROUP BY scope, term"""):
        counts[scope, term] -= amount
    db.execute(f"DELETE FROM browse_camera_members WHERE {affected}")

    def memberships():
        for order, payload in db.execute("""SELECT s.library_order, s.payload
            FROM browse_camera_changes c CROSS JOIN active_catalog_shots s ON s.id=c.id"""):
            shot = json.loads(payload)
            scopes = _scopes(shot.get("provenance_kind"))
            for field in CAMERA_FIELDS:
                value = normalize_camera_field(field, shot.get(field))
                if value:
                    term = term_id(field, value)
                    for scope in scopes:
                        counts[scope, term] += 1
                        yield scope, term, order

    db.executemany("INSERT INTO browse_camera_members VALUES (?, ?, ?)", memberships())
    db.executemany("""INSERT INTO browse_camera_facets VALUES (?, ?, ?)
        ON CONFLICT(scope, term) DO UPDATE SET amount=amount+excluded.amount""",
                   ((scope, term, amount) for (scope, term), amount in counts.items() if amount))
    db.execute("DELETE FROM browse_camera_facets WHERE amount=0")
    db.execute("DELETE FROM browse_camera_changes")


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
    _flush_camera_index(db)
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


def snapshot(db, project, *, write=False):
    """Keep the index and the page on the same SQLite snapshot."""
    db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
    if (db.execute("SELECT 1 FROM browse_changes LIMIT 1").fetchone()
            or _camera_changes_pending(db)
            or (_current_fold(db) and db.execute("SELECT 1 FROM browse_terms WHERE folded IS NULL LIMIT 1").fetchone())):
        if not write:
            db.rollback()
            db.execute("BEGIN IMMEDIATE")
        flush(db, project)
        if _current_fold(db):
            _fold_older_terms(db)


def _current_fold(db):
    return db.execute("SELECT 1 FROM browse_fold_version WHERE version=?", (FOLD_VERSION,)).fetchone() is not None


def _fold_older_terms(db):
    # An older Director can still insert into the same catalog without this column.
    pending = "SELECT term, value FROM browse_terms WHERE folded IS NULL LIMIT 512"
    while batch := db.execute(pending).fetchall():
        db.executemany("UPDATE browse_terms SET folded=? WHERE term=?",
                       ((value.casefold(), term) for term, value in batch))


def count(db, provenance):
    return db.execute("SELECT amount FROM browse_totals WHERE scope=?", (SCOPES[provenance],)).fetchone()[0]


def shotdeck_revision(db):
    return db.execute("SELECT revision FROM browse_shotdeck_revision WHERE id=1").fetchone()[0]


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
        WHERE f.scope=:scope
        UNION ALL
        SELECT t.field, t.value, f.amount,
            (SELECT library_order FROM browse_camera_members m WHERE m.scope=f.scope AND m.term=f.term
             ORDER BY library_order DESC LIMIT 1) AS newest,
            0 AS first_position
        FROM browse_camera_facets f JOIN browse_terms t USING (term)
        WHERE f.scope=:scope
        ORDER BY newest DESC, first_position""", {"scope": SCOPES[provenance]})


def _selected_terms(db, scope, chosen_facets):
    """Resolve exact Unicode labels, starting with the smallest indexed member group."""
    if not chosen_facets:
        return []
    folded = "term.folded"
    if not _current_fold(db):
        # A process using another Unicode version may still be open after
        # a catalog migration. Fold its facet labels using its own runtime.
        db.create_function("director_browse_casefold", 1, str.casefold, deterministic=True)
        folded = "director_browse_casefold(term.value)"
    selected = {field: [] for field in chosen_facets}
    estimated_members = Counter()
    for camera, table in ((False, "browse_facets"), (True, "browse_camera_facets")):
        choices = {field: sorted(values) for field, values in chosen_facets.items()
                   if (field in CAMERA_FIELDS) == camera}
        if not choices:
            continue
        for field, term, amount in db.execute(f"""
            SELECT chosen.key, term.term, facet.amount
            FROM json_each(?) AS chosen
            CROSS JOIN json_each(chosen.value) AS choice
            CROSS JOIN browse_terms AS term ON term.field=chosen.key AND {folded}=choice.value
            CROSS JOIN {table} AS facet ON facet.scope=? AND facet.term=term.term""", (json.dumps(choices), scope)):
            selected[field].append(term)
            estimated_members[field] += amount
    return [(field in CAMERA_FIELDS, selected[field]) for field in sorted(selected, key=estimated_members.__getitem__)]


def film_edition_rows(db, provenance, film_key, facets=None):
    """Read the newest active shot for each metadata edition without scanning other titles."""
    matches, args = candidate_orders(db, provenance, {**(facets or {}), "film": {film_key}}, None)
    return db.execute(f"""
        WITH matches AS ({matches}), editions AS (
            SELECT json_extract(shot.payload, '$.year') AS year,
                   json_extract(shot.payload, '$.media_type') AS media_type, MAX(shot.rowid) AS newest
            FROM matches CROSS JOIN shots AS shot ON shot.rowid=matches.library_order
            GROUP BY year, media_type
        )
        SELECT edition.year, edition.media_type, shot.id, json_extract(shot.payload, '$.shot_size')
        FROM editions AS edition
        CROSS JOIN shots AS shot ON shot.rowid=edition.newest
        ORDER BY edition.newest DESC
    """, args)


def candidate_orders(db, provenance, chosen_facets, selected_ids):
    """Build a query for active shot orders matching exact facets and IDs."""
    scope = SCOPES[provenance]
    # Blank sizes deliberately have no index term. When selected, check the
    # remaining candidates after indexed filters, including other sizes in
    # the same OR group. Older workspaces need no backfill.
    sizes = chosen_facets.get("shot_size", ())
    include_blank = MISSING_SIZE.casefold() in sizes
    if include_blank:
        chosen_facets = {key: values for key, values in chosen_facets.items() if key != "shot_size"}
    group_terms = _selected_terms(db, scope, chosen_facets)
    if any(not terms for _, terms in group_terms):
        return "SELECT library_order FROM active_catalog_shots WHERE 0", {}
    args = {"scope": scope, "provenance": provenance}
    if selected_ids is not None:
        args["ids"] = json.dumps(sorted(selected_ids))
        candidates = """
            SELECT s.library_order FROM json_each(:ids) AS selected
            CROSS JOIN active_catalog_shots AS s ON s.id=selected.value
        """
        if provenance is not None:
            candidates += " WHERE json_extract(s.payload, '$.provenance_kind')=:provenance"
    elif group_terms:
        camera, seed = group_terms.pop(0)
        members = "browse_camera_members" if camera else "browse_members"
        if len(seed) == 1:
            args["seed"] = seed[0]
            candidates = f"SELECT library_order FROM {members} WHERE scope=:scope AND term=:seed"
        else:
            args["seed"] = json.dumps(seed)
            candidates = f"""
                SELECT DISTINCT member.library_order
                FROM json_each(:seed) AS seed
                CROSS JOIN {members} AS member ON member.scope=:scope AND member.term=seed.value
            """
    else:
        candidates = "SELECT library_order FROM active_catalog_shots"
        if provenance is not None:
            candidates += " WHERE json_extract(payload, '$.provenance_kind')=:provenance"
    matches = "SELECT c.library_order FROM candidates AS c"
    conditions = []
    for camera, members in ((False, "browse_members"), (True, "browse_camera_members")):
        groups = [terms for is_camera, terms in group_terms if is_camera == camera]
        if not groups:
            continue
        args[members] = json.dumps(groups)
        conditions.append(f"""
            NOT EXISTS (
                SELECT 1 FROM json_each(:{members}) AS wanted
                WHERE NOT EXISTS (
                    SELECT 1 FROM json_each(wanted.value) AS choice
                    CROSS JOIN {members} AS member ON member.scope=:scope
                        AND member.term=choice.value AND member.library_order=c.library_order
                )
            )
        """)
    if include_blank:
        db.create_function("director_size_matches", 1,
                           lambda value: str(value or MISSING_SIZE).casefold() in sizes, deterministic=True)
        conditions.append("""EXISTS (
            SELECT 1 FROM shots AS sized WHERE sized.rowid=c.library_order
            AND director_size_matches(json_extract(sized.payload, '$.shot_size'))
        )""")
    if conditions:
        matches += " WHERE " + " AND ".join(conditions)
    return f"WITH candidates AS ({candidates}) {matches}", args


def shuffle_key(seed, shot_id):
    """Rank a shot by stable identity in a seeded permutation."""
    return hashlib.blake2b(shot_id.encode(), key=seed, digest_size=8).digest()


def filter_page(db, provenance, chosen_facets, selected_ids, offset, limit, *,
                shuffle_seed=None, shot_time_key=None, total=None):
    """Count and page indexed facet/ID matches while leaving shot payloads on disk."""
    matches, args = candidate_orders(db, provenance, chosen_facets, selected_ids)
    args.update(offset=offset, limit=limit)
    query = f"WITH matches AS ({matches}) "
    if total is None:
        total = db.execute(query + "SELECT count(*) FROM matches", args).fetchone()[0]
    if offset >= total:
        return total, ()
    if shot_time_key is not None:
        db.create_function("director_shot_time", 2, shot_time_key, deterministic=True)
        # JSON booleans become SQL integers on extraction, so check their types first.
        ranked = """SELECT matches.library_order,
                CASE WHEN json_type(shot.payload, '$.source_timecode')='text'
                      AND COALESCE(json_type(shot.payload, '$.source_timecode_fps') IN ('integer','text','null'), 1)
                    THEN director_shot_time(json_extract(shot.payload, '$.source_timecode'),
                                           json_extract(shot.payload, '$.source_timecode_fps'))
                END AS shot_time
            FROM matches CROSS JOIN shots AS shot ON shot.rowid=matches.library_order"""
        order = "shot_time ASC NULLS LAST, library_order DESC"
    elif shuffle_seed is None:
        ranked = "SELECT library_order FROM matches"
        order = "library_order DESC"
    else:
        db.create_function("director_shuffle_key", 1, partial(shuffle_key, shuffle_seed), deterministic=True)
        ranked = """SELECT matches.library_order, shot.id AS shot_id, director_shuffle_key(shot.id) AS shuffle_rank
            FROM matches CROSS JOIN shots AS shot ON shot.rowid=matches.library_order"""
        order = "shuffle_rank, shot_id"
    return total, db.execute(query + f"""
        SELECT s.payload FROM (
            {ranked} ORDER BY {order} LIMIT :limit OFFSET :offset
        ) AS page
        CROSS JOIN shots AS s ON s.rowid=page.library_order
        ORDER BY {order}""", args)
