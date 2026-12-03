# 宿主 nginx 统一入口部署 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 去掉 compose 内 Caddy，改由宿主 nginx 通过 `127.0.0.1:8080` 转发到 echo web 容器，使一台服务器可承载多个应用。

**Architecture:** 宿主 nginx 按域名一份独立站点配置（`/etc/nginx/conf.d/<domain>.conf`），转发到只绑定回环地址的 web 容器端口；web 容器内 nginx 继续把 `/api/` 转给 api 容器。db/api 仍不对公网暴露。

**Tech Stack:** Docker Compose、nginx、certbot、bash

**Spec:** `docs/superpowers/specs/2026-12-03-nginx-edge-deployment-design.md`

## Global Constraints

- compose 项目名保持现状，`update.sh` **不新增** `-p` 参数。
- 不改宿主 `nginx.conf`，只新增 `conf.d` 独立站点文件。
- `web` 只绑定 `127.0.0.1:${WEB_PORT:-8080}:80`；`api` / `db` 不得有 `ports`。
- 两跳代理都必须关闭 SSE 缓冲：`proxy_buffering off`、`proxy_read_timeout 300s`。
- 站点配置里不写死证书：路径以占位符给出，由 certbot 或现有证书决定。
- 文档与注释用中文。

## Review Focus

- 宿主 nginx 若先于 web 监听 8080 加载，站点 502：文档必须写明先 `update.sh` 再 reload nginx。
- 已有其他站点在跑：新配置文件名不得与其他站点冲突，`nginx -t` 通过前不得 reload。
- SSE 若任一跳漏配 buffering，流式输出会变成一次性返回：两跳都要有该指令。
- 80 端口仍被旧 Caddy 占用时 nginx reload 失败：`--remove-orphans` 必须先执行。
- 证书文件名不存在时 `nginx -t` 直接失败，部署会中断：模板用占位路径并在 README 说明替换。

---

### Task 1: compose 去掉 Caddy，web 绑定回环端口

**Files:**
- Modify: `deploy/docker-compose.prod.yml`
- Modify: `deploy/.env.example`

**Interfaces:**
- Produces: `web` 服务映射 `127.0.0.1:${WEB_PORT:-8080}:80`；compose 中不存在 `proxy` 服务与 `caddy_data`/`caddy_config` 卷。

- [ ] **Step 1: 删除 proxy 服务与 caddy 卷**

`deploy/docker-compose.prod.yml` 中删除整个 `proxy:` 服务块，以及 `volumes:` 下的 `caddy_data:`、`caddy_config:` 两行。

- [ ] **Step 2: 给 web 加回环端口**

在 `web:` 服务的 `depends_on` 之后加入：

```yaml
    ports:
      - "127.0.0.1:${WEB_PORT:-8080}:80"
```

- [ ] **Step 3: 在 `.env.example` 补 WEB_PORT**

在 `NPM_REGISTRY` 之后加：

```bash
# 宿主 nginx 转发端口（每个应用一个，默认 8080）
WEB_PORT=8080
```

- [ ] **Step 4: 校验 compose 解析结果**

Run:

```bash
DB_PASSWORD=x docker compose -f deploy/docker-compose.prod.yml config | grep -E "^name:|^  [a-z]+:|published|host_ip"
```

Expected: 服务只有 `api` `db` `web`（无 `proxy`）；`host_ip: 127.0.0.1`、`published: "8080"`。

- [ ] **Step 5: 提交**

```bash
git add deploy/docker-compose.prod.yml deploy/.env.example
git commit -m "build(deploy): 移除 Caddy，web 改绑回环端口"
```

---

### Task 2: web 容器 nginx 放行 SSE

**Files:**
- Modify: `web/nginx.conf`

**Interfaces:**
- Consumes: Task 1 的端口映射（与本任务无代码依赖）。
- Produces: `/api/` 反向代理在开启缓冲的默认值之外显式关闭缓冲。

- [ ] **Step 1: 修改 `/api/` 反代块**

把 `web/nginx.conf` 的 `location /api/` 改为：

```nginx
    location /api/ {
        proxy_pass http://api:8000;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;

        # 纠错接口是 SSE，必须关闭缓冲并放宽超时
        proxy_buffering off;
        proxy_read_timeout 300s;
        proxy_send_timeout 300s;
    }
```

- [ ] **Step 2: 用真实 nginx 校验配置语法**

Run:

```bash
docker run --rm --add-host api:127.0.0.1 -v "$PWD/web/nginx.conf:/etc/nginx/conf.d/default.conf:ro" nginx:alpine nginx -t
```

Expected: `syntax is ok` 且 `test is successful`。

- [ ] **Step 3: 提交**

```bash
git add web/nginx.conf
git commit -m "fix(web): 关闭 API 反代缓冲以支持 SSE"
```

---

### Task 3: 新增宿主 nginx 站点配置模板

**Files:**
- Create: `deploy/nginx/echo.conf`

**Interfaces:**
- Produces: 可直接 `cp` 到 `/etc/nginx/conf.d/echo.conf` 的站点文件；上游固定为 `http://127.0.0.1:8080`。

- [ ] **Step 1: 写站点配置**

内容：

```nginx
# echo.hootooa.com 站点配置
# 放置到 /etc/nginx/conf.d/echo.conf 后执行：nginx -t && systemctl reload nginx
# 证书路径按 certbot 实际签发结果替换。

server {
    listen 80;
    server_name echo.hootooa.com;
    return 301 https://$host$request_uri;
}

server {
    listen 443 ssl;
    server_name echo.hootooa.com;

    ssl_certificate     /etc/letsencrypt/live/echo.hootooa.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/echo.hootooa.com/privkey.pem;

    client_max_body_size 2m;

    location / {
        proxy_pass http://127.0.0.1:8080;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;

        # SSE：纠错结果逐段返回，不能被缓冲
        proxy_buffering off;
        proxy_read_timeout 300s;
        proxy_send_timeout 300s;
    }
}
```

- [ ] **Step 2: 用自签证书校验语法**

Run:

```bash
tmp=$(mktemp -d)
openssl req -x509 -newkey rsa:2048 -nodes -keyout "$tmp/privkey.pem" -out "$tmp/fullchain.pem" -days 1 -subj "/CN=echo.hootooa.com" >/dev/null 2>&1
docker run --rm -v "$PWD/deploy/nginx/echo.conf:/etc/nginx/conf.d/echo.conf:ro" -v "$tmp:/etc/letsencrypt/live/echo.hootooa.com:ro" nginx:alpine nginx -t
rm -rf "$tmp"
```

Expected: `syntax is ok` 且 `test is successful`。

- [ ] **Step 3: 提交**

```bash
git add deploy/nginx/echo.conf
git commit -m "build(deploy): 新增宿主 nginx 站点配置模板"
```

---

### Task 4: update.sh 首次切换提示

**Files:**
- Modify: `deploy/update.sh`

**Interfaces:**
- Consumes: Task 1 的 compose 变更。
- Produces: 脚本结束前打印后续 nginx 启用步骤，重复执行无副作用。

- [ ] **Step 1: 在 `==> 更新完成` 前加提示**

插入：

```bash
echo "==> 检查 nginx 站点"
echo "    容器已就绪；宿主 nginx 需转发到 127.0.0.1:${WEB_PORT:-8080}"
echo "    首次切换：cp deploy/nginx/echo.conf /etc/nginx/conf.d/echo.conf"
echo "              nginx -t && systemctl reload nginx"
```

- [ ] **Step 2: 校验脚本语法**

Run: `bash -n deploy/update.sh`

Expected: 无输出（退出码 0）。

- [ ] **Step 3: 提交**

```bash
git add deploy/update.sh
git commit -m "build(deploy): 更新脚本提示 nginx 站点启用步骤"
```

---

### Task 5: 删除 Caddyfile 并重写部署文档

**Files:**
- Delete: `deploy/Caddyfile`
- Modify: `deploy/README.md`

**Interfaces:**
- Produces: 文档描述的新架构与 Task 1-4 的实际行为一致。

- [ ] **Step 1: 删除 Caddyfile**

```bash
git rm deploy/Caddyfile
```

- [ ] **Step 2: 重写架构与部署章节**

`deploy/README.md` 必须包含：

1. 标题改为「阿里云 ECS · 单机 Docker Compose + 宿主 nginx」，去掉 Caddy 描述。
2. 架构图：`ECS 80/443 → 宿主 nginx → 127.0.0.1:8080 → web:80 → api:8000 → db:5432`。
3. 多应用端口表（echo → 8080；后续从 8081 顺延），说明在 `.env` 用 `WEB_PORT` 覆盖。
4. 切换顺序：先 `deploy/update.sh`，再放 `conf.d/echo.conf`，再 `nginx -t && systemctl reload nginx`；强调先 reload 会 502。
5. 证书：`certbot --nginx -d echo.hootooa.com`，或已有证书则改 `ssl_certificate` 路径；不改 `/etc/nginx/nginx.conf`。
6. 删除所有 Caddy 相关段落与「proxy 服务」描述，镜像拉取说明里去掉 `caddy:2-alpine`。
7. 回滚：`git revert` 恢复 proxy 服务后重跑 `deploy/update.sh`。

- [ ] **Step 3: 检查残留引用**

Run: `grep -rn "Caddy\|caddy" deploy/ .github/ README.md || echo clean`

Expected: 无输出或输出 `clean`（`.git` 与历史文档不算）。

- [ ] **Step 4: 提交**

```bash
git add -A deploy README.md
git commit -m "docs(deploy): 部署改为宿主 nginx 统一入口"
```

---

### Task 6: 本地端到端回归

**Files:**
- 无修改

**Interfaces:**
- Consumes: Task 1-5 全部改动。

- [ ] **Step 1: 校验 compose 与脚本**

Run:

```bash
DB_PASSWORD=x docker compose -f deploy/docker-compose.prod.yml -f deploy/docker-compose.build.yml config >/dev/null && bash -n deploy/update.sh && echo ok
```

Expected: `ok`。

- [ ] **Step 2: 跑前端 E2E（验证纠错页功能未回归）**

Run:

```bash
lsof -nP -iTCP:8000 -sTCP:LISTEN -t | xargs -r kill
cd web && source ~/.nvm/nvm.sh && nvm use 24 >/dev/null && npx playwright test --workers=1
```

Expected: 全部通过。

- [ ] **Step 3: 提交（如有残留改动）**

```bash
git status --short
```

Expected: 只有既有的 `D opencode.json`、`?? screenshots/`，无本次相关文件。
