# 部署、配置与故障处理

## 1. 依赖与环境

安装 Git 与 uv：uv 官方安装说明 https://docs.astral.sh/uv/getting-started/installation/ 。启动器依赖 Python 3.11+；若没有 Python，可以先运行 `uv python install 3.12`，再用 `uv run --no-project --python 3.12 python -m hub init` 等价替换文中的 `python3 -m hub`。

`setup` 在 `local/hub/venvs/core` 创建 Python 3.12，安装仓库本身与阅读站依赖；`--creators` 创建 Python 3.11 引擎；`--media` 安装独立下载器、FFmpeg 和固定版本的 `Xiaochunzi/douyin_crawl`；`--asr` 安装本机普通话模型依赖。所有命令可重新运行，不会覆盖用户配置。

`--media` 的下载器源码固定在 `0079456059b07600fe943a29a2479449befb08ec`。该外部组件由安装时从 GitHub 下载，保留其自身 LICENSE，不上传用户 Cookie。网络无法连接时修复代理或下载该版本到设置里的 `douyin_crawl` 目录，不换成不明来源的脚本。

Intel Mac 使用 torch/torchaudio 2.2.2、numpy 1.26.4；Apple Silicon/Linux 使用另外一套依赖。FunASR 1.4.16 的低内存补丁检查源代码结构后原子替换，并保留备份。模型准备会固定 Hugging Face revision 和文件哈希；运行时只使用已下载本地模型。首次模型下载需要额外磁盘和网络，不包含在 Git 中。旧系统/旧 PyTorch 需要维护与升级评估，安装成功不等于长期安全更新保证。

## 2. AI、邮件与网络

本地 `.env.hub` 示例：

```dotenv
AI_API_BASE=https://api.kakouai.top/v1
AI_MODEL=openai/deepseek-v4.1-flash
AI_API_KEY=填写自己的密钥
```

这是当前部署使用的 OpenAI 兼容接口；提供商模型名称可能变更，应以自己的账户可用模型为准。新闻翻译/总结与视频文字整理会使用该接口，正文会发送给提供商，可能消耗额度。没有密钥时 AI 功能不能工作，国内热榜的 AI 兴趣分类也无法完整复现。

新闻、三联与研报最终总结还需安装固定版本的 Summarize 和 Node.js 24+，详见 [SUMMARIES.md](SUMMARIES.md)。保留营养论文的专业证据审核。

默认不要求 `127.0.0.1:7897` 代理；需要代理才在 `.env.hub` 配置 `READER_PROXY`、`HTTP_PROXY`、`HTTPS_PROXY`，RSS 代理另在 `local/hub/config/config.yaml` 的 `advanced.rss` 开启。绝不能把自己机器上的代理端口默认强加给新机器。

邮件作为可选功能保留。填写 `.env.hub` 中 `EMAIL_FROM`、`EMAIL_PASSWORD`（SMTP 授权码）、`EMAIL_TO`、`EMAIL_SMTP_SERVER`、`EMAIL_SMTP_PORT`，再开启配置中的 `notification.enabled`。QQ 邮箱使用自己的 SMTP 授权码，不使用登录密码。默认关闭通知，避免新环境未确认收件人就发送。

## 3. Flomo

新闻标题翻译随阅读服务自动运行，使用上述同一 AI 配置。本期文章及用户打开的历史列表会进入后台翻译，每批最多 15 条；不会启动时翻译整个历史库。中文标题保持原样，当前自动识别范围为英文等拉丁字母标题。结果缓存在阅读数据库，详情保留原标题，中英文标题均可搜索。页面自动刷新后显示中文标题和“（译）”。没有密钥或翻译失败时保留原标题；失败请求至少间隔 30 分钟再重试。此功能只发送标题，不读取全文，实际调用按服务商规则计费。

IMA 研报是可选组件，默认关闭自动扫描。授权、PDF 提取、历史日报迁移、每日额度和接管规则见 [RESEARCH.md](RESEARCH.md)。

营养阅读也是独立可选组件；每天最多一篇，首次启用只处理新内容。开放全文核验、证据门槛、自动 Flomo 和旧任务接管见 [NUTRITION.md](NUTRITION.md)。

视频归档使用可读回、搜索与验证的 HTTP MCP，支持两种连接方式：

- 在 `.env.hub` 填入用户自己的 `FLOMO_MCP_URL` 和 `FLOMO_MCP_HEADERS_JSON`（JSON 请求头映射，例如由连接服务提供的授权头）。
- 复用已有 Hermes 的 `~/.hermes/config.yaml` / `.env`；位置可用 `DLS_HERMES_HOME` 覆盖。不要求安装或运行完整 Hermes 服务。

MCP 需支持 `get_format_guide`、`tag_tree`、`memo_search`、`memo_batch_get`、`memo_create`。建立连接后，先只读确认权限；没有用户授权不要创建测试笔记。需要创建/读回权限或 OAuth 时由用户完成授权。

新闻还可在网页设置填写 Flomo webhook。Webhook 是新闻写入的备用路径，不能替代视频归档所需的搜索/读回能力；Webhook 结果不确定时需要手工确认，禁止盲目重发。新闻写总结和原链接；视频保持忠实全文与分段编号，不能改成摘要冒充全文。

## 4. 博主、视频与直播

`setup --creators` 后启动页面，在“抖音登录配置”填入本人 Cookie；不在网页回显 Cookie。单视频支持抖音、B站；B站优先字幕，否则本机 ASR。B站受限内容如需登录，在 `DLS_DATA_DIR` 中提供本人 Netscape 格式 `bilibili-cookies.txt`。

仅支持抖音博主更新订阅，不包含 B站 UP 主订阅、Twitter/X 抓取、小红书或微信视频号。直播订阅依赖 streamget、FFmpeg、平台访问和可用音轨，不能保证所有房间始终可获取。验证码和权限限制不得绕过。

默认是普通话 ASR，不保证其他语言效果。图片作品/无音轨作品会显示不支持。模型准备后可用引擎的 `model_status` 和本地测试音频验证；`doctor` 的模型就绪表示文件与包存在，并非真实语音识别验收。

## 5. 路径、端口和后台运行

`local/hub/settings.json` 可配置 `reader_data`、`creator_data`、`creator_python`（旧运行时接管）、`media_python`、`fetcher_python`、`douyin_crawl`、`reader_port`、`engine_port`、`remote_port`、`creators_enabled`、`collection_times`（北京时间列表）及备用 `collection_interval_seconds`。相对路径以仓库根目录为基准。

默认 8080（阅读站）、8789（引擎）、8090（公网登录入口），均只绑定回环地址。每日三个固定时间的调度与下次执行时间保存在本机；失败来源不伪装成成功，不用每次刷新新建批次。

```sh
python3 -m hub run                   # 前台，Ctrl+C 退出
python3 -m hub run --no-collect      # 仅运行网页/已启用引擎，先验收
python3 -m hub collect               # 单次采集；不要与运行中的调度同时执行
python3 -m hub install-service       # Mac launchd / Linux systemd --user
```

主进程和单次采集各有独占锁，防止同一数据目录的重复任务。组件异常退出后由后台服务重启整个进程组；手动前台运行会退出并保留日志，修复后重启。编辑配置后重启服务以生效。

Mac 服务名 `cc.yuejian.hub`，检查 `launchctl print user/$(id -u)/cc.yuejian.hub`，重启 `launchctl kickstart -k user/$(id -u)/cc.yuejian.hub`。Linux 使用 `systemctl --user status/restart yuejian-hub`；需要未登录运行时，由用户/管理员决定是否启用 linger。用户服务需要操作系统用户会话，尚未验证断电恢复。Windows 用任务计划程序执行同一启动命令；音视频功能推荐 WSL2。

公网入口是独立进程；需要长期运行时按同样方式单独创建后台服务，命令是核心环境 Python 的 `-m hub remote --host 实际域名`，工作目录是仓库根目录。先前台验证再启用，不把账号授权链接或密码写入服务日志。

## 6. 外网访问（可选）

新机器自行安装与系统兼容的 Tailscale：https://tailscale.com/download 。不要在不兼容的旧系统上强装最新版，也不要复用旧设备的私钥/state 文件。

1. `tailscale up`，由用户登录自己的账户。
2. 查询 `tailscale status --json` 中本机的 `Self.DNSName`。
3. `python3 -m hub remote --host 设备名.你的网络.ts.net`，生成本机随机访问密码并启动 8090。密码在 `local/hub/remote-access/access-password.txt`，不输出到日志。
4. 另一个终端运行 `tailscale funnel --bg http://127.0.0.1:8090`，按官方页面开启 HTTPS / Funnel 权限。
5. 验证外部浏览器正确密码可进入，未登录 API 是 401，证书正常。手机关闭 Wi-Fi 实测。

Tailscale 命令需要管理员/用户权限取决于安装版本。若使用无 root 的 userspace tailscaled，必须显式设置 `--state`、`--statedir` 和 `--socket`，所有后续 CLI 指向同一 socket；state 目录仅当前用户可访问。`--statedir` 用于持久化 TLS 证书，缺失会造成 `no TailscaleVarRoot`。

自己的 frp / HTTPS 反向代理同样可以转发到 8090，但必须保留外部 Host，浏览器 POST 的 Origin 必须与该 HTTPS 域名一致。不允许直接暴露 8080/8789，也不允许通配任意 Host 来“解决”403。

域名在新账户/设备上可能变化。Mac 必须开机联网。Tailscale 免费套餐、带宽与服务政策受官方当前规则约束。

## 7. 排错与验证

- `doctor` 输出修复命令，不回显密钥；`--strict` 只要求核心配置/网页环境，其余功能单独检查，不能只看退出码就声称全部功能可用。
- 403：检查 Host、Origin 和浏览器会话；网页服务重启后刷新以获取新 CSRF token。
- 503 / 视频失败：查看本地日志、下载器与 Cookie、Flomo/模型配置。保留任务状态和原稿，不清数据库来重试。
- 模型未就绪：先安装正确架构 ASR 依赖，再执行 `prepare-models`；网络代理与模型镜像由用户选择。
- 邮件重复/转写重复：排查旧 launchd/systemd、上游 GitHub Actions 和旧服务是否仍在运行，不同时对同一数据目录启动两套队列。

回归测试：核心环境安装 `pytest httpx`，运行 `python -m unittest discover -s hub/reader -p 'test_*.py'` 和 `python -m unittest discover -s hub/tests`；引擎环境安装 `pytest pytest-asyncio`，运行 `python -m pytest hub/creators/tests/test_capture.py hub/creators/tests/test_capture_quality.py hub/creators/tests/test_creators.py hub/creators/tests/test_subscriptions.py`。不要默认执行旧组件的 `test_local_*`，它们可能要求旧机器的数据路径。

## 中文听报（可选）

每日 Kindle 合刊配置及迁移见 [DAILY_KINDLE.md](DAILY_KINDLE.md)，新环境需启用日程并接好只读 creator 数据库、Summarize 及原 Kindle 发信配置。

音频依赖、网盘授权恢复及上传队列见 [AUDIO.md](AUDIO.md)。

单篇 Kindle 部署、发件邮箱核准及发送恢复见 [KINDLE.md](KINDLE.md)。音频当前默认 MP3＋TXT，运行 setup --audio 安装额外依赖，详见 AUDIO.md。

当前新闻采集固定每天北京时间 07:00、13:00、19:00，每日三次。settings.json 的 collection_times 默认 ["07:00","13:00","19:00"]，便携调度用 UTC+8 计算，不受主机时区影响；覆盖环境变量 HUB_COLLECTION_TIMES 可使用逗号分隔时间。空列表保留旧 interval 模式。首次切换忽略旧间隔截止时间，等待下一固定时间；已有同配置计划在休眠恢复后至多补一次，避免重启漂移。旧 Mac 使用下文每分钟检查固定时间槽的 LaunchAgent 兼容方案，避免仅配置日历事件却不触发。听报跟随成功采集期次在后台生成，完成时间可能稍晚。夜间 19 点到次日 7 点跨度 12 小时，新闻按上次成功游标接续，不硬裁成最近 6 小时。营养与 IMA 独立日报不受此新闻时间表影响。


旧 Mac 的 LaunchAgent 在 user/501 域下实际未触发日历事件（运行计数为 0），因此已改用 StartInterval=60、RunAtLoad=true 唤起 hub/mac_legacy_schedule.py（生产复制为 local/fixed_collection.py）。每分钟唤起只检查状态，新闻仍仅在北京时间 7/13/19 点每槽一次。脚本复用旧 local/run.py，不能在新便携安装上直接代替 hub run。状态保存在 local/schedule/state.json，flock 防重入，只有 collection-complete.json 的成功回执更新后才记 done。失败至少间隔15分钟、每槽最多4次；休眠恢复只补最新槽，不补发所有错过期次。部署首次启用会补最新已到期槽，需在授权范围内。旧 StartCalendarInterval 必须移除，不能同时启用两套采集任务。可用 launchctl print、状态文件、成功回执和网盘独立目录共同验收，只有 plist 正确不代表实际运行。
