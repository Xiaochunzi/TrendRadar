# 单篇发送到 Kindle

每日合刊见 [DAILY_KINDLE.md](DAILY_KINDLE.md)：用户启用后次日北京时间 07:00 将三联、营养、订阅博主与直播汇为一个分章 EPUB，取代三联独立自动邮件。普通新闻单篇按钮保持原行为。

每条新闻的“发送到 Kindle”按钮生成 EPUB：中文 AI 整理总结在前，原语言的网页提取正文在后，附原标题、来源及原链接。无全文访问能力的链接明确失败；不绕过付费墙、不用 RSS 摘要替代原文，也不声称网页提取包含全部图片和表格。该操作不改变已读状态，不自动批量发送。

三联每日选读是用户单独授权的例外：逐段保守精校后自动发送，总结在前、精校原文在后，独立 outbox 去重，沿用本地 Kindle/SMTP 配置。详见 MAGAZINE.md。测试均用 mock；用户本轮明确授权后可以对当日指定选读进行真实投递，报告只称 SMTP 接受。

## 新环境配置

便携部署填写仓库根目录 .env.hub；旧 Mac 部署复用 .env。使用其中的 EMAIL_FROM、EMAIL_PASSWORD（SMTP 授权码）、EMAIL_SMTP_SERVER、EMAIL_SMTP_PORT。只支持 465 SSL 或 587 STARTTLS，使用 SSL_CERT_FILE 或 certifi CA 包正常验证 TLS，兼容旧 Mac 的系统证书链问题。QQ 一般为 smtp.qq.com:465。不要将密码写进命令行或公共配置。

在 READER_DATA/kindle/config.json 写入私有配置，chmod 600：

```json
{"recipient":"YOUR_PERSONAL_ADDRESS@kindle.com"}
```

也可用私有环境变量 KINDLE_TO。地址必须是个人 @kindle.com 地址。不要把实际收件地址提交 Git。

在 Amazon 账户的“管理您的内容和设备 → 首选项 → 个人文档设置 → 已认可的发件人电子邮箱列表”中加入 EMAIL_FROM。Kindle 邮箱和 Amazon 当前文档规则由账户页面确认。Amazon 可能发验证邮件，需本人完成；邮箱被核准不保证每次即时入库。

运行服务后 GET /api/kindle/status 可检查配置是否齐全；它不发送邮件，也不证明 SMTP 密码有效或 Kindle 已核准发件人。功能无新增第三方 Python 依赖。

## 发送与恢复

READER_DATA/kindle/ 独立 SQLite outbox 及 EPUB 持久保存，同一文章＋收件地址只建一个任务。首次点击授权该篇发送；准备失败或服务器明确拒绝后可点击重试，复用已生成文档。SMTP DATA 前记为 sending，收到 250 后才记 accepted；网页“已提交 Kindle”仅表示 SMTP 接受，随后仍可能退信或被 Amazon 拒绝。

连接在 DATA 阶段中断或 sending 时重启，记 uncertain、停止重复发送。先查看 Kindle 和邮箱退信；只有确认未收到后，运维才可把指定任务改为 error 以允许再次点击。不要清空数据库来重发，也不能仅凭 Message-ID 认定服务器会去重。没有定时重发任务。

测试使用模拟 SMTP，不向真实 Kindle 发测试邮件。正式验收可由用户在网页选择一篇点击，随后查看 Kindle/验证邮件。
