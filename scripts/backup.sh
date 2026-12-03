#!/bin/sh
set -eu

retention_days="${BACKUP_RETENTION_DAYS:-14}"
case "$retention_days" in
    ''|*[!0-9]*) echo "BACKUP_RETENTION_DAYS must be a positive integer" >&2; exit 2 ;;
esac
if [ "$retention_days" -lt 1 ]; then
    echo "BACKUP_RETENTION_DAYS must be at least 1" >&2
    exit 2
fi

if find /data -type l -print -quit | grep -q .; then
    echo "Storage contains a symbolic link; refusing to archive it" >&2
    exit 1
fi

stamp="$(date -u +%Y%m%dT%H%M%SZ)"
backup_dir="/backups/aw-backup-$stamp"
mkdir -m 700 "$backup_dir"
cleanup() {
    if [ "${backup_complete:-0}" != "1" ]; then
        rm -rf -- "$backup_dir"
    fi
}
trap cleanup EXIT HUP INT TERM

pg_dump --format=custom --no-owner --no-acl --file="$backup_dir/database.dump"
tar -czf "$backup_dir/storage.tar.gz" -C /data -- .
chmod 600 "$backup_dir/database.dump" "$backup_dir/storage.tar.gz"
(cd "$backup_dir" && sha256sum database.dump storage.tar.gz > SHA256SUMS)
printf '{"created_at":"%s","database":"database.dump","storage":"storage.tar.gz"}\n' \
    "$stamp" > "$backup_dir/manifest.json"
chmod 600 "$backup_dir/SHA256SUMS" "$backup_dir/manifest.json"
backup_complete=1

find /backups -mindepth 1 -maxdepth 1 -type d -name 'aw-backup-*' \
    -mtime "+$retention_days" -exec rm -rf -- {} +
echo "Backup created: aw-backup-$stamp"
