import sqlite3
from pathlib import Path

from cs50 import SQL

__all__ = ["print_tree", "cdb", "prnt"]


DB_PATH = Path("database.db")
db = SQL(f"sqlite:///{DB_PATH}") if DB_PATH.exists() else None


def _get_unique_columns(cursor, table_name):
    """
    Return a set of column names that are unique in the given table.
    This includes PRIMARY KEY columns and single-column UNIQUE constraints/indexes.
    """
    unique_cols = set()

    # Primary key columns and basic column metadata
    cursor.execute(f"PRAGMA table_info({table_name});")
    columns = cursor.fetchall()
    for column in columns:
        column_name = column[1]
        column_pk = column[5]
        if column_pk:
            unique_cols.add(column_name)

    # UNIQUE indexes / constraints
    cursor.execute(f"PRAGMA index_list({table_name});")
    indexes = cursor.fetchall()
    for index in indexes:
        # index row format: (seq, name, unique, origin, partial)
        index_name = index[1]
        is_unique_index = index[2]
        if not is_unique_index:
            continue

        cursor.execute(f"PRAGMA index_info({index_name});")
        idx_columns = cursor.fetchall()

        # Mark single-column unique indexes as unique for that column
        if len(idx_columns) == 1:
            unique_cols.add(idx_columns[0][2])

    return unique_cols


def print_tree(cursor, table_name, level=0):
    cache = ""
    """Print table name and its columns in a tree-like structure."""
    indent = '  ' * level
    cache += f"{indent}- Table: {table_name}\n"

    unique_cols = _get_unique_columns(cursor, table_name)

    # Get the columns of the table
    cursor.execute(f"PRAGMA table_info({table_name});")
    columns = cursor.fetchall()

    for column in columns:
        column_name = column[1]
        column_type = column[2]
        column_notnull = column[3]
        column_default = column[4]
        column_pk = column[5]
        column_unique = 1 if column_name in unique_cols else 0
        cache += (
            f"{indent}  - Column: {column_name}, Type: {column_type}, "
            f"Not Null: {column_notnull}, Default: {column_default}, "
            f"PK: {column_pk}, Unique: {column_unique}\n"
        )
    cache += "\n"

    return cache


def cdb(filename):
    # Connect to SQLite database
    conn = sqlite3.connect(filename)
    cursor = conn.cursor()

    cache = ""

    # Get all table names
    cursor.execute("SELECT name FROM sqlite_master WHERE type='table';")
    tables = cursor.fetchall()

    for table in tables:
        table_name = table[0]
        cache += print_tree(cursor, table_name, level=1)

    # Close connection
    conn.close()
    return cache


def prnt():
    if db is None:
        raise RuntimeError("database.db is missing; unable to query problem_solved.")
    ans = db.execute("SELECT problem_id,user_id FROM problem_solved")

    print(ans[0:10])


if __name__ == "__main__":
    if not DB_PATH.exists():
        raise SystemExit("database.db not found")
    print(cdb('database.db'))

    #print(db.execute("SELECT id FROM users WHERE username=:username",username="Jerrychenjikai"))
    #prnt()
