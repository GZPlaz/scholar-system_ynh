"""Rubrics: criteria with performance levels, each criterion optionally aligned to a standard.

An essay (constructed-response) question can be scored with a rubric: the grader picks a level per
criterion and can leave feedback on each one; the levels' points, scaled to the question's points,
become the score, and each criterion's points count toward its own standard in mastery reports.
"""
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user

from ..extensions import db
from ..grading import recompute_attempt, rubric_points
from ..models import Assessment, Question, Rubric, RubricCriterion, Standard
from ..utils import can_manage_course, log_event, parse_bool, parse_float, parse_int, staff_required

bp = Blueprint("rubrics", __name__, url_prefix="/rubrics")

LEVEL_SLOTS = 6
DEFAULT_LEVELS = [("Exemplary", 4), ("Proficient", 3), ("Developing", 2), ("Beginning", 1)]


def visible_rubrics():
    query = Rubric.query
    if not current_user.is_admin:
        query = query.filter(db.or_(Rubric.shared.is_(True), Rubric.owner_id == current_user.id))
    return query.order_by(Rubric.title)


def get_rubric(rubric_id, edit=False):
    rubric = db.session.get(Rubric, rubric_id)
    if rubric is None:
        abort(404)
    mine = current_user.is_admin or rubric.owner_id == current_user.id
    if (edit and not mine) or (not edit and not (mine or rubric.shared)):
        abort(403)
    return rubric


@bp.route("/")
@staff_required
def index():
    rubrics = visible_rubrics().all()
    usage = {r.id: Question.query.filter_by(rubric_id=r.id).count() for r in rubrics}
    return render_template("rubrics/index.html", rubrics=rubrics, usage=usage)


def _read_form(form):
    """Returns (data, errors). data = {title, description, shared, levels: [(label, points)], criteria: [...]}."""
    errors = []
    title = form.get("title", "").strip()
    if not title:
        errors.append("Give the rubric a title.")
    levels = []
    for j in range(LEVEL_SLOTS):
        label = form.get(f"level_label_{j}", "").strip()[:60]
        points_raw = form.get(f"level_points_{j}", "").strip()
        if not label and not points_raw:
            continue
        points = parse_float(points_raw)
        if not label or points is None or points < 0:
            errors.append(f"Level {j + 1}: give it a name and a number of points (0 or more).")
            continue
        levels.append((j, label, points))
    if len(levels) < 2:
        errors.append("A rubric needs at least two performance levels.")
    if levels and max(p for _, _, p in levels) <= 0:
        errors.append("At least one level must be worth more than 0 points.")
    levels.sort(key=lambda lv: -lv[2])  # best first
    criteria = []
    for i in range(parse_int(form.get("rows"), 0) or 0):
        crit_title = form.get(f"crit_title_{i}", "").strip()[:200]
        if not crit_title:
            continue
        criteria.append(
            {
                "id": parse_int(form.get(f"crit_id_{i}")),
                "title": crit_title,
                "description": form.get(f"crit_desc_{i}", "").strip(),
                "standard_id": parse_int(form.get(f"crit_std_{i}")),
                "descriptors": {j: form.get(f"desc_{i}_{j}", "").strip()[:1000] for j, _, _ in levels},
            }
        )
    if not criteria:
        errors.append("Add at least one criterion (a row of the rubric).")
    return {
        "title": title[:200],
        "description": form.get("description", "").strip(),
        "shared": parse_bool(form.get("shared", "")),
        "levels": levels,
        "criteria": criteria,
    }, errors


def _form_rows(rubric, data=None):
    """What the editor shows: level slots and criteria rows (with two spare rows)."""
    if data is not None:
        levels = [{"label": label, "points": points} for _, label, points in data["levels"]]
        criteria = [
            {"id": c["id"] or "", "title": c["title"], "description": c["description"], "standard_id": c["standard_id"],
             "descriptors": [c["descriptors"].get(j, "") for j, _, _ in data["levels"]]}
            for c in data["criteria"]
        ]
    elif rubric is not None and rubric.criteria:
        first = rubric.criteria[0].get_levels()
        levels = [{"label": lv.get("label", ""), "points": lv.get("points", 0)} for lv in first]
        criteria = []
        for c in rubric.criteria:
            by_label = {lv.get("label"): lv.get("descriptor", "") for lv in c.get_levels()}
            criteria.append(
                {"id": c.id, "title": c.title, "description": c.description, "standard_id": c.standard_id,
                 "descriptors": [by_label.get(lv["label"], "") for lv in levels]}
            )
    else:
        levels = [{"label": label, "points": points} for label, points in DEFAULT_LEVELS]
        criteria = []
    levels += [{"label": "", "points": ""}] * (LEVEL_SLOTS - len(levels))
    blank = {"id": "", "title": "", "description": "", "standard_id": None, "descriptors": [""] * LEVEL_SLOTS}
    criteria += [blank, blank] if criteria else [blank, blank, blank]
    for c in criteria:
        c["descriptors"] = (list(c["descriptors"]) + [""] * LEVEL_SLOTS)[:LEVEL_SLOTS]
    return levels, criteria


def rescore_rubric(rubric):
    """After a rubric's points change, re-score every response scored with it (levels are kept by position)."""
    count = 0
    for question in Question.query.filter_by(rubric_id=rubric.id):
        for item in question.items:
            for response in item.responses:
                scores = response.get_rubric_scores()
                if not scores:
                    continue
                for criterion in rubric.criteria:
                    entry = scores.get(str(criterion.id))
                    levels = criterion.get_levels()
                    if entry and entry.get("level") is not None and entry["level"] < len(levels):
                        entry["points"] = float(levels[entry["level"]].get("points") or 0)
                response.set_rubric_scores(scores)
                points = rubric_points(question, scores)
                if points is not None and not item.credit_mode:
                    response.points_awarded = round(points * item.effective_points / question.points, 4) if question.points else 0.0
                    response.is_correct = response.points_awarded >= item.effective_points - 1e-9
                    response.needs_grading = False
                if response.attempt.status == "submitted":
                    recompute_attempt(response.attempt)
                    count += 1
    return count


@bp.route("/new", methods=["GET", "POST"])
@bp.route("/<int:rubric_id>/edit", methods=["GET", "POST"])
@staff_required
def edit(rubric_id=None):
    rubric = get_rubric(rubric_id, edit=True) if rubric_id else None
    standards = Standard.query.filter_by(active=True).order_by(Standard.code).all()
    if request.method == "POST":
        data, errors = _read_form(request.form)
        if errors:
            for e in errors:
                flash(e, "error")
            levels, criteria = _form_rows(rubric, data)
            return render_template("rubrics/form.html", rubric=rubric, data=data, levels=levels, criteria=criteria, standards=standards, slots=LEVEL_SLOTS)
        if rubric is None:
            rubric = Rubric(owner=current_user)
            db.session.add(rubric)
        rubric.title = data["title"]
        rubric.description = data["description"]
        rubric.shared = data["shared"]
        existing = {c.id: c for c in rubric.criteria}
        kept = []
        valid_standards = {s.id for s in Standard.query.with_entities(Standard.id)}
        for position, row in enumerate(data["criteria"]):
            criterion = existing.pop(row["id"], None) if row["id"] else None
            criterion = criterion or RubricCriterion()
            criterion.position = position
            criterion.title = row["title"]
            criterion.description = row["description"]
            criterion.standard_id = row["standard_id"] if row["standard_id"] in valid_standards else None
            criterion.set_levels([{"label": label, "points": points, "descriptor": row["descriptors"].get(j, "")} for j, label, points in data["levels"]])
            kept.append(criterion)
        rubric.criteria = kept
        db.session.flush()
        rescored = rescore_rubric(rubric)
        log_event("rubric.saved", f"#{rubric.id} {rubric.title}")
        db.session.commit()
        flash("Rubric saved." + (f" {rescored} attempt(s) scored with it were updated." if rescored else ""), "success")
        return redirect(url_for("rubrics.index"))
    levels, criteria = _form_rows(rubric)
    return render_template("rubrics/form.html", rubric=rubric, data=None, levels=levels, criteria=criteria, standards=standards, slots=LEVEL_SLOTS)


@bp.route("/<int:rubric_id>/duplicate", methods=["POST"])
@staff_required
def duplicate(rubric_id):
    source = get_rubric(rubric_id)
    copy = Rubric(owner=current_user, title=(source.title + " (copy)")[:200], description=source.description, shared=False)
    copy.criteria = [
        RubricCriterion(position=c.position, title=c.title, description=c.description, standard_id=c.standard_id, levels=c.levels)
        for c in source.criteria
    ]
    db.session.add(copy)
    log_event("rubric.duplicated", f"#{source.id}")
    db.session.commit()
    flash("Copy made. It is private to you until you share it.", "success")
    return redirect(url_for("rubrics.edit", rubric_id=copy.id))


@bp.route("/<int:rubric_id>/delete", methods=["POST"])
@staff_required
def delete(rubric_id):
    rubric = get_rubric(rubric_id, edit=True)
    if Question.query.filter_by(rubric_id=rubric.id).count():
        flash("Questions still use this rubric. Choose another rubric for them first (scores already given are kept either way).", "error")
        return redirect(url_for("rubrics.index"))
    log_event("rubric.deleted", f"#{rubric.id} {rubric.title}")
    db.session.delete(rubric)
    db.session.commit()
    flash("Rubric deleted.", "success")
    return redirect(url_for("rubrics.index"))


@bp.route("/<int:rubric_id>/print")
@staff_required
def print_rubric(rubric_id):
    """The rubric as a printable page (hand it out, or score on paper)."""
    return render_template("rubrics/print.html", rubric=get_rubric(rubric_id), sheets=None)


@bp.route("/sheets/<int:assessment_id>")
@staff_required
def score_sheets(assessment_id):
    """One printable rubric score sheet per student and rubric-scored question of an assessment."""
    assessment = db.session.get(Assessment, assessment_id)
    if assessment is None:
        abort(404)
    if not can_manage_course(assessment.course):
        abort(403)
    numbered = [(n, item) for n, item in enumerate(assessment.items, start=1) if item.question.rubric and item.question.rubric.criteria]
    if not numbered:
        flash("No question of this assessment is scored with a rubric.", "info")
        return redirect(url_for("assessments.detail", assessment_id=assessment.id))
    students = sorted(assessment.course.students, key=lambda u: u.sort_key)
    return render_template("rubrics/print.html", rubric=None, assessment=assessment, numbered=numbered, students=students, sheets=True)
