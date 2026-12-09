"""The sample library: every unit file is valid, and loading builds standards, questions and exams once."""
import importlib.util
import json
from pathlib import Path

import pytest
from test_app import app, login  # noqa: F401  (fixture re-export)

from scholar import samples
from scholar.extensions import db
from scholar.grading import grade_answer
from scholar.models import Assessment, AssessmentItem, Course, Question, Standard, User

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("check_samples", ROOT / "tools" / "check_samples.py")
checker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checker)


def assert_key_grades(q):
    """The question's own key gets full marks."""
    item = AssessmentItem(question=q)
    if q.qtype in ("mc", "tf"):
        right = next(c.id for c in q.choices if c.is_correct)
    elif q.qtype == "ms":
        right = [c.id for c in q.choices if c.is_correct]
    elif q.qtype == "short":
        right = q.choices[0].text
    elif q.qtype == "numeric":
        right = str(q.numeric_answer)
    elif q.qtype == "match":
        right = {str(c.id): c.id for c in q.choices}
    elif q.qtype == "order":
        right = {str(c.id): n for n, c in enumerate(sorted(q.choices, key=lambda c: c.position), start=1)}
    else:
        return
    assert grade_answer(item, right)[1] is True, q.stem


def some_course():
    for code in samples.catalog():
        if samples.available_units(code):
            return code
    pytest.skip("no sample files yet")


def test_every_unit_file_passes_the_checker():
    catalog = samples.catalog()
    files = sorted(samples.LIBRARY.glob("*/u*.json"))
    assert files, "the sample library is empty"
    problems = [p for f in files for p in checker.check_file(f, catalog)]
    assert problems == [], "\n".join(problems[:40])


def test_catalog_is_consistent():
    catalog = samples.catalog()
    assert len(catalog) >= 20
    for code, info in catalog.items():
        assert code.isupper() and info["title"] and info["subject"] and len(info["units"]) >= 6, code
        folder = samples.LIBRARY / code
        if folder.exists():
            for f in folder.glob("*.json"):
                assert f.stem.startswith("u") and 1 <= int(f.stem[1:]) <= len(info["units"]), f


def test_loading_a_course(app):
    code = some_course()
    units = samples.available_units(code)
    with app.app_context():
        admin = User.query.filter_by(username="admin").one()
        counts = samples.load_course(code, admin)
        db.session.commit()
        assert counts == {"units": len(units), "questions": 25 * len(units), "exams": 3 * len(units)}
        std = Standard.query.filter_by(code=f"{code}.U{units[0]:02d}").one()
        assert len(std.questions) == 25 and all(q.shared for q in std.questions)
        course = Course.query.filter_by(code=f"SAMPLE-{code}").one()
        exams = Assessment.query.filter_by(course_id=course.id).all()
        assert len(exams) == 3 * len(units) and all(e.status == "draft" and e.access_code for e in exams)
        unit1 = sorted((e for e in exams if e.title.startswith(f"Unit {units[0]}:")), key=lambda e: e.title)
        sizes = {e.title.rsplit("(", 1)[1].rstrip(")"): len(e.items) for e in unit1}
        assert sizes["Unit test"] == 25 and sizes["Quiz A"] + sizes["Quiz B"] == 25
        a_ids = {i.question_id for i in unit1[0].items}
        b_ids = {i.question_id for i in unit1[1].items}
        assert not a_ids & b_ids  # the two quizzes don't share questions
        for q in std.questions:
            assert_key_grades(q)
        # loading again adds nothing
        assert samples.load_course(code, admin) == {"units": 0, "questions": 0, "exams": 0}
        db.session.commit()
        assert Question.query.filter(Question.topic.like(samples.catalog()[code]["title"] + ", unit %")).count() == 25 * len(units)


def test_admin_page_and_cli(app):
    code = some_course()
    c = app.test_client()
    login(c, "admin", "adminpass123")
    page = c.get("/staff/admin/samples").data.decode()
    assert "Sample library" in page and samples.catalog()[code]["title"] in page
    r = c.post("/staff/admin/samples", data={"codes": [code], "no_exams": "1"}, follow_redirects=True)
    assert b"Loaded" in r.data
    with app.app_context():
        assert Course.query.filter_by(code=f"SAMPLE-{code}").first() is None  # questions only
    assert b"already loaded" in c.post("/staff/admin/samples", data={"codes": [code]}, follow_redirects=True).data
    assert b"Tick at least one course" in c.post("/staff/admin/samples", data={}, follow_redirects=True).data
    teacher = app.test_client()
    login(teacher, "demo.instructor", "instructor123")
    assert teacher.get("/staff/admin/samples").status_code == 403
    result = app.test_cli_runner().invoke(args=["load-samples", "NOPE"])
    assert result.exit_code != 0 and "Unknown course code" in result.output


def test_whole_library_loads_and_every_key_grades(app):
    catalog = samples.catalog()
    with app.app_context():
        admin = User.query.filter_by(username="admin").one()
        total = {"units": 0, "questions": 0, "exams": 0}
        for code in catalog:
            for k, v in samples.load_course(code, admin).items():
                total[k] += v
        db.session.commit()
        units = sum(len(samples.available_units(code)) for code in catalog)
        assert total == {"units": units, "questions": 25 * units, "exams": 3 * units}
        questions = Question.query.filter(Question.topic.like("%, unit %")).all()
        assert len(questions) == 25 * units
        for q in questions:
            assert_key_grades(q)


def test_sample_courses_open_to_every_teacher(app):
    code = some_course()
    with app.app_context():
        admin = User.query.filter_by(username="admin").one()
        samples.load_course(code, admin)
        db.session.commit()
        course = Course.query.filter_by(code=f"SAMPLE-{code}").one()
        teacher = User.query.filter_by(username="demo.instructor").one()
        assert teacher not in course.instructors and course.has_instructor(teacher)
        cid, exam_id = course.id, course.assessments[0].id
    c = app.test_client()
    login(c, "demo.instructor", "instructor123")
    assert f"SAMPLE-{code}" in c.get("/staff/courses/").data.decode()
    assert c.get(f"/staff/courses/{cid}").status_code == 200
    assert c.get(f"/staff/assessments/{exam_id}").status_code == 200
