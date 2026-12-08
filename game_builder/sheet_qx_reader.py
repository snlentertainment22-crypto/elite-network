import re
from datetime import datetime,date
import openpyxl

APP_TITLE = "Elite Trivia Game Importer"

DOUG_REQUIRED = {
    "RD Q", "CATEGORY", "QUESTION", "A", "B", "C", "D (CORRECT)"
}
LEGACY_REQUIRED = {"Q", "A1"}

LABEL_PATTERN = re.compile(r"(?<!\w)([A-F])\s*[\)\].:\-]\s*", re.IGNORECASE)

# These Regular Elite slots may intentionally be left blank in Doug's weekly
# importer sheet because the host finishes their media/question setup in QuizXpress.
# If one of these rows DOES contain a real question/answers, it is imported normally.
MANUAL_CAPABLE_SLOTS = {"R3Q2", "R3Q4", "R4Q2", "R4Q5"}


def clean(value):
    return "" if value is None else str(value).strip()


def header(value):
    return re.sub(r"\s+", " ", clean(value)).upper()


def parse_slot(text):
    original = clean(text)
    m = re.search(r"\b([1-4])\s*/\s*([1-6])\b", original)
    if not m:
        return 0, 0, ""
    rnd, q = int(m.group(1)), int(m.group(2))
    return rnd, q, f"R{rnd}Q{q}"


def expected_answers(round_num):
    return 6 if round_num == 4 else 4


def is_special_placeholder(slot, rdq, category, question, answers=None):
    joined = " ".join([clean(rdq), clean(category), clean(question)]).casefold()
    phrase_marker = (
        "don't have to do anything" in joined
        or "dont have to do anything" in joined
    )

    # Current Regular Elite manual-media workflow:
    # R3Q2 movie clip, R3Q4 picture effect, R4Q2 song, R4Q5 image.
    # These rows are allowed to be blank. If Lucas/Doug actually put a full
    # question in one of them, do NOT throw it away -- import it normally.
    blank_manual_slot = (
        slot in MANUAL_CAPABLE_SLOTS
        and not clean(question)
        and not any(clean(value) for value in (answers or []))
    )

    return phrase_marker or blank_manual_slot


def fraction_context(category, question):
    text = f"{clean(category)} {clean(question)}"
    return (
        "math" in clean(category).casefold()
        or bool(re.search(r"\b\d+\s*/\s*\d+\b", text))
    )


def clean_answer_value(value, treat_date_as_fraction=False):
    # Google Sheets/Excel can silently turn answers such as 2/5, 3/5, 1/6
    # and 5/6 into 2026 dates. In an obvious fraction/math question, recover
    # the intended month/day text instead of showing a timestamp.
    if treat_date_as_fraction and isinstance(value, (datetime, date)):
        return f"{value.month}/{value.day}"
    return clean(value)


def parse_labeled_choices(text):
    text = clean(text)
    matches = list(LABEL_PATTERN.finditer(text))
    if not matches:
        return []

    results = []
    for i, match in enumerate(matches):
        label = match.group(1).upper()
        start = match.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        value = text[start:end].strip(" \t\r\n;|")
        if value:
            results.append((label, value))
    return results


def parse_round4_packed(a, b, c, d_correct):
    """
    Parse Doug's real Round 4 six-choice layout.

    Supported examples include both:
      A cell: A) ... B) ...
      B cell: C) ... D) ...
      C cell: E) ...

    and the real 9.14.26 variation where C contains the fifth distractor
    WITHOUT an ``E)`` label. D (Correct) remains the canonical sixth answer.
    """
    found = {}
    unlabeled = []
    saw_labels = False

    for cell_text in (a, b, c):
        text = clean(cell_text)
        labeled = parse_labeled_choices(text)
        if labeled:
            saw_labels = True
            for label, value in labeled:
                found[label] = value
        elif text:
            unlabeled.append(text)

    if not saw_labels:
        return ["", "", "", "", "", ""], -1, False

    # When A-D are packed/labeled but the C spreadsheet cell is just the
    # fifth distractor (for example ``Bahamas``), assign it to the next
    # missing A-E position -- normally E.
    for value in unlabeled:
        for letter in "ABCDE":
            if not found.get(letter):
                found[letter] = value
                break

    choices = [found.get(letter, "") for letter in "ABCDEF"]
    correct_index = -1
    target = normalized_answer(d_correct)

    if target:
        for idx, choice in enumerate(choices):
            if normalized_answer(choice) == target:
                correct_index = idx
                break

    if d_correct and correct_index == -1 and not choices[5]:
        choices[5] = d_correct
        correct_index = 5

    return choices, correct_index, True


def normalized_answer(text):
    return re.sub(r"[^a-z0-9]+", "", clean(text).casefold())


def validate(row):
    warnings = []

    if row["special"]:
        return warnings

    if not row["slot"]:
        warnings.append("Missing/invalid RD Q")

    if not row["category"]:
        warnings.append("Missing category")

    if not row["question"]:
        warnings.append("Missing question")

    max_answers = expected_answers(row["round"]) if row["round"] else 6
    choices = row["answers"][:max_answers]

    if not any(choices):
        warnings.append("No answers found")

    correct_index = row["correct_index"]
    if correct_index < 0 or correct_index >= max_answers:
        warnings.append("Correct answer not identified")
    elif not choices[correct_index]:
        warnings.append("Selected correct answer is blank")

    lowered = [x.casefold() for x in choices if x]
    if len(lowered) != len(set(lowered)):
        warnings.append("Duplicate answer choice")

    if row["round"] == 4 and not row.get("wager", False):
        if sum(bool(x) for x in choices) != 6:
            warnings.append("Could not assemble all six Round 4 choices")

    return warnings


class SheetReader:
    def read_workbook(self, path):
        wb = openpyxl.load_workbook(path, data_only=False)
        ws = wb["Elite Game"] if "Elite Game" in wb.sheetnames else wb[wb.sheetnames[0]]

        headers = {}
        for cell in ws[1]:
            if cell.value is not None:
                headers[header(cell.value)] = cell.column

        names = set(headers.keys())

        if DOUG_REQUIRED.issubset(names):
            return self.read_doug(ws, headers), "Doug/Elite"
        if LEGACY_REQUIRED.issubset(names):
            return self.read_legacy(ws, headers), "Legacy QuizXpress Excel"

        raise ValueError(
            "Workbook format not recognized. Expected Doug/Elite headers "
            "or the older QuizXpress Q/A1 format."
        )

    def read_doug(self, ws, headers):
        def raw_val(row_num, name):
            col = headers.get(header(name))
            return ws.cell(row=row_num, column=col).value if col else None

        def val(row_num, name):
            return clean(raw_val(row_num, name))

        rows = []
        seen_slots = set()

        for excel_row in range(2, ws.max_row + 1):
            rdq = val(excel_row, "RD Q")
            category = val(excel_row, "Category")
            question = val(excel_row, "Question")

            fraction_answers = fraction_context(category, question)
            a = clean_answer_value(raw_val(excel_row, "A"), fraction_answers)
            b = clean_answer_value(raw_val(excel_row, "B"), fraction_answers)
            c = clean_answer_value(raw_val(excel_row, "C"), fraction_answers)
            d_correct = clean_answer_value(raw_val(excel_row, "D (Correct)"), fraction_answers)
            notes = val(excel_row, "Notes")
            roulette_hint = val(excel_row, "ROULETTE_HINT")

            if not any([rdq, category, question, a, b, c, d_correct, notes, roulette_hint]):
                continue

            rnd, q, slot = parse_slot(rdq)
            special = is_special_placeholder(
                slot, rdq, category, question, [a, b, c, d_correct]
            )

            wager = rnd == 4 and q == 6 and ("wager" in rdq.casefold() or q == 6)

            if rnd == 4 and not special and not wager:
                packed_choices, packed_correct_index, packed_round4 = parse_round4_packed(
                    a, b, c, d_correct
                )

                if packed_round4:
                    answers = packed_choices
                    correct_index = packed_correct_index
                else:
                    answers = [a, b, c, d_correct, "", ""]
                    correct_index = 3 if d_correct else -1
            else:
                packed_round4 = False
                answers = [a, b, c, d_correct, "", ""]
                correct_index = 3 if d_correct else -1

            row = {
                "excel_row": excel_row,
                "rdq_original": rdq,
                "round": rnd,
                "question_num": q,
                "slot": slot,
                "category": category,
                "question": question,
                "answers": answers,
                "correct_index": correct_index,
                "correct": d_correct,
                "notes": notes,
                "roulette_hint": roulette_hint,
                "mp3_path": "",
                "special": special,
                "wager": wager,
                "packed_round4": packed_round4,
                "warnings": [],
            }

            row["warnings"] = validate(row)

            if slot and slot in seen_slots:
                row["warnings"].append("Duplicate RD Q slot")

            if slot:
                seen_slots.add(slot)

            rows.append(row)

        return rows

    def read_legacy(self, ws, headers):
        def val(row_num, name):
            col = headers.get(header(name))
            return clean(ws.cell(row=row_num, column=col).value) if col else ""

        rows = []
        idx = 0

        for excel_row in range(2, ws.max_row + 1):
            question = val(excel_row, "Q")
            answers = [val(excel_row, f"A{i}") for i in range(1, 7)]

            if not question and not any(answers):
                continue

            rnd = idx // 6 + 1
            q = idx % 6 + 1
            slot = f"R{rnd}Q{q}" if rnd <= 4 else ""

            row = {
                "excel_row": excel_row,
                "rdq_original": "",
                "round": rnd,
                "question_num": q,
                "slot": slot,
                "category": val(excel_row, "CAT"),
                "question": question,
                "answers": answers,
                "correct_index": 0,
                "correct": answers[0],
                "notes": val(excel_row, "NOTES"),
                "roulette_hint": val(excel_row, "ROULETTE_HINT"),
                "mp3_path": "",
                "special": False,
                "wager": (rnd == 4 and q == 6),
                "packed_round4": False,
                "warnings": [],
            }

            row["warnings"] = validate(row)
            rows.append(row)
            idx += 1

        return rows

