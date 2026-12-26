"""CSV / Excel loading and {variable} substitution."""
import csv
import datetime
import re
from pathlib import Path

PLACEHOLDER = re.compile(r"\{([^{}\n]+)\}")
COUNTER = re.compile(r"#+")  # {#} -> 7, {###} -> 007
BUILTINS = {"date", "time"}


def fill(text, row, number=1):
    """Replace {name}: a column first, then date/time/counter; else keep it."""
    def value(match):
        name = match[1].strip()
        if name in row:
            return row[name]
        if COUNTER.fullmatch(name):
            return str(number).zfill(len(name))
        if name == "date":
            return datetime.date.today().isoformat()
        if name == "time":
            return datetime.datetime.now().strftime("%H:%M")
        return match[0]

    return PLACEHOLDER.sub(value, text)


def placeholders(text):
    """Names that need a spreadsheet column."""
    return {name for m in PLACEHOLDER.findall(text)
            if (name := m.strip()) not in BUILTINS and not COUNTER.fullmatch(name)}


def has_counter(text):
    return any(COUNTER.fullmatch(m.strip()) for m in PLACEHOLDER.findall(text))


def _cell(value):
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, datetime.datetime) and value.time() == datetime.time():
        return value.date().isoformat()
    return str(value).strip()


def load_table(path):
    """Return (column names, list of row dicts). First row is the header."""
    path = Path(path)
    if path.suffix.lower() in (".xlsx", ".xlsm"):
        import openpyxl

        book = openpyxl.load_workbook(path, read_only=True, data_only=True)
        table = [[_cell(v) for v in r]
                 for r in book.active.iter_rows(values_only=True)]
        book.close()
    else:
        raw = path.read_bytes()
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("cp1252")  # Excel's "CSV" export on Windows
        try:
            dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
        except csv.Error:
            dialect = csv.excel  # single column
        table = [[_cell(v) for v in r]
                 for r in csv.reader(text.splitlines(True), dialect)]
    table = [r for r in table if any(r)]
    if not table:
        return [], []
    columns = [name or f"column {i + 1}" for i, name in enumerate(table[0])]
    rows = [{c: (r[i] if i < len(r) else "") for i, c in enumerate(columns)}
            for r in table[1:]]
    return columns, rows
