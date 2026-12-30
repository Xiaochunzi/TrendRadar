# 阅见 · 信息收集站

这是叠加在 TrendRadar 上的个人信息工作台。上游 TrendRadar 的代码与使用方法继续保留。

- 汽车/自动驾驶/AI、科技、科学、国际头条四领域（国际头条置于最后）；包含国内热榜与海外 RSS。
- 每天北京时间 07:00、13:00、19:00 固定采集；首页各领域先显示 15 篇，可展开更多；按新发现 URL 建批次，已读不再重复展示。
- 英文等拉丁字母标题在后台自动翻译，列表显示中文标题及“（译）”；原标题保留在详情中，中英文均可搜索，翻译结果缓存。
- 原文链接、正文提取（纯文本＋Markdown 结构缓存，见 [WEB_EXTRACTION.md](WEB_EXTRACTION.md)）、中文翻译、AI 总结、存入 Flomo。摘要存入 Flomo 时保留原文链接及 `#Resources/trendradar`。
- 抖音博主订阅、B站/抖音单视频、普通话本机转写、忠实全文整理、Flomo 分段归档与去重。
- 直播页展示正在录制和历史场次、转写进度、文字稿与归档入口，每页12场、每15秒刷新；已读状态独立保存。博主和直播的订阅管理默认折叠。直播列表通过只读 library 接口排除博主单视频；直播功能受平台、登录和音视频依赖限制。
- 可选公网登录入口，可连接 Tailscale Funnel 或自己的反向代理。
- IMA 研报阅读：历史日报、原文缓存、智能驾驶/汽车/芯片/AI 分类、每日七点的行业速览与重点深读；个人已读和 AI 已分析分别保存，支持按需存 Flomo。接入方法见 [RESEARCH.md](RESEARCH.md)。
- 营养阅读：每天最多一篇开放全文核验后的四段短文，证据不足可不出刊，按日期识别并自动归档 Flomo；仅收录启用后的新内容，见 [NUTRITION.md](NUTRITION.md)。
- 《三联生活周刊》：每天从授权的 IMA 期刊档案挑一期，读完整文字层后选一篇并提供原创讲解；期刊归档不会混入新闻，原文缓存与日常已读状态分开，见 [MAGAZINE.md](MAGAZINE.md)。
- 每日 Kindle 合刊：启用后次日北京时间 07:00 将三联、营养、订阅博主及已结束直播整理为一个 EPUB，带章节目录、AI 总结与原文/文字稿；替代三联独立自动邮件，失败和迟到内容顺延，见 [DAILY_KINDLE.md](DAILY_KINDLE.md)。

## 从新环境开始

需要 Git 和 uv。命令在仓库根目录运行；`python3` 只需是支持本启动器的 Python 3.11+（Windows 可使用 `python`）。uv 会分别创建 Python 3.12 的新闻环境及 Python 3.11 的博主环境。

```sh
git clone https://github.com/Xiaochunzi/TrendRadar.git
cd TrendRadar
python3 -m hub init
python3 -m hub setup
# 本地编辑 .env.hub，填写自己的 AI_API_KEY，核实 kakouai 的地址与模型名称
python3 -m hub setup --creators
python3 -m hub setup --media
python3 -m hub setup --asr
python3 -m hub prepare-models
python3 -m hub doctor --strict
python3 -m hub run
```

打开 `http://127.0.0.1:8080`。首次启动等待下一个固定采集时间；需要立即采集可运行 `python3 -m hub collect`。采集需要时间；可以在 `local/hub/logs/collection.log` 查看进度。`run` 会管理网页、已启用的博主组件和每日三个固定时间的采集调度。

仅体验新闻网页可只运行 `init`、`setup`、`run`。缺少 AI、Cookie、模型或 Flomo 时，不会伪造成功；`doctor` 会列出具体缺项。

完整部署、平台支持及公网访问见 [DEPLOYMENT.md](DEPLOYMENT.md)。迁移现有数据见 [MIGRATION.md](MIGRATION.md)。让 AI 接手安装时，让它先阅读仓库根目录的 `AGENTS.md` 和这两个文档。

## 支持边界

当前已验证环境是 macOS 12 Intel。核心启动器可在 macOS/Linux/Windows 使用；Linux/Apple Silicon 的音视频依赖提供安装配置，尚未在实体设备验证；Windows 的直播和 ASR 没有完成兼容验证，建议 WSL2/Linux，或先使用新闻功能。不要把“安装命令存在”理解为所有平台均已完成真实转写验收。

本仓库提供代码、公共订阅源和兴趣分类，不提供个人密钥、Cookie、已有笔记、模型文件或 Tailscale 设备身份。

中文听报文稿与百度网盘归档见 [AUDIO.md](AUDIO.md)。
