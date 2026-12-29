import base64
import hashlib
import io
import re
import smtplib
import tempfile
import time
import unittest
from email import policy
from email.parser import BytesParser
from email.utils import parsedate_to_datetime
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import pyotp
import requests
from PIL import Image
from joserfc import jwt
from joserfc.jwk import RSAKey

from .app import create_app
from .auth import signature
from .chat_index import index_next
from .chat_providers import generate_answer, provider
from .db import initialize, now, one, rows, run
from .email_content import branded_email
from .services import send

PASSWORD = "temporary-test-password"
send_message = smtplib.SMTP.send_message


class PortalFlows(unittest.TestCase):
    def setUp(self):
        data = self.enterContext(tempfile.TemporaryDirectory())
        self.app = create_app(TESTING=True, LOCAL=True, DATA_DIR=Path(data), SECRET_KEY="fixture-key",
                              SESSION_COOKIE_SECURE=False, TRUSTED_HOSTS=["localhost"],
                              CHAT_PROVIDER="ollama", CHAT_MODEL="", CHAT_API_KEY="", CHAT_API_URL="",
                              DEEPL_API_KEY="", DEEPL_TARGET_LANG="")
        with self.app.app_context():
            initialize()
            self.admin = self.account("admin", staff=True)
            self.owner = self.account("owner", staff=True, owner=True)
            self.reader = self.account("reader")
            self.category = one("SELECT id FROM portal_category WHERE name='Reports'")["id"]
            run("""INSERT INTO portal_branding(name,introduction,team,logo_url,accent,ink,font,access_inbox,show_demo_team)
                   VALUES ('Trust Centre','','','','#076e65','#132a42','sans','compliance@example.com',0)""")
        self.client = self.app.test_client()

    def account(self, username, staff=False, owner=False):
        salt = "test-salt"
        legacy = hashlib.pbkdf2_hmac("sha256", PASSWORD.encode(), salt.encode(), 4000)
        encoded = f"pbkdf2_sha256$4000${salt}${base64.b64encode(legacy).decode()}"
        identifier = run("""INSERT INTO portal_account(username,email,password,tier,is_staff,is_active,is_superuser,
                            first_name,last_name,date_joined) VALUES (?,?,?,10,?,1,?,'','',?)""",
                         f"{username}@example.com", f"{username}@example.com", encoded, staff, owner, now()).lastrowid
        if staff:
            key = hashlib.sha256(username.encode()).digest()[:20]
            run("""INSERT INTO otp_totp_totpdevice(name,confirmed,key,step,t0,digits,tolerance,drift,last_t,user_id,
                   throttling_failure_count) VALUES ('Authenticator',1,?,30,0,6,1,0,-1,?,0)""", key.hex(), identifier)
        return identifier

    def post(self, path, data=None, source=None, *, client=None):
        client = client or self.client
        form_page = client.get(source or path)
        match = re.search(rb'name="csrf_token" value="([^"]+)"', form_page.data)
        self.assertIsNotNone(match, f"No CSRF field at {source or path}: {form_page.status_code}")
        return client.post(path, data={**(data or {}), "csrf_token": match.group(1).decode()})

    def sign_in(self, username, staff=False, target=None):
        path = "/account/login/"
        if target:
            path += f"?next={target}"
        fields = {"email": f"{username}@example.com", "password": PASSWORD}
        result = self.post(path, fields)
        self.assertEqual(result.status_code, 302, result.data[:2600])
        if staff:
            self.assertTrue(result.location.startswith("/account/authenticator/"))
            challenge = self.client.get(result.location)
            self.assertNotIn(b'name="password"', challenge.data)
            self.assertIn("/account/login/", self.client.get("/manage/").location)
            key = hashlib.sha256(username.encode()).digest()[:20]
            code = pyotp.TOTP(base64.b32encode(key).decode()).now()
            result = self.post(result.location, {"otp": code})
            self.assertEqual(result.status_code, 302)
            self.assertEqual(result.location, target or "/library/")
        return result

    def upload(self):
        response = self.post("/manage/documents/new/", {
            "title": "Audit report", "teaser": "Scope of the audit.", "category_id": self.category,
            "minimum_tier": 30, "retain_previous": 1, "agreement": "Keep this private.", "revision": "1.0",
            "file": (io.BytesIO(b"%PDF-1.4\nreport"), "report.pdf"),
        })
        self.assertEqual(response.status_code, 302, response.data[:2600])
        with self.app.app_context():
            doc = one("SELECT * FROM portal_document")
            revision = one("SELECT * FROM portal_revision")
        return doc["id"], revision["id"]

    def test_html_policy_authorizes_only_the_current_pages_styles(self):
        nonces = set()
        for path in ("/", "/", "/account/login/", "/library/", "/missing/"):
            response = self.client.get(path)
            policy = response.headers["Content-Security-Policy"]
            for directive in ("default-src 'none'", "script-src 'self'", "style-src-attr 'none'",
                              "form-action 'self'", "connect-src 'self'", "base-uri 'none'",
                              "frame-ancestors 'none'", "object-src 'none'"):
                self.assertIn(directive, policy.split("; "))
            self.assertNotIn("unsafe-", policy)
            nonce = re.search(r"style-src 'self' 'nonce-([A-Za-z0-9_-]{32})'", policy)[1]
            self.assertNotIn(nonce, nonces)
            nonces.add(nonce)
            self.assertIn(f'<style nonce="{nonce}">'.encode(), response.data)
            self.assertNotIn(b' style="', response.data)
            self.assertIn(b'--accent: #076e65', response.data)

    def test_csp_follows_configured_assets_without_allowing_extra_scripts(self):
        with self.app.app_context():
            run("""INSERT INTO trust_font(key,name,regular,medium,italic,medium_italic)
                   VALUES ('custom','Custom','https://fonts.example.com:8443/regular.woff2',
                           'https://fonts.example.com:8443/medium.woff2','','')""")
            run("UPDATE portal_branding SET font='custom',logo_url='https://images.example.com/brand.png?rev=1'")
        page = self.client.get("/")
        policy = page.headers["Content-Security-Policy"]
        self.assertIn("img-src 'self' https://images.example.com", policy.split("; "))
        self.assertIn("font-src 'self' https://fonts.example.com:8443", policy.split("; "))
        self.assertIn("script-src 'self'", policy.split("; "))
        nonce = re.search(r"'nonce-([^']+)'", policy)[1]
        self.assertEqual(page.data.count(f'<style nonce="{nonce}">'.encode()), 2)
        with self.app.app_context():
            run("UPDATE portal_branding SET logo_url='https://images.example.com;other/logo.png',font='sans'")
        updated = self.client.get("/").headers["Content-Security-Policy"]
        self.assertIn("img-src 'self'", updated.split("; "))
        self.assertIn("font-src 'self'", updated.split("; "))

    def test_chat_respects_tiers_agreements_and_revision_changes(self):
        self.app.config["CHAT_MODEL"] = "test-model"
        self.assertEqual(self.client.get("/ask/").status_code, 404)
        self.sign_in("admin", staff=True)
        self.assertEqual(self.post("/manage/settings/chat/", {"enabled": "on"}).status_code, 302)
        sample = self.app.config["BASE_DIR"] / "output" / "pdf" / "information-security-policy.pdf"
        document_ids = []
        for title, tier, agreement in (("Readable policy", 10, ""), ("Expert-only policy", 30, ""),
                                       ("Agreement-only policy", 10, "Confidential")):
            result = self.post("/manage/documents/new/", {
                "title": title, "teaser": "Policy summary", "category_id": self.category,
                "minimum_tier": tier, "retain_previous": 1, "agreement": agreement,
                "revision": "1.0", "use_in_chat": "on", "file": (io.BytesIO(sample.read_bytes()), "policy.pdf"),
            })
            self.assertEqual(result.status_code, 302)
            with self.app.app_context():
                doc = one("SELECT id FROM portal_document WHERE title=?", title)["id"]
                revision = one("SELECT id FROM portal_revision WHERE document_id=?", doc)["id"]
            self.assertEqual(self.post(f"/manage/documents/{doc}/versions/{revision}/publish/").status_code, 302)
            document_ids.append((doc, revision))
            with self.app.app_context():
                self.assertTrue(index_next())
                self.assertGreater(one("SELECT count(*) FROM trust_chat_passage WHERE document_id=?", doc)[0], 0)
                # Add a unique searchable marker so the model request itself proves what passed authorization.
                run("UPDATE trust_chat_passage SET body=body || ? WHERE document_id=?", f" source{doc} policy", doc)

        (allowed_doc, allowed_rev), (expert_doc, _), (nda_doc, _) = document_ids
        self.client = self.app.test_client()
        self.assertEqual(self.client.get("/ask/").status_code, 302)
        self.sign_in("reader")
        question = {"question": "What does the policy say?"}
        with patch("portal.chat.requests.Session.post") as model:
            model.return_value.status_code = 200
            model.return_value.json.return_value = {"message": {"content": "Policy says this [1]."}}
            answer = self.post("/ask/", question)
            self.assertEqual(answer.status_code, 200)
            self.assertIn(b"Policy says this [1].", answer.data)
            self.assertIn(f"/documents/{allowed_doc}/files/{allowed_rev}/?view=1#page=".encode(), answer.data)
            prompt = model.call_args.kwargs["json"]["messages"][1]["content"]
            self.assertIn(f"source{allowed_doc}", prompt)
            self.assertNotIn(f"source{expert_doc}", prompt)
            self.assertNotIn(f"source{nda_doc}", prompt)

            with self.app.app_context():
                agreement = one("SELECT agreement FROM portal_document WHERE id=?", nda_doc)["agreement"]
            self.assertEqual(self.post(f"/documents/{nda_doc}/agreement/", {
                "agree": "yes", "digest": hashlib.sha256(agreement.encode()).hexdigest(),
            }, source=f"/documents/{nda_doc}/").status_code, 302)
            self.post("/ask/", {"question": f"source{nda_doc}"})
            self.assertIn(f"source{nda_doc}", model.call_args.kwargs["json"]["messages"][1]["content"])

            model.side_effect = requests.ReadTimeout
            fallback = self.post("/ask/", {"question": f"source{allowed_doc}"})
            self.assertEqual(fallback.status_code, 200)
            self.assertIn(b"The answer took too long.", fallback.data)
            self.assertIn(f"/documents/{allowed_doc}/files/{allowed_rev}/?view=1#page=".encode(), fallback.data)
            self.assertNotIn(b"Expert-only policy", fallback.data)

            def change_permission(*args, **kwargs):
                run("UPDATE portal_document SET minimum_tier=30 WHERE id=?", allowed_doc)
                raise requests.ReadTimeout

            model.side_effect = change_permission
            stale = self.post("/ask/", {"question": f"source{allowed_doc}"})
            self.assertEqual(stale.status_code, 409)
            self.assertNotIn(b"Policy says this", stale.data)
            self.assertNotIn(b"Readable policy", stale.data)

        with self.app.app_context():
            run("UPDATE portal_document SET current_id=NULL WHERE id=?", allowed_doc)
            self.assertIsNone(one("SELECT indexed_revision FROM trust_chat_document WHERE document_id=?", allowed_doc)[0])
            self.assertEqual(one("SELECT count(*) FROM trust_chat_passage WHERE document_id=?", allowed_doc)[0], 0)
            run("DELETE FROM trust_chat_document WHERE document_id=?", nda_doc)
            self.assertEqual(one("SELECT count(*) FROM trust_chat_passage WHERE document_id=?", nda_doc)[0], 0)

    def test_api_chat_requires_explicit_provider_and_revision_approval(self):
        settings = "/manage/settings/chat/"
        self.sign_in("admin", staff=True)
        doc, rev = self.upload()
        self.assertEqual(self.post(f"/manage/documents/{doc}/versions/{rev}/publish/").status_code, 302)
        with self.app.app_context():
            # Simulate an existing local installation and exercise its upgrade.
            run("ALTER TABLE trust_chat_settings DROP COLUMN destination")
            run("INSERT INTO trust_chat_settings(id,enabled) VALUES (1,1)")
            initialize()
            run("INSERT INTO trust_chat_document(document_id,indexed_revision) VALUES (?,?)", doc, rev)
            run("INSERT INTO trust_chat_passage VALUES (?,?,2,?)", doc, rev, "Audit evidence " + "x" * 900 + " tail")
        self.app.config.update(CHAT_MODEL="test-model")
        self.assertEqual(self.client.get("/ask/").status_code, 200)
        self.app.config.update(CHAT_PROVIDER="openai", CHAT_API_KEY="test-provider-secret")
        self.assertEqual(self.client.get("/ask/").status_code, 404)
        page = self.client.get(settings).data
        self.assertNotIn(b"test-provider-secret", page)
        destination = re.search(rb'name="destination" value="([^"]+)"', page).group(1).decode()
        self.post(settings, {"enabled": "on", "destination": destination})
        share = f"/manage/documents/{doc}/chat-sharing/"
        approve = {"destination": destination, "sharing": "allow", "revision": rev}
        question = {"destination": destination, "question": "Audit evidence?"}
        with patch("portal.chat_providers.requests.Session.post") as model:
            self.post("/ask/", question)
            model.assert_not_called()
            self.post(share, {**approve, "revision": rev + 1}, source=settings)
            self.assertIn(b"No sharing", self.client.get(settings).data)
            self.post(share, approve, source=settings)
            self.assertIn(b"Stop sharing", self.client.get(settings).data)
            self.assertIn(b"Manage sharing", self.client.get(f"/manage/documents/{doc}/").data)
            admin = self.client
            self.client = self.app.test_client()
            self.sign_in("reader")
            self.assertEqual(self.post(share, approve, source="/ask/").status_code, 403)
            self.assertIn(b"OpenAI", self.client.get("/ask/").data)
            self.post("/ask/", question)  # Below the minimum tier.
            with self.app.app_context():
                run("UPDATE portal_account SET tier=30 WHERE id=?", self.reader)
            self.post("/ask/", question)  # Agreement outstanding.
            model.assert_not_called()
            self.post(f"/documents/{doc}/agreement/", {
                "agree": "yes", "digest": hashlib.sha256(b"Keep this private.").hexdigest(),
            }, source=f"/documents/{doc}/")
            self.assertEqual(self.post("/ask/", {"question": "Audit?"}).status_code, 409)
            self.post("/ask/", {**question, "question": "What is a unicorn?"})
            model.assert_not_called()
            model.return_value.status_code = 200
            part = {"type": "output_text", "text": "Audit finding [1]."}
            model.return_value.json.return_value = {"status": "completed", "output": [
                {"type": "reasoning"}, {"type": "message", "content": [part]}]}
            result = self.post("/ask/", question)
            self.assertIn(b"Audit finding [1].", result.data)
            self.assertIn(f"/documents/{doc}/files/{rev}/?view=1#page=2".encode(), result.data)
            self.assertEqual(model.call_args.args[0], "https://api.openai.com/v1/responses")
            kwargs = model.call_args.kwargs
            self.assertFalse(kwargs["allow_redirects"])
            self.assertFalse(kwargs["json"]["store"])
            self.assertEqual(kwargs["headers"]["Authorization"], "Bearer test-provider-secret")
            self.assertIn("[1] Audit evidence ", kwargs["json"]["input"])
            for private in ("tail", "reader@example.com", "Audit report", "Keep this private.", "test-provider-secret"):
                self.assertNotIn(private, str(kwargs["json"]))
            part["text"] = "Bad reference [1] [999]."
            self.assertNotIn(b"Bad reference", self.post("/ask/", question).data)
            model.return_value.status_code = 429
            self.assertIn(b"Matching pages", self.post("/ask/", question).data)
            model.reset_mock()
            self.client = admin
            self.post(share, {**approve, "sharing": "stop"}, source=settings)
            self.assertIn(b"No sharing", self.client.get(settings).data)
            self.post(share, approve, source=settings)
            with self.app.app_context():
                run("UPDATE portal_document SET current_id=NULL WHERE id=?", doc)
                self.assertIsNone(one("SELECT * FROM trust_chat_approval"))
            self.app.config.update(CHAT_MODEL="different-model")
            self.assertEqual(self.client.get("/ask/").status_code, 404)
            model.assert_not_called()

    def test_deepl_is_optional_and_only_receives_the_question(self):
        self.sign_in("admin", staff=True)
        self.app.config.update(CHAT_MODEL="test", DEEPL_API_KEY="translation-key:fx", DEEPL_TARGET_LANG="EN-GB")
        self.post("/manage/settings/chat/", {"enabled": "on"})
        doc, rev = self.upload()
        with self.app.app_context():
            run("UPDATE portal_revision SET published=? WHERE id=?", now(), rev)
            run("UPDATE portal_document SET current_id=?,agreement='' WHERE id=?", rev, doc)
            run("INSERT INTO trust_chat_document(document_id,indexed_revision) VALUES (?,?)", doc, rev)
            run("INSERT INTO trust_chat_passage VALUES (?,?,1,?)", doc, rev, "Retention period is 24 months.")
        question = {"question": "Welke bewaartermijn geldt?"}
        with patch("portal.chat_providers.post_json") as post:
            self.post("/ask/", question)
            post.assert_not_called()
            translated = {"translations": [{"text": "What retention period applies?"}]}
            response = {"message": {"content": "24 maanden [1]."}}
            post.side_effect = [translated, response]
            result = self.post("/ask/", {**question, "translate": "on"})
            self.assertIn(b"24 maanden [1].", result.data)
            translation, model = post.call_args_list
            self.assertEqual(translation.args[:3], ("https://api-free.deepl.com/v2/translate",
                             {"Authorization": "DeepL-Auth-Key translation-key:fx"},
                             {"text": [question["question"]], "target_lang": "EN-GB"}))
            self.assertIn(question["question"], model.args[2]["messages"][1]["content"])
            self.assertEqual(model.args[1], {})
            post.side_effect = [requests.ReadTimeout, response]
            result = self.post("/ask/", {"question": "Retention?", "translate": "on"})
            self.assertIn(b"DeepL was unavailable", result.data)
            self.assertIn(b"24 maanden [1].", result.data)

            def revoke_while_translating(*args):
                run("DELETE FROM trust_chat_document WHERE document_id=?", doc)
                return translated

            post.reset_mock()
            post.side_effect = revoke_while_translating
            result = self.post("/ask/", {**question, "translate": "on"})
            self.assertEqual(post.call_count, 1)
            self.assertNotIn(b"24 maanden", result.data)

    def test_provider_formats_and_invalid_configuration(self):
        self.app.config.update(CHAT_MODEL="example", CHAT_API_KEY="test-api-key",
                               CHAT_API_URL="https://gateway.example.com/v1/chat/completions")
        with self.app.app_context(), patch("portal.chat_providers.requests.Session.post") as post:
            post.return_value.status_code = 200
            for name, hostname in (("gemini", "generativelanguage.googleapis.com"), ("mistral", "api.mistral.ai"),
                                   ("openai-compatible", "gateway.example.com"), ("anthropic", "api.anthropic.com")):
                with self.subTest(provider=name):
                    self.app.config.update(CHAT_PROVIDER=name)
                    claude = name == "anthropic"
                    answer = "Example [1]"
                    post.return_value.json.return_value = (
                        {"content": [{"type": "text", "text": answer}]} if claude else
                        {"choices": [{"message": {"content": answer}}]})
                    self.assertEqual(generate_answer(provider(), "Question", [{"body": "Evidence"}]), answer)
                    self.assertEqual(urlsplit(post.call_args.args[0]).hostname, hostname)
                    self.assertFalse(post.call_args.kwargs["allow_redirects"])
                    self.assertIn("Evidence", post.call_args.kwargs["json"]["messages"][-1]["content"])
                    headers = post.call_args.kwargs["headers"]
                    self.assertEqual(headers["x-api-key" if claude else "Authorization"],
                                     "test-api-key" if claude else "Bearer test-api-key")
            self.app.config.update(CHAT_PROVIDER="openai-compatible")
            for url in ("http://example.org/chat/completions", "https://user@host/chat/completions",
                        "https://example.org/chat/completions?key=abc", "https://example.org"):
                self.app.config.update(CHAT_API_URL=url)
                self.assertTrue(provider().error)
            self.app.config.update(CHAT_PROVIDER="openai", CHAT_API_KEY="")
            self.assertTrue(provider().error)
            self.app.config.update(CHAT_PROVIDER="unknown")
            self.assertTrue(provider().error)

    def test_manage_homepage_logo_and_team(self):
        settings = "/manage/settings/"
        new_member = settings + "team/new/"

        def upload_image():
            data = io.BytesIO()
            Image.new("RGBA", (20, 20), (130, 20, 40, 255)).save(data, "PNG")
            data.seek(0)
            return data, "image.png"

        self.assertEqual(self.client.get(new_member).status_code, 302)
        self.sign_in("reader")
        self.assertEqual(self.client.get(new_member).status_code, 403)
        self.client = self.app.test_client()
        self.sign_in("admin", staff=True)
        self.assertEqual(self.post(settings, {
            "name": "Trust Centre", "introduction": "Browse our compliance documents.",
            "team": "Meet the team.", "show_demo_team": "on", "font": "sans",
            "accent": "#076e65", "ink": "#132a42", "logo_image": upload_image(),
        }).status_code, 302)
        fields = {"name": "Alex Example", "role": "Compliance Lead", "expertise": "Policy and audit"}
        self.assertIn(b"800", self.client.get(new_member).data)
        multiple = self.post(new_member, {**fields, "photo": [upload_image(), upload_image()]})
        self.assertIn(b"Choose one portrait per team member.", multiple.data)
        invalid = self.post(new_member, {**fields, "photo": (io.BytesIO(b"<svg/>"), "fake.png")})
        self.assertIn(b"Choose a readable PNG", invalid.data)
        self.assertEqual(self.post(new_member, {**fields, "photo": upload_image()}).status_code, 302)
        with self.app.app_context():
            logo = one("SELECT logo_image_id FROM portal_branding")["logo_image_id"]
            member = one("SELECT * FROM trust_team_member")
            logo_path = f"/homepage-images/{logo}/"
            photo_path = f"/homepage-images/{member['photo_id']}/"
            self.assertIn(self.app.config["BASE_URL"] + logo_path, branded_email("Welcome", "Hello"))

        for index in range(2, 6):
            result = self.post(new_member, {**fields, "name": f"Team member {index}"})
            self.assertEqual(result.status_code, 302)
        self.assertEqual(self.client.get(settings + "team/").data.count(b">Edit profile</a>"), 5)
        visitor = self.app.test_client()
        homepage = visitor.get("/").data
        for item in ("Browse our compliance documents.", "Meet the team.", "Alex Example",
                     "Compliance Lead", "Policy and audit", logo_path, photo_path):
            self.assertIn(item.encode(), homepage)
        self.assertEqual(homepage.count(b'<article class="profile">'), 5)
        self.assertNotIn(b"Edit team members", homepage)
        self.assertNotIn(b"Fictional team", homepage)
        self.assertEqual(visitor.get(logo_path).mimetype, "image/png")
        self.assertEqual(visitor.get(photo_path).mimetype, "image/jpeg")

        edit = settings + f"team/{member['id']}/"
        self.assertIn(b"Alex Example", self.client.get(edit).data)
        update = {**fields, "name": "Alex Updated", "role": "Privacy Lead", "expertise": "Privacy and audit"}
        self.assertEqual(self.post(edit, update).status_code, 302)
        homepage = visitor.get("/").data
        for value in update.values():
            self.assertIn(value.encode(), homepage)
        self.assertNotIn(b"Alex Example", homepage)
        self.assertEqual(visitor.get(photo_path).status_code, 200)
        self.assertEqual(self.post(edit + "delete/").status_code, 302)
        self.assertNotIn(b"Alex Updated", visitor.get("/").data)
        self.assertEqual(visitor.get(photo_path).status_code, 404)

    def test_public_catalogue_counts_and_search(self):
        self.sign_in("admin", staff=True)
        doc, rev = self.upload()
        visitor = self.app.test_client()
        self.assertNotIn(b"1 document</span>", visitor.get("/").data)
        self.assertNotIn(b"Audit report", visitor.get("/library/?q=audit").data)

        publish = f"/manage/documents/{doc}/versions/{rev}/publish/"
        self.assertEqual(self.post(publish).status_code, 302)
        self.assertIn(b"1 document</span>", visitor.get("/").data)
        result = visitor.get("/library/?q=scope+AUDIT&category=Reports")
        self.assertIn(b"Audit report", result.data)
        self.assertIn(b"Expert required", result.data)
        self.assertNotIn(b"/files/", result.data)
        self.assertNotIn(b"Keep this private.", result.data)
        self.assertNotIn(b"Audit report", visitor.get("/library/?q=private").data)
        self.assertNotIn(b"Audit report", visitor.get("/library/?q=audit&category=Policies").data)
        self.assertIn(b"Audit report", visitor.get("/library/?q=reports").data)
        self.assertIn(b"&lt;script&gt;", visitor.get("/library/?q=%3Cscript%3E").data)

    def test_only_previous_default_colour_pair_is_updated(self):
        with self.app.app_context():
            for accent, ink, expected in (
                ("#254E3E", "#192a25", ("#123E59", "#112E45")),
                ("#254E3E", "#113344", ("#254E3E", "#113344")),
                ("#ffcc11", "#192A25", ("#ffcc11", "#192A25")),
            ):
                run("UPDATE portal_branding SET accent=?,ink=?", accent, ink)
                run("UPDATE trust_installed SET version=10")
                initialize()
                self.assertEqual(tuple(one("SELECT accent,ink FROM portal_branding")), expected)

    def test_upload_publish_agreement_and_access_request(self):
        self.sign_in("admin", staff=True)
        self.assertIn(b"Access requests", self.client.get("/manage/").data)
        doc, rev = self.upload()
        path = f"/documents/{doc}/"
        download = f"{path}files/{rev}/"
        self.assertEqual(self.client.get(path).status_code, 404)
        preview = f"/manage/documents/{doc}/versions/{rev}/preview/"
        with self.client.get(preview) as pdf:
            self.assertEqual(pdf.headers["Content-Security-Policy"], "sandbox; default-src 'none'")
            self.assertEqual(pdf.data, b"%PDF-1.4\nreport")
        publish = f"/manage/documents/{doc}/versions/{rev}/publish/"
        self.assertEqual(self.post(publish).status_code, 302)
        self.post("/account/logout/", source="/")
        visitor_page = self.client.get(path).data
        self.assertIn(f'href="/account/login/?next={path}">Sign in</a>'.encode(), visitor_page)
        self.assertIn(f'href="/account/request/?document={doc}">Request an account</a>'.encode(), visitor_page)
        self.assertNotIn(b"Send access request", visitor_page)
        self.assertNotIn(download.encode(), visitor_page)
        self.sign_in("reader")
        self.assertEqual(self.client.get(preview).status_code, 403)
        reader_page = self.client.get(path).data
        self.assertIn(b"Expert required", reader_page)
        self.assertIn(b"Send access request", reader_page)
        self.assertNotIn(b"Request an account", reader_page)
        self.assertEqual(self.client.get(download).status_code, 403)
        for _ in range(2):
            self.assertEqual(self.post(path + "request/", source=path).status_code, 302)
        with self.app.app_context():
            self.assertEqual(len(rows("SELECT * FROM portal_outgoingmail")), 1)
            run("UPDATE portal_account SET tier=30 WHERE id=?", self.reader)
        self.assertEqual(self.client.get(download).status_code, 403)
        response = self.client.get(path)
        digest = re.search(rb'name="digest" value="([^"]+)"', response.data).group(1).decode()
        self.assertEqual(self.post(path + "agreement/", {"digest": digest, "agree": "yes"}, source=path).status_code, 302)
        with self.client.get(download) as pdf:
            self.assertEqual(pdf.headers["Content-Security-Policy"], "sandbox; default-src 'none'")
            self.assertEqual(pdf.data, b"%PDF-1.4\nreport")
            self.assertEqual(pdf.headers["Cache-Control"], "no-store")
        with self.app.app_context():
            run("UPDATE portal_document SET agreement='Changed' WHERE id=?", doc)
        self.assertEqual(self.client.get(download).status_code, 403)

    def test_sso_settings_owner_only_and_existing_account_link(self):
        settings = "/manage/settings/sso/"
        login = "/account/login/"
        connection = "/account/sso/connection/"
        start = "/account/sso/start/"
        issuer = "https://identity.example.com"
        key = RSAKey.generate_key(2048, private=True, parameters={"kid": "fixture"})
        provider = {name: issuer + path for name, path in {
            "authorization_endpoint": "/authorize", "token_endpoint": "/token", "jwks_uri": "/keys",
        }.items()}
        self.app.config.update(SSO_CLIENT_SECRET="fixture-only", BASE_URL="https://trust.example.com")
        self.assertNotIn(b"Continue with", self.client.get(login).data)
        self.sign_in("admin", staff=True)
        self.assertEqual(self.client.get(settings).status_code, 403)
        self.post("/account/logout/", source="/")
        self.sign_in("owner", staff=True)
        self.assertIn(b"https://trust.example.com/account/sso/callback/", self.client.get(settings).data)
        callback_query = {}

        def token(**kwargs):
            self.assertTrue(kwargs["code_verifier"])
            now_epoch = int(time.time())
            signed = jwt.encode({"alg": "RS256", "kid": "fixture"}, {
                "sub": "reader-example-subject", "iss": issuer, "aud": "fixture-client",
                "iat": now_epoch, "exp": now_epoch + 300, "nonce": callback_query["nonce"][0],
            }, key)
            return {"id_token": signed, "access_token": "fixture-token"}

        def authorize(response):
            nonlocal callback_query
            self.assertEqual(response.status_code, 302)
            callback_query = parse_qs(urlsplit(response.location).query)
            self.assertEqual(callback_query["code_challenge_method"], ["S256"])
            self.assertEqual(callback_query["scope"], ["openid"])
            return "/account/sso/callback/?code=fixture-code&state=" + callback_query["state"][0]

        with patch("portal.sso.discovery", return_value=provider), \
                patch("portal.sso.OIDCClient.fetch_access_token", side_effect=token), \
                patch("portal.sso.OIDCClient.fetch_jwk_set", return_value={"keys": [key.as_dict(private=False)]}):
            result = self.post(settings, {"enabled": "on", "label": "Example Provider", "issuer": issuer,
                                          "client_id": "fixture-client", "token_auth": "client_secret_basic"})
            self.assertEqual(result.status_code, 302)
            self.post("/account/logout/", source="/")
            provider_login = self.client.get(login)
            self.assertIn(b"Continue with Example Provider", provider_login.data)
            self.assertNotIn("form-action", provider_login.headers["Content-Security-Policy"])
            self.assertIn("form-action 'self'", self.client.get("/").headers["Content-Security-Policy"])
            unlinked = authorize(self.post(start, source=login))
            self.assertIn("/account/login/", self.client.get(unlinked).location)
            self.sign_in("reader")
            invalid = self.post(connection, {"password": "invalid", "action": "link"})
            self.assertIn(b"Enter your current Trust Centre password", invalid.data)
            link = authorize(self.post(connection, {"password": PASSWORD, "action": "link"}))
            self.assertEqual(self.client.get(link).location, connection)
            self.assertIn(b"Your account is connected", self.client.get(connection).data)
            self.post("/account/logout/", source="/")
            signed_in = authorize(self.post(start, {"next": "/library/"}, source=login))
            self.assertEqual(self.client.get(signed_in).location, "/library/")
            self.assertEqual(self.client.get("/notifications/").status_code, 200)
            self.assertEqual(self.client.get("/manage/").status_code, 403)

    def test_public_tier_and_signed_out_agreement(self):
        self.sign_in("admin", staff=True)
        identifier, revision = self.upload()
        doc_path = f"/documents/{identifier}/"
        file = f"{doc_path}files/{revision}/"
        edit = f"/manage/documents/{identifier}/"
        fields = {"title": "Audit report", "teaser": "Scope of the audit.", "category_id": self.category,
                  "minimum_tier": 0, "retain_previous": 1, "agreement": ""}
        self.assertIn(b'Public allows anyone', self.client.get(edit).data)
        self.assertEqual(self.post(edit, fields).status_code, 302)
        guest = self.app.test_client()
        self.assertEqual(guest.get(file).status_code, 404)
        publish = f"/manage/documents/{identifier}/versions/{revision}/publish/"
        self.assertEqual(self.post(publish).status_code, 302)
        self.assertIn(b">Public</span>", guest.get("/library/").data)
        with guest.get(file) as pdf:
            self.assertEqual(pdf.headers["Content-Security-Policy"], "sandbox; default-src 'none'")
            self.assertEqual(pdf.data, b"%PDF-1.4\nreport")
            self.assertEqual(pdf.headers["Cache-Control"], "no-store")

        account = f"/manage/accounts/{self.reader}/"
        self.assertEqual(self.post(account, {"username": "reader", "email": "reader@example.com",
                                            "tier": 0, "is_active": "on"}).status_code, 302)
        self.assertIn(b'<option value="0" selected>Public', self.client.get(account).data)
        fields["agreement"] = "Read this first."
        self.assertEqual(self.post(edit, fields).status_code, 302)
        self.assertEqual(guest.get(file).location, doc_path)
        page = guest.get(doc_path)
        csrf = re.search(rb'name="csrf_token" value="([^"]+)"', page.data).group(1).decode()
        digest = re.search(rb'name="digest" value="([^"]+)"', page.data).group(1).decode()
        self.assertEqual(guest.post(doc_path + "agreement/", data={
            "csrf_token": csrf, "digest": digest, "agree": "yes",
        }).status_code, 302)
        with guest.get(file) as pdf:
            self.assertEqual(pdf.status_code, 200)
        self.assertEqual(self.app.test_client().get(file).location, doc_path)

        fields["agreement"] = "Revised terms."
        self.assertEqual(self.post(edit, fields).status_code, 302)
        self.assertEqual(guest.get(file).location, doc_path)
        fields.update(agreement="", minimum_tier=10)
        self.assertEqual(self.post(edit, fields).status_code, 302)
        self.assertIn("/account/login/", guest.get(file).location)
        self.post("/account/logout/", source="/")
        self.sign_in("reader")
        self.assertEqual(self.client.get(file).status_code, 403)

    def test_staff_roles_mfa_and_csrf(self):
        self.sign_in("admin", staff=True)
        self.assertEqual(self.client.get("/manage/").status_code, 200)
        self.assertEqual(self.client.get(f"/manage/accounts/{self.owner}/").status_code, 404)
        self.assertEqual(self.client.get(f"/manage/accounts/{self.admin}/").status_code, 404)
        account = f"/manage/accounts/{self.reader}/"
        self.assertEqual(self.client.post(account).status_code, 400)
        self.assertNotIn(b'name="role"', self.client.get(account).data)
        data = {"username": "reader", "email": "reader@example.com", "tier": 20, "is_active": "on", "role": "admin"}
        self.assertEqual(self.post(account, data).status_code, 302)
        with self.app.app_context():
            self.assertEqual(one("SELECT is_staff,tier FROM portal_account WHERE id=?", self.reader)["is_staff"], 0)
        self.post("/account/logout/", source="/")
        self.sign_in("owner", staff=True, target="/manage/")
        self.assertIn(b'name="role"', self.client.get(account).data)
        self.assertEqual(self.post(account, data).status_code, 302)
        with self.app.app_context():
            self.assertEqual(one("SELECT is_staff FROM portal_account WHERE id=?", self.reader)["is_staff"], 1)

    def test_accounts_show_self_and_protect_the_last_owner(self):
        with self.app.app_context():
            other_admin = self.account("other-admin", staff=True)
        self.sign_in("admin", staff=True)
        listing = self.client.get("/manage/accounts/").data
        self.assertIn(b"admin@example.com</strong>", listing)
        self.assertIn(b">You</span>", listing)
        self.assertIn(b"View only", listing)
        self.assertIn(b"other-admin@example.com</strong>", listing)
        self.assertEqual(self.client.get(f"/manage/accounts/{other_admin}/").status_code, 404)
        own = f"/manage/accounts/{self.admin}/"
        payload = {"email": "changed@example.com", "tier": 30, "role": "owner", "is_active": "on"}
        self.assertEqual(self.post(own, payload, source="/manage/accounts/").status_code, 404)
        self.assertEqual(self.post(own + "reset/", source="/manage/accounts/").status_code, 404)
        self.assertEqual(self.post(own + "delete/", source="/manage/accounts/").status_code, 404)
        self.post("/account/logout/", source="/")
        self.sign_in("owner", staff=True)
        owner = f"/manage/accounts/{self.owner}/"
        self.assertIn(b'href="' + owner.encode() + b'"', self.client.get("/manage/accounts/").data)
        existing = {"email": "owner@example.com", "tier": 30, "role": "owner", "is_active": "on"}
        self.assertEqual(self.post(owner, existing).status_code, 302)
        self.assertIn(b"Keep at least one active Owner account.", self.post(owner, {**existing, "role": "admin"}).data)
        self.assertEqual(self.post(owner + "delete/").location, owner)
        self.assertEqual(self.post(own, {**payload, "email": "admin@example.com"}).status_code, 302)
        self.assertEqual(self.post(owner, {**existing, "role": "admin"}).location, "/account/login/")
        with self.app.app_context():
            self.assertEqual(one("SELECT is_superuser FROM portal_account WHERE id=?", self.admin)["is_superuser"], 1)
            self.assertEqual(one("SELECT is_superuser FROM portal_account WHERE id=?", self.owner)["is_superuser"], 0)

    def test_login_uses_email_and_accepts_address_case_variations(self):
        self.assertIn(b"Check your email address and password",
                      self.post("/account/login/", {"email": "reader", "password": PASSWORD}).data)
        reply = self.post("/account/login/", {"email": "Reader@Example.COM", "password": PASSWORD})
        self.assertEqual(reply.location, "/library/")

    def test_owner_can_change_admin_mfa_and_revokes_existing_sessions(self):
        target = f"/manage/accounts/{self.admin}/mfa/"
        self.sign_in("admin", staff=True)
        self.assertEqual(self.post(target, {"require_admin_mfa": "0"}, source="/").status_code, 403)
        admin_browser = self.client
        self.client = self.app.test_client()
        with self.app.app_context():
            run("UPDATE portal_account SET require_admin_mfa=0 WHERE id=?", self.owner)
        self.sign_in("owner", staff=True)
        owner_browser = self.client
        owner_target = f"/manage/accounts/{self.owner}/mfa/"
        self.assertEqual(self.post(owner_target, {"require_admin_mfa": "0"}, source="/").status_code, 404)
        edit = f"/manage/accounts/{self.admin}/"
        self.assertIn(b"Administrator MFA", self.client.get(edit).data)
        self.assertEqual(self.post(target, {"require_admin_mfa": "0"}, source=edit).status_code, 302)
        self.assertIn("/account/login/", admin_browser.get("/manage/").location)

        self.client = admin_browser
        self.sign_in("admin", target="/manage/")
        self.assertEqual(admin_browser.get("/manage/").status_code, 200)
        self.client = owner_browser
        self.assertEqual(self.post(target, {"require_admin_mfa": "1"}, source=edit).status_code, 302)
        self.assertIn("/account/login/", admin_browser.get("/manage/").location)
        self.client = admin_browser
        challenge = self.post("/account/login/", {"email": "admin@example.com", "password": PASSWORD})
        self.assertIn("/account/authenticator/", challenge.location)

    def test_deleted_admin_loses_access_from_an_open_session(self):
        self.sign_in("admin", staff=True)
        admin_browser = self.client
        self.assertIn(b'session-status.js', admin_browser.get("/manage/").data)
        self.assertEqual(admin_browser.get("/manage/session/").json, {"account": self.admin})
        self.client = self.app.test_client()
        self.sign_in("owner", staff=True)
        self.assertEqual(self.post(f"/manage/accounts/{self.admin}/delete/").status_code, 302)
        self.assertEqual(admin_browser.get("/manage/session/").status_code, 401)
        self.assertIn("/account/login/", admin_browser.get("/manage/").location)
        with self.app.app_context():
            self.assertIsNone(one("SELECT sid_hash FROM trust_session WHERE account_id=?", self.admin))

    def test_header_shows_the_signed_in_account_and_access(self):
        self.assertNotIn(b'class="account-summary"', self.client.get("/").data)
        self.sign_in("reader")
        home = self.client.get("/").data
        self.assertIn(b'class="account-name">reader@example.com</span>', home)
        self.assertIn(b'>Basic access</span>', home)
        self.post("/account/logout/", source="/")
        self.sign_in("admin", staff=True)
        self.assertIn(b'>Admin</span>', self.client.get("/manage/").data)
        self.post("/account/logout/", source="/")
        self.sign_in("owner", staff=True)
        self.assertIn(b'>Owner</span>', self.client.get("/manage/").data)

    def test_deleted_customer_loses_access_from_an_open_session(self):
        self.assertNotIn(b"session-status.js", self.client.get("/library/").data)
        self.assertEqual(self.client.get("/account/session/").status_code, 401)
        self.sign_in("reader")
        customer_browser = self.client
        self.assertIn(b"session-status.js", customer_browser.get("/library/").data)
        status = customer_browser.get("/account/session/")
        self.assertEqual(status.json, {"account": self.reader, "tier": 10})
        self.assertEqual(status.headers["Cache-Control"], "no-store")
        self.client = self.app.test_client()
        self.sign_in("admin", staff=True)
        self.assertEqual(self.post(f"/manage/accounts/{self.reader}/delete/").status_code, 302)
        self.assertEqual(customer_browser.get("/account/session/").status_code, 401)
        self.assertIn("/account/login/", customer_browser.get("/notifications/").location)
        self.assertNotIn(b"session-status.js", customer_browser.get("/library/").data)

    def test_legacy_cookie_requires_a_fresh_sign_in(self):
        with self.app.app_context():
            account = one("SELECT * FROM portal_account WHERE id=?", self.admin)
            with self.client.session_transaction() as cookie:
                cookie.update(account=self.admin, stamp=signature(account), otp=None)
        response = self.client.get("/manage/documents/")
        self.assertIn("/account/login/", response.location)

    def test_sign_out_and_disabling_revoke_sessions(self):
        self.sign_in("reader")
        signed_out = self.app.test_client()
        signed_out.set_cookie("trust_session", self.client.get_cookie("trust_session").value)
        self.assertEqual(signed_out.get("/notifications/").status_code, 200)
        self.post("/account/logout/", source="/")
        self.assertEqual(signed_out.get("/notifications/").status_code, 302)

        self.sign_in("reader")
        disabled = self.app.test_client()
        disabled.set_cookie("trust_session", self.client.get_cookie("trust_session").value)
        self.post("/account/logout/", source="/")
        # Sign the customer in again in another browser so its active session can be revoked by the admin.
        original = self.client
        self.client = disabled
        self.sign_in("reader")
        self.client = original
        self.sign_in("admin", staff=True)
        edit = f"/manage/accounts/{self.reader}/"
        details = {"username": "reader", "email": "reader@example.com", "tier": 10}
        self.assertEqual(self.post(edit, details).status_code, 302)
        self.assertEqual(self.post(edit, {**details, "is_active": "on"}).status_code, 302)
        self.assertEqual(disabled.get("/notifications/").status_code, 302)

    def test_password_reset_queues_mail_and_uses_a_token_free_form(self):
        stale = self.app.test_client()
        self.sign_in("reader")
        stale.set_cookie("trust_session", self.client.get_cookie("trust_session").value)
        with patch("portal.auth.send") as send:
            known = self.post("/account/reset/", {"email": "reader@example.com"})
            unknown = self.post("/account/reset/", {"email": "unknown@example.com"})
            # Compare the entire response except for the per-response CSP style nonce.
            def without_nonce(response):
                nonce = re.search(r"'nonce-([^']+)'", response.headers["Content-Security-Policy"])[1]
                return response.data.replace(f'nonce="{nonce}"'.encode(), b'nonce=""')

            self.assertEqual(without_nonce(known), without_nonce(unknown))
            send.assert_not_called()
            with self.app.app_context():
                self.assertEqual(len(rows("SELECT id FROM portal_outgoingmail WHERE password_reset=1")), 2)
            worker = self.app.test_cli_runner().invoke(args=["send_queue"])
            self.assertEqual(worker.exit_code, 0, worker.output)
            self.assertEqual(send.call_count, 1)
        body = send.call_args.args[2]
        link = re.search(r"/account/reset/confirm/[^/]+/", body).group(0)
        start = self.client.get(link)
        self.assertEqual(start.headers["Referrer-Policy"], "no-referrer")
        self.assertEqual(start.location, "/account/reset/confirm/")
        password = "replacement-test-password"
        self.assertEqual(self.post(start.location, {"password": password, "confirmation": password}).status_code, 302)
        self.client.get(link)
        self.assertIn(b"expired or already been used", self.client.get(start.location).data)
        self.assertEqual(stale.get("/notifications/").status_code, 302)
        response = self.post("/account/login/", {"email": "reader@example.com", "password": password})
        self.assertEqual(response.status_code, 302)

    def test_smtp_message_wire_format(self):
        self.app.config.update(MAIL_CONSOLE=False, SMTP_SSL=False,
                               FROM_EMAIL="Équipe conformité <trust@example.com>")
        subject = ("Révision disponible " * 15).rstrip()
        body = "Résumé : accès à la dernière version. " * 40
        with self.app.app_context(), patch("portal.services.smtplib.SMTP") as smtp:
            relay = smtp.return_value.__enter__.return_value
            relay.has_extn.return_value = False
            relay.send_message.side_effect = lambda *args, **kwargs: send_message(relay, *args, **kwargs)
            send("reader@bücher.example", subject, body)
            send("reader@bücher.example", "Document updated", "Example body")
            first, second = (call.args for call in relay.sendmail.call_args_list)

        envelope_from, recipients, wire = first[:3]
        self.assertEqual(envelope_from, "trust@example.com")
        self.assertEqual(recipients, ["reader@xn--bcher-kva.example"])
        self.assertTrue(wire.isascii())
        self.assertNotRegex(wire, rb"(?<!\r)\n|\r(?!\n)")
        headers, payload = wire.split(b"\r\n\r\n", 1)
        self.assertTrue(all(len(line) <= 78 for line in headers.split(b"\r\n")))
        self.assertTrue(all(len(line) <= 998 for line in payload.split(b"\r\n")))
        parser = BytesParser(policy=policy.default)
        message = parser.parsebytes(wire)
        self.assertFalse(message.defects)
        self.assertEqual(parsedate_to_datetime(message["Date"]).utcoffset().total_seconds(), 0)
        self.assertRegex(message["Message-ID"], r"^<[^@]+@[^>]+>$")
        self.assertNotEqual(message["Message-ID"], parser.parsebytes(second[2])["Message-ID"])
        self.assertEqual(message["From"].addresses[0].display_name, "Équipe conformité")
        self.assertEqual(message["Subject"], subject)
        self.assertEqual(message["MIME-Version"], "1.0")
        self.assertEqual(message.get_content_type(), "multipart/alternative")
        plain, html = message.iter_parts()
        self.assertEqual(plain.get_content_type(), "text/plain")
        self.assertEqual(html.get_content_type(), "text/html")
        for part in (plain, html):
            self.assertEqual(part.get_content_charset(), "utf-8")
            self.assertEqual(part["Content-Transfer-Encoding"], "base64")
            self.assertTrue(all(len(line) <= 76 for line in part.get_payload().splitlines()))
        self.assertEqual(plain.get_content().rstrip("\r\n"), body)
        self.assertIn("Trust Centre", html.get_content())
        self.assertNotIn("<img", html.get_content())

    def test_email_uses_configured_logo_and_safe_action_links(self):
        self.app.config.update(MAIL_CONSOLE=False, SMTP_SSL=False, BASE_URL="https://trust.example.com")
        link = "https://trust.example.com/documents/1/"
        stop = "https://trust.example.com/subscription/token/"
        with self.app.app_context(), patch("portal.services.smtplib.SMTP") as smtp:
            run("UPDATE portal_branding SET logo_url=?,name=?", "https://example.com/logo.png", "Alder & Quay")
            send("reader@example.com", "New report", f"<script>alert(1)</script>\n\n"
                 f"Open in the Trust Centre: {link}\n\nUnsubscribe: {stop}")
            message = smtp.return_value.__enter__.return_value.send_message.call_args.args[0]
        html = message.get_body(preferencelist=("html",)).get_content()
        self.assertIn('src="https://example.com/logo.png"', html)
        self.assertIn("Alder &amp; Quay", html)
        self.assertIn(f'href="{link}"', html)
        self.assertIn(f'href="{stop}"', html)
        self.assertIn("&lt;script&gt;", html)
        self.assertNotIn("<script>", html)

    def test_email_follows_active_colours_and_fonts(self):
        with self.app.app_context():
            run("UPDATE portal_branding SET accent='#F6B67C',ink='#17234A',font='serif'")
            email = branded_email("New report", "Example body")
            self.assertIn("background:#17234A", email)
            self.assertIn("font-family:Georgia", email)
            self.assertNotIn("@font-face", email)
            run("""INSERT INTO trust_font(key,name,regular,medium,italic,medium_italic)
                   VALUES ('example','Example','https://fonts.example.com/regular.woff2',
                           'https://fonts.example.com/medium.woff2','','')""")
            run("UPDATE portal_branding SET font='example'")
            email = branded_email("New report", "Example body")
            self.assertIn("@font-face", email)
            self.assertIn("https://fonts.example.com/medium.woff2", email)
            self.assertIn("Portal Webfont", email)
            self.assertNotIn("nonce=", email)

    def test_smtp_negotiates_international_mailboxes(self):
        self.app.config.update(MAIL_CONSOLE=False, SMTP_SSL=False)
        with self.app.app_context(), patch("portal.services.smtplib.SMTP") as smtp:
            relay = smtp.return_value.__enter__.return_value
            relay.has_extn.side_effect = lambda name: name.lower() == "smtputf8"
            relay.send_message.side_effect = lambda *args, **kwargs: send_message(relay, *args, **kwargs)
            send("δοκιμή@example.com", "Test", "Example body")
            self.assertIn("SMTPUTF8", relay.sendmail.call_args.args[3])
            relay.has_extn.side_effect = None
            relay.has_extn.return_value = False
            with self.assertRaises(smtplib.SMTPNotSupportedError):
                send("δοκιμή@example.com", "Test", "Example body")
            self.assertEqual(relay.sendmail.call_count, 1)

    def test_smtp_rejects_invalid_envelope_addresses(self):
        self.app.config.update(MAIL_CONSOLE=False, SMTP_SSL=False, FROM_EMAIL="trust")
        with self.app.app_context(), patch("portal.services.smtplib.SMTP") as smtp:
            with self.assertRaises(ValueError):
                send("reader@example.com", "Test", "Example body")
            smtp.assert_not_called()

    def test_admin_can_delete_only_declined_account_requests(self):
        self.post("/account/request/", {"email": "new@example.com", "company": "Example"})
        self.sign_in("admin", staff=True)
        with self.app.app_context():
            identifier = one("SELECT id FROM trust_account_request")["id"]
        review = "/manage/accounts/requests/"
        delete = f"{review}{identifier}/delete/"
        self.assertEqual(self.post(delete, source=review).status_code, 404)
        self.assertEqual(self.post(review + "review/", {"selected": identifier, "action": "decline"},
                                   source=review).status_code, 302)
        self.assertIn(delete.encode(), self.client.get(review).data)
        self.assertEqual(self.post(delete, source=review).status_code, 302)
        with self.app.app_context():
            self.assertIsNone(one("SELECT id FROM trust_account_request WHERE id=?", identifier))

    def test_account_request_notifies_access_inbox_with_review_link(self):
        self.app.config.update(BASE_URL="https://trust.example.com", MAIL_CONSOLE=False, SMTP_SSL=False)
        self.sign_in("admin", staff=True)
        doc, rev = self.upload()
        self.post(f"/manage/documents/{doc}/versions/{rev}/publish/")
        visitor = self.app.test_client()
        data = {"email": "new@example.com", "company": "Alder & Quay", "tier": 10}
        self.post(f"/account/request/?document={doc}", data, client=visitor)
        with self.app.app_context():
            entry = one("SELECT * FROM trust_account_request")
            self.assertEqual(entry["status"], "pending")
        with patch("portal.services.smtplib.SMTP") as smtp:
            result = self.app.test_cli_runner().invoke(args=["send_queue"])
            self.assertEqual(result.exit_code, 0, result.output)
            delivery = smtp.return_value.__enter__.return_value.send_message
            delivery.assert_called_once()
            message = delivery.call_args.args[0]
        self.assertEqual(message["To"], "compliance@example.com")
        self.assertEqual(message["Subject"], "New account request")
        plain = message.get_body(preferencelist=("plain",)).get_content()
        html = message.get_body(preferencelist=("html",)).get_content()
        anchor = f"request-{entry['id']}"
        path = "/manage/accounts/requests/"
        link = f"https://trust.example.com{path}#{anchor}"
        for value in ("Alder & Quay", "new@example.com", "Audit report", "Expert", link):
            self.assertIn(value, plain)
        self.assertNotIn("Keep this private.", plain)
        self.assertIn("Alder &amp; Quay", html)
        self.assertIn(f'href="{link}"', html)
        self.assertIn("Review account request", html)
        self.assertIn("/account/login/", visitor.get(path).location)
        self.assertIn(f'id="{anchor}"'.encode(), self.client.get(path).data)

    def test_account_request_without_access_inbox_still_awaits_approval(self):
        with self.app.app_context():
            run("UPDATE portal_branding SET access_inbox=''")
        result = self.post("/account/request/", {"email": "new@example.com", "company": "Example"})
        self.assertEqual(result.status_code, 302)
        with self.app.app_context():
            self.assertEqual(one("SELECT status FROM trust_account_request")["status"], "pending")
            self.assertFalse(rows("SELECT id FROM portal_outgoingmail"))

    def test_document_account_request_grants_reviewed_tier_in_one_step(self):
        self.sign_in("admin", staff=True)
        doc, rev = self.upload()
        self.post(f"/manage/documents/{doc}/versions/{rev}/publish/")
        with self.app.app_context():
            run("UPDATE portal_document SET minimum_tier=20 WHERE id=?", doc)
        visitor = self.app.test_client()
        path = f"/account/request/?document={doc}"
        login = visitor.get(f"/account/login/?next=/documents/{doc}/")
        self.assertIn(f'href="{path}"'.encode(), login.data)
        self.assertNotIn(b"Audit report", visitor.get("/account/request/").data)
        email = "customer@example.com"
        invalid = self.post(path, {"email": email}, client=visitor)
        self.assertIn(b"Audit report", invalid.data)
        self.assertIn(b"Pro required", invalid.data)
        result = self.post(path, {"email": email, "company": "Example", "tier": 30}, client=visitor)
        self.assertEqual(result.status_code, 302)
        with self.app.app_context():
            entry = one("SELECT * FROM trust_account_request")
            self.assertEqual((entry["document_id"], entry["document_title"], entry["tier"]), (doc, "Audit report", 20))
            self.assertIsNone(one("SELECT id FROM portal_account WHERE email=?", email))
        review = "/manage/accounts/requests/"
        page = self.client.get(review).data
        self.assertIn(b"Requested access to Audit report", page)
        self.assertIn(b"Pro required", page)
        self.assertIn(b'<option value="20" selected>Pro</option>', page)
        key = entry["id"]
        approval = {"selected": key, "action": "approve", f"required_{key}": 20, f"tier_{key}": 20}
        self.assertEqual(self.post(review + "review/", approval, source=review).status_code, 302)
        with self.app.app_context():
            account = one("SELECT * FROM portal_account WHERE email=?", email)
            self.assertEqual((account["tier"], account["is_staff"]), (20, 0))
            self.assertEqual(one("SELECT status FROM trust_account_request")["status"], "approved")
            self.assertEqual(len(rows("SELECT id FROM portal_outgoingmail WHERE setup_account_id=?", account["id"])), 1)
            self.assertFalse(rows("SELECT id FROM portal_accessrequest"))
            self.assertFalse(rows("SELECT id FROM portal_acceptance"))

    def test_document_account_request_rechecks_publication_and_tier(self):
        self.sign_in("admin", staff=True)
        doc, rev = self.upload()
        visitor = self.app.test_client()
        path = f"/account/request/?document={doc}"
        for value in (doc, "invalid", "9999999999999999999"):
            self.assertEqual(visitor.get(f"/account/request/?document={value}").status_code, 404)
        self.post(f"/manage/documents/{doc}/versions/{rev}/publish/")
        fields = {"company": "Example", "email": "new@example.com"}
        with self.app.app_context():
            run("UPDATE portal_document SET minimum_tier=0 WHERE id=?", doc)
        self.assertEqual(self.post(path, fields, source="/account/request/", client=visitor).status_code, 404)
        with self.app.app_context():
            run("UPDATE portal_document SET minimum_tier=30 WHERE id=?", doc)
        self.post(path, fields, client=visitor)
        review = "/manage/accounts/requests/"
        with self.app.app_context():
            key = one("SELECT id FROM trust_account_request")["id"]
            run("UPDATE portal_document SET minimum_tier=10 WHERE id=?", doc)
        approval = {"selected": key, "action": "approve", f"required_{key}": 30, f"tier_{key}": 30}
        self.post(review + "review/", approval, source=review)
        page = self.client.get(review).data
        self.assertIn(b"Basic required", page)
        self.assertIn(b"Originally required Expert", page)
        self.assertIn(b'<option value="10" selected>Basic</option>', page)
        self.post(f"/manage/documents/{doc}/delete/")
        page = self.client.get(review).data
        self.assertIn(b"Audit report", page)
        self.assertIn(b"No longer available", page)
        self.assertIn(b'<option value="0" selected>Public</option>', page)
        with self.app.app_context():
            self.assertIsNone(one("SELECT id FROM portal_account WHERE email=?", fields["email"]))
        approval.update({f"required_{key}": 0, f"tier_{key}": 10})
        self.post(review + "review/", approval, source=review)
        with self.app.app_context():
            self.assertEqual(one("SELECT tier FROM portal_account WHERE email=?", fields["email"])["tier"], 10)

    def test_account_requests_and_import_require_approval_before_setup(self):
        self.assertIn(b"Request an account", self.client.get("/account/login/").data)
        path = "/account/request/"
        email = "new-customer@example.com"
        self.assertIn(b"Enter a customer or company name", self.post(path, {"email": email}).data)
        self.assertEqual(self.post(path, {"email": email, "company": "Example Company"}).status_code, 302)
        self.assertEqual(self.post(path, {"email": email.upper(), "company": "Duplicate"}).status_code, 302)
        self.assertEqual(self.post(path, {"email": "reader@example.com", "company": "Existing"}).status_code, 302)
        self.assertIn("/account/login/", self.client.get("/manage/accounts/requests/").location)
        self.sign_in("admin", staff=True)
        file = b"email,company,tier\nimported@example.com,Imported Company,Public\nreader@example.com,Existing,Expert\n"
        import_result = self.post("/manage/accounts/import/", {"file": (io.BytesIO(file), "customers.csv")})
        self.assertEqual(import_result.status_code, 302)
        review = "/manage/accounts/requests/"
        page = self.client.get(review)
        self.assertIn(b"Example Company", page.data)
        self.assertIn(b"Imported Company", page.data)
        with self.app.app_context():
            pending = rows("SELECT * FROM trust_account_request ORDER BY id")
            self.assertEqual(len(pending), 2)
            self.assertEqual(pending[1]["tier"], 0)
            self.assertIsNone(one("SELECT id FROM portal_account WHERE email=?", email))
            alerts = rows("SELECT * FROM portal_outgoingmail")
            self.assertEqual(len(alerts), 1)
            self.assertEqual(alerts[0]["email"], "compliance@example.com")
            self.assertIn("Example Company", alerts[0]["body"])
            self.assertIn("None specified", alerts[0]["body"])
            self.assertIn("Default access level · Basic", alerts[0]["body"])
        ids = [entry["id"] for entry in pending]
        result = self.post(review + "review/", {"selected": ids, "action": "approve"}, source=review)
        self.assertEqual(result.status_code, 302)
        with self.app.app_context():
            customer = one("SELECT * FROM portal_account WHERE email=?", email)
            self.assertTrue(customer["password"].startswith("!setup:"))
            self.assertEqual(customer["is_staff"], 0)
            self.assertEqual(len(rows("SELECT id FROM portal_outgoingmail WHERE setup_account_id IS NOT NULL")), 2)
        self.post(review + "review/", {"selected": ids, "action": "approve"}, source=review)
        self.post("/account/logout/", source="/")
        denied = self.post("/account/login/", {"email": customer["email"], "password": PASSWORD})
        self.assertIn(b"Check your email address and password", denied.data)
        with patch("portal.services.send") as notify, patch("portal.auth.send") as send:
            result = self.app.test_cli_runner().invoke(args=["send_queue"])
            self.assertEqual(result.exit_code, 0, result.output)
        notify.assert_called_once_with("compliance@example.com", "New account request", alerts[0]["body"])
        self.assertEqual(send.call_count, 2)
        message = next(call.args for call in send.call_args_list if call.args[0] == email)
        self.assertIn(customer["username"], message[2])
        link = re.search(r"/account/reset/confirm/[^/]+/", message[2]).group(0)
        password = "initial-customer-password"
        start = self.client.get(link)
        self.assertEqual(start.location, "/account/reset/confirm/")
        self.assertEqual(self.post(start.location, {"password": password, "confirmation": password}).status_code, 302)
        self.client.get(link)
        self.assertIn(b"expired or already been used", self.client.get(start.location).data)
        signed_in = self.post("/account/login/", {"email": customer["email"], "password": password})
        self.assertEqual(signed_in.location, "/library/")

    def test_csv_confirmation_and_publish_notifications(self):
        self.sign_in("admin", staff=True)
        self.assertEqual(self.post("/manage/subscribers/import/", {
            "file": (io.BytesIO(b"email\nreader@example.com\nREADER@example.com\n"), "customers.csv"),
        }).status_code, 302)
        with self.app.app_context():
            subscriber = one("SELECT * FROM portal_subscriber")
            message = one("SELECT * FROM portal_outgoingmail")
            self.assertEqual(subscriber["status"], "pending")
        link = re.search(r"/subscription/[^/]+/", message["body"]).group(0)
        self.assertEqual(self.post(link, {"action": "confirm"}).status_code, 302)
        doc, rev = self.upload()
        self.assertEqual(self.post(f"/manage/documents/{doc}/versions/{rev}/publish/").status_code, 302)
        with self.app.app_context():
            self.assertEqual(len(rows("SELECT * FROM portal_outgoingmail")), 2)
        self.assertEqual(self.post(link, {"action": "off"}).status_code, 302)
        with patch("portal.services.send") as send:
            runner = self.app.test_cli_runner()
            result = runner.invoke(args=["send_queue"])
            self.assertEqual(result.exit_code, 0, result.output)
            send.assert_not_called()
