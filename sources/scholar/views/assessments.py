import re
import secrets

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from werkzeug.security import generate_password_hash

from ..analytics import assessment_insights, item_analysis, score_summary
from ..extensions import db
from ..grading import (
    counted_attempts,
    enforce_deadlines,
    finalize_attempt,
    grade_response,
    recompute_attempt,
    regrade_assessment,
    rubric_points,
    save_answer,
    start_attempt,
)
from ..models import (
    HAND_SCORED_ON_PAPER,
    IDENTITY_CHECKS,
    QTYPES,
    SHOW_RESULTS,
    Assessment,
    AssessmentItem,
    Attempt,
    Course,
    Question,
    Response,
    Standard,
    User,
    utcnow,
)
from ..utils import (
    can_manage_course,
    csv_response,
    fmt_num,
    format_dt,
    grade_scale,
    letter_for,
    log_event,
    parse_bool,
    parse_float,
    parse_int,
    parse_local_datetime,
    read_csv_upload,
    require_course_manager,
    safe_filename,
    staff_required,
)
from ..lockdown import hash_quit_password
from .. import pdftest
from ..security import ensure_code, generate_code, normalize_code, parse_networks, validate_custom_code
from .questions import visible_questions_query

bp = Blueprint("assessments", __name__, url_prefix="/assessments")


def get_assessment(assessment_id):
    assessment = db.session.get(Assessment, assessment_id)
    if assessment is None:
        abort(404)
    require_course_manager(assessment.course)
    return assessment


def get_attempt(assessment, attempt_id):
    attempt = db.session.get(Attempt, attempt_id)
    if attempt is None or attempt.assessment_id != assessment.id:
        abort(404)
    return attempt


def _normalize_positions(assessment):
    for idx, item in enumerate(sorted(assessment.items, key=lambda i: (i.position, i.id)), start=1):
        item.position = idx


# --------------------------------------------------------------------------- create / settings


def _apply_settings(assessment, form):
    errors = []
    title = form.get("title", "").strip()
    if not title:
        errors.append("A title is required.")
    opens_at = parse_local_datetime(form.get("opens_at"))
    closes_at = parse_local_datetime(form.get("closes_at"))
    if opens_at and closes_at and closes_at <= opens_at:
        errors.append("The closing time must be after the opening time.")
    time_limit = parse_int(form.get("time_limit_minutes"))
    if time_limit is not None and time_limit <= 0:
        time_limit = None
    max_attempts = parse_int(form.get("max_attempts"), 1)
    if max_attempts is None or max_attempts < 0:
        errors.append("Attempts allowed must be 0 (unlimited) or more.")
    show_results = form.get("show_results", "immediately")
    if show_results not in SHOW_RESULTS:
        errors.append("Invalid results policy.")
    # test-taking security
    code = None
    if form.get("access_code", "").strip():
        code, error = validate_custom_code(form.get("access_code"), assessment)
        if error:
            errors.append(error)
    identity_check = form.get("identity_check", "confirm")
    if identity_check not in IDENTITY_CHECKS:
        errors.append("Choose how students prove who they are.")
    max_focus_losses = parse_int(form.get("max_focus_losses")) if form.get("max_focus_losses", "").strip() else None
    if max_focus_losses is not None and not 1 <= max_focus_losses <= 50:
        errors.append("Pausing after leaving the test needs a number from 1 to 50, or leave it empty.")
    late_start = parse_int(form.get("late_start_minutes")) if form.get("late_start_minutes", "").strip() else None
    if late_start is not None and late_start <= 0:
        errors.append("The late-start limit must be at least 1 minute, or leave it empty.")
    if late_start is not None and opens_at is None:
        errors.append("A late-start limit counts from the opening time: set when the test opens.")
    networks_text = "\n".join(line.strip() for line in form.get("allowed_networks", "").splitlines() if line.strip())[:4000]
    errors.extend(parse_networks(networks_text)[1])
    # lockdown browser and Pear-style rules
    lockdown_browser = form.get("lockdown_browser", "")
    if lockdown_browser not in ("", "seb"):
        errors.append("Choose a lockdown browser option.")
    seb_keys_text = "\n".join(line.strip() for line in form.get("seb_extra_keys", "").splitlines() if line.strip())[:8000]
    for line in seb_keys_text.splitlines():
        value = line.split("#", 1)[0].strip()
        if value and not re.fullmatch(r"[0-9a-fA-F]{64}", value):
            errors.append(f"“{value[:20]}…” is not a Safe Exam Browser key (64 hexadecimal characters).")
    quit_password = form.get("seb_quit_password", "")
    if quit_password and len(quit_password) < 8:
        errors.append("The Safe Exam Browser quit password needs at least 8 characters: it is stored in the settings file students download.")
    password_mode = form.get("access_password_mode", "")
    if password_mode not in ("", "static", "rotating"):
        errors.append("Choose a password option.")
    static_password = form.get("access_password", "").strip()[:60]
    if password_mode == "static" and len(normalize_code(static_password)) < 4:
        errors.append("The test password needs at least 4 letters or digits.")
    rotation = parse_int(form.get("password_rotation_minutes"), 5)
    if rotation is None or not 1 <= rotation <= 60:
        errors.append("A rotating password changes every 1 to 60 minutes.")
    bypass = form.get("bypass_password", "")
    if bypass and len(bypass) < 8:
        errors.append("The proctor override password needs at least 8 characters.")
    grace = parse_int(form.get("focus_grace_seconds"), 0) if form.get("focus_grace_seconds", "").strip() else 0
    if grace is None or not 0 <= grace <= 60:
        errors.append("Ignoring short absences takes 0 to 60 seconds.")
    # retakes
    retake_mode = form.get("retake_mode", "")
    if retake_mode not in ("", "practice", "counts"):
        errors.append("Choose how retakes count.")
    retake_opens = parse_local_datetime(form.get("retake_opens_at"))
    retake_closes = parse_local_datetime(form.get("retake_closes_at"))
    if retake_opens and retake_closes and retake_closes <= retake_opens:
        errors.append("Retakes must close after they open.")
    retake_max = parse_int(form.get("retake_max_attempts"), 1) if form.get("retake_max_attempts", "").strip() else 1
    if retake_max is None or not 0 <= retake_max <= 20:
        errors.append("Retakes allowed must be 0 (unlimited) to 20.")
    if errors:
        return errors
    assessment.title = title[:200]
    assessment.instructions = form.get("instructions", "").strip()
    assessment.opens_at = opens_at
    assessment.closes_at = closes_at
    assessment.time_limit_minutes = time_limit
    assessment.max_attempts = max_attempts
    assessment.shuffle_questions = parse_bool(form.get("shuffle_questions", ""))
    assessment.shuffle_choices = parse_bool(form.get("shuffle_choices", ""))
    assessment.show_results = show_results
    assessment.show_correct_answers = parse_bool(form.get("show_correct_answers", ""))
    assessment.allow_online = parse_bool(form.get("allow_online", ""))
    if code:
        assessment.access_code = code
    else:
        ensure_code(assessment)
    assessment.identity_check = identity_check
    assessment.require_approval = parse_bool(form.get("require_approval", ""))
    assessment.lock_to_device = parse_bool(form.get("lock_to_device", ""))
    assessment.require_fullscreen = parse_bool(form.get("require_fullscreen", ""))
    assessment.block_copy_paste = parse_bool(form.get("block_copy_paste", ""))
    assessment.watermark = parse_bool(form.get("watermark", ""))
    assessment.no_writing_aids = parse_bool(form.get("no_writing_aids", ""))
    assessment.block_split_screen = parse_bool(form.get("block_split_screen", ""))
    assessment.pause_on_network_change = parse_bool(form.get("pause_on_network_change", ""))
    assessment.max_focus_losses = max_focus_losses
    assessment.late_start_minutes = late_start
    assessment.allowed_networks = networks_text
    assessment.lockdown_browser = lockdown_browser
    assessment.seb_extra_keys = seb_keys_text
    assessment.seb_only_listed_keys = parse_bool(form.get("seb_only_listed_keys", "")) and bool(seb_keys_text.strip())
    if quit_password:
        assessment.seb_quit_password_hash = hash_quit_password(quit_password)
        assessment.seb_quit_password_generated = ""
    elif parse_bool(form.get("clear_seb_quit_password", "")):
        assessment.seb_quit_password_hash = ""
        assessment.seb_quit_password_generated = ""
    if lockdown_browser == "seb" and not assessment.seb_quit_password_hash:
        # Without a quit password SEB for iPad doesn't lock the device into assessment mode:
        # always have one, and show it to proctors.
        generated = "".join(secrets.choice("ABCDEFGHJKMNPQRSTUVWXYZ23456789") for _ in range(10))
        assessment.seb_quit_password_hash = hash_quit_password(generated)
        assessment.seb_quit_password_generated = generated
    assessment.access_password_mode = password_mode
    assessment.access_password = static_password if password_mode == "static" else assessment.access_password or ""
    assessment.password_rotation_minutes = rotation
    if not assessment.password_secret:
        assessment.password_secret = secrets.token_hex(32)
    if bypass:
        assessment.bypass_password_hash = generate_password_hash(bypass)
    elif parse_bool(form.get("clear_bypass_password", "")):
        assessment.bypass_password_hash = ""
    assessment.one_sitting = parse_bool(form.get("one_sitting", ""))
    assessment.sequential = parse_bool(form.get("sequential", ""))
    if assessment.pdf is not None:  # questions and answers keep the PDF's order and letters
        assessment.shuffle_questions = assessment.shuffle_choices = assessment.sequential = False
    assessment.focus_grace_seconds = grace
    assessment.clock_stops_when_paused = parse_bool(form.get("clock_stops_when_paused", ""))
    assessment.retake_mode = retake_mode
    assessment.retake_opens_at = retake_opens
    assessment.retake_closes_at = retake_closes
    assessment.retake_max_attempts = retake_max
    assessment.retake_prefill = parse_bool(form.get("retake_prefill", ""))
    assessment.retake_show_correct = parse_bool(form.get("retake_show_correct", ""))
    return []


@bp.route("/new", methods=["GET", "POST"])
@staff_required
def new():
    course = db.session.get(Course, parse_int(request.values.get("course_id"), 0))
    if course is None:
        abort(404)
    require_course_manager(course)
    if request.method == "POST":
        assessment = Assessment()
        errors = _apply_settings(assessment, request.form)
        if errors:
            for e in errors:
                flash(e, "error")
            return render_template("assessments/settings.html", assessment=None, course=course, form=request.form)
        assessment.course = course
        assessment.owner = current_user
        db.session.add(assessment)
        log_event("assessment.created", f"{course.code}: {assessment.title}")
        db.session.commit()
        flash("Assessment created. Now add questions.", "success")
        return redirect(url_for("assessments.detail", assessment_id=assessment.id))
    defaults = {
        "max_attempts": "1",
        "show_results": "immediately",
        "allow_online": "1",
        "identity_check": "confirm",
        "lock_to_device": "1",
        "block_copy_paste": "1",
        "watermark": "1",
        "block_split_screen": "1",
        "password_rotation_minutes": "5",
        "focus_grace_seconds": "0",
        "retake_max_attempts": "1",
        "retake_prefill": "1",
    }
    return render_template("assessments/settings.html", assessment=None, course=course, form=defaults)


@bp.route("/<int:assessment_id>/settings", methods=["GET", "POST"])
@staff_required
def settings(assessment_id):
    assessment = get_assessment(assessment_id)
    if request.method == "POST":
        errors = _apply_settings(assessment, request.form)
        if errors:
            db.session.rollback()
            for e in errors:
                flash(e, "error")
            return render_template("assessments/settings.html", assessment=assessment, course=assessment.course, form=request.form)
        log_event("assessment.settings", f"#{assessment.id}")
        db.session.commit()
        flash("Settings saved.", "success")
        return redirect(url_for("assessments.detail", assessment_id=assessment.id))
    return render_template("assessments/settings.html", assessment=assessment, course=assessment.course, form=None)


# --------------------------------------------------------------------------- builder


@bp.route("/<int:assessment_id>")
@staff_required
def detail(assessment_id):
    assessment = get_assessment(assessment_id)
    enforce_deadlines([a for a in assessment.attempts if a.status == "in_progress"])
    in_assessment = {item.question_id for item in assessment.items}
    bank = None
    filters = {
        "q": request.args.get("q", "").strip(),
        "type": request.args.get("type", ""),
        "standard": parse_int(request.args.get("standard")),
    }
    if request.args.get("bank") and not assessment.is_locked:
        query = visible_questions_query().filter(Question.archived.is_(False))
        if filters["q"]:
            like = f"%{filters['q'].lower()}%"
            query = query.filter(db.or_(db.func.lower(Question.stem).like(like), db.func.lower(Question.topic).like(like)))
        if filters["type"] in QTYPES:
            query = query.filter(Question.qtype == filters["type"])
        if filters["standard"]:
            query = query.filter(Question.standards.any(Standard.id == filters["standard"]))
        bank = [q for q in query.order_by(Question.updated_at.desc()).limit(200) if q.id not in in_assessment]
    standards = Standard.query.order_by(Standard.code).all()
    coverage = {}
    for item in assessment.items:
        for std in item.question.standards:
            entry = coverage.setdefault(std.id, {"standard": std, "items": 0, "points": 0.0})
            entry["items"] += 1
            entry["points"] += item.effective_points
    other_courses = [c for c in Course.query.filter_by(archived=False).order_by(Course.code) if can_manage_course(c)]
    return render_template(
        "assessments/detail.html",
        assessment=assessment,
        pdf_rows=pdftest.key_rows(assessment) if assessment.pdf is not None else None,
        pdf_types=pdftest.KEY_TYPES,
        bank=bank,
        filters=filters,
        standards=standards,
        coverage=sorted(coverage.values(), key=lambda e: e["standard"].code),
        other_courses=other_courses,
        counts={
            "submitted": sum(1 for a in assessment.attempts if a.status == "submitted"),
            "in_progress": sum(1 for a in assessment.attempts if a.status == "in_progress"),
            "to_grade": sum(1 for a in assessment.attempts if a.needs_grading and a.status == "submitted"),
        },
    )


@bp.route("/<int:assessment_id>/items/add", methods=["POST"])
@staff_required
def add_items(assessment_id):
    assessment = get_assessment(assessment_id)
    if assessment.pdf is not None:
        flash("This test comes from a PDF: its questions are the numbered questions in the PDF. Use the answer key page.", "error")
        return redirect(url_for("pdftests.key", assessment_id=assessment.id))
    if assessment.is_locked:
        flash("Students have already started this assessment; its questions can no longer change.", "error")
        return redirect(url_for("assessments.detail", assessment_id=assessment.id))
    existing = {item.question_id for item in assessment.items}
    position = max([i.position for i in assessment.items], default=0)
    added = 0
    allowed = {q.id for q in visible_questions_query().filter(Question.id.in_([parse_int(x) for x in request.form.getlist("question_ids")]))}
    for qid in request.form.getlist("question_ids"):
        qid = parse_int(qid)
        if qid in allowed and qid not in existing:
            position += 1
            db.session.add(AssessmentItem(assessment=assessment, question_id=qid, position=position))
            existing.add(qid)
            added += 1
    db.session.commit()
    flash(f"{added} question(s) added.", "success")
    return redirect(url_for("assessments.detail", assessment_id=assessment.id))


@bp.route("/<int:assessment_id>/items/<int:item_id>/<action>", methods=["POST"])
@staff_required
def item_action(assessment_id, item_id, action):
    assessment = get_assessment(assessment_id)
    item = db.session.get(AssessmentItem, item_id)
    if item is None or item.assessment_id != assessment.id:
        abort(404)
    if assessment.pdf is not None:
        flash("Points and the question list of a PDF test are set on the answer key page.", "error")
        return redirect(url_for("pdftests.key", assessment_id=assessment.id))
    if action == "points":
        value = request.form.get("points", "").strip()
        points = parse_float(value) if value else None
        if points is not None and points <= 0:
            flash("Points must be positive.", "error")
        else:
            item.points = points
            db.session.flush()
            regraded = regrade_assessment(assessment)
            db.session.commit()
            flash("Points updated." + (f" {regraded} attempt(s) re-scored." if regraded else ""), "success")
        return redirect(url_for("assessments.detail", assessment_id=assessment.id))
    if assessment.is_locked:
        flash("Students have already started this assessment; question order and membership are locked.", "error")
        return redirect(url_for("assessments.detail", assessment_id=assessment.id))
    _normalize_positions(assessment)
    items = sorted(assessment.items, key=lambda i: i.position)
    idx = items.index(item)
    if action == "remove":
        db.session.delete(item)
        assessment.items.remove(item)
        _normalize_positions(assessment)
    elif action == "up" and idx > 0:
        items[idx - 1].position, item.position = item.position, items[idx - 1].position
    elif action == "down" and idx < len(items) - 1:
        items[idx + 1].position, item.position = item.position, items[idx + 1].position
    db.session.commit()
    return redirect(url_for("assessments.detail", assessment_id=assessment.id) + "#items")


@bp.route("/<int:assessment_id>/status", methods=["POST"])
@staff_required
def change_status(assessment_id):
    assessment = get_assessment(assessment_id)
    action = request.form.get("action")
    if action == "publish":
        if not assessment.items:
            flash("Add at least one question before publishing.", "error")
        else:
            assessment.status = "published"
            flash("Assessment published. Students can take it during its availability window.", "success")
    elif action == "unpublish":
        if assessment.attempts:
            flash("Students have already started; close the assessment instead.", "error")
        else:
            assessment.status = "draft"
            flash("Assessment moved back to draft.", "success")
    elif action == "close":
        assessment.status = "closed"
        db.session.flush()
        enforce_deadlines([a for a in assessment.attempts if a.status == "in_progress"])
        flash("Assessment closed. Any in-progress attempts were submitted.", "success")
    elif action == "reopen":
        assessment.status = "published"
        if assessment.closes_at and assessment.closes_at <= utcnow():
            flash("Reopened — note that the closing date has passed; edit the settings to extend it.", "info")
        else:
            flash("Assessment reopened.", "success")
    elif action == "release":
        assessment.results_released = not assessment.results_released
        flash("Results are now " + ("visible" if assessment.results_released else "hidden") + " to students.", "success")
    else:
        abort(400)
    log_event(f"assessment.{action}", f"#{assessment.id}")
    db.session.commit()
    return redirect(request.form.get("next") or url_for("assessments.detail", assessment_id=assessment.id))


@bp.route("/<int:assessment_id>/duplicate", methods=["POST"])
@staff_required
def duplicate(assessment_id):
    source = get_assessment(assessment_id)
    course = db.session.get(Course, parse_int(request.form.get("course_id"), source.course_id)) or source.course
    require_course_manager(course)
    copy = Assessment(
        title=(source.title + " (copy)")[:200] if course.id == source.course_id else source.title,
        instructions=source.instructions,
        time_limit_minutes=source.time_limit_minutes,
        max_attempts=source.max_attempts,
        shuffle_questions=source.shuffle_questions,
        shuffle_choices=source.shuffle_choices,
        show_results=source.show_results,
        show_correct_answers=source.show_correct_answers,
        allow_online=source.allow_online,
        identity_check=source.identity_check,
        require_approval=source.require_approval,
        lock_to_device=source.lock_to_device,
        require_fullscreen=source.require_fullscreen,
        block_copy_paste=source.block_copy_paste,
        max_focus_losses=source.max_focus_losses,
        allowed_networks=source.allowed_networks,
        watermark=source.watermark,
        no_writing_aids=source.no_writing_aids,
        block_split_screen=source.block_split_screen,
        pause_on_network_change=source.pause_on_network_change,
        access_code=generate_code(),
        lockdown_browser=source.lockdown_browser,
        seb_quit_password_hash=source.seb_quit_password_hash,
        seb_quit_password_generated=source.seb_quit_password_generated,
        seb_extra_keys=source.seb_extra_keys,
        seb_only_listed_keys=source.seb_only_listed_keys,
        access_password_mode=source.access_password_mode,
        access_password=source.access_password,
        password_rotation_minutes=source.password_rotation_minutes,
        password_secret=secrets.token_hex(32),
        bypass_password_hash=source.bypass_password_hash,
        one_sitting=source.one_sitting,
        sequential=source.sequential,
        focus_grace_seconds=source.focus_grace_seconds,
        clock_stops_when_paused=source.clock_stops_when_paused,
        retake_mode=source.retake_mode,
        retake_max_attempts=source.retake_max_attempts,
        retake_prefill=source.retake_prefill,
        retake_show_correct=source.retake_show_correct,
    )
    db.session.add(copy)
    copy.course = course
    copy.owner = current_user
    if source.pdf is not None:
        pdftest.clone_pdf(source, copy, current_user)  # its own questions: a key must never be shared
    else:
        for item in source.items:
            copy.items.append(AssessmentItem(question_id=item.question_id, position=item.position, points=item.points))
    log_event("assessment.duplicated", f"#{source.id} -> {course.code}")
    db.session.commit()
    flash("Assessment duplicated as a draft (dates were cleared).", "success")
    return redirect(url_for("assessments.detail", assessment_id=copy.id))


@bp.route("/<int:assessment_id>/delete", methods=["POST"])
@staff_required
def delete(assessment_id):
    assessment = get_assessment(assessment_id)
    course_id = assessment.course_id
    if assessment.attempts and request.form.get("confirm") != assessment.title:
        flash("This assessment has student results. Type its exact title to confirm deletion.", "error")
        return redirect(url_for("assessments.detail", assessment_id=assessment.id))
    log_event("assessment.deleted", f"#{assessment.id} {assessment.title}")
    pdf_questions = [i.question for i in assessment.items] if assessment.pdf is not None else []
    db.session.delete(assessment)
    db.session.flush()
    pdftest.forget_questions(pdf_questions)
    db.session.commit()
    flash("Assessment deleted.", "success")
    return redirect(url_for("courses.detail", course_id=course_id))


@bp.route("/<int:assessment_id>/preview")
@staff_required
def preview(assessment_id):
    assessment = get_assessment(assessment_id)
    entries = [{"item": item, "choices": item.question.choices, "answer": None} for item in assessment.items]
    page_url = lambda n: url_for("pdftests.page", assessment_id=assessment.id, number=n)  # noqa: E731
    return render_template(
        "portal/take.html", assessment=assessment, attempt=None, entries=entries, preview=True, remaining=None, student=None, page_url=page_url
    )


# --------------------------------------------------------------------------- results


def _result_rows(assessment):
    counted = counted_attempts(assessment)
    by_user = {}
    for attempt in assessment.attempts:
        by_user.setdefault(attempt.user_id, []).append(attempt)
    users = {u.id: u for u in assessment.course.students}
    for attempt in assessment.attempts:
        users.setdefault(attempt.user_id, attempt.user)
    rows = []
    for user in sorted(users.values(), key=lambda u: u.sort_key):
        attempts = sorted(by_user.get(user.id, []), key=lambda a: a.number)
        counted_attempt = counted.get(user.id)
        if counted_attempt:
            status = "needs grading" if counted_attempt.needs_grading else "submitted"
        elif any(a.status == "in_progress" for a in attempts):
            status = "in progress"
        else:
            status = "not started"
        rows.append(
            {
                "user": user,
                "attempts": attempts,
                "counted": counted_attempt,
                "status": status,
                "enrolled": user.id in {s.id for s in assessment.course.students},
            }
        )
    return rows


@bp.route("/<int:assessment_id>/results")
@staff_required
def results(assessment_id):
    assessment = get_assessment(assessment_id)
    enforce_deadlines([a for a in assessment.attempts if a.status == "in_progress"])
    rows = _result_rows(assessment)
    if request.args.get("format") == "csv":
        items = list(assessment.items)
        header = ["username", "full_name", "student_number", "status", "attempt", "source", "submitted_at", "score", "max_score", "percent"]
        letters = bool(grade_scale())
        if letters:
            header.append("grade")
        header += [f"Q{i + 1}" for i in range(len(items))]
        data = []
        for row in rows:
            attempt = row["counted"]
            line = [row["user"].username, row["user"].full_name, row["user"].student_number, row["status"]]
            if attempt:
                rmap = attempt.response_map()
                line += [attempt.number, attempt.source, format_dt(attempt.submitted_at, "%Y-%m-%d %H:%M"), fmt_num(attempt.score), fmt_num(attempt.max_score), f"{attempt.percent:.1f}"]
                if letters:
                    line.append("" if attempt.needs_grading else letter_for(attempt.percent))
                line += [fmt_num(rmap[i.id].points_awarded) if i.id in rmap and rmap[i.id].points_awarded is not None else "" for i in items]
            else:
                line += ["", "", "", "", fmt_num(assessment.max_score), ""] + ([""] if letters else []) + [""] * len(items)
            data.append(line)
        return csv_response(f"{safe_filename(assessment.course.code + '_' + assessment.title)}_results.csv", header, data)
    summary = score_summary([r["counted"].percent for r in rows if r["counted"]])
    return render_template("assessments/results.html", assessment=assessment, rows=rows, summary=summary)


@bp.route("/<int:assessment_id>/insights")
@staff_required
def insights(assessment_id):
    assessment = get_assessment(assessment_id)
    enforce_deadlines([a for a in assessment.attempts if a.status == "in_progress"])
    data = assessment_insights(assessment)
    if request.args.get("format") == "csv":
        header = [
            "username", "full_name", "student_number", "source", "percent", "z_score", "percentile_rank", "minutes",
            "left_page", "device_events", "network_changes", "blocked_actions", "paused", "rapid_finish", "similar_answers",
        ]
        lines = [
            [
                r["user"].username, r["user"].full_name, r["user"].student_number, r["attempt"].source, f"{r['percent']:.1f}",
                f"{r['z']:.2f}", f"{r['rank']:.0f}", "" if r["minutes"] is None else f"{r['minutes']:.1f}",
                r["focus_losses"], r["device_events"], r["ip_changes"], r["blocked"], int(r["paused"]), int(r["rapid"]), int(r["similar"]),
            ]
            for r in data["students"]
        ]
        return csv_response(f"{safe_filename(assessment.course.code + '_' + assessment.title)}_analytics.csv", header, lines)
    return render_template("assessments/insights.html", assessment=assessment, d=data)


@bp.route("/<int:assessment_id>/analysis")
@staff_required
def analysis(assessment_id):
    assessment = get_assessment(assessment_id)
    data = item_analysis(assessment)
    if request.args.get("format") == "csv":
        header = ["item", "type", "standards", "points", "p_value", "point_biserial", "discrimination_D", "omitted", "flags", "question"]
        lines = []
        for entry in data["items"]:
            lines.append(
                [
                    entry["number"],
                    entry["question"].qtype,
                    " ".join(s.code for s in entry["standards"]),
                    fmt_num(entry["item"].effective_points),
                    "" if entry["p_value"] is None else f"{entry['p_value']:.3f}",
                    "" if entry["rpb"] is None else f"{entry['rpb']:.3f}",
                    "" if entry["d_index"] is None else f"{entry['d_index']:.3f}",
                    entry["omitted"],
                    "; ".join(entry["flags"]),
                    entry["question"].stem_preview,
                ]
            )
        return csv_response(f"{safe_filename(assessment.title)}_item_analysis.csv", header, lines)
    return render_template("assessments/analysis.html", assessment=assessment, data=data)


@bp.route("/<int:assessment_id>/regrade", methods=["POST"])
@staff_required
def regrade(assessment_id):
    assessment = get_assessment(assessment_id)
    keep_manual = not parse_bool(request.form.get("reset_manual", ""))
    count = regrade_assessment(assessment, keep_manual=keep_manual)
    log_event("assessment.regraded", f"#{assessment.id} attempts={count}")
    db.session.commit()
    flash(f"{count} submitted attempt(s) re-scored against the current answer key.", "success")
    return redirect(url_for("assessments.results", assessment_id=assessment.id))


CREDIT_MODES = {"": "Scored normally", "all": "Everyone gets full credit", "drop": "Dropped from the test"}


@bp.route("/<int:assessment_id>/items/<int:item_id>/credit", methods=["POST"])
@staff_required
def item_credit(assessment_id, item_id):
    """Fix a bad question after the test: give everyone the points, or take it out of the test."""
    assessment = get_assessment(assessment_id)
    item = db.session.get(AssessmentItem, item_id)
    mode = request.form.get("mode", "")
    if item is None or item.assessment_id != assessment.id or mode not in CREDIT_MODES:
        abort(404)
    if mode == "drop" and all(i.credit_mode == "drop" or i.id == item.id for i in assessment.items):
        flash("A test needs at least one question that counts.", "error")
        return redirect(url_for("assessments.analysis", assessment_id=assessment.id))
    item.credit_mode = mode
    count = regrade_assessment(assessment)
    number = [i.id for i in assessment.items].index(item.id) + 1
    log_event("assessment.question_credit", f"#{assessment.id} question {number}: {CREDIT_MODES[mode].lower()}, {count} attempt(s) re-scored")
    db.session.commit()
    flash(f"Question {number}: {CREDIT_MODES[mode].lower()}. {count} submitted attempt(s) re-scored.", "success")
    return redirect(url_for("assessments.analysis", assessment_id=assessment.id))


# --------------------------------------------------------------------------- grading


@bp.route("/<int:assessment_id>/grading")
@staff_required
def grading(assessment_id):
    assessment = get_assessment(assessment_id)
    pending = [a for a in assessment.attempts if a.status == "submitted" and a.needs_grading]
    pending.sort(key=lambda a: a.submitted_at or a.started_at)
    per_item = []
    for item in assessment.items:
        count = Response.query.filter_by(item_id=item.id, needs_grading=True).count()
        if count or item.question.qtype in ("essay",):
            per_item.append({"item": item, "pending": count})
    return render_template("assessments/grading.html", assessment=assessment, pending=pending, per_item=per_item)


def _apply_manual_grade(response, points_raw, feedback, max_points):
    changed = False
    if feedback is not None and feedback != response.feedback:
        response.feedback = feedback.strip()
        changed = True
    points_raw = (points_raw or "").strip()
    if points_raw == "":
        return changed
    points = parse_float(points_raw)
    if points is None:
        return changed
    points = max(0.0, min(points, max_points))
    if response.points_awarded is None or abs(points - response.points_awarded) > 1e-9 or response.needs_grading:
        response.points_awarded = points
        response.is_correct = points >= max_points - 1e-9
        response.needs_grading = False
        response.manually_graded = True
        response.graded_by_id = current_user.id
        response.graded_at = utcnow()
        changed = True
    return changed


def _apply_rubric(response, item, form, key):
    """Read the rubric levels and per-criterion feedback posted for one response (fields
    rubric_<key>_<criterion> and rubricfb_<key>_<criterion>). Returns True when something changed.
    Once every criterion has a level, the response's points come from the rubric."""
    rubric = item.question.rubric
    if rubric is None or not rubric.criteria or item.credit_mode:
        return False
    scores = response.get_rubric_scores()
    before = dict(scores)
    touched = False
    for criterion in rubric.criteria:
        level_raw = form.get(f"rubric_{key}_{criterion.id}")
        feedback = (form.get(f"rubricfb_{key}_{criterion.id}") or "").strip()[:2000]
        entry = dict(scores.get(str(criterion.id)) or {})
        levels = criterion.get_levels()
        level = parse_int(level_raw)
        if level is not None and 0 <= level < len(levels):
            entry["level"] = level
            entry["points"] = float(levels[level].get("points") or 0)
            touched = True
        if feedback or "feedback" in entry:
            entry["feedback"] = feedback
        if entry:
            scores[str(criterion.id)] = entry
    if scores == before:
        return False
    response.set_rubric_scores(scores)
    points = rubric_points(item.question, scores)
    if points is not None and touched:
        response.points_awarded = round(points * item.effective_points / item.question.points, 4) if item.question.points else 0.0
        response.is_correct = response.points_awarded >= item.effective_points - 1e-9
        response.needs_grading = False
        response.manually_graded = True
        response.graded_by_id = current_user.id
        response.graded_at = utcnow()
    return True


def _grade_with_rubric(response, item, form, key, points_field, feedback_field):
    """Rubric levels first; then the points box, which only overrides the rubric when the grader
    typed a new number in it (an unchanged box still holds the old score)."""
    before = response.points_awarded
    rubric_changed = _apply_rubric(response, item, form, key)
    raw = form.get(points_field)
    if rubric_changed:
        typed = parse_float(raw) if (raw or "").strip() else None
        if typed is None or (before is not None and abs(typed - before) < 1e-9):
            raw = ""
    changed = _apply_manual_grade(response, raw, form.get(feedback_field), item.effective_points)
    return rubric_changed or changed


@bp.route("/<int:assessment_id>/grading/item/<int:item_id>", methods=["GET", "POST"])
@staff_required
def grade_item(assessment_id, item_id):
    """Grade every student's response to one question (fast essay grading)."""
    assessment = get_assessment(assessment_id)
    item = db.session.get(AssessmentItem, item_id)
    if item is None or item.assessment_id != assessment.id:
        abort(404)
    show_all = parse_bool(request.args.get("all", ""))
    responses = [r for r in item.responses if r.attempt.status == "submitted" and (show_all or r.needs_grading)]
    responses.sort(key=lambda r: r.attempt.user.sort_key)
    if request.method == "POST":
        touched = set()
        for response in item.responses:
            if f"points_{response.id}" not in request.form:
                continue
            if _grade_with_rubric(response, item, request.form, response.id, f"points_{response.id}", f"feedback_{response.id}"):
                touched.add(response.attempt)
        for attempt in touched:
            recompute_attempt(attempt)
        log_event("grading.item", f"assessment #{assessment.id} item #{item.id} responses={len(touched)}")
        db.session.commit()
        flash(f"Saved grades for {len(touched)} response(s).", "success")
        return redirect(url_for("assessments.grade_item", assessment_id=assessment.id, item_id=item.id, all=int(show_all)))
    number = [i.id for i in assessment.items].index(item.id) + 1
    return render_template("assessments/grade_item.html", assessment=assessment, item=item, number=number, responses=responses, show_all=show_all)


@bp.route("/<int:assessment_id>/attempts/<int:attempt_id>", methods=["GET", "POST"])
@staff_required
def attempt_detail(assessment_id, attempt_id):
    assessment = get_assessment(assessment_id)
    attempt = get_attempt(assessment, attempt_id)
    if request.method == "POST":
        if attempt.status != "submitted":
            flash("This attempt is still in progress.", "error")
            return redirect(url_for("assessments.attempt_detail", assessment_id=assessment.id, attempt_id=attempt.id))
        rmap = attempt.response_map()
        for item in assessment.items:
            if f"points_{item.id}" not in request.form:
                continue
            response = rmap.get(item.id)
            points_raw = request.form.get(f"points_{item.id}")
            feedback = request.form.get(f"feedback_{item.id}", "")
            if response is None:
                if not (points_raw or "").strip() and not feedback.strip():
                    continue
                response = save_answer(attempt, item, None)
                response.points_awarded = 0.0
                response.is_correct = False
            _grade_with_rubric(response, item, request.form, item.id, f"points_{item.id}", f"feedback_{item.id}")
        recompute_attempt(attempt)
        log_event("grading.attempt", f"attempt #{attempt.id} ({attempt.user.username})")
        db.session.commit()
        flash("Grades saved.", "success")
        nxt = next(
            (a for a in sorted(assessment.attempts, key=lambda a: a.submitted_at or a.started_at) if a.needs_grading and a.status == "submitted"),
            None,
        )
        if request.form.get("next_pending") and nxt:
            return redirect(url_for("assessments.attempt_detail", assessment_id=assessment.id, attempt_id=nxt.id))
        return redirect(url_for("assessments.attempt_detail", assessment_id=assessment.id, attempt_id=attempt.id))
    from ..taking import review_entries

    return render_template("assessments/attempt.html", assessment=assessment, attempt=attempt, entries=review_entries(attempt, True))


@bp.route("/<int:assessment_id>/attempts/<int:attempt_id>/delete", methods=["POST"])
@staff_required
def delete_attempt(assessment_id, attempt_id):
    assessment = get_assessment(assessment_id)
    attempt = get_attempt(assessment, attempt_id)
    log_event("attempt.deleted", f"attempt #{attempt.id} of {attempt.user.username} on assessment #{assessment.id}")
    db.session.delete(attempt)
    db.session.flush()
    # keep attempt numbers contiguous for that student
    for idx, other in enumerate(sorted((a for a in assessment.attempts if a.user_id == attempt.user_id and a is not attempt), key=lambda a: a.started_at), start=1):
        other.number = idx
    db.session.commit()
    flash("Attempt deleted — the student can take the assessment again.", "success")
    return redirect(url_for("assessments.results", assessment_id=assessment.id))


# --------------------------------------------------------------------------- paper tests


@bp.route("/<int:assessment_id>/print")
@staff_required
def print_test(assessment_id):
    assessment = get_assessment(assessment_id)
    return render_template("assessments/print.html", assessment=assessment, key=parse_bool(request.args.get("key", "")))


@bp.route("/<int:assessment_id>/bubble-sheets")
@staff_required
def bubble_sheets(assessment_id):
    from .scans import sheets_for

    assessment = get_assessment(assessment_id)
    if not assessment.items:
        flash("Add questions before printing answer sheets.", "error")
        return redirect(url_for("assessments.paper", assessment_id=assessment.id))
    blank = parse_bool(request.args.get("blank", ""))
    students = [None] if blank else assessment.course.students
    only = parse_int(request.args.get("student"))
    if only and not blank:
        students = [s for s in students if s.id == only]
    if not students:
        flash("No students are enrolled yet, so here is a blank sheet.", "info")
        students = [None]
    sheets = sheets_for(assessment, students)
    db.session.commit()
    from .. import omr

    return render_template("assessments/bubbles.html", assessment=assessment, sheets=sheets, geo=omr)


def letters_to_answer(item, raw):
    """Convert paper/keyed entry (letters, T/F, text) into the stored answer format."""
    question = item.question
    raw = (raw or "").strip()
    if not raw:
        return None
    if question.qtype in ("mc", "tf"):
        token = raw.upper()
        if question.qtype == "tf" and token in ("T", "TRUE", "V", "VRAI"):
            token = "A"
        elif question.qtype == "tf" and token in ("F", "FALSE", "FAUX"):
            token = "B"
        if token.isdigit():
            idx = int(token) - 1
        elif len(token) == 1 and token.isalpha():
            idx = ord(token) - 65
        else:
            raise ValueError(f"'{raw}' is not a valid choice letter")
        if not 0 <= idx < len(question.choices):
            raise ValueError(f"'{raw}' is outside the options A–{chr(64 + len(question.choices))}")
        return question.choices[idx].id
    if question.qtype == "ms":
        ids = []
        for token in raw.upper().replace(",", "").replace(" ", "").replace("|", ""):
            idx = ord(token) - 65
            if not 0 <= idx < len(question.choices):
                raise ValueError(f"'{token}' is outside the options A–{chr(64 + len(question.choices))}")
            ids.append(question.choices[idx].id)
        return sorted(set(ids))
    return raw


def answer_to_letters(item, answer):
    question = item.question
    if answer is None:
        return ""
    if question.has_choices:
        ids = answer if isinstance(answer, list) else [answer]
        index = {c.id: chr(65 + i) for i, c in enumerate(question.choices)}
        return "".join(index.get(x, "?") for x in ids)
    return str(answer)


def record_paper_attempt(assessment, user, values, partial=False):
    """values: {item_id: raw string}. Essay items take a points value. Returns the attempt.

    With partial=True only the items present in ``values`` are touched, so the pages of a
    multi-page scanned sheet can be recorded one at a time into the same attempt.
    Everything is validated before the database is touched, so a ValueError leaves no trace.
    """
    items = [i for i in assessment.items if not partial or i.id in values]
    numbers = {item.id: n for n, item in enumerate(assessment.items, start=1)}
    parsed = {}
    for item in items:
        number = numbers[item.id]
        raw = (values.get(item.id) or "").strip()
        try:
            if item.question.qtype in HAND_SCORED_ON_PAPER:
                points = parse_float(raw) if raw else None
                if raw and points is None:
                    raise ValueError(f"essay points '{raw}' must be a number")
                parsed[item.id] = points
            else:
                parsed[item.id] = letters_to_answer(item, raw)
        except ValueError as exc:
            raise ValueError(f"question {number}: {exc}") from None

    attempt = next((a for a in assessment.attempts if a.user_id == user.id and a.source == "paper"), None)
    if attempt is None:
        attempt = start_attempt(assessment, user, source="paper", entered_by=current_user)
    for item in items:
        value = parsed[item.id]
        if item.question.qtype in HAND_SCORED_ON_PAPER:
            response = next((r for r in attempt.responses if r.item_id == item.id), None)
            if value is None:
                if response is None:
                    response = save_answer(attempt, item, "[paper]")
                    response.needs_grading = True
                    response.manually_graded = True  # keep it pending until a grader scores it
                continue
            response = response or save_answer(attempt, item, "[paper]")
            response.set_answer("[paper]")
            response.points_awarded = max(0.0, min(value, item.effective_points))
            response.is_correct = response.points_awarded >= item.effective_points
            response.needs_grading = False
            response.manually_graded = True
            response.graded_by_id = current_user.id
            response.graded_at = utcnow()
            continue
        response = save_answer(attempt, item, value)
        response.manually_graded = False
    attempt.entered_by = current_user
    finalize_attempt(attempt)
    return attempt


@bp.route("/<int:assessment_id>/paper")
@staff_required
def paper(assessment_id):
    assessment = get_assessment(assessment_id)
    rows = []
    for student in assessment.course.students:
        attempt = next((a for a in assessment.attempts if a.user_id == student.id and a.source == "paper"), None)
        rows.append({"user": student, "attempt": attempt})
    return render_template("assessments/paper.html", assessment=assessment, rows=rows)


@bp.route("/<int:assessment_id>/paper/<int:user_id>", methods=["GET", "POST"])
@staff_required
def paper_entry(assessment_id, user_id):
    assessment = get_assessment(assessment_id)
    user = db.session.get(User, user_id)
    if user is None or not assessment.course.has_student(user):
        abort(404)
    if not assessment.items:
        flash("This assessment has no questions yet.", "error")
        return redirect(url_for("assessments.detail", assessment_id=assessment.id))
    attempt = next((a for a in assessment.attempts if a.user_id == user.id and a.source == "paper"), None)
    if request.method == "POST":
        values = {item.id: request.form.get(f"q_{item.id}", "") for item in assessment.items}
        try:
            record_paper_attempt(assessment, user, values)
        except ValueError as exc:
            db.session.rollback()
            flash(f"Not saved: {exc}", "error")
            return render_template("assessments/paper_entry.html", assessment=assessment, user=user, values=values, attempt=attempt)
        log_event("paper.entered", f"assessment #{assessment.id} {user.username}")
        db.session.commit()
        flash(f"Responses saved for {user.display_name}.", "success")
        students = assessment.course.students
        idx = [s.id for s in students].index(user.id)
        if request.form.get("save_next") and idx + 1 < len(students):
            return redirect(url_for("assessments.paper_entry", assessment_id=assessment.id, user_id=students[idx + 1].id))
        return redirect(url_for("assessments.paper", assessment_id=assessment.id))
    values = {}
    if attempt:
        rmap = attempt.response_map()
        for item in assessment.items:
            r = rmap.get(item.id)
            if r is None:
                continue
            if item.question.qtype in HAND_SCORED_ON_PAPER:
                values[item.id] = fmt_num(r.points_awarded) if r.points_awarded is not None and not r.needs_grading else ""
            else:
                values[item.id] = answer_to_letters(item, r.get_answer())
    return render_template("assessments/paper_entry.html", assessment=assessment, user=user, values=values, attempt=attempt)


@bp.route("/<int:assessment_id>/paper/import", methods=["POST"])
@staff_required
def paper_import(assessment_id):
    assessment = get_assessment(assessment_id)
    rows = read_csv_upload()
    if rows is None:
        return redirect(url_for("assessments.paper", assessment_id=assessment.id))
    items = list(assessment.items)
    students = {s.username.lower(): s for s in assessment.course.students}
    by_number = {s.student_number: s for s in assessment.course.students if s.student_number}
    saved, errors = 0, []
    for lineno, row in enumerate(rows, start=2):
        key = row.get("username") or row.get("student_id") or row.get("student_number") or ""
        user = students.get(key.lower()) or by_number.get(key)
        if user is None:
            errors.append(f"Line {lineno}: '{key}' is not enrolled in this course")
            continue
        values = {}
        for n, item in enumerate(items, start=1):
            values[item.id] = row.get(f"q{n}", row.get(str(n), ""))
        try:
            record_paper_attempt(assessment, user, values)
            saved += 1
        except ValueError as exc:
            errors.append(f"Line {lineno} ({key}): {exc}")
    log_event("paper.import", f"assessment #{assessment.id} saved={saved}")
    db.session.commit()
    flash(f"Imported responses for {saved} student(s).", "success")
    for err in errors[:25]:
        flash(err, "error")
    return redirect(url_for("assessments.paper", assessment_id=assessment.id))
