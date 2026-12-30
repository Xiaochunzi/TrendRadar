# 来源与许可

- 仓库上游：sansan0/TrendRadar。上游文件与 LICENSE 保留；`hub/` 是本 fork 的扩展。
- `hub/creators/src/douyin_live_sense` 与媒体适配器来自用户原 Douyin Live Sense 项目，保留 `hub/creators/LICENSE`（MIT）及作者声明。
- 抖音抓取依赖 `Xiaochunzi/douyin_crawl` 的固定提交；安装时获取，不将个人 Cookie 或第三方服务凭据一起复制，遵循其许可证与平台使用条件。
- FunASR、PyTorch、streamget、yt-dlp、FFmpeg 与其他运行库保持各自许可证。仓库只提供版本声明和必要的小范围加载补丁，不分发模型权重或整套第三方二进制。
- Tailscale 是可选外部组件，由其官方渠道安装；本仓库不包含其客户端二进制、账户登录状态、设备私钥或服务端实现。
- 文章总结调用 steipete/summarize（MIT），npm 固定 @steipete/summarize@0.31.2；不复制其整套依赖进仓库。安装、模型配置与回滚见 SUMMARIES.md。适配器为本项目代码，第三方模型调用使用用户本机提供商配置。
- 营养阅读的编辑规则参照用户原 nutrition-paper-brief Skill（MIT / Nous Research）和已授权的定时任务要求重写；公开仓库不含历史营养笔记或第三方论文全文。论文仅在用户本地通过官方开放获取接口读取与缓存，保留 DOI 和来源。
