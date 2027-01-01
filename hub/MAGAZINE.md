# 三联生活周刊每日选读

开启 [每日 Kindle 合刊](DAILY_KINDLE.md) 后，本栏目停止独立自动邮件，精校原文与总结归入次日 07:00 的合刊，旧发送回执仍用于去重。下述单篇自动行为仅适用于未启用合刊的部署。

网页独立栏目每天从用户授权的 IMA 期刊收藏选一篇文章，先逐段做全文保守精校，再生成 AI 总结与讲解。登录后的文章页面显示总结和完整精校原文，标注选读日期、原期刊、原题与已知作者。旧期刊不会伪装成当日新闻。不自动写 Flomo 或百度网盘；总结和原文下方分别提供“存到 Flomo”按钮，点击保存对应内容。

Flomo 沿用研报的本地 MCP 归档桥接和已有 Resources/trendradar 标签，不另设凭据。原文全文保存，按 3800 字符分段以满足单条长度限制，每段包含标题、期号、选读日期、IMA 资料 ID 和已配置的网页阅读链接。Markdown 标题转换为加粗。总结和原文分开记录；首次点击冻结内容，后续重试复用同一份分段与归档编号，已保存部分不重发。桥接服务对 uncertain 仅查找、核验既有归档，不盲目重复创建。状态写入 magazine.sqlite3 的 flomo_parts，重启保留。测试使用 mock Flomo，不因部署功能自动创建真实笔记。保存不改变已读状态。

每篇默认自动发送至本机已配置的个人 Kindle：AI 总结在前、精校原文在后。用户已授权三联每日自动发送；其他新闻仍需点击。SMTP 接受仅表示邮件服务器已接受，不代表 Kindle 已入库。准备失败/明确拒绝可在文章末尾点击重试；uncertain 必须先核对 Kindle 和退信，不自动重发。

## 新机器配置

复用 RESEARCH.md 的 IMA_CLIENT_ID、IMA_API_KEY 和 PDF 提取工具，以及新闻的 AI_API_BASE、AI_MODEL、AI_API_KEY。无需 Hermes。通过 IMA 目录工具找到当前账户有权读取的知识库与期刊文件夹 ID，然后在 READER_DATA/magazine/config.json 本地设置：

    {"enabled": true, "knowledge_base_id": "自己的知识库ID", "folder_id": "期刊根文件夹ID", "hour": 8, "auto_kindle": true}

默认北京时间每天 08:00 处理，机器休眠时醒来补做当天任务。共用研报每日原文读取预算（默认 30 份，可配置 0–100），该预算为阅见本地设置，不代表官方额度。两栏同时启用可预留 2 次给三联，详见 RESEARCH.md 和 DAILY_KINDLE.md。缓存不消耗额度；失败申请计数，账户额度不足当日停止。首次启用会生成当天选读；失败可在页面查看并手动重试。

扫描期刊根目录及至多四级子目录，识别标题含“2025年第52期”的 PDF（IMA media_type=1）和 UTF-8 文字版（13）。当前完整原文流程只发布具有明确 Markdown 文章标题边界的文字版；PDF 保留为待结构核验，不再用截取片段冒充完整文章。文字层不含原刊图片和图表。超过 18 万字符的期刊、超过 22000 字符的文章暂不处理，不截断。单轮最多尝试两份期刊。

每天从尚未讲解的一期期刊中选一篇，同一期的 PDF/TXT 不重复使用；并非按顺序覆盖一期内全部文章。若收藏耗尽，页面会提示新增期刊。开启前已有当天文章时，点击“重试今日选读”或调用 action 会原题定位、补充精校原文并重新总结，保留 read_at 和文章日期，不替换为别篇。

## 全文保守精校

proofread.py 实现用户的 kindle-book-proofreading Skill 规则，不依赖 Hermes 程序。仅使用用户授权的 IMA 文字和现有 AI 配置，不另行下载刊物补文。保留 original.txt、稳定 pid 与字符偏移的 paras_source.json；每批最多 100 段、通常不超过 2200 字符，依序完整提交模型审阅，保存 edits、flags 与 coverage。模型必须逐 pid 回报 reviewed；覆盖恰好一次、源哈希一致、old 段内唯一、ctx 包含旧文、替换无重叠、疑点引文存在，全部通过才发布。疑点保留原文，不猜改专名、年份或作者事实，不润色句式。模型审阅覆盖不等于原文无误；不是权威版本对校。

每批成功后立即落盘；失败保留检查点，重试时验证源哈希并复用已经完成的批次。输出 proofread.txt、changes.json、flags.json、validation.json 和真实源标题 chapter_map.json。EPUB 由 magazine_book.py 构建，校验 ZIP、XML、spine/nav/NCX、真实标题锚点和正文逐段读回，不以批次名充目录。源文没有可确认的细分标题时不凭空补目录。尚未在 Kindle 真机验证显示，不承诺原刊排版、图片或图表复现。

Kindle 使用 KINDLE.md 的本地收件地址与 SMTP 凭据，三联单独使用 magazine/kindle/ outbox，按选读日期与收件人去重。首次发布后排队；进程在发布与入队之间退出时 tick 补入队；已接受或结果不确定永不自动重发。将 auto_kindle 设为 false 可停止后续入队，不取消已在发送中的邮件。不得删除 outbox 以强制重发。

## 状态与维护

### Summarize 试验总结引擎

在支持 Node.js 24+ 的环境中，独立目录执行 `npm install --ignore-scripts --save-exact @steipete/summarize@0.31.2`。把安装后可执行文件的绝对路径设为 `MAGAZINE_SUMMARIZE_BIN`；Mac 默认路径为 `~/Applications/yuejian-tools/summarize/node_modules/.bin/summarize`。本机 magazine/config.json 设置 `summary_engine: "summarize"` 启用，改回 `legacy` 恢复旧流程。第三方项目为 MIT，来源 https://github.com/steipete/summarize 。

magazine_summary.py 将完整精校正文通过 stdin 传给实际 CLI，使用其内置总结提示、中文输出和 6000 字符目标，复用 AI_API_BASE/AI_API_KEY/AI_MODEL 的 OpenAI 兼容接口，不自动切换其他提供商。隔离临时 HOME、关闭第三方缓存及 CLI 回退；私有草稿存于 summarize-drafts，失败重试复用草稿但重新核验。AI 独立核对原文中的人物、数字、年份、因果与观点；不通过则停止发布，不静默回退。AI 核验并非人工事实核查。网页标注试验引擎，旧版简短总结折叠保留用于对比。历史已经 accepted/uncertain 的 Kindle 投递不会因为总结替换而重发；Flomo 已冻结的内容也不覆盖。

READER_DATA/magazine/ 包含 magazine.sqlite3、texts/ 源刊缓存、proofreading/ 校对检查点、kindle/ outbox 和 config.json。均为私人数据，不提交 Git；原文只经已有登录保护的 item API 提供。每日任务与个人已读分别记录，迁移使用 SQLite backup API，并复制整个数据目录，尤其保留 Kindle 去重数据库和检查点。初始化会添加兼容字段，不删除旧记录。精校/发送过程中先等队列空闲再重启，避免中断模型批次与 SMTP。

API：GET /api/magazine/status、list?state=all|unread|read、item/YYYY-MM-DD、job/ID；POST read、action、kindle（仅 error 可重试）。沿用网页登录、回环监听与 CSRF 防护。测试：python -m unittest discover -s hub/reader -p test_magazine.py。
