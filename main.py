"""AstrBot 插件：关键词触发，从 rule34.xxx 的 male_only tag 随机取图发送。

触发方式：
- 群里 @机器人 + 关键词（色图 / 涩图 / 涩涩）→ 随机发图（可 `涩图 x3`）
- 私聊机器人 + 关键词 → 随机发图
- 关键词后面的英文 tag 会透传给 rule34，例如 `涩图 socks solo_male`
- /r34 诊断：验证代理与 api_key，返回 tag 命中总数与一次真实取样

实现要点：
- 随机策略 = 先查 tag 命中总数（XML 的 <posts count>），再用随机 pid 取样
- 图片由插件通过代理下载成临时文件，再以本地文件发送（NapCat 不需要额外代理）
- 自定义 HandlerFilter 决定是否唤醒：不依赖全局 wake_prefix，也不动其它插件
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import random
import re
import time
from typing import Any, Optional
from urllib.parse import quote, urlencode, urlparse

import aiohttp
import astrbot.api.message_components as Comp
from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.star import Context, Star

try:  # 只有配置 socks 代理时才需要
    from aiohttp_socks import ProxyConnector
except ImportError:  # pragma: no cover
    ProxyConnector = None

try:
    from astrbot.core.utils.astrbot_path import (
        get_astrbot_plugin_data_path,
        get_astrbot_temp_path,
    )
except ImportError:  # 兼容旧版本 / 离线自检
    import tempfile as _tempfile

    def get_astrbot_plugin_data_path() -> str:
        return os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")

    def get_astrbot_temp_path() -> str:
        return os.path.join(_tempfile.gettempdir(), "astrbot_r34_tmp")


PLUGIN_NAME = "astrbot_plugin_r34_setu"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
)
REFERER = "https://rule34.xxx/"

IMAGE_EXTS = {"jpg", "jpeg", "png", "webp", "gif", "bmp", "avif"}
VIDEO_EXTS = {"mp4", "webm", "mkv", "mov", "avi", "flv"}

# 即便 max_file_mb=0（不限制）也留一个硬上限，避免把 bot 内存打爆
HARD_MAX_BYTES = 64 * 1024 * 1024
# Telegram Bot API 的 send_photo 上限 10MB，留点余量（超了先压，压不下换一张）
TELEGRAM_PHOTO_LIMIT = 9 * 1024 * 1024

# 数量表达：x3 / ×3 / 3 / 3张 / 3p / 3枚 / 3页 / 3连
COUNT_RE = re.compile(r"^(?:[xX×*])?(\d{1,3})(?:张|枚|页|连|p|P|pcs?)?$")
# 合法的 tag token：兼容 rule34 的 -tag 排除与 rating:xxx 元语法
TAG_RE = re.compile(r"^-{0,2}[A-Za-z0-9_()\[\].*:+/\x27\x22<>$\u2060-]{1,128}$")
WORD_JOIN = "\u2060"  # 引号里的空格先换成它，避免 `"long legs"` 被拆成两个 token
QUOTE_SPAN_RE = re.compile(r'"([^"\n]{1,128})"')
MAX_TAG_TOKENS = 20  # 一条消息里最多采纳多少个用户 tag（数量不受这个上限影响）
URLISH_RE = re.compile(r"^(?:https?|ftp|www\.)[:/]", re.IGNORECASE)
URL_STRIP_RE = re.compile(r"(?:https?://|ftp://|www\.)\S+", re.IGNORECASE)
# OneBot 适配器会把「非首个 @」渲染成 " @昵称(123456) "，解析前先剥掉
AT_NOISE_RE = re.compile(r"@[\w\u4e00-\u9fff\-]+\(\d+\)")

# 法律安全网（与「内容过滤」无关）：只拦明显违法的题材 tag
CONTENT_GUARD_TERMS = {
    "baby",
    "child",
    "child_loving_dog",
    "child_porn",
    "childporn",
    "children",
    "incest",
    "infant",
    "little_boy",
    "little_girl",
    "loli",
    "lolicon",
    "minor",
    "non_consent",
    "paedophilia",
    "pedo",
    "preteen",
    "rape",
    "rapevictims",
    "school_girl",
    "schoolgirl",
    "shota",
    "toddler",
    "young_boy",
    "young_girl",
}

FILE_NAME_MODES = ("camera", "hex", "keep")


def build_file_name(item: dict[str, Any], mode: str) -> str:
    """临时图片的文件名。默认不叫 r34_<帖子 id> —— 那等于把来源写进文件名，容易被审查按关键词命中。"""
    ext = str(item.get("ext") or "jpg").lstrip(".").lower() or "jpg"
    mode = (mode or "camera").strip().lower()
    if mode == "keep":
        base = f"r34_{item.get('id') or int(time.time() * 1000)}"
    elif mode == "hex":
        base = f"{random.getrandbits(64):016x}"
    else:  # camera
        stamp = time.strftime("%Y%m%d_%H%M%S", time.localtime())
        base = f"IMG_{stamp}_{random.getrandbits(16):04x}"
    return f"{base}.{ext}"


DEFAULT_CONF: dict[str, Any] = {
    "api_key": "",
    "user_id": "",
    "proxy_url": "http://127.0.0.1:7890",
    "base_tags": ["male_only"],
    "keywords": ["色图", "涩图", "涩涩"],
    "enable_group": True,
    "group_need_at": True,
    "enable_private": True,
    "max_images": 3,
    "exclude_tags": [],
    "require_rating": "",
    "require_active_status": False,
    "media_mode": "original",
    "auto_webp_to_jpg": True,
    "strict_image_integrity": True,
    "telegram_max_mb": 0,
    "image_transfer": "file",
    "send_mode": "image",
    "forward_name": "图集",
    "forward_uin": "",
    "forward_layout": "single",
    "file_name_mode": "camera",
    "max_file_mb": 0,
    "send_caption": False,
    "stop_event": True,
    "error_notice": True,
    "max_attempts": 5,
    "request_timeout": 40,
    "api_min_interval_ms": 0,
    "count_cache_minutes": 360,
    "temp_ttl_minutes": 30,
    "api_base": "https://api.rule34.xxx/index.php",
    "allow_gif": True,
    "allow_video": True,
    "dedup": True,
    "content_guard": True,
}

# 插件配置快照：HandlerFilter 只能拿到全局配置，所以由插件实例写到这里
_ACTIVE_KEYWORDS: list[str] = list(DEFAULT_CONF["keywords"])
_ACTIVE_FLAGS: dict[str, bool] = {
    "enable_group": True,
    "group_need_at": True,
    "enable_private": True,
}


class Rule34Error(Exception):
    """带可读中文说明的错误。"""


class TagPolicyError(Exception):
    """tag 被安全网拦截。"""


# ---------------------------------------------------------------------------
# 解析
# ---------------------------------------------------------------------------


def normalize_tag(tag: str) -> str:
    """rule34 的 tag 用下划线连接：`"long legs"` -> `long_legs`。引号只是分组符号，去掉。"""
    tag = str(tag).strip().lower()
    tag = tag.replace('"', "").replace(WORD_JOIN, "_")
    tag = re.sub(r"\s+", "_", tag)
    tag = re.sub(r"_+", "_", tag).strip("_")
    return tag


def build_tag_query(
    base_tags: list[str],
    extra_tags: list[str],
    exclude_tags: list[str],
    require_rating: str,
    content_guard: bool,
) -> str:
    """拼出 rule34 的 tags 参数：基础 tag AND 用户 tag AND NOT 排除 tag。"""
    parts: list[str] = []
    for raw in list(base_tags) + list(extra_tags):
        tag = normalize_tag(raw)
        if not tag:
            continue
        if content_guard and not tag.startswith("-"):
            for blocked in CONTENT_GUARD_TERMS:
                if blocked in tag.split("_"):
                    raise TagPolicyError(f"tag `{tag}` 属于违法题材，已被安全网拦截")
        if tag not in parts:
            parts.append(tag)

    for raw in exclude_tags:
        tag = normalize_tag(raw)
        if not tag:
            continue
        if not tag.startswith("-"):
            tag = f"-{tag}"
        if tag not in parts:
            parts.append(tag)

    rating = str(require_rating).strip().lower()
    if rating:
        meta = f"rating:{rating}"
        if meta not in parts:
            parts.append(meta)

    return " ".join(parts)


def _normalize_token(token: str) -> str:
    """去掉外层引号，把引号内保护的空格还原成 rule34 的下划线写法。

    `"femboy solicat"` 必须还原成 `femboy_solicat`（rule34 的复合 tag），
    但已经带下划线的复合 tag 不再二次转换，所以 `"fem solicat"` 只会变成 `fem solicat`
    （这正是它搜不到东西的原因 —— rule34 里那个 tag 叫 femboy_solicat）。
    """
    token = token.strip()
    if len(token) >= 2 and token[0] == '"' and token[-1] == '"':
        token = token[1:-1].strip()
    if WORD_JOIN in token:
        token = token.replace(WORD_JOIN, "_").replace(" ", "_")
    return token


def parse_request(
    text: str,
    keywords: list[str],
    max_images: int,
    tag_passthrough: bool = True,
) -> tuple[int, list[str]] | None:
    """消息包含关键词就触发。返回 (张数, 额外 tag)；不匹配返回 None。

    只有「像 rule34 tag」的英文 token 才当作 tag，
    中文尾词（如「来张色图谢谢」里的「谢谢」）会被忽略。
    """
    if not text:
        return None

    cleaned = AT_NOISE_RE.sub(" ", text)
    cleaned = URL_STRIP_RE.sub(" ", cleaned)  # 整段链接先抹掉，别把 `example/x` 当 tag
    # 引号里的空格不许拆散：`涩图 "long legs" 2` 是一个 tag + 一个数量
    cleaned = QUOTE_SPAN_RE.sub(lambda m: '"' + m.group(1).replace(" ", WORD_JOIN) + '"', cleaned)
    low = cleaned.lower()

    hit: tuple[int, int] | None = None  # (关键词位置, 关键词长度)
    for kw in keywords:
        k = str(kw).strip().lower()
        if not k:
            continue
        pos = low.find(k)
        if pos >= 0 and (hit is None or pos < hit[0]):
            hit = (pos, len(k))
    if hit is None:
        return None

    start, klen = hit
    sep_re = r"[\s,，、;；。.!！?？~～]+"
    head_tokens = [t for t in re.split(sep_re, cleaned[:start]) if t]
    tail_tokens = [t for t in re.split(sep_re, cleaned[start + klen :]) if t]

    count = 1
    count_idx: int | None = None

    # 数量可以在 tag 之后（涩图 xxx xxx 3）、之前（涩图 3 xxx）或紧贴（涩图3 / 涩图x3）。
    # 规则：扫完整段尾部，取「最后一个纯数量 token」，其余 token 全部当 tag —— 否则
    # `涩图 artist:nullq 3` 里的 artist:nullq 会被连着丢掉，`涩图 tag1..tag30 3` 会丢掉数量。
    for idx, token in enumerate(tail_tokens):
        m = COUNT_RE.match(token)
        if m:
            count = int(m.group(1))  # 后面的数字覆盖前面的：符合「最后一个数字是数量」
            count_idx = idx

    if count_idx is None:
        for token in reversed(head_tokens[-3:]):  # 3张涩图 / 来3张涩图
            m = COUNT_RE.match(token)
            if m:
                count = int(m.group(1))
                break

    extra_tags: list[str] = []
    if tag_passthrough:
        for idx, token in enumerate(tail_tokens):
            if idx == count_idx or not TAG_RE.match(token):
                continue
            if URLISH_RE.match(token):
                continue  # 不要把链接当成 tag
            if re.fullmatch(r"\d{1,3}|[\W_]+", token) and not token.startswith(("-", '"')):
                continue  # 1-3 位纯数字（数量候选）/ 纯符号的假 tag；`2019` 这种 4 位以上是真 tag（实测 male_only 2019 有 22157 条）
            tag = normalize_tag(token)
            if tag and tag not in extra_tags:
                extra_tags.append(tag)
            if len(extra_tags) >= MAX_TAG_TOKENS:
                break

    return max(1, min(count, max(1, int(max_images)))), extra_tags


# ---------------------------------------------------------------------------
# rule34 客户端
# ---------------------------------------------------------------------------


class Rule34Client:
    """rule34.xxx dapi 客户端：查 tag 总数 → 随机 pid 取样 → 走代理下载媒体。"""

    def __init__(self, conf: dict[str, Any]) -> None:
        self.conf = conf
        self._session: aiohttp.ClientSession | None = None
        self._session_key = ""
        self._count_cache: dict[str, tuple[float, int]] = {}
        self._api_lock = asyncio.Lock()
        self._last_api_ts = 0.0

    # -- 连接 --------------------------------------------------------------

    def proxy(self) -> str:
        return str(self.conf.get("proxy_url", "") or "").strip()

    @staticmethod
    def _is_socks(proxy: str) -> bool:
        return urlparse(proxy).scheme in {"socks5", "socks5h", "socks4", "socks4a"}

    @staticmethod
    def _socks_connector(proxy: str):
        """python_socks 只认 socks5:// 与 socks4://；socks5h/socks4a 用 rdns=True 表达。"""
        scheme = urlparse(proxy).scheme
        mapped = {"socks5h": "socks5", "socks4a": "socks4"}.get(scheme, scheme)
        normalized = mapped + proxy[len(scheme) :]
        try:
            return ProxyConnector.from_url(normalized, rdns=scheme in {"socks5h", "socks4a"})
        except ValueError as e:  # 缺 host / 缺端口
            raise Rule34Error(f"proxy_url 格式不对：{proxy}（{e}）。应为 socks5://127.0.0.1:7890") from e
        except ImportError as e:
            raise Rule34Error(
                "缺少 aiohttp-socks：pip install \"aiohttp-socks>=0.11.0\"（最高 0.12.0，别写 >=2.x），"
                "或把 proxy_url 改成 http://"
            ) from e

    def _timeout(self) -> aiohttp.ClientTimeout:
        total = max(5, int(self.conf.get("request_timeout", 40) or 40))
        return aiohttp.ClientTimeout(total=total, connect=min(20, total))

    async def _ensure_session(self) -> aiohttp.ClientSession:
        proxy = self.proxy()
        key = f"{proxy}|{self._timeout().total}"
        if self._session is not None and not self._session.closed and self._session_key == key:
            return self._session
        await self.close()

        if proxy and self._is_socks(proxy):
            if ProxyConnector is None:
                raise Rule34Error(
                    "缺少 aiohttp-socks，无法使用 socks 代理："
                    "pip install \"aiohttp-socks>=0.11.0\"（最高 0.12.0），或把 proxy_url 改成 http://"
                )
            connector = self._socks_connector(proxy)
            self._session = aiohttp.ClientSession(
                connector=connector,
                timeout=self._timeout(),
                trust_env=False,
                headers={"User-Agent": USER_AGENT},
            )
        else:
            self._session = aiohttp.ClientSession(
                connector=aiohttp.TCPConnector(limit=8, ssl=None),
                timeout=self._timeout(),
                trust_env=False,  # 不去读环境变量里的代理，行为可预期
                headers={"User-Agent": USER_AGENT},
            )
        self._session_key = key
        return self._session

    async def close(self) -> None:
        if self._session is not None and not self._session.closed:
            try:
                await self._session.close()
            except Exception:  # noqa: BLE001
                pass
        self._session = None
        self._session_key = ""

    def _proxy_kwargs(self) -> dict[str, Any]:
        proxy = self.proxy()
        if proxy and urlparse(proxy).scheme in {"http", "https"}:
            return {"proxy": proxy}
        return {}

    async def _throttle(self) -> None:
        """默认 0 = 不限频。显式设置后才排队（rule34 限流 60 次 / 60 秒）。"""
        interval = max(0, int(self.conf.get("api_min_interval_ms", 0) or 0)) / 1000.0
        if interval <= 0:
            return
        wait = self._last_api_ts + interval - time.monotonic()
        if wait > 0:
            await asyncio.sleep(wait)
        self._last_api_ts = time.monotonic()

    async def _get(self, url: str, headers: dict[str, str] | None = None) -> bytes:
        session = await self._ensure_session()
        attempts = max(1, int(self.conf.get("max_attempts", 5) or 5))
        last_err = "请求 rule34 失败"
        async with self._api_lock:
            for attempt in range(attempts):
                await self._throttle()
                try:
                    async with session.get(url, headers=headers or {}, **self._proxy_kwargs()) as resp:
                        body = await resp.read()
                        if resp.status == 200:
                            return body
                        if resp.status in (401, 403):
                            raise Rule34Error("API 认证失败（401/403）：请检查 api_key 与 user_id 是否匹配")
                        if resp.status == 429:
                            last_err = "rule34 限流（429）"
                        elif resp.status >= 500:
                            last_err = f"rule34 服务端错误 {resp.status}"
                        else:
                            last_err = f"HTTP {resp.status}"
                except Rule34Error:
                    raise
                except asyncio.TimeoutError:
                    last_err = f"请求超时（{self.conf.get('request_timeout')}s）"
                except aiohttp.ClientConnectorError as e:
                    raise Rule34Error(
                        f"无法连接（代理不可达？）{e}. 当前 proxy_url={self.proxy() or '未配置'}"
                    ) from e
                except aiohttp.ClientError as e:
                    last_err = f"网络错误：{e.__class__.__name__}: {e}"
                    if isinstance(e, aiohttp.ClientOSError) and urlparse(self.proxy()).scheme in {"socks5", "socks4"}:
                        last_err += "（socks5:// 需要本机能解析域名，改用 socks5h:// 让代理端解析 DNS）"
                if attempt + 1 < attempts:
                    await asyncio.sleep(0.6 * (attempt + 1))
        raise Rule34Error(last_err)

    # -- API ---------------------------------------------------------------

    def _api_url(self, tags: str, limit: int, pid: int, json_mode: bool) -> str:
        base = str(self.conf.get("api_base") or DEFAULT_CONF["api_base"])
        params: dict[str, str] = {
            "page": "dapi",
            "s": "post",
            "q": "index",
            "tags": tags,
            "limit": str(limit),
            "pid": str(pid),
        }
        if json_mode:
            params["json"] = "1"
        api_key = str(self.conf.get("api_key", "") or "").strip()
        user_id = str(self.conf.get("user_id", "") or "").strip()
        if api_key:
            params["api_key"] = api_key
        if user_id:
            params["user_id"] = user_id
        return f"{base}?{urlencode(params, quote_via=quote)}"

    def require_credentials(self) -> None:
        if not str(self.conf.get("api_key", "") or "").strip() or not str(
            self.conf.get("user_id", "") or ""
        ).strip():
            raise Rule34Error("未配置 api_key / user_id：rule34 自 2025-08 起强制要求凭据")

    def invalidate_count(self, tags: str) -> None:
        self._count_cache.pop(tags, None)

    async def post_count(self, tags: str) -> int:
        """命中总数只在 XML 返回里（json=1 是裸数组），所以读 XML 头部。"""
        self.require_credentials()
        ttl = max(0, int(self.conf.get("count_cache_minutes", 360) or 360)) * 60
        cached = self._count_cache.get(tags)
        if cached and (ttl == 0 or time.time() - cached[0] < ttl):
            return cached[1]

        body = await self._get(self._api_url(tags, 1, 0, json_mode=False))
        text = body.decode("utf-8", "replace")
        if "Missing authentication" in text:
            raise Rule34Error("rule34 拒绝匿名访问：需要 api_key + user_id（请检查插件配置）")
        m = re.search(r"<posts\b[^>]*\bcount=\"(\d+)\"", text) or re.search(r"count=\"(\d+)\"", text)
        if not m:
            raise Rule34Error(f"无法解析命中总数（tag 写法可能不对）：{text[:120]}")
        count = int(m.group(1))
        self._count_cache[tags] = (time.time(), count)
        return count

    async def fetch_posts(self, tags: str, limit: int, pid: int) -> list[dict[str, Any]]:
        self.require_credentials()
        body = await self._get(self._api_url(tags, limit, pid, json_mode=True))
        text = body.decode("utf-8", "replace")
        if "Missing authentication" in text:
            raise Rule34Error("rule34 拒绝匿名访问：需要 api_key + user_id（请检查插件配置）")
        try:
            data = json.loads(text)
        except json.JSONDecodeError as e:
            raise Rule34Error(f"API 返回不是 JSON：{text[:120]}") from e
        if isinstance(data, dict):  # 兼容可能的包装结构
            data = data.get("posts") or []
        if not isinstance(data, list):
            raise Rule34Error("API 返回结构异常")
        return [p for p in data if isinstance(p, dict)]

    # -- 媒体 --------------------------------------------------------------

    async def download(self, url: str) -> tuple[bytes, str]:
        """返回 (bytes, 扩展名)。"""
        max_mb = max(0, int(self.conf.get("max_file_mb", 0) or 0))
        cap = min(HARD_MAX_BYTES, max_mb * 1024 * 1024) if max_mb > 0 else HARD_MAX_BYTES

        session = await self._ensure_session()
        headers = {"Referer": REFERER, "Accept": "*/*"}
        attempts = max(1, int(self.conf.get("max_attempts", 5) or 5))
        last_err = "下载失败"
        for attempt in range(attempts):
            try:
                async with session.get(url, headers=headers, **self._proxy_kwargs()) as resp:
                    if resp.status != 200:
                        last_err = f"下载失败 HTTP {resp.status}"
                    else:
                        length = resp.headers.get("Content-Length", "")
                        if length.isdigit() and int(length) > cap:
                            raise Rule34Error(
                                f"文件过大（{int(length) // 2**20}MB > {cap // 2**20}MB），跳过这张"
                            )
                        data = bytearray()
                        async for chunk in resp.content.iter_chunked(1 << 16):
                            data.extend(chunk)
                            if len(data) > cap:
                                raise Rule34Error("文件超过体积上限，跳过这张")
                        ext = self._guess_ext(url, resp.headers.get("Content-Type", ""))
                        if not ext:
                            raise Rule34Error("未知文件格式，跳过这张")
                        data = bytes(data)
                        if bool(self.conf.get("strict_image_integrity", True)) and ext in IMAGE_EXTS:
                            problem = validate_image_bytes(data, ext)
                            if problem:
                                # 半截图发出去只会被拒（Telegram Image_process_failed / NapCat Highway 921），
                                # 这里当下载失败处理：重试，最后换一张。
                                last_err = f"图片不完整：{problem}（{len(data) // 1024}KB）"
                            else:
                                return data, ext
                        else:
                            return data, ext
            except Rule34Error:
                raise
            except asyncio.TimeoutError:
                last_err = f"下载超时（{self.conf.get('request_timeout')}s）"
            except aiohttp.ClientError as e:
                last_err = f"下载网络错误：{e.__class__.__name__}: {e}"
            if attempt + 1 < attempts:
                await asyncio.sleep(0.6 * (attempt + 1))
        raise Rule34Error(last_err)

    @staticmethod
    def _guess_ext(url: str, content_type: str) -> str:
        suffix = os.path.splitext(urlparse(url).path)[1].lstrip(".").lower()
        if suffix in IMAGE_EXTS or suffix in VIDEO_EXTS:
            return suffix
        ctype = (content_type or "").split(";")[0].strip().lower()
        return {
            "image/jpeg": "jpg",
            "image/png": "png",
            "image/webp": "webp",
            "image/gif": "gif",
            "image/avif": "avif",
            "image/bmp": "bmp",
            "video/mp4": "mp4",
            "video/webm": "webm",
            "video/x-msvideo": "avi",
            "video/quicktime": "mov",
            "video/x-matroska": "mkv",
        }.get(ctype, "")


# ---------------------------------------------------------------------------
# 图片完整性：半截文件发出去必然被平台拒（Telegram: BadRequest Image_process_failed；
# NapCat/QQ: [Highway] httpUpload ... code 921），所以发送前先判一次。
# ---------------------------------------------------------------------------


def image_is_truncated(data: bytes, ext: str = "") -> Optional[str]:
    """只按容器/结束标记判断，不需要第三方库。只抓「少字节」，尾部多出来的填充不算错。"""
    if not data:
        return "0 字节"
    n = len(data)
    if ext == "webp" or (data[:4] == b"RIFF" and data[8:12] == b"WEBP"):
        declared = int.from_bytes(data[4:8], "little") + 8
        if n < declared:
            return f"webp 容器声明 {declared} 字节，实际只有 {n} 字节"
        return None
    if ext in ("jpg", "jpeg") or data[:3] == b"\xff\xd8\xff":
        if data[:3] != b"\xff\xd8\xff":
            return "不是 JPEG"
        if b"\xff\xd9" not in data[-64:]:
            return "JPEG 缺结束标记 FFD9"
        return None
    if ext == "png" or data[:8] == b"\x89PNG\r\n\x1a\n":
        if data[:8] != b"\x89PNG\r\n\x1a\n":
            return "不是 PNG"
        body = data.rstrip(b"\x00")  # 允许尾部 0 填充
        if body[-12:] == b"\x00\x00\x00\x00IEND\xaeB\x60\x82":
            return None  # 标准结尾：IEND + 固定 CRC
        idx = body.rfind(b"IEND")
        if idx < 0:
            return "PNG 缺 IEND 结束块"
        if body[idx + 4 : idx + 8] != b"\xae\x42\x60\x82":
            return "PNG 的 IEND 结束块不完整（尾部被截断）"
        return None
    if ext == "gif" or data[:6] in (b"GIF87a", b"GIF89a"):
        body = data.rstrip(b"\x00")  # 允许尾部 0 填充
        if not body or body[-1] != 0x3B:
            return "GIF 缺结束块 0x3B（结束块应在文件末尾）"
        return None
    return None


def convert_webp_to_jpg(data: bytes) -> tuple[bytes, str]:
    """webp -> jpg。失败（缺 Pillow / 图本身解不开）就原样返回，绝不因为转码把图弄丢。"""
    try:
        import io

        from PIL import Image
    except ImportError:
        return data, "webp"
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
        if img.mode in {"RGBA", "LA", "PA", "P"} or "transparency" in img.info:
            rgba = img.convert("RGBA")
            base = Image.new("RGB", rgba.size, (255, 255, 255))
            base.paste(rgba, mask=rgba.split()[-1])
            img = base
        else:
            img = img.convert("RGB")
        out = io.BytesIO()
        img.save(out, "JPEG", quality=92)
        new = out.getvalue()
    except Exception as exc:  # noqa: BLE001
        logger.debug(f"[{PLUGIN_NAME}] webp->jpg 失败，原样发送：{type(exc).__name__}: {exc}")
        return data, "webp"
    if len(new) < 256:
        return data, "webp"
    return new, "jpg"


def _pillow_decode_check(data: bytes) -> tuple[bool, str]:
    """用 Pillow 真解一次（AstrBot 自带 pillow>=11.2.1）。没有 Pillow 就当通过。"""
    try:
        import io

        from PIL import Image
    except ImportError:
        return True, "pillow 不可用"
    try:
        with Image.open(io.BytesIO(data)) as img:
            fmt = str(img.format or "")
            img.verify()
        with Image.open(io.BytesIO(data)) as img:  # verify() 后实例不可复用，重开一次读像素
            img.load()
            return True, fmt
    except Exception as exc:  # noqa: BLE001
        return False, f"{type(exc).__name__}: {exc}"
    return False, "解码失败"


def validate_image_bytes(data: bytes, ext: str = "") -> Optional[str]:
    """返回 None = 可以发；否则返回原因。"""
    if not data:
        return "0 字节"
    if data[:1] in (b"<", b"{", b"["):
        return "拿到的不是图片（HTML/JSON）"
    problem = image_is_truncated(data, ext)
    if problem:
        return problem
    ok, detail = _pillow_decode_check(data)
    if not ok:
        return f"解码失败（{detail}）"
    return None


# ---------------------------------------------------------------------------
# 事件过滤器
# ---------------------------------------------------------------------------


class KeywordGate(filter.CustomFilter):
    """按插件配置里的 keywords 决定要不要唤醒。

    绝对不能抛异常：AstrBot 的 waking_check 一旦看到 filter 报错，
    会直接把错误文本发到聊天里并终止整个事件（影响其它插件）。
    """

    def filter(self, event: AstrMessageEvent, cfg: AstrBotConfig) -> bool:  # noqa: ARG002
        try:
            if not _ACTIVE_KEYWORDS:
                return False
            text = event.get_message_str() or ""
            low = text.lower()
            if not any(str(kw).lower() in low for kw in _ACTIVE_KEYWORDS):
                return False
            if event.is_private_chat():
                return bool(_ACTIVE_FLAGS.get("enable_private", True))
            if not _ACTIVE_FLAGS.get("enable_group", True):
                return False
            if _ACTIVE_FLAGS.get("group_need_at", True):
                # is_wake_up 在 waking_check 里已由「@机器人 / 唤醒前缀」置位
                return bool(event.is_wake_up())
            return True
        except Exception as e:  # noqa: BLE001
            logger.debug(f"[{PLUGIN_NAME}] keyword gate error: {e}")
            return False


# ---------------------------------------------------------------------------
# 插件
# ---------------------------------------------------------------------------


class R34SetuPlugin(Star):
    """涩图插件：消息含【色图 / 涩图 / 涩涩】时，从 rule34.xxx 的 male_only 随机发图。

    指令：
      /r34      诊断：代理 + api_key + tag 总数 + 一次真实取样
      /r34clear 清空 tag 总数缓存与去重记录

    触发：群聊 @机器人 + 关键词；私聊直接发关键词。
    数量：涩图 x3 / 涩图3 / 3张涩图（上限 max_images）。
    tag 透传：涩图 socks solo_male（英文 token 会拼进查询）。
    """

    def __init__(self, context: Context, config: AstrBotConfig) -> None:
        super().__init__(context)
        self.context = context
        self.config = config
        self.conf = {k: config.get(k, v) for k, v in DEFAULT_CONF.items()}
        self.client = Rule34Client(self.conf)

        self.temp_dir = os.path.join(get_astrbot_temp_path(), "r34_setu")
        self.data_dir = os.path.join(get_astrbot_plugin_data_path(), PLUGIN_NAME)
        os.makedirs(self.temp_dir, exist_ok=True)
        os.makedirs(self.data_dir, exist_ok=True)

        self._seen_file = os.path.join(self.data_dir, "seen_ids.json")
        self.seen_ids: set[int] = set()
        self._taken_names: set[str] = set()
        self._platform_hint: str = ""
        self._sweep_task: asyncio.Task | None = None
        self._sync_runtime()
        self._load_seen()

    # -- 配置与生命周期 ----------------------------------------------------

    def _sync_runtime(self) -> None:
        """把插件配置快照同步给 KeywordGate（filter 拿不到插件自己的配置）。"""
        global _ACTIVE_KEYWORDS, _ACTIVE_FLAGS  # noqa: PLW0603
        self.conf = {k: self.config.get(k, v) for k, v in DEFAULT_CONF.items()}
        self.client.conf = self.conf
        keywords = [str(k).strip() for k in self._as_list(self.conf.get("keywords"))]
        _ACTIVE_KEYWORDS = [k for k in keywords if k] or list(DEFAULT_CONF["keywords"])
        _ACTIVE_FLAGS = {
            "enable_group": bool(self.conf.get("enable_group", True)),
            "group_need_at": bool(self.conf.get("group_need_at", True)),
            "enable_private": bool(self.conf.get("enable_private", True)),
        }

    @staticmethod
    def _as_list(value: Any) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            return [t for t in re.split(r"[,\s]+", value) if t]
        if isinstance(value, (list, tuple, set)):
            return [str(t) for t in value]
        return [str(value)]

    # -- 平台适配（Telegram 对 Image 走 send_photo：服务端重编码，比 QQ 更容易拒图） --

    def _is_telegram(self) -> bool:
        return "telegram" in (self._platform_hint or "")

    def _fit_platform_size(self, data: bytes, ext: str) -> tuple[bytes, str, str]:
        """返回 (字节, 扩展名, 跳过原因)。只对 Telegram 的图片生效；gif 交给 send_animation 不动。
        webp 先转 jpg（send_photo 对 webp、尤其动图 webp 常判 Image_process_failed），
        再压进 send_photo 的 10MB 上限（telegram_max_mb 可覆盖）。"""
        if not self._is_telegram() or ext == "gif" or ext not in IMAGE_EXTS:
            return data, ext, ""
        if ext == "webp" and bool(self.conf.get("auto_webp_to_jpg", True)):
            data, ext = convert_webp_to_jpg(data)
        try:
            mb = int(self.conf.get("telegram_max_mb") or 0)
        except (TypeError, ValueError):
            mb = 0
        limit = mb * 1024 * 1024 if mb > 0 else TELEGRAM_PHOTO_LIMIT
        if len(data) <= limit:
            return data, ext, ""
        try:
            import io

            from PIL import Image
        except ImportError:
            return data, ext, f"这张 {len(data) // 1024}KB 超过 Telegram 上限，环境里没有 Pillow 可压缩"
        try:
            img = Image.open(io.BytesIO(data))
            img.load()
            scale = 1.0
            for _ in range(4):
                w, h = img.size
                cur = (
                    img
                    if scale >= 1.0
                    else img.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.LANCZOS)
                )
                src = cur.convert("RGB") if cur.mode not in {"RGB", "L"} else cur
                for quality in (90, 80, 70, 60):
                    out = io.BytesIO()
                    src.save(out, "JPEG", quality=quality)
                    blob = out.getvalue()
                    if len(blob) <= limit:
                        logger.info(
                            f"[{PLUGIN_NAME}] Telegram 体积适配：{len(data) // 1024}KB -> "
                            f"{len(blob) // 1024}KB（jpg q{quality}, scale {scale:.2f}）"
                        )
                        return blob, "jpg", ""
                scale *= 0.8
        except Exception as exc:  # noqa: BLE001
            return data, ext, f"压缩失败（{type(exc).__name__}: {exc}），这张 {len(data) // 1024}KB 超过 Telegram 上限"
        return data, ext, f"压到 {len(data) // 1024}KB 之后仍超过 Telegram 上限，换一张"

    async def initialize(self) -> None:
        self._sweep_task = asyncio.create_task(self._sweep_temp())

    async def terminate(self) -> None:
        if self._sweep_task is not None:
            self._sweep_task.cancel()
        self._save_seen()
        await self.client.close()

    async def finalize(self) -> None:  # 兼容旧版本 AstrBot
        await self.terminate()

    async def _sweep_temp(self) -> None:
        """兜底清理残留临时文件（正常情况 AstrBot 发送后会自己删）。"""
        ttl = max(1, int(self.conf.get("temp_ttl_minutes", 30) or 30)) * 60
        deadline = time.time() - ttl
        try:
            for name in os.listdir(self.temp_dir):
                path = os.path.join(self.temp_dir, name)
                try:
                    if os.path.isfile(path) and os.path.getmtime(path) < deadline:
                        os.remove(path)
                except OSError:
                    pass
        except OSError as e:
            logger.debug(f"[{PLUGIN_NAME}] temp sweep skipped: {e}")

    # -- 去重 --------------------------------------------------------------

    def _load_seen(self) -> None:
        if not self.conf.get("dedup", True):
            return
        try:
            with open(self._seen_file, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list):
                self.seen_ids = {int(i) for i in data if str(i).lstrip("-").isdigit()}
        except (OSError, ValueError):
            self.seen_ids = set()

    def _save_seen(self) -> None:
        if not self.conf.get("dedup", True):
            return
        try:
            with open(self._seen_file, "w", encoding="utf-8") as f:
                json.dump(sorted(self.seen_ids)[-4000:], f)
        except OSError as e:
            logger.debug(f"[{PLUGIN_NAME}] save seen_ids failed: {e}")

    # -- 主处理器 ----------------------------------------------------------

    @filter.custom_filter(KeywordGate, False)
    async def on_keyword(self, event: AstrMessageEvent):
        """关键词命中 → 随机取图并发送。"""
        try:
            self._sync_runtime()
            self._taken_names.clear()
            try:
                self._platform_hint = str(event.get_platform_name() or "").lower()
            except Exception:  # noqa: BLE001
                self._platform_hint = ""
            parsed = parse_request(
                event.get_message_str() or "",
                _ACTIVE_KEYWORDS,
                int(self.conf.get("max_images", 3) or 3),
            )
            if parsed is None:
                return
            need, extra_tags = parsed
            tags = build_tag_query(
                self._as_list(self.conf.get("base_tags")) or ["male_only"],
                extra_tags,
                self._as_list(self.conf.get("exclude_tags")),
                str(self.conf.get("require_rating", "") or ""),
                bool(self.conf.get("content_guard", True)),
            )
        except TagPolicyError as e:
            logger.info(f"[{PLUGIN_NAME}] {e}")
            if self.conf.get("error_notice", True):
                yield event.plain_result(f"⚠️ {e}")
            return
        except Exception as e:  # noqa: BLE001
            logger.exception(f"[{PLUGIN_NAME}] 解析请求失败")
            if self.conf.get("error_notice", True):
                yield event.plain_result(f"⚠️ 解析失败：{e}")
            return

        try:
            picked = await self._collect(tags, need)
        except Rule34Error as e:
            logger.warning(f"[{PLUGIN_NAME}] tags={tags!r} 取图失败: {e}")
            if self.conf.get("error_notice", True):
                yield event.plain_result(f"🚫 涩图获取失败：{e}")
            return
        except Exception as e:  # noqa: BLE001
            logger.exception(f"[{PLUGIN_NAME}] 未预期错误")
            if self.conf.get("error_notice", True):
                yield event.plain_result(f"🚫 涩图获取失败：{e.__class__.__name__}")
            return

        if not picked:
            if self.conf.get("error_notice", True):
                yield event.plain_result(f"🚫 tag `{tags}` 下没取到可用图片（筛选条件太严或重试用完）")
            return

        transfer = str(self.conf.get("image_transfer", "file") or "file").lower()
        mode = str(self.conf.get("send_mode", "image") or "image").strip().lower()
        # 转发模式下卡片里的图走 base64，不写临时文件（白写一遍还留下痕迹）
        forward_ok = mode in ("forward", "node", "合并转发") and self._forward_supported(event)
        images: list[Any] = []
        videos: list[dict[str, Any]] = []
        notes: list[str] = []
        for item in picked:
            if item["note"]:
                notes.append(item["note"])
            if item["ext"] in VIDEO_EXTS:
                videos.append(item)
                continue
            if forward_ok:
                continue
            if transfer == "base64":
                images.append(self._image_from_bytes(item["data"]))
                continue
            path = self._write_temp(item)
            if not path:
                continue
            images.append(Comp.Image.fromFileSystem(path))
            self._track(event, path)

        forward_items = [i for i in picked if i["ext"] not in VIDEO_EXTS and i.get("data")] if forward_ok else []
        if not forward_items and not images and not videos:
            if self.conf.get("error_notice", True):
                yield event.plain_result("🚫 图片准备好了但发送失败（写临时文件出错）")
            return

        if self.conf.get("stop_event", True):
            event.stop_event()  # 不让 LLM 再回一条
        self._save_seen()

        def send_plain_images() -> list[Any]:
            """退回直接发图：转发模式下这些组件还没构建，现场补一遍。"""
            built: list[Any] = []
            for item in forward_items or picked:
                if item["ext"] in VIDEO_EXTS:
                    continue
                path = self._write_temp(item)
                if not path:
                    continue
                built.append(Comp.Image.fromFileSystem(path))
                self._track(event, path)
            if self.conf.get("send_caption", False) and notes:
                return [Comp.Plain(text=" · ".join(notes)), *built]
            return built

        def plain_images() -> list[Any]:
            chain = images
            if self.conf.get("send_caption", False) and notes:
                chain = [Comp.Plain(text=" · ".join(notes)), *images]
            return chain

        if forward_ok and forward_items:
            try:
                async for out in self._send_forward(event, forward_items, notes):
                    yield out
            except Exception as e:  # noqa: BLE001
                logger.warning(f"[{PLUGIN_NAME}] 合并转发失败，退回直接发图：{type(e).__name__}: {e}")
                fallback = send_plain_images()
                if fallback:
                    yield event.chain_result(fallback)
        elif images:
            yield event.chain_result(plain_images())

        # 视频单独发：QQ 对「一条消息里既有图又有视频」支持不稳定
        for item in videos:
            if transfer == "base64":
                try:
                    comp = Comp.Video.fromBase64(base64.b64encode(item["data"]).decode())
                except Exception as e:  # noqa: BLE001
                    logger.error(f"[{PLUGIN_NAME}] 视频 base64 失败: {e}")
                    continue
                yield event.chain_result([comp])
                continue
            path = self._write_temp(item)
            if not path:
                continue
            yield event.chain_result([Comp.Video.fromFileSystem(path)])
            self._track(event, path)

    FORWARD_CAPABLE = ("aiocqhttp", "onebot", "napcat")

    def _forward_supported(self, event: AstrMessageEvent) -> bool:
        """合并转发（Node/Nodes）只有 OneBot 系协议端认。"""
        try:
            from astrbot.api.message_components import Node, Nodes  # noqa: F401
        except Exception:
            return False
        try:
            name = str(event.get_platform_name() or "").lower()
        except Exception:
            name = ""
        if not name:
            return True
        return any(k in name for k in self.FORWARD_CAPABLE)

    def _forward_identity(self, event: AstrMessageEvent) -> tuple[str, str]:
        nick = str(self.conf.get("forward_name", "") or "").strip() or "图集"
        uin = str(self.conf.get("forward_uin", "") or "").strip()
        if not uin:
            try:
                uin = str(event.get_self_id() or "0")
            except Exception:
                uin = "0"
        return nick, uin

    async def _send_forward(self, event: AstrMessageEvent, items: list[dict[str, Any]], notes: list[str]):
        from astrbot.api.message_components import Image, Node, Nodes, Plain

        nick, uin = self._forward_identity(event)
        layout = str(self.conf.get("forward_layout", "single") or "single").strip().lower()
        want_caption = bool(self.conf.get("send_caption", False))

        def one_node(pieces: list[Any]) -> Any:
            return Node(content=pieces, name=nick, uin=uin)

        def pieces_for(item: dict[str, Any]) -> list[Any]:
            parts: list[Any] = [Image.fromBase64(base64.b64encode(item["data"]).decode())]
            if want_caption and item.get("note"):
                parts.insert(0, Plain(text=str(item["note"])))
            return parts

        if layout in ("each", "per_image", "每图一页"):
            nodes = [one_node(pieces_for(item)) for item in items]
        else:
            merged: list[Any] = []
            for item in items:
                merged.extend(pieces_for(item))
            nodes = [one_node(merged)]
        yield event.chain_result([Nodes(nodes)])

    @staticmethod
    def _track(event: AstrMessageEvent, path: str) -> None:
        """旧版 AstrBot 没有 track_temporary_local_file；没有也没关系，兜底清扫会删。"""
        tracker = getattr(event, "track_temporary_local_file", None)
        if callable(tracker):
            try:
                tracker(path)
            except Exception as e:  # noqa: BLE001
                logger.debug(f"[{PLUGIN_NAME}] track temp file failed: {e}")

    @staticmethod
    def _image_from_bytes(data: bytes) -> Any:
        try:
            return Comp.Image.fromBytes(data)
        except AttributeError:  # 很旧的 AstrBot 只有 fromBase64
            return Comp.Image.fromBase64(base64.b64encode(data).decode())

    def _write_temp(self, item: dict[str, Any]) -> str | None:
        mode = str(self.conf.get("file_name_mode") or "camera")
        name = build_file_name(item, mode)
        base, _, ext = name.partition(".")
        bump = 2
        while (name in self._taken_names or os.path.exists(os.path.join(self.temp_dir, name))) and bump < 12:
            name = f"{base}_{bump}.{ext}" if mode == "keep" else build_file_name(item, mode)
            bump += 1
        self._taken_names.add(name)
        path = os.path.join(self.temp_dir, name)
        try:
            with open(path, "wb") as f:
                f.write(item["data"])
            return path
        except OSError as e:
            logger.error(f"[{PLUGIN_NAME}] 写临时文件失败: {e}")
            return None

    async def _collect(self, tags: str, need: int) -> list[dict[str, Any]]:
        """随机取样并下载。返回 [{"id", "ext", "data", "note"}, ...]。"""
        count = await self.client.post_count(tags)
        if count <= 0:
            raise Rule34Error(f"tag `{tags}` 命中 0 条")

        attempts = max(1, int(self.conf.get("max_attempts", 5) or 5))
        dedup_user = bool(self.conf.get("dedup", True))
        # 池子很小的 tag（实测 `male_only xxx` 只有 5 条）配上去重，问几次之后会全部「已发过」
        # 而永远取不到图 —— 这种 tag 直接允许重复。
        dedup = dedup_user and count > max(100, need * 20)
        if dedup_user and not dedup:
            logger.debug(f"[{PLUGIN_NAME}] tag `{tags}` 只有 {count} 条，太小，本次忽略去重记录")
        allow_gif = bool(self.conf.get("allow_gif", True))
        allow_video = bool(self.conf.get("allow_video", True))
        mode = str(self.conf.get("media_mode", "original") or "original").lower()
        require_active = bool(self.conf.get("require_active_status", False))
        caption = bool(self.conf.get("send_caption", False))

        picked: list[dict[str, Any]] = []
        skipped: list[str] = []

        for _ in range(attempts):
            if len(picked) >= need:
                break
            want = max(1, need - len(picked))
            limit = min(100, want)
            # pid 是页码，上限 = 总数 / limit，越界只会拿到空页
            pid = random.randint(0, max(0, (count - limit) // max(1, limit)))
            posts = await self.client.fetch_posts(tags, limit, pid)
            if not posts:
                skipped.append(f"pid={pid} 空页")
                self.client.invalidate_count(tags)
                count = await self.client.post_count(tags)
                if count <= 0:
                    break
                continue

            for post in posts:
                if len(picked) >= need:
                    break
                reason = self._reject_post(post, dedup, allow_gif, allow_video, require_active)
                if reason:
                    skipped.append(reason)
                    continue
                url = self._media_url(post, mode)
                if not url:
                    skipped.append("帖子缺少 file_url")
                    continue
                try:
                    data, ext = await self.client.download(url)
                except Rule34Error as e:
                    skipped.append(str(e))
                    continue
                data, ext, too_big = self._fit_platform_size(data, ext)
                if too_big:
                    skipped.append(too_big)
                    continue
                # 发送前的最后一道闸：不管字节来自哪里，必须是完整图片
                if ext in IMAGE_EXTS:
                    problem = validate_image_bytes(data, ext)
                    if problem:
                        skipped.append(f"图片不完整：{problem}（{len(data) // 1024}KB）")
                        continue
                post_id = int(post.get("id") or 0)
                if dedup and post_id:
                    self.seen_ids.add(post_id)
                picked.append(
                    {
                        "id": post_id,
                        "ext": ext,
                        "data": data,
                        "note": f"#{post_id} {post.get('width')}x{post.get('height')}" if caption else "",
                    }
                )

        if skipped:
            logger.info(f"[{PLUGIN_NAME}] tags={tags!r} 跳过: {skipped[:8]}")
        return picked

    def _reject_post(
        self,
        post: dict[str, Any],
        dedup: bool,
        allow_gif: bool,
        allow_video: bool,
        require_active: bool,
    ) -> str:
        post_id = int(post.get("id") or 0)
        if dedup and post_id and post_id in self.seen_ids:
            return f"#{post_id} 已发过"
        if require_active and str(post.get("status", "")).lower() != "active":
            return f"#{post_id} status={post.get('status')}"
        ext = os.path.splitext(urlparse(str(post.get("file_url") or "")).path)[1].lstrip(".").lower()
        if ext == "gif" and not allow_gif:
            return f"#{post_id} gif 已禁用"
        if ext in VIDEO_EXTS and not allow_video:
            return f"#{post_id} 视频已禁用"
        if ext and ext not in IMAGE_EXTS and ext not in VIDEO_EXTS:
            return f"#{post_id} 不支持 .{ext}"
        return ""

    @staticmethod
    def _media_url(post: dict[str, Any], mode: str) -> str:
        if mode == "sample":
            return str(post.get("sample_url") or post.get("file_url") or "")
        if mode == "preview":
            return str(post.get("preview_url") or post.get("file_url") or "")
        return str(post.get("file_url") or "")

    # -- 诊断指令 ----------------------------------------------------------

    def _tags_from_config(self) -> str:
        return build_tag_query(
            self._as_list(self.conf.get("base_tags")) or ["male_only"],
            [],
            self._as_list(self.conf.get("exclude_tags")),
            str(self.conf.get("require_rating", "") or ""),
            bool(self.conf.get("content_guard", True)),
        )

    @filter.command("r34")
    async def cmd_diagnose(self, event: AstrMessageEvent):
        """检查代理、api_key、tag 总数，并做一次真实取样与下载。"""
        self._sync_runtime()
        tags = self._tags_from_config()
        proxy = self.client.proxy() or "（未配置，直连）"
        try:
            t0 = time.monotonic()
            count = await self.client.post_count(tags)
            t_api = time.monotonic() - t0
            posts = await self.client.fetch_posts(tags, 1, random.randint(0, max(0, count - 1)))
            sample = posts[0] if posts else None
        except Rule34Error as e:
            yield event.plain_result(f"❌ rule34 诊断失败\n代理: {proxy}\ntag: {tags}\n原因: {e}")
            return
        except Exception as e:  # noqa: BLE001
            logger.exception(f"[{PLUGIN_NAME}] 诊断异常")
            yield event.plain_result(f"❌ 诊断异常：{e.__class__.__name__}: {e}")
            return

        if not sample:
            yield event.plain_result(f"⚠️ tag `{tags}` 总数 {count}，但取样为空（pid 越界？）\n代理: {proxy}")
            return

        url = self._media_url(sample, str(self.conf.get("media_mode", "original")))
        t1 = time.monotonic()
        try:
            data, ext = await self.client.download(url)
            size = f"{len(data) / 2**20:.2f}MB"
        except Rule34Error as e:
            size = f"下载失败：{e}"
            ext = os.path.splitext(urlparse(url).path)[1].lstrip(".")
        dl = time.monotonic() - t1

        yield event.plain_result(
            "🔧 rule34 诊断\n"
            f"代理: {proxy}\n"
            f"tag: {tags}\n"
            f"命中总数: {count:,}\n"
            f"API 延迟: {t_api:.2f}s · 下载延迟: {dl:.2f}s\n"
            f"样本: #{sample.get('id')} {sample.get('width')}x{sample.get('height')} "
            f".{ext} {sample.get('rating')}/{sample.get('status')} {size}"
        )

    @filter.command("r34clear")
    async def cmd_clear(self, event: AstrMessageEvent):
        """清空 tag 总数缓存与去重记录。"""
        self.client.clear_cache()
        self.seen_ids.clear()
        try:
            if os.path.exists(self._seen_file):
                os.remove(self._seen_file)
        except OSError:
            pass
        yield event.plain_result("✅ 已清空缓存与去重记录")
