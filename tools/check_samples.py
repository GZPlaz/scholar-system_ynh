#!/usr/bin/env python3
"""Check sample-library unit files (sources/scholar/sample_library/<CODE>/uNN.json).

Usage: python3 tools/check_samples.py FILE_OR_DIR [...]
Prints one line per problem and exits 1 if there is any. Each file must hold exactly 25 questions
with the required mix of types, and every answer key must have the right shape.
"""
import json
import pathlib
import sys

MIX = {"mc": 14, "tf": 3, "ms": 2, "match": 1, "order": 1, "essay": 2}  # plus 2 of short/numeric
LETTERS = "ABCDEFGH"


def check_question(q, where):
    problems = []
    kind = q.get("type")
    stem = q.get("stem")
    if not isinstance(stem, str) or len(stem.strip()) < 8:
        problems.append(f"{where}: missing or too short 'stem'")
    if "points" in q and not (isinstance(q["points"], (int, float)) and q["points"] > 0):
        problems.append(f"{where}: 'points' must be a positive number")
    if kind in ("mc", "ms"):
        choices = q.get("choices")
        if not isinstance(choices, list) or not 3 <= len(choices) <= 6 or not all(isinstance(c, str) and c.strip() for c in choices):
            problems.append(f"{where}: 'choices' must be 3 to 6 non-empty strings")
            return problems
        if len({c.strip().lower() for c in choices}) != len(choices):
            problems.append(f"{where}: two choices are the same")
        valid = LETTERS[: len(choices)]
        answer = q.get("answer")
        if kind == "mc":
            if not (isinstance(answer, str) and len(answer) == 1 and answer in valid):
                problems.append(f"{where}: mc 'answer' must be one letter from {valid}")
        else:
            if not (isinstance(answer, list) and len(answer) >= 2 and all(isinstance(a, str) and a in valid for a in answer) and len(set(answer)) == len(answer) and len(answer) < len(choices)):
                problems.append(f"{where}: ms 'answer' must be a list of 2+ distinct letters from {valid}, not all of them")
    elif kind == "tf":
        if not isinstance(q.get("answer"), bool):
            problems.append(f"{where}: tf 'answer' must be true or false")
    elif kind == "short":
        answer = q.get("answer")
        if not (isinstance(answer, list) and answer and all(isinstance(a, str) and a.strip() and len(a) <= 60 for a in answer)):
            problems.append(f"{where}: short 'answer' must be a list of accepted answers (strings up to 60 characters)")
    elif kind == "numeric":
        if not isinstance(q.get("answer"), (int, float)) or isinstance(q.get("answer"), bool):
            problems.append(f"{where}: numeric 'answer' must be a number")
        if "tolerance" in q and not (isinstance(q["tolerance"], (int, float)) and q["tolerance"] >= 0):
            problems.append(f"{where}: 'tolerance' must be 0 or more")
    elif kind == "essay":
        if not isinstance(q.get("explanation"), str) or len(q["explanation"].strip()) < 20:
            problems.append(f"{where}: essay needs an 'explanation' (what a full-credit answer includes)")
    elif kind == "match":
        pairs = q.get("pairs")
        if not (isinstance(pairs, list) and 4 <= len(pairs) <= 5 and all(isinstance(p, list) and len(p) == 2 and all(isinstance(x, str) and x.strip() for x in p) for p in pairs)):
            problems.append(f"{where}: match 'pairs' must be 4 or 5 [left, right] string pairs")
        elif len({p[1].strip().lower() for p in pairs}) != len(pairs) or len({p[0].strip().lower() for p in pairs}) != len(pairs):
            problems.append(f"{where}: match pairs must all be different on each side")
    elif kind == "order":
        items = q.get("items")
        if not (isinstance(items, list) and 4 <= len(items) <= 5 and all(isinstance(x, str) and x.strip() for x in items)):
            problems.append(f"{where}: order 'items' must be 4 or 5 strings in the correct order")
        elif len({x.strip().lower() for x in items}) != len(items):
            problems.append(f"{where}: order items must all be different")
    else:
        problems.append(f"{where}: unknown type {kind!r}")
    return problems


def check_file(path, catalog):
    problems = []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return [f"{path}: not valid JSON ({exc})"]
    code = path.parent.name
    if code not in catalog:
        return [f"{path}: folder {code} is not a course code in catalog.json"]
    units = catalog[code]["units"]
    try:
        number = int(path.stem.lstrip("u"))
    except ValueError:
        return [f"{path}: file must be named uNN.json"]
    if not 1 <= number <= len(units):
        return [f"{path}: unit {number} is not in the catalog for {code}"]
    if data.get("code") != code or data.get("unit") != number:
        problems.append(f"{path}: 'code' must be {code!r} and 'unit' must be {number}")
    questions = data.get("questions")
    if not isinstance(questions, list):
        return problems + [f"{path}: 'questions' must be a list"]
    if len(questions) != 25:
        problems.append(f"{path}: has {len(questions)} questions, needs exactly 25")
    counts = {}
    for i, q in enumerate(questions, start=1):
        if not isinstance(q, dict):
            problems.append(f"{path} question {i}: must be an object")
            continue
        counts[q.get("type")] = counts.get(q.get("type"), 0) + 1
        problems += check_question(q, f"{path.name} question {i}")
    for kind, n in MIX.items():
        if counts.get(kind, 0) != n:
            problems.append(f"{path}: needs {n} '{kind}' questions, has {counts.get(kind, 0)}")
    if counts.get("short", 0) + counts.get("numeric", 0) != 2:
        problems.append(f"{path}: needs 2 'short' or 'numeric' questions in total")
    stems = [q.get("stem", "").strip().lower() for q in questions if isinstance(q, dict)]
    if len(set(stems)) != len(stems):
        problems.append(f"{path}: two questions have the same stem")
    return problems


def main(args):
    root = pathlib.Path(__file__).resolve().parent.parent / "sources" / "scholar" / "sample_library"
    catalog = json.loads((root / "catalog.json").read_text(encoding="utf-8"))
    files = []
    for arg in args or [str(root)]:
        p = pathlib.Path(arg).resolve()
        files += sorted(p.glob("*/u*.json")) + sorted(p.glob("u*.json")) if p.is_dir() else [p]
    problems = []
    for f in files:
        problems += check_file(f, catalog)
    for line in problems:
        print(line)
    print(f"{len(files)} file(s) checked, {len(problems)} problem(s).")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
