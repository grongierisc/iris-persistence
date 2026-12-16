"""Evaluate the SQL dialect emitted by ``QuerySet`` against in-memory rows.

Private to :mod:`iris_persistence.testing`; it backs ``InMemoryRuntime``. It understands only the
statements the library generates (filters, ordering, ``TOP``, ``%VID`` pagination and
``COUNT(*)``) and mirrors IRIS semantics that matter for tests: three-valued NULL logic,
case-insensitive string comparison (default ``%String`` collation), and NULLs sorting first.
"""

from __future__ import annotations

import datetime
import decimal
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Optional

from iris_persistence.errors import IRISPersistenceError

_TOKEN = re.compile(
    r"""\s*(?:
        (?P<quoted>"(?:[^"]|"")*")
      | (?P<string>'(?:[^']|'')*')
      | (?P<number>\d+(?:\.\d+)?)
      | (?P<word>%?[A-Za-z_][\w%]*)
      | (?P<op><>|>=|<=|[=<>(),*?.])
    )""",
    re.VERBOSE,
)
_KEYWORDS = frozenset(
    {
        "SELECT",
        "TOP",
        "ALL",
        "FROM",
        "WHERE",
        "ORDER",
        "BY",
        "DESC",
        "ASC",
        "AND",
        "OR",
        "NOT",
        "IS",
        "NULL",
        "IN",
        "LIKE",
        "ESCAPE",
        "AS",
        "CAST",
        "COUNT",
    }
)
_HOROLOG_EPOCH_ORDINAL = datetime.date(1840, 12, 31).toordinal()

Row = dict[str, Any]
Predicate = Callable[[Row, tuple[Any, ...]], Optional[bool]]
Operand = Callable[[Row, tuple[Any, ...]], Any]
TableLoader = Callable[[str], list[Row]]


class UnsupportedSQL(IRISPersistenceError, NotImplementedError):
    """Raised for SQL the in-memory evaluator does not understand."""


@dataclass(frozen=True)
class _Token:
    kind: str
    text: str

    @property
    def keyword(self) -> str | None:
        upper = self.text.upper()
        return upper if self.kind == "word" and upper in _KEYWORDS else None


def _tokenize(sql: str) -> list[_Token]:
    tokens: list[_Token] = []
    position = 0
    sql = sql.rstrip()
    while position < len(sql):
        match = _TOKEN.match(sql, position)
        if match is None or match.end() == position:
            raise UnsupportedSQL(f"Cannot tokenize SQL near {sql[position:position + 20]!r}")
        kind = match.lastgroup or ""
        tokens.append(_Token(kind, match.group(kind)))
        position = match.end()
    return tokens


# -- IRIS value semantics ----------------------------------------------------


def date_to_logical(value: str) -> int:
    return datetime.date.fromisoformat(value).toordinal() - _HOROLOG_EPOCH_ORDINAL


def date_from_logical(value: Any) -> str:
    return datetime.date.fromordinal(_HOROLOG_EPOCH_ORDINAL + int(value)).isoformat()


def time_to_logical(value: str) -> int | float:
    parsed = datetime.time.fromisoformat(value)
    seconds = parsed.hour * 3600 + parsed.minute * 60 + parsed.second
    return seconds + parsed.microsecond / 1_000_000 if parsed.microsecond else seconds


def timestamp_to_logical(value: str) -> str:
    return datetime.datetime.fromisoformat(value).isoformat(sep=" ")


_CASTS: dict[str, Callable[[str], Any]] = {
    "DATE": date_to_logical,
    "TIME": time_to_logical,
    "TIMESTAMP": timestamp_to_logical,
}


def _as_number(value: Any) -> decimal.Decimal | None:
    if isinstance(value, bool):
        return decimal.Decimal(int(value))
    if isinstance(value, (int, float, decimal.Decimal)):
        return decimal.Decimal(str(value))
    if isinstance(value, str):
        try:
            return decimal.Decimal(value)
        except decimal.InvalidOperation:
            return None
    return None


def _comparable(left: Any, right: Any) -> tuple[Any, Any]:
    left_number, right_number = _as_number(left), _as_number(right)
    if left_number is not None and right_number is not None and not (
        isinstance(left, str) and isinstance(right, str)
    ):
        return left_number, right_number
    return str(left).upper(), str(right).upper()


def _compare(operator: str, left: Any, right: Any) -> bool | None:
    if left is None or right is None:
        return None
    left, right = _comparable(left, right)
    if operator == "=":
        return left == right
    if operator == "<>":
        return left != right
    if operator == ">":
        return left > right
    if operator == ">=":
        return left >= right
    if operator == "<":
        return left < right
    return left <= right


def _like(value: Any, pattern: Any, escape: str) -> bool | None:
    if value is None or pattern is None:
        return None
    regex = []
    characters = iter(str(pattern))
    for character in characters:
        if character == escape:
            regex.append(re.escape(next(characters, "")))
        elif character == "%":
            regex.append(".*")
        elif character == "_":
            regex.append(".")
        else:
            regex.append(re.escape(character))
    return re.fullmatch("".join(regex), str(value), re.IGNORECASE | re.DOTALL) is not None


def _and(values: Iterable[bool | None]) -> bool | None:
    result: bool | None = True
    for value in values:
        if value is False:
            return False
        if value is None:
            result = None
    return result


def _sort_key(value: Any) -> tuple[int, Any]:
    if value is None:
        return (0, "")
    number = _as_number(value)
    if number is not None and not isinstance(value, str):
        return (1, number)
    return (2, str(value).upper())


def _column_sort_key(column: str) -> Callable[[Row], tuple[int, Any]]:
    return lambda row: _sort_key(row.get(column))


# -- statements --------------------------------------------------------------


@dataclass
class _Select:
    top: int | None
    count: bool
    columns: list[tuple[str, str]]  # (source column key, output alias key)
    table: str | None
    subquery: Optional["_Select"]
    where: Predicate | None
    order: list[tuple[str, bool]] = field(default_factory=list)

    def run(self, tables: TableLoader, params: tuple[Any, ...]) -> list[tuple[Any, ...]]:
        rows = self._rows(tables, params)
        if self.count:
            return [(len(rows),)]
        return [tuple(row.get(column) for column, _alias in self.columns) for row in rows]

    def run_as_rows(self, tables: TableLoader, params: tuple[Any, ...]) -> list[Row]:
        return [
            {alias: row.get(column) for column, alias in self.columns}
            for row in self._rows(tables, params)
        ]

    def _rows(self, tables: TableLoader, params: tuple[Any, ...]) -> list[Row]:
        if self.subquery is not None:
            rows = self.subquery.run_as_rows(tables, params)
            for position, row in enumerate(rows, start=1):
                row["%VID"] = position
        else:
            rows = list(tables(self.table or ""))
        if self.where is not None:
            where = self.where
            rows = [row for row in rows if where(row, params) is True]
        # Stable sorts applied from the last key to the first give multi-key ordering.
        for column, descending in reversed(self.order):
            rows.sort(key=_column_sort_key(column), reverse=descending)
        return rows if self.top is None else rows[: self.top]


class _Parser:
    def __init__(self, sql: str):
        self.tokens = _tokenize(sql)
        self.position = 0
        self.placeholders = 0

    # token helpers
    def _peek(self, offset: int = 0) -> _Token | None:
        index = self.position + offset
        return self.tokens[index] if index < len(self.tokens) else None

    def _is(self, text: str, offset: int = 0) -> bool:
        token = self._peek(offset)
        return token is not None and (token.keyword == text or token.text == text)

    def _take(self, text: str | None = None) -> _Token:
        token = self._peek()
        if token is None or (text is not None and not self._is(text)):
            found = token.text if token else "end of SQL"
            raise UnsupportedSQL(f"Expected {text or 'a token'}, got {found!r}")
        self.position += 1
        return token

    def _accept(self, text: str) -> bool:
        if self._is(text):
            self.position += 1
            return True
        return False

    # grammar
    def statement(self) -> _Select:
        select = self._select()
        if self._peek() is not None:
            raise UnsupportedSQL(f"Unexpected trailing SQL at {self._peek().text!r}")  # type: ignore[union-attr]
        return select

    def _select(self) -> _Select:
        self._take("SELECT")
        top: int | None = None
        if self._accept("TOP"):
            top = None if self._accept("ALL") else int(self._take().text)
        count = False
        columns: list[tuple[str, str]] = []
        if self._is("COUNT"):
            self._take("COUNT")
            self._take("(")
            self._take("*")
            self._take(")")
            count = True
        else:
            columns.append(self._select_column())
            while self._accept(","):
                columns.append(self._select_column())
        self._take("FROM")
        table: str | None = None
        subquery: _Select | None = None
        if self._accept("("):
            subquery = self._select()
            self._take(")")
        else:
            table = self._table_name()
        where = self._expression() if self._accept("WHERE") else None
        order: list[tuple[str, bool]] = []
        if self._accept("ORDER"):
            self._take("BY")
            order.append(self._order_item())
            while self._accept(","):
                order.append(self._order_item())
        return _Select(top, count, columns, table, subquery, where, order)

    def _identifier(self) -> str:
        token = self._take()
        if token.kind == "quoted":
            return token.text[1:-1].replace('""', '"')
        if token.kind == "word" and token.keyword is None:
            return token.text
        raise UnsupportedSQL(f"Expected an identifier, got {token.text!r}")

    def _column_key(self) -> str:
        return self._identifier().upper()

    def _select_column(self) -> tuple[str, str]:
        column = self._column_key()
        alias = self._column_key() if self._accept("AS") else column
        return (column, alias)

    def _table_name(self) -> str:
        parts = [self._identifier()]
        while self._accept("."):
            parts.append(self._identifier())
        return ".".join(parts)

    def _order_item(self) -> tuple[str, bool]:
        column = self._column_key()
        if self._accept("DESC"):
            return (column, True)
        self._accept("ASC")
        return (column, False)

    def _expression(self) -> Predicate:
        terms = [self._conjunction()]
        while self._accept("OR"):
            terms.append(self._conjunction())
        if len(terms) == 1:
            return terms[0]

        def disjunction(row: Row, params: tuple[Any, ...]) -> bool | None:
            values = [term(row, params) for term in terms]
            if True in values:
                return True
            return None if None in values else False

        return disjunction

    def _conjunction(self) -> Predicate:
        terms = [self._negation()]
        while self._accept("AND"):
            terms.append(self._negation())
        if len(terms) == 1:
            return terms[0]
        return lambda row, params: _and(term(row, params) for term in terms)

    def _negation(self) -> Predicate:
        if self._accept("NOT"):
            inner = self._negation()

            def negated(row: Row, params: tuple[Any, ...]) -> bool | None:
                value = inner(row, params)
                return None if value is None else not value

            return negated
        if self._accept("("):
            inner = self._expression()
            self._take(")")
            return inner
        return self._predicate()

    def _predicate(self) -> Predicate:
        left = self._operand()
        if self._accept("IS"):
            negate = self._accept("NOT")
            self._take("NULL")
            return lambda row, params: (left(row, params) is None) != negate
        if self._accept("IN"):
            self._take("(")
            options = [self._operand()]
            while self._accept(","):
                options.append(self._operand())
            self._take(")")

            def contained(row: Row, params: tuple[Any, ...]) -> bool | None:
                value = left(row, params)
                results = [_compare("=", value, option(row, params)) for option in options]
                if True in results:
                    return True
                return None if None in results else False

            return contained
        if self._accept("LIKE"):
            pattern = self._operand()
            escape = ""
            if self._accept("ESCAPE"):
                escape = self._string_literal()
            return lambda row, params: _like(left(row, params), pattern(row, params), escape)
        operator = self._take().text
        if operator not in {"=", "<>", ">", ">=", "<", "<="}:
            raise UnsupportedSQL(f"Unsupported operator {operator!r}")
        right = self._operand()
        return lambda row, params: _compare(operator, left(row, params), right(row, params))

    def _string_literal(self) -> str:
        token = self._take()
        if token.kind != "string":
            raise UnsupportedSQL(f"Expected a string literal, got {token.text!r}")
        return token.text[1:-1].replace("''", "'")

    def _placeholder(self) -> Operand:
        self._take("?")
        index = self.placeholders
        self.placeholders += 1
        return lambda row, params: params[index]

    def _operand(self) -> Operand:
        token = self._peek()
        if token is None:
            raise UnsupportedSQL("Unexpected end of SQL")
        if token.text == "?":
            return self._placeholder()
        if token.kind == "string":
            literal = self._string_literal()
            return lambda row, params: literal
        if token.kind == "number":
            self.position += 1
            number = decimal.Decimal(token.text)
            return lambda row, params: number
        if token.keyword == "CAST":
            self._take("CAST")
            self._take("(")
            inner = self._placeholder()
            self._take("AS")
            target = self._take().text.upper()
            self._take(")")
            cast = _CASTS.get(target)
            if cast is None:
                raise UnsupportedSQL(f"Unsupported CAST target {target!r}")
            return lambda row, params: (
                None if inner(row, params) is None else cast(str(inner(row, params)))
            )
        column = self._column_key()
        return lambda row, params: row.get(column)


def execute(sql: str, params: tuple[Any, ...], tables: TableLoader) -> list[tuple[Any, ...]]:
    """Run one generated SELECT statement and return its result rows."""
    return _Parser(sql).statement().run(tables, params)
