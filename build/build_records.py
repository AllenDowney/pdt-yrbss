"""Build the YRBSS combined-datasets records from CDC's documentation and the data files.

Usage:
    python build/build_records.py        (make build; needs the PublicDataToolkit library)

Reads build/slice.yaml and the sources in data/raw/ (sources.yaml). Writes, for each
release, metadata/releases/<release>/national/variables.jsonl, and metadata/groups.jsonl,
links.jsonl, histories.jsonl, derived/scale_signature.jsonl and build/report.md.

Where each field comes from (STANDARD.md §3):
- label, storage type: the release's SAS input program (labels; `$` = text)
- values: the release's SAS formats program, in its order. The qn variables have no
  format; their codes 1 and 2 come from the combined datasets guide's description
- missing types: the single-year national Data User's Guide (Data Edits) and the
  combined datasets guide (earlier years "will have more missing data")
- question text, by year: the Questionnaire Content 1991-2023 document. The row whose
  column for the release's year names the variable is the publisher's; further rows
  the combined file folds in are named in build/slice.yaml (hand) and checked against the data
- a release after 2023 (sadc-2025), which the content document doesn't cover: no combined datasets
  guide yet, so the single-year Data User's Guide's Appendix A stands in for Appendix C. Each item's
  2023 row continues into 2025 when Appendix A gives the same question and options (rule
  yrbs_content_extended); the 2025 names are matched by hand (slice.yaml), and links to the 2023
  release need the same answers, year by year, in both files
- availability: the years of those rows; for variables without question text, the data
- description, notes: the combined datasets guide (sample variables; Appendix C for qn)
- measure, variable_type: build/slice.yaml (hand)

Checks against the data (C3-C5, C12) and between the documents are in build/report.md.
"""

import copy
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    from pdt.compare import compare_text, is_change
    from pdt.derived import scale_signatures
except ImportError:
    sys.exit("Needs the PublicDataToolkit library on PYTHONPATH (make build sets it).")
import content  # noqa: E402
import sadc  # noqa: E402

META = ROOT / "metadata"
DATASET = "yrbss"
CONTENT = "yrbs-content-1991-2023"
CONTENT_LAST = 2023                      # the content document's last year column
STANDARD_PART = "Standard and National High School Questionnaire Content"
BASE = "sadc-2023"                       # slice.yaml's facts are keyed by this release's names

RULES = {
    "missing": ("yrbs_missing_types", "0.1"),
    "links": ("yrbs_links_from_content", "0.2"),       # 0.2: labels by pdt.compare
    "same_name": ("sadc_same_name", "0.2"),
    "history": ("yrbs_history_from_content", "0.1"),
    # A release after the content document's last year (sadc-2025):
    "extended": ("yrbs_content_extended", "0.2"),      # its row continues when the wording is the same
                                                       # 0.2: or the same as BASE's Appendix C; years as in the data
    "wording": ("yrbs_links_same_wording", "0.2"),     # links: same wording, same answers in the shared years
                                                       # 0.2: different answers there add data_revised
    "same_label": ("sadc_same_name_label", "0.1"),     # links: same name and label, same values
    "sections": ("yrbs_sections_by_kind", "0.1"),      # the guide's categories, without the guide
}


def jsonl(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def src_paths():
    return {s["id"]: ROOT / s["path"] for s in yaml.safe_load((ROOT / "sources.yaml").read_text())["sources"]}


# ------------------------------------------------------------ the combined datasets guide

PAGE = re.compile(r"^\s*(\d+)\s*\|\s*P\s*a\s*g\s*e\s*$")


def guide_pages(path):
    """[(PDF page number, line)] for the guide's text. PDF pages, because the 2021 guide
    prints no page numbers; every page reference in the records is a PDF page."""
    out = []
    for number, page in enumerate(open(path, encoding="utf-8").read().split("\f"), start=1):
        out += [(number, line) for line in page.split("\n")]
    return out


FIELD = re.compile(r"^\s*(QN\d+\*?:)?\s*(Numerator|Denominator|Summary text|QN variable label|Variable label):\s*(.*)$")
RUNNING = ("C o mb i n ed", "Combined Datasets User", "C o m b i n e d",
           "http://www.cdc.gov/yrbss", "RISK BEHAVIOR")         # the 2025 Data User's Guide's footer, header
OPTION_LINE = re.compile(r"^\s*([A-Z])\.\s+(.*)$")


def appendix_c(path, start_at="Appendix C:", end_at="Appendix D:"):
    """{"QN26": {Numerator, Denominator, Summary text, QN variable label, page}, "Q26": {question, options,
    page}}. The combined datasets guide's Appendix C; the 2025 Data User's Guide's Appendix A has the
    same layout. `options` are the response options' text, without the "Short Response" versions."""
    pages = guide_pages(path)
    start = max(i for i, (_, l) in enumerate(pages) if l.strip().startswith(start_at))
    out, current, field = {}, None, None
    for page, line in pages[start:]:
        if line.strip().startswith(end_at):
            break
        if PAGE.match(line) or any(r in line for r in RUNNING):
            continue
        mq = re.match(r"^\s*(Q\d+)\.\s+(.*)$", line)
        mn = re.match(r"^\s*(QN\d+)\*?:", line)
        if mq:
            current, field = mq.group(1), "question"
            out[current] = {"question": mq.group(2).strip(), "options": [], "page": page}
            continue
        if mn:
            current = mn.group(1)
            out[current] = {"page": page}
        m = FIELD.match(line)
        if m and current:
            field = m.group(2)
            out[current][field] = m.group(3).strip()
        elif current and field and line.strip():
            if "Short Response" in line:
                field = None            # the short versions of the options: labels, not the options
            elif field in ("question", "options") and OPTION_LINE.match(line):
                field = "options"       # the options start; the question is complete
                out[current]["options"].append(OPTION_LINE.match(line).group(2).strip())
            elif field == "options":
                out[current]["options"][-1] += " " + line.strip()
            elif field != "Variable label":
                out[current][field] += " " + line.strip()
        elif not line.strip() and field in ("Variable label", "options"):
            field = None
    return out


def guide_table(path, names):
    """{name: description} from the guide's tables of sample variables: a line starting
    with the name, then its description, wrapped onto lines indented as far."""
    lines = [l for _, l in guide_pages(path)]
    out = {}
    for name in names:
        for i, line in enumerate(lines):
            m = re.match(rf"^\s+{re.escape(name)}\s{{2,}}(\S.*)$", line)
            if m:
                col = line.index(m.group(1))
                text = [m.group(1).strip()]
                for nxt in lines[i + 1:]:
                    if not nxt.strip() or len(nxt) - len(nxt.lstrip()) < col - 2:
                        break
                    text.append(nxt.strip())
                out[name] = " ".join(text)
                break
    return out


def guide_sentence(path, start, end):
    """The guide's text from `start` up to `end`, verbatim but for line breaks."""
    text = " ".join(l.strip() for _, l in guide_pages(path) if l.strip() and not PAGE.match(l)
                    and not any(r in l for r in RUNNING))
    i = text.index(start)
    return text[i:text.index(end, i)].strip()


def notes_from(guide):
    """{name: (note, location)}: the guide's notes on computed variables."""
    race = guide_sentence(guide, "Race and ethnicity questions have changed", " Refer to YRBS Questionnaire Content")
    sexid2 = guide_sentence(guide, '2 = "Sexual Minority"', ' 3 = "Other/Questioning"')
    return {"race4": (race, "Demographic Variables"), "race7": (race, "Demographic Variables"),
            "sexid2": (sexid2, "description of sexid2")}


# ------------------------------------------------------------ the content document

def row_in(rows, year, qnum):
    """The standard-questionnaire row whose column for `year` is `qnum`."""
    found = [r for r in rows if r.part == STANDARD_PART and r.cells.get(year, "").rstrip("*") == qnum]
    if len(found) > 1:
        raise ValueError(f"{len(found)} rows have {qnum} in {year}")
    return found[0] if found else None


def rows_base(rows, year):
    """The row whose column for the release year names the variable (the publisher's)."""
    return next(r for r in rows if year in r.years)


def years_of(row, upto):
    return [y for y in row.years if y <= upto]


def extend_rows(cfg, spec, ctx, name, base_name, facts, qnum):
    """For a release after the content document's last year (sadc-2025): the rows of the item's
    variable in that last year, the publisher's row continued into the release's year when the guide's
    question and options there are the same as the row's. ([], None) and a report line otherwise.
    Returns (rows, the rule's note)."""
    year = spec["year"]
    m = re.fullmatch(r"q(\d+)", base_name or "")
    q_last = facts.get("question") or (f"Q{m.group(1)}" if m else None)
    base_last = row_in(ctx["rows"], CONTENT_LAST, q_last) if q_last else None
    app = ctx["appendix"].get(qnum)
    if base_last is None or app is None:
        ctx["report"].append(f"- `{name}`: no {CONTENT_LAST} row ({base_name}) or no {qnum} in the {year} guide")
        return [], None
    letter = spec.get("appendix", "C")
    # The wording compared with the content document's row, or, where that row's options differ from
    # the BASE release's own guide (2021:Q65, sexual identity, lacks option F), with that guide's Appendix C.
    ref_c = ctx["base_appendix"].get(q_last) or {}
    if base_last.question == app["question"] and [l for _, l in base_last.options] == app["options"]:
        basis = f"Its row {base_last.key()} ({q_last} in {CONTENT_LAST}, {BASE}'s {base_name}) has"
    elif ref_c.get("question") == app["question"] and ref_c.get("options") == app["options"]:
        basis = (f"Its row {base_last.key()} ({q_last} in {CONTENT_LAST}, {BASE}'s {base_name}) lists other response "
                 f"options than {BASE}'s combined datasets guide (Appendix C, p. {ref_c['page']}), which has")
    else:
        ctx["report"].append(f"- `{name}`: {qnum}'s wording in {year} differs from row {base_last.key()} and from "
                             f"{BASE}'s Appendix C: {app['question']!r} {app['options']!r}; no row continued")
        return [], None
    row = copy.copy(base_last)
    row.cells = {**base_last.cells, year: qnum}
    rows = sorted([row] + [ctx["by_key"][k] for k in facts.get("wordings", [])], key=lambda r: min(r.years))
    rows = [r for r in rows if years_of(r, year)]
    covered, answered = {y for r in rows for y in years_of(r, year)}, set(ctx["counts"][name])
    if covered != answered:
        ctx["report"].append(f"- `{name}`: row {base_last.key()} continued would cover {sorted(covered)}, but the "
                             f"file has answers in {sorted(answered)}; no row continued")
        return [], None
    by = cfg["mapped_2025"]
    note = (f"The content document's last year is {CONTENT_LAST}. {basis} the same question and response options "
            f"as {qnum} in the {year} Data User's Guide (Appendix {letter}, p. {app['page']}), compared by the "
            f"build, so the row is taken to continue in {year} as {qnum}; the file has answers in exactly the rows' "
            f"years. {name} was matched to {base_name} by hand "
            f"({by['author']}, {by['date']}, build/slice.yaml); the build also checks that the two releases' "
            f"files have the same answers year by year for 1991-{CONTENT_LAST}.")
    return rows, note


# ------------------------------------------------------------ data

def is_missing(cell):
    return isinstance(cell, sadc.Code) or cell == " "


def read_data(paths, spec, names):
    """(raw frame, {name: Counter(year) of non-missing}, {name: Counter(code text)},
    {name: Counter((year, code text))})."""
    raw = sadc.read(paths[spec["data"]], paths[spec["input"]], list(dict.fromkeys(["year"] + names)))
    counts, codes, by_year = {}, {}, {}
    years = raw["year"].tolist()
    for name in names:
        cells = raw[name].tolist()
        counts[name] = Counter(y for y, c in zip(years, cells) if not is_missing(c))
        codes[name] = Counter(str(c) for c in cells)
        by_year[name] = Counter((y, str(c)) for y, c in zip(years, cells))
    return raw, counts, codes, by_year


# ------------------------------------------------------------ records

def origin_pub(source, location=None, note=None):
    o = {"origin": "publisher", "source": source}
    if location:
        o["location"] = location
    if note:
        o["note"] = note
    return o


def facts_for(cfg, release, name):
    """(name in BASE, slice.yaml's facts) for a variable; other releases go through `also`."""
    facts = cfg["variables"]
    if release != BASE:
        for base_name, f in facts.items():
            if (f.get("also") or {}).get(release) == name:
                return base_name, f
        if name in facts and release in (facts[name].get("also") or {}):
            return None, {}             # the name belongs to another item in BASE
    return name, facts.get(name) or {}


def carried_origin(cfg, location):
    """A fact taken from the BASE release's combined datasets guide for a release that has none yet."""
    by = cfg["mapped_2025"]
    guide = cfg["releases"][BASE]["guide"]
    return {"origin": "hand", "author": by["author"], "date": by["date"], "note": (
        f"From the 2023 combined datasets guide ({guide}, {location}), which documents {BASE}: CDC hasn't "
        f"published this release's combined "
        f"datasets guide, and the variable has the same name and values for 1991-2023 in both files.")}


def carried_program_origin(cfg, release, what, source, location, why):
    """A label taken from the BASE release's SAS programs where this release's program leaves it blank."""
    by = cfg["mapped_2025"]
    return {"origin": "hand", "author": by["author"], "date": by["date"], "note": (
        f"From {BASE}'s SAS {what} ({source}, {location}): CDC's {release} program leaves " + ("the value labels" if "formats" in what else "the label") + f" blank. {why}")}


TYPES = {"question": ["no_answer", "uncodeable", "not_asked"],
         "other": ["no_answer", "uncodeable"]}


def missing_origin(spec, kind):
    rule, version = RULES["missing"]
    note = ("A blank (or SAS '.') answer is missing. The Data User's Guide (Data Edits) sets to missing a response "
            "that 'does not correspond to one of the possible responses' or has more than one response, and both "
            "answers of a logically inconsistent pair ('Exception - data from demographic questions are not set to "
            "missing in this case'); a question left blank is missing.")
    if kind == "question" and spec.get("combined_guide", True):
        note += (" The combined datasets guide: 'Datasets from earlier years will have more missing data because "
                 "questionnaires from earlier years did not include the same standard questions'.")
    return {"origin": "publisher", "source": spec["users_guide"], "location": "Data Edits",
            "note": note + f" Types by rule {rule} {version}: one set for question items, another for the rest."}


DATASET_YAML = yaml.safe_load((Path(__file__).resolve().parents[1] / "dataset.yaml").read_text())
TABLE_KEYS = {k for r in DATASET_YAML.get("releases") or [] for t in r.get("tables") or [] for k in t.get("key") or []}


def build_record(cfg, release, spec, name, ctx):
    base_name, facts = facts_for(cfg, release, name)
    col = ctx["layout"][name]
    year = spec["year"]
    # Who wrote the variable's facts in build/slice.yaml: the file's author and date, or the variable's own `by`.
    hand = {"origin": "hand", **(facts.get("by") or {"author": cfg["author"], "date": cfg["date"]})}
    rec = {"dataset": DATASET, "release": release, "table": spec["table"], "name": name}
    fields = {}
    if col.label:
        rec["label"] = col.label
    elif not spec.get("combined_guide", True):
        # CDC's 2025 programs leave some labels blank (sexual identity, transgender, sexid, sexid2).
        app = ctx["appendix"].get(f"Q{m_q.group(1)}") if (m_q := re.fullmatch(r"q(\d+)", name)) else None
        base_col = ctx["base_layout"].get(base_name) if base_name else None
        if app and app.get("Variable label"):
            rec["label"] = app["Variable label"]
            fields["label"] = origin_pub(spec["guide"], f"Appendix {spec.get('appendix', 'C')}, p. {app['page']}",
                                         "The guide's variable label: the release's SAS input program leaves it blank.")
        elif base_col and base_col.label:
            rec["label"] = base_col.label
            fields["label"] = carried_program_origin(
                cfg, release, "input program", cfg["releases"][BASE]["input"], "label statement", (
                    f"{BASE}'s {base_name} has the same name and codes, and the two files' values for "
                    f"1991-{CONTENT_LAST} are the same, year by year (checked by the build)."))
    if facts.get("label"):
        # CDC's label statement gives a code key for age, sex and grade ("1=female, 2=male"), not a
        # label; the codes and their labels are in `values`, from the formats program.
        rec["label"] = facts["label"]
        fields["label"] = {"origin": "hand", **(facts.get("label_by") or {}), "note": (
            f"CDC's SAS input program labels this variable {col.label!r}, a key to its codes rather than "
            "a label; the codes' labels are in values, from the formats program." if col.label else
            "The SAS input program gives no label.")}
    m = re.fullmatch(r"(q|qn)(\d+)", name)
    is_qn = bool(m and m.group(1) == "qn")
    qnum = f"Q{m.group(2)}" if m else facts.get("question")
    kind = "qn" if is_qn else "question" if m else "demographic" if facts.get("question") else "other"

    desc = ctx["descriptions"].get(name)
    if desc:
        rec["description"] = desc
        fields["description"] = (origin_pub(spec["guide"], "Sample Variables") if spec.get("combined_guide", True)
                                 else carried_origin(cfg, "Sample Variables"))
    note, where = ctx["notes"].get(name) or (None, None)
    if note:
        rec["notes"] = note
        fields["notes"] = (origin_pub(spec["guide"], where) if spec.get("combined_guide", True)
                           else carried_origin(cfg, where))
    found = (facts.get("release_notes") or {}).get(release)
    if found:
        rec["notes"] = " ".join(found["text"].split())
        fields["notes"] = {"origin": "hand", "author": found["author"], "date": found["date"]}

    # question text by year, from the content document
    rows = []
    extended = None
    if qnum and not is_qn and year > CONTENT_LAST:
        rows, extended = extend_rows(cfg, spec, ctx, name, base_name, facts, qnum)
        base = rows_base(rows, year) if rows else None
    elif qnum and not is_qn:
        base = row_in(ctx["rows"], year, qnum)
        if base is None:
            ctx["report"].append(f"- `{name}`: no content-document row has {qnum} in {year}")
        else:
            rows = sorted([base] + [ctx["by_key"][k] for k in facts.get("wordings", [])], key=lambda r: min(r.years))
            rows = [r for r in rows if years_of(r, year)]
    if not rows and year > CONTENT_LAST and qnum and not is_qn and ctx["appendix"].get(qnum):
        # No content-document row continues (report.md says why): the question as the guide gives it.
        app = ctx["appendix"][qnum]
        rec["questions"] = [{"text": app["question"], "number": qnum}]
        fields["questions"] = origin_pub(spec["guide"], f"Appendix {spec.get('appendix', 'C')}, p. {app['page']}", (
            f"The content document stops at {CONTENT_LAST}, and no row of it continues to this variable "
            "(build/report.md); the question as this release's guide gives it."))
    if rows:
        rec["questions"] = []
        for r in rows:
            q = {"text": r.question}
            if len(rows) > 1:
                q["waves"] = years_of(r, year)
            # The item number: `number` when one covers the wording's years, else `numbers` with the
            # waves of each; most YRBS wordings keep their text while their number changes (Q22 in
            # 1999, Q26 in 2023).
            by_number = {}
            for y in years_of(r, year):
                by_number.setdefault(r.years[y].rstrip("*"), []).append(y)
            if len(by_number) == 1:
                q["number"] = next(iter(by_number))
            else:
                q["numbers"] = [{"number": n, "waves": ws} for n, ws in by_number.items()]
            if r is not base:
                q["origin"] = {**hand, "note": (
                    f"Text from {CONTENT}, p. {r.page}, row {r.key()}: assigned to this variable by hand "
                    "(build/slice.yaml); the build checks that the rows' years are exactly the years with data.")}
            rec["questions"].append(q)
        pages = ", ".join(dict.fromkeys(str(r.page) for r in rows))
        if extended:
            rule, version = RULES["extended"]
            fields["questions"] = {"origin": "rule", "rule": rule, "rule_version": version, "source": CONTENT,
                                   "location": f"p. {pages}", "note": extended + (
                                       " Other rows as each wording's origin says." if len(rows) > 1 else "")}
        else:
            fields["questions"] = origin_pub(CONTENT, f"p. {pages}", (
                f"The row whose {year} column is {qnum}" + (", and other rows as each wording's origin says."
                                                             if len(rows) > 1 else ".")))
        ctx["rows_of"][name] = rows

    rec["storage_type"] = "string" if col.char else ("float" if name == "weight" else "integer")
    fmt = ctx["formats"].get(name)
    types = TYPES["question" if kind in ("question", "qn") else "other"]
    base_fmt = ctx.get("base_formats", {}).get(base_name) if base_name else None
    carried_values = bool(fmt and not spec.get("combined_guide", True)
                          and not any(l for c, l in fmt if c not in (".", " "))
                          and base_fmt and [c for c, _ in base_fmt] == [c for c, _ in fmt])
    if carried_values:
        fmt = base_fmt
    if fmt:
        rec["values"] = [{"code": c, "label": l, "kind": "missing", "missing_types": types,
                          "origin": missing_origin(spec, kind)} if c in (".", " ")
                         else {"code": c, "label": l, "kind": "valid"} for c, l in fmt]
        fields["values"] = origin_pub(spec["formats"], "value statement assigned to " + name)
        if carried_values:
            app = ctx["appendix"].get(qnum) if kind == "question" else None
            fields["values"] = carried_program_origin(
                cfg, release, "formats program", cfg["releases"][BASE]["formats"],
                "value statement assigned to " + base_name, (
                    f"Its codes are the same as {BASE}'s {base_name}" + (
                        f", and the {year} Data User's Guide (Appendix {spec.get('appendix', 'C')}, p. {app['page']}) "
                        f"lists the same response options in the same order as {BASE}'s guide." if app else
                        "." )))
    elif is_qn:
        # Labels in the guide's words: 1 "when the student responds with an answer that is in the
        # response(s) of interest (ROI)"; "Students that respond otherwise are set to '2.'"
        rec["values"] = [{"code": 1, "label": "An answer in the response(s) of interest", "kind": "valid"},
                         {"code": 2, "label": "Responded otherwise", "kind": "valid"},
                         {"code": ".", "kind": "missing", "missing_types": types, "origin": missing_origin(spec, kind)}]
        fields["values"] = origin_pub(spec["guide"], spec.get("qn_section", "2023 Questionnaire Variables"),
                                      "The qn variables have no value format. The guide: " + ctx["qn_sentence"])
    if facts.get("measure"):
        rec["measure"] = facts["measure"]
        fields["measure"] = hand
    vt = facts.get("variable_type") or ("recode" if is_qn else "response" if kind == "question" else None)
    if vt:
        rec["variable_type"] = vt
        fields["variable_type"] = {**hand, "note": "From the guide's description of the variable's category: "
                                   "sample, demographic, questionnaire, or 'dichotomized versions'."}

    if is_qn:
        c = ctx["appendix"].get(f"QN{m.group(2)}")
        if c:
            rec["description"] = c["Summary text"]
            rec["notes"] = f"Numerator: {c['Numerator']} Denominator: {c['Denominator']}"
            fields["description"] = fields["notes"] = origin_pub(
                spec["guide"], f"Appendix {spec.get('appendix', 'C')}, p. {c['page']}")
            rec["source_location"] = {"source": spec["guide"], "page": c["page"]}
    elif kind == "question":
        c = ctx["appendix"].get(qnum)
        if c:
            rec["source_location"] = {"source": spec["guide"], "page": c["page"]}
            if name in ctx["rows_of"]:
                ctx["appendix_q"][name] = c

    if rows:
        rec["availability"] = [{"wave": y} for y in sorted({y for r in rows for y in years_of(r, year)})]
        extra = [r.key() for r in rows if any("origin" in q for q in rec["questions"]) and r is not rows_base(rows, year)]
        fields["availability"] = ({**hand, "note": (
            f"The years of the content document's rows: the publisher's row for {year} and rows {', '.join(extra)}, "
            "assigned by hand (build/slice.yaml) and checked against the years with data.")}
            if extra else dict(fields["questions"]))
    else:
        rec["availability"] = [{"wave": y} for y in sorted(ctx["counts"][name])]
        fields["availability"] = {"origin": "data_file", "source": spec["data"],
                                  "note": "The years in which the variable has non-missing values."}
    # role (STANDARD.md §4.1). By rule: the design's weight, strata and PSU, the table's key, and the
    # guide's category (a question's response: answer; computed or dichotomized: recode). A `role` in
    # build/slice.yaml overrides, with `role_by` giving who decided, when and why.
    rule = {"origin": "rule", "rule": "yrbss_role", "rule_version": "0.1"}
    design = DATASET_YAML.get("design") or {}
    weights = {w if isinstance(w, str) else w["name"] for w in design.get("weights") or []}
    rec_role = origin = None
    if facts.get("role"):
        rec_role = facts["role"]
        origin = {"origin": "hand", **{k: v for k, v in (facts.get("role_by") or {}).items()}}
    elif base_name in weights:
        rec_role, origin = "weight", {**rule, "note": "Named in the design's weights (dataset.yaml)."}
    elif base_name in {design.get("strata"), design.get("psu")}:
        rec_role, origin = "design", {**rule, "note": "The design's strata or PSU (dataset.yaml)."}
    elif base_name in TABLE_KEYS:
        rec_role, origin = "identifier", {**rule, "note": "The table's key (dataset.yaml)."}
    elif vt in ("response", "recode", "computed"):
        rec_role = "answer" if vt == "response" else "recode"
        origin = {**rule, "note": "From variable_type, the guide's category: a questionnaire response is an "
                                  "answer; a computed or dichotomized variable is a recode."}
    if rec_role:
        rec["role"] = rec_role
        fields["role"] = origin
    rec["provenance"] = {"record": origin_pub(spec["input"], "input and label statements"), "fields": fields}
    return rec, kind, base_name


# ------------------------------------------------------------ histories and links

def history(name, rows, char, year):
    """The content document's rows for one item as a code history (STANDARD.md §5.4)."""
    rule, version = RULES["history"]
    periods, labels = [], []
    for r in rows:
        ys = years_of(r, year)
        periods.append({"from": ys[0], "to": ys[-1]} if ys[-1] < year else {"from": ys[0]})
        labels += [l for _, l in r.options if l not in labels]
    attributes = []
    for label in labels:
        codes = []
        for r in rows:
            pos = [i for i, (_, l) in enumerate(r.options, start=1) if l == label]
            codes.append((str(pos[0]) if char else pos[0]) if pos else None)
        attributes.append({"label": label, "codes": codes})
    names, last = [], None
    for r in rows:
        for y, q in r.years.items():
            q = q.rstrip("*")
            if last and last["name"] == q:
                last["waves"]["to"] = y
            else:
                last = {"name": q, "waves": {"from": y, "to": y}}
                names.append(last)
    return {"id": f"national/{name}", "table": "national", "name": name, "names": names,
            "label": rows[-1].question, "periods": periods, "attributes": attributes,
            "origin": {"origin": "rule", "rule": rule, "rule_version": version, "source": CONTENT,
                       "location": "pp. " + ", ".join(dict.fromkeys(str(r.page) for r in rows))},
            "note": ("One period per row of the Questionnaire Content document (one wording with its response "
                     "options). `names` are the question numbers in each year's single-year national dataset; "
                     "the combined file uses the release year's number for every year. Codes are each option's "
                     "position in its row (the first is 1), as in the combined file's formats; the document's "
                     "letters aren't used because one row skips a letter (2021 Q78: A, C, D, ...).")}


def ref(release, name):
    return {"release": release, "table": "national", "name": name}


def compare(a, b):
    """Relations beyond same_item between two records of one item, and what changed.

    Labels are compared with pdt.compare.compare_text, as pdt diff compares them: a difference
    of case, whitespace or dashes ("1=Female, 2=Male" vs "1=female, 2=male") is noted but
    isn't labels_changed.
    """
    va = {str(v["code"]): v.get("label") for v in a.get("values", [])}
    vb = {str(v["code"]): v.get("label") for v in b.get("values", [])}
    rel, notes, minor = [], [], []
    if set(va) != set(vb):
        rel.append("codes_changed")
        notes.append(f"codes {sorted(set(va) ^ set(vb))} in one release only")
    pairs = [("label", a.get("label"), b.get("label"))] + [(f"code {c!r}", va[c], vb[c]) for c in va if c in vb]
    for what, x, y in pairs:
        how = compare_text(x, y)
        if is_change(how):
            notes.append(f"{what} {x!r} -> {y!r}")
        elif how != "same":
            minor.append(f"{what} {x!r} -> {y!r} ({how})")
    if any(not n.startswith("codes ") for n in notes):
        rel.append("labels_changed")
    return rel, notes + [f"not a change of meaning: {m}" for m in minor]


def name_in(cfg, release, base_name):
    """The variable's name in `release`, from slice.yaml's `also` (None: not in that release)."""
    also = (cfg["variables"].get(base_name) or {}).get("also") or {}
    return also[release] if release in also else base_name


def same_answers(old, new, name, target):
    """True when the two releases' files have the same codes with the same counts, year by year, in the
    years the older release covers."""
    last = old["spec"]["year"]
    a = {k: n for k, n in old["by_year"][name].items() if k[0] <= last}
    b = {k: n for k, n in new["by_year"][target].items() if k[0] <= last}
    return a == b


def release_links(cfg, old, spec, new, kinds):
    """Links from release `old` to the next release, `new`, and report lines."""
    links, report = [], []
    new_id, new_year = new["spec"]["id"], new["spec"]["year"]
    beyond = new_year > CONTENT_LAST          # the content document has no column for the newer release
    for name, rec in old["records"].items():
        kind, base_name = kinds[(spec["id"], name)]
        target_name = name_in(cfg, new_id, base_name) if base_name else None
        if target_name is None or target_name not in new["records"]:
            report.append(f"- `{name}` ({rec.get('label')}): no successor in {new_id}")
            continue
        target = new["records"][target_name]
        rel, notes = compare(rec, target)
        answers = same_answers(old, new, name, target_name)
        checked = (f"  - the same values year by year, 1991-{spec['year']}: " + ("yes" if answers else "NO")
                   if beyond else None)
        if kind in ("question", "demographic") and not (old["rows_of"].get(name) and (
                beyond or new["rows_of"].get(target_name))):
            report.append(f"- `{name}` -> `{target_name}`: no question row for one of them (see its release above); no link")
            continue
        revised = False
        if kind in ("question", "demographic"):
            old_row = next(r for r in old["rows_of"][name] if spec["year"] in r.years)
            new_row = next((r for r in new["rows_of"].get(target_name) or [] if new_year in r.years), None)
            if beyond:
                # The row continued (extend_rows), or, where the data kept it from continuing, the guide's
                # question compared with the row directly; different answers in the shared years: data_revised.
                qnum = new_row.years[new_year] if new_row else f"Q{target_name[1:]}"
                app = new["appendix"].get(qnum, {})
                worded = (old_row.key() == new_row.key() if new_row else
                          app.get("question") == old_row.question and app.get("options") == [l for _, l in old_row.options])
                if not worded:
                    report.append(f"- `{name}` -> `{target_name}`: different wording; no link")
                    continue
                revised = not answers
                rule, version = RULES["wording"]
                origin = {"origin": "rule", "rule": rule, "rule_version": version, "source": new["spec"]["guide"],
                          "location": f"Appendix {new['spec'].get('appendix', 'C')}, p. {app.get('page')}"}
                note = (f"The same question and response options as the content document's row {old_row.key()} "
                        f"({CONTENT}, p. {old_row.page}): asked as {old_row.years[spec['year']]} in {spec['year']} "
                        f"and {qnum} in {new_year}. " + (
                            f"The two files' answers for 1991-{spec['year']} are the same, year by year (counts of "
                            "each code, checked by the build)." if answers else
                            f"The two files' answers for 1991-{spec['year']} differ (counts of each code by year, "
                            "checked by the build): data_revised."))
            else:
                if old_row is not new_row:
                    report.append(f"- `{name}` -> `{target_name}`: different rows of the content document; no link")
                    continue
                rule, version = RULES["links"]
                origin = {"origin": "rule", "rule": rule, "rule_version": version, "source": CONTENT,
                          "location": f"p. {new_row.page}"}
                note = (f"One row of the content document ({new_row.key()}), so the same wording and options: "
                        f"asked as {old_row.years[spec['year']]} in {spec['year']} and {new_row.years[new_year]} in "
                        f"{new_year}.")
        elif kind == "qn":
            a, b = old["appendix"].get(name.upper(), {}), new["appendix"].get(target_name.upper(), {})
            strip = lambda t: re.sub(r"\bQ\d+\b", "Q", t or "")  # noqa: E731
            if not a or any(strip(a.get(k)) != strip(b.get(k)) for k in ("Numerator", "Denominator")) or (
                    beyond and not answers):
                report.append(f"- `{name}` -> `{target_name}`: numerator or denominator differs; no link")
                continue
            rule, version = RULES["links"]
            origin = {"origin": "rule", "rule": rule, "rule_version": version, "source": spec["guide"],
                      "location": f"Appendix {spec.get('appendix', 'C')}, p. {a['page']}"}
            if beyond:
                note = (f"The same numerator and denominator, but for the question number, in {spec['id']}'s guide "
                        f"(Appendix {spec.get('appendix', 'C')}) and the {new_year} Data User's Guide ("
                        f"{target_name.upper()}: Appendix {new['spec'].get('appendix', 'C')}, p. {b['page']}). The two "
                        f"files' values for 1991-{spec['year']} are the same, year by year (checked by the build).")
            else:
                note = (f"The same numerator and denominator, but for the question number, in both releases' "
                        f"Appendix C ({target_name.upper()}: {new_id} guide p. {b['page']}).")
        elif beyond:
            if compare_text(rec.get("label"), target.get("label")) != "same":
                report.append(f"- `{name}` -> `{target_name}`: labels differ; no link")
                continue
            rule, version = RULES["same_label"]
            origin = {"origin": "rule", "rule": rule, "rule_version": version, "source": new["spec"]["input"],
                      "location": "input and label statements"}
            note = (f"A sample or demographic variable with the same name and label in both releases' SAS input "
                    f"programs ({new_id} has no combined datasets guide yet)" + (
                        f"; the two files' values for 1991-{spec['year']} are the same, year by year (checked by "
                        "the build)." if answers else "."))
        else:
            rule, version = RULES["same_name"]
            origin = {"origin": "rule", "rule": rule, "rule_version": version, "source": spec["guide"],
                      "location": "Variables Included in the Combined Datasets"}
            note = "A sample or demographic variable with the same name and description in both releases' guides."
        if "labels_changed" in rel and kind in ("question", "qn"):
            changed = [n for n in notes if not n.startswith("not a change")]
            only = len(changed) == 1 and changed[0].startswith("label ")
            note += (f" Only CDC's short variable label changed, from {rec.get('label')!r} to "
                     f"{target.get('label')!r}; " + ("the numerator and denominator are the same." if kind == "qn" else
                                                             "the question and its options are the same.") if only else
                     " What changed: " + "; ".join(changed) + ".")
        relations = ["same_item"] + (["renamed"] if name != target_name else []) + rel + (
            ["data_revised"] if revised else [])
        # The rule's basis goes in the origin's note; the differences are the relations, and the site
        # shows them from the records. A note on the link itself would read as a finding beyond them.
        if notes:
            report.append(f"  - `{name}` changed: " + "; ".join(notes))
        link = {"from": ref(spec["id"], name), "to": ref(new_id, target_name), "relations": relations,
                "origin": {**origin, "note": note}}
        # A dated finding beyond the documentation (build/slice.yaml link_notes), such as one found in the data.
        found = ((cfg.get("link_notes") or {}).get(new_id) or {}).get(target_name)
        if found:
            link["note"] = " ".join(found.split())
        links.append(link)
        report.append(f"- `{name}` -> `{target_name}`: {', '.join(relations)}")
        if checked:
            report.append(checked)
    return links, report


def topic_annotations(cfg, built):
    """Topic tags from build/slice.yaml's `topics` (STANDARD.md §6): ours, not CDC's, one per
    variable in each release that has it."""
    out = []
    for value, t in (cfg.get("topics") or {}).items():
        origin = {"origin": "hand", **t["by"], "note": " ".join(t["note"].split())}
        for release in sorted(cfg["releases"], key=lambda r: cfg["releases"][r]["year"]):
            for base_name in t["members"]:
                name = name_in(cfg, release, base_name)
                if name and name in built[release]["records"]:
                    out.append({"target": {"variable": name, "release": release, "table": "national"},
                                "kind": "topic", "value": value, "origin": origin})
    return out


def lineage_names(cfg, built):
    """Declared lineage names from build/slice.yaml's `lineage_ids` (STANDARD.md §5.5): CDC numbers
    questions by position, so a question lineage is named by a slug of CDC's short label. Each names its
    variable by one record: BASE's, or the first other release (by year) that has it."""
    spec = cfg.get("lineage_ids") or {}
    order = [BASE] + sorted((r for r in cfg["releases"] if r != BASE), key=lambda r: cfg["releases"][r]["year"])
    out = []
    for base_name, lineage in (spec.get("ids") or {}).items():
        release, name = next((r, name_in(cfg, r, base_name)) for r in order
                             if name_in(cfg, r, base_name) in built[r]["records"])
        why = (spec.get("overrides") or {}).get(base_name)
        label = built[release]["records"][name].get("label")
        note = (f"Chosen by hand: {' '.join(why.split())}" if why else
                f"A slug of CDC's short label, {label!r}" + ("" if name.startswith("qn") else ".")) 
        if base_name.startswith("qn"):
            note = f"Its question's id plus \"_qn\", for CDC's dichotomous recode ({label!r})."
        out.append({"member": {"release": release, "table": "national", "name": name}, "name": lineage,
                    "origin": {"origin": "hand", **spec["by"], "note": note}})
    return out


# ------------------------------------------------------------ main

def main():
    cfg = yaml.safe_load((ROOT / "build" / "slice.yaml").read_text())
    paths = src_paths()
    rows = content.rows(paths[CONTENT])
    by_key = {r.key(): r for r in rows}
    report, groups, links, histories, kinds, built = [], [], [], [], {}, {}
    for release, spec in cfg["releases"].items():
        spec = {**spec, "id": release}
        names = spec["variables"]
        guide = paths[spec["guide"]]
        ctx = {"rows": rows, "by_key": by_key, "report": [], "rows_of": {}, "appendix_q": {},
               "layout": sadc.layout(paths[spec["input"]]),
               "formats": sadc.formats(paths[spec["formats"]], paths[spec["input"]])}
        if spec.get("combined_guide", True):
            ctx.update({
                "appendix": appendix_c(guide),
                "descriptions": guide_table(guide, ["year", "weight", "stratum", "PSU"]),
                "notes": notes_from(guide),
                "qn_sentence": guide_sentence(guide, "The dichotomous variables are set to", " Dichotomized")})
        else:
            # The single-year Data User's Guide: its Appendix A has Appendix C's layout. Its sample
            # variables and race and ethnicity describe the single-year file, not the combined one.
            # The sample variables' descriptions and the race note are carried by hand from the
            # BASE release's combined guide, labeled as such (see carried_origin).
            base_guide = paths[cfg["releases"][BASE]["guide"]]
            ctx.update({
                "appendix": appendix_c(guide, "Appendix A:", "Appendix B:"),
                "descriptions": guide_table(base_guide, ["year", "weight", "stratum", "PSU"]),
                "notes": notes_from(base_guide),
                "base_appendix": appendix_c(base_guide),
                "base_layout": sadc.layout(paths[cfg["releases"][BASE]["input"]]),
                "base_formats": sadc.formats(paths[cfg["releases"][BASE]["formats"]], paths[cfg["releases"][BASE]["input"]]),
                "qn_sentence": guide_sentence(guide, "The ROIs are set to", " The numerator")})
        raw, ctx["counts"], ctx["codes"], ctx["by_year"] = read_data(paths, spec, names)
        records = {}
        for name in names:
            rec, kind, base_name = build_record(cfg, release, spec, name, ctx)
            kinds[(release, name)] = (kind, base_name)
            records[name] = rec
        built[release] = {"records": records, "spec": spec, **ctx}

        # ---- checks against the data, and between the documents
        report += [f"## Release {release}", "",
                   f"- Data: {len(raw):,} rows, years {min(raw['year'])}-{max(raw['year'])}; "
                   f"{len(names)} of the layout's {len(ctx['layout'])} columns in this slice"] + ctx["report"]
        problems = []
        for name, rec in records.items():
            listed = {str(v["code"]) for v in rec.get("values", [])}
            if rec.get("values"):
                problems += [f"- C4 `{name}`: code {c!r} occurs {n:,} times; not in values"
                             for c, n in ctx["codes"][name].items() if c not in listed]
            recorded = {a["wave"] for a in rec["availability"]}
            if recorded != set(ctx["counts"][name]):
                problems.append(f"- C5 `{name}`: recorded, no data {sorted(recorded - set(ctx['counts'][name]))}; "
                                f"data, not recorded {sorted(set(ctx['counts'][name]) - recorded)}")
        dupes = int(raw["record"].duplicated().sum())
        report.append(f"- C12: key `record` is unique: {'yes' if not dupes else f'no, {dupes} duplicates'}")
        report += problems or ["- C4, C5: every code in the data is in `values`, and each variable's recorded "
                               "years are exactly the years with non-missing data."]
        report += ["", f"Appendix {spec.get('appendix', 'C')}, the content document and the formats compared:", ""]
        diffs = []
        for name, c in ctx["appendix_q"].items():
            base = next(r for r in ctx["rows_of"][name] if spec["year"] in r.years)
            if c["question"] != base.question:
                diffs.append(f"- `{name}` question: Appendix C {c['question']!r}; content {base.question!r}")
        for name, rws in ctx["rows_of"].items():
            base = next(r for r in rws if spec["year"] in r.years)
            fmt = [l for c, l in ctx["formats"].get(name) or [] if c not in (".", " ")]
            if fmt != [l for _, l in base.options]:
                diffs.append(f"- `{name}` options: formats {fmt}; content {[l for _, l in base.options]}")
        report += (diffs or ["- No differences."]) + [""]

        # ---- groups: the guide's categories, and the content document's topics
        section = defaultdict(list)
        for name in names:
            kind = kinds[(release, name)][0]
            if name != "record":
                section[{"qn": "questionnaire", "question": "questionnaire", "demographic": "demographic"}.get(
                    kind, "demographic" if name.startswith("race") else "sample")].append(name)
        titles = {"sample": "Sample Variables", "demographic": "Demographic Variables",
                  "questionnaire": f"{spec['year']} Questionnaire Variables"}
        if spec.get("combined_guide", True):
            section_origin = origin_pub(spec["guide"], "Variables Included in the Combined Datasets")
            section_note = "A category of variables in the guide, limited to this slice."
        else:
            rule, version = RULES["sections"]
            section_origin = {"origin": "rule", "rule": rule, "rule_version": version, "source": cfg["releases"][BASE]["guide"],
                              "location": "Variables Included in the Combined Datasets",
                              "note": f"The {BASE} combined datasets guide's categories, assigned by the kind of "
                                      f"variable; {release} has no combined datasets guide yet."}
            section_note = "A category of variables in the combined datasets guide, limited to this slice."
        for cat, members in section.items():
            groups.append({"id": f"{release}.{cat}", "kind": "section", "label": titles[cat], "releases": [release],
                           "members": [ref(release, n) for n in members], "ordered": True,
                           "origin": section_origin, "note": section_note})
        topics = defaultdict(list)
        for name, rws in ctx["rows_of"].items():
            topics[rws[-1].topic].append(name)
        for topic, members in topics.items():
            slug = re.sub(r"[^a-z0-9]+", "-", " ".join(topic.lower().split()[:4])).strip("-")
            groups.append({"id": f"{release}.topic.{slug}", "kind": "section", "label": topic, "releases": [release],
                           "members": [ref(release, n) for n in members], "ordered": True,
                           "origin": origin_pub(CONTENT, "topic headings"),
                           "note": "A topic heading of the Questionnaire Content document, limited to this slice."})

        # ---- each qn is derived from its q
        for name in names:
            m = re.fullmatch(r"qn(\d+)", name)
            if m and f"q{m.group(1)}" in records:
                c = ctx["appendix"].get(f"QN{m.group(1)}", {})
                links.append({"from": ref(release, name), "to": ref(release, f"q{m.group(1)}"),
                              "relations": ["derived_from"],
                              "origin": {**origin_pub(spec["guide"],
                                                      f"Appendix {spec.get('appendix', 'C')}, p. {c.get('page')}"),
                                         "note": f"CDC's definition: numerator, {c.get('Numerator')}; "
                                                 f"denominator, {c.get('Denominator')}"}})
        # ---- code histories, for items whose response options changed
        if release == BASE:
            for name in names:
                rws = ctx["rows_of"].get(name) or []
                if len({tuple(l for _, l in r.options) for r in rws}) > 1:
                    histories.append(history(name, rws, ctx["layout"][name].char, spec["year"]))

    # Links between consecutive releases (by year): each release to the next.
    link_report = []
    order = sorted(cfg["releases"], key=lambda r: cfg["releases"][r]["year"])
    for old, new in zip(order, order[1:]):
        more, lines = release_links(cfg, built[old], built[old]["spec"], built[new], kinds)
        links += more
        link_report += [f"## Links from {old} to {new}", ""] + lines + [""]

    for release in cfg["releases"]:
        jsonl(META / "releases" / release / "national" / "variables.jsonl", built[release]["records"].values())
    jsonl(META / "groups.jsonl", groups)
    jsonl(META / "annotations" / "topics.jsonl", topic_annotations(cfg, built))
    jsonl(META / "lineage_names.jsonl", lineage_names(cfg, built))
    jsonl(META / "links.jsonl", links)
    jsonl(META / "histories.jsonl", histories)
    recs = [r for release in cfg["releases"] for r in built[release]["records"].values()]
    jsonl(META / "derived" / "scale_signature.jsonl", scale_signatures(recs, per_release=True))
    head = ["# Build report: yrbss", "", "Generated by `build/build_records.py`. Do not edit.", "",
            f"- {len(recs)} records in {len(cfg['releases'])} releases; {len(groups)} groups, {len(links)} links, "
            f"{len(histories)} code histories", ""]
    (ROOT / "build" / "report.md").write_text("\n".join(head + report + link_report) + "\n")
    print((ROOT / "build" / "report.md").read_text())


if __name__ == "__main__":
    main()
