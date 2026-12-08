"""Course-level planning: student growth (SLO) plans, intervention/enrichment groups and trends.

Student growth: a teacher picks a pre-test and a post-test, sets each student a growth target
(from the pre-test score, by score band, or by hand) with a rationale, and submits the plan; an
administrator approves it or returns it with a comment. After the post-test the plan shows who
met their target, the share of students who did and the resulting teacher rating, and the
teacher adds a reflection.
"""
import json
from datetime import timezone

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user

from ..analytics import LEVEL_LABELS, course_mastery, level_for
from ..extensions import db
from ..grading import counted_attempts
from ..models import (
    GROUP_KINDS,
    GROWTH_METHODS,
    GROWTH_STATUSES,
    Assessment,
    Course,
    GrowthPlan,
    GrowthTarget,
    Standard,
    StudentGoal,
    StudentGroup,
    User,
    utcnow,
)
from ..utils import admin_required, csv_response, log_event, parse_float, parse_int, require_course_manager, safe_filename, staff_required

bp = Blueprint("growth", __name__, url_prefix="/courses")

# Teacher rating from the share of students who met their target (percent, lowest first match wins).
RATINGS = [(90.0, "Exceeds expectations"), (75.0, "Meets expectations"), (50.0, "Partially meets expectations"), (0.0, "Does not meet expectations")]


def _course(course_id):
    course = db.session.get(Course, course_id)
    if course is None:
        abort(404)
    require_course_manager(course)
    return course


def _plan(course, plan_id):
    plan = db.session.get(GrowthPlan, plan_id)
    if plan is None or plan.course_id != course.id:
        abort(404)
    return plan


def _scores(assessment):
    """{user_id: percent} of counted, fully graded attempts on an assessment."""
    if assessment is None:
        return {}
    return {uid: a.percent for uid, a in counted_attempts(assessment).items() if not a.needs_grading}


def rating_for(share):
    if share is None:
        return ""
    for low, label in RATINGS:
        if share >= low:
            return label
    return RATINGS[-1][1]


def compute_target(plan, pre):
    """A student's target from their pre-test percent under the plan's method (None: no rule)."""
    if pre is None:
        return None
    if plan.method == "points":
        return min(100.0, pre + plan.method_value)
    if plan.method == "gap":
        return min(100.0, pre + (100.0 - pre) * plan.method_value / 100.0)
    if plan.method == "bands":
        for low, high, target in plan.get_bands():
            if low <= pre <= high:
                return float(target)
    return None


def plan_rows(plan):
    """Per student: pre, target, post, met. Plus the summary."""
    pre = _scores(plan.pre_assessment)
    post = _scores(plan.post_assessment)
    targets = {t.user_id: t for t in plan.targets}
    rows = []
    for student in sorted(plan.course.students, key=lambda u: u.sort_key):
        target = targets.get(student.id)
        value = target.target if target else None
        after = post.get(student.id)
        rows.append(
            {
                "user": student,
                "pre": pre.get(student.id),
                "target": value,
                "manual": bool(target and target.manual),
                "post": after,
                "met": None if value is None or after is None else after + 1e-9 >= value,
                "growth": None if after is None or pre.get(student.id) is None else after - pre[student.id],
            }
        )
    judged = [r for r in rows if r["met"] is not None]
    share = 100.0 * sum(1 for r in judged if r["met"]) / len(judged) if judged else None
    return rows, {"judged": len(judged), "met": sum(1 for r in judged if r["met"]), "share": share, "rating": rating_for(share),
                  "with_target": sum(1 for r in rows if r["target"] is not None)}


# --------------------------------------------------------------------------- growth plans


@bp.route("/<int:course_id>/growth")
@staff_required
def plans(course_id):
    course = _course(course_id)
    items = GrowthPlan.query.filter_by(course_id=course.id).order_by(GrowthPlan.created_at.desc()).all()
    summaries = {p.id: plan_rows(p)[1] for p in items}
    return render_template("growth/plans.html", course=course, plans=items, summaries=summaries, statuses=GROWTH_STATUSES)


def _read_bands(text):
    bands, problems = [], []
    for line in (text or "").splitlines():
        parts = line.replace(",", " ").replace("-", " ").replace("%", " ").replace("→", " ").replace(">", " ").split()
        if not parts:
            continue
        values = [parse_float(p) for p in parts]
        if len(values) != 3 or any(v is None or not 0 <= v <= 100 for v in values) or values[0] > values[1]:
            problems.append(f"Band “{line.strip()}”: write the lowest pre-test score, the highest and the target, e.g. “0 40 60”.")
            continue
        bands.append(values)
    return bands, problems


@bp.route("/<int:course_id>/growth/new", methods=["GET", "POST"])
@bp.route("/<int:course_id>/growth/<int:plan_id>", methods=["GET", "POST"])
@staff_required
def plan(course_id, plan_id=None):
    course = _course(course_id)
    plan = _plan(course, plan_id) if plan_id else None
    assessments = [a for a in course.assessments if a.status != "draft" or a.id in ((plan.pre_assessment_id, plan.post_assessment_id) if plan else ())]
    assessments += [a for a in course.assessments if a.status == "draft" and a not in assessments]
    if request.method == "POST":
        action = request.form.get("action", "save")
        if plan is None:
            plan = GrowthPlan(course=course, owner=current_user, title="Growth plan", status="draft", method="gap", method_value=50.0, bands="[]")
            db.session.add(plan)
        if action == "reflect":
            plan.reflection = request.form.get("reflection", "").strip()[:10000]
            log_event("growth.reflection", f"plan #{plan.id}")
            db.session.commit()
            flash("Reflection saved.", "success")
            return redirect(url_for("growth.plan", course_id=course.id, plan_id=plan.id))
        if not plan.editable:
            flash("This plan has been submitted. It can be changed again if an administrator returns it.", "error")
            return redirect(url_for("growth.plan", course_id=course.id, plan_id=plan.id))
        problems = []
        plan.title = (request.form.get("title") or "").strip()[:200] or "Growth plan"
        ids = {a.id for a in course.assessments}
        pre_id, post_id = parse_int(request.form.get("pre_assessment_id")), parse_int(request.form.get("post_assessment_id"))
        plan.pre_assessment_id = pre_id if pre_id in ids else None
        plan.post_assessment_id = post_id if post_id in ids else None
        if plan.pre_assessment_id and plan.pre_assessment_id == plan.post_assessment_id:
            problems.append("The pre-test and the post-test must be different assessments.")
        method = request.form.get("method", "gap")
        plan.method = method if method in GROWTH_METHODS else "gap"
        value = parse_float(request.form.get("method_value"), 50.0)
        if value is None or not 0 <= value <= 100:
            problems.append("The growth amount must be between 0 and 100.")
        else:
            plan.method_value = value
        bands, band_problems = _read_bands(request.form.get("bands", ""))
        problems += band_problems
        plan.bands = json.dumps(bands)
        if plan.method == "bands" and not bands:
            problems.append("Add at least one score band.")
        plan.rationale = request.form.get("rationale", "").strip()[:10000]
        db.session.flush()
        # targets: computed for every student whose target wasn't set by hand; hand-typed values win
        pre = _scores(plan.pre_assessment)
        existing = {t.user_id: t for t in plan.targets}
        for student in course.students:
            typed = request.form.get(f"target_{student.id}", "").strip()
            target = existing.get(student.id)
            if typed:
                number = parse_float(typed)
                if number is None or not 0 <= number <= 100:
                    problems.append(f"Target for {student.display_name}: a percentage from 0 to 100.")
                    continue
                if target is None or abs(target.target - number) > 1e-9:
                    computed = compute_target(plan, pre.get(student.id))
                    manual = computed is None or abs(computed - number) > 1e-9
                    if target is None:
                        target = GrowthTarget(plan=plan, user_id=student.id, target=number, manual=manual)
                        db.session.add(target)
                    target.target, target.manual = number, manual
                continue
            if target is not None and target.manual and request.form.get("recalculate") != "1":
                continue
            computed = compute_target(plan, pre.get(student.id))
            if computed is None:
                if target is not None and not target.manual:
                    db.session.delete(target)
                continue
            if target is None:
                db.session.add(GrowthTarget(plan=plan, user_id=student.id, target=round(computed, 1), manual=False))
            else:
                target.target, target.manual = round(computed, 1), False
        if request.form.get("recalculate") == "1":
            for target in plan.targets:
                computed = compute_target(plan, pre.get(target.user_id))
                if computed is not None:
                    target.target, target.manual = round(computed, 1), False
        if problems:
            db.session.rollback()
            for problem in problems:
                flash(problem, "error")
            return redirect(url_for("growth.plan", course_id=course.id, plan_id=plan_id) if plan_id else url_for("growth.plan", course_id=course.id))
        if action == "submit":
            if not plan.pre_assessment_id or not plan.post_assessment_id or not plan.targets:
                db.session.commit()
                flash("Choose a pre-test and a post-test and set targets before submitting the plan.", "error")
                return redirect(url_for("growth.plan", course_id=course.id, plan_id=plan.id))
            plan.status = "submitted"
            log_event("growth.submitted", f"plan #{plan.id} {course.code}")
            flash("Plan submitted for approval.", "success")
        else:
            log_event("growth.saved", f"plan #{plan.id} {course.code}")
            flash("Plan saved.", "success")
        db.session.commit()
        return redirect(url_for("growth.plan", course_id=course.id, plan_id=plan.id))
    rows, summary = plan_rows(plan) if plan else ([], {})
    pre = _scores(plan.pre_assessment) if plan else {}
    return render_template(
        "growth/plan.html", course=course, plan=plan, assessments=assessments, rows=rows, summary=summary,
        methods=GROWTH_METHODS, statuses=GROWTH_STATUSES, ratings=RATINGS,
        computed={r["user"].id: compute_target(plan, pre.get(r["user"].id)) for r in rows} if plan else {},
    )


@bp.route("/<int:course_id>/growth/<int:plan_id>/delete", methods=["POST"])
@staff_required
def delete_plan(course_id, plan_id):
    course = _course(course_id)
    plan = _plan(course, plan_id)
    if plan.status == "approved" and not current_user.is_admin:
        flash("An approved plan can only be deleted by an administrator.", "error")
        return redirect(url_for("growth.plan", course_id=course.id, plan_id=plan.id))
    log_event("growth.deleted", f"plan #{plan.id} {course.code}")
    db.session.delete(plan)
    db.session.commit()
    flash("Plan deleted.", "success")
    return redirect(url_for("growth.plans", course_id=course.id))


@bp.route("/growth/review", methods=["GET", "POST"])
@admin_required
def review():
    """Administrators: every plan waiting for approval, and the teacher proficiency report."""
    if request.method == "POST":
        plan = db.session.get(GrowthPlan, parse_int(request.form.get("plan_id"), 0)) or abort(404)
        decision = request.form.get("decision")
        if decision not in ("approved", "returned"):
            abort(400)
        plan.status = decision
        plan.reviewer = current_user
        plan.reviewed_at = utcnow()
        plan.review_comment = request.form.get("comment", "").strip()[:5000]
        log_event(f"growth.{decision}", f"plan #{plan.id}")
        db.session.commit()
        flash("Plan approved." if decision == "approved" else "Plan returned to the teacher with your comment.", "success")
        return redirect(url_for("growth.review"))
    every = GrowthPlan.query.order_by(GrowthPlan.updated_at.desc()).all()
    summaries = {p.id: plan_rows(p)[1] for p in every}
    teachers = {}
    for p in every:
        if p.status != "approved" or p.owner is None:
            continue
        entry = teachers.setdefault(p.owner.id, {"teacher": p.owner, "plans": 0, "judged": 0, "met": 0})
        entry["plans"] += 1
        entry["judged"] += summaries[p.id]["judged"]
        entry["met"] += summaries[p.id]["met"]
    for entry in teachers.values():
        entry["share"] = 100.0 * entry["met"] / entry["judged"] if entry["judged"] else None
        entry["rating"] = rating_for(entry["share"])
    if request.args.get("format") == "csv":
        return csv_response(
            "teacher_growth_report.csv",
            ["teacher", "approved plans", "students with results", "met target", "share met (%)", "rating"],
            [[e["teacher"].display_name, e["plans"], e["judged"], e["met"], "" if e["share"] is None else f"{e['share']:.1f}", e["rating"]]
             for e in sorted(teachers.values(), key=lambda e: e["teacher"].sort_key)],
        )
    return render_template("growth/review.html", plans=every, summaries=summaries, teachers=sorted(teachers.values(), key=lambda e: e["teacher"].sort_key),
                           statuses=GROWTH_STATUSES, ratings=RATINGS)


# --------------------------------------------------------------------------- intervention / enrichment groups


@bp.route("/<int:course_id>/groups", methods=["GET", "POST"])
@staff_required
def groups(course_id):
    course = _course(course_id)
    standards, per_user = course_mastery(course)
    if request.method == "POST":
        name = request.form.get("name", "").strip()[:120]
        kind = request.form.get("kind", "intervention")
        standard_id = parse_int(request.form.get("standard_id"))
        member_ids = {parse_int(x) for x in request.form.getlist("members")}
        students = [s for s in course.students if s.id in member_ids]
        if not name:
            flash("Give the group a name.", "error")
        elif not students:
            flash("Choose at least one student.", "error")
        else:
            group = StudentGroup(course=course, name=name, kind=kind if kind in GROUP_KINDS else "other",
                                 standard_id=standard_id if standard_id in {s.id for s in standards} else None,
                                 notes=request.form.get("notes", "").strip()[:5000], created_by=current_user, members=students)
            db.session.add(group)
            log_event("group.created", f"{course.code}: {name} ({len(students)} students)")
            db.session.commit()
            flash(f"Group “{name}” created with {len(students)} student(s).", "success")
            return redirect(url_for("growth.group", course_id=course.id, group_id=group.id))
    # suggestions: who is below "approaching" (intervention) or at "mastered" (enrichment) per standard
    suggest_std = db.session.get(Standard, parse_int(request.args.get("standard"), 0)) if request.args.get("standard") else None
    suggest_kind = request.args.get("kind", "intervention")
    suggested = set()
    if suggest_std is not None:
        for student in course.students:
            stats = per_user.get(student.id, {}).get(suggest_std.id)
            level = stats["level"] if stats else "none"
            if (suggest_kind == "enrichment" and level == "mastered") or (suggest_kind != "enrichment" and level in ("not-yet", "approaching")):
                suggested.add(student.id)
    existing = StudentGroup.query.filter_by(course_id=course.id).order_by(StudentGroup.created_at.desc()).all()
    return render_template(
        "growth/groups.html", course=course, groups=existing, standards=standards, per_user=per_user, kinds=GROUP_KINDS,
        suggest_std=suggest_std, suggest_kind=suggest_kind, suggested=suggested, students=sorted(course.students, key=lambda u: u.sort_key),
        level_labels=LEVEL_LABELS,
    )


def _group(course, group_id):
    group = db.session.get(StudentGroup, group_id)
    if group is None or group.course_id != course.id:
        abort(404)
    return group


def _standard_percent(attempt, standard_id):
    """A student's percent on one standard within one attempt (None: no evidence on it)."""
    from ..analytics import _accumulate

    totals = {}
    _accumulate(totals, attempt)
    earned, possible, _ = totals.get(standard_id, (0, 0, 0))
    return 100.0 * earned / possible if possible else None


@bp.route("/<int:course_id>/groups/<int:group_id>", methods=["GET", "POST"])
@staff_required
def group(course_id, group_id):
    course = _course(course_id)
    group = _group(course, group_id)
    if request.method == "POST":
        action = request.form.get("action")
        if action == "delete":
            log_event("group.deleted", f"{course.code}: {group.name}")
            db.session.delete(group)
            db.session.commit()
            flash("Group deleted.", "success")
            return redirect(url_for("growth.groups", course_id=course.id))
        member_ids = {parse_int(x) for x in request.form.getlist("members")}
        group.members = [s for s in course.students if s.id in member_ids]
        group.notes = request.form.get("notes", "").strip()[:5000]
        group.name = request.form.get("name", group.name).strip()[:120] or group.name
        log_event("group.updated", f"{course.code}: {group.name}")
        db.session.commit()
        flash("Group saved.", "success")
        return redirect(url_for("growth.group", course_id=course.id, group_id=group.id))
    assessments = sorted((a for a in course.assessments if a.status != "draft"), key=lambda a: (a.closes_at or a.opens_at or a.created_at))
    counted = {a.id: counted_attempts(a) for a in assessments}
    rows = []
    for member in sorted(group.members, key=lambda u: u.sort_key):
        cells = []
        for a in assessments:
            attempt = counted[a.id].get(member.id)
            if attempt is None:
                cells.append(None)
            elif group.standard_id:
                cells.append(_standard_percent(attempt, group.standard_id))
            else:
                cells.append(attempt.percent)
        rows.append({"user": member, "cells": cells, "slope": _slope([c for c in cells if c is not None])})
    return render_template("growth/group.html", course=course, group=group, assessments=assessments, rows=rows,
                           students=sorted(course.students, key=lambda u: u.sort_key), kinds=GROUP_KINDS, level_for=level_for)


# --------------------------------------------------------------------------- trends


def _slope(values):
    """Least-squares change per assessment, in percentage points (None with fewer than 2 values)."""
    n = len(values)
    if n < 2:
        return None
    mean_x, mean_y = (n - 1) / 2, sum(values) / n
    denominator = sum((x - mean_x) ** 2 for x in range(n))
    return sum((x - mean_x) * (y - mean_y) for x, y in enumerate(values)) / denominator if denominator else None


TREND_STEP = 3.0  # points per assessment that count as a real rise or fall


@bp.route("/<int:course_id>/trends")
@staff_required
def trends(course_id):
    """Each student's scores across the course's assessments in order, and whether they are rising or falling."""
    course = _course(course_id)
    assessments = sorted((a for a in course.assessments if a.status != "draft"), key=lambda a: (a.closes_at or a.opens_at or a.created_at, a.id))
    counted = {a.id: counted_attempts(a) for a in assessments}
    rows = []
    for student in sorted(course.students, key=lambda u: u.sort_key):
        cells = [counted[a.id][student.id].percent if student.id in counted[a.id] else None for a in assessments]
        values = [c for c in cells if c is not None]
        slope = _slope(values)
        trend = "none" if slope is None else ("up" if slope >= TREND_STEP else ("down" if slope <= -TREND_STEP else "flat"))
        rows.append({"user": student, "cells": cells, "slope": slope, "trend": trend, "last": values[-1] if values else None})
    show = request.args.get("show", "all")
    if show in ("up", "down", "flat"):
        rows = [r for r in rows if r["trend"] == show]
    if request.args.get("format") == "csv":
        return csv_response(
            f"{safe_filename(course.code)}_trends.csv",
            ["username", "full_name"] + [a.title for a in assessments] + ["change per test (points)", "trend"],
            [[r["user"].username, r["user"].full_name] + ["" if c is None else f"{c:.1f}" for c in r["cells"]]
             + ["" if r["slope"] is None else f"{r['slope']:.1f}", r["trend"]] for r in rows],
        )
    counts = {k: sum(1 for r in rows if r["trend"] == k) for k in ("up", "flat", "down", "none")}
    goals = {}
    for goal in StudentGoal.query.filter_by(course_id=course.id):
        goals.setdefault(goal.user_id, []).append(goal)
    return render_template("growth/trends.html", course=course, assessments=assessments, rows=rows, show=show, counts=counts,
                           step=TREND_STEP, goals=goals)
