"""Integrity rules added to match and go beyond Pear Assessment, with iPads in mind."""
from test_app import app, login  # noqa: F401
from test_portal import UA, begin, demo, sign_in

from scholar import upgrade_schema
from scholar.extensions import db
from scholar.lockdown import hash_quit_password
from scholar.models import Assessment, Attempt

STUDENT = "MA2026008"


def test_split_screen_counts_as_leaving_and_pauses(app):
    aid, code = demo(app, max_attempts=1, max_focus_losses=1, block_split_screen=True)
    c = app.test_client()
    sign_in(c, code, STUDENT)
    attempt_id = begin(app, c)
    page = c.get("/attempt", headers=UA).data.decode()
    assert 'id="split-gate"' in page and "data-block-split" in page
    r = c.post("/attempt/event", data={"kind": "split_screen"}, headers=UA)
    assert r.status_code == 200 and r.json["locked"] is True
    with app.app_context():
        attempt = db.session.get(Attempt, attempt_id)
        assert [e.kind for e in attempt.events if e.kind in ("split_screen", "locked")] == ["split_screen", "locked"]
    lobby = app.test_client()
    sign_in(lobby, code, "MA2026007")
    assert "another app is open beside it" in lobby.get("/start", headers=UA).data.decode()


def test_writing_aids_off(app):
    aid, code = demo(app, no_writing_aids=True)
    c = app.test_client()
    sign_in(c, code, STUDENT)
    begin(app, c)
    page = c.get("/attempt", headers=UA).data.decode()
    assert "spellcheck=false autocorrect=off autocapitalize=off" in page and "data-no-aids" in page
    aid, code2 = demo(app, no_writing_aids=False)
    c2 = app.test_client()
    sign_in(c2, code2, "MA2026007")
    begin(app, c2)
    assert "data-no-aids" not in c2.get("/attempt", headers=UA).data.decode()


def test_network_change_pauses_when_asked(app):
    aid, code = demo(app, max_attempts=1, pause_on_network_change=True)
    c = app.test_client()
    sign_in(c, code, STUDENT)
    attempt_id = begin(app, c)
    r = c.post("/attempt/save", data={}, headers=UA, environ_base={"REMOTE_ADDR": "198.51.100.9"})
    assert r.status_code == 423 and r.json["status"] == "locked"
    with app.app_context():
        attempt = db.session.get(Attempt, attempt_id)
        assert attempt.locked and "changed networks" in attempt.lock_reason
        assert any(e.kind == "ip_change" for e in attempt.events)


def test_network_change_is_only_recorded_by_default(app):
    aid, code = demo(app, max_attempts=1)
    c = app.test_client()
    sign_in(c, code, STUDENT)
    attempt_id = begin(app, c)
    assert c.post("/attempt/save", data={}, headers=UA, environ_base={"REMOTE_ADDR": "198.51.100.9"}).status_code == 200
    with app.app_context():
        attempt = db.session.get(Attempt, attempt_id)
        assert not attempt.locked and any(e.kind == "ip_change" for e in attempt.events)


def test_seb_tests_always_have_a_quit_password(app):
    aid, _ = demo(app)
    c = app.test_client()
    login(c, "demo.instructor", "instructor123")
    form = {"title": "Unit 1 Check-in", "max_attempts": "1", "show_results": "immediately", "identity_check": "confirm", "allow_online": "1",
            "password_rotation_minutes": "5", "lockdown_browser": "seb", "block_split_screen": "1"}
    c.post(f"/staff/assessments/{aid}/settings", data=form)
    with app.app_context():
        a = db.session.get(Assessment, aid)
        assert len(a.seb_quit_password_generated) == 10 and a.seb_quit_password_hash == hash_quit_password(a.seb_quit_password_generated)
        generated = a.seb_quit_password_generated
    assert generated in c.get(f"/staff/assessments/{aid}/settings").data.decode()
    assert generated in c.get(f"/staff/assessments/{aid}/monitor").data.decode()
    # a teacher's own password replaces it; removing it gives a new chosen one
    c.post(f"/staff/assessments/{aid}/settings", data={**form, "seb_quit_password": "proctor-only-123"})
    with app.app_context():
        a = db.session.get(Assessment, aid)
        assert a.seb_quit_password_generated == "" and a.seb_quit_password_hash == hash_quit_password("proctor-only-123")
    c.post(f"/staff/assessments/{aid}/settings", data={**form, "clear_seb_quit_password": "1"})
    with app.app_context():
        a = db.session.get(Assessment, aid)
        assert a.seb_quit_password_generated and a.seb_quit_password_generated != generated
        # an older SEB test without one gets one at upgrade
        a.seb_quit_password_hash = a.seb_quit_password_generated = ""
        db.session.commit()
        upgrade_schema()
        assert db.session.get(Assessment, aid).seb_quit_password_hash


def test_new_settings_save_and_copy(app):
    aid, _ = demo(app)
    c = app.test_client()
    login(c, "demo.instructor", "instructor123")
    form = {"title": "Unit 1 Check-in", "max_attempts": "1", "show_results": "immediately", "identity_check": "confirm", "allow_online": "1",
            "password_rotation_minutes": "5", "no_writing_aids": "1", "pause_on_network_change": "1"}
    c.post(f"/staff/assessments/{aid}/settings", data=form)
    with app.app_context():
        a = db.session.get(Assessment, aid)
        assert (a.no_writing_aids, a.pause_on_network_change, a.block_split_screen) == (True, True, False)
    c.post(f"/staff/assessments/{aid}/duplicate")
    with app.app_context():
        copy = Assessment.query.order_by(Assessment.id.desc()).first()
        assert (copy.no_writing_aids, copy.pause_on_network_change) == (True, True)
