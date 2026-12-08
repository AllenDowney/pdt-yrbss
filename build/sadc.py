"""Read CDC's SADC (combined datasets) SAS programs.

    layout(input_sas)   -> {name: Column}      positions, $ flag and label, from the SAS input program
    formats(formats_sas, input_sas) -> {name: [(code, label)]}   value labels, from the formats program

The data file itself is read by the shared reader, `pdt.readers.read_sas_input`: a `$`
column keeps its text, blanks included (CDC's formats label " " as "Missing"), and a
numeric "." or blank becomes `Code(".")`.
"""

import re
from dataclasses import dataclass

from pdt.data import Code  # noqa: F401  (re-exported for the build)
from pdt.readers import parse_sas_input, read_sas_input


@dataclass
class Column:
    name: str
    char: bool
    start: int          # 0-based
    end: int            # exclusive
    label: str = None


def _block(text, keyword):
    """The statement starting at a line that is just `keyword`, up to its ';'."""
    m = re.search(rf"^{keyword}\s*$(.*?)^\s*;", text, re.M | re.S)
    if not m:
        raise ValueError(f"no {keyword} statement")
    return m.group(1)


def layout(input_sas):
    return {name: Column(name, is_text, start, end, label)
            for name, (start, end, is_text, label) in parse_sas_input(input_sas).items()}


# A code and its label, quoted with " or ' (the 2025 programs write the blank code as ' '='Missing').
VALUE = re.compile(r'''^\s*("([^"]*)"|'([^']*)'|\.|-?\d+(?:\.\d+)?|other)\s*=\s*(?:"([^"]*)"|'([^']*)')\s*;?\s*$''')


def formats(formats_sas, input_sas):
    """{variable: [(code, label)]} in the publisher's order. Codes are as stored: text for
    a $ format ("1", " "), numbers for a numeric one, and "." for SAS's missing value.
    `other="** Data Error **"` isn't a code and is left out."""
    text = open(formats_sas, encoding="latin-1").read()
    library, current = {}, None
    for line in text.splitlines():
        m = re.match(r"^\s*value\s+(\$?\w+)", line, re.I)
        if m:
            current = m.group(1).upper()
            library[current] = []
            continue
        m = VALUE.match(line)
        if current and m:
            raw = m.group(1)
            quoted = m.group(2) if m.group(2) is not None else m.group(3)
            label = m.group(4) if m.group(4) is not None else m.group(5)
            if raw == "other":
                continue
            if quoted is not None:
                code = quoted
            elif raw == ".":
                code = "."
            else:
                code = float(raw) if "." in raw else int(raw)
            library[current].append((code, label))
    assigned = {}
    for m in re.finditer(r"^(\w+)\s+(\$?\w+)\.\s*$", _block(open(input_sas, encoding="latin-1").read(), "format"), re.M):
        assigned[m.group(1)] = library.get(m.group(2).upper())
    return assigned


def read(dat, input_sas, names):
    """The data file as a raw frame with the columns asked for (pdt.readers.read_sas_input)."""
    return read_sas_input(dat, input_sas, list(names))
