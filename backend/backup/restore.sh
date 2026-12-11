#!/bin/bash
set -Eeuo pipefail

MYSQL_HOST="${MYSQL_HOST:-db}"
MYSQL_DATABASE="${MYSQL_DATABASE:?MYSQL_DATABASE is required}"
MYSQL_ROOT_PASSWORD="${MYSQL_ROOT_PASSWORD:?MYSQL_ROOT_PASSWORD is required}"
BACKUP_ENCRYPTION_KEY="${BACKUP_ENCRYPTION_KEY:?BACKUP_ENCRYPTION_KEY is required}"

if (( $# != 1)); then
	echo "Usage: docker compose ... exec backup fundaprofaces-restore /backups/<encrypted-backup>" >&2
	exit 1
fi

encrypted="$1"
plain="/tmp/fundaprofaces-restore.sql.gz"

if [[ ! -f "$encrypted" ]]; then
	echo "Backup not found: $encrypted" >&2
	exit 1
fi

openssl enc -d -aes-256-cbc -pbkdf2 \
	-pass env:BACKUP_ENCRYPTION_KEY \
	-in "$encrypted" -out "$plain"

echo "Restoring $encrypted into $MYSQL_DATABASE..."
gunzip -c "$plain" | MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mariadb \
	--host="$MYSQL_HOST" \
	--user=root \
	--database="$MYSQL_DATABASE"
rm -f "$plain"
echo "Restore completed."
