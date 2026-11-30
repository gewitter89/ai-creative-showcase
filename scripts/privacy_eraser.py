#!/usr/bin/env python3
"""Zero-dependency Privacy Eraser & Data Broker Opt-Out Engine (MIT).

Adapted from gary23w/f-ck_data_brokers (MIT License) for local CPU execution
with zero paid APIs, strict data minimization, and explicit user confirmation
before sending any request.
"""
from __future__ import annotations

import argparse
import csv
import email.policy
from email.message import EmailMessage
import io
import json
import os
from pathlib import Path
import re
import secrets
import time
from typing import Any, Callable
import urllib.error
import urllib.parse
import urllib.request

VERSION = "1.0.0"
DAY_SECONDS = 86400
NOTICE_DAYS = 7
SILENCE_DAYS = 14
MAILTO_LIMIT = 1900

CA_REGISTRY_URL = "https://cppa.ca.gov/data_broker_registry/registry.csv"

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_REGISTRY_PATH = REPO_ROOT / "data" / "brokers_registry.json"
DEFAULT_STATE_DIR = REPO_ROOT / "data" / "state"
DEFAULT_EXPORTS_DIR = REPO_ROOT / "exports"

SAFE_EXPORT_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{1,140}\.(eml|json)$")
REF_RE = re.compile(r"req-[0-9a-f]{8}")
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")

PLACES: dict[str, tuple[str, str]] = {
    "california": ("California", "ccpa"),
    "us_other": ("Another US state", "us_other"),
    "quebec": ("Quebec", "quebec"),
    "canada_other": ("Canada, outside Quebec", "pipeda"),
    "eu": ("European Union, Norway, Iceland or Liechtenstein", "gdpr"),
    "uk": ("United Kingdom", "uk_gdpr"),
    "brazil": ("Brazil", "lgpd"),
    "australia": ("Australia", "au_privacy"),
    "switzerland": ("Switzerland", "fadp"),
    "mexico": ("Mexico", "lfpdppp"),
    "south_africa": ("South Africa", "popia"),
    "japan": ("Japan", "appi"),
    "other": ("Anywhere else", "policy"),
}

DEADLINE_DAYS: dict[str, int] = {
    "ccpa": 45,
    "us_other": 45,
    "pipeda": 30,
    "quebec": 30,
    "gdpr": 30,
    "uk_gdpr": 30,
    "lgpd": 30,
    "au_privacy": 30,
    "fadp": 30,
    "lfpdppp": 30,
    "popia": 30,
    "appi": 30,
    "policy": 30,
}

LAW_NAME: dict[str, str] = {
    "ccpa": "California Consumer Privacy Act deletion and opt-out request",
    "us_other": "State privacy law deletion and opt-out request",
    "pipeda": "PIPEDA withdrawal of consent and deletion request",
    "quebec": "Quebec Law 25 cessation of dissemination request",
    "gdpr": "GDPR Article 17 erasure and Article 21 objection",
    "uk_gdpr": "UK GDPR Article 17 erasure and Article 21 objection",
    "lgpd": "LGPD Article 18 elimination and objection request",
    "au_privacy": "Privacy Act 1988 direct marketing opt-out and destruction request",
    "fadp": "Swiss FADP objection, deletion and access request",
    "lfpdppp": "LFPDPPP Article 24 cancellation request and withdrawal of consent",
    "popia": "POPIA section 11 objection and section 24 deletion request",
    "appi": "APPI request to stop third-party provision and delete (Articles 27 and 35)",
    "policy": "Deletion request under your privacy policy",
}

LAW_TEXT: dict[str, str] = {
    "ccpa": (
        "Under the California Consumer Privacy Act, Cal. Civ. Code section 1798.105, I request that you "
        "delete all personal information you hold about me and direct your service providers and contractors "
        "to do the same. Under section 1798.120 I also direct you not to sell or share my personal information. "
        "Please confirm within the time the law allows, and state the categories of information deleted or the "
        "specific reason any part of this request is declined."
    ),
    "us_other": (
        "Under the privacy law of my state of residence and your own privacy policy, I request that you delete "
        "the personal information you hold about me and opt me out of the sale of personal information, targeted "
        "advertising and profiling. Please confirm the action taken or state the specific reason any part of "
        "this request is declined."
    ),
    "pipeda": (
        "Under the Personal Information Protection and Electronic Documents Act (PIPEDA), I withdraw any consent "
        "to your collection, use and disclosure of my personal information (Schedule 1, Principle 4.3.8) and ask "
        "that it be destroyed, erased or made anonymous (Principle 4.5.3). Under Principle 4.9 I also ask you "
        "to confirm what personal information you hold about me and its source. Section 8 of PIPEDA requires a "
        "written response not later than thirty days after this request is received; a request that is not "
        "answered in that time is treated as refused."
    ),
    "quebec": (
        "Under section 28.1 of Quebec's Act respecting the protection of personal information in the private "
        "sector, I request that you cease disseminating my personal information and de-index any hyperlink "
        "attached to my name that gives access to it. Under sections 28 and 30, I also request correction or "
        "deletion of the information and a written response within 30 days."
    ),
    "gdpr": (
        "Under Article 17(1) of the General Data Protection Regulation, I request erasure of the personal data "
        "you hold about me, and under Article 21(1) and 21(2) I object to further processing, including for "
        "direct marketing. Article 12(3) requires a response without undue delay and in any event within one "
        "month; Article 17(2) requires you to inform other controllers to which you disclosed the data."
    ),
    "uk_gdpr": (
        "Under Article 17(1) of the UK General Data Protection Regulation and the Data Protection Act 2018, "
        "I request erasure of the personal data you hold about me, and under Article 21 I object to further "
        "processing, including for direct marketing. A response is required within one month of receipt."
    ),
    "lgpd": (
        "Under Article 18 of Brazil's General Data Protection Law (LGPD, Law No. 13,709/2018), I request the "
        "anonymization, blocking or elimination of my personal data that is unnecessary, excessive or processed "
        "in non-compliance with the Law (item IV), and the elimination of any personal data processed with my "
        "consent (item VI). I revoke any such consent (item IX). I also request information on the public and "
        "private entities with which you have shared my data (item VII). Under paragraph 2 of Article 18, I "
        "object to any processing carried out without my consent that does not comply with the Law. Under "
        "paragraph 4, if you cannot act on this at once, please reply stating that you are not the processing "
        "agent and naming that agent where possible, or giving the reasons of fact or law that prevent you."
    ),
    "au_privacy": (
        "Under Australian Privacy Principle 7.6 in Schedule 1 of the Privacy Act 1988 (Cth), I request that "
        "you send me no direct marketing communications, that you not use or disclose my personal information "
        "to facilitate direct marketing by other organisations, and that you tell me the source of my personal "
        "information. APP 7.7 requires you to do this free of charge and within a reasonable period, which the "
        "Office of the Australian Information Commissioner generally treats as 30 days. I withdraw any consent "
        "I may have given to the collection, use or disclosure of my personal information, including its "
        "disclosure for a benefit, service or advantage (section 6D(4)). If, once this request takes effect, "
        "you no longer need my personal information for any purpose permitted by the Australian Privacy "
        "Principles, APP 11.2 requires you to take reasonable steps to destroy it or ensure it is "
        "de-identified; I ask you to do so and to confirm in writing. If you carry on business in Australia, "
        "the Act applies to you wherever you hold my information (section 5B)."
    ),
    "fadp": (
        "Under the Swiss Federal Act on Data Protection (FADP), I expressly object to any further processing of "
        "my personal data, including its disclosure to third parties and its use for marketing. Processing "
        "personal data against the express wishes of the person concerned breaches their personality rights "
        "(Article 30 paragraph 2 letter b), and Article 32 paragraph 2 allows such processing and disclosure to "
        "be prohibited and the data to be deleted. I ask you to delete my personal data, stop disclosing it, and "
        "tell those to whom you disclosed it (Article 32 paragraph 4). Under Article 25 I also ask what "
        "personal data you hold about me and where it came from; Article 25 paragraph 6 makes this free of "
        "charge, and paragraph 7 says it is in general provided within 30 days. The Act applies to "
        "circumstances that have an effect in Switzerland, even if they were initiated abroad (Article 3)."
    ),
    "lfpdppp": (
        "Under Article 24 of Mexico's Federal Law on the Protection of Personal Data Held by Private Parties "
        "(LFPDPPP), I request the cancellation of my personal data from your files, records and systems, and "
        "that you inform any third party to which you transmitted it, so that it cancels it too. I revoke any "
        "consent I gave to the processing of my personal data (Article 7). Article 31 requires you to communicate "
        "your decision within twenty business days of receiving this request and, if it is granted, to carry it "
        "out within the following fifteen business days; Article 34 makes this free of charge. If you need proof "
        "of my identity under Article 28, reply and say exactly what you need."
    ),
    "popia": (
        "Under section 11(3)(b) of South Africa's Protection of Personal Information Act, 2013 (POPIA), I object "
        "to the processing of my personal information for purposes of direct marketing; once I object, section "
        "11(4) says you may no longer process it. I withdraw any consent I gave to its processing (section "
        "11(2)(b)). Under section 24(1) I request that you delete personal information about me that is "
        "irrelevant, excessive, out of date or obtained unlawfully, and destroy or delete any record of it that "
        "you are no longer authorised to retain; section 24(2) requires you to act as soon as reasonably "
        "practicable. If you require the prescribed form for this request, send it to me."
    ),
    "appi": (
        "Under Japan's Act on the Protection of Personal Information (Act No. 57 of 2003), I request that you "
        "stop providing personal data that identifies me to any third party; if you provide it under Article "
        "27, paragraph (2), you have undertaken to stop at my request. Under Article 35, paragraph (5), I also "
        "request that you cease to use and delete the personal data you hold about me, because its handling is "
        "likely to harm my rights and interests. Article 35, paragraph (7) requires you to tell me without delay "
        "what you have done or decided. If you have set a method for receiving requests under Article 37, tell "
        "me what it is."
    ),
    "policy": (
        "Under your privacy policy and any privacy law that applies where I live, I request that you delete the "
        "personal information you hold about me, stop publishing it, and confirm the action taken or the reason "
        "it is declined."
    ),
}

REGULATOR: dict[str, tuple[str, str]] = {
    "ccpa": (
        "the California Privacy Protection Agency",
        "File at https://cppa.ca.gov/webapplications/complaint (anyone may complain; you do not need to live in California). "
        "The Attorney General also takes complaints: https://oag.ca.gov/contact/consumer-complaint-against-business-or-company",
    ),
    "pipeda": (
        "the Office of the Privacy Commissioner of Canada",
        "File at https://www.priv.gc.ca/en/report-a-concern/file-a-formal-privacy-complaint/file-a-complaint-about-a-business/ . "
        "Complain within six months of the refusal.",
    ),
    "quebec": (
        "the Commission d'acces a l'information du Quebec",
        "Fill in the form at https://www.cai.gouv.qc.ca/uploads/pdfs/CAI_FO_Plainte_Citoyen.pdf and email it to cai.communications@cai.gouv.qc.ca .",
    ),
    "uk_gdpr": (
        "the Information Commissioner's Office",
        "File at https://ico.org.uk/make-a-complaint/data-protection-complaints/ within three months of the response.",
    ),
    "gdpr": (
        "your national data protection authority",
        "GDPR Article 77 gives you the right to complain to your national DPA: https://www.edpb.europa.eu/about-edpb/about-edpb/members_en",
    ),
    "lgpd": (
        "the Autoridade Nacional de Proteção de Dados (ANPD)",
        "File at https://www.gov.br/anpd/pt-br/canais_atendimento/cidadao-titular-de-dados/denuncia-peticao-de-titular-referente-lgpd .",
    ),
    "au_privacy": (
        "the Office of the Australian Information Commissioner (OAIC)",
        "Lodge a written complaint after 30 days at https://www.oaic.gov.au/privacy/privacy-complaints/lodge-a-privacy-complaint-with-us .",
    ),
    "fadp": (
        "the Federal Data Protection and Information Commissioner (FDPIC)",
        "Report at https://www.edoeb.admin.ch/en/report-form-data-subjects (do not send a copy of your ID).",
    ),
    "lfpdppp": (
        "the Secretaría Anticorrupción y Buen Gobierno",
        "File a solicitud de protección de datos under Articles 40-41 LFPDPPP: https://www.gob.mx/buengobierno .",
    ),
    "popia": (
        "the Information Regulator",
        "Lodge a written complaint via https://eservices.inforegulator.org.za/complaints/default.aspx .",
    ),
    "appi": (
        "the Personal Information Protection Commission (PPC)",
        "Consultation line: https://www.ppc.go.jp/personalinfo/pipldial/ .",
    ),
    "us_other": (
        "your state attorney general",
        "Search for your state attorney general's consumer privacy complaint form.",
    ),
    "policy": (
        "",
        "No privacy law backs this request, so there is no regulator to complain to.",
    ),
}

DROP_TIP = (
    "You live in California, so also use the state's free DROP portal at https://privacy.ca.gov/drop/ — "
    "one request reaches every broker registered in California."
)

REGIONAL_TIPS: list[tuple[tuple[str, ...], str]] = [
    (("california",), DROP_TIP),
    (
        ("california",),
        "Enable Global Privacy Control (GPC) in Brave, DuckDuckGo, or Firefox: https://oag.ca.gov/privacy/ccpa/gpc",
    ),
    (
        ("california", "us_other"),
        "National Do Not Call Registry (free): https://consumer.ftc.gov/articles/national-do-not-call-registry-faqs",
    ),
    (
        ("california", "us_other"),
        "Freeze credit for free at Equifax, Experian, and TransUnion: https://consumer.ftc.gov/articles/credit-freezes-and-fraud-alerts",
    ),
    (
        ("quebec", "canada_other"),
        "Canada National Do Not Call List: https://lnnte-dncl.gc.ca/en",
    ),
    (
        ("uk",),
        "UK Telephone Preference Service (free): https://ico.org.uk/for-the-public/nuisance-calls/",
    ),
    (
        ("australia",),
        "Australian Do Not Call Register: https://www.donotcall.gov.au/consumers/faqs-for-consumers/",
    ),
    (
        ("eu",),
        "Under GDPR, any controller has 1 month to reply free of charge. Escalate via https://www.edpb.europa.eu/about-edpb/about-edpb/members_en",
    ),
]

BROKER_ASK = (
    "I am not pointing to one listing. Please locate only records matching me and the details below; "
    "do not affect people who share my name. Delete matching personal information, opt me out of its sale "
    "or sharing, and keep only the minimum suppression record needed to prevent re-listing. If you hold no "
    "matching record, please confirm that."
)
APP_KEEP = (
    "I am limiting this request. I hold or may hold an account with you, and I am not asking you to close it "
    "or to delete what I keep in it. Please apply the request above to the personal information you hold about "
    "me outside that account, such as information obtained from other companies, from other websites and apps, "
    "or from other people, and to any sale, sharing or use of my personal information for targeted advertising. "
    "If you hold nothing of that kind, please confirm that."
)
APP_ALL = (
    "This request covers everything: any account registered to the email address below, everything in it, "
    "and any other personal information you hold about me. I understand that this closes the account and "
    "cannot be undone. If you need me to confirm it from inside the account, tell me how."
)

ANSWERS: dict[str, str] = {
    "use_form": (
        "You have directed this request to your web form or portal. I made it in writing to this address, "
        "which you publish for privacy matters. Please act on it using the details in my original request and "
        "the information you hold. If you will not accept a request by email, reply stating the legal "
        "requirement you rely on."
    ),
    "wants_id": (
        "You have asked for an identity document. I do not agree to send one. Please verify this request from "
        "the details already provided and the information you hold. At the least, act on it as a request to "
        "stop publishing, selling and sharing the personal information that matches those details; that part "
        "discloses nothing to the requester. If you will not act without a document, reply stating the specific "
        "legal requirement you rely on."
    ),
    "wants_details": (
        "You have asked for more details. The details in my original request are the ones I am providing. "
        "Please act on them, or reply stating which single further detail is strictly necessary and why."
    ),
    "refused": (
        "You have declined this request. Please act on it at least as a request to stop publishing, selling "
        "and sharing the personal information that matches the details I provided. If you will not, reply "
        "stating the specific legal requirement you rely on."
    ),
}
CCPA_OPT_OUT = (
    "California's regulations (11 CCR section 7026) do not allow a business to require a verifiable consumer "
    "request for an opt-out of sale or sharing."
)

ID_WALL = (
    "Your web form will not accept this request without a government identity document, which I do not agree "
    "to provide. This letter is my request, made in writing to the address you publish for privacy matters."
)
WALL_WHY = "takes requests only through a form that demands an identity document"

REPLY_RULES: list[tuple[str, str]] = [
    (
        "bounced",
        r"\b(?:undeliverable|delivery (?:status notification|has failed|failed|incomplete)|could ?n[o']t be delivered|"
        r"address (?:not found|couldn'?t be found)|mailbox (?:unavailable|not found|is full)|user unknown|"
        r"no such (?:user|recipient|address)|recipient address rejected|mailer-daemon)\b",
    ),
    (
        "done",
        r"\b(?:has|have) been (?:deleted|removed|erased|suppressed|opted out|processed|completed)\b|"
        r"\b(?:we have|we've) (?:deleted|removed|erased|suppressed|completed|processed|opted you out)\b|"
        r"\bsuccessfully (?:deleted|removed|opted|processed)\b|\brequest (?:is|has been) complete",
    ),
    (
        "click_link",
        r"\b(?:click|follow|open|use) (?:on )?(?:the|this) (?:link|button)\b|"
        r"\bverification (?:link|code)\b|\b(?:verify|confirm) your e-?mail\b",
    ),
    (
        "wants_id",
        r"\b(?:government[- ]issued|photo id|driver'?s licen[cs]e|passport|identity document|"
        r"proof of identity|copy of (?:your )?id|notari[sz]ed|power of attorney)\b",
    ),
    (
        "wants_details",
        r"\b(?:additional|more|further) (?:information|details|identifiers)\b|"
        r"\b(?:insufficient|not (?:have )?(?:sufficient|enough)|(?:do|does) not have (?:sufficient|enough)) information\b|"
        r"\bplease (?:provide|reply with|send)\b[^.!?]{0,80}\b(?:date of birth|address|phone|full name)\b",
    ),
    (
        "no_record",
        r"\b(?:found no|did not (?:locate|find)|(?:were|are) unable to (?:locate|find)|could not (?:find|locate)|"
        r"no records? (?:matching|found|were found))\b[^.!?]{0,120}\b(?:records?|information|data|match)|"
        r"\b(?:have|has|hold|holds) no (?:records?|data|information)\b|"
        r"\b(?:do|does) not (?:have|hold) (?:any )?(?:records?|data|personal information)\b[^.!?]{0,60}\b(?:about|on|for|matching|associated)\b",
    ),
    (
        "moved",
        r"\b(?:instead|no longer (?:monitored|used|in use|active)|not monitored|new (?:e-?mail )?address|"
        r"(?:send|direct|forward|submit|resubmit) (?:your|this|the|all|any|such)\b[^.!?]{0,60}\bto)\b[^!?]{0,160}?[\w.+-]+@[\w-]+\.\w",
    ),
    (
        "use_form",
        r"\b(?:web ?form|online form|our form|privacy (?:portal|center|request page)|opt[- ]?out (?:form|page|portal)|"
        r"submit (?:your|the|a) request (?:through|via|using|at|on)|complete (?:the|our) (?:form|portal)|"
        r"does not (?:accept|process)[^.!?]{0,60}(?:by|via) e-?mail|not monitored)\b|"
        r"\bto (?:opt[- ]?out|submit (?:a|your) request|exercise your (?:privacy )?rights)\b[^.!?]{0,80}\b(?:visit|go to|use)\b|"
        r"\bplease visit\b[^.!?]{0,80}\b(?:opt[- ]?out|privacy|request)",
    ),
    (
        "refused",
        r"\b(?:unable to (?:process|verify|honou?r|complete|fulfil)|cannot (?:process|verify|honou?r|complete|fulfil)|"
        r"can'?t (?:process|verify)|(?:is|has been|are) (?:denied|declined|rejected)|we (?:deny|decline)|"
        r"not (?:subject to|covered by|applicable)|does not apply|exempt)\b|"
        r"\b(?:have|has) not (?:been )?(?:deleted|removed|erased|processed)\b|"
        r"\bcannot be (?:deleted|removed|erased|processed|completed|honou?red)\b",
    ),
    (
        "received",
        r"\b(?:received|receipt of|acknowledge|thank you for (?:contacting|your)|ticket|case (?:number|id)|"
        r"will (?:respond|review|process|get back)|will be (?:deleted|removed|erased|processed|completed))\b|"
        r"\b(?:not (?:been )?(?:completed|processed|finished) yet|(?:stays?|remains?) open|on file|in progress|"
        r"being processed|will (?:email|contact|notify|update) you|will be in touch)\b",
    ),
]

MEANING: dict[str, str] = {
    "done": "They say it is done. A broker saying so is a claim, not proof, but it is the target outcome.",
    "no_record": "They say they hold nothing on you. One down.",
    "click_link": "They ask you to click a confirmation link. Never auto-click; verify the domain yourself first.",
    "wants_id": "They demand an ID document. A data broker does not get more personal documents from you.",
    "use_form": "They direct you to a web form (often behind CAPTCHA) instead of acting on your written email.",
    "wants_details": "They ask for more identifiers before deleting what they already hold.",
    "refused": "They refused. Send one rebuttal; on second refusal send the 7-day final notice.",
    "received": "Automatic receipt acknowledgement. The statutory deadline clock keeps running.",
    "bounced": "The email bounced (dead mailbox). Check their privacy page/form instead.",
    "moved": "They redirected to another address. Only an address on the broker's own domain is trusted.",
    "unclear": "Unclassified reply. Review manually and optionally teach a 2-12 word rule.",
}

MEANING_RU: dict[str, str] = {
    "done": "Брокер сообщил об удалении/исключении. Это их заявление, не доказательство, но цель достигнута.",
    "no_record": "Брокер ответил, что записей о вас не найдено. Вопрос закрыт.",
    "click_link": "Просят перейти по ссылке подтверждения. Никогда не нажимайте автоматически — проверьте домен вручную.",
    "wants_id": "Требуют скан паспорта/ID. Отказ: продавец данных не должен получать ещё больше документов.",
    "use_form": "Отправляют в веб-форму (часто с CAPTCHA). Можно заполнить форму вручную или оспорить отказ.",
    "wants_details": "Просят дополнительные данные (адрес/телефон/ДР). Подготовлен отказ с требованием удалить по текущим данным.",
    "refused": "Отказ в удалении. Первый раз — юридическое возражение, второй раз — ультиматум за 7 дней до жалобы регулятору.",
    "received": "Автоответ «заявка принята». Таймер законного срока продолжает тикать.",
    "bounced": "Письмо не доставлено (адрес мёртв). Нужен адрес формы или новый контакт с сайта.",
    "moved": "Просят писать на другой email. Принимается только адрес на том же домене брокера.",
    "unclear": "Смысл ответа не распознан автоматически. Прочтите вручную и при желании обучите правило (2–12 слов).",
}

STATE_LABELS_RU: dict[str, str] = {
    "id_wall": "форма требует паспорт/ID",
    "form": "ожидает заполнения веб-формы",
    "draft": "черновик готов, не отправлен",
    "sent": "отправлено, ждём ответ",
    "acknowledged": "подтвердили получение",
    "answered": "отправлено возражение на отговорку",
    "refused": "повторный отказ",
    "bounced": "адрес не доставляется",
    "done": "брокер сообщил об удалении",
    "no_record": "данных не найдено",
}

NOT_NEEDED_RE = re.compile(r"\b(?:(?:do|does|did) not|don'?t|doesn'?t|no) need to\b[^.!?;]*")
NOT_YET_RE = re.compile(r"\b(?:once|when|after|until|as soon as|if)\b[^,.!?;]*")
IF_WE_NEED_RE = re.compile(r"\bif (?:we|they|our team) (?:need|require)s?\b[^,.!?;]*")
SET_ASIDE: dict[str, re.Pattern[str]] = {
    "done": NOT_YET_RE,
    "wants_details": IF_WE_NEED_RE,
}


class PrivacyEraserError(Exception):
    """Domain validation or workflow error with human-readable message."""


def format_day(stamp: int) -> str:
    return time.strftime("%Y-%m-%d", time.gmtime(stamp))


def clean_email(value: Any) -> str:
    found = EMAIL_RE.search(str(value or ""))
    return found.group(0).lower() if found else ""


def safe_web_url(value: Any) -> str:
    """Allow only http/https URLs (normalizing bare www. domains) and reject dangerous schemes."""
    raw = str(value or "").strip()
    if not raw:
        return ""
    if raw.startswith("www."):
        raw = "https://" + raw
    parsed = urllib.parse.urlparse(raw)
    if parsed.scheme.lower() in ("http", "https") and parsed.netloc:
        return raw[:300]
    return ""


def name_key(name: str) -> str:
    """Normalize company name for deduplication across state registries."""
    text = re.sub(r"\bd/?b/?a\b.*$", "", str(name).lower())
    text = re.sub(r"[^a-z0-9 ]", " ", text)
    text = re.sub(
        r"\b(?:inc|incorporated|llc|corp|corporation|co|company|ltd|limited|lp|llp|plc|gmbh|bv|the)\b",
        " ",
        text,
    )
    return " ".join(text.split())


def safe_export_path(exports_dir: Path, filename: str) -> Path:
    """Resolve an export file strictly inside exports_dir."""
    if not SAFE_EXPORT_RE.fullmatch(filename):
        raise PrivacyEraserError(f"Unsafe export filename: {filename}")
    root = exports_dir.resolve()
    target = (root / filename).resolve()
    if not target.is_relative_to(root):
        raise PrivacyEraserError("Path traversal blocked.")
    return target


def default_state() -> dict[str, Any]:
    return {
        "profile": None,
        "brokers": {},
        "requests": {},
        "mail": [],
        "learned": [],
        "sources": {},
    }


def load_state(state_dir: Path = DEFAULT_STATE_DIR) -> dict[str, Any]:
    state_dir.mkdir(parents=True, exist_ok=True)
    state_file = state_dir / "state.json"
    if not state_file.exists():
        return default_state()
    data = json.loads(state_file.read_text(encoding="utf-8"))
    base = default_state()
    base.update(data)
    return base


def save_state(state: dict[str, Any], state_dir: Path = DEFAULT_STATE_DIR) -> Path:
    """Atomically persist state with strict owner-only permissions (0o600)."""
    state_dir.mkdir(parents=True, exist_ok=True)
    state_file = state_dir / "state.json"
    tmp_file = state_file.with_suffix(".tmp")
    tmp_file.write_text(json.dumps(state, indent=1, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp_file, state_file)
    try:
        os.chmod(state_file, 0o600)
    except OSError:
        pass
    return state_file


def set_profile(
    state: dict[str, Any],
    *,
    name: str,
    email: str,
    place: str,
    city: str = "",
    region: str = "",
    country: str = "",
    email2: str = "",
) -> dict[str, str]:
    """Validate and save minimal identity profile (no street address, DOB, or ID)."""
    clean_name = " ".join(str(name).split())
    primary_email = str(email).strip()
    secondary_email = str(email2 or "").strip()

    if len(clean_name.split()) < 2:
        raise PrivacyEraserError("Use your full legal name (first and last).")
    email_pattern = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    if not email_pattern.fullmatch(primary_email):
        raise PrivacyEraserError("Primary email does not look valid.")
    if secondary_email:
        if not email_pattern.fullmatch(secondary_email):
            raise PrivacyEraserError("Secondary email does not look valid.")
        if secondary_email.lower() == primary_email.lower():
            raise PrivacyEraserError("Secondary email must differ from primary email.")
    if place not in PLACES:
        raise PrivacyEraserError(f"Unsupported jurisdiction '{place}'. Choose one of: {', '.join(PLACES)}")

    profile: dict[str, str] = {
        "name": clean_name,
        "email": primary_email,
        "city": str(city).strip(),
        "region": str(region).strip(),
        "country": str(country).strip(),
        "place": place,
    }
    if secondary_email:
        profile["email2"] = secondary_email
    state["profile"] = profile
    return profile


def need_profile(state: dict[str, Any]) -> dict[str, str]:
    profile = state.get("profile")
    if not profile:
        raise PrivacyEraserError("Profile is not configured yet.")
    return profile


def law_of(state: dict[str, Any]) -> str:
    return PLACES[need_profile(state)["place"]][1]


def get_jurisdictions() -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for place_key, (label, law_code) in PLACES.items():
        reg_name, reg_how = REGULATOR[law_code]
        items.append({
            "place": place_key,
            "label": label,
            "law_code": law_code,
            "law_name": LAW_NAME[law_code],
            "deadline_days": DEADLINE_DAYS[law_code],
            "regulator": reg_name or None,
            "regulator_how": reg_how,
        })
    return items


def get_regional_tips(place: str) -> list[str]:
    return [text for places, text in REGIONAL_TIPS if place in places]


def load_bundled_registry(
    state: dict[str, Any],
    registry_path: Path = DEFAULT_REGISTRY_PATH,
) -> dict[str, Any]:
    """Load and deduplicate the bundled public-record broker & platform registry."""
    if not registry_path.exists():
        raise PrivacyEraserError(f"Registry file not found: {registry_path}")
    raw = json.loads(registry_path.read_text(encoding="utf-8"))
    raw_brokers: dict[str, Any] = raw.get("brokers") or {}
    loaded = 0
    new_count = 0
    for key, entry in raw_brokers.items():
        if entry.get("same_as"):
            continue
        broker_obj = {
            "name": str(entry.get("name") or "").strip()[:200],
            "email": clean_email(entry.get("email")),
            "website": safe_web_url(entry.get("website")),
            "rights_url": safe_web_url(entry.get("rights_url")),
            "source": str(entry.get("source") or ""),
            "kind": "platform" if key.startswith("app-") else "broker",
        }
        if entry.get("only"):
            broker_obj["only"] = list(entry["only"])
        if entry.get("delete_url"):
            broker_obj["delete_url"] = safe_web_url(entry["delete_url"])
        if entry.get("export_url"):
            broker_obj["export_url"] = safe_web_url(entry["export_url"])
        existing = state["brokers"].get(key)
        if existing is None:
            new_count += 1
        elif existing.get("skipped"):
            broker_obj["skipped"] = True
        state["brokers"][key] = broker_obj
        loaded += 1
    state["sources"] = raw.get("sources") or {}
    return {
        "loaded": loaded,
        "new": new_count,
        "with_email": sum(1 for b in state["brokers"].values() if b.get("email")),
        "platforms": sum(1 for k in state["brokers"] if k.startswith("app-")),
        "credit": raw.get("credit", ""),
    }


def parse_ca_registry_csv(text: str) -> dict[str, dict[str, Any]]:
    """Parse California CPPA data broker registry CSV cleanly without inventing fields."""
    rows = list(csv.reader(io.StringIO(text.lstrip("\ufeff"))))
    if not rows:
        raise PrivacyEraserError("The registry CSV is empty.")
    header = [" ".join(h.lower().split()) for h in rows[0]]

    def find_col(predicate: Callable[[str], bool]) -> int:
        for idx, col in enumerate(header):
            if predicate(col):
                return idx
        raise PrivacyEraserError("Registry CSV schema changed; required column missing.")

    c_id = find_col(lambda h: h.startswith("broker id"))
    c_name = find_col(lambda h: h.startswith("data broker name"))
    c_email = find_col(lambda h: "primary contact email" in h)
    c_site = find_col(lambda h: h.startswith("data broker primary website") and "exercise" not in h)
    c_rights = find_col(lambda h: "how consumers can exercise" in h)

    parsed: dict[str, dict[str, Any]] = {}
    for row in rows[1:]:
        def cell(idx: int) -> str:
            return row[idx].strip() if idx < len(row) else ""

        num, name, mail, site, rights = cell(c_id), cell(c_name), cell(c_email), cell(c_site), cell(c_rights)
        if num.isdigit() and name.split():
            rights_token = rights.split()[0] if rights else ""
            parsed[f"ca-{num}"] = {
                "name": " ".join(name.split())[:200],
                "email": clean_email(mail),
                "website": safe_web_url(site),
                "rights_url": safe_web_url(rights_token) or safe_web_url(site),
                "source": "california registry",
                "kind": "broker",
            }
    return parsed


def default_fetcher(url: str, known: dict[str, str] | None = None) -> tuple[str | None, dict[str, str]]:
    headers = {
        "Accept": "text/csv,*/*",
        "User-Agent": f"PrivacyEraserMVP/{VERSION} (public registry updater)",
    }
    if known:
        if known.get("etag"):
            headers["If-None-Match"] = known["etag"]
        if known.get("last_modified"):
            headers["If-Modified-Since"] = known["last_modified"]
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as resp:  # nosec B310
            text = resp.read(16 * 1024 * 1024).decode("utf-8", "replace")
            return text, {
                "etag": resp.headers.get("ETag") or "",
                "last_modified": resp.headers.get("Last-Modified") or "",
            }
    except urllib.error.HTTPError as exc:
        if exc.code == 304:
            return None, known or {}
        raise


def sync_ca_registry(
    state: dict[str, Any],
    *,
    fetcher: Callable[[str, dict[str, str] | None], tuple[str | None, dict[str, str]]] = default_fetcher,
    min_brokers: int = 20,
) -> dict[str, Any]:
    """Fetch and merge California live registry with injectable fetcher for offline tests."""
    known = (state.get("sources") or {}).get("ca") or {}
    text, meta = fetcher(CA_REGISTRY_URL, known or None)
    if text is None:
        return {"updated": False, "reason": "not_modified", "new": 0}
    found = parse_ca_registry_csv(text)
    if len(found) < min_brokers:
        raise PrivacyEraserError(f"Registry returned too few entries ({len(found)}); aborted.")
    added = 0
    for key, broker in found.items():
        if key not in state["brokers"]:
            added += 1
        skipped = bool(state["brokers"].get(key, {}).get("skipped"))
        state["brokers"][key] = {**broker, **({"skipped": True} if skipped else {})}
    state.setdefault("sources", {})["ca"] = {
        "name": "California Privacy Protection Agency data broker registry",
        "url": CA_REGISTRY_URL,
        "brokers": len(found),
        **meta,
    }
    return {"updated": True, "in_registry": len(found), "new": added}


def add_custom_broker(
    state: dict[str, Any],
    *,
    name: str,
    email: str = "",
    website: str = "",
    rights_url: str = "",
) -> dict[str, Any]:
    clean_name = " ".join(str(name).split())
    mail = clean_email(email)
    site = safe_web_url(website)
    r_url = safe_web_url(rights_url)
    if not clean_name or (not mail and not r_url and not site):
        raise PrivacyEraserError("Provide a broker name and either a valid privacy email or form URL.")
    key = f"me-{secrets.token_hex(4)}"
    broker = {
        "name": clean_name[:200],
        "email": mail,
        "website": site,
        "rights_url": r_url or site,
        "source": "added by user",
        "kind": "broker",
    }
    state["brokers"][key] = broker
    return {"key": key, **broker}


def search_brokers(
    state: dict[str, Any],
    *,
    query: str = "",
    kind: str = "all",
    channel: str = "all",
    limit: int = 50,
) -> list[dict[str, Any]]:
    needle = query.strip().lower()
    out: list[dict[str, Any]] = []
    for key, broker in state["brokers"].items():
        is_platform = key.startswith("app-") or broker.get("kind") == "platform"
        b_kind = "platform" if is_platform else "broker"
        if kind in ("broker", "platform") and b_kind != kind:
            continue
        has_email = bool(broker.get("email"))
        has_form = bool(form_url(broker))
        if channel == "email" and not has_email:
            continue
        if channel == "form" and (has_email or not has_form):
            continue
        if needle and needle not in broker["name"].lower() and needle not in broker.get("email", "").lower():
            continue
        out.append({
            "key": key,
            "name": broker["name"],
            "email": broker.get("email", ""),
            "website": broker.get("website", ""),
            "rights_url": broker.get("rights_url", ""),
            "form_url": form_url(broker),
            "source": broker.get("source", ""),
            "kind": b_kind,
            "skipped": bool(broker.get("skipped")),
            "only": broker.get("only", []),
        })
        if len(out) >= limit:
            break
    return out


def skip_brokers(state: dict[str, Any], match: str, *, undo: bool = False) -> dict[str, Any]:
    needle = str(match or "").strip().lower()
    if not needle:
        raise PrivacyEraserError("Provide text to match broker names.")
    changed = 0
    for broker in state["brokers"].values():
        if needle in broker["name"].lower():
            if undo:
                if broker.pop("skipped", None):
                    changed += 1
            elif not broker.get("skipped"):
                broker["skipped"] = True
                changed += 1
    return {"matched": changed, "action": "unskipped" if undo else "skipped"}


def form_url(broker: dict[str, Any]) -> str:
    return safe_web_url(broker.get("rights_url")) or safe_web_url(broker.get("website"))


def _where_line(profile: dict[str, str]) -> str:
    return ", ".join(part for part in (profile.get("city", ""), profile.get("region", ""), profile.get("country", "")) if part)


def _profile_details(profile: dict[str, str]) -> list[str]:
    lines = [
        f"  Full legal name: {profile['name']}",
        f"  Email address: {profile['email']}",
    ]
    if profile.get("email2"):
        lines.append(f"  Other email address: {profile['email2']}")
    where = _where_line(profile)
    if where:
        lines.append(f"  City and region (no street address): {where}")
    return lines


def build_first_letter(
    profile: dict[str, str],
    broker: dict[str, Any],
    law: str,
    ref: str,
    *,
    platform_mode: str | None = None,
) -> tuple[str, str]:
    """Compose statutory deletion and opt-out request using minimal identity attributes."""
    subject = f"{LAW_NAME[law]} from {profile['name']} [{ref}]"
    if platform_mode == "delete_all":
        ask_block = APP_ALL
    elif platform_mode == "keep_account":
        ask_block = APP_KEEP
    else:
        ask_block = BROKER_ASK
    body = "\n\n".join([
        f"To the privacy contact at {broker['name']},",
        f"I am {profile['name']}. This is my own request about my own personal information.",
        LAW_TEXT[law],
        ask_block,
        "Details, provided only so that you can locate my records:\n" + "\n".join(_profile_details(profile)),
        (
            "Please reply to this address with confirmation of the action taken and the date it was completed, "
            "or the specific reason any part of this request is declined. Please do not use these details for "
            "any purpose other than processing this request."
        ),
        f"Reference {ref}.",
        profile["name"],
    ])
    return subject, body


def build_reminder_letter(
    profile: dict[str, str],
    broker: dict[str, Any],
    request: dict[str, Any],
    *,
    now_ts: int | None = None,
) -> tuple[str, str]:
    ts = int(time.time()) if now_ts is None else now_ts
    days_ago = max(1, (ts - int(request["sent_at"])) // DAY_SECONDS)
    body = "\n\n".join([
        f"To the privacy contact at {broker['name']},",
        f"I sent you a privacy request on {format_day(request['sent_at'])} (reference {request['ref']}). "
        f"That was {days_ago} days ago and I have no answer.",
        (
            "Please act on it now and confirm the action taken and the date, or state the specific reason "
            "any part is declined. If you hold no record matching the details in that request, a reply saying "
            "so settles it."
        ),
        profile["name"],
    ])
    return f"Re: {request['subject']}", body


def build_answer_letter(
    profile: dict[str, str],
    broker: dict[str, Any],
    law: str,
    request: dict[str, Any],
    kind: str,
) -> tuple[str, str]:
    parts = [
        f"To the privacy contact at {broker['name']},",
        "",
        f"This concerns my privacy request {request['ref']} of {format_day(request['sent_at'])}.",
        "",
        ANSWERS[kind],
    ]
    if law == "ccpa" and kind in ("wants_id", "refused"):
        parts += ["", CCPA_OPT_OUT]
    parts += ["", profile["name"]]
    return f"Re: {request['subject']}", "\n".join(parts)


def build_final_notice(
    profile: dict[str, str],
    broker: dict[str, Any],
    law: str,
    request: dict[str, Any],
    *,
    now_ts: int | None = None,
) -> tuple[str, str]:
    regulator = REGULATOR[law][0]
    if not regulator:
        raise PrivacyEraserError("No privacy regulator backs this jurisdiction.")
    ts = int(time.time()) if now_ts is None else now_ts
    deadline = format_day(ts + NOTICE_DAYS * DAY_SECONDS)
    body = "\n\n".join([
        f"To the privacy contact at {broker['name']},",
        f"This concerns my privacy request {request['ref']} of {format_day(request['sent_at'])}. You have declined it again.",
        (
            f"I would like to settle this with you directly. Please act on the request, or reply with a way "
            f"to verify it that I can complete by email, by {deadline}."
        ),
        (
            f"If the request is still refused after that date, I will file a complaint about this refusal "
            f"with {regulator} and will include this request and your replies."
        ),
        "If you hold no record matching the details I provided, a reply saying so settles this request.",
        profile["name"],
    ])
    return f"Re: {request['subject']}", body


def build_mailto_link(to: str, subject: str, body: str) -> tuple[str, bool]:
    full = (
        f"mailto:{urllib.parse.quote(to)}"
        f"?subject={urllib.parse.quote(subject)}"
        f"&body={urllib.parse.quote(body)}"
    )
    if len(full) <= MAILTO_LIMIT:
        return full, False
    short = f"mailto:{urllib.parse.quote(to)}?subject={urllib.parse.quote(subject)}"
    return short, True


def build_gmail_link(to: str, subject: str, body: str) -> str:
    return (
        "https://mail.google.com/mail/?view=cm&fs=1"
        f"&to={urllib.parse.quote(to)}"
        f"&su={urllib.parse.quote(subject)}"
        f"&body={urllib.parse.quote(body)}"
    )


def render_eml_bytes(sender: str, to: str, subject: str, body: str) -> bytes:
    msg = EmailMessage(policy=email.policy.SMTP)
    msg["From"] = sender
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)
    return bytes(msg)


def export_eml_draft(
    exports_dir: Path,
    *,
    sender: str,
    to: str,
    subject: str,
    body: str,
    ref: str,
    label: str,
) -> str:
    exports_dir.mkdir(parents=True, exist_ok=True)
    safe_label = re.sub(r"[^a-zA-Z0-9_-]", "-", label)
    filename = f"{ref}-{safe_label}.eml"
    target = safe_export_path(exports_dir, filename)
    target.write_bytes(render_eml_bytes(sender, to, subject, body))
    return filename


def _build_form_text(profile: dict[str, str], law: str, ref: str) -> str:
    lines = [
        LAW_TEXT[law],
        "",
        BROKER_ASK,
        "",
        "Details:",
        *_profile_details(profile),
        "",
        f"Reference {ref}.",
    ]
    return "\n".join(lines)


def _active_broker_keys(state: dict[str, Any]) -> set[str]:
    return {req["broker"] for req in state["requests"].values()}


def prepare_letters(
    state: dict[str, Any],
    *,
    limit: int = 20,
    match: str = "",
    platform_mode: str = "keep_account",
    exports_dir: Path = DEFAULT_EXPORTS_DIR,
) -> list[dict[str, Any]]:
    """Create non-duplicate email deletion requests and export .eml drafts."""
    profile = need_profile(state)
    law = law_of(state)
    needle = match.strip().lower()
    already = _active_broker_keys(state)
    created: list[dict[str, Any]] = []

    for key, broker in state["brokers"].items():
        if len(created) >= limit:
            break
        if key in already or broker.get("skipped") or not broker.get("email"):
            continue
        is_platform = key.startswith("app-") or broker.get("kind") == "platform"
        if is_platform and not needle:
            continue
        if broker.get("only") and profile["place"] not in broker["only"]:
            continue
        if needle and needle not in broker["name"].lower():
            continue

        ref = f"req-{secrets.token_hex(4)}"
        p_mode = platform_mode if is_platform else None
        subject, body = build_first_letter(profile, broker, law, ref, platform_mode=p_mode)
        eml_name = export_eml_draft(
            exports_dir,
            sender=profile["email"],
            to=broker["email"],
            subject=subject,
            body=body,
            ref=ref,
            label="request",
        )
        mailto_url, truncated = build_mailto_link(broker["email"], subject, body)
        req_obj = {
            "ref": ref,
            "broker": key,
            "broker_name": broker["name"],
            "to": broker["email"],
            "law": law,
            "state": "draft",
            "subject": subject,
            "body": body,
            "draft": eml_name,
            "mailto": mailto_url,
            "mailto_truncated": truncated,
            "gmail_url": build_gmail_link(broker["email"], subject, body),
            "sent_at": 0,
            "due_at": 0,
            "answers": [],
            "history": [f"Drafted {ref} ({law})."],
        }
        state["requests"][ref] = req_obj
        already.add(key)
        created.append(req_obj)
    return created


def prepare_forms(
    state: dict[str, Any],
    *,
    limit: int = 10,
    match: str = "",
) -> list[dict[str, Any]]:
    """Prepare paste-ready form-fill kits for brokers without a privacy email."""
    profile = need_profile(state)
    law = law_of(state)
    needle = match.strip().lower()
    already = _active_broker_keys(state)
    created: list[dict[str, Any]] = []

    for key, broker in state["brokers"].items():
        if len(created) >= limit:
            break
        if key in already or broker.get("skipped") or broker.get("email"):
            continue
        f_url = form_url(broker)
        if not f_url:
            continue
        is_platform = key.startswith("app-") or broker.get("kind") == "platform"
        if is_platform and not needle:
            continue
        if broker.get("only") and profile["place"] not in broker["only"]:
            continue
        if needle and needle not in broker["name"].lower():
            continue

        ref = f"req-{secrets.token_hex(4)}"
        body = _build_form_text(profile, law, ref)
        req_obj = {
            "ref": ref,
            "broker": key,
            "broker_name": broker["name"],
            "to": "",
            "via": "form",
            "form_url": f_url,
            "law": law,
            "state": "form",
            "subject": f"{LAW_NAME[law]} [{ref}]",
            "body": body,
            "draft": "",
            "sent_at": 0,
            "due_at": 0,
            "answers": [],
            "history": [f"Prepared form kit {ref}."],
        }
        state["requests"][ref] = req_obj
        already.add(key)
        created.append(req_obj)
    return created


def mark_sent(
    state: dict[str, Any],
    refs: list[str] | str,
    *,
    now_ts: int | None = None,
) -> list[str]:
    """Mark draft/form requests as sent by the user and start the statutory deadline clock."""
    ts = int(time.time()) if now_ts is None else now_ts
    if refs == "all" or refs == ["all"]:
        target_refs = [
            r["ref"] for r in state["requests"].values() if r["state"] in ("draft", "form")
        ]
    else:
        target_refs = [str(r).strip() for r in refs if str(r).strip()]

    done: list[str] = []
    target_set = set(target_refs)
    state["mail"] = [m for m in state.get("mail", []) if m.get("ref") not in target_set]

    for ref in target_refs:
        req = state["requests"].get(ref)
        if not req or req["state"] not in ("draft", "form"):
            continue
        label = "Form submitted" if req["state"] == "form" else "Sent"
        req["state"] = "sent"
        req["sent_at"] = req["sent_at"] or ts
        req["due_at"] = ts + DEADLINE_DAYS[req["law"]] * DAY_SECONDS
        req.setdefault("history", []).append(f"{label} on {format_day(ts)}; due {format_day(req['due_at'])}.")
        done.append(ref)
    return done


def teach_rule(state: dict[str, Any], kind: str, phrase: str) -> dict[str, Any]:
    """Teach classifier a reusable non-PII phrase (2-12 plain words, no digits/@ or links)."""
    normalized = " ".join(str(phrase).lower().split())
    if kind not in MEANING or kind == "unclear":
        allowed = ", ".join(k for k in MEANING if k != "unclear")
        raise PrivacyEraserError(f"Kind must be one of: {allowed}")
    words = normalized.split()
    if not (2 <= len(words) <= 12) or re.search(r"[\d@/]", normalized):
        raise PrivacyEraserError("Phrase must be 2-12 plain words without digits, @, or links.")
    learned = [rule for rule in state.get("learned", []) if rule[1] != normalized]
    learned.append([kind, normalized])
    state["learned"] = learned
    return {"rules_taught": len(learned), "rule": [kind, normalized]}


def classify_reply(text: str, learned: list[list[str]] | tuple[tuple[str, str], ...] = ()) -> str:
    """Classify broker reply text using learned phrases and guarded regex rules."""
    flat = NOT_NEEDED_RE.sub(" ", " ".join(str(text).lower().split()))
    for kind, phrase in list(learned):
        if kind in MEANING and phrase in flat:
            return kind
    for kind, pattern in REPLY_RULES:
        candidate = SET_ASIDE[kind].sub(" ", flat) if kind in SET_ASIDE else flat
        if re.search(pattern, candidate):
            return kind
    return "unclear"


def find_ref_in_text(state: dict[str, Any], text: str) -> str:
    for ref in REF_RE.findall(str(text).lower()):
        if ref in state["requests"]:
            return ref
    return ""


def _queue_followup(
    state: dict[str, Any],
    profile: dict[str, str],
    broker: dict[str, Any],
    ref: str,
    label: str,
    subject: str,
    body: str,
    exports_dir: Path,
) -> dict[str, Any]:
    eml_name = export_eml_draft(
        exports_dir,
        sender=profile["email"],
        to=broker["email"],
        subject=subject,
        body=body,
        ref=ref,
        label=label,
    )
    mailto_url, truncated = build_mailto_link(broker["email"], subject, body)
    item = {
        "ref": ref,
        "label": label,
        "to": broker["email"],
        "subject": subject,
        "body": body,
        "draft": eml_name,
        "mailto": mailto_url,
        "mailto_truncated": truncated,
        "gmail_url": build_gmail_link(broker["email"], subject, body),
    }
    state.setdefault("mail", []).append(item)
    return item


def process_reply(
    state: dict[str, Any],
    *,
    text: str,
    ref: str = "",
    exports_dir: Path = DEFAULT_EXPORTS_DIR,
    now_ts: int | None = None,
) -> dict[str, Any]:
    """Record and interpret a broker reply, drafting any required rebuttal or final notice."""
    profile = need_profile(state)
    if not str(text or "").strip():
        raise PrivacyEraserError("Reply text cannot be empty.")
    target_ref = str(ref or "").strip().lower() or find_ref_in_text(state, text)
    if not target_ref:
        raise PrivacyEraserError("Could not find request reference (req-xxxxxxxx) in reply.")
    req = state["requests"].get(target_ref)
    if not req:
        raise PrivacyEraserError(f"Unknown request reference: {target_ref}")
    if req["state"] == "draft":
        raise PrivacyEraserError("This letter is still a draft and has not been marked sent.")

    broker = state["brokers"][req["broker"]]
    kind = classify_reply(text, state.get("learned", []))
    req.setdefault("history", []).append(f"Reply classified: {kind}.")

    result: dict[str, Any] = {
        "ref": target_ref,
        "broker": broker["name"],
        "kind": kind,
        "meaning": MEANING[kind],
        "meaning_ru": MEANING_RU[kind],
        "answer": None,
    }

    broker_domain = broker["email"].split("@")[-1].lower() if broker.get("email") else ""
    moved_email = next(
        (
            addr
            for addr in re.findall(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", str(text).lower())
            if kind == "moved"
            and addr != broker.get("email", "").lower()
            and broker_domain
            and addr.split("@")[-1] == broker_domain
        ),
        "",
    )

    if moved_email:
        broker["email"] = moved_email
        eml_name = export_eml_draft(
            exports_dir,
            sender=profile["email"],
            to=moved_email,
            subject=req["subject"],
            body=req["body"],
            ref=target_ref,
            label="request",
        )
        req["state"] = "draft"
        req["to"] = moved_email
        req["draft"] = eml_name
        req["mailto"], req["mailto_truncated"] = build_mailto_link(moved_email, req["subject"], req["body"])
        req["gmail_url"] = build_gmail_link(moved_email, req["subject"], req["body"])
        result["moved_to"] = moved_email
    elif kind in ("use_form", "bounced") and form_url(broker):
        f_url = form_url(broker)
        req["state"] = "form"
        req["via"] = "form"
        req["form_url"] = f_url
        req["body"] = _build_form_text(profile, req["law"], target_ref)
        result["form_url"] = f_url
    elif kind in ("done", "no_record", "bounced"):
        req["state"] = kind
    elif kind == "received":
        if req["state"] == "sent":
            req["state"] = "acknowledged"
    elif kind in ANSWERS:
        if kind in req["answers"] or "final_notice" in req["answers"]:
            req["state"] = "refused"
            if "final_notice" in req["answers"]:
                result["escalation"] = "Final notice already sent; ready for regulator complaint."
            elif REGULATOR[req["law"]][0]:
                ts = int(time.time()) if now_ts is None else now_ts
                subj, body = build_final_notice(profile, broker, req["law"], req, now_ts=ts)
                req["answers"].append("final_notice")
                req["notice_due"] = ts + NOTICE_DAYS * DAY_SECONDS
                queued = _queue_followup(state, profile, broker, target_ref, "final-notice", subj, body, exports_dir)
                result["answer"] = {**queued, "kind": "final_notice"}
                req["history"].append(f"Final notice drafted ({NOTICE_DAYS}-day deadline).")
            else:
                result["escalation"] = "No statutory regulator in this jurisdiction."
        else:
            subj, body = build_answer_letter(profile, broker, req["law"], req, kind)
            req["answers"].append(kind)
            req["state"] = "answered"
            queued = _queue_followup(state, profile, broker, target_ref, f"answer-{kind}", subj, body, exports_dir)
            result["answer"] = {**queued, "kind": kind}
            req["history"].append(f"Rebuttal drafted ({kind}).")

    result["request_state"] = req["state"]
    return result


def handle_form_demands_id(
    state: dict[str, Any],
    ref: str,
    *,
    exports_dir: Path = DEFAULT_EXPORTS_DIR,
    now_ts: int | None = None,
) -> dict[str, Any]:
    """Handle 'form demands ID': pivot to email refusal or record immediate regulator complaint."""
    profile = need_profile(state)
    target_ref = str(ref or "").strip().lower()
    req = state["requests"].get(target_ref)
    if not req:
        raise PrivacyEraserError(f"Unknown request reference: {ref}")
    if req["state"] != "form" and req.get("via") != "form":
        raise PrivacyEraserError("This request is not waiting on a web form.")

    broker = state["brokers"][req["broker"]]
    req.setdefault("history", []).append("Form demanded government ID.")

    if req.get("sent_at") and broker.get("email"):
        return process_reply(
            state,
            ref=target_ref,
            text="Your web form requires a government-issued photo ID.",
            exports_dir=exports_dir,
            now_ts=now_ts,
        )

    if broker.get("email"):
        subj, body = build_first_letter(profile, broker, req["law"], target_ref)
        body = body.replace(f"\n\nReference {target_ref}.", f"\n\n{ID_WALL}\n\nReference {target_ref}.")
        eml_name = export_eml_draft(
            exports_dir,
            sender=profile["email"],
            to=broker["email"],
            subject=subj,
            body=body,
            ref=target_ref,
            label="request",
        )
        req.pop("via", None)
        req.update(
            state="draft",
            to=broker["email"],
            subject=subj,
            body=body,
            draft=eml_name,
            mailto=build_mailto_link(broker["email"], subj, body)[0],
            mailto_truncated=build_mailto_link(broker["email"], subj, body)[1],
            gmail_url=build_gmail_link(broker["email"], subj, body),
        )
        return {
            "ref": target_ref,
            "broker": broker["name"],
            "kind": "wants_id",
            "request_state": "draft",
            "draft": eml_name,
            "meaning": "Switched from ID-gated form to written email request.",
            "meaning_ru": "Форма требует паспорт — заявка переведена на письменный email-запрос с отказом от ID.",
        }

    req["state"] = "id_wall"
    reg_name, reg_how = REGULATOR[req["law"]]
    return {
        "ref": target_ref,
        "broker": broker["name"],
        "kind": "wants_id",
        "request_state": "id_wall",
        "regulator": reg_name or None,
        "regulator_how": reg_how,
        "meaning": "Broker has no privacy email and its only form demands ID. Ready for regulator complaint.",
        "meaning_ru": "У брокера нет email, а единственная форма требует паспорт — готово для жалобы регулятору.",
    }


def run_chase(
    state: dict[str, Any],
    *,
    exports_dir: Path = DEFAULT_EXPORTS_DIR,
    now_ts: int | None = None,
) -> dict[str, Any]:
    """Generate overdue reminders and compile regulator complaint packages."""
    profile = need_profile(state)
    ts = int(time.time()) if now_ts is None else now_ts
    reminders: list[dict[str, Any]] = []
    complaints: list[dict[str, Any]] = []

    for req in state["requests"].values():
        broker = state["brokers"][req["broker"]]
        waiting = req["state"] in ("sent", "acknowledged", "answered")
        if waiting and req.get("due_at") and req["due_at"] < ts and not req.get("reminded") and broker.get("email"):
            subj, body = build_reminder_letter(profile, broker, req, now_ts=ts)
            req["reminded"] = ts
            req.setdefault("history", []).append("Overdue reminder drafted.")
            queued = _queue_followup(state, profile, broker, req["ref"], "reminder", subj, body, exports_dir)
            reminders.append({**queued, "broker": broker["name"]})
            continue

        reg_name, reg_how = REGULATOR[req["law"]]
        if not reg_name:
            continue
        why = ""
        if (
            "final_notice" in req.get("answers", [])
            and req.get("notice_due", 0) < ts
            and req["state"] not in ("done", "no_record")
        ):
            why = "refused twice and ignored the final notice"
        elif waiting and req.get("reminded") and req["reminded"] + SILENCE_DAYS * DAY_SECONDS < ts:
            why = "never answered, even after a reminder"
        elif req["state"] == "id_wall":
            why = WALL_WHY

        if why:
            evidence = (
                "Screenshot of the form demanding an identity document and its URL."
                if why == WALL_WHY
                else f"Original request ({format_day(req['sent_at'])}), broker replies, and reminder/final notice."
            )
            complaints.append({
                "ref": req["ref"],
                "broker": broker["name"],
                "why": why,
                "regulator": reg_name,
                "how": reg_how,
                "include": evidence,
            })

    return {"reminders": reminders, "complaints": complaints}


def get_status(state: dict[str, Any], *, now_ts: int | None = None) -> dict[str, Any]:
    ts = int(time.time()) if now_ts is None else now_ts
    counts: dict[str, int] = {}
    for req in state["requests"].values():
        counts[req["state"]] = counts.get(req["state"], 0) + 1
    brokers = state["brokers"]
    profile = state.get("profile")
    return {
        "profile": profile,
        "brokers_known": len(brokers),
        "brokers_with_email": sum(1 for b in brokers.values() if b.get("email")),
        "brokers_form_only": sum(1 for b in brokers.values() if not b.get("email") and form_url(b)),
        "platforms_known": sum(1 for k in brokers if k.startswith("app-")),
        "requests_total": len(state["requests"]),
        "by_state": counts,
        "by_state_ru": {STATE_LABELS_RU.get(k, k): v for k, v in sorted(counts.items())},
        "overdue": sum(
            1
            for r in state["requests"].values()
            if r["state"] in ("sent", "acknowledged", "answered") and r.get("due_at") and r["due_at"] < ts
        ),
        "learned_rules": len(state.get("learned", [])),
        "regional_tips": get_regional_tips(profile["place"]) if profile else [],
        "license": "MIT (code) + public US data broker registries (CA/OR/TX)",
    }


def seed_demo_workspace(
    state: dict[str, Any],
    *,
    exports_dir: Path = DEFAULT_EXPORTS_DIR,
    registry_path: Path = DEFAULT_REGISTRY_PATH,
    now_ts: int | None = None,
) -> dict[str, Any]:
    """Populate a safe RFC 2606 (.invalid) demo profile with sample letters, forms, and reply."""
    if not state["brokers"]:
        load_bundled_registry(state, registry_path=registry_path)
    set_profile(
        state,
        name="Alex Mercer",
        email="alex.mercer@example.invalid",
        city="San Francisco",
        region="CA",
        country="USA",
        place="california",
    )
    letters = prepare_letters(state, limit=5, exports_dir=exports_dir)
    forms = prepare_forms(state, limit=2)
    sample_reply: dict[str, Any] | None = None
    if letters:
        first_ref = letters[0]["ref"]
        mark_sent(state, [first_ref], now_ts=now_ts)
        sample_reply = process_reply(
            state,
            ref=first_ref,
            text="Please provide a government-issued photo ID so we can verify your deletion request.",
            exports_dir=exports_dir,
            now_ts=now_ts,
        )
    return {
        "profile": state["profile"],
        "letters_created": len(letters),
        "forms_created": len(forms),
        "sample_reply": sample_reply,
        "status": get_status(state, now_ts=now_ts),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Privacy Eraser & Data Broker Opt-Out CLI (0 UAH)")
    parser.add_argument("--state-dir", type=Path, default=DEFAULT_STATE_DIR)
    parser.add_argument("--exports-dir", type=Path, default=DEFAULT_EXPORTS_DIR)
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status", help="Show workspace summary")
    sub.add_parser("demo", help="Seed safe .invalid demo profile and sample drafts")
    p_letters = sub.add_parser("letters", help="Prepare opt-out letters")
    p_letters.add_argument("--limit", type=int, default=10)
    p_letters.add_argument("--match", default="")
    p_reply = sub.add_parser("reply", help="Classify a broker reply")
    p_reply.add_argument("--ref", default="")
    p_reply.add_argument("--text", required=True)
    sub.add_parser("chase", help="Check overdue requests and regulator complaints")

    args = parser.parse_args(argv)
    state = load_state(args.state_dir)
    if not state["brokers"] and DEFAULT_REGISTRY_PATH.exists():
        load_bundled_registry(state)

    if args.cmd == "status":
        out = get_status(state)
    elif args.cmd == "demo":
        out = seed_demo_workspace(state, exports_dir=args.exports_dir)
        save_state(state, args.state_dir)
    elif args.cmd == "letters":
        made = prepare_letters(state, limit=args.limit, match=args.match, exports_dir=args.exports_dir)
        save_state(state, args.state_dir)
        out = {"written": len(made), "refs": [m["ref"] for m in made]}
    elif args.cmd == "reply":
        out = process_reply(state, ref=args.ref, text=args.text, exports_dir=args.exports_dir)
        save_state(state, args.state_dir)
    elif args.cmd == "chase":
        out = run_chase(state, exports_dir=args.exports_dir)
        save_state(state, args.state_dir)
    else:
        return 2

    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
