# 每日 Kindle 合刊

用户启用后，每天北京时间 07:00 开始整理前一天内容，发到已有私人 Kindle 地址，一个 EPUB、一封邮件。处理完成才发送，AI 整理或机器休眠可能使实际提交稍晚。三联的独立自动邮件改为合刊，不影响网页、Flomo 和新闻单篇发送按钮。

三章及文章级目录：

1. 三联生活周刊：已发布的 AI 总结、完整保守精校原文。原文图片和图表不包含在文字层中。
2. 营养阅读：现有证据核验通过的中文文章、证据等级和论文链接；不将论文全文伪装为已附。
3. 博主与直播：仅订阅来源的抖音视频及已结束直播；从已经完成转写的 capture_jobs 原稿生成 Summarize 中文总结并独立核验，随后附完整转写文字稿。手动提交的视频不自动加入。文字稿可能有 ASR 错误，核验总结忠实不代表证实博主说法。

收录范围从首次发送日期前一天开始，只收未入刊的内容。内容日期不晚于发送日前一天，录制必须在 07:00 截稿前结束，转写原稿须已准备完成。当天 07:00 新生成的营养内容归入下一次合刊。延迟转写、总结失败的条目不占用收录键，后续完成后顺延；没有可用新内容不发送空邮件。休眠后当天醒来会补做当日一期，多天离线时将启用日期以来未入刊的已完成内容一起收录，来源保留原日期。

旧三联 outbox 中 accepted、uncertain 或发送中的文章不会再次加入合刊。此前已发送内容不因迁移重新发送。

合刊缺少三联或营养时，目录显示对应内容日期的实际出刊状态和原因，区分已在旧邮件处理、IMA 预算不足、选文或全文核验未通过、尚无当日任务记录。原因随合刊快照冻结，后续状态变化不改动已发送文件。

研报和三联共享 IMA 读取总预算。两栏同时启用时，在 `READER_DATA/research/config.json` 设置 `"magazine_reserved_reads":2`，为三联每天最多尝试的两份期刊预留额度；例如总预算 6 次时，研报最多先用 4 次，三联申请后仍受 6 次总上限约束。默认预留为 0，单独使用研报无需预留。缓存读取不占额度，失败的真实读取尝试仍占额度；不得删掉当天 fetches 来重置预算。关闭三联时应将预留设回 0。

## 配置和迁移

先按 KINDLE.md 配好 Kindle 地址与 SMTP，按 SUMMARIES.md 安装 pinned steipete/summarize 0.31.2，继续使用本机 DeepSeek/kakouai 的 AI_API_BASE、AI_API_KEY、AI_MODEL。核心环境依赖不变。

默认关闭。`READER_DATA/daily-kindle/config.json`（私有，权限 600）：

```json
{"enabled":true,"start_date":"2026-12-31","hour":7}
```

start_date 是首次发送日期，迁移既有数据时保留原值。也可使用 DAILY_KINDLE_ENABLED=1、DAILY_KINDLE_START_DATE。时间固定按 UTC+8 计算。

便携运行从 DLS_DATA_DIR/sense.sqlite3 只读取得转写原稿；旧 Mac 或分开部署设置 DAILY_KINDLE_CREATOR_DB 为 creator 引擎数据库绝对路径。缺失时明确阻塞，不能静默发一份遗漏博主内容的日报。不要复制旧用户的路径或凭据。引擎数据库、合刊数据库和缓存均为私人数据，不提交 Git。

启用合刊时，reader 会抑制 magazine.deliver 的独立自动发送，保留旧 outbox 的去重记录；关闭合刊会恢复原三联配置中的自动行为。正常部署不清空 outbox、不重启录制引擎。

## 存储、状态与恢复

daily-kindle/daily.sqlite3 保存每期冻结快照、来源收录键、运行状态；summary-drafts/ 保存受核验的总结草稿，outbox/ 使用 kindle.py 的保守 SMTP 状态机。单篇原文无截断；超过总结输入上限的条目顺延，整个 EPUB 超过 15 MB 则阻塞，不拆成多封邮件。EPUB 包含 EPUB3 与 NCX 目录，生成后核对 XML、链接目标与完整文字稿读回。

`GET /api/daily-kindle/status` 为登录保护的只读状态接口，包含日程、准备错误和 outbox 状态，不回显凭据。准备失败或 SMTP 明确拒绝后，当天每隔至少 30 分钟最多尝试三次，复用已冻结快照。accepted 仅表示 SMTP 已接受；uncertain 或发送阶段重启必须先核对 Kindle/退信，不能自动重发。连续失败超过当日重试次数须运维核查原始错误与快照；历史未发送的快照仍占用其来源收录键，不能删库来解锁或绕过不确定邮件状态。

测试运行 `python -m unittest discover -s hub/reader -p test_daily_kindle.py`。模拟 SMTP 验证单附件、一次提交、跨日补收、排除手动视频与在播场次、失败总结不占收录键、uncertain 停止重发。真实总结验收只生成私有 EPUB 预览，不发送测试邮件或创建 Flomo 笔记。
