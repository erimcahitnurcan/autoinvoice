"""Protection against CSV/formula injection (OWASP: "CSV Injection").

Spreadsheet programs treat a cell that starts with ``=``, ``+``, ``-`` or ``@`` as a
formula. File names and text from invoices are untrusted, so a file called
``=HYPERLINK(...).pdf`` could run a formula on the accountant's machine. Prefixing
such values with an apostrophe makes the spreadsheet show them as plain text.

Only apply this to text columns: numbers are written as real numbers.
"""

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def neutralize_formula(value: str) -> str:
    """Return ``value`` prefixed with ``'`` if a spreadsheet would read it as a formula."""
    return "'" + value if value.startswith(_FORMULA_PREFIXES) else value
