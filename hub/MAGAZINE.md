# 三联生活周刊每日选读

网页独立栏目每天从用户授权的 IMA 期刊收藏选一篇文章，展示原创转述、讲解、可带走的思考与阅读边界。标注选读日期、原期刊与文章标题及原文作者（已知时）。旧期刊内容不会伪装成当日新闻。原文私有缓存，不通过 API 返回；不自动写 Flomo 或百度网盘。

## 新机器配置

复用 RESEARCH.md 的 IMA_CLIENT_ID、IMA_API_KEY 和 PDF 提取工具，以及新闻的 AI_API_BASE、AI_MODEL、AI_API_KEY。无需 Hermes。通过 IMA 目录工具找到当前账户有权读取的知识库与期刊文件夹 ID，然后在 READER_DATA/magazine/config.json 本地设置：

    {"enabled": true, "knowledge_base_id": "自己的知识库ID", "folder_id": "期刊根文件夹ID", "hour": 8}

默认北京时间每天 08:00 处理，机器休眠时醒来补做当天任务。共用研报每日原文读取预算（默认 6 份），不额外增加账户预算。缓存不消耗额度；失败申请计数，账户额度不足当日停止。首次启用会生成当天选读；失败可在页面查看并手动重试。

扫描期刊根目录及至多四级子目录，支持标题含“2025年第52期”的 PDF（IMA media_type=1）和 UTF-8 文字版（13）。PDF 需要可用文字层，不声称阅读图片或图表。超过 18 万字符的期刊暂不处理。分段识别候选后，再以选中文章所在的原始文字段撰写讲解；完整性不足时不发布。单轮最多尝试两份期刊。

每天从尚未讲解的一期期刊中选一篇，同一期的 PDF/TXT 不重复使用；并非按顺序覆盖一期内全部文章。原刊可在 IMA 内阅读。若收藏耗尽，页面会提示新增期刊。

## 状态与维护

READER_DATA/magazine/ 包含 magazine.sqlite3、texts/ 私有原文缓存和 config.json。每日任务与个人已读分别记录。遗留中的任务标记为中断，不重复发布当天内容。备份时与 reader 数据一起使用 SQLite backup API。任何凭据、原刊正文和数据库都不提交 Git。

API：GET /api/magazine/status、list?state=all|unread|read、item/YYYY-MM-DD、job/ID；POST read、action。沿用网页登录、回环监听与 CSRF 防护。测试：python -m unittest discover -s hub/reader -p test_magazine.py。
