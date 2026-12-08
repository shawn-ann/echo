# 部署指南（阿里云 ECS · Alibaba Cloud Linux 4 · Docker Compose + 宿主 nginx）

**线上地址**：`https://echo.hootooa.com`

**当前生产方式**：服务器本地构建，手动执行 `deploy/update.sh`；80/443 由宿主 nginx 提供，不再使用 Caddy。

**线上现状（2026-12）**：Caddy 已移除；`web` 绑定 `127.0.0.1:8080`；`/etc/nginx/conf.d/echo.conf` 由 `deploy/setup-nginx.sh` 通过 `certbot --nginx` 生成（Let's Encrypt 证书，自动续期由 certbot 负责）。

## 架构

```
公网 80/443
  └─ 宿主 nginx（每域名一份 /etc/nginx/conf.d/<domain>.conf）
       └─ 127.0.0.1:8080  web:80（容器内 nginx）
            ├─ /        静态资源 + index.html
            └─ /api/    api:8000 ── db:5432
```

要点：

- **80/443 由宿主 nginx 持有**，应用容器不再跑 Caddy。
- `web` 只绑定 `127.0.0.1:${WEB_PORT:-8080}`，公网无法直连容器端口。
- `api` / `db` 不发布端口，只在 compose 内部网络通信。
- 每个应用只占一个回环端口，一台服务器可以并行部署多个应用。
- 容器名以 `docker compose ps` 为准（当前 compose 项目名为 `deploy`，即 `deploy-web-1` 等）。

## 多应用端口约定

| 应用 | 域名 | 宿主端口 |
|------|------|----------|
| echo | echo.hootooa.com | 127.0.0.1:8080 |
| 后续应用 | — | 127.0.0.1:8081 起顺延 |

echo 的端口可在 `/root/echo/.env` 用 `WEB_PORT` 覆盖；改端口后需重跑 `deploy/update.sh`，并同步站点配置里的 `proxy_pass`。

## 一、前置条件（一次性）

> 这一节只做准备，**不要提前配置站点或 reload nginx**。此时 80/443 仍由旧 Caddy 容器占用，提前 reload 会失败或产生 502。

### 1. 服务器初始化（Alibaba Cloud Linux 4）

```bash
# Docker Engine + compose 插件
dnf install -y dnf-plugins-core
dnf config-manager --add-repo https://mirrors.aliyun.com/docker-ce/linux/centos/docker-ce.repo
sed -i 's/\$releasever/8/g' /etc/yum.repos.d/docker-ce.repo
dnf install -y docker-ce docker-ce-cli containerd.io docker-compose-plugin
systemctl enable --now docker
docker version && docker compose version

# swap（2G 内存兜底；已有 swap 则跳过）
swapon --show
fallocate -l 2G /swapfile && chmod 600 /swapfile
mkswap /swapfile && swapon /swapfile
echo '/swapfile none swap sw 0 0' >> /etc/fstab
```

### 2. 安装 nginx 与 certbot

```bash
dnf install -y nginx
systemctl enable --now nginx
nginx -v

# certbot：先试系统源
dnf install -y certbot
# 若提示 no match：
dnf install -y python3-pip
python3 -m pip install --upgrade certbot --break-system-packages
certbot --version
```

检查端口与 SELinux：

```bash
ss -lntp | grep -E ':(80|443)\b'   # 从 Caddy 迁移时这里应为空；全新部署时占用者是 nginx
systemctl status firewalld         # 若在跑，放行 80/443
getenforce                         # 若为 Enforcing，容器反代需要：
# setsebool -P httpd_can_network_connect 1
```

### 3. DNS 与安全组

| 主机记录 | 类型 | 值 |
|----------|------|----|
| `echo` | A | 服务器公网 IP |

安全组入方向放行 `22`、`80`、`443`。**不要**放行 `5432` / `8000` / `8080`。

### 4. 仓库与 `.env`

```bash
cd /root
git clone -b master git@github.com:shawn-ann/echo.git
cd echo
cp deploy/.env.example .env    # 填 DB_PASSWORD / LLM_*
```

若服务器使用只读 Deploy Key，放在 `~/.ssh/echo_deploy_key`（`chmod 600`），`update.sh` 会自动使用。

| 变量 | 说明 |
|------|------|
| `DB_PASSWORD` | 随机生成：`openssl rand -hex 16` |
| `LLM_BASE_URL` / `LLM_API_KEY` / `LLM_MODEL` | 百炼 compatible-mode 配置 |
| `COACH_MVP_ENABLED` | 默认 `true` |
| `WEB_PORT` | 宿主回环端口，默认 `8080` |
| `PIP_INDEX_URL` / `NPM_REGISTRY` | 构建镜像源 |

## 二、首次上线（严格按顺序执行）

> 顺序不能颠倒：先让容器监听 8080，再配置站点与证书。若从旧的 Caddy 架构迁移，Caddy 未停时 nginx 无法绑定 80/443。

### 1. 构建并启动容器

```bash
/root/echo/deploy/update.sh
```

`up -d --remove-orphans` 会移除已删除的服务（如旧的 `proxy`），80/443 随之释放。

### 2. 确认回环端口已监听

```bash
curl -sf http://127.0.0.1:8080/ >/dev/null && echo "web ok"
ss -lntp | grep -E ':(80|443)\b'   # 迁移场景下这里应为空
```

### 3. 配置站点并签发证书（推荐：一条命令）

```bash
cd /root/echo
deploy/setup-nginx.sh echo.hootooa.com you@example.com
```

脚本会：安装 certbot 与 nginx 插件 → 写入 HTTP-only 站点（`echo.http.conf`）→ `certbot --nginx --redirect` 自动补 443 与证书 → `nginx -t` + reload + `https://域名/api/v1/health` 检查。可重复执行，已有证书配置时不会覆盖。

> 前提：DNS 的 A 记录已指向本机，安全组放行 80/443。**证书签发只用 80，443 被安全组挡住时脚本仍可能通过（服务器本机访问公网 IP 可命中本地回环），但外部浏览器打不开**；上线后务必从外网验证一次。

### 4. 验证

```bash
curl -I https://echo.hootooa.com            # 200
curl https://echo.hootooa.com/api/v1/health # {"status":"ok","db":"connected"}
```

再从**你自己的电脑**访问一次（排除安全组/本地代理问题），登录（`shawn`，密码见 `backend/app/core/config.py` 的 `SEED_PASSWORD`），发一条英文，确认结果**逐段流式**出现。

### 备选 A：bootstrap + `certbot certonly`（不修改站点文件）

```bash
mkdir -p /var/www/certbot
cp deploy/nginx/echo.bootstrap.conf /etc/nginx/conf.d/echo.conf
nginx -t && systemctl reload nginx

certbot certonly --webroot -w /var/www/certbot \
  -d echo.hootooa.com --email 你的邮箱 --agree-tos --no-eff-email

cp deploy/nginx/echo.conf /etc/nginx/conf.d/echo.conf
nginx -t && systemctl reload nginx
```

证书落在 `/etc/letsencrypt/live/echo.hootooa.com/`，与 `echo.conf` 的默认路径一致；路径不同时先改 `ssl_certificate*` 再 reload。

### 备选 B：手工执行 `certbot --nginx`

```bash
dnf install -y python3-certbot-nginx \
  || python3 -m pip install -U certbot-nginx --break-system-packages

# 先放 HTTP-only 站点，nginx -t 必须通过，certbot 才有可挂载的 vhost
cp deploy/nginx/echo.http.conf /etc/nginx/conf.d/echo.conf
nginx -t && systemctl reload nginx

certbot --nginx -d echo.hootooa.com --redirect
nginx -t && systemctl reload nginx
```

注意：用 `certbot --nginx` 后，`/etc/nginx/conf.d/echo.conf` 由 certbot 改写，**不要再用 `echo.conf` 模板覆盖**，否则证书路径会回到占位值、`nginx -t` 失败。`update.sh` 不会碰 `/etc/nginx`，正常更新不受影响。

## 三、证书续期

```bash
certbot renew --dry-run
```

Ubuntu/Debian 由包自带 systemd timer；alinux 若无 timer，加 cron：

```bash
crontab -e
# 0 3 * * * certbot renew --quiet --deploy-hook "systemctl reload nginx"
```

续期走 HTTP-01，所以正式配置里 80 段的 `/.well-known/acme-challenge/` location 必须保留，不要删。

## 四、日常更新

```bash
git push origin master            # 本机
/root/echo/deploy/update.sh       # 服务器
```

脚本会：

1. `git fetch origin master && git reset --hard FETCH_HEAD`
2. 用 `deploy/docker-compose.prod.yml` + `deploy/docker-compose.build.yml` 本地构建 `api` / `web`
3. `docker compose up -d --remove-orphans`（自动移除已删除的服务）
4. 清理悬空镜像

`.env` 是 gitignored 文件，不会被脚本覆盖。API 容器启动时自动执行 `alembic upgrade head`。

## 五、数据库备份

```bash
crontab -e
# 0 3 * * * /root/echo/deploy/backup.sh >> /var/log/echo-backup.log 2>&1
```

备份到 `/var/backups/echo/`，保留 14 天。恢复：

```bash
gunzip -c /var/backups/echo/echo-YYYYMMDD-HHMMSS.sql.gz | docker exec -i <db容器名> psql -U echo -d echo
```

`backup.sh` 会通过 compose 自动定位 db 容器（当前为 `deploy-db-1`），也可用 `DB_CONTAINER=<名称或ID>` 覆盖。手动验证一次：

```bash
/root/echo/deploy/backup.sh && ls -lh /var/backups/echo | tail -3
```

## 六、回滚

**普通回滚（不涉及本次架构切换）**

```bash
git revert <出问题的提交>
/root/echo/deploy/update.sh
```

**退回 Caddy 架构**（顺序不能反，否则端口冲突）

```bash
systemctl stop nginx
rm -f /etc/nginx/conf.d/echo.conf
git revert <本次部署架构提交>
/root/echo/deploy/update.sh
```

## 七、注意事项

- **构建在服务器进行**：2C2G 依赖 swap，首次 Vite 构建较慢；构建失败不会影响正在运行的容器。
- **SSE 必须关缓冲**：`web/nginx.conf` 与 `deploy/nginx/echo.conf` 两跳都配了 `proxy_buffering off` + `proxy_read_timeout 300s`；流式失效先查这两处。
- **端口不要直接对公网**：`web` 只绑 `127.0.0.1`，安全组也不要放开 8080。
- **前端 API 指向**：构建时注入 `VITE_API_BASE_URL=/api/v1`（同源），由容器内 nginx `/api/` 反代到 `api:8000`。
- **LLM 密钥只存在服务器 `.env`**，镜像内无密钥。
- **不要直接改 `/etc/nginx/nginx.conf`**：新增应用只在 `conf.d/` 加独立站点文件，`nginx -t` 通过后再 reload。
- **线上 `/etc/nginx/conf.d/echo.conf` 已由 certbot 接管**：它包含 certbot 写入的 443 段与证书路径，不要再用 `deploy/nginx/echo.conf` 模板覆盖（会退回占位路径导致 `nginx -t` 失败）。改端口或加配置时直接编辑该文件，`nginx -t` 通过后 reload；重跑 `deploy/setup-nginx.sh` 会自动跳过覆盖。`update.sh` 不碰 `/etc/nginx`。
- 生产 compose 自包含：`deploy/docker-compose.prod.yml` 独立定义 db/api/web，不与本地开发用的根 `docker-compose.yml` 合并。
