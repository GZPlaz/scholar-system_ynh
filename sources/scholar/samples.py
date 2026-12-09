"""The sample library: questions and exams for the units of typical U.S. high-school courses.

The files live in ``sample_library/``: ``catalog.json`` lists the courses and their units, and
``<CODE>/uNN.json`` holds 25 questions for one unit (format: tools/SAMPLE_WRITING_GUIDE.md).

Loading a course creates, once:
- a standard per unit (code ``ALG1.U02``) that every question of the unit is aligned to,
- the 25 questions per unit in the shared question bank (topic "Algebra 1, unit 2: …"),
- a sample course (code ``SAMPLE-ALG1``) holding three draft exams per unit: Quiz A and Quiz B
  (two halves of the unit's questions) and a Unit test (all 25).
Teachers duplicate an exam into their own course, or build their own from the bank.
"""
import json
from pathlib import Path

from .extensions import db
from .models import Assessment, AssessmentItem, Choice, Course, Question, Standard
from .security import ensure_code

LIBRARY = Path(__file__).resolve().parent / "sample_library"
LETTERS = "ABCDEFGH"


def catalog():
    return json.loads((LIBRARY / "catalog.json").read_text(encoding="utf-8"))


def unit_file(code, number):
    return LIBRARY / code / f"u{number:02d}.json"


def available_units(code):
    """Unit numbers of a course whose question file is present."""
    units = catalog().get(code, {}).get("units", [])
    return [n for n in range(1, len(units) + 1) if unit_file(code, n).exists()]


def standard_code(code, number):
    return f"{code}.U{number:02d}"


def course_code(code):
    return f"SAMPLE-{code}"


def topic_for(course_title, number, unit_title):
    return f"{course_title}, unit {number}: {unit_title}"[:120]


def status():
    """Per course: units in the library, units already loaded, and whether its sample course exists."""
    out = []
    for code, info in catalog().items():
        files = available_units(code)
        loaded = {s.code for s in Standard.query.filter(Standard.code.like(f"{code}.U%")) if s.questions}
        out.append(
            {
                "code": code,
                "title": info["title"],
                "subject": info["subject"],
                "units": len(info["units"]),
                "files": len(files),
                "loaded": sum(1 for n in files if standard_code(code, n) in loaded),
                "course": Course.query.filter_by(code=course_code(code)).first(),
            }
        )
    return out


def build_question(data, owner, topic, standard):
    """A Question from one entry of a unit file."""
    kind = data["type"]
    question = Question(
        owner=owner,
        qtype=kind,
        stem=data["stem"].strip()[:20000],
        points=float(data.get("points") or (4 if kind == "essay" else 1)),
        explanation=(data.get("explanation") or "").strip()[:5000],
        topic=topic,
        shared=True,
        partial_credit=kind in ("ms", "match", "order"),
        standards=[standard],
    )
    if kind in ("mc", "ms"):
        answer = data["answer"] if isinstance(data["answer"], list) else [data["answer"]]
        question.choices = [Choice(text=text.strip(), is_correct=LETTERS[i] in answer, position=i) for i, text in enumerate(data["choices"])]
    elif kind == "tf":
        truth = bool(data["answer"])
        question.choices = [Choice(text="True", is_correct=truth, position=0), Choice(text="False", is_correct=not truth, position=1)]
    elif kind == "short":
        question.choices = [Choice(text=a.strip(), is_correct=True, position=i) for i, a in enumerate(data["answer"])]
    elif kind == "numeric":
        question.numeric_answer = float(data["answer"])
        question.numeric_tolerance = float(data.get("tolerance") or 0)
    elif kind == "match":
        question.choices = [Choice(text=left.strip(), match_text=right.strip(), is_correct=True, position=i) for i, (left, right) in enumerate(data["pairs"])]
    elif kind == "order":
        question.choices = [Choice(text=text.strip(), is_correct=True, position=i) for i, text in enumerate(data["items"])]
    return question


def _exam(course, owner, title, questions, instructions):
    exam = Assessment(course=course, owner=owner, title=title[:200], instructions=instructions, status="draft", max_attempts=1,
                      show_results="after_close", show_correct_answers=True)
    exam.items = [AssessmentItem(question=q, position=i) for i, q in enumerate(questions, start=1)]
    ensure_code(exam)
    db.session.add(exam)
    return exam


def exams_for(questions):
    """The three exams of a unit: two halves (each with one essay) and the whole unit."""
    auto = [q for q in questions if q.qtype != "essay"]
    essays = [q for q in questions if q.qtype == "essay"]
    half_a = auto[0::2] + essays[:1]
    half_b = auto[1::2] + essays[1:2]
    return [("Quiz A", half_a), ("Quiz B", half_b), ("Unit test", list(questions))]


def load_course(code, owner, exams=True):
    """Load one course of the library. Units already loaded are skipped. Returns counts."""
    info = catalog().get(code)
    if info is None:
        raise KeyError(code)
    counts = {"units": 0, "questions": 0, "exams": 0}
    course = None
    if exams:
        course = Course.query.filter_by(code=course_code(code)).first()
        if course is None:
            course = Course(
                code=course_code(code),
                title=f"{info['title']} (sample library)",
                term="Sample library",
                description=(
                    "Sample questions and exams for every unit of the course. They are drafts: duplicate an exam into "
                    "your own course (Duplicate on the exam's page) and adjust it, or build your own from the question bank."
                ),
            )
            if owner is not None and owner.is_staff:
                course.instructors.append(owner)
            db.session.add(course)
    for number in available_units(code):
        unit_title = info["units"][number - 1]
        std = Standard.query.filter_by(code=standard_code(code, number)).first()
        if std is not None and std.questions:
            continue  # already loaded
        data = json.loads(unit_file(code, number).read_text(encoding="utf-8"))
        if std is None:
            std = Standard(code=standard_code(code, number), title=unit_title[:300], subject=info["subject"][:120],
                           description=(data.get("summary") or "")[:2000])
            db.session.add(std)
        topic = topic_for(info["title"], number, unit_title)
        questions = [build_question(q, owner, topic, std) for q in data["questions"]]
        db.session.add_all(questions)
        counts["units"] += 1
        counts["questions"] += len(questions)
        if course is not None:
            for name, chosen in exams_for(questions):
                _exam(course, owner, f"Unit {number}: {unit_title} ({name})", chosen,
                      f"{info['title']}, unit {number}: {unit_title}. {name}: {len(chosen)} questions.")
                counts["exams"] += 1
        db.session.flush()
    return counts
