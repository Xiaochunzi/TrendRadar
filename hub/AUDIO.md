# 中文朗读稿与音频

当前默认生成中文朗读稿 TXT 和 MP3，并在后台一起保存百度网盘。网页每条新闻提供“生成朗读稿”按钮；不添加独立网盘入口、面板或音频横幅。重复点击复用同一任务，关页面不终止后台处理，不改变已读状态。两个文件都核验后才显示已保存。

## 内容与调度

单篇基于提取到的正文生成中文摘要，保留来源链接。本期随每天北京时间 07:00、13:00、19:00 成功采集更新，每领域最多三条未读新闻、最多十二条。正文不可读时跳过并记录原因，不用 RSS 摘要冒充全文。研报和营养阅读保留内部归档适配。总结和口语整理复用既有 DeepSeek/KakouAI。

## 安装与配置

运行 `python3 -m hub setup --audio` 安装核心环境与 `hub/requirements-audio.txt`（edge-tts 7.4.3、imageio-ffmpeg 0.6.0）。系统还需 ffprobe，例如 macOS 用 Homebrew 安装 ffmpeg。合成优先使用 imageio-ffmpeg 的完整编码器，可用 TTS_FFMPEG 指定。Mac 12 的系统精简版 FFmpeg 可能没有 libmp3lame。

默认关闭；启用文件 `READER_DATA/audio/config.json`，权限 600：

```json
{"enabled":true,"auto_batch":true,"start_batch_id":123,"output_format":"audio_text","provider":"edge","voice":"zh-CN-XiaoxiaoNeural","rate":"-5%","pitch":"+0Hz","speed":1.0,"pause_ms":350,"remote_root":"/来自：mcp_server/阅见听报"}
```

`start_batch_id` 从 reader.sqlite3 的 news_batches 表取本期或下一期，不用 0 补全部历史。auto_batch=false 暂停自动期次。output_format=text 可只出文字；当前用户选择 audio_text。每分钟检查新期次，休眠或离线不保证准点。

## 声音选择

默认 Edge Xiaoxiao 女声，语速 -5%，按句分段、段间停顿 350ms，统一响度后编码 96k MP3。edge-tts 是开源客户端，调用 Microsoft 在线语音服务；待朗读文字会发往该服务，语音模型并非本地开源模型。服务可用性依赖网络和提供方。源码：https://github.com/rany2/edge-tts

可选本地 CPU Kokoro：独立 Python 3.11 环境安装 sherpa-onnx==2.0.4、soundfile，配置 TTS_KOKORO_HOME。该目录包含 .venv/bin/python 和 kokoro-int8-multi-lang-v1_1/。下载官方完整模型包，不替换已有 ASR 环境：

https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/kokoro-int8-multi-lang-v1_1.tar.bz2

已验收包 SHA-256：6ea79a9e7384721688b715d0fd4075a057559ca98e82b17760ead993918c777c。校验一致再解压。保留模型包的 LICENSE 和依赖许可；Kokoro 模型 Apache 2.0，sherpa-onnx、espeak 依赖各有许可。配置 provider=kokoro、voice=zf_001、speed=0.97；由 kokoro_tts.py CPU worker 调用，不会悄悄换在线服务。旧 Intel Mac 实测首次 67.33 秒生成 30.24 秒试听，不是实时速度。

官方声音映射：https://k2-fsa.github.io/sherpa/onnx/tts/all/Chinese-English/kokoro-multi-lang-v1_1.html

原版 kokoro-onnx 当前依赖在 macOS 12 上不兼容，因此本机使用 sherpa-onnx，不能伪造平台标签强装。

百度上传是独立依赖：默认 ~/.hermes/integrations/baidu-netdisk/，包含 bridge.py、credentials.json、.venv/bin/python 和上传 SDK。BAIDU_NETDISK_HOME 可覆盖。新机器需要安装和授权兼容上传程序，不能从 Git 恢复凭据。

## 授权恢复

`errno=-6` 表示未登录，不能单凭这一项断言过期。使用本机原百度上传程序 README 中的官方 OAuth 入口确认应用和权限，或为新环境配置自己的网盘开放平台应用。凭据只保存在本机，不发送到聊天、命令行参数或仓库。

如需更换授权，在仓库根目录、核心环境中通过交互式隐藏输入完成校验：

```python
from getpass import getpass
from hub.reader.audio_store import BaiduStore
BaiduStore().authorize(getpass('Baidu access_token: '))
```

服务用官方 uinfo 接口验证成功后原子替换凭据，失败保留原文件。网页不提供授权表单；运维可用受保护的内部接口核验队列。

## 文件与恢复

默认云目录为 /来自：mcp_server/阅见听报/YYYY-MM-DD/。本机 READER_DATA/audio/ 保存 SQLite、文稿、来源、TXT、MP3 和 manifest。音频文件名带声音配置指纹；语音选项在排队时快照，已有任务不受后改配置影响。

先保存并核验 TXT，再合成和核验 MP3。旧已完成 TXT 缺音频时，点击或后台续传可复用原文稿补音频，不再次 AI 整理。旧 MP3/TXT 不删除、不覆盖。按句缓存合成分段，上传失败复用本地完整音频；先完整分页查云目录，同名同大小复用，不同大小停止。远端核验是路径和字节大小，本地 SHA-256 不能声称是远端哈希。失败保留进度，每两小时补传、最多四次，运维可继续重试。
