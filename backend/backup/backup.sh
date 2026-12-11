#!/bin/bash
set -Eeuo pipefail

BACKUP_INTERVAL_SECONDS="${BACKUP_INTERVAL_SECONDS:-86400}"
BACKUP_RETENTION_DAYS="${BACKUP_RETENTION_DAYS:-14}"
MYSQL_HOST="${MYSQL_HOST:-db}"
MYSQL_DATABASE="${MYSQL_DATABASE:?MYSQL_DATABASE is required}"
MYSQL_ROOT_PASSWORD="${MYSQL_ROOT_PASSWORD:?MYSQL_ROOT_PASSWORD is required}"
BACKUP_ENCRYPTION_KEY="${BACKUP_ENCRYPTION_KEY:?BACKUP_ENCRYPTION_KEY is required}"

if (( ${#BACKUP_ENCRYPTION_KEY} < 32 )); then
	echo "BACKUP_ENCRYPTION_KEY must contain at least 32 characters." >&2
	exit 1
fi
if [[ "$BACKUP_ENCRYPTION_KEY" == replace-with-* ]] ||
	[[ "$BACKUP_ENCRYPTION_KEY" == *aaaaaaaa* ]] ||
	[[ "$BACKUP_ENCRYPTION_KEY" == *BBBBBBBB* ]]; then
	echo "BACKUP_ENCRYPTION_KEY contains a placeholder or predictable value." >&2
	exit 1
fi

mkdir -p /backups

create_backup() {
	local timestamp plain encrypted
	timestamp="$(date -u +%Y%m%dT%H%M%SZ)"
	plain="/tmp/fundaprofaces-${timestamp}.sql.gz"
	encrypted="/backups/fundaprofaces-${timestamp}.sql.gz.enc"

	if MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mariadb-dump \
		--host="$MYSQL_HOST" \
		--user=root \
		--single-transaction \
		--routines \
		--events \
		--triggers \
		--databases "$MYSQL_DATABASE" 2>/tmp/fundaprofaces-backup-error.log | gzip -9 > "$plain"; then
		openssl enc -aes-256-cbc -pbkdf2 -salt \
			-pass env:BACKUP_ENCRYPTION_KEY \
			-in "$plain" -out "${encrypted}.tmp"
		mv "${encrypted}.tmp" "$encrypted"
		chmod 0600 "$encrypted"
		echo "Backup created: $encrypted"
	else
		echo "Backup failed: $(cat /tmp/fundaprofaces-backup-error.log)" >&2
	fi

	rm -f "$plain"
	find /backups -type f -name 'fundaprofaces-*.sql.gz.enc' -mtime "+$BACKUP_RETENTION_DAYS" -delete
}

echo "Starting automated backups every ${BACKUP_INTERVAL_SECONDS}s; retention ${BACKUP_RETENTION_DAYS} days."
create_backup

while true; do
	sleep "$BACKUP_INTERVAL_SECONDS" &
	wait $!
	create_backup
done
