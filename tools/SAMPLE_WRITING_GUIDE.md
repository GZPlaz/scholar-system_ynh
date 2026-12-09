# Writing sample-library units

Scholar ships a sample library of questions for U.S. public high-school courses. The courses and their
units are listed in `sources/scholar/sample_library/catalog.json`. Each unit is one JSON file:

    sources/scholar/sample_library/<CODE>/u<NN>.json      (NN = unit number with two digits: u01, u02, … u12)

## The file

```json
{
  "code": "ALG1",
  "unit": 2,
  "title": "Solving linear equations",
  "summary": "One sentence on what students learn in this unit.",
  "questions": [ ... exactly 25 questions ... ]
}
```

`title` is the unit name exactly as in catalog.json.

## The 25 questions: this exact mix

| type | how many | fields |
|---|---|---|
| `mc` multiple choice | 14 | `choices`: 4 strings (no "A." prefixes, no "all of the above"); `answer`: the letter of the one correct choice, `"A"`–`"D"` |
| `tf` true/false | 3 | `answer`: `true` or `false` |
| `ms` select all that apply | 2 | `choices`: 4 or 5 strings; `answer`: list of 2 or more letters, e.g. `["A", "C"]`, never all of them |
| `short` or `numeric` | 2 in total | `short`: `answer` = list of accepted answers, each 1–3 words, e.g. `["mitochondria", "mitochondrion"]`. `numeric`: `answer` = a number, optional `tolerance` (e.g. 0.01) |
| `match` matching | 1 | `pairs`: 4 or 5 `[left, right]` pairs, e.g. `[["Paris", "France"], ["Rome", "Italy"], …]`; every right side different |
| `order` ordering | 1 | `items`: 4 or 5 strings **in the correct order** (first to last / smallest to largest / earliest to latest) |
| `essay` written response | 2 | `points`: 4; `explanation`: what a full-credit answer must include (2–4 sentences) |

Every question has a `type` and a `stem` (the question text). Optional for every question: `points`
(default 1) and `explanation` (one or two sentences shown to students after the test: why the answer
is right). Give most `mc`, `ms`, `tf` and `numeric` questions a short explanation.

Example question objects:

```json
{"type": "mc", "stem": "Solve for x: 3x + 5 = 20", "choices": ["3", "5", "15", "25/3"], "answer": "B", "explanation": "Subtract 5 to get 3x = 15, then divide by 3."}
{"type": "tf", "stem": "The solution of 2x = 0 is x = 0.", "answer": true}
{"type": "ms", "stem": "Which equations have x = 4 as a solution? Select all that apply.", "choices": ["x + 1 = 5", "2x = 6", "x/2 = 2", "x − 4 = 1"], "answer": ["A", "C"]}
{"type": "numeric", "stem": "Solve for x: 5x − 7 = 18", "answer": 5, "tolerance": 0}
{"type": "short", "stem": "What is the name of the number in front of a variable, such as 7 in 7x?", "answer": ["coefficient"]}
{"type": "match", "stem": "Match each property with an example.", "pairs": [["Commutative", "a + b = b + a"], ["Associative", "(a + b) + c = a + (b + c)"], ["Distributive", "a(b + c) = ab + ac"], ["Identity", "a + 0 = a"]]}
{"type": "order", "stem": "Put the steps for solving 2(x + 3) = 14 in order.", "items": ["Distribute: 2x + 6 = 14", "Subtract 6: 2x = 8", "Divide by 2: x = 4", "Check: 2(4 + 3) = 14"]}
{"type": "essay", "points": 4, "stem": "Explain why dividing both sides of an inequality by a negative number reverses the inequality sign. Use an example.", "explanation": "Full credit: shows a numeric example (e.g. 2 < 3 becomes −2 > −3), explains that multiplying by a negative reverses order on the number line, and states the rule."}
```

## Quality rules

- Grade-appropriate for a typical U.S. public high school (Common Core math, NGSS science, C3 social
  studies, CCSS ELA). Cover the whole unit: vocabulary, procedures, reasoning, application. Mix easy,
  medium and hard (about 8 / 11 / 6).
- **Every answer key must be correct.** Work each problem out before you write it. For math and
  science, compute the answer yourself and check that exactly one `mc` choice is right; make the wrong
  choices common mistakes. For `numeric`, the answer must be exact or give a tolerance.
- For literature, ask about well-known, public-domain or very widely taught texts and about skills
  (theme, figurative language, rhetoric, grammar). Do not quote long copyrighted passages: you may
  write your own short passages.
- Plain text only: no HTML, no Markdown, no LaTeX. Write math like `x^2`, `√(x)`, `3/4`, `π`, `≤`.
- No two questions with the same stem. Keep stems under ~400 characters.
- Valid JSON (UTF-8, double quotes, no trailing commas, no comments).

## Check your files

After writing each file, run:

    python3 /home/user/scholar-system_ynh/tools/check_samples.py /home/user/scholar-system_ynh/sources/scholar/sample_library/<CODE>/u<NN>.json

and fix every problem it prints until it reports `0 problem(s)`.
