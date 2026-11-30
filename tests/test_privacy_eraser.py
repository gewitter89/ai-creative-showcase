"""Comprehensive pytest suite for Privacy Eraser MVP (MIT, 0 UAH, local-only)."""
from __future__ import annotations

import email
import json
from pathlib import Path
import stat
import sys
import threading
import urllib.error
import urllib.request

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import privacy_eraser as pe  # noqa: E402
import privacy_eraser_app as app  # noqa: E402


@pytest.fixture()
def sandbox_dirs(tmp_path: Path) -> tuple[Path, Path]:
    state_dir = tmp_path / "state"
    exports_dir = tmp_path / "exports"
    state_dir.mkdir()
    exports_dir.mkdir()
    return state_dir, exports_dir


def _http_json(url: str, *, method: str = "GET", payload: dict | None = None) -> tuple[int, dict]:
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if payload is not None else {}
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def test_profile_validation_minimization_and_secure_permissions(sandbox_dirs: tuple[Path, Path]) -> None:
    state_dir, _ = sandbox_dirs
    state = pe.load_state(state_dir)

    with pytest.raises(pe.PrivacyEraserError):
        pe.set_profile(state, name="Madonna", email="m@example.invalid", place="eu")
    with pytest.raises(pe.PrivacyEraserError):
        pe.set_profile(state, name="Jane Doe", email="not-an-email", place="eu")
    with pytest.raises(pe.PrivacyEraserError):
        pe.set_profile(state, name="Jane Doe", email="jane@example.invalid", email2="JANE@example.invalid", place="eu")
    with pytest.raises(pe.PrivacyEraserError):
        pe.set_profile(state, name="Jane Doe", email="jane@example.invalid", place="mars")

    profile = pe.set_profile(
        state,
        name="  Jane   Doe  ",
        email="jane@example.invalid",
        email2="alt@example.invalid",
        city="Kyiv",
        region="",
        country="Ukraine",
        place="eu",
    )
    assert profile["name"] == "Jane Doe"
    assert set(profile.keys()) == {"name", "email", "email2", "city", "region", "country", "place"}

    saved_path = pe.save_state(state, state_dir)
    mode = stat.S_IMODE(saved_path.stat().st_mode)
    assert mode == 0o600


def test_all_13_jurisdictions_laws_and_deadlines() -> None:
    items = pe.get_jurisdictions()
    assert len(items) == 13
    places = {item["place"] for item in items}
    assert places == set(pe.PLACES.keys())
    for item in items:
        assert item["law_code"] in pe.LAW_TEXT
        assert item["deadline_days"] in (30, 45)
        if item["place"] != "other":
            assert item["regulator"]
    assert len(pe.get_regional_tips("california")) >= 3


def test_bundled_registry_dedup_search_skip_and_url_safety(sandbox_dirs: tuple[Path, Path]) -> None:
    state_dir, _ = sandbox_dirs
    state = pe.load_state(state_dir)
    summary = pe.load_bundled_registry(state)
    assert summary["loaded"] >= 850
    assert summary["with_email"] >= 800
    assert summary["platforms"] >= 50
    assert all("same_as" not in b for b in state["brokers"].values())

    assert pe.safe_web_url("www.example.com/optout") == "https://www.example.com/optout"
    assert pe.safe_web_url("javascript:alert(1)") == ""
    assert pe.safe_web_url("data:text/html,xss") == ""

    platforms = pe.search_brokers(state, kind="platform", limit=10)
    assert platforms and all(p["kind"] == "platform" for p in platforms)

    custom = pe.add_custom_broker(
        state,
        name="Shadow People Search LLC",
        email="Privacy@ShadowPeople.invalid",
        website="javascript:alert(1)",
        rights_url="www.shadowpeople.invalid/optout",
    )
    assert custom["email"] == "privacy@shadowpeople.invalid"
    assert custom["website"] == ""
    assert custom["rights_url"] == "https://www.shadowpeople.invalid/optout"

    skipped = pe.skip_brokers(state, "Shadow People Search")
    assert skipped["matched"] == 1
    assert state["brokers"][custom["key"]]["skipped"] is True
    unskipped = pe.skip_brokers(state, "Shadow People Search", undo=True)
    assert unskipped["matched"] == 1
    assert "skipped" not in state["brokers"][custom["key"]]


def test_ca_registry_csv_parser_and_offline_sync(sandbox_dirs: tuple[Path, Path]) -> None:
    state_dir, _ = sandbox_dirs
    state = pe.load_state(state_dir)

    rows = [
        "Broker ID,Data Broker Name,Primary Contact Email,Data Broker Primary Website,How Consumers Can Exercise Rights",
    ]
    for i in range(100, 125):
        rows.append(f"{i},Test Broker {i} LLC,optout{i}@broker{i}.invalid,https://broker{i}.invalid,https://broker{i}.invalid/delete")
    csv_text = "\n".join(rows)

    res = pe.sync_ca_registry(state, fetcher=lambda url, known: (csv_text, {"etag": '"v1"', "last_modified": ""}))
    assert res["updated"] is True
    assert res["in_registry"] == 25
    assert res["new"] == 25

    res_304 = pe.sync_ca_registry(state, fetcher=lambda url, known: (None, known or {}))
    assert res_304["updated"] is False
    assert res_304["reason"] == "not_modified"


def test_letters_platforms_eml_and_mailto_threshold(sandbox_dirs: tuple[Path, Path]) -> None:
    state_dir, exports_dir = sandbox_dirs
    state = pe.load_state(state_dir)
    pe.set_profile(state, name="Alex Mercer", email="alex@example.invalid", city="Austin", region="TX", country="USA", place="ccpa" if False else "california")
    pe.add_custom_broker(state, name="Alpha Data Corp", email="privacy@alphadata.invalid")
    state["brokers"]["app-testapp"] = {
        "name": "TestSocial",
        "email": "privacy@testsocial.invalid",
        "website": "https://testsocial.invalid",
        "rights_url": "https://testsocial.invalid/privacy",
        "source": "platform",
        "kind": "platform",
    }

    # Without match, platforms are excluded automatically
    made_default = pe.prepare_letters(state, limit=10, exports_dir=exports_dir)
    assert len(made_default) == 1
    assert made_default[0]["broker_name"] == "Alpha Data Corp"

    # Preparing again never creates duplicate request for Alpha Data Corp
    assert pe.prepare_letters(state, limit=10, exports_dir=exports_dir) == []

    # Platform explicit match respects keep_account vs delete_all
    made_platform = pe.prepare_letters(
        state,
        limit=5,
        match="TestSocial",
        platform_mode="keep_account",
        exports_dir=exports_dir,
    )
    assert len(made_platform) == 1
    assert "not asking you to close it" in made_platform[0]["body"]

    # Verify RFC-compliant .eml export
    eml_path = pe.safe_export_path(exports_dir, made_default[0]["draft"])
    parsed = email.message_from_bytes(eml_path.read_bytes())
    assert parsed["To"] == "privacy@alphadata.invalid"
    assert made_default[0]["ref"] in parsed["Subject"]

    # Verify MAILTO_LIMIT truncation guard
    short_link, is_trunc = pe.build_mailto_link("a@b.invalid", "Subj", "X" * 2500)
    assert is_trunc is True
    assert "&body=" not in short_link

    # Path traversal guard
    with pytest.raises(pe.PrivacyEraserError):
        pe.safe_export_path(exports_dir, "../secret.eml")


def test_reply_classifier_guards_and_teach_pii_protection(sandbox_dirs: tuple[Path, Path]) -> None:
    state_dir, _ = sandbox_dirs
    state = pe.load_state(state_dir)

    assert pe.classify_reply("Your personal data has been deleted from our systems.") == "done"
    assert pe.classify_reply("We found no records matching your name.") == "no_record"
    assert pe.classify_reply("Please click the verification link to confirm.") == "click_link"
    assert pe.classify_reply("Send a copy of your driver's license.") == "wants_id"
    assert pe.classify_reply("Please submit your request through our web form.") == "use_form"
    # Negation & conditional guards
    assert pe.classify_reply("You do not need to fill in our web form; we received your email.") == "received"
    assert pe.classify_reply("We will notify you once all records have been deleted.") == "received"
    assert pe.classify_reply("We will contact you if we need additional information.") == "received"
    assert pe.classify_reply("Delivery has failed: User unknown.") == "bounced"

    # Teach rejects PII/digits/emails/links
    with pytest.raises(pe.PrivacyEraserError):
        pe.teach_rule(state, "done", "contact john@example.com")
    with pytest.raises(pe.PrivacyEraserError):
        pe.teach_rule(state, "done", "purged")
    with pytest.raises(pe.PrivacyEraserError):
        pe.teach_rule(state, "done", "ticket 12345 closed")

    pe.teach_rule(state, "done", "profile permanently scrubbed")
    assert pe.classify_reply("Notice: your profile permanently scrubbed today.", state["learned"]) == "done"


def test_full_escalation_lifecycle_and_form_id_wall(sandbox_dirs: tuple[Path, Path]) -> None:
    state_dir, exports_dir = sandbox_dirs
    state = pe.load_state(state_dir)
    pe.set_profile(state, name="Alex Mercer", email="alex@example.invalid", city="LA", region="CA", country="USA", place="california")
    pe.add_custom_broker(state, name="Stubborn Broker Inc", email="privacy@stubborn.invalid")
    pe.add_custom_broker(state, name="Silent Broker Inc", email="privacy@silent.invalid")
    pe.add_custom_broker(state, name="FormOnly Wall LLC", email="", rights_url="https://formwall.invalid/privacy")

    letters = pe.prepare_letters(state, limit=10, exports_dir=exports_dir)
    forms = pe.prepare_forms(state, limit=10)
    assert len(letters) == 2
    assert len(forms) == 1

    t0 = 1_700_000_000
    pe.mark_sent(state, "all", now_ts=t0)

    stub_ref = next(r["ref"] for r in letters if r["broker_name"] == "Stubborn Broker Inc")
    silent_ref = next(r["ref"] for r in letters if r["broker_name"] == "Silent Broker Inc")
    form_ref = forms[0]["ref"]

    # 1. Domain check on moved: untrusted foreign domain is NOT adopted
    r_spoof = pe.process_reply(
        state,
        ref=stub_ref,
        text="Please forward your request instead to attacker@evil-other.invalid",
        exports_dir=exports_dir,
        now_ts=t0 + 100,
    )
    assert "moved_to" not in r_spoof
    assert state["requests"][stub_ref]["to"] == "privacy@stubborn.invalid"

    # 2. First refusal -> legal rebuttal (includes CCPA 11 CCR 7026)
    r1 = pe.process_reply(
        state,
        ref=stub_ref,
        text="We require a government-issued photo ID before we can process this.",
        exports_dir=exports_dir,
        now_ts=t0 + 200,
    )
    assert r1["kind"] == "wants_id"
    assert r1["answer"] is not None
    assert "11 CCR section 7026" in r1["answer"]["body"]
    assert r1["request_state"] == "answered"

    # 3. Second refusal of same type -> 7-day final notice
    r2 = pe.process_reply(
        state,
        ref=stub_ref,
        text="Again, please attach your passport or driver's license.",
        exports_dir=exports_dir,
        now_ts=t0 + 300,
    )
    assert r2["answer"]["kind"] == "final_notice"
    assert "California Privacy Protection Agency" in r2["answer"]["body"]
    assert r2["request_state"] == "refused"

    # 4. Form demanding ID with no email -> immediate id_wall complaint
    noid = pe.handle_form_demands_id(state, form_ref, exports_dir=exports_dir, now_ts=t0 + 300)
    assert noid["request_state"] == "id_wall"
    assert "California Privacy Protection Agency" in (noid["regulator"] or "")

    # 5. Overdue chase after 46 days generates reminder for Silent Broker + complaints for Stubborn & FormWall
    t_overdue = t0 + 46 * pe.DAY_SECONDS
    chased = pe.run_chase(state, exports_dir=exports_dir, now_ts=t_overdue)
    assert len(chased["reminders"]) == 1
    assert chased["reminders"][0]["ref"] == silent_ref
    complaint_refs = {c["ref"] for c in chased["complaints"]}
    assert stub_ref in complaint_refs
    assert form_ref in complaint_refs


def test_http_server_endpoints_and_traversal_protection(sandbox_dirs: tuple[Path, Path]) -> None:
    state_dir, exports_dir = sandbox_dirs
    repo_root = Path(__file__).resolve().parent.parent
    server = app.make_server(
        host="127.0.0.1",
        port=0,
        repo_root=repo_root,
        state_dir=state_dir,
        exports_dir=exports_dir,
        registry_path=pe.DEFAULT_REGISTRY_PATH,
    )
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"
    try:
        # HTML UI
        with urllib.request.urlopen(f"{base}/", timeout=5) as resp:
            assert resp.status == 200
            html = resp.read().decode("utf-8")
            assert "Privacy Eraser MVP" in html

        # Health & jurisdictions
        code, health = _http_json(f"{base}/api/health")
        assert code == 200 and health["ok"] is True and health["cost_uah"] == 0
        assert health["brokers_known"] >= 850

        code, j_data = _http_json(f"{base}/api/jurisdictions")
        assert code == 200 and len(j_data["jurisdictions"]) == 13

        # 1-click demo workflow
        code, demo = _http_json(f"{base}/api/demo", method="POST", payload={})
        assert code == 200
        assert demo["letters_created"] == 5
        assert demo["forms_created"] == 2
        assert demo["sample_reply"]["kind"] == "wants_id"

        # Requests & safe .eml download
        code, reqs = _http_json(f"{base}/api/requests")
        assert code == 200 and len(reqs["requests"]) == 7
        eml_name = next(r["draft"] for r in reqs["requests"] if r["draft"])
        with urllib.request.urlopen(f"{base}/exports/{eml_name}", timeout=5) as resp:
            assert resp.status == 200
            assert b"Subject:" in resp.read()

        # Traversal block
        code_bad, _ = _http_json(f"{base}/exports/..%2Fstate%2Fstate.json")
        assert code_bad == 404

        # Brokers search
        code, searched = _http_json(f"{base}/api/brokers?q=adobe&kind=platform")
        assert code == 200 and searched["count"] >= 1
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def test_cli_demo_and_status(sandbox_dirs: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    state_dir, exports_dir = sandbox_dirs
    rc_demo = pe.main(["--state-dir", str(state_dir), "--exports-dir", str(exports_dir), "demo"])
    assert rc_demo == 0
    demo_out = json.loads(capsys.readouterr().out)
    assert demo_out["letters_created"] == 5

    rc_status = pe.main(["--state-dir", str(state_dir), "--exports-dir", str(exports_dir), "status"])
    assert rc_status == 0
    status_out = json.loads(capsys.readouterr().out)
    assert status_out["requests_total"] == 7
