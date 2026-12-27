# 中文听报存百度网盘

网页“听报网盘”管理音频生成、上传回执、文字稿和本机授权配置，本版不提供网页播放器或公开分享链接。新闻列表“摘要存网盘”按需生成；研报日报、营养文章也可以转为口播。单篇新闻读取已提取正文的中文总结，不把标题或 RSS 摘要冒充全文。

本期新闻听报从固定采集期次的未读文章中，每个领域选取最新最多三条，最多十二条。为每条取得正文总结后，再缩写成中文口播段落；正文不可读时跳过，文字稿列出未收录的项目和原因。每期先按领域平衡选取，不声称覆盖全部新闻，也不声称完成所有跨媒体事件去重。一个期次只生成一次，听报不随个人后续已读操作变化。已读状态不因生成或上传改变。

## 依赖与配置

1. 核心环境运行 `python3 -m hub setup --audio` 安装固定版本 Edge TTS；另安装 FFmpeg（包含 ffprobe）用于核验时长。Edge TTS 会把口播文字发给 Microsoft 在线语音服务，需要外网；它不是 DeepSeek 发声。DeepSeek / KakouAI 负责总结与口播改写。使用普通话 Xiaoxiao 声音，无背景音乐。
2. 百度上传程序是独立外部依赖，不随仓库捆绑。原 Mac 已安装 `~/.hermes/integrations/baidu-netdisk/`：包含 `bridge.py`、`credentials.json`、私有 `.venv/bin/python` 和上传 SDK。新环境需先在百度网盘开放平台按当前官方流程安装、授权自己的上传程序；可用 `BAIDU_NETDISK_HOME` 指定兼容目录。不能从 Git 恢复授权。现有个人体验 client ID 不保证长期有效，不作为新部署的永久生产凭据。
3. 默认关闭。开启时在 `READER_DATA/audio/config.json` 写入自己的配置：

```json
{"enabled":true,"auto_batch":true,"start_batch_id":123,"voice":"zh-CN-XiaoxiaoNeural","remote_root":"/来自：mcp_server/阅见听报"}
```

`start_batch_id` 从 `reader.sqlite3` 的 `news_batches` 表获取，填当前期次 ID 就从本期起处理；填下一期 ID 就从下期起。首次启用不要填 0 导致自动处理整个历史。`auto_batch=false` 保留单篇与手动本期入口。文件配置覆盖 `AUDIO_ENABLED`，后台每分钟检查新期次。新闻采集仍按原六小时周期，电脑休眠或网络不可用时不保证准点。

## 授权恢复

现有百度接口 `errno=-6` 表示未登录，不能仅凭这一项断言凭据过期。授权入口默认沿用原安装包 README 的个人体验应用。网页登录后打开“听报网盘 → 百度网盘授权配置”，访问百度官方 OAuth 页面，确认应用和授权范围；将返回结果网址中的 `access_token` 填入密码输入框。服务用官方 uinfo 接口校验成功后才原子更新本机 `credentials.json`（0600），不返回 token，也不修改 Hermes 其他设置。失败保留原文件。

无需将 token 贴进聊天或仓库，不要在命令行参数中携带 token。若百度拒绝现有体验应用，先申请自己的开放平台应用，配置 `audio.js` 中的公开授权入口；不要向非官方页面提供百度密码。

新授权保存后自动核验待上传任务。部署时可设置 `enable_auto_after_auth=true`，仅在首次成功授权后开启 `auto_batch` 并清除此标志；否则保留原来的自动期次开关。续期后已有音频不重新调用 TTS。

## 文件与恢复

网盘目录默认 `/来自：mcp_server/阅见听报/YYYY-MM-DD/`，MP3 和同名 TXT 一起保存。TXT 含口播稿、来源链接和遗漏说明。文件名含日期、标题及文字/声音指纹，避免普通同名冲突。

本机 `READER_DATA/audio/` 保存 SQLite 任务队列、文字、来源、生成声音、音频及本地 SHA-256 manifest。生成后先存本机，再上传；先完整分页检查远端同名文件，已有且路径/大小一致时核验复用，不盲目重传。不一致时停止，不覆盖旧文件。音频和文字稿分别记录上传回执，两者都核对后才显示“已存网盘”。远端只核对路径与字节大小，本地 SHA-256 不冒充远端内容哈希核验。

网络中断或授权失败保留音频。后台每两小时最多补传一次，至多四次；也可点击“继续／核验上传”。服务重启时，已有文件进入待核验，没有完成音频的任务显示中断，人工继续。损坏或丢失文件停止上传，不悄悄重建或覆盖。

`python3 -m hub backup --output /private/path/backup.tar.gz` 递归备份嵌套 SQLite 和音频文件。备份含私人文章和音频，妥善保存；授权凭据不在本仓库或音频目录，不自动上传私人配置。

验证接口：`GET /api/audio/status`、`GET /api/audio/script/任务ID`；生成／继续为受保护的 `POST /api/audio/queue`，参数 kind（article/batch/nutrition/research）、key（内容ID）、可选 retry。授权为 `POST /api/audio/authorize`。公网必须经过原密码网关；禁止直接暴露 reader 端口。
