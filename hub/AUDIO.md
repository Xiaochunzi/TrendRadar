# 听报文稿存百度网盘

用户选择百度网盘自身的朗读功能。阅见现在只生成 UTF-8 TXT，不再调用 TTS、不生成或上传新的 MP3。历史 MP3 和文字稿保留，不删除、不重新上传。

网页只保留阅读功能，不显示网盘入口、按钮、状态或音频提示。文稿整理、上传、重试和核验均在后台处理；内部接口保留单篇正文摘要、本期新闻听报、研报日报和营养文章归档能力。文字保留标题、正文摘要、来源链接和遗漏清单。总结与口语化改写仍复用 DeepSeek / KakouAI，不把标题或 RSS 摘要冒充全文。

## 六小时听报

随原六小时新闻采集周期更新，每个领域选取最新最多三条未读新闻，最多十二条。正文不可读时跳过，文字稿列出未纳入项和原因，不声称覆盖所有新闻或完成全部跨媒体事件去重。一个固定期次只整理一次，后续个人已读状态不改变已经生成的文稿；生成和上传都不修改已读状态。

## 依赖与配置

文本模式使用正常核心环境，无需 Edge TTS、FFmpeg 或 ffprobe。旧 `setup --audio` 保留兼容，等同安装核心环境。

百度上传程序是独立依赖，不随仓库捆绑。原 Mac 位于 `~/.hermes/integrations/baidu-netdisk/`，包含 `bridge.py`、`credentials.json`、私有 `.venv/bin/python` 和上传 SDK；用 `BAIDU_NETDISK_HOME` 可覆盖目录。新环境需按百度网盘开放平台当前官方流程安装、授权兼容的本地上传程序，不能从 Git 恢复授权；现有个人体验 client ID 不保证长期有效。

默认关闭；启用文件 `READER_DATA/audio/config.json`：

```json
{"enabled":true,"auto_batch":true,"start_batch_id":123,"remote_root":"/来自：mcp_server/阅见听报"}
```

`start_batch_id` 来自 `reader.sqlite3` 的 `news_batches` 表。填当前期次 ID 从本期起，填下一期 ID 从下期起；首次不要填 0 自动补整个历史。`auto_batch=false` 暂停自动期次，运维仍可调用受保护的后台接口。文件配置覆盖 `AUDIO_ENABLED`，后台每分钟检查新期次，休眠或断网时不保证准点。旧 voice 字段仅兼容历史文件名指纹，不再触发合成。状态 API 的 `output_format=text` 表示只出文字。

## 授权恢复

`errno=-6` 表示未登录，不能单凭这一项断言过期。使用本机原百度上传程序 README 中的官方 OAuth 入口确认应用和权限，或为新环境配置自己的网盘开放平台应用。凭据只保存在本机，不发送到聊天、命令行参数或仓库。

如需更换授权，在仓库根目录、核心环境中通过交互式隐藏输入完成校验：

```python
from getpass import getpass
from hub.reader.audio_store import BaiduStore
BaiduStore().authorize(getpass('Baidu access_token: '))
```

服务用官方 uinfo 接口验证成功后原子替换凭据，失败保留原文件。网页不提供授权表单；运维可用受保护的内部接口核验队列。

## 文件、核验与恢复

默认网盘目录 `/来自：mcp_server/阅见听报/YYYY-MM-DD/`，文件名含日期、标题和文稿指纹。本机 `READER_DATA/audio/` 保存 SQLite 队列、正文、来源、TXT 文件和 SHA-256 manifest。

先落盘再上传；先完整分页检查云端同名文件，路径/大小一致时核验复用，不盲目重传，同名大小不同则停止、不覆盖。远端只核对路径和字节大小，本地 SHA-256 不冒充远端哈希核验。网络或授权失败保留文稿，后台每两小时最多补传一次、至多四次，也可由运维继续核验。重启保留任务；损坏或丢失文件停止上传。

历史已完成 MP3 任务保留原回执，后台回执保留配套 TXT。旧未完成 MP3 任务继续时仅迁移成同名 TXT 上传，原文件保留。

`python3 -m hub backup --output /private/path/backup.tar.gz` 递归备份嵌套 SQLite 和私人文件，妥善保管；百度凭据不在文稿目录或仓库，不自动上传私人配置。

接口保留兼容：`GET /api/audio/status`、`GET /api/audio/script/任务ID`；`POST /api/audio/queue` 参数 kind（article/batch/nutrition/research）、key 和可选 retry；授权为 `POST /api/audio/authorize`。所有写操作沿用 CSRF 与密码网关，禁止直接暴露 reader 端口。

页面不显示网盘或音频相关控件；后台六小时自动整理保持原配置。
