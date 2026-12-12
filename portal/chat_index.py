import time
from itertools import islice

from flask import current_app
from pypdf import PdfReader

from .chat_providers import provider
from .db import db, one, run, write
from .services import private_file

MAX_PAGES = 300
MAX_PAGE_CHARS = 32_000


class UnsupportedPDF(Exception):
    pass


def chat_enabled():
    # The offline indexer can check the selected destination without an API key.
    return bool(one("SELECT 1 FROM trust_chat_settings WHERE id=1 AND enabled=1 AND destination=?",
                    provider().destination))


def chat_available():
    return not provider().error and chat_enabled()


def extract_passages(path):
    with path.open("rb") as file:
        pdf = PdfReader(file)
        if pdf.is_encrypted:
            raise UnsupportedPDF("This PDF is encrypted. Upload an unlocked version.")
        if len(pdf.pages) > MAX_PAGES:
            raise UnsupportedPDF(f"Chat indexing supports PDFs up to {MAX_PAGES} pages.")
        for page_number, page in enumerate(pdf.pages, 1):
            words = iter(page.extract_text()[:MAX_PAGE_CHARS].split())
            overlap = []
            while batch := list(islice(words, 160)):
                yield page_number, " ".join(overlap + batch)
                overlap = batch[-25:]


def index_next():
    if not chat_enabled():
        return False
    pending = one("""
        SELECT d.id, r.id AS revision_id, r.file
        FROM trust_chat_document c JOIN portal_document d ON d.id=c.document_id
        JOIN portal_revision r ON r.id=d.current_id AND r.document_id=d.id
        WHERE r.published IS NOT NULL AND c.indexed_revision IS NULL AND c.error IS NULL
        ORDER BY d.id LIMIT 1
    """)
    if not pending:
        return False

    error = None
    try:
        passages = list(extract_passages(private_file(pending["file"])))
        if not passages:
            error = "No selectable text was found. Upload a PDF with a text layer."
    except UnsupportedPDF as exc:
        error = str(exc)
    except Exception as exc:
        current_app.logger.warning("Chat PDF extraction failed for document %s (%s)", pending["id"], type(exc).__name__)
        error = "This PDF could not be read. Check the file, then retry."

    document_id, revision_id = pending["id"], pending["revision_id"]
    with write():
        # A publish, removal or second worker may have changed this job while we read the PDF.
        if chat_enabled() and one("""
            SELECT 1 FROM trust_chat_document c JOIN portal_document d ON d.id=c.document_id
            WHERE d.id=? AND d.current_id=? AND c.indexed_revision IS NULL AND c.error IS NULL
        """, document_id, revision_id):
            if error:
                run("UPDATE trust_chat_document SET error=? WHERE document_id=?", error, document_id)
            else:
                db().executemany("INSERT INTO trust_chat_passage VALUES (?,?,?,?)",
                                 [(document_id, revision_id, page, body) for page, body in passages])
                run("UPDATE trust_chat_document SET indexed_revision=? WHERE document_id=?", revision_id, document_id)
    return True


def process_index(watch):
    while True:
        if index_next():
            continue
        if not watch:
            return
        time.sleep(3)
