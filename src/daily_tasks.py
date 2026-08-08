#!/usr/bin/python3
import datetime
import os
import re
import shutil

BACKUP_DIR = 'backups'
LOG_DIR = 'logs'
APP_LOG = os.path.join(LOG_DIR, 'application.log')
MAX_ROTATED_LOGS = 14


# Backup database if exists (single rolling backup file)
if os.path.exists('database.db'):
    os.makedirs(BACKUP_DIR, exist_ok=True)
    shutil.copy2('database.db', os.path.join(BACKUP_DIR, 'database.db.bak'))
    os.chmod(os.path.join(BACKUP_DIR, 'database.db.bak'), 0o600)

# Backup metadata if exists (single rolling backup directory)
if os.path.exists('metadata'):
    os.makedirs(BACKUP_DIR, exist_ok=True)
    metadata_backup_path = os.path.join(BACKUP_DIR, 'metadata')
    if os.path.exists(metadata_backup_path):
        shutil.rmtree(metadata_backup_path)
    shutil.copytree('metadata', metadata_backup_path)
    os.chmod(metadata_backup_path, 0o700)


# rotate logs with bounded retention to avoid unbounded growth
if os.path.exists(APP_LOG):
    timestamp = datetime.datetime.now().strftime("%d-%m-%Y")
    rotated_log = os.path.join(LOG_DIR, f"{timestamp}-application.log")

    # daily overwrite keeps one file per day
    shutil.copy2(APP_LOG, rotated_log)
    open(APP_LOG, "w").close()

    # Retain only the most recent MAX_ROTATED_LOGS rotated logs
    pattern = re.compile(r'^\d{2}-\d{2}-\d{4}-application\.log$')
    rotated_logs = [
        filename for filename in os.listdir(LOG_DIR)
        if pattern.match(filename)
    ]
    rotated_logs.sort(
        key=lambda name: datetime.datetime.strptime(name[:10], "%d-%m-%Y"),
        reverse=True,
    )

    for old_log in rotated_logs[MAX_ROTATED_LOGS:]:
        os.remove(os.path.join(LOG_DIR, old_log))
