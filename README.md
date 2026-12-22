# MERCAMONTIJO 会员中心（GitHub + Render）

MERCAMONTIJO 的会员储值云端页面。Render 免费 Web Service 跑服务，GitHub 私有仓库当磁盘，
门店的 `pda_server.exe` 主动外连做双向同步（门店不需要公网 IP）。

- 品牌：**MERCAMONTIJO**（Bazar Center · Venta Directa），页面不显示 CJ/JD。
- 仓库分工：`xiaomaomiii/mercamontijo`（公开，仅代码，供 Render 拉取）+
  `xiaomaomiii/mercamontijo-data`（私有，存放会员与流水数据，由 `GITHUB_REPO` 指定）。
- 线上地址：`https://mercamontijo.onrender.com`（Render 旧服务改名不会改 onrender.com 子域名，因此另建同名新服务 `srv-dckkbtd6e07s738bvjj0`，旧服务已删除）。
- 页面语言（10 种，自动识别浏览器语言并记忆）：Español、English、中文、हिन्दी、اردو、العربية、Français、Português、Română、Русский（阿拉伯语/乌尔都语自动 RTL）。

## 功能（v1.45 直接返储值）

- 顾客页面：卡号 / 手机号 / 邮箱 + 密码登录；储值余额、累计消费、储值流水；电子会员码（Code128 条码）。页面禁止缩放，西班牙语「Total de Compras」，会员页带汉堡菜单。首页流水只显示最近 5 条，点「查看全部」进入「全部记录」页看完整记录；云端保留最近 150 条流水。
- 新会员注册：门店控制面板开号只需【手机号 + 卡类型 + 初始登录密码】；顾客首次用初始密码登录后进入注册页，填写姓名、身份证、电话（默认预填开号手机号）、邮箱并设置 6-20 位新密码，提交后同时修改密码并生成注册资料，经云端 `pending_profile` 同步由门店 `pda_server.exe` 回写凌扬 `t_vip_info`（`hr` / `z#` / `ten` / `Email`），完成后回执 `ack profile`。老会员（`must_change=0`）直接登录即可。
- 消费返储值：购买后按消费 1% 即时返到储值余额（凌扬侧规则），不再产生积分、不再需要积分兑换；`/api/redeem` 已停用（返回 410 `redeem_disabled`），页面不再显示积分与兑换。历史积分按 100:1 一次性转储值并清零。
- WhatsApp 注册链接（v1.47）：控制面板「会员卡」选中待注册会员点「📲 发送注册链接」（或开卡成功后确认），云端调用 `POST /api/sync/invite`（`X-Sync-Key`）生成一次性注册令牌（默认 7 天有效、用后失效，重发会作废旧链接），并返回 `https://mercamontijo.onrender.com/?invite=<令牌>`。未配置官方 WhatsApp API 时面板自动打开 `https://wa.me/<手机号>?text=<预填文案+链接>`（门店 WhatsApp 点发送）；配置 `WA_TOKEN` / `WA_PHONE_NUMBER_ID` / `WA_TEMPLATE_NAME` 后改由云端直接调用 Meta WhatsApp Cloud API 发模板消息（模板正文只有 1 个变量 `{{1}}` = 注册链接，语言 `WA_TEMPLATE_LANG`，默认 `es`）。顾客点开链接后页面读取 `GET /api/invite_info?token=...` 直接进入注册页（手机号预填，无需初始密码），提交 `POST /api/register`（带 `invite` 令牌）即完成注册并自动登录；链接已使用 / 过期 / 无效 / 封号分别返回 410 / 410 / 404 / 403 并显示 10 种语言提示。删除会员后云端 `push` 自动清理其邀请链接。
- 门店前台（v1.51）：未登录访客（且非 `?invite=` 注册链接）先看到门店展示页 `#homeView`：门头大图、营业时间（周一至周六 09:15–21:30，周日休息；按 `Europe/Madrid` 时区动态显示「营业中 / 已打烊」并高亮今天）、地址与怎么到（`Av. del Progreso, S/N, junto al supermercado DIA, 06480 Montijo, Badajoz`）、Google 评分（4.1 分 / 41 条评价，含星级、查看评价、写评价按钮）以及会员俱乐部入口。页面只用可点击的外链打开 Google Maps / Google 评价，不嵌入地图脚本；10 种语言（含 RTL）。登录页顶部新增「返回店铺」；登录/注册/会员首页自动隐藏前台，退出登录回到前台；专属注册链接 `?invite=` 仍直接进注册页。
- 已登录停留首页 / 菜单新增项 / 使用条款（v1.52）：浏览器里已有登录令牌时打开网站**停留在门店首页**（不再自动跳到会员卡页），首页各入口按钮文字自动变为「我的会员卡 / Mi tarjeta」，点击才进入会员卡；退出登录回到访客前台。会员卡页汉堡菜单顶部新增「回到首页」与「个人信息」：「个人信息」页展示姓名、证件号、电话、邮箱（读取 `/api/register_info`）、会员卡号、等级、开卡日期、储值余额、积分、累计消费。新增「使用条款」弹窗（6 条：会员卡、余额与 1% 返利、注册与账户安全、个人数据保护、网站使用与知识产权、接受与变更，底部含版权），入口位于门店首页页脚、登录页、改密/注册页底部、会员卡页页脚、抽屉底部与个人信息页；注册页新增必选勾选框「我已阅读并同意《使用条款》和《隐私政策》」（点击可打开条款弹窗），未勾选阻止提交并标红提示；注册请求附带 `terms: true`（服务端忽略，无需改 `app.py`）。全部文案 10 种语言（含 RTL）。页脚版权统一为 `© 2026 Grupo Estrella S.C.E · Todos los derechos reservados.`。
- 封号 / 删除会员（v1.46）：门店控制面板可封号（`t_vip_info.date_void=1`，同步为会员 `void` 字段）或删除会员。封号后会员用正确密码登录返回 403 `banned`，`/api/me`、`/api/register_info`、`/api/register`、`/api/change_password` 也返回 403 `banned`，页面提示账号已停用；解封后原密码恢复登录。删除会员后门店快照不再包含该卡号，云端 `push` 自动清除其会员资料、密码哈希、流水与 `pending_auth` / `pending_profile`；页面/接口按未授权处理（401）。
- 版权与内容保护（v1.53 / v1.54）：页脚版权统一为 `© 2026 Grupo Estrella S.C.E · Todos los derechos reservados.`；v1.54 起全站禁止选中/拖拽文字与图片，屏蔽右键菜单、复制与剪切（登录/注册/改密等输入框内仍可正常输入、选择、粘贴）。
- 证件校验（v1.55）：会员注册证件号仅接受西班牙 DNI（8 位数字 + 校验字母）或 NIE（X/Y/Z + 7 位数字 + 校验字母），自动去除空格/点/连字符并转大写；前端与云端 `/api/register` 均校验，10 种语言错误提示，证件标签统一为「DNI / NIE」。
- 门店同步：`pda_server.exe` 每 10 秒推送凌扬 `t_vip_info` 会员快照（含手机、身份证 `z#`、邮箱 `Email`）/ 密码哈希（含 `must_change`）/ 流水（每位会员每种最近 120 条），并拉取待处理的兑换请求、顾客改密（`pending_auth`）与注册资料（`pending_profile`），在凌扬数据库里更新密码与资料后回执。
- 数据持久化：私有库 `xiaomaomiii/mercamontijo-data` 的 `data/members.json`（含 `pending_profile`）、`data/auth.json`、`data/flows.json`、`data/redeems.json`、`data/invites.json`（注册邀请令牌；每次写入都是 GitHub commit，可在仓库历史里追溯/回滚）。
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
| `VIP_REDEEM_RATE` / `VIP_REDEEM_EUR` | 旧积分兑换比例（v1.45 起仅保留兼容字段，兑换接口已停用） |
| `PUBLIC_URL` | 会员网站公开地址，默认 `https://mercamontijo.onrender.com`（生成注册链接用） |
| `VIP_INVITE_TTL` | 注册链接有效期（秒），默认 604800（7 天） |
| `WA_TOKEN` | 可选：Meta WhatsApp Cloud API 访问令牌（系统用户长期令牌）；不填则不自动发送，只返回链接给面板走 wa.me |
| `WA_PHONE_NUMBER_ID` | 可选：WhatsApp 业务电话号码 ID（Cloud API 发送号码，非手机号本身） |
| `WA_TEMPLATE_NAME` | 可选：已审核模板名称，默认 `registro_cliente`（实用型 Utility，正文 1 个变量 = 注册链接） |
| `WA_TEMPLATE_LANG` | 可选：模板语言代码，默认 `es` |
| `WA_GRAPH_VERSION` | 可选：Graph API 版本，默认 `v21.0` |
| `WA_DEFAULT_CC` | 可选：手机号未带 + 号且为 9 位本地号时自动补的国家码，默认 `34` |

## 门店 `server_cfg.json` 需要配置

```json
{
  "vip_cloud_url": "https://mercamontijo.onrender.com",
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

## WhatsApp 注册链接接入（v1.47）

1. **零审核（默认，立即可用）**：不配 `WA_*` 时，面板点「📲 发送注册链接」后自动打开 `wa.me` 聊天窗（门店电脑登录 WhatsApp 网页/桌面版），店员点发送；顾客点链接直接进入注册页。
2. **官方 Cloud API 自动发送**：先在 Meta 商业资产组合下创建 WhatsApp Business 账号，取得业务电话号码 ID 与系统用户令牌；在 WhatsApp Manager 创建工具类（Utility）模板，例如：
   - 名称：`registro_cliente`，类别：Utility，语言：Spanish (es)
   - 正文：`Hola, tu cuenta de socio ya está creada. Completa tu registro aquí: {{1}}`
   - 变量 `{{1}}` 由本服务填入注册链接。
   然后在 Render 服务 `srv-dckkbtd6e07s738bvjj0` 设置 `WA_TOKEN`、`WA_PHONE_NUMBER_ID`、`WA_TEMPLATE_NAME`（及可选语言）并重启；面板发送时会自动发模板，无需打开 wa.me。发送失败时仍会返回链接并回退打开 wa.me（面板提示失败原因）。
3. **沿用现有 WhatsApp Business 号码**：Meta 的「共存」（Coexistence）只能在授权技术提供商/解决方案商处通过嵌入式注册开启（App ≥ 2.24.17，手机 App 可继续使用，但部分功能受限）；不经过服务商、直接使用 Cloud API 必须把该号码从 App 删除后迁移（App 停用、聊天记录需先备份）。若想完全自动发送且保留现号，建议先用一个新号码接入 Cloud API 发注册链接，或通过支持共存的服务商（如 360dialog / Gupshup / Twilio 等）接入后把其 API 凭证/令牌配置到本服务。
4. **合规**：仅对本人到店开卡并同意接收的顾客发送一次注册链接（模板消息需 opt-in）；链接 7 天有效且仅可用一次。

## 门店前台（v1.51）

- 门店资料（2026-12-22 从 Google 商家资料核对）：**Bazar MercaMontijo**，`Av. del Progreso, S/N — junto al supermercado DIA, 06480 Montijo, Badajoz`，坐标 `38.9082741, -6.6057682`，Google 评分 **4.1**、**41** 条评价，周一至周六 **09:15–21:30**、周日休息。Google 商家分享链接：`https://share.google/DXOWw5V9g7mGPUquN`。
- 前台数值集中在 `web/index.html` 的 `STORE` 常量（`rating`、`reviews`、`placeId`、`shareUrl`、`openMin`/`closeMin`）；如评分、评价数或营业时间变化，改此处即可。地点 ID 为 `ChIJB96AcvqRFg0R9aOkBEXsl-w`，方向、查看评价、写评价链接均由它生成。
- 前台是纯静态前端，不新增后端接口、不依赖地图 iframe/API Key；未登录默认显示前台，点「会员入口 / Acceso socios」进登录页，登录成功进会员首页，退出登录回前台。

## 使用条款 / 个人信息 / 首页停留（v1.52）

- 改动仅 `web/index.html`（`app.py` 未改，安装包无需重编）。新增 `#profileView`（个人信息页）、`#termsModal`（使用条款 + 版权弹窗）、`#cpTerms`（注册同意勾选框）、抽屉 `#menuHomeBtn` / `#menuProfileBtn`、`syncHomeAuth()` / `goHomeLogin()` / `showProfile()` / `openTerms()` 等。
- 启动逻辑（`boot`）：带 `?invite=` 仍直接进注册页；localStorage 有令牌时请求 `/api/me` 成功后显示**门店首页** `#homeView` 并刷新会员数据（令牌失效则清掉令牌按访客显示）；无令牌显示前台。手动登录 / 注册成功后仍进入会员卡页。
- 个人信息页：基础字段来自 `/api/me`，证件号 / 电话 / 邮箱在进入页面时请求 `/api/register_info` 获取（沿用现有只读接口，不改后端）；资料修改提示到店办理。
- 使用条款文案、勾选提示、个人信息与菜单项共 35 个新 i18n 键 × 10 种语言，统一放在 `I18N` 各语言块末尾（`homeBackStore` 之后）；如需修改条款内容，改各语言 `termsS1T`…`termsS6B` 与 `termsCopyright` 即可。
- 版权行：会员首页页脚、会员卡页脚、个人信息页页脚、条款弹窗底部均显示 `termsCopyright`（`© 2026 Grupo Estrella S.C.E · Todos los derechos reservados.`，10 语言同步）；条款弹窗层级 `z-index:70`，可从抽屉、登录页、注册页与各页脚打开，Esc 或点遮罩关闭。

## 内容保护（v1.54）

- 改动仅 `web/index.html`（`app.py` 未改，安装包无需重编，10 种语言与 RTL 均生效）。
- CSS（`</style>` 前）：`html,body` 设置 `-webkit-user-select:none; -moz-user-select:none; -ms-user-select:none; user-select:none; -webkit-touch-callout:none`；`img,svg,canvas,video` 加上 `-webkit-user-drag:none; user-drag:none` 及禁止选中/长按菜单；`input,textarea,select` 恢复 `user-select:text`，保证登录、注册、改密等输入框仍可正常输入、选择与粘贴。
- JS（内联 IIFE，紧跟在页面防缩放 `keydown` 监听之后）：`selectstart` 在非输入控件上 `preventDefault`；`dragstart` 全页阻止；`contextmenu`、`copy`、`cut` 在非输入控件上阻止；页面初始化时把已有 `img` 的 `draggable` 设为 `false`。
- `editable(target)` 判定：标签名为 `input` / `textarea` / `select` 或 `isContentEditable=true` 时不拦截，其余（文字、图片、按钮、卡片等）全部禁止选中与右键。
- 纯前端防护（防普通访客误选与随手复制），不改变任何接口与数据；如需临时放开，删掉该 CSS 块与 `// v1.54` 开头的 IIFE 即可。

## 证件校验（v1.55）

- 规则：DNI = 8 位数字 + 1 位校验字母；NIE = 首字母 X（0）/ Y（1）/ Z（2）+ 7 位数字 + 1 位校验字母；校验字母算法 `TRWAGMYFPDXBNJZSQVHLCKE[数字 % 23]`（NIE 先把首字母换成数字再算）。输入允许空格、点、连字符（如 `12.345.678-Z`、`X 1234567 L`），保存为去掉分隔符的大写号码。
- 改 `web/index.html`：新增 `normId()` / `validId()`，注册页 `changePwd()` 提交前校验并规范化；10 种语言 `regIdcard` / `profileId` 改为 `DNI / NIE`，`regErrId` 提示 DNI/NIE 规则；移除「护照」字样。
- 改 `app.py`：新增 `valid_idcard()`，`/api/register` 验证并规范化 `idcard`，不合法返回 400 `bad_idcard`。`pda_server.exe` / 控制面板 / 安装包无需重编。

## 网站保活（v1.56）

- Render 免费 Web Service 闲置约 15 分钟会休眠，休眠后首次访问需要 30–60 秒冷启动。
- 新增 `.github/workflows/keepalive.yml`（GitHub Actions）：每 5 分钟自动 `GET https://mercamontijo.onrender.com/api/ping`，失败时最多重试 3 次（每次间隔 5 秒、单次超时 50 秒）；也支持在 Actions 页面手动 `workflow_dispatch` 触发。门店 `pda_server.exe` 在营业时每 10 秒同步本就会唤醒站点；该定时任务覆盖夜间与门店关机时段。
- 说明：GitHub Actions 定时触发可能有几分钟延迟，5 分钟间隔可确保 15 分钟休眠阈值内至少收到一次请求；若代码仓库连续 60 天无提交，GitHub 可能自动停用定时工作流，重新启用即可。
