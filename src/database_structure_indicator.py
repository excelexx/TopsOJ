import sqlite3
from pathlib import Path

from cs50 import SQL

__all__ = ["print_tree", "cdb", "prnt"]


DB_PATH = Path("database.db")
db = SQL(f"sqlite:///{DB_PATH}") if DB_PATH.exists() else None

def print_tree(cursor, table_name, level=0):
    cache=""
    """Print table name and its columns in a tree-like structure."""
    indent = '  ' * level
    cache+=f"{indent}- Table: {table_name}\n"
    
    # Get the columns of the table
    cursor.execute(f"PRAGMA table_info({table_name});")
    columns = cursor.fetchall()
    
    for column in columns:
        column_name = column[1]
        column_type = column[2]
        column_notnull = column[3]
        column_default = column[4]
        column_pk = column[5]
        cache+=f"{indent}  - Column: {column_name}, Type: {column_type}, Not Null: {column_notnull}, Default: {column_default}, PK: {column_pk}\n"
    cache+="\n"

    return cache

def cdb(filename):
    # Connect to SQLite database
    conn = sqlite3.connect(filename)
    cursor = conn.cursor()

    cache=""
    
    # Get all table names
    cursor.execute("SELECT name FROM sqlite_master WHERE type='table';")
    tables = cursor.fetchall()
    
    for table in tables:
        table_name = table[0]
        cache+=print_tree(cursor, table_name, level=1)
    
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
