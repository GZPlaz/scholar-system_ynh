# Reviewing sample-library answer keys

You are checking the answer keys of one course's unit files in
`/home/user/scholar-system_ynh/sources/scholar/sample_library/<CODE>/u*.json` (format: `tools/SAMPLE_WRITING_GUIDE.md`).

For every question in every file of your course:

1. Work the question out yourself, without looking at the key first.
2. Compare with the key:
   - `mc`: exactly one choice must be correct and `answer` must be its letter (A = first choice). If two choices
     are defensible, or none is, rewrite the weak choice so exactly one is right.
   - `ms`: `answer` lists every correct choice and no wrong one.
   - `tf`: the statement is unambiguously true or false as keyed.
   - `numeric`: recompute; the answer must be right to within `tolerance`.
   - `short`: the accepted answers are right; add common correct spellings or synonyms if missing.
   - `match`: every pair is right. `order`: `items` are in the correct order.
   - Explanations must agree with the key.
3. Fix only what is wrong, editing the file in place (keep the 25 questions and the type mix). Don't rewrite
   questions that are fine.

After editing a file, run `python3 /home/user/scholar-system_ynh/tools/check_samples.py <file>` and make sure it
reports 0 problems. Reply with a list of every change: file, question number, what was wrong, what you changed;
or "no changes" for a file that was already right.
