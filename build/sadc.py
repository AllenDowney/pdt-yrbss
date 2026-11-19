"""Read CDC's SADC (combined datasets) SAS programs and fixed-width data.

    layout(input_sas)   -> {name: Column}      positions, $ flag and label, from the SAS input program
    formats(formats_sas, input_sas) -> {name: [(code, label)]}   value labels, from the formats program
    read(dat, input_sas, names) -> raw frame for pdt.data (STANDARD.md §8)

The data file is ASCII, one record per line, laid out by the input program's column
ranges (`q26 $ 281-281`, `weight 125-134`). In the raw frame:
- a character (`$`) column keeps its text exactly, blanks included: CDC's formats label
  " " as "Missing", so " " is a code, as published;
- a numeric column holds int or float; SAS's missing value "." (and a blank field,
  which SAS also reads as missing) becomes `Code(".")`, as `pdt.readers.read_sas` does.

This is the dataset's own reader (STANDARD.md §8: "each dataset supplies only a reader
for the publisher's format"); `pdt.readers` has none for a SAS input program.
"""

import re
from dataclasses import dataclass

import pandas as pd

try:
    from pdt.data import Code
except ImportError:                      # the build runs without the library on the path
    class Code(str):
        pass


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
    text = open(input_sas, encoding="latin-1").read()
    cols = {}
    for m in re.finditer(r"^(\w+)\s+(\$)?\s*(\d+)-(\d+)\s*$", _block(text, "input"), re.M):
        cols[m.group(1)] = Column(m.group(1), bool(m.group(2)), int(m.group(3)) - 1, int(m.group(4)))
    for m in re.finditer(r'^(\w+)="([^"]*)"\s*$', _block(text, "label"), re.M):
        if m.group(1) in cols:
            cols[m.group(1)].label = m.group(2)
    return cols


VALUE = re.compile(r'^\s*("([^"]*)"|\.|-?\d+(?:\.\d+)?|other)\s*=\s*"([^"]*)"\s*;?\s*$')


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
            raw, quoted, label = m.group(1), m.group(2), m.group(3)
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


def _number(text):
    try:
        return int(text)
    except ValueError:
        return float(text)


def read(dat, input_sas, names):
    """The data file as a raw frame with the columns asked for (names as in the input program)."""
    cols = layout(input_sas)
    missing = [n for n in names if n not in cols]
    if missing:
        raise KeyError(f"{input_sas}: no column(s) {missing}")
    specs = [cols[n] for n in names]
    frame = pd.read_fwf(dat, colspecs=[(c.start, c.end) for c in specs], names=list(names), dtype=str,
                        header=None, encoding="latin-1", keep_default_na=False, delimiter="\n")
    out = {}
    for c in specs:
        cells = frame[c.name].tolist()
        if c.char:
            out[c.name] = pd.Series(cells, dtype=object)
        else:
            out[c.name] = pd.Series([Code(".") if s.strip() in ("", ".") else _number(s.strip()) for s in cells],
                                    dtype=object)
    return pd.DataFrame(out)
