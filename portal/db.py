import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from flask import current_app, g

from .models import DEFAULT_ACCENT, DEFAULT_INK


def now():
    return datetime.now(timezone.utc).replace(tzinfo=None).isoformat(sep=" ", timespec="microseconds")


def db():
    if "db" not in g:
        g.db = sqlite3.connect(current_app.config["DATA_DIR"] / "portal.sqlite3", timeout=20, isolation_level=None)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


def close_db(error=None):
    connection = g.pop("db", None)
    if connection is not None:
        connection.close()


def one(query, *args):
    return db().execute(query, args).fetchone()


def rows(query, *args):
    return db().execute(query, args).fetchall()


def run(query, *args):
    return db().execute(query, args)


@contextmanager
def write():
    connection = db()
    connection.execute("BEGIN IMMEDIATE")
    try:
        yield
        connection.commit()
    except BaseException:
        connection.rollback()
        raise


def initialize():
    db().executescript(Path(__file__).with_name("schema.sql").read_text())
    with write():
        columns = {column["name"] for column in rows("PRAGMA table_info(trust_chat_settings)")}
        if "destination" not in columns:
            # Existing chat settings only authorise local Ollama.
            run("ALTER TABLE trust_chat_settings ADD COLUMN destination TEXT NOT NULL DEFAULT ''")
        columns = {column["name"] for column in rows("PRAGMA table_info(portal_branding)")}
        if "show_demo_team" not in columns:
            run("ALTER TABLE portal_branding ADD COLUMN show_demo_team INTEGER NOT NULL DEFAULT 0")
        columns = {column["name"] for column in rows("PRAGMA table_info(portal_accessrequest)")}
        if "handled" not in columns:
            run("ALTER TABLE portal_accessrequest ADD COLUMN handled TEXT")
        run("""CREATE UNIQUE INDEX IF NOT EXISTS trust_pending_access
               ON portal_accessrequest(user_id, document_id, tier) WHERE handled IS NULL""")
        if not one("SELECT name FROM sqlite_master WHERE name='trust_installed'"):
            run("CREATE TABLE trust_installed (version INTEGER NOT NULL)")
            run("INSERT INTO trust_installed VALUES (1)")
            for name, description in (
                ("Certificates", "Certifications and attestations."),
                ("Policies", "Security, privacy and compliance policies."),
                ("Reports", "Audit reports and evidence."),
            ):
                run("INSERT OR IGNORE INTO portal_category(name, description) VALUES (?, ?)", name, description)

        if one("SELECT version FROM trust_installed")["version"] < 2:
            run("UPDATE portal_branding SET accent=? WHERE lower(accent)='#076e65'", "#FF7458")
            run("UPDATE portal_branding SET ink=? WHERE lower(ink)='#132a42'", "#3F0123")
            run("UPDATE trust_installed SET version=2")

        if one("SELECT version FROM trust_installed")["version"] < 3:
            run("UPDATE portal_branding SET font='chromatica' WHERE font='sans'")
            run("UPDATE trust_installed SET version=3")
        if one("SELECT version FROM trust_installed")["version"] < 4:
            columns = {column["name"] for column in rows("PRAGMA table_info(portal_outgoingmail)")}
            if "setup_account_id" not in columns:
                run("""ALTER TABLE portal_outgoingmail ADD COLUMN setup_account_id INTEGER
                       REFERENCES portal_account(id) ON DELETE CASCADE""")
            run("UPDATE trust_installed SET version=4")
        if one("SELECT version FROM trust_installed")["version"] < 5:
            migrate_account_request_tiers()
            run("UPDATE trust_installed SET version=5")
        if one("SELECT version FROM trust_installed")["version"] < 6:
            run("ALTER TABLE portal_account ADD COLUMN auth_generation INTEGER NOT NULL DEFAULT 0")
            run("ALTER TABLE portal_outgoingmail ADD COLUMN password_reset INTEGER NOT NULL DEFAULT 0")
            run("UPDATE trust_installed SET version=6")
        if one("SELECT version FROM trust_installed")["version"] < 7:
            run("""ALTER TABLE portal_account ADD COLUMN require_admin_mfa INTEGER NOT NULL DEFAULT 1
                   CHECK (require_admin_mfa IN (0,1))""")
            run("UPDATE trust_installed SET version=7")
        if one("SELECT version FROM trust_installed")["version"] < 8:
            if one("SELECT id FROM portal_account WHERE length(trim(email))=0 LIMIT 1") or one("""
                SELECT 1 FROM portal_account GROUP BY trim(email) COLLATE NOCASE HAVING count(*)>1 LIMIT 1
            """):
                raise RuntimeError("Account emails must be non-empty and unique before upgrading to email sign-in.")
            run("UPDATE portal_account SET username=char(0) || id")
            run("UPDATE portal_account SET username=trim(email),email=trim(email)")
            run("CREATE UNIQUE INDEX trust_account_email_signin ON portal_account(email COLLATE NOCASE)")
            run("UPDATE trust_installed SET version=8")
        if one("SELECT version FROM trust_installed")["version"] < 9:
            run("""ALTER TABLE portal_branding ADD COLUMN logo_image_id TEXT
                   REFERENCES trust_homepage_image(id) ON DELETE SET NULL""")
            run("UPDATE trust_installed SET version=9")
        if one("SELECT version FROM trust_installed")["version"] < 10:
            run("""UPDATE portal_branding SET accent=?, ink=?
                   WHERE lower(accent)='#ff7458' AND lower(ink)='#3f0123'""", DEFAULT_ACCENT, DEFAULT_INK)
            run("UPDATE trust_installed SET version=10")
        if one("SELECT version FROM trust_installed")["version"] < 11:
            run("""UPDATE portal_branding SET accent=?, ink=?
                   WHERE lower(accent)='#254e3e' AND lower(ink)='#192a25'""", DEFAULT_ACCENT, DEFAULT_INK)
            run("UPDATE trust_installed SET version=11")
        if one("SELECT version FROM trust_installed")["version"] < 12:
            columns = {column["name"] for column in rows("PRAGMA table_info(trust_account_request)")}
            if "document_id" not in columns:
                run("""ALTER TABLE trust_account_request ADD COLUMN document_id INTEGER
                       REFERENCES portal_document(id) ON DELETE SET NULL""")
            if "document_title" not in columns:
                run("ALTER TABLE trust_account_request ADD COLUMN document_title TEXT")
            run("UPDATE trust_installed SET version=12")
        run("""INSERT OR IGNORE INTO trust_font(key,name,regular,medium,italic,medium_italic)
               VALUES ('chromatica','Chromatica','','','','')""")


def migrate_account_request_tiers():
    existing = one("SELECT name FROM sqlite_master WHERE type='table' AND name='trust_account_request'")
    if existing:
        run("ALTER TABLE trust_account_request RENAME TO trust_account_request_v4")
    run("""CREATE TABLE trust_account_request (
            id INTEGER PRIMARY KEY,
            email TEXT NOT NULL COLLATE NOCASE,
            company TEXT NOT NULL,
            tier INTEGER NOT NULL CHECK (tier IN (0, 10, 20, 30)),
            source TEXT NOT NULL CHECK (source IN ('website', 'import')),
            requested TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'declined')),
            account_id INTEGER REFERENCES portal_account(id) ON DELETE SET NULL
        )""")
    if existing:
        run("""INSERT INTO trust_account_request (id,email,company,tier,source,requested,status,account_id)
               SELECT id,email,company,tier,source,requested,status,account_id FROM trust_account_request_v4""")
        run("DROP TABLE trust_account_request_v4")
    run("""CREATE UNIQUE INDEX trust_pending_account_request
           ON trust_account_request(email) WHERE status='pending'""")
