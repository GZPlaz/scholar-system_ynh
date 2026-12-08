"""Read question files from other programs into plain question dictionaries.

Supported:
- QTI 1.2 (``questestinterop``): what ExamView writes with "Export > Blackboard 6.0-9.x" or
  "QTI", and what Blackboard, Canvas and many publishers export. Zip packages are opened.
- QTI 2.x (``assessmentItem``): newer IMS content packages.
- GIFT (Moodle) and Aiken text formats.

Each question comes back as ``{"qtype", "stem", "points", "choices": [(text, correct)],
"accepted": [...], "numeric": (value, tolerance), "explanation"}``; the caller turns it into
a Question. Nothing here touches the database.
"""
import html
import io
import re
import zipfile
import xml.etree.ElementTree as ET

MAX_UNPACKED = 40 * 1024 * 1024
MAX_FILES = 2000


class ImportProblem(Exception):
    pass


# --------------------------------------------------------------------------- helpers


def _local(tag):
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def html_to_text(value):
    """Rich text from another program, as plain text with line breaks (images and styles dropped)."""
    text = re.sub(r"(?is)<(script|style)\b.*?</\1>", "", value or "")
    text = re.sub(r"(?i)<br\s*/?>", "\n", text)
    text = re.sub(r"(?i)</(p|div|li|tr|h[1-6])>", "\n", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(text).replace("\xa0", " ")
    lines = [" ".join(line.split()) for line in text.splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _parse_xml(data):
    if b"<!ENTITY" in data[:4096].upper() or b"<!DOCTYPE" in data[:4096].upper() and b"[" in data[:4096]:
        raise ImportProblem("The file declares XML entities, which are not accepted.")
    try:
        return ET.fromstring(data)
    except ET.ParseError as exc:
        raise ImportProblem(f"The XML could not be read ({exc}).") from exc


def _text_of(element):
    """All mattext / p / div text inside an element, as plain text."""
    if element is None:
        return ""
    parts = []
    for node in element.iter():
        name = _local(node.tag)
        if name in ("mattext", "text"):
            raw = node.text or ""
            texttype = (node.get("texttype") or "").lower()
            parts.append(html_to_text(raw) if "html" in texttype or "<" in raw else raw.strip())
    if parts:
        return "\n".join(p for p in parts if p).strip()
    return html_to_text(ET.tostring(element, encoding="unicode", method="html"))


# --------------------------------------------------------------------------- QTI 1.2


def _qti12_item(item):
    title = item.get("title") or ""
    presentation = next((n for n in item.iter() if _local(n.tag) == "presentation"), None)
    if presentation is None:
        return None
    # The stem is the material directly in the presentation (or its flow), before the response.
    stem_parts = []
    for node in presentation.iter():
        name = _local(node.tag)
        if name.startswith("response_"):
            break
        if name == "material":
            stem_parts.append(_text_of(node))
    stem = "\n\n".join(p for p in stem_parts if p).strip() or title
    response = next((n for n in presentation.iter() if _local(n.tag).startswith("response_")), None)
    processing = [n for n in item.iter() if _local(n.tag) == "respcondition"]
    correct_ids, answers = set(), []
    for condition in processing:
        setvar = next((n for n in condition.iter() if _local(n.tag) == "setvar"), None)
        score = 0.0
        if setvar is not None:
            try:
                score = float((setvar.text or "0").strip())
            except ValueError:
                score = 0.0
            if (setvar.get("action") or "").lower() == "set" and score <= 0 and (condition.get("title") or "").lower() == "correct":
                score = 1.0
        title_says = (condition.get("title") or "").lower() in ("correct", "right")
        if score > 0 or title_says:
            for equal in condition.iter():
                if _local(equal.tag) == "varequal" and (equal.text or "").strip():
                    correct_ids.add(equal.text.strip())
                    answers.append(equal.text.strip())
    points = 1.0
    for node in item.iter():
        if _local(node.tag) == "decvar" and node.get("maxvalue"):
            try:
                points = float(node.get("maxvalue")) or 1.0
            except ValueError:
                pass
    explanation = ""
    for node in item.iter():
        if _local(node.tag) in ("itemfeedback", "solution"):
            explanation = _text_of(node)
            if explanation:
                break
    base = {"stem": stem, "points": points, "explanation": explanation, "accepted": [], "choices": [], "numeric": None}
    if response is None:
        return {**base, "qtype": "essay"}
    kind = _local(response.tag)
    if kind == "response_lid":
        labels = [n for n in response.iter() if _local(n.tag) == "response_label"]
        options = [(label.get("ident", ""), _text_of(label)) for label in labels]
        if not options:
            return None
        texts = [t.strip().lower() for _, t in options]
        multiple = (response.get("rcardinality") or "Single").lower() == "multiple"
        choices = [(text or ident, ident in correct_ids) for ident, text in options]
        if sorted(texts) == ["false", "true"] and not multiple:
            truth = any(c and t.lower() == "true" for t, c in choices)
            return {**base, "qtype": "tf", "choices": [("True", truth), ("False", not truth)]}
        if not any(c for _, c in choices):
            return None
        return {**base, "qtype": "ms" if multiple or sum(c for _, c in choices) > 1 else "mc", "choices": choices}
    if kind in ("response_str", "response_num"):
        render = next((n for n in response.iter() if _local(n.tag) == "render_fib"), None)
        rows = int(render.get("rows", "1")) if render is not None and (render.get("rows") or "1").isdigit() else 1
        numeric = kind == "response_num" or (render is not None and (render.get("fibtype") or "").lower() in ("decimal", "integer"))
        if numeric and answers:
            try:
                return {**base, "qtype": "numeric", "numeric": (float(answers[0]), 0.0)}
            except ValueError:
                pass
        if answers and rows <= 1:
            return {**base, "qtype": "short", "accepted": answers}
        return {**base, "qtype": "essay"}
    return {**base, "qtype": "essay"}


def parse_qti12(root):
    return [q for q in (_qti12_item(item) for item in root.iter() if _local(item.tag) == "item") if q]


# --------------------------------------------------------------------------- QTI 2.x


def parse_qti2(root):
    out = []
    items = [root] if _local(root.tag) == "assessmentItem" else [n for n in root.iter() if _local(n.tag) == "assessmentItem"]
    for item in items:
        body = next((n for n in item.iter() if _local(n.tag) == "itemBody"), None)
        correct = {}
        for decl in item.iter():
            if _local(decl.tag) == "responseDeclaration":
                values = [v.text.strip() for v in decl.iter() if _local(v.tag) == "value" and v.text]
                correct[decl.get("identifier")] = values
        if body is None:
            continue
        interaction = next((n for n in body.iter() if _local(n.tag).endswith("Interaction")), None)
        stem_copy = ET.fromstring(ET.tostring(body))
        for parent in stem_copy.iter():
            for child in list(parent):
                if _local(child.tag).endswith("Interaction"):
                    prompt = next((p for p in child.iter() if _local(p.tag) == "prompt"), None)
                    parent.remove(child)
                    if prompt is not None:
                        parent.append(prompt)
        stem = html_to_text(ET.tostring(stem_copy, encoding="unicode", method="html")) or item.get("title", "")
        base = {"stem": stem, "points": 1.0, "explanation": "", "accepted": [], "choices": [], "numeric": None}
        if interaction is None:
            continue
        kind = _local(interaction.tag)
        keys = correct.get(interaction.get("responseIdentifier"), [])
        if kind == "choiceInteraction":
            options = [(c.get("identifier"), html_to_text(ET.tostring(c, encoding="unicode", method="html"))) for c in interaction.iter() if _local(c.tag) == "simpleChoice"]
            choices = [(text, ident in keys) for ident, text in options]
            if not any(c for _, c in choices):
                continue
            multiple = (interaction.get("maxChoices") or "1") != "1"
            out.append({**base, "qtype": "ms" if multiple or len(keys) > 1 else "mc", "choices": choices})
        elif kind == "textEntryInteraction" and keys:
            try:
                out.append({**base, "qtype": "numeric", "numeric": (float(keys[0]), 0.0)})
            except ValueError:
                out.append({**base, "qtype": "short", "accepted": keys})
        elif kind == "orderInteraction" and keys:
            options = {c.get("identifier"): html_to_text(ET.tostring(c, encoding="unicode", method="html")) for c in interaction.iter() if _local(c.tag) == "simpleChoice"}
            out.append({**base, "qtype": "order", "choices": [(options.get(k, k), True) for k in keys], "matches": []})
        else:
            out.append({**base, "qtype": "essay"})
    return out


# --------------------------------------------------------------------------- GIFT and Aiken


def parse_aiken(text):
    out, block = [], []
    for line in text.splitlines() + [""]:
        if line.strip():
            block.append(line.rstrip())
            continue
        if not block:
            continue
        answer = re.match(r"(?i)^ANSWER:\s*([A-Z])\s*$", block[-1].strip())
        options = [re.match(r"^([A-Z])[\.\)]\s+(.*)$", b.strip()) for b in block[1:-1]]
        if answer and options and all(options):
            letters = [m.group(1) for m in options]
            out.append({"qtype": "mc", "stem": block[0].strip(), "points": 1.0, "explanation": "", "accepted": [], "numeric": None,
                        "choices": [(m.group(2), m.group(1) == answer.group(1).upper()) for m in options]})
            if answer.group(1).upper() not in letters:
                out.pop()
        block = []
    return out


_GIFT_ESCAPES = {"\\:": ":", "\\~": "~", "\\=": "=", "\\#": "#", "\\{": "{", "\\}": "}"}


def _gift_unescape(text):
    for k, v in _GIFT_ESCAPES.items():
        text = text.replace(k, v)
    return re.sub(r"^\[(html|moodle|plain|markdown)\]", "", text.strip()).strip()


def parse_gift(text):
    text = "\n".join(line for line in text.splitlines() if not line.strip().startswith("//"))
    out = []
    for raw in re.split(r"\n\s*\n", text):
        raw = raw.strip()
        if not raw or raw.startswith("$CATEGORY"):
            continue
        match = re.match(r"(?s)^(?:::(.*?)::)?(.*?)(?<!\\)\{(.*)(?<!\\)\}(.*)$", raw)
        if not match:
            continue
        title, before, body, after = match.groups()
        stem = _gift_unescape((before + " ___ " + after) if after.strip() else before) or (title or "")
        stem = html_to_text(stem) if "<" in stem else stem
        body = body.strip()
        base = {"stem": stem, "points": 1.0, "explanation": "", "accepted": [], "choices": [], "numeric": None}
        feedback = re.search(r"(?<!\\)####(.*)$", body, re.S)
        if feedback:
            base["explanation"] = _gift_unescape(feedback.group(1))
            body = body[: feedback.start()]
        if body == "":
            out.append({**base, "qtype": "essay"})
        elif body.upper() in ("T", "TRUE", "F", "FALSE") or re.match(r"(?i)^(T|TRUE|F|FALSE)\s*#", body):
            truth = body.upper().startswith("T")
            out.append({**base, "qtype": "tf", "choices": [("True", truth), ("False", not truth)]})
        elif body.startswith("#"):
            spec = body[1:].split("#", 1)[0].strip()
            value, _, tol = spec.partition(":")
            try:
                out.append({**base, "qtype": "numeric", "numeric": (float(value), float(tol) if tol else 0.0)})
            except ValueError:
                continue
        else:
            parts = re.findall(r"(?<!\\)([=~])((?:\\.|[^=~\\])*)", body)
            if not parts:
                continue
            if all(sign == "=" for sign, _ in parts) and any("->" in p for _, p in parts):
                pairs = [p.split("->", 1) for _, p in parts if "->" in p]
                out.append({**base, "qtype": "match", "choices": [(_gift_unescape(a), True) for a, _ in pairs], "matches": [_gift_unescape(b) for _, b in pairs]})
                continue
            entries = []
            for sign, p in parts:
                p = p.split("#", 1)[0]
                weight = re.match(r"^%(-?[\d.]+)%", p.strip())
                clean = _gift_unescape(re.sub(r"^%-?[\d.]+%", "", p.strip()))
                correct = sign == "=" or bool(weight and float(weight.group(1)) > 0)
                entries.append((clean, correct, sign))
            if all(sign == "=" for _, _, sign in entries):
                out.append({**base, "qtype": "short", "accepted": [e[0] for e in entries]})
            else:
                choices = [(e[0], e[1]) for e in entries]
                out.append({**base, "qtype": "ms" if sum(c for _, c in choices) > 1 else "mc", "choices": choices})
    return out


# --------------------------------------------------------------------------- entry point


def _from_xml(data):
    root = _parse_xml(data)
    name = _local(root.tag)
    if name == "questestinterop" or any(_local(n.tag) == "questestinterop" for n in root.iter()):
        return parse_qti12(root)
    if name in ("assessmentItem", "assessmentTest") or any(_local(n.tag) == "assessmentItem" for n in root.iter()):
        return parse_qti2(root)
    if any(_local(n.tag) == "item" for n in root.iter()) and any(_local(n.tag) == "presentation" for n in root.iter()):
        return parse_qti12(root)
    return []


def parse_file(filename, data):
    """All questions in an uploaded file. Raises ImportProblem when nothing usable is found."""
    lowered = (filename or "").lower()
    questions = []
    if data[:4] == b"PK\x03\x04":
        try:
            archive = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile as exc:
            raise ImportProblem("The zip file is damaged.") from exc
        entries = archive.infolist()
        if len(entries) > MAX_FILES or sum(e.file_size for e in entries) > MAX_UNPACKED:
            raise ImportProblem("The zip file is too large once unpacked.")
        for entry in entries:
            if entry.filename.lower().endswith((".xml", ".dat", ".qti")) and "imsmanifest" not in entry.filename.lower():
                try:
                    questions += _from_xml(archive.read(entry))
                except ImportProblem:
                    continue
    elif lowered.endswith((".xml", ".dat", ".qti")) or data.lstrip()[:1] == b"<":
        questions = _from_xml(data)
    else:
        text = data.decode("utf-8-sig", errors="replace")
        if lowered.endswith(".gift") or re.search(r"(?<!\\)\{.*(?<!\\)\}", text, re.S) and not re.search(r"(?im)^ANSWER:\s*[A-Z]\s*$", text):
            questions = parse_gift(text)
        else:
            questions = parse_aiken(text)
    questions = [q for q in questions if q.get("stem")]
    if not questions:
        raise ImportProblem("No questions were found in this file. Use a QTI or Blackboard export (ExamView: File, Export, Blackboard or QTI), a Moodle GIFT file or an Aiken text file.")
    return questions
