#!/usr/bin/env bash
# 首次配置 echo 的宿主 nginx 站点与证书（certbot --nginx 方式）。
#
# 用法（root）：
#   deploy/setup-nginx.sh                       # 默认 echo.hootooa.com
#   deploy/setup-nginx.sh echo.hootooa.com you@example.com
#   CERTBOT_EMAIL=you@example.com deploy/setup-nginx.sh
#
# 可重复执行：已存在的证书配置不会被覆盖。
set -euo pipefail

DOMAIN="${1:-echo.hootooa.com}"
EMAIL="${2:-${CERTBOT_EMAIL:-}}"
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SITE_FILE="/etc/nginx/conf.d/echo.conf"
WEB_PORT="${WEB_PORT:-8080}"

if [ "$(id -u)" -ne 0 ]; then
  echo "请用 root 执行" >&2
  exit 1
fi

if ! command -v nginx >/dev/null 2>&1; then
  echo "未找到 nginx：先执行 dnf install -y nginx && systemctl enable --now nginx" >&2
  exit 1
fi

echo "==> 检查 certbot 与 nginx 插件"
if ! command -v certbot >/dev/null 2>&1 || ! certbot plugins 2>/dev/null | grep -q nginx; then
  if command -v dnf >/dev/null 2>&1; then
    dnf install -y certbot python3-certbot-nginx || {
      dnf install -y python3-pip
      python3 -m pip install --upgrade certbot certbot-nginx --break-system-packages
    }
  elif command -v apt-get >/dev/null 2>&1; then
    apt-get update
    apt-get install -y certbot python3-certbot-nginx
  else
    echo "无法自动安装 certbot，请手动安装 certbot 与 nginx 插件" >&2
    exit 1
  fi
fi

echo "==> 检查后端端口 127.0.0.1:${WEB_PORT}"
if ! curl -sf "http://127.0.0.1:${WEB_PORT}/" >/dev/null 2>&1; then
  echo "警告：127.0.0.1:${WEB_PORT} 无响应，站点会返回 502。先执行 deploy/update.sh。" >&2
  read -r -p "仍然继续？[y/N] " answer
  if [ "${answer:-}" != "y" ]; then
    exit 1
  fi
fi

if [ -f "$SITE_FILE" ] && grep -q "ssl_certificate" "$SITE_FILE"; then
  echo "==> ${SITE_FILE} 已包含证书配置，跳过覆盖"
else
  echo "==> 写入 HTTP-only 站点配置（${DOMAIN} → 127.0.0.1:${WEB_PORT}）"
  install -m 644 "$ROOT_DIR/deploy/nginx/echo.http.conf" "$SITE_FILE"
  sed -i "s/server_name echo.hootooa.com;/server_name ${DOMAIN};/" "$SITE_FILE"
  sed -i "s#127.0.0.1:8080#127.0.0.1:${WEB_PORT}#" "$SITE_FILE"
fi

nginx -t
systemctl reload nginx

echo "==> 签发 / 安装证书"
cert_args=(-d "$DOMAIN" --redirect --non-interactive --agree-tos)
if [ -n "$EMAIL" ]; then
  cert_args+=(-m "$EMAIL")
elif [ ! -d /etc/letsencrypt/accounts ]; then
  echo "首次签发需要邮箱：$0 $DOMAIN you@example.com，或设置 CERTBOT_EMAIL" >&2
  exit 1
fi
certbot --nginx "${cert_args[@]}"

nginx -t
systemctl reload nginx

echo "==> 验证 https://${DOMAIN}"
if curl -fsS -o /dev/null "https://${DOMAIN}/api/v1/health"; then
  echo "==> 完成：https://${DOMAIN} 可用"
else
  echo "健康检查未通过：检查 DNS、安全组 80/443，以及 deploy/update.sh 是否已让 web 监听 ${WEB_PORT}" >&2
  exit 1
fi
