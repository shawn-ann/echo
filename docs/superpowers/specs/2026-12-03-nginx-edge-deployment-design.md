# 部署改为宿主 nginx 统一入口（方案 A）

日期：2026-12-03

## 目标

- 去掉 compose 内的 Caddy，80/443 由**宿主机已有的 nginx** 接管。
- 每个域名一份**独立站点配置**，不改 `nginx.conf` 主文件。
- 同一台服务器可并行部署多个应用：每个应用只占用一个 `127.0.0.1:端口`。
- 保持现有安全模型：`db` / `api` 不对外暴露，只有宿主 nginx 接受公网请求。

## 非目标

- 不引入 Docker 入口 nginx，不建共享外部网络（方案 B 已排除）。
- 不改动应用代码、数据库、LLM 配置。
- 不处理其他应用的部署方式，只为它们留出端口约定。

## 约束

- 服务器已安装并使用宿主 nginx，其他站点配置已存在。
- 服务器本地构建部署，入口仍是 `deploy/update.sh`。
- 项目名在服务器上已是 `echo`，`update.sh` 不新增 `-p` 参数。
- SSE 纠错接口必须保持流式，不能被代理缓冲。

## 目标链路

```
公网 80/443
  └─ 宿主 nginx（每域名一份 conf.d/<domain>.conf）
       └─ 127.0.0.1:8080  echo-web:80
            ├─ /        静态资源 + index.html
            └─ /api/    api:8000 ── db:5432
```

## 改动

### 1. `deploy/docker-compose.prod.yml`

- 删除 `proxy` 服务及 `caddy_data` / `caddy_config` 卷。
- `web` 增加 `ports: ["127.0.0.1:${WEB_PORT:-8080}:80"]`。
- `api` / `db` 保持无 `ports`。

### 2. `deploy/nginx/echo.conf`（新增，站点配置模板）

- `server_name echo.hootooa.com`。
- 80 → 301 到 https。
- 443：`proxy_pass http://127.0.0.1:8080`，带 `Host` / `X-Real-IP` / `X-Forwarded-For` / `X-Forwarded-Proto`。
- `proxy_buffering off`、`proxy_read_timeout 300s`（SSE）。
- 证书路径留占位，由 certbot 签发或已有证书填入。

### 3. `web/nginx.conf`（第二跳也要放行 SSE）

- `/api/` 增加 `proxy_http_version 1.1`、`proxy_buffering off`、`proxy_read_timeout 300s`。

### 4. `deploy/update.sh`

- 逻辑不变；`up -d --remove-orphans` 会自动移除旧的 `proxy` 容器。
- 首次执行后打印提示：Caddy 已移除，80/443 释放，需启用宿主 nginx 站点。

### 5. 清理与文档

- 删除 `deploy/Caddyfile`。
- `deploy/README.md` 重写部署架构、多应用端口表、nginx 启用步骤、certbot 步骤、切换顺序、回滚方式。

## 端口约定

| 应用 | 域名 | 宿主端口 |
|------|------|----------|
| echo | echo.hootooa.com | 127.0.0.1:8080 |
| 后续应用 | — | 127.0.0.1:8081 起顺延 |

`WEB_PORT` 可在 `.env` 覆盖。

## 上线顺序（关键）

1. 服务器 `deploy/update.sh`：构建并重建，`proxy` 容器随 `--remove-orphans` 消失，`web` 绑定 8080。
2. `cp deploy/nginx/echo.conf /etc/nginx/conf.d/echo.conf`，填证书路径。
3. `nginx -t && systemctl reload nginx`。
4. 验证 `curl https://echo.hootooa.com/api/v1/health`。

顺序不能颠倒：nginx 配置先上会在 8080 未监听时报 502；Caddy 未停会让 nginx 无法绑定 443。

## 风险与回滚

- **空窗期**：update.sh 之后到 reload 之前，站点不可访问（几十秒）。
- **SSE**：若忘关 buffering，流式输出会一次性到达；已在两跳都配置。
- **回滚**：恢复 Caddyfile 与 proxy 服务，`git revert` 后重跑 update.sh。
- **待核实**：`backup.sh` 默认 `DB_CONTAINER=echo-db-1`，而当前 compose 项目名解析为 `deploy`（容器名 `deploy-db-1`）。需在服务器用 `docker ps --format '{{.Names}}'` 确认；若不一致，备份脚本一直未生效。此次不改，单独处理。

## 验收

- `docker compose ps` 无 proxy 服务，web 映射 `127.0.0.1:8080`。
- `curl -I https://echo.hootooa.com` 返回 200 且走宿主 nginx。
- 纠错页发送一句英文，可见逐段流式输出，`correction-timing` 正常结束。
- `/etc/nginx/nginx.conf` 未被修改。
