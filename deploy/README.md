# 部署指南（阿里云 ECS · 单机 Docker Compose + 宿主 nginx）

**线上地址**：`https://echo.hootooa.com`

**当前生产方式**：服务器本地构建，手动执行 `deploy/update.sh`。GitHub Actions 仅保留手动触发备用，不再跟随 push 自动部署。

## 架构

```
公网 80/443
  └─ 宿主 nginx（每域名一份 /etc/nginx/conf.d/<domain>.conf）
       └─ 127.0.0.1:8080  echo-web:80
            ├─ /        静态资源 + index.html
            └─ /api/    echo-api:8000 ── echo-db:5432
```

要点：

- **80/443 由宿主 nginx 持有**，应用容器不再跑 Caddy。
- `web` 只绑定 `127.0.0.1:${WEB_PORT:-8080}`，公网无法直连容器端口。
- `api` / `db` 不发布任何端口，只在 compose 内部网络通信。
- 每个应用只占一个回环端口，因此一台服务器可以并行部署多个应用。

## 多应用端口约定

| 应用 | 域名 | 宿主端口 |
|------|------|----------|
| echo | echo.hootooa.com | 127.0.0.1:8080 |
| 后续应用 | — | 127.0.0.1:8081 起顺延 |

echo 的端口可在 `/root/echo/.env` 用 `WEB_PORT` 覆盖，改完需重跑 `deploy/update.sh` 并同步站点配置里的 `proxy_pass`。

镜像仓库：阿里云 ACR 个人版 `crpi-euvhe8kkdkzzannx.cn-hangzhou.personal.cr.aliyuncs.com`，命名空间 `echo-rep`，镜像 `api`/`web`（仅供 Actions 手动备用，日常不用）。

## 一、一次性设置

### 1. 服务器初始化

```bash
# ① Docker Engine + compose 插件
## Ubuntu/Debian
curl -fsSL https://get.docker.com | sh
sudo usermod -aG docker $USER

## 阿里云 alinux（get.docker.com 不支持）
cat /etc/os-release        # alinux2→CentOS7；alinux3/4→CentOS8
yum install -y yum-utils
yum-config-manager --add-repo https://mirrors.aliyun.com/docker-ce/linux/centos/docker-ce.repo
sed -i 's/\$releasever/8/g' /etc/yum.repos.d/docker-ce.repo   # alinux2 用 7
yum install -y docker-ce docker-ce-cli containerd.io docker-compose-plugin
systemctl enable --now docker
docker version && docker compose version

# ② swap（2G 内存兜底）
swapon --show              # 已有 swap 则跳过
sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile
sudo mkswap /swapfile && sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
```

要求：`docker compose version` 可用；`git`、`nginx` 已安装。

### 2. 宿主 nginx

服务器上已有 nginx（其他站点在用）。**不要改 `/etc/nginx/nginx.conf`**，每个域名只放一个独立站点文件：

```bash
cp /root/echo/deploy/nginx/echo.conf /etc/nginx/conf.d/echo.conf
# 按实际证书路径修改 ssl_certificate / ssl_certificate_key
nginx -t && systemctl reload nginx
```

> Debian/Ubuntu 的 `nginx.conf` 同时 include `conf.d/*.conf` 和 `sites-enabled/*`，因此 `conf.d` 在两种发行版都生效。

### 3. 证书

已有证书：直接把 `echo.conf` 里的两个 `ssl_certificate*` 指过去。

没有证书：用 certbot 为新站点签发（会写入 `/etc/letsencrypt/live/echo.hootooa.com/`，与模板默认路径一致）：

```bash
certbot --nginx -d echo.hootooa.com
nginx -t && systemctl reload nginx
```

### 4. DNS 与安全组

| 主机记录 | 类型 | 值 |
|----------|------|----|
| `echo` | A | 服务器公网 IP |

安全组入方向放行 `22`、`80`、`443`。**不要**放行 `5432` / `8000` / `8080`。

### 5. 仓库与 `.env`

```bash
cd /root
git clone -b master git@github.com:shawn-ann/echo.git
cd echo
cp deploy/.env.example .env    # 填 DB_PASSWORD / LLM_*
```

若服务器使用只读 Deploy Key，放在 `~/.ssh/echo_deploy_key`（`chmod 600`），`update.sh` 会自动使用。

`.env` 关键项：

| 变量 | 说明 |
|------|------|
| `DB_PASSWORD` | 随机生成：`openssl rand -hex 16` |
| `LLM_BASE_URL` / `LLM_API_KEY` / `LLM_MODEL` | 百炼 compatible-mode 配置 |
| `COACH_MVP_ENABLED` | 默认 `true` |
| `WEB_PORT` | 宿主回环端口，默认 `8080` |
| `PIP_INDEX_URL` / `NPM_REGISTRY` | 构建镜像源 |

## 二、首次部署（顺序不能颠倒）

```bash
# ① 构建并启动容器：proxy 容器会被移除，web 绑定 127.0.0.1:8080
/root/echo/deploy/update.sh

# ② 确认端口在听
curl -sf http://127.0.0.1:8080/ >/dev/null && echo "web ok"

# ③ 启用站点（证书路径先改好）
cp deploy/nginx/echo.conf /etc/nginx/conf.d/echo.conf
nginx -t && systemctl reload nginx
```

**为什么必须这个顺序**：先 reload nginx 而后端 8080 还没监听，站点会 502；Caddy 没停则 nginx 无法绑定 80/443。

首次切换会有一段几十秒的不可访问窗口。

## 三、验证

```bash
curl https://echo.hootooa.com/api/v1/health
# {"status":"ok","db":"connected"}
```

浏览器打开 `https://echo.hootooa.com` → 登录（`shawn`，密码见 `backend/app/core/config.py` 的 `SEED_PASSWORD`）→ 发一条英文，确认结果**逐段流式**出现。

## 四、日常更新

```bash
git push origin master            # 本机
/root/echo/deploy/update.sh       # 服务器
```

脚本会：

1. `git fetch origin master && git reset --hard FETCH_HEAD`
2. 用 `deploy/docker-compose.prod.yml` + `deploy/docker-compose.build.yml` 本地构建 `api` / `web`
3. `docker compose up -d --remove-orphans`（自动清掉已删除的服务，如旧的 proxy）
4. 提示 nginx 站点步骤，清理悬空镜像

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

> `backup.sh` 默认 `DB_CONTAINER=echo-db-1`，请用 `docker ps --format '{{.Names}}'` 核对实际容器名，不一致时在 crontab 里加 `DB_CONTAINER=<实际名>`。

## 六、回滚

```bash
git revert <出问题的提交>
/root/echo/deploy/update.sh
```

若需退回 Caddy 架构：恢复 `deploy/Caddyfile` 与 compose 里的 `proxy` 服务，先 `systemctl stop nginx` 释放 80/443，再跑 `update.sh`。

## 七、注意事项

- **构建在服务器进行**：2C2G 机器依赖 swap，首次构建 Vite 可能较久；构建失败不会影响正在运行的容器。
- **SSE 必须关缓冲**：`web/nginx.conf` 与 `deploy/nginx/echo.conf` 两跳都配了 `proxy_buffering off` + `proxy_read_timeout 300s`。改成流式失效时先查这两处。
- **端口不要直接对公网**：`web` 只绑 `127.0.0.1`，安全组也不要放开 8080。
- **前端 API 指向**：构建时注入 `VITE_API_BASE_URL=/api/v1`（同源），由容器内 nginx `/api/` 反代到 `api:8000`。
- **LLM 密钥只存在服务器 `.env`**，镜像内无密钥。
- **不要直接改 `/etc/nginx/nginx.conf`**：新增应用只在 `conf.d/` 加独立站点文件，`nginx -t` 通过后再 reload。
- 生产 compose 自包含：`deploy/docker-compose.prod.yml` 独立定义 db/api/web，不与本地开发用的根 `docker-compose.yml` 合并。
