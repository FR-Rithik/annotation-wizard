#!/bin/sh
set -eu

backup_name="${1:-}"
case "$backup_name" in
    aw-backup-*) ;;
    *) echo "Pass a backup directory name beginning with aw-backup-" >&2; exit 2 ;;
esac
case "$backup_name" in
    */*|*\\*) echo "Backup name must not contain a path" >&2; exit 2 ;;
esac

backup_dir="/backups/$backup_name"
database_dump="$backup_dir/database.dump"
storage_archive="$backup_dir/storage.tar.gz"
if [ ! -f "$database_dump" ] || [ ! -f "$storage_archive" ]; then
    echo "Backup is missing its database or storage archive" >&2
    exit 2
fi
(cd "$backup_dir" && sha256sum -c SHA256SUMS)

restore_db="aw_restore_drill_$(date -u +%Y%m%d%H%M%S)_$$"
storage_restore="/tmp/$restore_db"
created=0
cleanup() {
    rm -rf -- "$storage_restore"
    if [ "$created" = "1" ]; then
        PGUSER="$POSTGRES_USER" PGPASSWORD="$POSTGRES_PASSWORD" \
            dropdb --if-exists --host "$PGHOST" --port "$PGPORT" "$restore_db" >/dev/null
    fi
}
trap cleanup EXIT HUP INT TERM

existing="$(PGUSER="$POSTGRES_USER" PGPASSWORD="$POSTGRES_PASSWORD" \
    psql --host "$PGHOST" --port "$PGPORT" --dbname postgres --no-align --tuples-only \
    --command "SELECT 1 FROM pg_database WHERE datname = '$restore_db'")"
if [ -n "$existing" ]; then
    echo "Restore database name already exists; refusing to replace it" >&2
    exit 1
fi
PGUSER="$POSTGRES_USER" PGPASSWORD="$POSTGRES_PASSWORD" \
    createdb --host "$PGHOST" --port "$PGPORT" --template template0 "$restore_db"
created=1
PGUSER="$POSTGRES_USER" PGPASSWORD="$POSTGRES_PASSWORD" \
    pg_restore --exit-on-error --no-owner --no-acl --host "$PGHOST" --port "$PGPORT" \
    --dbname "$restore_db" "$database_dump"

version_count="$(PGUSER="$POSTGRES_USER" PGPASSWORD="$POSTGRES_PASSWORD" \
    psql --host "$PGHOST" --port "$PGPORT" --dbname "$restore_db" --no-align --tuples-only \
    --command 'SELECT count(*) FROM alembic_version')"
table_count="$(PGUSER="$POSTGRES_USER" PGPASSWORD="$POSTGRES_PASSWORD" \
    psql --host "$PGHOST" --port "$PGPORT" --dbname "$restore_db" --no-align --tuples-only \
    --command "SELECT count(*) FROM pg_tables WHERE schemaname = 'public'")"
if [ "$version_count" -lt 1 ] || [ "$table_count" -lt 1 ]; then
    echo "Restored database is missing its migration version or tables" >&2
    exit 1
fi

tar -tzf "$storage_archive" | awk '/^\// || /(^|\/)\.\.($|\/)/ { bad = 1 } END { exit bad }'
mkdir -m 700 "$storage_restore"
tar -xzf "$storage_archive" -C "$storage_restore"
echo "Restore verified: $table_count database tables and storage archive extracted"
