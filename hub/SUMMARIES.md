# 统一文章总结

新闻、三联和 IMA 研报的最终分析/日报整理使用 `steipete/summarize` 0.31.2，统一适配器为 `reader/summary_engine.py`，MIT 上游：https://github.com/steipete/summarize 。模型继续使用本机 AI_API_BASE、AI_API_KEY、AI_MODEL。全文或笔记会发给已配置模型服务商，产生其正常调用费用。

## 安装与配置

需要 Node.js 24+ 和 npm。在 macOS/Linux 执行：

```sh
mkdir -p ~/Applications/yuejian-tools/summarize
cd ~/Applications/yuejian-tools/summarize
npm install --ignore-scripts --save-exact @steipete/summarize@0.31.2
./node_modules/.bin/summarize --version
```

其他目录安装时，在 `.env.hub` 设置 `SUMMARIZE_BIN` 为可执行文件的绝对路径。确保启动服务的 PATH 可以找到 Node。不要把多个命令拼入 SUMMARIZE_BIN。`python3 -m hub doctor` 会检查工具版本。没有工具或模型配置时相关总结明确失败，不用标题或 RSS 摘要冒充正文。

新闻默认为 Summarize；`NEWS_SUMMARY_ENGINE=legacy` 可回滚到原实现。三联 `magazine/config.json` 中 `summary_engine` 保持单独开关。研报 `research/config.json` 中 `summary_engine` 默认 `summarize`，设 `legacy` 可恢复旧的最终写作阶段。这不会关闭研报取证或营养核验。

## 流程与数据

- 新闻：网页提取成功后的完整结构版正文 → Summarize 内置提示词、中文、3000 字符目标 → AI 原文核验 → 缓存。同一份缓存用于网页、Flomo、Kindle、单篇朗读稿；批量听报仍有单独的口播压缩。不会为各出口分别生成不同摘要。
- 三联：全文保守精校 → Summarize 内置提示词、6000 字符目标 → 原文核验。原版短总结对照、Kindle 和 Flomo 去重沿用 MAGAZINE.md。
- 研报：逐段阅读、逐字引文匹配、实际页序核对均保留；只有最终分析和日报编辑调用 Summarize，使用研报专门提示词，区分事实/预测/观点，标注未读目录和未核验页码，不提供投资买卖建议。总结核验依据的是已取证笔记及引用，不能视为外部事实独立核查。
- 当前 DeepSeek 的研报 CLI 调用设置 `--thinking none`，避免耗尽输出预算却不返回分析正文；独立核验使用 JSON 输出并关闭 DeepSeek thinking。三联和普通新闻仍使用原来的内置总结提示词。
- 营养论文仍使用现有证据门槛、适用性、专业写作及独立审核；博主完整转写整理、翻译和精校不变。

长于 22000 字符的输入按最多 20000 字符逐段处理，每段总结分别核验，再按顺序合成并核验；记录源哈希和分段覆盖。超过 240000 字符或笔记超过合成上限时明确停止，不截断发布。字符目标不是强制字数；新闻/单份研报输出最多3800字符，以兼容 Flomo。核验失败不保存正式结果、不标已读、不触发外部归档。

新闻 `summary_metadata`、报告 `summary_metadata` 和日报 coverage 记录引擎、版本、源哈希与核验结果。`summary-drafts/` 是私人草稿与失败诊断，不提交 Git。CLI 使用隔离 HOME、显式模型、临时配置，关闭第三方内置缓存与其他提供商/CLI 回退。失败诊断存本机且隐藏密钥，不把工具 stderr 直接返回网页。

已有历史总结继续使用，不启动批量重算，不覆盖已经归档的 Flomo，不重新发送 accepted/uncertain Kindle 邮件。只有新生成的总结采用统一流程。验收使用隔离 SQLite 副本和真实模型调用，外部写入用 mock。
