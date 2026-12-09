# Scholar System for YunoHost

Standards-based assessment, online/paper testing and mastery tracking for **MindAccel University**, packaged for [YunoHost](https://yunohost.org).

![Assessment builder](doc/screenshots/04-builder.png)

## Overview

Scholar System is a self-hosted testing platform in the spirit of Mastery Manager:

- **Question bank** — multiple choice, multiple select, true/false, short answer, numeric and essay questions, aligned to standards / learning outcomes, shared between instructors, CSV import.
- **Assessments** — availability windows, time limits, attempt limits, access codes, shuffling, results-release policy.
- **Separate test portal for students** (the site root, e.g. `quiz.example.org/`) — students have no account: they enter the test code and their student ID, confirm who they are (optionally with a personal PIN), and take the test. Everything for instructors and administrators lives under `/staff` (`quiz.example.org/staff`).
- **Online testing** — autosave, server-enforced timer with auto-submit, question navigator, flag for review.
- **iPad-ready test security** — beyond what Pear Assessment offers: the test hides when another app is opened beside it (Split View, Stage Manager) and counts it as leaving; iPad text tools (Look Up, Translate, Search Web, Share) and drag-and-drop from other apps are blocked; paste through the iPad keyboard is blocked; spell check, autocorrect and word suggestions can be switched off; the test can pause when the device changes networks; Safe Exam Browser tests always carry a quit password, which is what makes SEB lock an iPad into Apple's assessment mode.
- **Lockdown browser** — an assessment can require [Safe Exam Browser](https://safeexambrowser.org) (Windows, macOS, iPad). Scholar generates the SEB settings file for the test and lets a browser in only when it proves (Config Key, per the SEB specification; request headers on Windows, the SEB JavaScript API on macOS/iPad) that it runs exactly those settings. Optional quit password and extra keys.
- **Test security, set per assessment** — rotating test codes, PIN identity check with a proctor override, a password to begin (fixed, or rotating every few minutes on the proctor's screen), proctor admission, one device per attempt, complete in one sitting, restricted question navigation (one at a time, no going back), full-screen requirement, copy/paste/print blocking, a name watermark, pausing after the student leaves the test too often (with a grace period and a warning on return), stopping the clock while paused, network (IP range) allowlists and a late-start limit; per-student extra time and extra attempts. A live **Proctor** page lets instructors admit, pause, resume, add time, force-submit and move students between devices; every event lands in the attempt's integrity timeline.
- **Tests from a PDF** — upload the test exactly as it is and simply type in the correct answers: paste the key (`1.B 2.D 3.A`, or `BDACC`) or tap the right letter beside the PDF. Choice, select-all, true/false, number and word answers are supported. Students see the PDF pages next to their answer bubbles in the test portal (as images, never the file itself), or you print the PDF and scan answer sheets; marking, analytics and security settings work as for any assessment.
- **Paper testing with phone scanning** — print a full-page answer sheet for each student (longer tests continue on more pages), then hold the completed sheets up to a phone or laptop camera. Scholar outlines each sheet, takes the photo by itself once it is steady, identifies the student and page from the code printed on it, reads the bubbles (light pencil, uneven light and curled paper included) and records the clear ones straight away; for anything it is unsure about it shows a picture of just that question with its best guess, and you tap the bubble that is filled in. A checklist shows who is still to scan. Keyed entry (`A`, `AC`, `T`) and CSV import are still there.
- **Grading** — automatic scoring, essay grading queue (by student or by question), overrides with feedback, automatic re-scoring when a key is corrected.
- **Reports** — score distribution, item analysis (p-value, point-biserial, D-index, distractors, Cronbach's α / KR-20, SEM), gradebook, standards-mastery heat map, student reports, CSV exports everywhere.
- **Per-test analytics** — percentiles and skew, reliability (α, split-half, SEM in plain words), a difficulty × discrimination map, questions to review, time-on-test and score-versus-time, mastery spread per standard, z-scores and percentile ranks, and integrity signals (leaving the page, device and network changes, rapid low-scoring finishes, pairs sharing unusually many identical wrong answers).
- **Sample library** — 25 questions and 3 exams for every unit of 24 typical U.S. high-school courses (math, science, English, social studies, Spanish, computer science, personal finance, health), loaded with one click.
- **Rubrics** — build rubrics (criteria × performance levels with descriptors), share them, and score essays and performance tasks criterion by criterion with feedback on each; every criterion can count toward its own standard. Print rubrics, or one score sheet per student for scoring on paper.
- **Richer questions** — images, sound and video in questions (checked by content, served only to the right students), plus matching and ordering questions.
- **Import from other programs** — ExamView (via its Blackboard or QTI export), any QTI 1.2/2.x file or package, Moodle GIFT and Aiken files, besides CSV.
- **Local cut scores** — each standard can have its own “mastered” and “approaching” percentages.
- **Student growth (SLO)** — pair a pre-test with a post-test, give each student a growth target (by points, by closing part of the gap, by score band, or by hand), add a rationale, submit for an administrator's approval, then see who met their target, the teacher rating and a reflection; administrators get a teacher proficiency report.
- **PLC tools** — intervention and enrichment groups (with students suggested from standards mastery) whose progress is followed test by test, and a trends report flagging students whose scores are rising or falling.
- **Students own their results** — a “My progress” page in the test portal with their standards levels and test scores (only results they are allowed to see) where they set their own goals, which teachers see.
- **Retakes** — once a test has closed, a teacher can let students sign in again with the same test code and student ID, see which of their answers were right and wrong (and, if chosen, the correct answers), and retake it with their earlier answers filled in. Retakes are either for practice (never change a grade) or count toward the grade; the number of retakes, the window they are open and the correct-answer reveal are set per assessment.
- **Fixing a question after the test** — on the item analysis page, give everyone full credit for a question that turned out wrong, or drop it from the test; every attempt is re-scored at once (and the new grades go to RosarioSIS).
- **Letter grades** — an optional grade scale (A 90, B 80, …) puts letters beside percentages in results, gradebooks, student reports and exports.
- **Staff-site security** — two-step sign-in with any authenticator app and one-time recovery codes (optional or required for all staff), sign-in throttling per account and address on top of fail2ban, sessions that end after inactivity and when a password, role or two-step setting changes, “sign out everywhere”, stronger password rules, a strict Content-Security-Policy, and a Security page for administrators. API tokens can expire, be read-only and be tied to the other server's address.
- **Administration** — roles, CSV user/roster import, mastery thresholds, time zone, audit log.
- **RosarioSIS link** — with the [RosarioSIS Scholar plugin](https://github.com/GZPlaz/RosarioSIS-scholar-plugin), course periods become Scholar courses with their rosters, and test results land in the RosarioSIS gradebook by themselves, within seconds of any change: grading finished, a score overridden, a key corrected, a sheet scanned, an attempt deleted. Scholar writes every grade change to a change log in the same transaction and pushes a signed notification to the plugin (with retries, and a change feed the plugin also polls). The plugin talks to a small token-protected JSON API (`/api/v1`).

| Taking a test | Reviewing a marked paper | Standards mastery | Item analysis |
|---|---|---|---|
| ![](doc/screenshots/13-take.png) | ![](doc/screenshots/14-review.png) | ![](doc/screenshots/07-mastery.png) | ![](doc/screenshots/06-analysis.png) |

### Design

The interface is modelled on the paperwork of the exam room: answer sheets printed in dropout-green ink, graphite pencil marks, the grader's red pen, and exam papers set in a scientific serif. Choices are answer bubbles you fill in; questions are set in STIX Two Text and the interface in Public Sans (both SIL OFL, bundled in `static/fonts/`, no CDN). The full design contract (colours, type, layout rules, and the defaults it deliberately avoids) is in [DESIGN.md](DESIGN.md).

## YunoHost integration

| | |
|---|---|
| Multi-instance | ✅ |
| LDAP (YunoHost accounts) | ✅ sign in with the YunoHost username/password |
| SSO (SSOwat) | ✅ users signed into the portal are logged in automatically |
| Local accounts | ✅ for staff without a YunoHost account |
| Student test portal | ✅ the site root, always public; students need no account |
| Staff site | ✅ `/staff` (own YunoHost permission and portal tile) |
| Backup / restore | ✅ (PostgreSQL dump + install dir) |
| Change URL | ✅ |
| fail2ban | ✅ failed sign-ins are banned |
| Integration API | ✅ `/api/v1`, bearer tokens; its own `api` permission lets server-to-server calls past the portal |
| Stack | Python 3 (Flask, SQLAlchemy) · gunicorn · PostgreSQL · nginx |

Requires YunoHost ≥ 12.0.9 (Debian 12, packaging v2, helpers 2.1).

## Installation

```bash
sudo yunohost app install https://github.com/GZPlaz/scholar-system_ynh
```

You'll be asked for the domain and path (default `/scholar`), who may access the app, the YunoHost user who becomes the first administrator, and your institution name. The install downloads the Python dependencies from PyPI, so the server needs outbound internet access during install/upgrade.

Upgrade:

```bash
sudo yunohost app upgrade scholar-system -u https://github.com/GZPlaz/scholar-system_ynh
```

See [doc/ADMIN.md](doc/ADMIN.md) for first steps, access-control choices and command-line tools.

## Repository layout

```
manifest.toml        YunoHost v2 manifest (resources: user, dir, port, apt, PostgreSQL, permissions)
conf/                nginx, systemd, gunicorn and app configuration templates
scripts/             install / remove / upgrade / backup / restore / change_url
sources/             the application itself (Flask package `scholar`, manage.py, wsgi.py)
DESIGN.md            the UI design contract every template follows
tests/               end-to-end test suite (pytest)
doc/                 YunoHost description, admin docs, screenshots
```

## Development

```bash
python3 -m venv .venv && .venv/bin/pip install -r sources/requirements.txt pytest
.venv/bin/pytest -q tests                                   # SQLite
SCHOLAR_TEST_DATABASE_URL=postgresql+psycopg2://user:pw@localhost/scholar_test .venv/bin/pytest -q tests

cd sources
../.venv/bin/python manage.py init-db
../.venv/bin/python manage.py create-local-admin admin --password changeme123
../.venv/bin/python manage.py seed-demo
../.venv/bin/flask --app wsgi run --debug    # http://127.0.0.1:5000
```

Without a `scholar.env` file the app uses a local SQLite database (`sources/scholar-dev.sqlite3`) and disables LDAP/SSO.

## License

MIT — see [LICENSE](LICENSE).
