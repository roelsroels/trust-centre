import secrets

from email_validator import validate_email
from flask import url_for

from .db import now, one, run
from .models import TIERS, Tier
from .services import absolute, enqueue


def email_address(value):
    return validate_email(value.strip(), check_deliverability=False).normalized


def request_account(email, company, *, tier=Tier.BASIC, source="website", document=None):
    if one("SELECT id FROM portal_account WHERE email=? COLLATE NOCASE", email):
        return False
    document_id = title = None
    if document:
        document_id, title, tier = document["id"], document["title"], document["minimum_tier"]
    created = run("""INSERT OR IGNORE INTO trust_account_request
                     (email,company,tier,source,requested,document_id,document_title)
                     VALUES (?,?,?,?,?,?,?)""", email, company, tier, source, now(), document_id, title)
    if not created.rowcount:
        return False
    if source == "website":
        brand = one("SELECT access_inbox FROM portal_branding ORDER BY id LIMIT 1")
        if brand and brand["access_inbox"]:
            review = url_for("manage.account_requests", _anchor=f"request-{created.lastrowid}")
            # Keep submitted text on a single line, separate from the email action.
            company_name = " ".join(company.split())
            document_name = " ".join(title.split()) if title else "None specified"
            enqueue(brand["access_inbox"], "New account request",
                    f"Company · {company_name}\nWork email · {email}\n\n"
                    f"Requested document · {document_name}\n"
                    f"{'Required' if document else 'Default'} access level · {TIERS[tier]}\n\n"
                    f"Review this request at {absolute(review)}")
    return True


# Keep the original request for context, but suggest only the level currently needed.
# A removed or unpublished document no longer warrants any restricted access.
PENDING_REQUESTS = """
    SELECT r.*, d.title AS current_title,
           CASE WHEN r.document_title IS NULL THEN r.tier
                ELSE COALESCE(d.minimum_tier, 0) END AS suggested_tier
    FROM trust_account_request r
    LEFT JOIN portal_document d ON d.id=r.document_id AND d.current_id IS NOT NULL
    WHERE r.status='pending'
"""


def approve_request(entry, tier):
    if one("SELECT id FROM portal_account WHERE email=? COLLATE NOCASE", entry["email"]):
        return False
    account_id = run("""INSERT INTO portal_account(username,email,password,tier,is_staff,is_active,is_superuser,
                        first_name,last_name,date_joined) VALUES (?,?,?,?,0,1,0,'','',?)""",
                     entry["email"], entry["email"], "!setup:" + secrets.token_urlsafe(24), tier, now()).lastrowid
    run("UPDATE trust_account_request SET status='approved',account_id=? WHERE id=?", account_id, entry["id"])
    run("""INSERT INTO portal_outgoingmail(email,subject,body,expected_status,attempts,next_attempt,setup_account_id)
           VALUES (?,'Set up your Trust Centre account','','',0,?,?)""", entry["email"], now(), account_id)
    return True
