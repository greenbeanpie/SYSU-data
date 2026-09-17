# Class-Timetable

Cloudflare Worker + D1 驱动的课程日历 PWA。前端静态资源位于 `public/`，Worker API 位于 `src/worker.ts`。

## 本地验证

```powershell
npm install
npx wrangler d1 migrations apply class-timetable-db --local
npx wrangler dev --local --port 8787
npm test
```

本地开发默认使用 `dev@example.com`；API 测试可通过仅在开发环境启用的 `X-Dev-User` 模拟不同邮箱。生产环境不会接受该请求头。

## Cloudflare 配置与部署

1. 在 Cloudflare Access 中为 `timetable.greenbp.dpdns.org/*` 创建 Self-hosted 应用，启用 One-time PIN，并在策略中维护允许的邮箱。
2. 将 Access Team domain 和应用 Audience tag 写入 `wrangler.jsonc` 的 `ACCESS_TEAM_DOMAIN`、`ACCESS_AUDIENCE` 变量。
3. 应用远程 D1 迁移并部署：

```powershell
npx wrangler d1 migrations apply class-timetable-db --remote
npx wrangler deploy
```

生产 Worker 仅接受自定义域名 `timetable.greenbp.dpdns.org`；API 写请求还会检查同源 Origin。不要把 Access 私钥或邮箱白名单写入仓库。

## 教务会话提取（可选）

若要用本机 Chrome 中已登录的教务会话查询/操作 `jwxt.sysu.edu.cn`（配合
`scripts/sysu_course_selection_api.py`），可用 `scripts/sysu_credential_bridge.py`
从 Chrome 本地调试端口提取 Cookie 与请求头。凭据只在本机处理（回环 CDP +
默认驻留内存，可选 Windows DPAPI 加密落盘），不经互联网传输，输出全程脱敏。
详见 [docs/credential-bridge.md](docs/credential-bridge.md)。

```powershell
python scripts/sysu_credential_bridge.py extract --persist   # 提取并加密保存
python scripts/sysu_credential_bridge.py verify              # 用会话只读校验教务 API
```

## 数据与离线行为

- D1 保存用户、日历、日程、删除墓碑和 mutation receipt。
- 浏览器 IndexedDB 保存快照和待同步队列；Service Worker 只缓存应用壳，不缓存 `/api/*`。
- 同一实体采用服务端接收顺序的记录级 last-write-wins；删除墓碑避免旧设备恢复已删除记录。
- 上课提醒使用 Web Push：全局默认提前时间可单独设置，单节课可选择跟随默认、关闭或覆盖为独立分钟数；Worker Cron 每分钟检查活动日历并发送提醒。
- 生产环境的 VAPID 私钥必须通过 `npx wrangler secret put VAPID_PRIVATE_KEY` 设置，不能写入 `wrangler.jsonc`。
- 通知管理员可用 Access 管理员身份调用 `GET /api/admin/notifications/devices` 查看设备订阅摘要；`POST /api/admin/notifications/disable` 可临时止推，`POST /api/admin/notifications/purge` 可按 `{ "scope": "user", "email": "..." }` 或 `{ "scope": "device", "subscriptionId": "..." }` 删除通知侧僵尸记录。清理不会删除日历和课程。
