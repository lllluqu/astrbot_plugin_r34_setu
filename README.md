# astrbot_plugin_r34_setu

消息里出现【色图】【涩图】【涩涩】→ 从 **rule34.xxx 的 `male_only`** 分类随机抽图，发到群里或私聊。
插件自己走代理下载原图，再以本地文件/base64 交给协议端，**NapCat 侧不需要额外配置代理**。

---

## 1. 安装

1. 解压到 AstrBot 的 `data/plugins/astrbot_plugin_r34_setu/`
   （目录里必须直接是 `main.py`、`metadata.yaml`，不要多套一层文件夹）
2. 依赖：`aiohttp` 是 **AstrBot 自带**的（AstrBot 自己声明 `aiohttp>=3.11.18`），本插件不需要额外装它。
   - 用 `http://` 代理（Clash 的 mixed 端口 7890 同时支持 http）→ **零额外依赖**，`requirements.txt` 可以整个删掉。
   - 用 `socks5://` / `socks5h://` / `socks4://` → 只需要 `aiohttp-socks`：

     ```bash
     pip install "aiohttp-socks>=0.11.0"
     ```

     Docker 里：`docker exec -it astrbot pip install "aiohttp-socks>=0.11.0"`
     报 `externally-managed-environment` 时加 `--break-system-packages`，或在 AstrBot 设置里
     「pip 安装额外参数」(`pip_install_arg`) 填 `--break-system-packages`，再点插件页的「安装依赖」。
     注意 AstrBot 的全局 `http_proxy` **不会**传给 pip；pip 要自己配 `pip_install_arg` 里加 `--proxy http://...`，
     或换配置项 `pypi_index_url`（默认 `https://mirrors.aliyun.com/pypi/simple/`）。
3. **填凭据**：`api_key` 与 `user_id` 默认是空的，本仓库不含任何凭据。在 AstrBot 插件设置里填你自己的
   （rule34.xxx 登录后 → API 页面申请 key；user_id 是你账号的数字 ID）。两个字段都标了 `secret`，不会写进日志。
   填完以后凭据存在 AstrBot 的 `data/config/astrbot_plugin_r34_setu_config.json` —— **别把这个文件提交进仓库，
   也别把它当 issue 附件贴出来**。
4. 重启 AstrBot（或插件页刷新）。
5. 先跑一次诊断，确认代理和 key 都通：

   ```
   /r34
   ```

   正常会输出代理、tag、命中总数、API 延迟、下载延迟和一个样本帖信息。

## 2. 触发方式

| 场景 | 写法 | 说明 |
| --- | --- | --- |
| 私聊 | `涩图` | 私聊不需要前缀，消息包含关键词即触发 |
| 群聊 | `@机器人 色图` | 默认必须 @ 机器人（可配置成不用 @） |
| 多张 | `涩图 x3` / `涩图3` / `3张涩图` | 张数上限 = 配置 `max_images` |
| 追加 tag | `涩图 socks solo_male` | 关键词后面的英文 token 作为附加 tag（AND） |
| 多个 tag + 数量 | `涩图 xxx xxx xxx xxx 5` | 4 个 tag 全保留，末尾的 `5` 当张数（最多 `max_images`） |
| tag 后跟数量 | `涩图 artist:nullq 3` | 仍是 `artist:nullq` 的图，一次 3 张 |
| 带空格的多词 tag | `涩图 "long legs" 2` | 引号里的空格不拆开，自动下划线成 `long_legs` |
| 排除 tag | `涩图 -scat` | 以 `-` 开头的 token 变成排除条件 |
| 不触发 | `今天好累` | 不含关键词时插件完全沉默，也不唤醒 LLM |

内置关键词：`色图`、`涩图`、`涩涩`（可在配置里改）。

**tag 与数量的解析规则**

1. 找最早出现的关键词，关键词**前后**的 token 都算参数（`3张涩图 solo_male` 里的 `3` 也认）。
2. 关键词之后**整段**扫描，取**最后一个「纯数量」token** 当张数：`x3`、`3`、`3张`、`3页`、`3连`、`3p` 都算。所以 tag 再多也不会把数量吃掉。
3. 其余 token 全部当 tag（AND），最多 20 个；`male_only` 会自动拼在最前面，例如 `male_only solo_male nullq 1boy`。
4. 引号里的空格不拆开：`"long legs"` → `long_legs`（引号本身去掉，rule34 没有引号语法）。不带引号的空格就是两个 tag。
5. 会被丢掉的 token：1–3 位纯数字（当张数看，超过 `max_images` 会被截断）、纯符号、网址。中文词不当 tag。**4 位以上的纯数字现在会被当 tag**（rule34 上 `male_only 2019` 有 22157 条、`male_only 2020` 也有结果），所以 `涩图 2019 2` 会搜 `2019` 这个 tag 而不是要 2019 张。**带引号的 token 一定当 tag** —— 想搜 `3p` 这种「看着像数量」的 tag 就写 `涩图 "3p"`。不加引号的 `4p`、`100` 会被当张数。
6. tag 之间是 AND，tag 越多越容易搜不到（取不到图时会换一本重试，并在日志里写明原因）。
7. **能不能出图取决于 rule34 有没有这个组合**（实测 `post_count`，2026-12-04）：

| 你写的 | 实际搜的 tags | 命中 |
|---|---|---|
| `涩图 solo_male 2` | `male_only solo_male` | 171,495 → 正常出图 |
| `涩图 femboy 2` | `male_only femboy` | 502,132 → 正常出图 |
| `涩图 1boy` | `male_only 1boy` | 343,303 → 正常出图 |
| `涩图 long_legs 2` | `male_only long_legs` | 370 → 正常出图（稀疏池靠随机 `pid` 取样，可能要重试几次） |
| `涩图 "2019" 2` | `male_only 2019` | 22,157 → 正常出图（不加引号的 `2019` 会被当张数） |
| `涩图 fem solicat` | `male_only fem_solicat` | 0 → 明确回「tag 命中 0 条」，不会改发随机图 |
| `涩图 xxx xxx xxx xxx 3` | `male_only xxx`（重复 tag 自动去重） | **5** → 能出图，但 `xxx` 在 male_only 下只有 5 条，所以会反复给同几本 |
| `涩图 artist:nullq` | `male_only artist:nullq` | 0（rule34 里没有这个画师；这个画师在 E站 有 124 本） |

   复合 tag 必须写 rule34 的全名：`femboy_solicat` 不存在（`solicat` 就不是 tag），`femboy` 有 502,132 条。想确认就把 tags 贴进 rule34 搜索页看条数。


## 3. 配置项（`_conf_schema.json`，共 36 项）

| 键 | 默认 | 说明 |
| --- | --- | --- |
| `api_key` | 空（要自己填） | rule34 自 2025-08 起强制要求凭据，缺失只会返回 `Missing authentication.`；仓库里不含任何凭据 |
| `user_id` | 空（要自己填） | 与 `api_key` 必须配对（你账号的 user id），`secret` 字段不进日志 |
| `proxy_url` | `http://127.0.0.1:7890` | 支持 `http://`、`socks5://`、`socks5h://`、`socks4://`；留空 = 直连 |
| `base_tags` | `["male_only"]` | 随机池来源。**male_only 在 rule34 = Male Focus（画面只有男性角色），不是「男性向」** |
| `keywords` | `["色图","涩图","涩涩"]` | 包含即触发 |
| `enable_group` | `true` | 允许群聊触发 |
| `group_need_at` | `true` | 群聊必须 @ 机器人（或用唤醒前缀/引用机器人消息）才触发 |
| `enable_private` | `true` | 允许私聊触发 |
| `max_images` | `3` | 单次最多几张 |
| `exclude_tags` | `[]` | 永久排除的 tag |
| `require_rating` | `""`（不过滤） | 可选 `explicit/safe/questionable/sensitive`。注意 `male_only` 下 `rating:safe` 命中 0 条 |
| `require_active_status` | `false`（不过滤） | rule34 不支持 `status:` 语法，插件本地校验；开为 `true` 才会跳过 pending 帖 |
| `media_mode` | `original` | `original`(file_url 原图) / `sample` / `preview` |
| `strict_image_integrity` | `true` | **发送前检查图片是否完整**（RIFF 长度、JPEG `FFD9`、PNG `IEND`+CRC、GIF `0x3B`，再用 Pillow 真解一次）。不完整会自动重取一次；仍不完整就跳过这张换下一张，而不是把半截图发出去。设 `false` 才恢复「残缺也照发」 |
| `auto_webp_to_jpg` | `true` | **只对 Telegram 生效**：webp 自动转 jpg。Telegram 的 `send_photo` 会在服务端重编码，webp 常直接报 `Image_process_failed`；QQ 不受影响 |
| `telegram_max_mb` | `0` | **只对 Telegram 生效**：超过这个体积就用 Pillow 压（先降质量、必要时缩尺寸）。`0` = Telegram 的 9MB 硬上限；压不进就跳过这张 |
| `image_transfer` | `file` | `file` = 写临时文件发送（最稳）；`base64` = 不落盘（AstrBot 与 NapCat 不在同一台机器/不在同一文件系统时用） |
| `file_name_mode` | `camera` | 临时图片的文件名：`camera` = 随机相机名 `IMG_20261202_093726_e4ef.jpg`；`hex` = 16 位随机十六进制；`keep` = 旧的 `r34_<帖子 id>`（只对账调试用）。默认不再把来源写进文件名 |
| `send_mode` | `image` | **`image` 直接发图片 / `forward` 伪造合并转发**（聊天记录卡片，抗吞，详见 3.1）。转发失败或平台不认会自动退回直接发图 |
| `forward_name` | `图集` | 卡片显示的名字（「来自 图集 的聊天记录」），随便填 |
| `forward_uin` | 空 | 卡片显示的 QQ 号；留空 = 机器人自己号最稳 |
| `forward_layout` | `single` | `single` 所有图放一张卡片 / `each` 每张图一页（配 `send_caption` 时每页带 `#id 宽x高`） |
| `allow_gif` | `true` | gif 直接发（QQ 会当动画） |
| `allow_video` | `true` | mp4/webm 等按视频发（单独一条消息）；关掉就跳过视频帖（`male_only` 里约 5% 是视频） |
| `dedup` | `true` | 记住已发过的帖子 ID（`data/plugin_data/astrbot_plugin_r34_setu/seen_ids.json`，保留最近 4000 条）。**小池子自动放开**：tag 命中总数 ≤100（或 ≤ 张数×20）时本次不看去重记录 —— 实测 `male_only xxx` 只有 5 条，不放开的话问五次就再也取不到图 |
| `content_guard` | `true` | 只拦 child/loli/shota/incest 等违法题材 tag，与 rating 过滤无关；关掉则完全不拦 |
| `max_file_mb` | `0`（不额外限制，硬上限 64MB） | 超大原图可限制体积 |
| `send_caption` | `false` | 打开会在图片前附一行 `#id 宽x高` |
| `stop_event` | `true` | 阻止 LLM 再回一条废话 |
| `error_notice` | `true` | 取图失败时发一条 `⚠️` 说明原因（关掉就完全静默） |
| `max_attempts` | `5` | 取样/重试次数 |
| `request_timeout` | `40` | 单次请求超时（秒） |
| `api_min_interval_ms` | `0`（不限频） | rule34 限流为 **60 次 / 60 秒**；多人高频群建议设 1000–2000 |
| `count_cache_minutes` | `360` | tag 命中总数的缓存时间 |
| `temp_ttl_minutes` | `30` | 残留临时文件的兜底清理时间 |
| `api_base` | `https://api.rule34.xxx/index.php` | 一般不用改 |

### 3.1 直接发图 vs 伪造转发（`send_mode`）

`send_mode=forward` 时，本次的图被打包成一张「聊天记录」卡片（OneBot 的 node / 合并转发），QQ 里显示成「来自 `forward_name` 的聊天记录」，点开才看图。卡片里的图走 `base64://`，**不写临时文件**。

- `forward_layout=single`：N 张图塞进卡片的一页；`each`：每张图一页（配 `send_caption` 时每页带 `#id 宽x高`）。
- `forward_name` 是卡片上的名字，随便填；`forward_uin` 是卡片上的 QQ 号，留空用机器人自己的号（填别人的只是显示文本，有些协议端会校验，失败就退回直接发图）。
- 只对 OneBot 系协议端有效（`aiocqhttp` / `onebot` / `napcat`）。Telegram 之类不认 node 段，或卡片构造抛异常时，插件**自动退回直接发图**，不会让消息整条消失。
- 视频不进卡片，仍按单独一条消息发（QQ 对「同一条里既有图又有视频」支持不稳定）。

实测边界（照实说）：组件与协议映射是实测的 —— AstrBot v4.29.4 有 `Node`/`Nodes` 组件，`Node` 会把 `Image` 自动转成 `base64://`，aiocqhttp 适配器遇到 `Nodes` 就调 `send_group_forward_msg`（私聊 `send_private_forward_msg`）。但**「转发比直接发图少被吞」这件事我没法替你测**——那取决于你那边 QQ 客户端和风控，只能你自己在群里开 `forward` 对比。卡片确定的好处是链路短：图片字节直接内联，协议端不用下载也不用读本地文件。代价是必须点开才看得到图，封面只有前几条预览。

### 3.2 图片完整性与 Telegram（v1.4.0 新增）

CDN（`api-cdn.rule34.xxx`）经代理有时**少发几个字节**，这种半截图交给协议端就会报错：

- Telegram：`telegram.error.BadRequest: Image_process_failed`（`send_photo` 会在服务端重编码，解不开半截图，也常常解不开 webp）
- NapCat/QQ：`[Highway] httpUpload Error uploading block at offset 0: HTTP Upload failed with code 921`（`retcode=1200`）

现在的链路（`strict_image_integrity=true`，默认开）：

1. 下载完先查容器：webp 的 RIFF 声明长度 vs 实际、JPEG 末尾要有 `FFD9`、PNG 要是 `IEND` + 固定 CRC（允许尾部 0 填充）、GIF 末尾要有 `0x3B`；再用 Pillow 真解一次（`verify()` + `load()`，AstrBot 自带 pillow）。
2. 不完整 → 同一个 URL **严格重取一次**，成功就正常发。
3. 还不行 → 跳过这张、换下一个帖子（日志 `图片不完整，跳过这张`），`error_notice=true` 时会告诉你原因。想退回「残缺也照发」就设 `strict_image_integrity=false`。
4. `_collect` 在把图片交给发送环节之前还有一道同样的检查，保证半截图不可能流到 `Image.fromFileSystem` / `fromBytes`。

Telegram 专属（按 `event.get_platform_name()` 自动判断，**QQ 完全不受这两条影响**）：`auto_webp_to_jpg`（webp→jpg）、`telegram_max_mb`（默认 0 = Telegram 的 9MB 上限，超了用 Pillow 先降质量 90/80/70/60、必要时按 0.8 缩尺寸最多 4 轮，压不进就跳过）。实测 14813KB 的 PNG 压成 2089KB jpg 正常通过。

视频不做图片式校验（走 `Video.fromFileSystem`），Telegram 的视频限制与图片不同，需要时把 `allow_video` 关掉。

## 4. 诊断指令

- `/r34` — 查代理 + key + tag 总数，并做一次真实取样与下载（看延迟和样本规格）
- `/r34clear` — 清 tag 总数缓存与已发 ID

## 5. 排错

| 现象 | 原因 / 处理 |
| --- | --- |
| 完全不触发 | 群聊没 @ 机器人（`group_need_at=true`）；或 AstrBot 全局 `wake_prefix` 把消息拦掉了；先试私聊 |
| `未配置 api_key / user_id` | 配置里填 `api_key` 与 `user_id`（两者必须配对） |
| `rule34 拒绝匿名访问` / 401 / 403 | key 或 user_id 不对、key 被撤销 |
| `无法连接（代理不可达？）` | 代理端口不对或客户端没开；先确认 `http://127.0.0.1:7890` 能连通 |
| 用 `socks5://` 报 `ClientOSError` | 本机解析不了 rule34 的域名（DNS 污染）。**改用 `socks5h://127.0.0.1:7890`**（由代理端解析）或 `http://` |
| 图片发出去但群里是黑的/没图 | 多半是 AstrBot 与 NapCat 不同机：把 `image_transfer` 改成 `base64` |
| Telegram 报 `telegram.error.BadRequest: Image_process_failed` | Telegram 用 `send_photo` 发图（服务端重编码），**webp 与半截图都会触发这个错**。本版已默认处理：webp→jpg、超 9MB 自动压、不完整直接跳过。若还出现，`/r34` 看样本规格，或把 `media_mode` 改 `sample` |
| NapCat/QQ 报 `[Highway] httpUpload Error uploading block at offset 0: HTTP Upload failed with code 921`（`retcode=1200`） | QQ 图床上传被拒：半截图、体积过大、或账号被风控。插件这边已保证「不再发半截图」；仍出现就 `media_mode=sample`、`max_file_mb=8`，并把 `api_min_interval_ms` 设 1000 以上降低请求密度 |
| 日志出现 `图片不完整：…（重取成功）` | **正常**：CDN 经代理常少发几个字节，插件发现容器不完整后自动严格重取一次，成功就用完整图 |
| 日志出现 `图片不完整，跳过这张` 且换了一张 | 同一张两次都被切断。默认宁可不发也不发半截图；想照发就把 `strict_image_integrity` 设 `false`（不推荐，会换回原来那两个报错） |
| 担心文件名暴露来源 / 想按帖子 id 对账 | 默认文件名已是随机相机名（`file_name_mode=camera`），不再是 `r34_<帖子 id>`；要按 id 对账调试就改成 `keep`。注意走 aiocqhttp 时 AstrBot 会把图片转成 `base64://` 交给协议端，文件名本身通常并不传给 QQ |
| 只收到视频没收到图 | `male_only` 里约 5% 是 mp4；把 `allow_video` 设为 `false` |
| 出现 pending 帖（未过审） | rule34 不支持 `status:` 过滤；把 `require_active_status` 设为 `true` |
| 429 限流 | 把 `api_min_interval_ms` 调到 1000 以上 |
| 装依赖报 `PipInstallError: Installation failed with error code 1` | 这行只是 pip 的退出码，**真正原因在日志里这段 traceback 上方的 `INFO` 行**（pip 的输出会被打到 `utils.pip_installer` 的 INFO 里）。常见三种：① `ERROR: Could not find a version that satisfies the requirement …` = 版本约束写错（本版已修正为 `aiohttp-socks>=0.11.0`，最高只到 0.12.0）；② `error: externally-managed-environment` = 在 AstrBot 设置 `pip_install_arg` 填 `--break-system-packages`；③ 连接失败/超时 = pip 不读 AstrBot 的 `http_proxy`，需在 `pip_install_arg` 里加 `--proxy http://<可连通地址>:<端口>` 或换 `pypi_index_url`。装不上 `aiohttp-socks` 时，把 `proxy_url` 用 `http://` 形式即可，插件不需要任何额外依赖 |

## 6. 实现说明（为什么这样设计）

- **随机方式**：rule34 的 dapi 不支持 `pid=random`。插件先用 XML 模式读 `<posts count="N">` 拿到 tag 总数（缓存 6 小时），再取随机 `pid`（`limit=1` 或小页）取样，一张图只花 1 次 API 调用。`male_only` 实测总数 ≈ 141 万。
- **图片走插件下载**：如果直接把 `file_url` 交给 OneBot v11，NapCat 会自己去抓 URL —— 没有代理就必然失败。插件用 `Image.fromFileSystem` / `Video.fromFileSystem`（或 `fromBytes` / `fromBase64`）把已经下载好的数据交给协议端。
- **唤醒方式**：用自定义 `HandlerFilter`（`filter.custom_filter`）决定是否唤醒事件，不依赖全局 `wake_prefix`，也不会让别的插件多跑。
- **不过滤内容**：按需求默认不做 rating 过滤、不做 tag 黑名单（只保留 `content_guard` 拦违法题材，可关闭）。
- 依赖：`aiohttp`（AstrBot 明确不建议用 `requests`），socks 时才需要 `aiohttp-socks`。

## 7. 合规提醒

内容源是成人站点。群内传播 NSFW 图片可能触发 QQ 风控（图片被撤回、机器人被警告或封禁），是否使用请自行判断；请把 bot 加到可接受这类内容的群里。违法题材 tag 被内置安全网拦截，关掉 `content_guard` 前请自行确认所在地区的法律与平台规则。
