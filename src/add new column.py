import sqlite3

def add_column_with_default(db_path, table_name, new_column_name, default_value):
    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()
    
    # Get the existing columns and their types
    existing_columns = get_table_columns(cursor, table_name)
    
    # Define the new column with its default value
    new_column_def = f"{new_column_name} INTEGER DEFAULT {default_value}"
    
    # Create a new table with the additional column
    create_table_sql = f"""
    CREATE TABLE {table_name}_new (
        {', '.join(existing_columns)},
        {new_column_def}
    );
    """
    cursor.execute(create_table_sql)
    
    # Copy data from the old table to the new table
    columns_names = ', '.join([col.split(' ')[0] for col in existing_columns])
    insert_sql = f"""
    INSERT INTO {table_name}_new ({columns_names})
    SELECT {columns_names}
    FROM {table_name};
    """
    cursor.execute(insert_sql)
    
    # Drop the old table
    cursor.execute(f"DROP TABLE {table_name};")
    
    # Rename the new table
    cursor.execute(f"ALTER TABLE {table_name}_new RENAME TO {table_name};")
    
    conn.commit()
    conn.close()

def get_table_columns(cursor, table_name):
    """Get column names and types of the table."""
    cursor.execute(f"PRAGMA table_info({table_name});")
    columns = cursor.fetchall()
    return [f"{column[1]} {column[2]}" for column in columns]

# Usage
add_column_with_default('database.db', 'users', 'time_taken_on_mental_math', 10000)
