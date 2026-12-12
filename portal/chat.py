import json
import re
from threading import BoundedSemaphore

import requests
from flask import Blueprint, abort, current_app, flash, g, redirect, render_template, request, url_for

from .auth import limit, load_user
from .chat_index import chat_available
from .chat_providers import generate_answer, provider, translate_question, translation_target
from .db import rows
from .views import accepted, allowed

chat = Blueprint("chat", __name__)
generation_slot = BoundedSemaphore(1)
NO_SOURCE = "I couldn't find an answer in the documents available to you."
PROVIDER_ERRORS = (requests.RequestException, ValueError, KeyError, TypeError, AttributeError, IndexError)
STOP_WORDS = set("the and are was for does did what how when who which where why can you your our about "
                 "een het van over wat hoe wie waar zijn wordt voor jullie onze".split())


@chat.context_processor
def chat_context():
    return {"backend": provider(), "translation_target": translation_target()}


def eligible_documents(destination):
    documents = rows("""
        SELECT d.*, r.label FROM trust_chat_document c
        JOIN portal_document d ON d.id=c.document_id
        JOIN portal_revision r ON r.id=d.current_id AND r.document_id=d.id AND r.id=c.indexed_revision
        LEFT JOIN trust_chat_approval a ON a.document_id=d.id AND a.revision_id=r.id
        WHERE r.published IS NOT NULL AND (?='' OR a.destination=?)
    """, destination, destination)
    return {doc["id"]: doc for doc in documents if allowed(doc) and accepted(doc)}


def passages_for(question, eligible):
    words = dict.fromkeys(re.findall(r"[^\W_]+", question.casefold()))
    terms = [word for word in words if (len(word) > 2 or word in {"ai", "eu", "ip", "hr"})
             and word not in STOP_WORDS][:24]
    if not terms or not eligible:
        return []
    query = " OR ".join(f'"{term}"' for term in terms)
    # Pass authorized IDs as one parameter so large libraries do not hit SQLite's variable limit.
    revisions = json.dumps({identifier: doc["current_id"] for identifier, doc in eligible.items()})
    return rows("""
        SELECT document_id, revision_id, page, body FROM trust_chat_passage
        WHERE trust_chat_passage MATCH ?
        AND EXISTS (
            SELECT 1 FROM json_each(?) AS approved
            WHERE CAST(approved.key AS INTEGER)=document_id AND approved.value=revision_id
        )
        ORDER BY rank LIMIT 2
    """, query, revisions)


def recheck_access(destination):
    load_user()
    if not g.user or (g.user["is_staff"] and not g.staff) or not chat_available():
        abort(403)
    return eligible_documents(destination)


def still_eligible(passages, eligible):
    return all(p["document_id"] in eligible and eligible[p["document_id"]]["current_id"] == p["revision_id"]
               for p in passages)


@chat.route("/ask/", methods=["GET", "POST"])
def ask():
    if not chat_available():
        abort(404)
    if not g.user:
        return redirect(url_for("auth.login", next=request.path))
    if g.user["is_staff"] and not g.staff:
        return redirect(url_for("auth.authenticator", next=request.path))
    if request.method == "GET":
        return render_template("chat.html")

    backend = provider()
    question = request.form.get("question", "").strip()
    if request.form.get("destination", "") != backend.destination:
        return render_template("chat.html", notice="The chat provider changed. Review it before asking again."), 409
    if not 1 <= len(question) <= 500:
        return render_template("chat.html", notice="Enter a question up to 500 characters."), 400
    if not generation_slot.acquire(blocking=False):
        return render_template("chat.html", question=question, notice="The assistant is answering another question. Try again shortly."), 429
    try:
        if not limit("chat", g.user["email"]):
            return render_template("chat.html", question=question, notice="Too many questions. Try again in a few minutes."), 429
        eligible = eligible_documents(backend.destination)
        search = question
        if eligible and request.form.get("translate") == "on" and translation_target():
            try:
                search = f"{translate_question(question)} {question}"
            except PROVIDER_ERRORS as error:
                current_app.logger.warning("Chat translation unavailable (%s)", type(error).__name__)
                flash("DeepL was unavailable. We searched using your original question.")
            # Permissions may have changed during the translation request.
            eligible = recheck_access(backend.destination)
        passages = passages_for(search, eligible)
        if not passages:
            return render_template("chat.html", question=question, answer=NO_SOURCE)
        changed = "The available documents changed. Ask your question again."
        if backend.destination and not still_eligible(passages, recheck_access(backend.destination)):
            return render_template("chat.html", question=question, notice=changed), 409
        answer = notice = None
        try:
            answer = generate_answer(backend, question, passages)
        except requests.Timeout:
            notice = "The answer took too long. You can open the matching pages below."
        except PROVIDER_ERRORS as error:
            current_app.logger.warning("Chat generation unavailable (%s)", type(error).__name__)
            notice = "The assistant couldn't generate an answer. You can open the matching pages below."

        # Recheck access before returning either model output or fallback links.
        eligible = recheck_access(backend.destination)
        if not still_eligible(passages, eligible):
            return render_template("chat.html", question=question, notice=changed), 409
        sources = [(number, eligible[p["document_id"]], p["revision_id"], p["page"])
                   for number, p in enumerate(passages, 1)]
        if notice:
            return render_template("chat.html", question=question, notice=notice, sources=sources)
        cited = set(re.findall(r"\[([0-9]+)\]", answer))
        if not cited or not cited.issubset({str(source[0]) for source in sources}):
            return render_template("chat.html", question=question, answer=NO_SOURCE)
        sources = [source for source in sources if str(source[0]) in cited]
        return render_template("chat.html", question=question, answer=answer, sources=sources)
    finally:
        generation_slot.release()
