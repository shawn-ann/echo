#!/usr/bin/env bash
# Echo 数据库每日备份：pg_dump 转储 + 保留最近 14 天。
# 用法：crontab -e 添加
#   0 3 * * * /root/echo/deploy/backup.sh >> /var/log/echo-backup.log 2>&1
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
COMPOSE_FILE="$ROOT_DIR/deploy/docker-compose.prod.yml"
ENV_FILE="$ROOT_DIR/.env"

BACKUP_DIR="${BACKUP_DIR:-/var/backups/echo}"
DB_USER="${DB_USER:-echo}"
DB_NAME="${DB_NAME:-echo}"
KEEP_DAYS="${KEEP_DAYS:-14}"

# 容器名随 compose 项目名变化（当前为 deploy-db-1），优先从 compose 反查，
# 避免写死容器名导致备份静默失败。可用 DB_CONTAINER 显式覆盖。
resolve_db_container() {
  if [ -n "${DB_CONTAINER:-}" ]; then
    printf '%s' "$DB_CONTAINER"
    return
  fi
  if [ -f "$ENV_FILE" ]; then
    local id
    id="$(docker compose --env-file "$ENV_FILE" -f "$COMPOSE_FILE" ps -q db 2>/dev/null | head -1 || true)"
    if [ -n "$id" ]; then
      printf '%s' "$id"
      return
    fi
  fi
  printf '%s' "deploy-db-1"
}

DB_CONTAINER="$(resolve_db_container)"

mkdir -p "$BACKUP_DIR"

STAMP="$(date +%Y%m%d-%H%M%S)"
FILE="$BACKUP_DIR/echo-$STAMP.sql"

# pg_dump 通过容器内 pg_dump 工具执行（避免宿主机装客户端）
docker exec "$DB_CONTAINER" pg_dump -U "$DB_USER" -d "$DB_NAME" > "$FILE"

# 压缩
gzip -f "$FILE"

echo "[$(date '+%Y-%m-%d %H:%M:%S')] backup written: $FILE.gz (container: $DB_CONTAINER)"

# 清理过期备份
find "$BACKUP_DIR" -name 'echo-*.sql.gz' -mtime +"$KEEP_DAYS" -delete
