# 投资札记

当前版本开发时采用前后端分离架构，生产环境由 FastAPI 单进程同时提供 API 和构建后的前端静态文件：

- 前端：Vite、React、TypeScript
- 后端：FastAPI、Pydantic、SQLAlchemy 2
- 数据库：PostgreSQL 16、Alembic
- 数据：支持 PostgreSQL Repository；测试环境继续使用内存样例 Repository

本项目不区分本地开发库和服务器生产库。PostgreSQL 运行在 Home Server 上，是唯一共享数据库；服务器后端通过回环地址连接，本地后端通过 Tailscale 或可信局域网连接同一实例。数据库迁移和正式数据同步统一在 Home Server 执行，避免两端重复迁移或同时写入。

当前 Web 端包含指数基金、投资笔记、投资手册和资产管理四个模块，以“研究、沉淀、复盘”为核心。指数、场内/场外及其下级筛选保存在浏览器 `sessionStorage`，关闭标签页后自动失效。

## 目录

- [本地启动](#本地启动)
- [投资手册](#投资手册)
- [基金种类设置](#基金种类设置)
- [共享数据库与迁移](#共享数据库与迁移)
  - [连接方式](#连接方式)
  - [迁移规则](#迁移规则)
  - [数据同步规则](#数据同步规则)
- [验证](#验证)
- [Home Server 部署（Git + PM2）](#home-server-部署git--pm2)

## 本地启动

首次启动前，先按[共享数据库与迁移](#共享数据库与迁移)配置 `backend/.env`，确保本地后端连接 Home Server 上的共享 PostgreSQL。本地启动命令不会自动执行数据库迁移。

后端：

```bash
cd backend
uv sync --extra dev --locked
uv run uvicorn app.main:app --reload --port 7006
```

前端：

```bash
cd frontend
pnpm install
pnpm dev
```

访问地址：

- Web：http://127.0.0.1:6006/investment/

这是个人自用版本，FastAPI 的 Swagger、ReDoc 和 OpenAPI schema 默认关闭。

## 投资手册

“投资手册”用于保存不随单次交易变化的概念、规则和方法，例如利率体系、黄金、债券、国债逆回购和红利策略；“投资笔记”用于记录某个日期的观点、操作与复盘。手册文章保存在独立的 `knowledge_article` 表中，不会混入笔记时间线。

文章可以填写最后复核日期和参考资料，便于定期检查涉及市场数据、监管规则或收益假设的内容。

投资笔记的观点归纳、自我总结、观察计划与投资手册正文共用同一个 Markdown 渲染器，支持一至六级标题、无序和有序列表、引用、粗体、斜体、删除线、行内代码、围栏代码块、链接、图片、分隔线、任务列表、GFM 表格及 KaTeX 数学公式。安全 HTML 白名单包含 `<details>`、`<summary>`、`<kbd>`、`<mark>`、`<sup>`、`<sub>` 等常用标签；`<script>`、`<iframe>`、`<style>`、事件属性、任意内联 `style` 和未授权 class 会在渲染前被移除。可用的预设 class 为 `md-text-muted`、`md-text-green`、`md-text-red`、`md-align-center`、`md-align-right`、`md-small` 和 `md-callout`。投资手册会根据正文标题在桌面端自动生成右侧目录，支持点击定位和阅读位置高亮；窄屏下自动隐藏。文章操作栏固定在阅读区顶部，“编辑正文”可直接把内容区切换为 Markdown 源码编辑器并单独保存正文；完整“编辑”仍用于修改文章其他字段。表格在窄屏设备上可以横向滚动，图片不会超出内容区域，外部链接会在新窗口中安全打开。

“新建笔记”和“新建文章”按钮右侧的齿轮分别进入“投资笔记管理”和“投资手册管理”；当前可配置字段分别为笔记“来源”和手册“分类”，以后新增的页面级配置也统一放在对应管理界面中。选项保存在 `content_option` 表中，按当前用户、选项类型和显示顺序隔离；弹层支持新增、改名、删除和排序。删除或改名只影响后续表单选择，不会批量改写历史笔记或文章；编辑带有旧值的历史内容时，旧值仍会临时出现在下拉选项中。

前端通过 `GET /api/v1/content-options/{option_type}` 加载选项，通过 `PUT /api/v1/content-options/{option_type}` 整组保存。当前支持的类型为 `investment_note_source` 和 `knowledge_category`，每类至少保留一项，服务端会去除首尾空格并按首次出现去重。

## 基金种类设置

“指数基金”页面“数据同步”右侧的齿轮打开“基金种类设置”。六类基金为沪深300、中证500、黄金、标普500、纳斯达克100、其他QDII；可调整显示顺序，并分别设置场内、场外采集范围和关键词。每类至少保留一个采集范围。设置保存在数据库 `index_collection_setting`，由 `GET/PUT /api/v1/index-settings` 读取和保存。

脚本 A–D 只处理勾选“场内”的类别，脚本 E–F 只处理勾选“场外”的类别；每次运行都会读取当前设置，候选基金还须通过脚本自身的官方指数、产品结构及排除词规则，并匹配该类别的关键词。关键词支持中英文逗号分隔，任意一个命中即可；留空表示不追加关键词限制。设置中的顺序用于页面分类和收藏、持有、定投弹窗的分类排序，不决定脚本执行顺序。场外“黄金”按脚本 E 的规则采集黄金 ETF 联接基金，黄金股 ETF 及其联接基金不纳入。

Vite 会把 `/investment/api/*` 代理到本地 FastAPI `7006`。如需覆盖 API 地址，将 `frontend/.env.example` 复制为 `frontend/.env.local`，再设置：

```env
VITE_API_BASE_URL=/investment/api/v1
```

## 共享数据库与迁移

### 连接方式

将 `backend/.env.example` 复制为 `backend/.env`。本地开发环境使用 Home Server 的 Tailscale 域名、Tailscale IP 或可信局域网 IP：

```env
DATABASE_URL=postgresql+psycopg://username:password@YOUR_HOME_SERVER:5432/index_fund_comparator
IFC_DATA_MODE=database
IFC_CORS_ORIGINS=http://localhost:6006,http://127.0.0.1:6006
```

Home Server 上的后端连接同一个数据库，但使用本机回环地址：

```env
DATABASE_URL=postgresql+psycopg://username:password@127.0.0.1:5432/index_fund_comparator
IFC_DATA_MODE=database
IFC_CORS_ORIGINS=http://YOUR_SERVER_IP:6006
IFC_WEWORK_RELAY_URL=http://txserver.tailed5977.ts.net:5001
IFC_WEWORK_RELAY_API_KEY=与-wework-send-一致的-RELAY_API_KEY
```

两份配置中的数据库名、用户和数据内容相同，只有主机地址不同。也兼容不带驱动名的 `postgresql://...` 写法，后端会统一使用 `psycopg`。

限额变动提醒通过 `wework-send` 中转发送企业微信消息。中转地址优先使用 Tailnet MagicDNS，API Key 必须与 `wework-send` 的 `RELAY_API_KEY` 保持一致，且不得提交到仓库。

共享数据库必须只通过 Tailscale 或可信局域网访问，不要将 PostgreSQL `5432` 暴露到公网。PostgreSQL 的 `listen_addresses` 和 `pg_hba.conf` 应只允许服务器回环地址及明确授权的本地设备地址。

### 迁移规则

共享数据库只有一套 schema，因此迁移不能在本地启动流程中自动执行。约定如下：

- 正式迁移只在 Home Server 发布代码时执行一次；
- 本地开发前先拉取最新代码，确认本地 ORM 与共享数据库版本一致；
- 修改数据库模型后先生成并审查迁移文件，发布前备份共享数据库；
- 不同时在本地和服务器执行 `alembic upgrade head`；
- 自动化测试固定使用内存样例 Repository，不读写共享数据库。

在 Home Server 首次建表或发布新版本时执行：

```bash
cd backend
uv run alembic upgrade head
```

任一环境可以只读检查当前迁移版本；`alembic check` 会连接共享数据库并比较 ORM 模型：

```bash
uv run alembic current
uv run alembic check
```

修改 `app/database_models.py` 后，在开发机生成下一版迁移：

```bash
uv run alembic revision --autogenerate -m "describe schema change"
```

生成后应先审查 `migrations/versions` 中的迁移文件并提交代码，发布时再在 Home Server 执行 `upgrade head`。当前核心表包括指数定义、基金主体、份额类别、ETF 上市信息、费率历史、净值、行情、基准、规模、销售限额、计算指标和来源文档。迁移只创建结构，不写入开发样例数据。

### 数据同步规则

正式同步任务只在 Home Server 执行。本地环境直接读取同步后的共享数据，不再运行第二套定时任务。需要开发或排查采集器时，先使用 `--dry-run`；只有确认不会影响共享数据后，才执行正式同步。

Home Server 的同步时间由 `deploy/schedules.conf` 管理，并通过 `deploy/manage-crontab.sh` 幂等安装到部署用户的 crontab。安装脚本只替换带项目标记的任务以及旧版同名同步命令，不会覆盖该用户的其他定时任务。cron 与 Web 手动同步共用 `backend/cache/sync.lock` 全局锁，重叠任务会串行执行；Web 端任务状态保存在 `backend/cache/sync-state.json`，服务重启后会标记未完成任务为中断；执行历史保存在 `backend/cache/sync-history.json`。基金管理人公告缓存和交易日历缓存保存在 PostgreSQL（`manager_announcement_company`、`manager_announcement_document`、`trading_calendar_month`）。

各官方数据源、同步脚本、字段转换、配置读取和筛选规则见[基金数据来源](./docs/数据来源.md)。

在 Home Server 同步沪深交易所官方 ETF 清单、交易所行情与净值，以及证监会产品资料概要中的管理费率、托管费率和基金运作综合费率：

```bash
cd backend
uv run python -m app.sync.sse_funds --dry-run
uv run python -m app.sync.sse_funds
uv run python -m app.sync.sse_details --dry-run
uv run python -m app.sync.sse_details
uv run python -m app.sync.szse_funds --dry-run
uv run python -m app.sync.szse_funds
uv run python -m app.sync.szse_details --dry-run
uv run python -m app.sync.szse_details
uv run python -m app.sync.csrc_funds --dry-run
uv run python -m app.sync.csrc_funds
uv run python -m app.sync.csrc_details --dry-run
uv run python -m app.sync.csrc_details
```

同步命令可重复执行，但仍应避免本地和服务器同时运行。上交所脚本 A 与深交所脚本 C 在每周第一个交易日更新基金列表、目标基金主数据和产品资料概要费率；上交所脚本 B 和深交所脚本 D 在每个交易日更新行情、净值、规模及收益率，并将可计算的逐日场内偏离率写入 `calculated_metric`；脚本 B 从证监会 EID 获取正式净值及其真实日期，不再采集上交所 IOPV。场外脚本 E 在每月第一个交易日从证监会公募基金目录筛选目标，并从产品资料概要和季度报告更新份额、费率及规模；脚本 F 在每个交易日 09:00 更新正式净值、申购状态及五个区间收益率，22:10 只更新净值及区间收益率，不读取申购公告或限额。场外基金没有交易所交易价，不写入或计算偏离。上交所费率不再以上交所详情页为准；脚本 A/C/E 共用 `backend/app/sync/eid_disclosures.py` 的证监会披露 PDF 解析和费率入库逻辑。

## 验证

```bash
cd frontend
pnpm test
pnpm lint
pnpm build

cd ../backend
uv run pytest -q
uv run alembic check
```

## Home Server 部署（Git + PM2）

以下方案由 PM2 托管一个 FastAPI/Uvicorn 进程。FastAPI 在 `127.0.0.1:6006` 同时提供 API 和构建后的前端静态文件，Nginx 通过 `/investment/` 反向代理；生产环境不运行 Vite 静态服务器。示例假设 Home Server 为 Linux，已安装 Git、uv、Python 3.11+、Node.js 20+、pnpm、PM2、Nginx 和 PostgreSQL 16。

首次拉取代码：

```bash
git clone git@github.com:xuekeven/investment-journal.git
cd investment-journal
```

准备后端：

```bash
cd backend
uv sync --locked
cp .env.example .env
cd ..
```

编辑服务器上的 `backend/.env`。数据库位于同一台 Home Server，因此后端使用 `127.0.0.1`；把 `YOUR_SERVER_IP` 替换为浏览器实际访问 Home Server 使用的局域网 IP、Tailscale IP 或域名：

```env
DATABASE_URL=postgresql+psycopg://username:password@127.0.0.1:5432/index_fund_comparator
IFC_DATA_MODE=database
IFC_CORS_ORIGINS=https://homeserver.tailed5977.ts.net
```

安装数据同步定时任务。crontab 只在周一至周五触发，实际执行前由 `app.sync.trading_day` 按深交所交易日历判断：脚本 A/C 在每周第一个交易日 `09:00`、脚本 E 在每月第一个交易日 `09:00`、脚本 B/D/F 在每个交易日 `22:05`/`22:00`/`09:00` 和 `22:10` 执行（脚本 F 晚间使用 `--nav-only`），时区为 `Asia/Shanghai`。晚间任务错峰启动并共用同步锁，避免耗时较长的脚本 F 抢先执行而推迟 D：

```bash
./deploy/manage-crontab.sh print
./deploy/manage-crontab.sh install
crontab -l
```

默认日志写入项目内的 `logs/investment-journal-sync.log`。如需使用其他位置，在安装时设置 `IFC_SYNC_LOG`；该值会以绝对路径写入 crontab：

```bash
IFC_SYNC_LOG=/path/to/investment-journal-sync.log ./deploy/manage-crontab.sh install
```

首次部署前确认本地开发机已能通过 Tailscale 或可信局域网连接该 PostgreSQL 实例。服务器至少需要满足：

- 已创建 `index_fund_comparator` 数据库及专用用户；
- 服务器后端可通过 `127.0.0.1:5432` 连接；
- 本地设备只能通过 Tailscale 或可信局域网连接；
- 防火墙不向公网开放 `5432`；
- 已配置数据库定期备份。

首次部署或包含迁移的发布，先备份共享数据库，再在 Home Server 执行迁移：

```bash
mkdir -p ../investment-journal-backups
pg_dump \
  --format=custom \
  --file="../investment-journal-backups/index_fund_comparator_$(date +%Y%m%d_%H%M%S).dump" \
  --dbname=postgresql://username@127.0.0.1:5432/index_fund_comparator

cd backend
uv run alembic upgrade head
cd ..
```

`pg_dump` 会按 PostgreSQL 客户端配置提示输入密码，也可以在服务器上使用权限受控的 `.pgpass`。上述目录位于 Git 仓库之外，备份还应定期转移到独立存储。

安装并构建前端。默认使用同源 API 地址 `/investment/api/v1`，无需写死服务器地址：

```bash
cd frontend
pnpm install --frozen-lockfile
pnpm build
cd ..
```

启动并设置开机自启：

```bash
pm2 start ecosystem.config.cjs
pm2 save
pm2 startup
```

`pm2 startup` 会输出一条需要以管理员权限执行的命令；执行该命令后再次运行 `pm2 save`。完成后访问 `https://homeserver.tailed5977.ts.net/investment/`。旧地址 `/indexfund/` 永久跳转到新地址。查看运行状态和日志：

```bash
pm2 status
pm2 logs investment-journal-api
```

后续发布新版本：

```bash
cd investment-journal
git pull --ff-only

cd backend
uv sync --locked
uv run alembic current
uv run alembic upgrade head
cd ..
./deploy/manage-crontab.sh install
cd frontend
pnpm install --frozen-lockfile
pnpm build
cd ..

pm2 startOrReload ecosystem.config.cjs
pm2 save
```

如果本次发布不包含新的 Alembic 迁移，`upgrade head` 不会修改数据库。若包含迁移，应先停止写入型同步任务并完成备份，再升级 schema 和重载服务。不要在本地开发机重复执行同一迁移。

定时任务修改后只需更新 `deploy/schedules.conf` 并重新执行安装脚本。卸载项目定时任务使用 `./deploy/manage-crontab.sh remove`；该命令不会删除其他 crontab 条目。

FastAPI 只监听回环地址 `127.0.0.1:6006`，对外仅开放 Nginx HTTPS 的 `/investment/`。开发端口 `7006` 不用于生产。PostgreSQL 的 `5432` 仅对服务器自身和明确授权的 Tailscale/局域网设备开放，绝不能直接暴露到公网。
