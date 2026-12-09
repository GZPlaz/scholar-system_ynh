import json
from datetime import datetime, timedelta, timezone

from flask_login import UserMixin
from werkzeug.security import check_password_hash, generate_password_hash

from .extensions import db


def utcnow():
    """Naive UTC timestamp (all datetimes are stored as naive UTC)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


ROLES = {"admin": "Administrator", "instructor": "Instructor", "student": "Student"}

# Students never sign in to the staff site: they are test takers who identify themselves in the
# test portal (the site root) with an assessment's test code and their student ID (plus a PIN if asked).
IDENTITY_CHECKS = {
    "confirm": "Student confirms their name",
    "pin": "Student confirms their name and enters their personal PIN",
}

QTYPES = {
    "mc": "Multiple choice",
    "ms": "Multiple select",
    "tf": "True / False",
    "short": "Short answer",
    "numeric": "Numeric",
    "essay": "Essay / constructed response",
    "match": "Matching",
    "order": "Ordering",
}
CHOICE_TYPES = ("mc", "ms", "tf")
# Technology-enhanced types: their options are Choice rows too, but they are not bubbled on paper.
TEI_TYPES = ("match", "order")
# Scored by hand when the test is taken on paper (no bubbles for them on the answer sheet).
HAND_SCORED_ON_PAPER = ("essay", "match", "order")

SHOW_RESULTS = {
    "immediately": "Immediately after submission",
    "after_close": "After the assessment closes",
    "never": "Never (instructor releases manually)",
}


# --------------------------------------------------------------------------- users


class User(UserMixin, db.Model):
    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(120), unique=True, nullable=False, index=True)
    full_name = db.Column(db.String(200), nullable=False, default="")
    email = db.Column(db.String(200), nullable=False, default="")
    student_number = db.Column(db.String(64), nullable=False, default="")
    role = db.Column(db.String(20), nullable=False, default="student")
    auth_source = db.Column(db.String(20), nullable=False, default="local")
    password_hash = db.Column(db.String(256))
    must_change_password = db.Column(db.Boolean, nullable=False, default=False)
    active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    last_login_at = db.Column(db.DateTime)
    # Identity in a connected system, e.g. "rosario:student:42" (set by the integration API)
    external_id = db.Column(db.String(120), index=True)
    # Students only: hash of the personal test-portal PIN (never stored in clear)
    pin_hash = db.Column(db.String(256))
    pin_set_at = db.Column(db.DateTime)
    # Two-step sign-in (staff): base32 secret for the authenticator app, hashed one-time recovery
    # codes (JSON list), and the last time step used, so a code can't be used twice.
    totp_secret = db.Column(db.String(64), nullable=False, default="")
    totp_enabled = db.Column(db.Boolean, nullable=False, default=False)
    totp_last_step = db.Column(db.Integer, nullable=False, default=0)
    recovery_codes = db.Column(db.Text, nullable=False, default="[]")
    # Raised to sign the user out everywhere (password change, two-step change, an administrator's request).
    session_version = db.Column(db.Integer, nullable=False, default=0)

    @property
    def is_active(self):
        return bool(self.active)

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return bool(self.password_hash) and check_password_hash(self.password_hash, password)

    def set_pin(self, pin):
        self.pin_hash = generate_password_hash(pin)
        self.pin_set_at = utcnow()

    def check_pin(self, pin):
        return bool(self.pin_hash) and bool(pin) and check_password_hash(self.pin_hash, pin)

    @property
    def can_sign_in(self):
        """Only staff use the staff site; students only ever use the test portal."""
        return self.is_staff and bool(self.active)

    @property
    def is_admin(self):
        return self.role == "admin"

    @property
    def is_staff(self):
        return self.role in ("admin", "instructor")

    @property
    def is_student(self):
        return self.role == "student"

    @property
    def display_name(self):
        return self.full_name or self.username

    @property
    def sort_key(self):
        parts = (self.full_name or self.username).split()
        return ((parts[-1] if parts else "").lower(), (self.full_name or "").lower(), self.username)


# --------------------------------------------------------------------------- courses

course_instructors = db.Table(
    "course_instructors",
    db.Column("course_id", db.Integer, db.ForeignKey("courses.id", ondelete="CASCADE"), primary_key=True),
    db.Column("user_id", db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
)


class Course(db.Model):
    __tablename__ = "courses"

    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(40), nullable=False)
    title = db.Column(db.String(200), nullable=False)
    term = db.Column(db.String(60), nullable=False, default="")
    description = db.Column(db.Text, nullable=False, default="")
    archived = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    # e.g. "rosario:cp:15" when the course is linked to a RosarioSIS course period
    external_id = db.Column(db.String(120), index=True)

    instructors = db.relationship("User", secondary=course_instructors, backref="teaching_courses")
    enrollments = db.relationship("Enrollment", back_populates="course", cascade="all, delete-orphan")
    assessments = db.relationship(
        "Assessment", back_populates="course", cascade="all, delete-orphan", order_by="Assessment.created_at"
    )

    @property
    def students(self):
        return sorted((e.user for e in self.enrollments), key=lambda u: u.sort_key)

    @property
    def label(self):
        return f"{self.code} — {self.title}" + (f" ({self.term})" if self.term else "")

    def has_student(self, user):
        return any(e.user_id == user.id for e in self.enrollments)

    @property
    def is_sample(self):
        """Sample-library courses (SAMPLE-...) are open to every teacher."""
        return (self.code or "").startswith("SAMPLE-")

    def has_instructor(self, user):
        if self.is_sample and getattr(user, "is_staff", False):
            return True
        return any(i.id == user.id for i in self.instructors)


class Enrollment(db.Model):
    __tablename__ = "enrollments"
    __table_args__ = (db.UniqueConstraint("course_id", "user_id"),)

    id = db.Column(db.Integer, primary_key=True)
    course_id = db.Column(db.Integer, db.ForeignKey("courses.id", ondelete="CASCADE"), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    course = db.relationship("Course", back_populates="enrollments")
    user = db.relationship("User", backref=db.backref("enrollments", cascade="all, delete-orphan"))


# --------------------------------------------------------------------------- standards & questions

question_standards = db.Table(
    "question_standards",
    db.Column("question_id", db.Integer, db.ForeignKey("questions.id", ondelete="CASCADE"), primary_key=True),
    db.Column("standard_id", db.Integer, db.ForeignKey("standards.id", ondelete="CASCADE"), primary_key=True),
)


class Standard(db.Model):
    """A learning outcome / standard that questions are aligned to."""

    __tablename__ = "standards"

    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(60), unique=True, nullable=False)
    title = db.Column(db.String(300), nullable=False)
    description = db.Column(db.Text, nullable=False, default="")
    subject = db.Column(db.String(120), nullable=False, default="")
    active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    # Local cut scores (percent); None = the platform-wide thresholds.
    mastery_cut = db.Column(db.Float)
    approaching_cut = db.Column(db.Float)

    questions = db.relationship("Question", secondary=question_standards, back_populates="standards")


class Question(db.Model):
    __tablename__ = "questions"

    id = db.Column(db.Integer, primary_key=True)
    owner_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"))
    qtype = db.Column(db.String(20), nullable=False, default="mc")
    stem = db.Column(db.Text, nullable=False)
    points = db.Column(db.Float, nullable=False, default=1.0)
    explanation = db.Column(db.Text, nullable=False, default="")
    topic = db.Column(db.String(120), nullable=False, default="")
    shared = db.Column(db.Boolean, nullable=False, default=True)
    partial_credit = db.Column(db.Boolean, nullable=False, default=True)
    case_sensitive = db.Column(db.Boolean, nullable=False, default=False)
    numeric_answer = db.Column(db.Float)
    numeric_tolerance = db.Column(db.Float, nullable=False, default=0.0)
    archived = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)
    rubric_id = db.Column(db.Integer, db.ForeignKey("rubrics.id", ondelete="SET NULL"))  # essays scored with a rubric

    owner = db.relationship("User")
    rubric = db.relationship("Rubric")
    media = db.relationship("QuestionMedia", back_populates="question", cascade="all, delete-orphan", order_by="QuestionMedia.position")
    choices = db.relationship(
        "Choice", back_populates="question", cascade="all, delete-orphan", order_by="Choice.position"
    )
    standards = db.relationship("Standard", secondary=question_standards, back_populates="questions")
    items = db.relationship("AssessmentItem", back_populates="question")

    @property
    def type_label(self):
        return QTYPES.get(self.qtype, self.qtype)

    @property
    def has_choices(self):
        return self.qtype in CHOICE_TYPES

    @property
    def correct_choices(self):
        return [c for c in self.choices if c.is_correct]

    @property
    def stem_preview(self):
        text = " ".join(self.stem.split())
        return text if len(text) <= 140 else text[:137] + "…"


class Choice(db.Model):
    """An answer option (choice types) or an accepted answer (short answer)."""

    __tablename__ = "choices"

    id = db.Column(db.Integer, primary_key=True)
    question_id = db.Column(db.Integer, db.ForeignKey("questions.id", ondelete="CASCADE"), nullable=False)
    text = db.Column(db.Text, nullable=False)
    is_correct = db.Column(db.Boolean, nullable=False, default=False)
    position = db.Column(db.Integer, nullable=False, default=0)  # for ordering questions: the correct place
    match_text = db.Column(db.Text, nullable=False, default="")  # matching questions: the right-hand side of the pair

    question = db.relationship("Question", back_populates="choices")


# --------------------------------------------------------------------------- assessments


class Assessment(db.Model):
    __tablename__ = "assessments"

    id = db.Column(db.Integer, primary_key=True)
    course_id = db.Column(db.Integer, db.ForeignKey("courses.id", ondelete="CASCADE"), nullable=False)
    owner_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"))
    title = db.Column(db.String(200), nullable=False)
    instructions = db.Column(db.Text, nullable=False, default="")
    status = db.Column(db.String(20), nullable=False, default="draft")  # draft | published | closed
    time_limit_minutes = db.Column(db.Integer)
    opens_at = db.Column(db.DateTime)
    closes_at = db.Column(db.DateTime)
    max_attempts = db.Column(db.Integer, nullable=False, default=1)  # 0 = unlimited
    shuffle_questions = db.Column(db.Boolean, nullable=False, default=False)
    shuffle_choices = db.Column(db.Boolean, nullable=False, default=False)
    show_results = db.Column(db.String(20), nullable=False, default="immediately")
    show_correct_answers = db.Column(db.Boolean, nullable=False, default=False)
    results_released = db.Column(db.Boolean, nullable=False, default=False)
    # The test code students type in the test portal (normalized: upper case, no separators).
    access_code = db.Column(db.String(60), nullable=False, default="")
    allow_online = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)

    # --- test-taking security (all enforced on the server; the browser only reports) ---
    identity_check = db.Column(db.String(20), nullable=False, default="confirm")  # see IDENTITY_CHECKS
    require_approval = db.Column(db.Boolean, nullable=False, default=False)  # proctor admits each student
    lock_to_device = db.Column(db.Boolean, nullable=False, default=True)  # one browser per attempt
    require_fullscreen = db.Column(db.Boolean, nullable=False, default=False)
    block_copy_paste = db.Column(db.Boolean, nullable=False, default=True)
    max_focus_losses = db.Column(db.Integer)  # lock the attempt after this many exits; None = only log
    allowed_networks = db.Column(db.Text, nullable=False, default="")  # IPs / CIDR ranges, one per line
    late_start_minutes = db.Column(db.Integer)  # no new starts this long after opening
    watermark = db.Column(db.Boolean, nullable=False, default=True)  # student name across the test
    # lockdown browser: "" (any browser) or "seb" (Safe Exam Browser, verified by its Config Key)
    lockdown_browser = db.Column(db.String(20), nullable=False, default="")
    seb_quit_password_hash = db.Column(db.String(64), nullable=False, default="")  # SHA-256 hex, as SEB wants it
    # A quit password Scholar chose itself (proctors need to read it): SEB on an iPad only locks the
    # device (Apple's Automatic Assessment Configuration) when a quit password is set.
    seb_quit_password_generated = db.Column(db.String(32), nullable=False, default="")
    seb_extra_keys = db.Column(db.Text, nullable=False, default="")  # more Config Keys / Browser Exam Keys
    seb_only_listed_keys = db.Column(db.Boolean, nullable=False, default=False)  # don't accept the generated key
    # password to start: "" (none), "static" (teacher's word) or "rotating" (changes every few minutes)
    access_password_mode = db.Column(db.String(20), nullable=False, default="")
    access_password = db.Column(db.String(60), nullable=False, default="")
    password_secret = db.Column(db.String(64), nullable=False, default="")
    password_rotation_minutes = db.Column(db.Integer, nullable=False, default=5)
    bypass_password_hash = db.Column(db.String(256), nullable=False, default="")  # proctor override of the PIN
    one_sitting = db.Column(db.Boolean, nullable=False, default=False)  # leaving pauses the test
    sequential = db.Column(db.Boolean, nullable=False, default=False)  # one question at a time, no going back
    focus_grace_seconds = db.Column(db.Integer, nullable=False, default=0)  # absences shorter than this don't count
    clock_stops_when_paused = db.Column(db.Boolean, nullable=False, default=False)
    # --- retakes: after the test ends, students may sign in again, review and retake it ---
    retake_mode = db.Column(db.String(10), nullable=False, default="")  # "" off | "practice" (no effect on grades) | "counts"
    retake_opens_at = db.Column(db.DateTime)  # None: as soon as the test has closed
    retake_closes_at = db.Column(db.DateTime)  # None: until the teacher turns retakes off
    retake_max_attempts = db.Column(db.Integer, nullable=False, default=1)  # retakes per student; 0 = unlimited
    retake_prefill = db.Column(db.Boolean, nullable=False, default=True)  # start with the student's earlier answers
    retake_show_correct = db.Column(db.Boolean, nullable=False, default=False)  # reveal correct answers while retaking
    # --- more integrity rules ---
    no_writing_aids = db.Column(db.Boolean, nullable=False, default=False)  # spell check, autocorrect, predictive text off
    pause_on_network_change = db.Column(db.Boolean, nullable=False, default=False)  # e.g. an iPad switching to a phone hotspot
    block_split_screen = db.Column(db.Boolean, nullable=False, default=True)  # tablets: hide the test beside another app

    course = db.relationship("Course", back_populates="assessments")
    owner = db.relationship("User")
    items = db.relationship(
        "AssessmentItem",
        back_populates="assessment",
        cascade="all, delete-orphan",
        order_by="AssessmentItem.position",
    )
    attempts = db.relationship("Attempt", back_populates="assessment", cascade="all, delete-orphan")

    @property
    def max_score(self):
        return sum(i.effective_points for i in self.items)

    @property
    def is_locked(self):
        """Items can't be added/removed once any student has a response on record."""
        return any(a for a in self.attempts)

    def window_state(self, now=None):
        now = now or utcnow()
        if self.status == "draft":
            return "draft"
        if self.status == "closed":
            return "closed"
        if self.opens_at and now < self.opens_at:
            return "upcoming"
        if self.closes_at and now >= self.closes_at:
            return "closed"
        return "open"

    def is_open(self, now=None):
        return self.window_state(now) == "open" and self.allow_online

    def late_start_cutoff(self):
        if self.late_start_minutes and self.opens_at:
            return self.opens_at + timedelta(minutes=self.late_start_minutes)
        return None

    @property
    def network_list(self):
        return [line.strip() for line in (self.allowed_networks or "").splitlines() if line.strip()]

    @property
    def display_code(self):
        code = self.access_code or ""
        return f"{code[:4]}-{code[4:]}" if len(code) == 8 else code

    def retake_window_open(self, now=None):
        """May students retake this test now? Retakes start once the test has closed (or at the set time)."""
        now = now or utcnow()
        if not self.retake_mode or self.status == "draft" or not self.allow_online:
            return False
        if self.retake_closes_at and now >= self.retake_closes_at:
            return False
        if self.retake_opens_at:
            return now >= self.retake_opens_at
        return self.window_state(now) == "closed"

    def results_visible(self, now=None):
        if self.retake_window_open(now):
            return True  # a retake is for learning from the last attempt: they may see what was right and wrong
        if self.results_released:
            return True
        if self.show_results == "immediately":
            return True
        if self.show_results == "after_close":
            return self.window_state(now) == "closed"
        return False


class AssessmentItem(db.Model):
    __tablename__ = "assessment_items"
    __table_args__ = (db.UniqueConstraint("assessment_id", "question_id"),)

    id = db.Column(db.Integer, primary_key=True)
    assessment_id = db.Column(db.Integer, db.ForeignKey("assessments.id", ondelete="CASCADE"), nullable=False)
    question_id = db.Column(db.Integer, db.ForeignKey("questions.id"), nullable=False)
    position = db.Column(db.Integer, nullable=False, default=0)
    points = db.Column(db.Float)  # override of question.points
    # A question fixed after the test: "" (scored normally), "all" (everyone gets full credit)
    # or "drop" (taken out of the test: worth nothing, the total shrinks).
    credit_mode = db.Column(db.String(12), nullable=False, default="")

    assessment = db.relationship("Assessment", back_populates="items")
    question = db.relationship("Question", back_populates="items")
    responses = db.relationship("Response", back_populates="item", cascade="all, delete-orphan")

    @property
    def effective_points(self):
        if self.credit_mode == "drop":
            return 0.0
        return self.points if self.points is not None else self.question.points

    @property
    def listed_points(self):
        """The points the question was set to, whether or not it has been dropped since."""
        return self.points if self.points is not None else self.question.points


class Attempt(db.Model):
    __tablename__ = "attempts"

    id = db.Column(db.Integer, primary_key=True)
    assessment_id = db.Column(db.Integer, db.ForeignKey("assessments.id", ondelete="CASCADE"), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    number = db.Column(db.Integer, nullable=False, default=1)
    source = db.Column(db.String(20), nullable=False, default="online")  # online | paper
    status = db.Column(db.String(20), nullable=False, default="in_progress")  # in_progress | submitted
    started_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    deadline = db.Column(db.DateTime)
    submitted_at = db.Column(db.DateTime)
    score = db.Column(db.Float, nullable=False, default=0.0)
    max_score = db.Column(db.Float, nullable=False, default=0.0)
    needs_grading = db.Column(db.Boolean, nullable=False, default=False)
    is_retake = db.Column(db.Boolean, nullable=False, default=False)  # taken after the test ended, in the retake window
    practice = db.Column(db.Boolean, nullable=False, default=False)  # a retake that does not count toward grades
    item_order = db.Column(db.Text, nullable=False, default="[]")
    choice_order = db.Column(db.Text, nullable=False, default="{}")
    entered_by_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"))
    # proctoring
    extra_minutes = db.Column(db.Integer, nullable=False, default=0)  # time added by a proctor
    locked = db.Column(db.Boolean, nullable=False, default=False)  # paused until a proctor unlocks
    lock_reason = db.Column(db.String(200), nullable=False, default="")
    focus_losses = db.Column(db.Integer, nullable=False, default=0)
    ip = db.Column(db.String(64), nullable=False, default="")
    locked_at = db.Column(db.DateTime)
    position = db.Column(db.Integer, nullable=False, default=0)  # current question when navigation is restricted

    assessment = db.relationship("Assessment", back_populates="attempts")
    user = db.relationship("User", foreign_keys=[user_id], backref=db.backref("attempts", cascade="all, delete-orphan"))
    entered_by = db.relationship("User", foreign_keys=[entered_by_id])
    responses = db.relationship("Response", back_populates="attempt", cascade="all, delete-orphan")
    events = db.relationship(
        "AttemptEvent", back_populates="attempt", cascade="all, delete-orphan", order_by="AttemptEvent.id"
    )

    @property
    def percent(self):
        return (100.0 * self.score / self.max_score) if self.max_score else 0.0

    @property
    def is_submitted(self):
        return self.status == "submitted"

    @property
    def duration_seconds(self):
        if self.source != "online" or not self.submitted_at or not self.started_at:
            return None
        return max(0, int((self.submitted_at - self.started_at).total_seconds()))

    def get_item_order(self):
        try:
            return [int(x) for x in json.loads(self.item_order or "[]")]
        except (ValueError, TypeError):
            return []

    def get_choice_order(self):
        try:
            return {int(k): [int(x) for x in v] for k, v in json.loads(self.choice_order or "{}").items()}
        except (ValueError, TypeError, AttributeError):
            return {}

    def response_map(self):
        return {r.item_id: r for r in self.responses}


class Response(db.Model):
    __tablename__ = "responses"
    __table_args__ = (db.UniqueConstraint("attempt_id", "item_id"),)

    id = db.Column(db.Integer, primary_key=True)
    attempt_id = db.Column(db.Integer, db.ForeignKey("attempts.id", ondelete="CASCADE"), nullable=False)
    item_id = db.Column(db.Integer, db.ForeignKey("assessment_items.id", ondelete="CASCADE"), nullable=False)
    answer = db.Column(db.Text)  # JSON
    points_awarded = db.Column(db.Float)
    is_correct = db.Column(db.Boolean)
    needs_grading = db.Column(db.Boolean, nullable=False, default=False)
    manually_graded = db.Column(db.Boolean, nullable=False, default=False)
    feedback = db.Column(db.Text, nullable=False, default="")
    # Rubric scoring: {"<criterion id>": {"level": index, "points": n, "feedback": "..."}} (JSON)
    rubric_scores = db.Column(db.Text, nullable=False, default="")
    graded_by_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"))
    graded_at = db.Column(db.DateTime)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)

    attempt = db.relationship("Attempt", back_populates="responses")
    item = db.relationship("AssessmentItem", back_populates="responses")
    graded_by = db.relationship("User")

    def get_answer(self):
        if self.answer is None:
            return None
        try:
            return json.loads(self.answer)
        except (ValueError, TypeError):
            return None

    def set_answer(self, value):
        self.answer = None if value is None else json.dumps(value)

    def get_rubric_scores(self):
        try:
            data = json.loads(self.rubric_scores) if self.rubric_scores else {}
        except (ValueError, TypeError):
            return {}
        return data if isinstance(data, dict) else {}

    def set_rubric_scores(self, data):
        self.rubric_scores = json.dumps(data) if data else ""


# --------------------------------------------------------------------------- misc


class Setting(db.Model):
    __tablename__ = "settings"

    key = db.Column(db.String(80), primary_key=True)
    value = db.Column(db.Text, nullable=False, default="")


class AuditLog(db.Model):
    __tablename__ = "audit_log"

    id = db.Column(db.Integer, primary_key=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"))
    action = db.Column(db.String(80), nullable=False)
    detail = db.Column(db.Text, nullable=False, default="")
    ip = db.Column(db.String(64), nullable=False, default="")

    user = db.relationship("User")


# --------------------------------------------------------------------------- scanned answer sheets


class AnswerSheet(db.Model):
    """One printed page of an answer sheet. Its id is encoded on the paper, and the layout
    is frozen here so a photo is always read against exactly what was printed."""

    __tablename__ = "answer_sheets"

    id = db.Column(db.Integer, primary_key=True)
    assessment_id = db.Column(db.Integer, db.ForeignKey("assessments.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"))  # empty = blank sheet
    page = db.Column(db.Integer, nullable=False, default=1)
    pages = db.Column(db.Integer, nullable=False, default=1)
    layout = db.Column(db.Text, nullable=False)
    layout_hash = db.Column(db.String(64), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    assessment = db.relationship("Assessment", backref=db.backref("answer_sheets", cascade="all, delete-orphan"))
    user = db.relationship("User")

    def get_layout(self):
        return json.loads(self.layout)


class SheetScan(db.Model):
    """A photo of an answer sheet and what was read from it."""

    __tablename__ = "sheet_scans"

    id = db.Column(db.Integer, primary_key=True)
    assessment_id = db.Column(db.Integer, db.ForeignKey("assessments.id", ondelete="CASCADE"), nullable=False, index=True)
    sheet_id = db.Column(db.Integer, db.ForeignKey("answer_sheets.id", ondelete="SET NULL"))
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"))
    uploaded_by_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"))
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    status = db.Column(db.String(20), nullable=False, default="review")  # review | ready | recorded | failed | replaced
    filename = db.Column(db.String(255), nullable=False, default="")
    error = db.Column(db.Text, nullable=False, default="")
    result = db.Column(db.Text, nullable=False, default="{}")
    image = db.deferred(db.Column(db.LargeBinary))  # straightened sheet (JPEG)
    recorded_at = db.Column(db.DateTime)

    assessment = db.relationship("Assessment", backref=db.backref("scans", cascade="all, delete-orphan", order_by="SheetScan.id"))
    sheet = db.relationship("AnswerSheet")
    user = db.relationship("User", foreign_keys=[user_id])
    uploaded_by = db.relationship("User", foreign_keys=[uploaded_by_id])

    def get_result(self):
        try:
            return json.loads(self.result or "{}")
        except ValueError:
            return {}

    @property
    def flag_count(self):
        return sum(1 for r in self.get_result().get("items", {}).values() if r.get("flag"))


class ApiToken(db.Model):
    """Bearer token for the integration API. Only a SHA-256 of the secret is stored."""

    __tablename__ = "api_tokens"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    prefix = db.Column(db.String(16), nullable=False)  # first characters, to recognise a token
    token_hash = db.Column(db.String(64), unique=True, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"))
    last_used_at = db.Column(db.DateTime)
    revoked = db.Column(db.Boolean, nullable=False, default=False)
    expires_at = db.Column(db.DateTime)  # None = no expiry
    read_only = db.Column(db.Boolean, nullable=False, default=False)  # may only read (GET)
    allowed_networks = db.Column(db.Text, nullable=False, default="")  # IPs / CIDR ranges, one per line; empty = anywhere
    last_used_ip = db.Column(db.String(64), nullable=False, default="")

    created_by = db.relationship("User")


class LoginFailure(db.Model):
    """A rejected staff sign-in (wrong password or wrong two-step code), for throttling and the security page."""

    __tablename__ = "login_failures"

    id = db.Column(db.Integer, primary_key=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)
    username = db.Column(db.String(120), nullable=False, default="", index=True)  # lower case, as typed
    ip = db.Column(db.String(64), nullable=False, default="", index=True)
    kind = db.Column(db.String(20), nullable=False, default="password")  # password | code


class SyncEvent(db.Model):
    """One change that connected systems must hear about: grades of a linked course changed.

    Rows are written in the same database transaction as the change itself (see ``syncevents``),
    so there is never a change without an event, nor an event for a change that was rolled back.
    The RosarioSIS plugin is told right away (signed webhook) and can also read the list back
    (``GET /api/v1/changes``) in case a delivery was missed. Courses can be deleted, so the row
    keeps its own copy of the course's external id and has no foreign keys.
    """

    __tablename__ = "sync_events"

    id = db.Column(db.Integer, primary_key=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)
    course_id = db.Column(db.Integer, nullable=False, index=True)
    course_external_id = db.Column(db.String(120), nullable=False, default="")
    assessment_id = db.Column(db.Integer)
    reason = db.Column(db.String(60), nullable=False, default="")
    # delivery to the webhook
    delivered_at = db.Column(db.DateTime, index=True)
    attempts = db.Column(db.Integer, nullable=False, default=0)
    next_attempt_at = db.Column(db.DateTime)
    locked_until = db.Column(db.DateTime)  # a delivery is in progress
    last_error = db.Column(db.String(300), nullable=False, default="")


# --------------------------------------------------------------------------- test portal


class TestSession(db.Model):
    """A student's sign-in to the test portal for one assessment.

    The browser holds a random token in a cookie scoped to /test; only its SHA-256 is stored.
    status: confirm (code and ID accepted, identity not yet confirmed) → waiting (needs a
    proctor) → ready (may start or resume) → ended (submitted, signed out, replaced or revoked).
    """

    __tablename__ = "test_sessions"
    __test__ = False  # not a pytest class

    id = db.Column(db.Integer, primary_key=True)
    token_hash = db.Column(db.String(64), unique=True, nullable=False)
    assessment_id = db.Column(db.Integer, db.ForeignKey("assessments.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    attempt_id = db.Column(db.Integer, db.ForeignKey("attempts.id", ondelete="SET NULL"))
    status = db.Column(db.String(20), nullable=False, default="confirm")
    end_reason = db.Column(db.String(120), nullable=False, default="")
    ip = db.Column(db.String(64), nullable=False, default="")
    user_agent = db.Column(db.String(300), nullable=False, default="")
    pin_failures = db.Column(db.Integer, nullable=False, default=0)
    lockdown_ok = db.Column(db.Boolean, nullable=False, default=False)  # proved it runs the required lockdown browser
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    last_seen_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    expires_at = db.Column(db.DateTime, nullable=False)

    assessment = db.relationship("Assessment", backref=db.backref("test_sessions", cascade="all, delete-orphan"))
    user = db.relationship("User", backref=db.backref("test_sessions", cascade="all, delete-orphan"))
    attempt = db.relationship("Attempt")


EVENT_LABELS = {
    "started": "Started",
    "retake": "Started as a retake",
    "resumed": "Resumed",
    "submitted": "Submitted",
    "focus_lost": "Left the test page",
    "fullscreen_exit": "Left full screen",
    "split_screen": "Put another app beside the test",
    "fullscreen_unsupported": "Browser can't do full screen",
    "copy_blocked": "Tried to copy",
    "paste_blocked": "Tried to paste",
    "contextmenu_blocked": "Tried to open the context menu",
    "print_blocked": "Tried to print",
    "ip_change": "Network changed",
    "device_change": "Moved to another device",
    "device_blocked": "Sign-in from another device refused",
    "device_reset": "Signed out by a proctor",
    "session_hijack_blocked": "Session used from another browser: refused",
    "locked": "Paused",
    "unlocked": "Allowed to continue",
    "time_added": "Time added",
    "force_submitted": "Submitted by a proctor",
    "focus_returned": "Came back to the test",
    "lockdown_verified": "Safe Exam Browser verified",
    "lockdown_refused": "Lockdown browser check failed",
    "password_bypass": "Proctor override used",
    "left_mid_test": "Left the test before submitting",
    "next_question": "Moved to the next question",
}
EVENT_ATTENTION = {
    "focus_lost", "fullscreen_exit", "copy_blocked", "paste_blocked", "print_blocked", "ip_change",
    "device_change", "device_blocked", "session_hijack_blocked", "locked", "lockdown_refused", "left_mid_test",
}


class AttemptEvent(db.Model):
    """Integrity timeline of an attempt: starts, device and network changes, focus losses, proctor actions."""

    __tablename__ = "attempt_events"

    id = db.Column(db.Integer, primary_key=True)
    attempt_id = db.Column(db.Integer, db.ForeignKey("attempts.id", ondelete="CASCADE"), nullable=False, index=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    kind = db.Column(db.String(40), nullable=False)
    detail = db.Column(db.String(300), nullable=False, default="")
    ip = db.Column(db.String(64), nullable=False, default="")

    attempt = db.relationship("Attempt", back_populates="events")


class Accommodation(db.Model):
    """Per-student exceptions for one assessment: extra time and extra attempts."""

    __tablename__ = "accommodations"
    __table_args__ = (db.UniqueConstraint("assessment_id", "user_id"),)

    id = db.Column(db.Integer, primary_key=True)
    assessment_id = db.Column(db.Integer, db.ForeignKey("assessments.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    extra_minutes = db.Column(db.Integer, nullable=False, default=0)
    extra_attempts = db.Column(db.Integer, nullable=False, default=0)

    assessment = db.relationship("Assessment", backref=db.backref("accommodations", cascade="all, delete-orphan"))
    user = db.relationship("User")


class AssessmentPdf(db.Model):
    """The PDF a test was made from. The answer key is entered against its question numbers."""

    __tablename__ = "assessment_pdfs"

    id = db.Column(db.Integer, primary_key=True)
    assessment_id = db.Column(db.Integer, db.ForeignKey("assessments.id", ondelete="CASCADE"), nullable=False, unique=True)
    filename = db.Column(db.String(255), nullable=False, default="test.pdf")
    size = db.Column(db.Integer, nullable=False, default=0)
    sha256 = db.Column(db.String(64), nullable=False, default="")
    pages = db.Column(db.Integer, nullable=False, default=0)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    data = db.deferred(db.Column(db.LargeBinary, nullable=False))  # the original file, for printing

    assessment = db.relationship("Assessment", backref=db.backref("pdf", uselist=False, cascade="all, delete-orphan"))


class PdfPage(db.Model):
    """One page of the PDF drawn as a JPEG. Students see these, never the PDF file itself."""

    __tablename__ = "assessment_pdf_pages"
    __table_args__ = (db.UniqueConstraint("assessment_id", "page"),)

    id = db.Column(db.Integer, primary_key=True)
    assessment_id = db.Column(db.Integer, db.ForeignKey("assessments.id", ondelete="CASCADE"), nullable=False, index=True)
    page = db.Column(db.Integer, nullable=False)
    width = db.Column(db.Integer, nullable=False, default=0)
    height = db.Column(db.Integer, nullable=False, default=0)
    data = db.deferred(db.Column(db.LargeBinary, nullable=False))

    assessment = db.relationship(
        "Assessment", backref=db.backref("pdf_pages", cascade="all, delete-orphan", order_by="PdfPage.page")
    )


class PortalFailure(db.Model):
    """Failed test-portal sign-ins, for throttling (old rows are pruned)."""

    __tablename__ = "portal_failures"

    id = db.Column(db.Integer, primary_key=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)
    ip = db.Column(db.String(64), nullable=False, index=True)
    scope = db.Column(db.String(120), nullable=False, default="", index=True)  # e.g. "pin:12:34"


# --------------------------------------------------------------------------- rubrics


class Rubric(db.Model):
    """A scoring rubric: criteria (rows), each with performance levels worth points."""

    __tablename__ = "rubrics"

    id = db.Column(db.Integer, primary_key=True)
    owner_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"))
    title = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text, nullable=False, default="")
    shared = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)

    owner = db.relationship("User")
    criteria = db.relationship("RubricCriterion", back_populates="rubric", cascade="all, delete-orphan", order_by="RubricCriterion.position")

    @property
    def max_points(self):
        return sum(c.max_points for c in self.criteria)

    @property
    def level_count(self):
        return max((len(c.get_levels()) for c in self.criteria), default=0)


class RubricCriterion(db.Model):
    __tablename__ = "rubric_criteria"

    id = db.Column(db.Integer, primary_key=True)
    rubric_id = db.Column(db.Integer, db.ForeignKey("rubrics.id", ondelete="CASCADE"), nullable=False)
    position = db.Column(db.Integer, nullable=False, default=0)
    title = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text, nullable=False, default="")
    standard_id = db.Column(db.Integer, db.ForeignKey("standards.id", ondelete="SET NULL"))
    # Performance levels, best first: [{"label": "Exemplary", "points": 4, "descriptor": "..."}, ...]
    levels = db.Column(db.Text, nullable=False, default="[]")

    rubric = db.relationship("Rubric", back_populates="criteria")
    standard = db.relationship("Standard")

    def get_levels(self):
        try:
            data = json.loads(self.levels or "[]")
        except (ValueError, TypeError):
            return []
        return data if isinstance(data, list) else []

    def set_levels(self, levels):
        self.levels = json.dumps(levels)

    @property
    def max_points(self):
        return max((float(level.get("points") or 0) for level in self.get_levels()), default=0.0)


# --------------------------------------------------------------------------- question media


MEDIA_KINDS = {"image": "Image", "audio": "Audio", "video": "Video"}


class QuestionMedia(db.Model):
    """An image, sound or video shown with a question (stored in the database, never as a public file)."""

    __tablename__ = "question_media"

    id = db.Column(db.Integer, primary_key=True)
    question_id = db.Column(db.Integer, db.ForeignKey("questions.id", ondelete="CASCADE"), nullable=False, index=True)
    position = db.Column(db.Integer, nullable=False, default=0)
    kind = db.Column(db.String(10), nullable=False)  # image | audio | video
    mimetype = db.Column(db.String(60), nullable=False)
    filename = db.Column(db.String(255), nullable=False, default="")
    alt_text = db.Column(db.String(500), nullable=False, default="")
    size = db.Column(db.Integer, nullable=False, default=0)
    data = db.Column(db.LargeBinary, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    question = db.relationship("Question", back_populates="media")


# --------------------------------------------------------------------------- student growth (SLO)


GROWTH_METHODS = {
    "points": "Pre-test score plus a fixed number of percentage points",
    "gap": "Close a share of the gap between the pre-test score and 100%",
    "bands": "Targets by pre-test score band (clusters of students)",
    "manual": "Set each student's target by hand",
}
GROWTH_STATUSES = {"draft": "Draft", "submitted": "Waiting for approval", "approved": "Approved", "returned": "Returned for changes"}


class GrowthPlan(db.Model):
    """A student learning objective: pre-test, post-test and a growth target for each student."""

    __tablename__ = "growth_plans"

    id = db.Column(db.Integer, primary_key=True)
    course_id = db.Column(db.Integer, db.ForeignKey("courses.id", ondelete="CASCADE"), nullable=False, index=True)
    owner_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"))
    title = db.Column(db.String(200), nullable=False)
    pre_assessment_id = db.Column(db.Integer, db.ForeignKey("assessments.id", ondelete="SET NULL"))
    post_assessment_id = db.Column(db.Integer, db.ForeignKey("assessments.id", ondelete="SET NULL"))
    method = db.Column(db.String(10), nullable=False, default="gap")
    method_value = db.Column(db.Float, nullable=False, default=50.0)  # points, or percent of the gap
    bands = db.Column(db.Text, nullable=False, default="[]")  # [[low, high, target], ...] in percent
    rationale = db.Column(db.Text, nullable=False, default="")
    reflection = db.Column(db.Text, nullable=False, default="")
    status = db.Column(db.String(10), nullable=False, default="draft")
    reviewer_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"))
    review_comment = db.Column(db.Text, nullable=False, default="")
    reviewed_at = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)

    course = db.relationship("Course")
    owner = db.relationship("User", foreign_keys=[owner_id])
    reviewer = db.relationship("User", foreign_keys=[reviewer_id])
    pre_assessment = db.relationship("Assessment", foreign_keys=[pre_assessment_id])
    post_assessment = db.relationship("Assessment", foreign_keys=[post_assessment_id])
    targets = db.relationship("GrowthTarget", back_populates="plan", cascade="all, delete-orphan")

    def get_bands(self):
        try:
            data = json.loads(self.bands or "[]")
        except (ValueError, TypeError):
            return []
        return [b for b in data if isinstance(b, list) and len(b) == 3]

    @property
    def editable(self):
        return self.status in ("draft", "returned")


class GrowthTarget(db.Model):
    __tablename__ = "growth_targets"
    __table_args__ = (db.UniqueConstraint("plan_id", "user_id"),)

    id = db.Column(db.Integer, primary_key=True)
    plan_id = db.Column(db.Integer, db.ForeignKey("growth_plans.id", ondelete="CASCADE"), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    target = db.Column(db.Float, nullable=False)  # percent on the post-test
    manual = db.Column(db.Boolean, nullable=False, default=False)  # set by hand: not recalculated

    plan = db.relationship("GrowthPlan", back_populates="targets")
    user = db.relationship("User")


# --------------------------------------------------------------------------- intervention groups and goals

group_members = db.Table(
    "student_group_members",
    db.Column("group_id", db.Integer, db.ForeignKey("student_groups.id", ondelete="CASCADE"), primary_key=True),
    db.Column("user_id", db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
)

GROUP_KINDS = {"intervention": "Intervention", "enrichment": "Enrichment", "other": "Other"}


class StudentGroup(db.Model):
    """Students in a course grouped for intervention or enrichment (PLC: who needs what next)."""

    __tablename__ = "student_groups"

    id = db.Column(db.Integer, primary_key=True)
    course_id = db.Column(db.Integer, db.ForeignKey("courses.id", ondelete="CASCADE"), nullable=False, index=True)
    name = db.Column(db.String(120), nullable=False)
    kind = db.Column(db.String(20), nullable=False, default="intervention")
    standard_id = db.Column(db.Integer, db.ForeignKey("standards.id", ondelete="SET NULL"))
    notes = db.Column(db.Text, nullable=False, default="")
    created_by_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"))
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    course = db.relationship("Course")
    standard = db.relationship("Standard")
    created_by = db.relationship("User", foreign_keys=[created_by_id])
    members = db.relationship("User", secondary=group_members)


class StudentGoal(db.Model):
    """A goal a student sets for themselves in the test portal: a score to reach overall or on a standard."""

    __tablename__ = "student_goals"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    course_id = db.Column(db.Integer, db.ForeignKey("courses.id", ondelete="CASCADE"), nullable=False)
    standard_id = db.Column(db.Integer, db.ForeignKey("standards.id", ondelete="CASCADE"))  # None = overall average
    target = db.Column(db.Float, nullable=False)
    note = db.Column(db.String(300), nullable=False, default="")
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    user = db.relationship("User")
    course = db.relationship("Course")
    standard = db.relationship("Standard")
