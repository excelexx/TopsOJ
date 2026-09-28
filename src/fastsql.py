"""Drop-in fast path for ``cs50.SQL.execute``.

cs50 re-lexes every statement with sqlparse, escapes each value by building
sqlparse tokens (a list is joined and *re-parsed*), inlines the literals, and
hands the result to ``sqlalchemy.text()``. Measured on production data that
costs ~1.4 ms for a one-row lookup against ~0.06 ms for the same work done
directly, 5 ms just to parse the /problems listing query, and 130 ms to bind a
500-element ``IN (?)`` list. Pages issue 10-20 queries, so most of the site's
request time was spent in the wrapper rather than in SQLite.

``install(sql)`` replaces ``execute`` on one cs50 ``SQL`` instance with a
version that keeps cs50's observable behaviour:

* same return values (list of dicts / lastrowid / rowcount / True),
* same errors (ValueError on constraint violations, RuntimeError on bad SQL and
  placeholder mistakes),
* same BEGIN/COMMIT-per-statement autocommit and thread-local connection
  handling, including the ``_autocommit`` flag toggled by ``BEGIN``,
* same value transformations, including the ``\\:`` escapes the app adds for
  cs50 (see helpers.escape_bind_colons),

but parses each distinct statement once (LRU cache) and passes values as real
bound parameters, so SQLite can also reuse its prepared statements.

Anything the fast path is not sure about -- placeholders in statements other
than SELECT/INSERT/UPDATE/DELETE (SQLite rejects bound values in DDL and
PRAGMA), dev-mode SQL logging, or a failure while building the template --
falls through to the original cs50 implementation.
"""

import datetime
import functools
import os
import re

import sqlalchemy
import sqlparse
from cs50.sql import _data, _parse_placeholder

_T = sqlparse.tokens
_COMMANDS = ("BEGIN", "CREATE VIEW", "DELETE", "INSERT", "SELECT", "START", "UPDATE")
_BINDABLE = {"SELECT", "INSERT", "UPDATE", "DELETE"}
_CMD_TTYPES = (_T.Keyword, _T.Keyword.DDL, _T.Keyword.DML)
# Clause keywords used to decide whether a placeholder sits in an ORDER BY /
# GROUP BY list, where a bound integer would be a constant rather than a column
# position. Such placeholders are inlined exactly as cs50 did.
_CLAUSES = {
    "SELECT", "FROM", "WHERE", "GROUP BY", "ORDER BY", "HAVING", "LIMIT",
    "OFFSET", "SET", "VALUES", "ON", "UNION", "UNION ALL", "EXCEPT",
    "INTERSECT", "RETURNING", "WINDOW", "USING",
}
# cs50 escapes colons in string literals so sqlalchemy.text() will not read
# them as bind parameters; text() then strips any "\:" it sees. Replicating both
# steps keeps stored values byte-identical to what cs50 produced.
_CS50_STR_ESC = re.compile(r"(^'|\s+):")
_CS50_SYM_ESC = re.compile(r'(^"|\s+):')
_TEXT_UNESC = re.compile(r"\x5c(:[\w\$]*)(?![:\w\$])", re.UNICODE)

_FALLBACK = object()
_INT_MIN, _INT_MAX = -(2 ** 63), 2 ** 63 - 1


class _Template:
    __slots__ = ("command", "paramstyle", "parts", "names", "inline")

    def __init__(self, command, paramstyle, parts, names, inline):
        self.command = command
        self.paramstyle = paramstyle
        self.parts = parts      # len(names) + 1 static SQL chunks
        self.names = names      # per placeholder: None | int | str
        self.inline = inline    # per placeholder: inline literal instead of binding


@functools.lru_cache(maxsize=4096)
def _template(sql):
    statements = sqlparse.parse(sqlparse.format(sql, strip_comments=True).strip())
    if len(statements) > 1:
        raise RuntimeError("too many statements at once")
    if len(statements) == 0:
        raise RuntimeError("missing statement")

    full = " ".join(
        str(tok) for tok in statements[0].tokens if tok.ttype in _CMD_TTYPES
    ).upper()
    command = next((cmd for cmd in _COMMANDS if full.startswith(cmd)), None)

    tokens = list(statements[0].flatten())
    parts, names, inline = [], [], []
    paramstyle = None
    chunk = []
    clause = None
    for tok in tokens:
        ttype = tok.ttype
        if ttype == _T.Name.Placeholder:
            style, name = _parse_placeholder(tok)
            if paramstyle is None:
                paramstyle = style
            elif style != paramstyle:
                raise RuntimeError("inconsistent paramstyle")
            parts.append("".join(chunk))
            chunk = []
            names.append(name)
            inline.append(clause in ("ORDER BY", "GROUP BY"))
            continue
        value = tok.value
        if ttype in (_T.Literal.String, _T.Literal.String.Single):
            value = _CS50_STR_ESC.sub(r"\1\:", value)
        elif ttype == _T.Literal.String.Symbol:
            value = _CS50_SYM_ESC.sub(r'\1\:', value)
        elif ttype in _T.Keyword:
            upper = value.upper()
            normalized = " ".join(upper.split())
            if normalized in _CLAUSES or normalized.endswith("JOIN"):
                clause = normalized
        chunk.append(value)
    parts.append("".join(chunk))
    parts = [_TEXT_UNESC.sub(r"\1", p) for p in parts]

    if names and command not in _BINDABLE:
        return _FALLBACK
    return _Template(command, paramstyle, tuple(parts), tuple(names), tuple(inline))


def _text_str(value):
    """A str value exactly as cs50 + sqlalchemy.text() would have stored it."""
    if ":" not in value:
        return value
    literal = "'" + value.replace("'", "''") + "'"
    literal = _CS50_STR_ESC.sub(r"\1\:", literal)
    literal = _TEXT_UNESC.sub(r"\1", literal)
    return literal[1:-1].replace("''", "'")


def _scalar(value, in_list):
    """Convert one value the way cs50's _escape would render it."""
    if isinstance(value, bool):
        return 1 if value else 0
    if isinstance(value, bytes):
        return value
    if isinstance(value, datetime.datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(value, datetime.date):
        return value.strftime("%Y-%m-%d")
    if isinstance(value, datetime.time):
        return value.strftime("%H:%M:%S")
    if isinstance(value, float):
        return value
    if isinstance(value, int):
        value = int(value)
        # An out-of-range integer literal is read by SQLite as REAL.
        return value if _INT_MIN <= value <= _INT_MAX else float(value)
    if isinstance(value, str):
        if in_list:
            # cs50 does not colon-escape list members, but text() still
            # strips any "\:" in them.
            return _TEXT_UNESC.sub(r"\1", value) if "\\" in value else str(value)
        return _text_str(str(value))
    if value is None:
        return None
    raise RuntimeError("unsupported value: {}".format(value))


def _rows(result):
    """SELECT rows as dicts, straight from the DBAPI cursor.

    SQLAlchemy's Row/RowMapping objects cost ~5 us per row, which made the
    14k-row problem-id list on /problems take 70 ms instead of 9 ms. Results
    with a repeated column name keep SQLAlchemy's handling, since its mapping
    treats those keys differently from a plain dict.
    """
    cursor = result.cursor
    if cursor is None or cursor.description is None:
        return [dict(row) for row in result.mappings().all()]
    keys = [d[0] for d in cursor.description]
    if len(set(keys)) != len(keys):
        return [dict(row) for row in result.mappings().all()]
    rows = cursor.fetchall()
    result.close()
    return [dict(zip(keys, row)) for row in rows]


def install(sql):
    """Replace ``sql.execute`` with the cached, parameter-binding fast path."""
    original = sql.execute
    name = sql._name()
    engine = sql._engine
    escape = sql._escape

    def _render(tpl, args, kwargs):
        names, inline, parts = tpl.names, tpl.inline, tpl.parts
        paramstyle = tpl.paramstyle
        if paramstyle is None:
            if args:
                paramstyle = "qmark"
            elif kwargs:
                paramstyle = "named"

        if paramstyle in ("qmark", "format"):
            if len(names) != len(args):
                raise RuntimeError(
                    "{} placeholders ({}) than values ({})".format(
                        "fewer" if len(names) < len(args) else "more",
                        ", ".join("?" for _ in names),
                        ", ".join(str(escape(a)) for a in args),
                    )
                )
            values = args
        elif paramstyle == "numeric":
            for i in names:
                if i >= len(args):
                    raise RuntimeError("missing value for placeholder (:{})".format(i + 1))
            unused = set(range(len(args))) - set(names)
            if unused:
                raise RuntimeError(
                    "unused {} ({})".format(
                        "value" if len(unused) == 1 else "values",
                        ", ".join(str(escape(args[i])) for i in unused),
                    )
                )
            values = [args[i] for i in names]
        elif paramstyle in ("named", "pyformat"):
            for n in names:
                if n not in kwargs:
                    fmt = ":{}" if paramstyle == "named" else "%{}s"
                    raise RuntimeError(("missing value for placeholder (" + fmt + ")").format(n))
            unused = kwargs.keys() - set(names)
            if unused:
                if paramstyle == "named":
                    raise RuntimeError("unused values ({})".format(", ".join(unused)))
                raise RuntimeError(
                    "unused {} ({})".format(
                        "value" if len(unused) == 1 else "values", ", ".join(unused)
                    )
                )
            values = [kwargs[n] for n in names]
        else:
            values = ()

        if not names:
            return parts[0], ()
        out = [parts[0]]
        params = []
        for i, value in enumerate(values):
            if inline[i]:
                out.append(str(escape(value)))
            elif isinstance(value, (list, tuple)):
                out.append(", ".join("?" * len(value)))
                params.extend(_scalar(v, True) for v in value)
            else:
                out.append("?")
                params.append(_scalar(value, False))
            out.append(parts[i + 1])
        return "".join(out), tuple(params)

    def execute(statement, *args, **kwargs):
        if os.getenv("FLASK_ENV") == "development":
            return original(statement, *args, **kwargs)
        try:
            tpl = _template(statement)
        except RuntimeError:
            raise
        except Exception:
            return original(statement, *args, **kwargs)
        if tpl is _FALLBACK:
            return original(statement, *args, **kwargs)
        if args and kwargs:
            raise RuntimeError("cannot pass both positional and named parameters")
        # Nested lists and other unsupported values raise here, as in cs50.
        text, params = _render(tpl, args, kwargs)

        connection = getattr(_data, name, None)
        if connection is None:
            connection = engine.connect()
            setattr(_data, name, connection)

        command = tpl.command
        try:
            if command in ("BEGIN", "START"):
                sql._autocommit = False
            autocommit = sql._autocommit
            if autocommit:
                connection.exec_driver_sql("BEGIN")
            result = (
                connection.exec_driver_sql(text, params)
                if params
                else connection.exec_driver_sql(text)
            )
            # Rows are read before COMMIT (cs50 read them after), so a
            # SELECT never outlives the transaction it ran in.
            if command == "SELECT":
                ret = _rows(result)
            elif command == "INSERT":
                ret = result.lastrowid if result.rowcount == 1 else None
            elif command in ("DELETE", "UPDATE"):
                ret = result.rowcount
            else:
                ret = True
            if autocommit:
                connection.exec_driver_sql("COMMIT")
        except sqlalchemy.exc.IntegrityError as e:
            if sql._autocommit:
                connection.exec_driver_sql("ROLLBACK")
            err = ValueError(e.orig)
            err.__cause__ = None
            raise err
        except (sqlalchemy.exc.OperationalError, sqlalchemy.exc.ProgrammingError) as e:
            sql._disconnect()
            err = RuntimeError(e.orig)
            err.__cause__ = None
            raise err
        if sql._autocommit:
            sql._disconnect()
        return ret

    execute.__wrapped__ = original
    sql.execute = execute
    return sql
