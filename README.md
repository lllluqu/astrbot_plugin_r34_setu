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
| 排除 tag | `涩图 -scat` | 以 `-` 开头的 token 变成排除条件 |
| 不触发 | `今天好累` | 不含关键词时插件完全沉默，也不唤醒 LLM |

内置关键词：`色图`、`涩图`、`涩涩`（可在配置里改）。

## 3. 配置项

| 键 | 默认 | 说明 |
| --- | --- | --- |
| `api_key` / `user_id` | 已填 | rule34 自 2025-08 起强制要求凭据，缺失只会返回 `Missing authentication.` |
| `proxy_url` | `http://127.0.0.1:7890` | 支持 `http://`、`socks5://`、`socks5h://`、`socks4://`；留空 = 直连 |
| `base_tags` | `["male_only"]` | 随机池来源。**male_only 在 rule34 = Male Focus（画面只有男性角色），不是「男性向」** |
| `keywords` | `["色图","涩图","涩涩"]` | 包含即触发 |
| `enable_group` / `group_need_at` / `enable_private` | `true` / `true` / `true` | 群聊默认要求 @ 机器人；关掉 `group_need_at` 则群里不用 @ |
| `max_images` | `3` | 单次最多几张 |
| `exclude_tags` | `[]` | 永久排除的 tag |
| `require_rating` | `""`（不过滤） | 可选 `explicit/safe/questionable/sensitive`。注意 `male_only` 下 `rating:safe` 命中 0 条 |
| `require_active_status` | `false`（不过滤） | rule34 不支持 `status:` 语法，插件本地校验；开为 `true` 才会跳过 pending 帖 |
| `media_mode` | `original` | `original`(file_url 原图) / `sample` / `preview` |
| `image_transfer` | `file` | `file` = 写临时文件发送（最稳）；`base64` = 不落盘（AstrBot 与 NapCat 不在同一台机器/不在同一文件系统时用） |
| `file_name_mode` | `camera` | 临时图片的文件名：`camera` = 随机相机名 `IMG_20261202_093726_e4ef.jpg`；`hex` = 16 位随机十六进制；`keep` = 旧的 `r34_<帖子 id>`（只对账调试用）。默认不再把来源写进文件名 |
| `allow_gif` / `allow_video` | `true` / `true` | gif 直接发；mp4 等按视频发（单独一条消息） |
| `dedup` | `true` | 记住已发过的帖子 ID（`data/plugin_data/astrbot_plugin_r34_setu/seen_ids.json`，保留最近 4000 条） |
| `content_guard` | `true` | 只拦 child/loli/shota/incest 等违法题材 tag，与 rating 过滤无关；关掉则完全不拦 |
| `max_file_mb` | `0`（不额外限制，硬上限 64MB） | 超大原图可限制体积 |
| `send_caption` | `false` | 打开会在图片前附一行 `#id 宽x高` |
| `stop_event` | `true` | 阻止 LLM 再回一条废话 |
| `max_attempts` | `5` | 取样/重试次数 |
| `request_timeout` | `40` | 单次请求超时（秒） |
| `api_min_interval_ms` | `0`（不限频） | rule34 限流为 **60 次 / 60 秒**；多人高频群建议设 1000–2000 |
| `count_cache_minutes` | `360` | tag 命中总数的缓存时间 |
| `temp_ttl_minutes` | `30` | 残留临时文件的兜底清理时间 |
| `api_base` | `https://api.rule34.xxx/index.php` | 一般不用改 |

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
