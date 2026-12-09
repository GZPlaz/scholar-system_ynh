### First steps

1. Open the app and sign in as the administrator you chose during installation (YunoHost portal or your YunoHost username and password).
2. In **Administration → Settings**, check the institution name, time zone and mastery thresholds.
3. Add instructors in **Administration → Users** (YunoHost accounts or local accounts). Unknown YunoHost users can't sign in unless you allow them to become instructors in **Administration → Settings**.
4. Add students. Students have **no account and no password**: a student is a name and a student ID. Instructors add them on a course's **Roster** (one by one or from a CSV with `student_id` and `name`), administrators via **Administration → Import users**, and the RosarioSIS plugin syncs them automatically.

### Who can reach the app

- The **test portal** is the front page, `https://__DOMAIN____PATH__/`. The main permission is always open to visitors, because students have no YunoHost account. It never accepts a staff session, and students can never sign in to the staff site.
- The **staff site** is `https://__DOMAIN____PATH__/staff`, with its own YunoHost permission and portal tile (`staff`). With **visitors** (default), local staff accounts can sign in; set it to **all_users** (or a group) in the YunoHost admin to restrict it to YunoHost users. YunoHost users already signed into the portal are logged in automatically.
- The integration API stays at `https://__DOMAIN____PATH__/api/v1` (its own `api` permission), so connected systems don't depend on the staff layout.
- Addresses used before version 1.5 (`/courses/…`, `/login`, `/test/…`) redirect to the new ones, so bookmarks keep working. Students who downloaded an assessment's Safe Exam Browser file before 1.5 need the new file (its start page changed): the portal offers it.

### Test portal and test security

1. A student opens the front page, types the assessment's **test code** (on the Proctor tab; regenerate it any time) and their **student ID**.
2. Scholar shows the first name and last initial for that ID; the student confirms it's them. If the assessment asks for a **PIN**, they type their personal PIN too. Give out PINs from the course roster (**Test-portal PINs**): they are stored hashed and shown once, on printable slips.
3. If the assessment requires **proctor admission**, the student waits until a proctor lets them in on the **Proctor** tab.

Each assessment's **Settings → Test-taking security** controls: the identity check (name or name + PIN), proctor admission, one device per attempt, full screen, copy/paste/print blocking, the name watermark, how many times a student may leave the test before it pauses, allowed networks (IP ranges, e.g. the campus range) and a late-start limit, alongside the time limit, availability window and attempts.

Further options, per assessment:

- **Password to begin**: a fixed password you give in the room, or one that changes every few minutes and is shown on the Proctor tab (the previous one stays valid for one more period), so only students in the room can start.
- **Proctor override password**: lets a proctor at a student's side sign them in without their PIN. Each use is recorded.
- **Complete in one sitting**: if a student signs in again or goes silent for two minutes before submitting, the test pauses until a proctor lets them continue. A proctor's own "Sign out" (to move a student to another device) doesn't count.
- **Restrict question navigation**: one question at a time; once a student moves on, the server refuses changes to earlier answers.
- **Ignore short absences** (seconds): exits shorter than this are recorded but don't count toward the pause; students see how many exits they have left when they come back.
- **Stop the clock while paused**: the paused minutes are given back when the proctor lets the student continue.
- **Accommodations** (Proctor tab): extra minutes and one more attempt, per student.

### Lockdown browser (Safe Exam Browser)

Choose **Require Safe Exam Browser** under **Settings → Lockdown browser**. Scholar then generates the SEB settings file for the assessment (`/seb/<test code>.seb`): start page, full screen, no spell check, no right click or screenshots, no virtual machines, cookies cleared at start and end, and an optional **quit password** for proctors.

Students who open the test in an ordinary browser see instructions and an "Open in Safe Exam Browser" button that launches SEB with these settings (they install SEB once from safeexambrowser.org). Inside SEB they enter the code and student ID again.

Every request is checked against the settings' **Config Key**, computed as the SEB specification describes: SEB for Windows sends it (hashed with each URL) in the `X-SafeExamBrowser-ConfigKeyHash` header; SEB for macOS and iPad can't send headers, so the page reads it from SEB's JavaScript API and Scholar checks it once, after which the session is bound to that browser. Changing the lockdown settings changes the key: students simply open the test again from the portal.

Limits: Chromebooks can't run SEB. The Config Key proves the settings, not the SEB program itself, and the settings file is downloadable by anyone with the test code, so a determined, technical student could imitate it. For more assurance, add the **Browser Exam Keys** of your exam computers (shown in SEB's settings tool) under "Also accept these keys" and tick **Accept only these keys**, so the generated key alone no longer opens the test; and keep a proctor in the room.

What the server enforces regardless of the browser: the time limit and closing time, the attempt limit, network allowlist, late start, one device per attempt, PIN throttling (5 wrong PINs per student per 15 minutes) and code/ID guessing limits (60 per network per 15 minutes; classrooms share an address, so this never bans anyone at the firewall). Portal sessions are random tokens stored hashed, rotated after the identity check, bound to the browser, in an HttpOnly SameSite=Strict cookie, with a strict Content Security Policy.

What the browser reports (full screen, leaving the page, copy/paste attempts) is recorded and counted on the server; past the limit the server pauses the attempt. A browser can't prove that nobody uses a second device, so for high-stakes exams combine these settings with a proctor in the room, proctor admission and PINs.

### Tests from a PDF

On a course page choose **From a PDF** (or *Create an assessment → Start from a PDF instead*). Upload the test exactly as you have it (up to 25 MB and 60 pages, not password-protected), give it a title and a guess of how many questions it has.

On the **Answer key** page the PDF is on the left and one row per question on the right. The fastest way is **Paste the answers**: type or paste the key as `1.B 2.D 3.A`, as lines (`1 B`), or just the letters in order (`BDACCBAD` or `B D A C C`). `AC` means “select all: A and C”, `T`/`F` are true/false, a number becomes a number question and a word a short-answer question. Scholar picks each row's type for you; you can also tap the correct letter, change a row's type (one answer, select all, true/false, a number with an allowed error, a word or phrase with several accepted spellings separated by `|`, or graded by hand) and give questions different points. Save, check the key against the PDF, publish.

Students see the PDF pages as images beside their answer bubbles in the test portal. They never receive the PDF file, the pages are served only while their attempt is running (not when it is paused or finished), and the watermark and the other security settings apply. For a paper test, **Paper and printing** gives the PDF to print and the usual answer sheets to scan.

Things to know: question order and answer letters follow the PDF, so shuffling and one-question-at-a-time are off for these tests; to change the questions you use the Answer key page (not the question bank); once students have started you can still correct answers and points (everyone is re-scored) but not add, remove or retype questions; *Replace the PDF* keeps the key; copies of a PDF test get their own key.

### Scanning answer sheets

Scanning uses OpenCV, which installs from prebuilt packages on x86_64 and 64-bit ARM servers. On 32-bit ARM (armhf) it is skipped: the app works normally and paper answers are typed in instead.

**Scanning with the camera.** On a course's *Paper and printing → Scan answer sheets* page choose **Scan with the camera** (the browser asks for camera access once; it needs the HTTPS address, which a YunoHost site has). Hold each sheet in front of the camera: Scholar outlines it in green, takes the photo as soon as it is steady, and shows who the sheet belongs to and how many answers it read. Slide the next sheet in. A checklist shows how many students are done and who is left. Clear sheets are recorded by themselves (untick the box to review them first); sheets with something doubtful say how many answers to check, and **Check now** opens just those questions as pictures with Scholar's best guess already selected, so you tap the bubble that is filled in. A second photo of a page that is already recorded with the same answers changes nothing.

**Choosing photos instead.** *Choose photos* uploads files (several at once; the same reading and options apply), for example photos taken earlier or scans from a copier.

How well it reads: the printed rings are green and the reader looks at the brightest colour channel, so only pencil, pen and the black squares count. It measures each bubble against an empty bubble on the same sheet and against how firmly *that* student marks, so light pencil is read as confidently as dark; it corrects for curled paper; and it never drops a faint mark quietly: a light mark, a half-erased answer, or two filled bubbles is shown for a look with a guess. Questions read as blank are listed in the result, so a missed mark can't slip through unnoticed.

Tips for instructors:

- Print answer sheets at 100% (actual size) on A4 or US Letter. Printing several times is fine; each student keeps the same sheet code.
- Good, even light and all four black corner squares in the picture; any angle and either way up is fine. Fill the camera view with the sheet: a photo where the sheet is too small (under about 2.8 pixels per millimetre) is refused, and below 3.3 the result carries a "move closer" note. If a corner is hidden, the message says which one.
- Students should fill bubbles firmly with a pencil or pen; ticks and dots are still found but are shown for a look.
- A photo is stored after it is straightened (about 200 KB), so you can always see what a recorded answer was based on.
- Uploads are limited to 25 MB per photo; the scan page shrinks photos in the browser before sending them.

### Rubrics, media and new question types

- **Rubrics** (top menu): name the performance levels and their points once (for example Exemplary 4 … Beginning 1), then add a row per criterion, describe each level, and optionally align the criterion to a standard. Shared rubrics can be used and copied by every instructor; only the owner (or an administrator) edits one. On an essay question, choose **Score with a rubric**. When grading, pick a level per criterion and leave feedback on each; the points are scaled to the question's points (type a number in the points box only to override). Each criterion's points count toward its standard in mastery reports. Changing a rubric's points re-scores what was scored with it. **Print** gives a blank rubric; an assessment with rubric questions offers **Rubric score sheets**, one page per student and question, for scoring on paper (enter the scores afterwards; scanning rubric sheets is not supported).
- **Images, sound and video**: on the question form, add PNG, JPEG, GIF or WebP images, MP3/M4A/WAV/OGG sound or MP4/WebM video (15 MB each, 6 per question), with a description for screen readers. Files are kept in the database, checked by their content (SVG and HTML are refused), and shown to students only while they take a test that contains the question, or review it once results are visible.
- **Matching** (one pair per line, `item = its match`; students pick each match from a list) and **ordering** (items in the correct order; students see them shuffled and give each its place). Both can give partial credit. On paper answer sheets they are scored by hand, like essays.

### Importing questions from other programs

**Question bank → Import** accepts, besides CSV: ExamView files exported with *File → Export → Blackboard 6.0–9.x* or *QTI*, any QTI 1.2 or 2.x file or zip package (Blackboard, Canvas, many publishers), Moodle GIFT and Aiken text files. Multiple choice, multiple select, true/false, short answer, numeric, essay, matching and ordering questions come in with their keys and points; pictures inside the original are not carried over. You can give all imported questions a topic and standards in one go. Quia has no standard export format, so Quia tests can't be imported directly.

### Cut scores per standard

A standard's edit page has **“Mastered” at or above** and **“Approaching” at or above**. Leave them empty to use the school-wide thresholds (Administration → Settings). The standards CSV import accepts `mastery_cut` and `approaching_cut` columns.

### Student growth (student learning objectives)

On a course's **Student growth** tab, create a plan: choose the pre-test and post-test, how targets are set (pre-test score plus some points; closing a share of the gap to 100%; score bands such as `0 40 60` meaning pre-test 0–40% → target 60%; or by hand) and write the rationale. Saving works out each student's target from their fully graded pre-test score; you can type over any target. **Submit for approval** sends it to administrators (**Administration → Student growth**), who approve it or return it with a comment. After the post-test the plan shows each student's growth and whether they met their target, the share who did and the teacher rating (Exceeds from 90%, Meets from 75%, Partially from 50%), and takes the teacher's reflection. Administrators get a **teacher proficiency report** across approved plans (also as CSV).

### Groups, trends and student goals

- **Groups** (course tab): choose a standard and “who haven't mastered it” (or “who have”) to pre-select those students, name the intervention or enrichment group and write the plan. A group page follows its members test by test, on the group's standard or overall, with the change per test.
- **Trends** (course tab): every student's score on each test in order, the change per test, and whether they are rising, steady or falling (3 points or more per test). Filter to “falling” to see who needs attention; CSV available.
- **My progress** (test portal): students see their standards levels and test scores in the course (only from tests whose results they may already see) and set goals (“reach 85% on ALG.2”). Teachers see the goals on the student report and the trends page.

### Sample library

**Administration → Sample library** offers ready-made content for the courses of a typical U.S. public high school: Algebra 1, Geometry, Algebra 2, Precalculus, Calculus, Statistics, Biology, Chemistry, Physics, Earth and Space Science, English 9 to 12, U.S. History, World History, U.S. Government and Civics, Economics, World Geography, Spanish 1 and 2, Computer Science Principles, Personal Finance and Health. Each unit of each course has 25 questions (14 multiple choice, 3 true/false, 2 select-all, 2 short or numeric answer, a matching and an ordering question, and 2 essays) and 3 exams (Quiz A and Quiz B, which share no questions, and a Unit test with all 25).

Tick the courses and click **Load**. For each unit Scholar adds a standard (for example `ALG1.U02`), the questions to the shared question bank and, in a sample course (`SAMPLE-ALG1`), the three exams as drafts. Every teacher can open and manage sample courses without being added as an instructor. Teachers open an exam, **Duplicate** it into their own course and adjust it, or pick questions from the bank. Loading again never makes copies. From the command line: `flask load-samples` (everything) or `flask load-samples ALG1 BIO`.

The questions were written by an AI model (Claude Haiku), checked automatically for format and answer-key shape, then reviewed a second time by the same model working every question out before comparing it with its key. That review fixed 6 wrong keys and about a dozen ambiguous choices or wrong explanations. Spanish short answers require accent marks, and their stems say so. Read them before using them in a graded test, and fix any key you disagree with: Scholar re-scores attempts when a key changes.

### Retakes after the test

Under an assessment's **Settings → Retakes**, choose:

- **No retakes** (the default), **Retakes for practice** (a retake never changes a grade, in Scholar or in RosarioSIS) or **Retakes that count** (the grade follows the platform's best-or-latest-attempt setting; with *best*, a retake can only raise a grade).
- **Retakes open / close.** Empty means: open as soon as the test has closed, and stay open until you turn retakes off. Set times to give a revision week, for example.
- **Retakes per student** (0 = as many as they like) and whether each retake **starts with the student's earlier answers filled in** (the answers from their most recent submitted attempt; they can change any of them). The test's time limit applies to every retake.
- **Show the correct answers while retakes are open.** Whatever you choose, while retakes are open students can sign in again and see their score and which of their answers were right or wrong, even if results are otherwise hidden. Off, they do not see the answer key.

Students use the same test portal: after the test closes they sign in with the test code and student ID as before, and the page offers the retake and links their earlier attempts for review. All the test's security settings (PIN, password, full screen, Safe Exam Browser, network limits) still apply to a retake. A retake that counts is sent to RosarioSIS like any other new grade; a practice retake is marked *retake, practice* in the results and never reaches the gradebook.

### Test security compared with Pear Assessment

Everything Pear Assessment lists in its anti-cheating settings is in Scholar's assessment settings: shuffle questions and answer choices, a password to start (fixed, or rotating every few minutes like Pear's dynamic passwords), a proctor override password (Pear's bypass password), complete in one sitting (a proctor resumes a paused test), restricted question navigation, Safe Exam Browser required (with its settings file made for you and a quit password), full screen required with alerts and a pause after a set number of exits (with a grace period like Pear's 5 seconds), network (IP) limits, time limits with auto-submit, and a live proctor page. Scholar adds: per-student extra time and attempts, PIN identity checks, one device per attempt, a name watermark, copy/paste/print blocking, an integrity timeline per attempt, similarity and rapid-finish flags, and:

- **iPads**: Pear says its *Restrict Navigation Out of Test* doesn't work on iPads; Scholar's full-screen and leave-the-test rules do (tested in iPad emulation; we have no physical iPad, so try one before a high-stakes test). With **Hide the test while another app is open beside it** (on by default), opening Split View, Stage Manager or a second window beside the test hides the questions and counts as leaving. Look Up, Translate, Search Web and Share (from long-pressing question text), dragging text or pictures in or out, and pasting with the iPad keyboard's paste key are blocked.
- **Spell check, autocorrect and word suggestions off** for spelling and language tests (the browser follows this for spell check and autocorrect; the iPad keyboard's word suggestions may still show outside Safe Exam Browser).
- **Pause when the device changes networks**, for example an iPad switching from school Wi-Fi to a phone's hotspot.
- **Safe Exam Browser on iPad**: SEB only locks an iPad into Apple's Automatic Assessment Configuration (no other apps, no dictionary, autocorrect, predictive text or screenshots) when the test has a quit password. Scholar therefore always gives SEB tests one: yours, or one it chooses and shows on the settings and Proctor pages. Upgrading gives existing SEB tests one, which changes their settings file: students download it again.
- Chromebooks: Pear has its own kiosk app; Scholar has none. On Chromebooks use full screen with a pause after leaving, or a managed kiosk set up by your Google administrator.

For the strongest lock on iPads, Macs and Windows, require Safe Exam Browser.

### Security of the staff site

**Administration → Security** shows who can get in and how, and holds the rules.

- **Two-step sign-in.** Every instructor and administrator can turn it on under **My account → Two-step sign-in**: scan the QR code with any authenticator app (or type the key), enter the six-digit code, and save the ten recovery codes that are shown once. From then on a password sign-in also asks for the app's code; a recovery code works once in its place. Tick **Require two-step sign-in** to make it compulsory: staff without it are taken to the setup page when they sign in. It applies to sign-ins with a username and password (Scholar passwords and YunoHost passwords). People who arrive through the YunoHost portal are signed in by the portal and are not asked for a code. If someone loses their phone and their recovery codes, **Reset two-step** on the Security page lets them set it up again.
- **Wrong passwords and codes.** After 5 wrong tries for one account from one address within 15 minutes, that address must wait (20 for one account from anywhere, 40 from one address for any accounts). This works inside Scholar, in addition to fail2ban, which bans the address at the firewall. The Security page lists rejected sign-ins and lets you clear a hold.
- **Sessions.** Staff are signed out after 120 minutes without activity (change it, or set 0, on the Security page). Changing a password, a role, a sign-in method or two-step sign-in signs that account out of every other browser. **Sign out** next to an account, or **Sign everyone else out**, does it on demand.
- **Passwords** for Scholar accounts need 10 characters, must not be a common password and must not contain the person's name or username.
- **API tokens** (Administration → Integrations → *Limit this token*) can expire after a number of days, be read-only, and be accepted only from listed addresses. For the RosarioSIS plugin, listing the RosarioSIS server's address is a good idea; read-only is not, since the plugin sets rosters.
- **Browser protections.** Staff pages are sent with a Content-Security-Policy that only allows scripts from Scholar itself, are never cached, and can't be framed by other sites; over HTTPS, browsers are told to keep using HTTPS. Spreadsheet exports neutralise cells that a spreadsheet would run as formulas.

The two-step secrets live in Scholar's database (they have to be readable to check a code), so keep database backups as private as the server itself.

### Letter grades and fixing questions

- **Letter grades:** under **Administration → Settings → Letter grades**, enter one letter per line with the lowest percentage that earns it (`A 90`, `B 80`, …). Leave it empty for percentages only.
- **Fixing a question after the test:** on an assessment's **Item analysis** page, the **Scoring** column of each question offers *Full credit to all* (everyone gets the points, including students who skipped it) and *Drop* (the question no longer counts and the test is worth that much less). Both re-score every submitted attempt immediately and can be undone by choosing *Normal* again. A hand-entered score for that question is replaced while the fix is on.

### Connecting RosarioSIS

Scholar can be linked to a RosarioSIS student information system with the [RosarioSIS Scholar plugin](https://github.com/GZPlaz/RosarioSIS-scholar-plugin). Once linked, RosarioSIS course periods become Scholar courses (teacher and students included), and Scholar test results are written into the RosarioSIS gradebook.

1. In Scholar, open **Administration → Integrations** and create a token named “RosarioSIS”. Copy it: it is shown only once.
2. In RosarioSIS, install and activate the plugin, then enter Scholar's address (`https://__DOMAIN____PATH__`) and the token in its configuration.

#### Grades reach RosarioSIS the moment they change

Nothing needs to be clicked or opened. Whenever a grade can change in a course that is linked to RosarioSIS (a student submits, time runs out, an essay is graded, a score is overridden, an answer key or a question's points are corrected, a paper answer sheet is entered or scanned, a proctor force-submits, an attempt is deleted so a student can retake, a test is published or closed, or the “best or latest attempt” setting changes), Scholar writes a note of it in the same database transaction as the change itself, so no change is ever missed. A moment later (a short pause lets a burst of changes go out together) Scholar sends RosarioSIS one signed request, and the plugin copies that course's grades into the gradebook. Usually this takes two or three seconds.

- **Setup is automatic.** When the plugin's settings are saved in RosarioSIS, the plugin registers its address with Scholar and receives a signing secret. Nothing to type in Scholar. (You can also see and change the address under **Administration → Integrations → Instant grade updates**, send a test, or turn it off.)
- **Safe.** Each request is signed (HMAC-SHA256 over a timestamp and the body, with a secret only the two systems know); RosarioSIS refuses anything unsigned, wrongly signed or older than five minutes. Requests carry no grades, only “course X changed”: the plugin then asks Scholar for the results with its token.
- **Reliable.** If RosarioSIS can't be reached, Scholar tries again after 10 seconds, 30 seconds, 2, 10 and 30 minutes, then 1, 1 and 2 hours (about five hours in all); the Integrations page lists the latest changes and whether each was delivered. Independently, the plugin asks Scholar for missed changes (`GET /api/v1/changes`) at least once a minute whenever RosarioSIS is used, or from its cron job. A missed push therefore only delays a grade; it never loses one.
- **Scholar must be able to reach RosarioSIS.** The address is `https://<your RosarioSIS>/plugins/<plugin folder>/webhook.php`. If RosarioSIS sits behind the YunoHost portal that address is redirected to the login page; the plugin's Settings page then says so. Either let that one address through the portal, enter a different address for Scholar to use (plugin Settings), or rely on the plugin's cron job (every minute), in which case grades arrive within a minute.

The plugin calls `https://__DOMAIN____PATH__/api/v1/…`. The `api` permission (visitors, no portal redirect) lets these server-to-server requests through the YunoHost portal; every request still needs a valid token. Revoke a token in **Administration → Integrations** to cut access immediately.

Records the plugin creates carry an external ID such as `rosario:student:42`; a student's RosarioSIS student ID becomes their Scholar student ID, which they type in the test portal. The plugin's account type only concerns teachers: “YunoHost accounts” if they sign in with YunoHost, otherwise local accounts with the temporary passwords the plugin shows.

### Command-line tools

All commands run as the app user from the install directory (`__INSTALL_DIR__`):

```bash
cd __INSTALL_DIR__/app
sudo -u __APP__ env SCHOLAR_CONFIG=__INSTALL_DIR__/scholar.env __INSTALL_DIR__/venv/bin/python manage.py --help
```

- `create-local-admin USERNAME` — emergency local administrator with a temporary password (useful if LDAP/SSO is unavailable).
- `seed-demo` — loads a demo course with standards, questions and simulated results (`demo.instructor` / `instructor123`; students `MA2026001`…`MA2026008` take the demo test in the test portal with the code shown on its Proctor tab). Don't use it on a production instance, or delete the demo users and course afterwards.
- `upgrade-db` — applies database migrations (run automatically on upgrade).
- `create-api-token NAME` — creates an integration API token and prints it once (same as **Administration → Integrations**).

### Logs, backups

- Application log: `/var/log/__APP__/__APP__.log`.
- Backups made with YunoHost include the PostgreSQL database and the configuration.
