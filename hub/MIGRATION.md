# 迁移已有的阅见数据

代码克隆不会带上个人阅读记录、博主订阅、模型、Cookie、AI 密钥、Flomo 授权和 Tailscale 设备身份。它们不能放进公共 GitHub 仓库。迁移分为安装程序、搬运私人状态、重新授权三个步骤。

## 原有 Mac 的对应关系

旧部署（本次整理前）把代码放在 `~/Applications/TrendRadar/local/reader`、`local/creator-engine`，数据在：

- 阅读数据：`~/Applications/TrendRadar/local/reader/data/reader.sqlite3`。
- 博主、作品、视频归档进度、直播历史与 Flomo 写入状态：`~/Library/Application Support/douyin-live-sense/sense.sqlite3` 及该目录的文字稿文件。
- 采集历史：TrendRadar `output/rss`、`output/news`；批次完成标记是 `local/collection-complete.json`。
- 模型：原视频数据目录的 `models/`（包含 manifest 和哈希）。
- 旧运行时：`~/douyin-live-sense/.venv`、`.media-venv`、`.media-bin` 与 `~/douyin-live-sense-support/`。

新代码不再强依赖这些路径；确需复用时在 `settings.json` 显式设置。不要删除旧目录来“完成整合”。

## 搬到一台新机器

1. 在目标机器完成 README 的环境安装，但先不启动采集、自动归档或公网。
2. 在旧机器确认队列空闲，暂停后台服务，备份数据库。推荐使用 SQLite 的 `Connection.backup()`；不能只复制正在写入的 `.sqlite3` 而忽略 WAL。
3. 若旧机器已使用新启动器，执行 `python3 -m hub backup --output /仓库外的安全目录/阅见-private.tar.gz`。备份包含一致性数据库快照和已生成文字稿，不含 Cookie、密钥、模型和待处理音频。数据本身是私人的，备份也不能上传 GitHub。
4. 手动检查备份成员，只解压自己生成的可信备份。将 `state/reader/` 放到新机器 `local/hub/reader/`，`state/creators/` 放到 `local/hub/creators/`，按需复制 `config/` 的非敏感配置。不要覆盖目标机器的 `settings.json` 路径及端口。
5. 将旧 `output/rss`、`output/news` 和 `local/collection-complete.json` 安全搬到对应位置，保留采集游标与批次关系。若不搬采集历史，已有阅读数据库仍可阅读；后续会从新采集的数据继续。
6. 模型目录可单独安全复制并核验 manifest，也可执行 `prepare-models` 重新下载。尚未转写的历史场次需要另搬其音频文件，或接受它们无法继续转写的明确状态；备份命令不会自动带走大体积媒体。
7. 在目标机器重新填写 `.env.hub`、Flomo 授权和 Cookie；重新授权 Tailscale，创建新的网页访问密码。不要复制 tailscaled.state、证书私钥或原来的公网登录会话。
8. `doctor` 后启动 `run --no-collect`；核对订阅数、阅读状态、已保存归档数和暂停的直播。相同已归档视频应复用任务，不重新创建 Flomo 笔记。核对完成后再恢复自动采集与归档。

## 原 Mac 原地接管

不要在仍运行的旧部署上直接启用 `install-service`。新源码可以先在独立目录与独立数据中验收。

若决定正式切换：备份；等待归档/转写空闲；停旧 `cc.trendradar.web`、`cc.trendradar.creators`、`cc.trendradar.collect`；用新设置复用原 reader_data / creator_data，并选择安装的新运行时或显式 creator_python；再启动 `cc.yuejian.hub`。保留原公网 gateway/tailscaled 时检查它仍转发到正确端口，避免重复创建入口。

原系统的 8787 独立入口已停用，不应因迁移又启动。回退时先停新服务，再恢复旧服务，不同时运行两套数据库写入者。

本次 GitHub 整理不会自动切换原 Mac 的生产服务；生产网页、凭据和私人数据保持在原位置。

IMA 研报后续作为独立模块加入原阅读服务；其数据库、正文、已读和 AI 状态在 reader/research 下。迁移方法见 RESEARCH.md。原 Hermes 的日报定时任务接管后只暂停，不删除；不要因迁移其他模块而恢复它，避免两套自动取数。

营养阅读的新增数据在 reader/nutrition 下，包括 nutrition.sqlite3、papers 正文与证据缓存及仅用于排重的 topic-history.json。旧营养笔记不迁入，不补历史编号；在新机设置明确 start_date 后再开启，避免迁移当天重复出刊。原指定营养任务接管后同样只暂停；恢复旧任务前先关闭新营养自动更新。见 NUTRITION.md。

听报迁移需保留 reader/audio 的数据库、音频及文字稿；百度授权在新机单独配置，见 [AUDIO.md](AUDIO.md)。
