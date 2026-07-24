# AstrBot RedFox 多平台热榜推送

通过 RedFoxHub API 按关键词搜索作品，按点赞量从高到低选出第一条未发送作品，下载作品媒体后主动推送到 QQ。

[![Test](https://github.com/BobiCola/astrbot_plugin_redfox_push/actions/workflows/test.yml/badge.svg)](https://github.com/BobiCola/astrbot_plugin_redfox_push/actions/workflows/test.yml)

## 功能

- 五个平台分别配置关键词、排序、分页和启用状态。
- 支持固定时间以及指定时段内的随机频率调度。
- 默认在插件启动后错峰立即执行一次，后续再进入固定或随机调度。
- 自动推送只选择当天发布的作品，再按点赞量降序选取，已发送作品自动跳过。
- 当日拉取结果集中展示，可在 AstrBot WebUI 中手动选择推送。
- 视频和图集下载到本地后发送到 QQ，消息中不附带作品链接。
- 下载顺序为本地 `yt-dlp` → RedFox 下载器 → 搜索结果封面。
- 媒体缓存按日期保存，次日自动删除旧缓存。

## 支持平台

- 抖音
- 小红书
- 微信公众号
- 哔哩哔哩
- 今日头条

每个平台拥有独立的启用开关、关键词、API 分页/排序参数和调度设置。

## 安装

在 AstrBot WebUI 中通过 GitHub 仓库地址安装，或者将整个项目目录放入：

```text
AstrBot/data/plugins/astrbot_plugin_redfox_push/
```

然后在 WebUI 重载插件。

插件使用 AstrBot KV 存储，因此要求 AstrBot `>= 4.9.2`。

## 配置

1. 填写 `api_key`。
2. 在每个平台中设置关键词并启用。
3. 选择调度方式：
   - `random_interval`：只在 `active_start` 至 `active_end` 范围内运行，每次间隔在最小/最大分钟数之间随机。
   - `fixed_times`：按 `fixed_times` 中的每日时间运行，多个时间用英文逗号分隔。
4. 在目标 QQ 群或私聊发送 `/redfox_bind`，或者手动填写 `target_umo`。
5. 保存配置后重载插件，使平台调度任务按新配置重建。

## 今日作品管理页

在 AstrBot WebUI 的插件详情中打开“今日作品”：

- 查看当天所有自动或手动拉取的作品。
- 按平台筛选，可按点赞量或作品发布时间排序。
- 点击“立即拉取”只更新列表，不自动推送。
- 点击作品右侧“推送”将该条内容发送到已绑定 QQ 会话。
- 点击“复制链接”可复制作品原始地址，不会改变 QQ 推送内容。
- 已推送作品会显示状态；当天重复拉取时按平台和作品 ID 合并。

## 指令

- `/redfox_bind`：绑定当前会话作为主动推送目标。
- `/redfox_status`：查看平台状态和历史数量。
- `/redfox_status` 同时显示下次运行时间、上次结果和最近错误。
- `/redfox_run all`：立即执行所有已启用平台。
- `/redfox_run xiaohongshu`：立即执行指定平台。
- `/redfox_clear xiaohongshu`：清除指定平台去重历史。

平台代码：`douyin`、`xiaohongshu`、`gongzhonghao`、`bilibili`、`jinritoutiao`。

## 选取和去重

每次 API 返回多个作品时，插件会先合并当天已经拉取的全部结果，再过滤出发布时间属于当天的作品，按点赞量降序排列并跳过本地已发送 ID，发送当天点赞量最高的未发送作品。发布时间缺失或无法解析的作品不会参与自动推送，但仍会保留在今日拉取列表中供手动查看和推送。只有 QQ 主动消息发送成功后才写入历史记录。

## 媒体下载与缓存

- 推送前优先使用本机 `yt-dlp` 下载作品。
- `yt-dlp` 失败后调用 RedFoxHub“短视频下载器”解析作品地址。
- 视频下载为本地文件后发送；图文作品下载图片列表后发送。
- QQ 消息正文不包含原作品链接。
- 本地和 RedFox 都失败时，降级为下载并发送搜索结果封面，不会发送外链图片。
- 缓存位于 `data/plugin_data/astrbot_plugin_redfox_push/cache/日期/`。
- 插件启动及每次下载前会删除非当天日期的缓存目录。
- 可配置单文件体积上限和单作品最多发送图片数量。
- 部分平台可能要求登录态，可在配置中填写 Netscape 格式的 `cookies.txt` 路径。

## 注意

- 需要自行准备 RedFoxHub API Key。
- QQ 主动推送需要支持主动消息的适配器，例如 OneBot v11。
- QQ 官方机器人适配器当前不支持 AstrBot `context.send_message()` 主动推送。
- 下载和发送的内容应遵守对应平台规则及内容授权范围。

## 开发检查

```bash
python -m unittest discover -s tests -v
python -m py_compile main.py redfox.py scheduling.py local_downloader.py
python -m json.tool _conf_schema.json
```

## License

MIT
