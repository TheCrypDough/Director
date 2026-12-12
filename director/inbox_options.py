"""Consent to identify unaccompanied exports in the selected inbox."""


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS shotdeck_inbox_options (
        id INTEGER PRIMARY KEY CHECK (id=1),
        filename_imports INTEGER NOT NULL CHECK (filename_imports IN (0,1)),
        revision TEXT NOT NULL)""")
    db.execute("INSERT OR IGNORE INTO shotdeck_inbox_options VALUES (1,0,lower(hex(randomblob(16))))")
    # The chooser and scheduled refresh may run different desktop versions.
    # An older chooser also needs to revoke consent when switching folders.
    for operation in ("INSERT", "UPDATE", "DELETE"):
        db.execute(f"""CREATE TRIGGER IF NOT EXISTS reset_inbox_options_{operation}
            AFTER {operation} ON shotdeck_inbox_settings
            BEGIN
                UPDATE shotdeck_inbox_options
                SET filename_imports=0, revision=lower(hex(randomblob(16))) WHERE id=1;
            END""")


def enabled(db):
    return bool(db.execute("SELECT filename_imports FROM shotdeck_inbox_options WHERE id=1").fetchone()[0])


def token(db):
    return db.execute("SELECT revision FROM shotdeck_inbox_options WHERE id=1").fetchone()[0]


def configure(db, payload):
    if (not isinstance(payload, dict) or payload.keys() != {"filename_imports", "folder_token"}
            or not isinstance(payload["filename_imports"], bool)):
        raise ValueError("Choose whether to import original filenames for this inbox.")
    if payload["folder_token"] != token(db):
        raise ValueError("The inbox changed. Review the current folder and try again.")
    db.execute("""UPDATE shotdeck_inbox_options SET filename_imports=?,
                  revision=lower(hex(randomblob(16))) WHERE id=1""", (payload["filename_imports"],))
