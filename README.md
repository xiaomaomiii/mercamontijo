# CJ 会员中心（GitHub + Render）

凌扬收银系统的会员积分 / 储值云端页面。Render 免费 Web Service 跑服务，GitHub 私有仓库当磁盘，
门店的 `pda_server.exe` 主动外连做双向同步（门店不需要公网 IP）。

仓库分工：`xiaomaomiii/mercamontijo`（公开，仅代码，供 Render 拉取）+
`xiaomaomiii/mercamontijo-data`（私有，存放会员与流水数据，由 `GITHUB_REPO` 指定）。
线上地址：`https://lypos-vip-qxfd.onrender.com`。

## 功能

- 顾客页面：卡号 + 密码登录；查看积分、储值余额、累计消费、积分/储值流水；电子会员码（Code128 条码）；自助把积分兑换成储值（100 积分 = 1 €）。
- 门店同步：`pda_server.exe` 每 10 秒推送凌扬 `t_vip_info` 会员快照 / 密码哈希 / 最近流水，并拉取待处理的兑换请求，在凌扬数据库里完成扣积分、加储值后回执。
- 数据持久化：私有库 `xiaomaomiii/mercamontijo-data` 的 `data/members.json`、`data/auth.json`、`data/flows.json`、`data/redeems.json`（每次写入都是 GitHub commit，可在仓库历史里追溯/回滚）。
- 所有接口只读写本服务内存缓存 + GitHub，重启后自动从 GitHub 恢复。

## Render 部署

1. Render 控制台 → **New → Blueprint** → 选本仓库 `xiaomaomiii/mercamontijo`，Render 会读取根目录的 `render.yaml`。
2. 部署时按提示填写两个 `sync: false` 环境变量：
   - `GITHUB_TOKEN`：有私有数据仓库 `mercamontijo-data` Contents 读写权限的 GitHub 令牌（建议 Fine-grained PAT，只授权该仓库 Contents: Read and write）。
   - `SYNC_KEY`：门店和云端共享的同步密钥（随机长字符串，只放在 Render 环境变量和门店 `server_cfg.json` 里）。
3. `SESSION_SECRET` 由 Render 自动生成；`VIP_STORE_NAME` 可改成店名（默认 `CJ`）。
4. 部署完成后记下服务地址（如 `https://lypos-vip.onrender.com`），在门店的 `server_cfg.json` 里加：

```json
{
  "vip_cloud_url": "https://lypos-vip-qxfd.onrender.com",
  "vip_sync_key": "<与 Render 的 SYNC_KEY 相同>",
  "vip_sync_interval": 10
}
```

然后重启 `PDAServer` 计划任务。门店每 10 秒轮询一次云端，同时起到保活作用，Render 免费实例不会休眠。
排查时可运行 `pda_server.exe --vip-sync-once` 手工跑一轮（不监听端口），状态写入安装目录 `_vip_sync_state.json`。

同步顺序：门店推送会员快照 → 云端记录待处理兑换 → 门店下一轮拉取并在凌扬库事务里扣积分/加储值（`t_pda_vip_redeem` 按请求号幂等）→ 推送最新余额 → 回执云端。所有失败都会在下一轮自动重试，不会重复扣款。

## 接口

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/` | 顾客页面 |
| GET | `/health`、`/api/ping` | 健康检查 / 保活（不访问 GitHub） |
| GET | `/api/config` | 店名、兑换比例 |
| POST | `/api/login` | `{card, password}` → token + 会员首页数据 |
| GET | `/api/me` | 会员资料、积分、储值、流水、兑换记录 |
| POST | `/api/redeem` | `{blocks}`，每份 = 100 积分 → 1 €，写待处理兑换请求 |
| GET | `/api/sync/pull` | 门店拉取待处理兑换（需 `X-Sync-Key`） |
| POST | `/api/sync/push` | 门店推送会员/密码哈希/流水（需 `X-Sync-Key`） |
| POST | `/api/sync/ack` | 门店回执兑换结果（需 `X-Sync-Key`） |

## 安全

- 密码只存 PBKDF2-SHA256（20 万轮，独立盐），不存明文；登录令牌 HMAC-SHA256 签名，7 天过期。
- 所有响应 `Cache-Control: no-store`；页面带 CSP；登录失败有 IP+卡号限流。
- 本仓库必须保持 **Private**。生产环境建议使用只授权本仓库 Contents 的 Fine-grained PAT，并定期轮换。
