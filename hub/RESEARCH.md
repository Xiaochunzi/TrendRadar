# IMA 研报阅读与自动日报

阅见的“研报阅读”独立于每日三次的新闻批次。默认每天北京时间 07:00 检查指定 IMA 目录，选择不晚于当天的最新日期文件夹，完整分页列出报告。AI 分析、原文缓存、个人已读、Flomo 保存分别记录，互不代替。

## 新环境

先按 DEPLOYMENT.md 安装核心环境。新闻、研报共用 AI_API_BASE / AI_MODEL / AI_API_KEY；无需安装或启动 Hermes。研报正文通过 IMA 官方 get_media_info 返回的授权 PDF 下载地址读取，不能借此读取 IMA 拒绝访问的文件。

在本机 `.env.hub` 填入 `IMA_CLIENT_ID`、`IMA_API_KEY`；也可复用 `~/.config/ima/client_id` 与 `api_key`。凭据由 IMA 提供，禁止提交 Git。将 `IMA_KNOWLEDGE_BASE_ID` 和 `IMA_REPORT_ROOT` 设置为当前账户有权限访问的知识库和报告根文件夹 ID。模板中的 ID 是原部署使用的共享库，不能保证其他账户可访问。

设置 `IMA_ENABLED=1` 后重启阅读服务；先不开启时可以接入历史缓存。macOS 需要 Xcode Command Line Tools 的 Swift/PDFKit，首次提取可能稍慢；Linux 安装 `poppler-utils`，使用 `pdftotext`。Windows 可安装相同命令行工具，建议 WSL2。不要关闭 TLS 校验。图片或扫描 PDF 可能没有足够文字层，本功能不声称识别图表、也不带 OCR。

可选 `READER_PUBLIC_URL=https://你自己的访问地址` 用于 Flomo 内的稳定阅读链接。文件的授权下载 URL 有时效，不能保存为“永久原文链接”；Flomo 保留 IMA 标题、资料 ID、报告日期和阅见正文入口，原 PDF 在 IMA 内核对。

## 本机配置与数据

文件位于 `READER_DATA/research/`，便携部署通常为 `local/hub/reader/research/`：

- `reports.sqlite3`：目录、分析及证据、个人已读、日报、任务和每日额度台账。
- `texts/`：正文缓存，使用资料 ID 的哈希命名，不使用来自文档的任意路径。
- `config.json`：可选配置，覆盖环境变量中的研报默认值。

示例 config.json（非密钥配置）：

```json
{
  "enabled": true,
  "hour": 7,
  "daily_fetch_limit": 30,
  "magazine_reserved_reads": 2,
  "analysis_reports_per_run": 6,
  "knowledge_base_id": "自己有权限的知识库ID",
  "report_root": "报告根文件夹ID",
  "reader_url": "https://自己的访问域名"
}
```

默认每日最多申请 30 份未缓存原文，手工读取与定时任务共用台账；可配置 0–100。这是阅见的本地用量预算，不是 IMA 官方额度。已有 config.json 中的显式值优先，升级不会覆盖它。失败申请也计入，缓存正文不消耗额度。IMA 的账户额度可能被其他客户端使用，本地预算并非账户剩余额度。研报与三联在同一 reader 进程共用串行 API 队列，请求起点至少间隔 2 秒；HTTP 429 按 Retry-After（至少 60 秒）冷却，频率限制消息至少冷却 60 秒，不立即重试，也不误写成全天额度耗尽。官方明确额度错误仍按现有台账当日停止。此队列不协调其他应用或其他进程的调用。每天自动扫描一次；错误可在网页查看，恢复网络或授权后可手动检查。机器休眠时不运行，醒来且当天尚未检查时补做。

没有新增资料 ID 时不会再生成同一份日报；同一目录补传资料会产生新的增量分析，原报告读过的状态保持。报告分类覆盖智能驾驶、汽车、芯片、AI，以及其他行业。选文先覆盖不同领域，再填到本轮最多六份；证据不足不凑深读主题。

AI 逐段读取全文文字层，保留事实、预测、单位口径与风险，再生成报告分析和两部分日报。引用必须逐字匹配源文字；给出的 PDF 页序也必须与页内文字匹配。历史正文没有页标时明确写“页码未核验”。超过 24 万字符的文件不会被截断后冒充完整深读。最终文字依然需要人的判断，引用匹配不等于独立事实核验。

Flomo 由用户点击保存；不自动发 QQ 或 Flomo。研报使用已有归档引擎的 MCP 接口，以 IMA 资料 ID 构造稳定去重键。发送结果不明时，重试走原有核验流程，不创建另一条新笔记。

## 从旧 Hermes 流程迁移

1. 保持旧任务运行，把 `IMA_LEGACY_RUNS` 指向旧 `ima_auto_radar/runs`。也可在 config.json 配置 `legacy_runs`。首次只读导入完整 inventory、成功提取的正文和 brief*.md；不发布 draft/editorial/evidence 文件为日报。历史日报是旧产物，不代表送达回执已确认。
2. 阅读 `runs` 同级的 `state/reviewed.json`，只迁移 AI 审阅状态，不把它当作个人已读。所有历史源文件均不修改或删除。
3. 新自动任务保持 disabled，先验证正文、历史日报、引用、手机网页与独立数据环境的真实 AI 生成。不为验收向 Flomo 写笔记。
4. 确认新流程可用并且旧任务空闲后，用 Hermes 的定时任务管理命令暂停指定旧任务；保留任务本身以便恢复。随后开启新配置，检查当天扫描和下一次每日运行安排，避免两套采集消耗同一账户额度。
5. 验收后可以移除 legacy_runs 配置，阅见自己保留的历史资料仍可使用。新环境只需要迁移 research 数据目录、提供自己的授权与 PDF 工具。

`python3 -m hub backup` 使用 SQLite backup API 备份包括 research 在内的数据库，同时带上正文缓存；输出包含私人资料，只能放在仓库之外。恢复前停服务，按 MIGRATION.md 合并 reader/research。密钥另行配置，不在备份中分发。
