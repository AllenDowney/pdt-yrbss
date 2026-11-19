"""Parse CDC's "YRBS Questionnaire Content 1991-2023" (pdftotext -layout) into rows.

The document is a table. Each row is one wording of one question, with its response
options, and one column per survey year holding the question number it had in that
year's national dataset ("Q26"), "—" when it wasn't asked, and a trailing "*" when it
was asked on the national questionnaire only. Its own words: "The question numbers used
in this document match the variable names used in YRBS datasets."

    rows(path) -> [Row]   in document order, with part, topic, question, options, years

Only layout is removed: page headers and footers, line breaks from page width, and the
indentation of wrapped options. Text is otherwise verbatim (STANDARD.md §3, rule 3).
"""

import re
from dataclasses import dataclass, field

PARTS = ("Standard and National High School Questionnaire Content",
         "Questions on National Questionnaire Only",
         "Standard Middle School Questionnaire Content")
TOPICS = {"Demographics", "Height and Weight", "Unintentional Injuries and Violence", "Tobacco Use",
          "Electronic Vapor Product Use", "Alcohol and Other Drug Use", "Sexual Behaviors",
          "Weight Management", "Dietary Behaviors", "Physical Inactivity", "Physical Activity", "HIV",
          "Other Topics", "Other Health Topics", "Sexual Identity"}
CELL = re.compile(r"Q\d+\*?|—")
OPTION = re.compile(r"^([A-Z])\.\s+(.*)$")


@dataclass
class Row:
    part: str
    topic: str
    page: int
    lines: list = field(default_factory=list)       # left-column text lines
    cells: dict = field(default_factory=dict)       # year -> "Q26" / "Q26*" / "—"

    @property
    def years(self):
        """{year: question number} for the years the row was asked (the '*' kept)."""
        return {y: c for y, c in sorted(self.cells.items()) if c != "—"}

    def split(self):
        """(question text, [(letter, label)]): wrapped lines joined with single spaces."""
        question, options = [], []
        for line in self.lines:
            m = OPTION.match(line.strip())
            if m and (options or question):
                options.append([m.group(1), m.group(2).strip()])
            elif options:
                options[-1][1] += " " + line.strip()
            else:
                question.append(line.strip())
        return " ".join(question), [tuple(o) for o in options]

    @property
    def question(self):
        return self.split()[0]

    @property
    def options(self):
        return self.split()[1]

    def key(self):
        """A stable id: the first year asked and its question number, e.g. '1999:Q22'."""
        y, q = next(iter(self.years.items()))
        return f"{y}:{q}"


def _topic(text):
    """The topic heading on this line, or None. A heading can be long ("Sexual Behaviors that
    Contribute to ...") and pdftotext sometimes prints a stray "I" before it (an icon)."""
    for t in (text, text[1:] if text.startswith("I") else None):
        if t and (t in TOPICS or (any(t.startswith(x + " ") for x in TOPICS) and not t.endswith("?"))):
            return t
    return None


def _header(line):
    """{year: centre column} if line is the table's header, else None."""
    if "Question and Response Options" not in line:
        return None
    return {int(m.group()): (m.start() + m.end()) / 2 for m in re.finditer(r"\b(19|20)\d\d\b", line)}


def rows(path):
    pages = open(path, encoding="utf-8").read().split("\f")
    out, part, topic = [], None, None
    for pageno, page in enumerate(pages, start=1):
        lines = page.split("\n")
        # Some pages indent the whole table; remove the page's common indent.
        top = next((i for i, l in enumerate(lines) if _header(l)), len(lines))
        end = next((i for i, l in enumerate(lines) if l.strip().startswith("— Question was not asked")), len(lines))
        body = [l for l in lines[top + 1:end] if l.strip()]
        indent = min((len(l) - len(l.lstrip()) for l in body), default=0)
        years = None
        for line in lines:
            if line[:indent].strip() == "":
                line = line[indent:]
            title = line.strip()
            if title in PARTS:
                if title != part:
                    part, topic = title, None
                continue
            if years is None:
                years = _header(line)
                continue
            if title.startswith("— Question was not asked"):
                break
            if not title or title == "[Back to table of contents]":    # a link, not content
                continue
            cut = min(years.values()) - 4
            cells = [(m.group(), (m.start() + m.end()) / 2) for m in CELL.finditer(line) if m.start() >= cut]
            text = line[:int(cut)].rstrip() if cells else line.rstrip()
            heading = _topic(text.strip()) if not cells else None
            if heading:
                topic = heading
                continue
            current = out[-1] if out and out[-1].page_open else None
            # an option, or an option's wrapped line: indented, or (unindented) starting in lowercase
            is_option = bool(OPTION.match(text.strip())) or (text.startswith("   ") and text.strip()) or bool(
                current is not None and current.has_options and (text.strip()[:1].islower() or text.strip()[:1].isdigit()))
            starts_new = text.strip() and not is_option and (
                current is None or current.has_options or current.part != part)
            if starts_new:
                if current is not None:
                    current.page_open = False
                row = Row(part, topic, pageno)
                row.page_open, row.has_options = True, False
                out.append(row)
                current = row
            if current is None:
                continue
            if text.strip():
                current.lines.append(text.strip() if not is_option or OPTION.match(text.strip()) else text)
                if OPTION.match(text.strip()) and len(current.lines) > 1:
                    current.has_options = True
            if len(cells) == len(years):          # one cell per year: their order is enough
                current.cells.update(zip(sorted(years), (c for c, _ in cells)))
            else:                                  # e.g. a blank cell: place each by its column
                for cell, centre in cells:
                    year = min(years, key=lambda y: abs(years[y] - centre))
                    current.cells[year] = cell
        # a row never continues across a page: each page repeats the header
        if out:
            out[-1].page_open = False
    return [r for r in out if r.cells]


if __name__ == "__main__":
    import sys
    for r in rows(sys.argv[1]):
        if len(sys.argv) > 2 and not any(s.lower() in r.question.lower() for s in sys.argv[2:]):
            continue
        print(r.part[:9], "|", r.topic, "| p.", r.page, "|", r.key(), "|", " ".join(f"{y % 100:02d}:{q}" for y, q in r.years.items()))
        print("   ", r.question)
        for o in r.options:
            print("     ", o)
