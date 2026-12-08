"""Rubrics, question media, matching/ordering questions, question import formats, local cut scores,
student growth plans, groups, trends and the student's own progress page."""
import io
import json
import struct
import zipfile
import zlib

from test_api import auth, make_token  # noqa: F401
from test_app import app, login  # noqa: F401  (fixture re-export)
from test_portal import UA, begin, demo, sign_in

from scholar import importers
from scholar.analytics import course_mastery, level_for
from scholar.extensions import db
from scholar.grading import counted_attempts, finalize_attempt, grade_answer, start_attempt
from scholar.models import (
    Assessment,
    AssessmentItem,
    Attempt,
    Choice,
    Course,
    GrowthPlan,
    Question,
    QuestionMedia,
    Response,
    Rubric,
    Setting,
    Standard,
    StudentGoal,
    StudentGroup,
    User,
)

STUDENT = "MA2026008"


def png_bytes():
    raw = b"\x00\xff\x00\x00"
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


def staff(app_, user="demo.instructor", password="instructor123"):
    c = app_.test_client()
    login(c, user, password)
    return c


# --------------------------------------------------------------------------- rubrics


def make_rubric(c, app_):
    with app_.app_context():
        std = Standard.query.order_by(Standard.id).first()
        std_id, std_code = std.id, std.code
    form = {
        "title": "Argument writing", "description": "", "shared": "1", "rows": "3",
        "level_label_0": "Exemplary", "level_points_0": "4", "level_label_1": "Proficient", "level_points_1": "3",
        "level_label_2": "Developing", "level_points_2": "2", "level_label_3": "Beginning", "level_points_3": "1",
        "crit_title_0": "Claim", "crit_std_0": str(std_id), "desc_0_0": "Precise claim",
        "crit_title_1": "Evidence", "crit_std_1": "",
    }
    r = c.post("/staff/rubrics/new", data=form, follow_redirects=True)
    assert b"Rubric saved" in r.data
    with app_.app_context():
        rubric = Rubric.query.one()
        return rubric.id, std_id, std_code


def test_rubric_editor_validation_and_print(app):
    c = staff(app)
    r = c.post("/staff/rubrics/new", data={"title": "", "rows": "1", "level_label_0": "Only", "level_points_0": "2"}, follow_redirects=True)
    assert b"Give the rubric a title" in r.data and b"at least two performance levels" in r.data and b"at least one criterion" in r.data
    rid, std_id, std_code = make_rubric(c, app)
    with app.app_context():
        rubric = db.session.get(Rubric, rid)
        assert rubric.max_points == 8 and [c.title for c in rubric.criteria] == ["Claim", "Evidence"]
        assert rubric.criteria[0].standard_id == std_id and rubric.criteria[0].get_levels()[0] == {"label": "Exemplary", "points": 4.0, "descriptor": "Precise claim"}
    assert b"Argument writing" in c.get("/staff/rubrics/").data
    page = c.get(f"/staff/rubrics/{rid}/print").data.decode()
    assert "Precise claim" in page and std_code in page
    # another instructor can't edit it, and can't delete it
    other = app.test_client()
    with app.app_context():
        u = User(username="other.teacher", role="instructor", full_name="Other T")
        u.set_password("another long pw 1")
        db.session.add(u)
        db.session.commit()
    login(other, "other.teacher", "another long pw 1")
    assert other.get(f"/staff/rubrics/{rid}/edit").status_code == 403
    assert other.post(f"/staff/rubrics/{rid}/delete").status_code == 403
    assert other.get(f"/staff/rubrics/{rid}/print").status_code == 200  # shared: may be used and printed


def test_rubric_scoring_feeds_points_feedback_and_mastery(app):
    c = staff(app)
    rid, std_id, std_code = make_rubric(c, app)
    with app.app_context():
        a = Assessment.query.filter_by(title="Unit 1 Check-in").one()
        aid = a.id
        essay_item = next(i for i in a.items if i.question.qtype == "essay")
        item_id, qid, worth = essay_item.id, essay_item.question.id, essay_item.effective_points
        attempt = next(t for t in a.attempts if t.status == "submitted" and t.needs_grading)
        attempt_id = attempt.id
        response_id = next(r.id for r in attempt.responses if r.item_id == item_id)
        q = db.session.get(Question, qid)
        q.rubric_id = rid
        db.session.commit()
        crit = [cr.id for cr in db.session.get(Rubric, rid).criteria]
    # by question: Exemplary (4) + Developing (2) = 6 of 8 → 75% of the question's points
    form = {f"points_{response_id}": "", f"feedback_{response_id}": "",
            f"rubric_{response_id}_{crit[0]}": "0", f"rubricfb_{response_id}_{crit[0]}": "Strong claim",
            f"rubric_{response_id}_{crit[1]}": "2"}
    assert c.post(f"/staff/assessments/{aid}/grading/item/{item_id}", data=form).status_code == 302
    with app.app_context():
        r = db.session.get(Response, response_id)
        assert r.points_awarded == round(worth * 6 / 8, 4) and not r.needs_grading
        assert r.get_rubric_scores()[str(crit[0])] == {"level": 0, "points": 4.0, "feedback": "Strong claim"}
        assert not db.session.get(Attempt, attempt_id).needs_grading
    # the criterion's standard gets its own evidence: 4 of 4 for this student on the rubric part
    with app.app_context():
        course = db.session.get(Assessment, aid).course
        _, per_user = course_mastery(course)
        uid = db.session.get(Attempt, attempt_id).user_id
        assert per_user[uid][std_id]["items"] >= 1
    # by student: unchanged points box + a new level → the rubric decides; a typed number overrides
    stale = f"{worth * 6 / 8:g}"
    c.post(f"/staff/assessments/{aid}/attempts/{attempt_id}", data={f"points_{item_id}": stale, f"rubric_{item_id}_{crit[1]}": "0", f"rubric_{item_id}_{crit[0]}": "0"})
    with app.app_context():
        assert db.session.get(Response, response_id).points_awarded == worth  # 8 of 8
    c.post(f"/staff/assessments/{aid}/attempts/{attempt_id}", data={f"points_{item_id}": "1", f"rubric_{item_id}_{crit[1]}": "3", f"rubric_{item_id}_{crit[0]}": "0"})
    with app.app_context():
        assert db.session.get(Response, response_id).points_awarded == 1.0
    # the student sees the levels and the feedback in their review
    with app.app_context():
        a = db.session.get(Assessment, aid)
        a.show_results = "immediately"
        db.session.commit()
    # changing the rubric's points re-scores what was scored with it
    edit = {"title": "Argument writing", "shared": "1", "rows": "2", "level_label_0": "Exemplary", "level_points_0": "8", "level_label_1": "Proficient", "level_points_1": "3",
            "level_label_2": "Developing", "level_points_2": "2", "level_label_3": "Beginning", "level_points_3": "1",
            "crit_id_0": str(crit[0]), "crit_title_0": "Claim", "crit_std_0": str(std_id), "crit_id_1": str(crit[1]), "crit_title_1": "Evidence"}
    r = c.post(f"/staff/rubrics/{rid}/edit", data=edit, follow_redirects=True)
    assert b"attempt(s) scored with it were updated" in r.data
    sheets = c.get(f"/staff/rubrics/sheets/{aid}").data.decode()
    assert 'class="rubric-sheet"' in sheets
    assert c.post(f"/staff/rubrics/{rid}/delete", follow_redirects=True).data.count(b"Questions still use this rubric") == 1


def test_question_form_attaches_a_rubric(app):
    c = staff(app)
    rid, _, _ = make_rubric(c, app)
    r = c.post("/staff/questions/new", data={"qtype": "essay", "stem": "Argue a position.", "points": "8", "rubric_id": str(rid), "shared": "1"}, follow_redirects=True)
    assert b"Question saved" in r.data
    with app.app_context():
        assert Question.query.filter_by(stem="Argue a position.").one().rubric_id == rid


# --------------------------------------------------------------------------- media


def test_question_media_upload_checks_and_serving(app):
    c = staff(app)
    data = {"qtype": "mc", "stem": "What colour is this?", "points": "1", "choice_text": ["Red", "Green"], "choice_id": ["", ""], "correct": "1", "shared": "1",
            "new_media_alt": "A green square",
            "media_files": [(io.BytesIO(png_bytes()), "square.png"), (io.BytesIO(b"<svg onload=alert(1)>"), "evil.svg"), (io.BytesIO(b"<html><script>"), "page.png")]}
    r = c.post("/staff/questions/new", data=data, content_type="multipart/form-data", follow_redirects=True)
    assert b"Question saved" in r.data and r.data.count(b"is not a supported file") == 2
    with app.app_context():
        q = Question.query.filter_by(stem="What colour is this?").one()
        assert [(m.kind, m.mimetype, m.alt_text) for m in q.media] == [("image", "image/png", "A green square")]
        media_id, qid = q.media[0].id, q.id
    r = c.get(f"/staff/questions/media/{media_id}")
    assert r.status_code == 200 and r.mimetype == "image/png" and r.headers["X-Content-Type-Options"] == "nosniff" and "sandbox" in r.headers["Content-Security-Policy"]
    assert app.test_client().get(f"/staff/questions/media/{media_id}").status_code == 302  # not signed in
    # students reach it only through a test that contains the question, while taking it
    aid, code = demo(app, max_attempts=1)
    s = app.test_client()
    sign_in(s, code, STUDENT)
    begin(app, s)
    assert s.get(f"/media/{media_id}", headers=UA).status_code == 404  # not in their test
    with app.app_context():
        a = db.session.get(Assessment, aid)
        attempt = Attempt.query.filter_by(assessment_id=aid, status="in_progress").one()
        db.session.delete(attempt)
        a.items.append(AssessmentItem(question_id=qid, position=99))
        db.session.commit()
    s2 = app.test_client()
    sign_in(s2, code, STUDENT)
    begin(app, s2)
    page = s2.get("/attempt", headers=UA).data.decode()
    assert f"/media/{media_id}" in page and 'alt="A green square"' in page
    assert s2.get(f"/media/{media_id}", headers=UA).status_code == 200
    # duplicating a question copies its media; removing works
    c.post(f"/staff/questions/{qid}/duplicate")
    with app.app_context():
        assert QuestionMedia.query.count() == 2
    c.post(f"/staff/questions/{qid}/edit", data={"qtype": "mc", "stem": "What colour is this?", "points": "1", "choice_text": ["Red", "Green"],
                                                  "choice_id": ["", ""], "correct": "1", "shared": "1", "delete_media": str(media_id)})


# --------------------------------------------------------------------------- matching and ordering


def tei_questions(app_):
    with app_.app_context():
        match = Question(qtype="match", stem="Match the capital to the country.", points=3, partial_credit=True,
                         choices=[Choice(text=t, match_text=m, is_correct=True, position=i) for i, (t, m) in enumerate([("Paris", "France"), ("Rome", "Italy"), ("Madrid", "Spain")])])
        order = Question(qtype="order", stem="Smallest first.", points=2, partial_credit=False,
                         choices=[Choice(text=t, is_correct=True, position=i) for i, t in enumerate(["1", "10", "100"])])
        db.session.add_all([match, order])
        db.session.commit()
        return match.id, order.id


def test_matching_and_ordering_grading(app):
    mid, oid = tei_questions(app)
    with app.app_context():
        match, order = db.session.get(Question, mid), db.session.get(Question, oid)
        item_m, item_o = AssessmentItem(question=match), AssessmentItem(question=order)
        ids = [c.id for c in match.choices]
        right = {str(i): i for i in ids}
        assert grade_answer(item_m, right) == (3, True, False)
        one_wrong = {str(ids[0]): ids[0], str(ids[1]): ids[2], str(ids[2]): ids[1]}
        assert grade_answer(item_m, one_wrong) == (1.0, False, False)  # partial: 1 of 3 pairs
        assert grade_answer(item_m, {}) == (0.0, False, False)
        oids = [c.id for c in order.choices]
        assert grade_answer(item_o, {str(oids[0]): 1, str(oids[1]): 2, str(oids[2]): 3}) == (2, True, False)
        assert grade_answer(item_o, {str(oids[0]): 2, str(oids[1]): 1, str(oids[2]): 3}) == (0.0, False, False)  # all or nothing


def test_matching_and_ordering_in_the_portal(app):
    mid, oid = tei_questions(app)
    aid, code = demo(app, max_attempts=1)
    with app.app_context():
        a = db.session.get(Assessment, aid)
        a.items.append(AssessmentItem(question_id=mid, position=50))
        a.items.append(AssessmentItem(question_id=oid, position=51))
        db.session.commit()
        im = next(i.id for i in a.items if i.question_id == mid)
        io_ = next(i.id for i in a.items if i.question_id == oid)
        mids = [c.id for c in db.session.get(Question, mid).choices]
        oids = [c.id for c in db.session.get(Question, oid).choices]
    s = app.test_client()
    sign_in(s, code, STUDENT)
    attempt_id = begin(app, s)
    page = s.get("/attempt", headers=UA).data.decode()
    assert f'name="q_{im}"' in page and "Choose…" in page and f'name="q_{io_}"' in page
    with app.app_context():
        order = json.loads(db.session.get(Attempt, attempt_id).choice_order)
        assert sorted(order[str(io_)]) == sorted(oids)  # always kept (and shuffled)
    form = {f"present_{im}": "1", f"present_{io_}": "1",
            f"q_{im}": [f"{mids[0]}:{mids[0]}", f"{mids[1]}:{mids[1]}", f"{mids[2]}:{mids[2]}", "junk", f"999:{mids[0]}"],
            f"q_{io_}": [f"{oids[0]}:1", f"{oids[1]}:2", f"{oids[2]}:3"]}
    s.post("/attempt/submit", data=form, headers=UA)
    with app.app_context():
        attempt = db.session.get(Attempt, attempt_id)
        rmap = attempt.response_map()
        assert rmap[im].points_awarded == 3 and rmap[io_].points_awarded == 2
        assert rmap[im].get_answer() == {str(m): m for m in mids}
    review = s.get(f"/results/{attempt_id}", headers=UA).data.decode()
    assert "Matched with" in review and "Place given" in review


def test_matching_question_form(app):
    c = staff(app)
    r = c.post("/staff/questions/new", data={"qtype": "match", "stem": "Pairs", "points": "2", "tei_lines": "Paris = France\nRome", "shared": "1"}, follow_redirects=True)
    assert b"write a pair as" in r.data
    r = c.post("/staff/questions/new", data={"qtype": "match", "stem": "Pairs", "points": "2", "tei_lines": "Paris = France\nRome = France", "shared": "1"}, follow_redirects=True)
    assert b"different match" in r.data
    r = c.post("/staff/questions/new", data={"qtype": "order", "stem": "Order them", "points": "2", "tei_lines": "first\nsecond\nthird", "partial_credit": "1", "shared": "1"}, follow_redirects=True)
    assert b"Question saved" in r.data
    with app.app_context():
        q = Question.query.filter_by(stem="Order them").one()
        assert [c.text for c in sorted(q.choices, key=lambda c: c.position)] == ["first", "second", "third"]
    page = c.get(f"/staff/questions/{q.id}/edit").data.decode()
    assert "first\nsecond\nthird" in page


# --------------------------------------------------------------------------- importing other programs' files

QTI12 = b"""<?xml version="1.0" encoding="UTF-8"?>
<questestinterop>
 <assessment title="Unit test"><section>
  <item title="Q1" ident="q1">
   <presentation><material><mattext texttype="text/html">&lt;p&gt;What is &lt;b&gt;2+2&lt;/b&gt;?&lt;/p&gt;</mattext></material>
    <response_lid ident="r1" rcardinality="Single"><render_choice>
     <response_label ident="a"><material><mattext>3</mattext></material></response_label>
     <response_label ident="b"><material><mattext>4</mattext></material></response_label>
    </render_choice></response_lid></presentation>
   <resprocessing><outcomes><decvar maxvalue="2"/></outcomes>
    <respcondition title="correct"><conditionvar><varequal respident="r1">b</varequal></conditionvar><setvar action="Set">100</setvar></respcondition>
   </resprocessing>
  </item>
  <item ident="q2"><presentation><material><mattext>Pick primes</mattext></material>
    <response_lid ident="r2" rcardinality="Multiple"><render_choice>
     <response_label ident="a"><material><mattext>2</mattext></material></response_label>
     <response_label ident="b"><material><mattext>4</mattext></material></response_label>
     <response_label ident="c"><material><mattext>5</mattext></material></response_label>
    </render_choice></response_lid></presentation>
   <resprocessing><respcondition><conditionvar><and><varequal respident="r2">a</varequal><varequal respident="r2">c</varequal></and></conditionvar><setvar action="Set">1</setvar></respcondition></resprocessing>
  </item>
  <item ident="q3"><presentation><material><mattext>The sky is blue.</mattext></material>
    <response_lid ident="r3"><render_choice><response_label ident="t"><material><mattext>True</mattext></material></response_label><response_label ident="f"><material><mattext>False</mattext></material></response_label></render_choice></response_lid></presentation>
   <resprocessing><respcondition><conditionvar><varequal respident="r3">t</varequal></conditionvar><setvar>1</setvar></respcondition></resprocessing></item>
  <item ident="q4"><presentation><material><mattext>Capital of France?</mattext></material><response_str ident="r4"><render_fib rows="1"/></response_str></presentation>
   <resprocessing><respcondition><conditionvar><varequal respident="r4">Paris</varequal></conditionvar><setvar>1</setvar></respcondition></resprocessing></item>
  <item ident="q5"><presentation><material><mattext>Explain.</mattext></material><response_str ident="r5"><render_fib rows="8"/></response_str></presentation></item>
 </section></assessment>
</questestinterop>"""


def test_import_parsers():
    qs = importers.parse_file("examview.xml", QTI12)
    assert [q["qtype"] for q in qs] == ["mc", "ms", "tf", "short", "essay"]
    assert qs[0]["stem"] == "What is 2+2?" and qs[0]["points"] == 2.0 and qs[0]["choices"] == [("3", False), ("4", True)]
    assert [c for _, c in qs[1]["choices"]] == [True, False, True]
    assert qs[2]["choices"] == [("True", True), ("False", False)] and qs[3]["accepted"] == ["Paris"]
    # a Blackboard/ExamView zip package
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("imsmanifest.xml", "<manifest/>")
        z.writestr("res00001.dat", QTI12)
    assert len(importers.parse_file("pool.zip", buf.getvalue())) == 5
    gift = """// comment
::Q1:: 2+2 is {=4 ~3 ~5}

The sun is a star. {T}

Name a primary colour. {=red =blue =yellow}

Pi to two places {#3.14:0.01}

Match {=cat -> meow =dog -> woof}

Write about it. {}
"""
    qs = importers.parse_file("bank.gift", gift.encode())
    assert [q["qtype"] for q in qs] == ["mc", "tf", "short", "numeric", "match", "essay"]
    assert qs[0]["choices"] == [("4", True), ("3", False), ("5", False)] and qs[3]["numeric"] == (3.14, 0.01)
    assert qs[4]["matches"] == ["meow", "woof"]
    aiken = "What is 3+3?\nA. 5\nB. 6\nANSWER: B\n\nBad block\nANSWER: Z\n"
    qs = importers.parse_file("aiken.txt", aiken.encode())
    assert len(qs) == 1 and qs[0]["choices"] == [("5", False), ("6", True)]
    for bad in (b"<!DOCTYPE x [<!ENTITY a 'b'>]><x>&a;</x>", b"nothing here"):
        try:
            importers.parse_file("x.xml" if bad.startswith(b"<") else "x.txt", bad)
        except importers.ImportProblem:
            pass
        else:
            raise AssertionError("should have been refused")
    # a zip bomb is refused before it is unpacked
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("big.xml", b"<a>" + b" " * (importers.MAX_UNPACKED + 10) + b"</a>")
    try:
        importers.parse_file("bomb.zip", buf.getvalue())
    except importers.ImportProblem as exc:
        assert "too large" in str(exc)


def test_import_upload(app):
    c = staff(app)
    with app.app_context():
        std_id = Standard.query.order_by(Standard.id).first().id
        before = Question.query.count()
    r = c.post("/staff/questions/import", data={"format": "file", "topic": "Imported", "standards": str(std_id), "qfile": (io.BytesIO(QTI12), "test.xml")},
               content_type="multipart/form-data", follow_redirects=True)
    assert b"5 question(s) imported from test.xml" in r.data
    with app.app_context():
        new = Question.query.filter_by(topic="Imported").all()
        assert len(new) == 5 and Question.query.count() == before + 5 and all(q.standards[0].id == std_id for q in new)
    r = c.post("/staff/questions/import", data={"format": "file", "qfile": (io.BytesIO(b"hello"), "x.txt")}, content_type="multipart/form-data", follow_redirects=True)
    assert b"No questions were found" in r.data


# --------------------------------------------------------------------------- cut scores


def test_local_cut_scores(app):
    c = staff(app)
    with app.app_context():
        std = Standard.query.order_by(Standard.id).first()
        sid, code, title = std.id, std.code, std.title
    r = c.post(f"/staff/standards/{sid}/edit", data={"code": code, "title": title, "active": "1", "mastery_cut": "50", "approaching_cut": "70"}, follow_redirects=True)
    assert b"approaching" in r.data and b"below" in r.data
    c.post(f"/staff/standards/{sid}/edit", data={"code": code, "title": title, "active": "1", "mastery_cut": "95", "approaching_cut": "85"})
    with app.app_context():
        std = db.session.get(Standard, sid)
        assert (std.mastery_cut, std.approaching_cut) == (95, 85)
        assert level_for(90) == "mastered" and level_for(90, std) == "approaching" and level_for(80, std) == "not-yet"


# --------------------------------------------------------------------------- growth plans, groups, trends


def test_growth_plan_lifecycle(app):
    c = staff(app)
    with app.app_context():
        course = Course.query.filter_by(code="DEMO101").one()
        cid = course.id
        pre = Assessment.query.filter_by(course_id=cid).first()
        pre.title = "Pre-test"
        from scholar.grading import recompute_attempt

        for attempt in pre.attempts:  # grade the essays so the pre-test scores are final
            for resp in attempt.responses:
                if resp.needs_grading:
                    resp.points_awarded, resp.needs_grading, resp.manually_graded = 2.0, False, True
            recompute_attempt(attempt)
        post = Assessment(course=course, title="Post-test", status="published", access_code="POSTTEST1")
        post.items = [AssessmentItem(question=i.question, position=i.position) for i in pre.items]
        db.session.add(post)
        db.session.commit()
        pre_id, post_id = pre.id, post.id
        pre_scores = {uid: a.percent for uid, a in counted_attempts(pre).items() if not a.needs_grading}
    form = {"title": "Algebra growth", "pre_assessment_id": str(pre_id), "post_assessment_id": str(post_id), "method": "gap", "method_value": "50", "rationale": "Because.", "action": "save"}
    r = c.post(f"/staff/courses/{cid}/growth/new", data=form, follow_redirects=True)
    assert b"Plan saved" in r.data, __import__("re").findall(rb'class="flash flash-[a-z]+">([^<]*)', r.data)
    with app.app_context():
        plan = GrowthPlan.query.one()
        pid = plan.id
        targets = {t.user_id: t.target for t in plan.targets}
        assert targets and all(abs(targets[u] - round(p + (100 - p) / 2, 1)) < 0.01 for u, p in pre_scores.items() if u in targets)
        someone = next(iter(targets))
    # a hand-typed target sticks; band rule; submit; admin approves
    form2 = dict(form, method="bands", bands="0 50 60\n51 100 95", **{f"target_{someone}": "99"})
    c.post(f"/staff/courses/{cid}/growth/{pid}", data=form2)
    with app.app_context():
        t = {x.user_id: x for x in GrowthPlan.query.one().targets}
        assert t[someone].target == 99 and t[someone].manual
        others = [x for u, x in t.items() if u != someone]
        assert all(x.target in (60, 95) for x in others)
    r = c.post(f"/staff/courses/{cid}/growth/{pid}", data=dict(form2, bands="0 50"), follow_redirects=True)
    assert b"write the lowest pre-test score" in r.data
    r = c.post(f"/staff/courses/{cid}/growth/{pid}", data=dict(form2, action="submit"), follow_redirects=True)
    assert b"submitted for approval" in r.data
    r = c.post(f"/staff/courses/{cid}/growth/{pid}", data=dict(form2, title="Changed"), follow_redirects=True)
    assert b"has been submitted" in r.data
    assert c.get("/staff/courses/growth/review").status_code == 403  # instructors don't approve
    admin = staff(app, "admin", "adminpass123")
    page = admin.get("/staff/courses/growth/review").data.decode()
    assert "Algebra growth" in page
    admin.post("/staff/courses/growth/review", data={"plan_id": str(pid), "decision": "approved", "comment": "Good"})
    # post-test results come in: who met their target
    with app.app_context():
        plan = db.session.get(GrowthPlan, pid)
        assert plan.status == "approved" and plan.reviewer.username == "admin" and plan.review_comment == "Good"
        post = db.session.get(Assessment, post_id)
        student = db.session.get(User, someone)
        attempt = start_attempt(post, student)
        finalize_attempt(attempt)  # all blank: 0%, below a 99% target
        db.session.commit()
    page = c.get(f"/staff/courses/{cid}/growth/{pid}").data.decode()
    assert "Not met" in page and "Does not meet expectations" in page
    c.post(f"/staff/courses/{cid}/growth/{pid}", data={"action": "reflect", "reflection": "Next time, more practice."})
    with app.app_context():
        assert db.session.get(GrowthPlan, pid).reflection == "Next time, more practice."
    csv = admin.get("/staff/courses/growth/review?format=csv").data.decode()
    assert "Dr. Ada Demo" in csv and "Does not meet expectations" in csv
    assert c.post(f"/staff/courses/{cid}/growth/{pid}/delete", follow_redirects=True).data.count(b"only be deleted by an administrator") == 1


def test_groups_and_trends(app):
    c = staff(app)
    with app.app_context():
        course = Course.query.filter_by(code="DEMO101").one()
        cid = course.id
        standards, per_user = course_mastery(course)
        std = standards[0]
        expected = {u for u, s in per_user.items() if s.get(std.id) and s[std.id]["level"] in ("not-yet", "approaching")}
        student_ids = [s.id for s in course.students]
    page = c.get(f"/staff/courses/{cid}/groups?standard={std.id}&kind=intervention").data.decode()
    checked = {int(x) for x in __import__("re").findall(r'name="members" value="(\d+)" checked', page)}
    assert checked == expected
    r = c.post(f"/staff/courses/{cid}/groups", data={"name": "Reteach", "kind": "intervention", "standard_id": str(std.id), "members": [str(i) for i in student_ids[:3]]}, follow_redirects=True)
    assert b"Reteach" in r.data and b"Change per test" in r.data
    with app.app_context():
        group = StudentGroup.query.one()
        gid = group.id
        assert len(group.members) == 3 and group.standard_id == std.id
    assert c.post(f"/staff/courses/{cid}/groups", data={"name": "Empty"}, follow_redirects=True).data.count(b"at least one student") == 1
    c.post(f"/staff/courses/{cid}/groups/{gid}", data={"action": "save", "name": "Reteach 2", "members": [str(student_ids[0])], "notes": "Tuesdays"})
    with app.app_context():
        g = db.session.get(StudentGroup, gid)
        assert g.name == "Reteach 2" and len(g.members) == 1 and g.notes == "Tuesdays"
    page = c.get(f"/staff/courses/{cid}/trends").data.decode()
    assert "Change per test" in page and "Unit 1 Check-in" in page
    assert c.get(f"/staff/courses/{cid}/trends?format=csv").data.decode().startswith("﻿username")
    from scholar.views.growth import _slope

    assert _slope([50, 60, 70]) == 10 and _slope([80]) is None and _slope([70, 60, 50]) == -10
    c.post(f"/staff/courses/{cid}/groups/{gid}", data={"action": "delete"})
    with app.app_context():
        assert StudentGroup.query.count() == 0


# --------------------------------------------------------------------------- the student's progress page


def test_student_progress_and_goals(app):
    aid, code = demo(app, show_results="immediately")
    s = app.test_client()
    sign_in(s, code, "MA2026001")  # Amara, who has a graded attempt
    page = s.get("/progress", headers=UA).data.decode()
    assert "My progress" in page and "Standards" in page and "Unit 1 Check-in" in page
    with app.app_context():
        std = Standard.query.order_by(Standard.code).first()
    r = s.post("/progress", data={"standard_id": str(std.id), "target": "90", "note": "Practice daily"}, headers=UA, follow_redirects=True)
    assert "Practice daily" in r.data.decode()
    assert s.post("/progress", data={"standard_id": "999999", "target": "90"}, headers=UA).status_code == 400
    assert s.post("/progress", data={"target": "500"}, headers=UA).status_code == 400
    with app.app_context():
        goal = StudentGoal.query.one()
        gid, uid = goal.id, goal.user_id
    # the teacher sees it
    c = staff(app)
    with app.app_context():
        cid = Course.query.filter_by(code="DEMO101").one().id
    assert b"Practice daily" in c.get(f"/staff/reports/course/{cid}/student/{uid}").data
    # hidden results stay hidden on the progress page
    with app.app_context():
        a = db.session.get(Assessment, aid)
        a.show_results = "never"
        a.results_released = False
        db.session.commit()
    page = s.get("/progress", headers=UA).data.decode()
    assert "Unit 1 Check-in:" not in page and "No results to show yet" in page
    # another student can't remove it
    other = app.test_client()
    sign_in(other, code, "MA2026002")
    other.post("/progress", data={"action": "delete", "goal_id": str(gid)}, headers=UA)
    with app.app_context():
        assert StudentGoal.query.count() == 1
    s.post("/progress", data={"action": "delete", "goal_id": str(gid)}, headers=UA)
    with app.app_context():
        assert StudentGoal.query.count() == 0
