# MERCAMONTIJO 会员中心（GitHub + Render）

MERCAMONTIJO 的会员积分 / 储值云端页面。Render 免费 Web Service 跑服务，GitHub 私有仓库当磁盘，
门店的 `pda_server.exe` 主动外连做双向同步（门店不需要公网 IP）。

- 品牌：**MERCAMONTIJO**（Bazar Center · Venta Directa），页面不显示 CJ/JD。
- 仓库分工：`xiaomaomiii/mercamontijo`（公开，仅代码，供 Render 拉取）+
  `xiaomaomiii/mercamontijo-data`（私有，存放会员与流水数据，由 `GITHUB_REPO` 指定）。
- 线上地址：`https://mercamontijo.onrender.com`（Render 旧服务改名不会改 onrender.com 子域名，因此另建同名新服务 `srv-dckkbtd6e07s738bvjj0`，旧服务已删除）。
- 页面语言（10 种，自动识别浏览器语言并记忆）：Español、English、中文、हिन्दी、اردو、العربية、Français、Português、Română、Русский（阿拉伯语/乌尔都语自动 RTL）。

## 功能

- 顾客页面：卡号 / 手机号 / 邮箱 + 密码登录；店员给的初始密码首次登录必须设置新密码（改密经同步写回门店 t_pda_vip_auth）；查看积分、储值余额、累计消费、积分/储值流水；电子会员码（Code128 条码）；自助积分兑换储值（100 积分 = 1 €）。页面禁止缩放，西班牙语「Total de Compras」，会员页带汉堡菜单。首页的积分流水、储值流水、兑换记录都只显示最近 5 条，点「查看全部」进入「全部记录」页（积分 / 储值 / 兑换记录）看完整记录；云端保留最近 150 条流水与 200 条兑换记录。
- 门店同步：`pda_server.exe` 每 10 秒推送凌扬 `t_vip_info` 会员快照（含手机、身份证 `z#`、邮箱 `Email`）/ 密码哈希（含 `must_change`）/ 流水（每位会员每种最近 120 条），并拉取待处理的兑换请求与顾客改密（`pending_auth`），在凌扬数据库里完成扣积分、加储值、更新密码后回执。
- 数据持久化：私有库 `xiaomaomiii/mercamontijo-data` 的 `data/members.json`、`data/auth.json`、`data/flows.json`、`data/redeems.json`（每次写入都是 GitHub commit，可在仓库历史里追溯/回滚）。
- 所有接口只读写本服务内存缓存 + GitHub，重启后自动从 GitHub 恢复。

## 环境变量（Render）

| 变量 | 说明 |
|---|---|
| `GITHUB_TOKEN` | 有私有数据仓库 `mercamontijo-data` Contents 读写权限的 GitHub 令牌（建议 Fine-grained PAT） |
| `SYNC_KEY` | 门店和云端共享的同步密钥（只放在 Render 环境变量和门店 `server_cfg.json` 里） |
| `SESSION_SECRET` | 登录令牌签名密钥（Render 自动生成或手动设置） |
| `GITHUB_REPO` | 数据仓库，默认 `xiaomaomiii/mercamontijo-data` |
| `VIP_STORE_NAME` | 显示品牌，固定 `MERCAMONTIJO`（即使被改成 CJ/JD 也会强制回 MERCAMONTIJO） |
| `VIP_CANONICAL_HOST` | 可选；旧域名访问时 302 跳到该主机 |
| `VIP_REDEEM_RATE` / `VIP_REDEEM_EUR` | 兑换比例，默认 100 分 → 1.00 € |

## 门店 `server_cfg.json` 需要配置

```json
{
  "vip_cloud_url": "https://<服务地址>",
  "vip_sync_key": "<与 Render 的 SYNC_KEY 相同>",
  "vip_sync_interval": 10
}
```

## 本地运行

```bash
python -m compileall -q app.py
python app.py        # 默认 0.0.0.0:8080，可用 PORT 覆盖
```

- 页面：`/` 会员端（`web/index.html`，CSS/JS 全部内联）。
- 健康检查：`/health`；配置：`/api/config`。
- 密钥文件 `_vip_cloud_secrets.json` 只在本机保存，不进代码仓库。
