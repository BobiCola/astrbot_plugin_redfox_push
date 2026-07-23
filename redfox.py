from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import aiohttp


BASE_URL = "https://redfox.hk"


@dataclass(frozen=True)
class Work:
    platform: str
    work_id: str
    title: str
    description: str
    url: str
    cover_url: str
    author: str
    publish_time: str
    like_count: int


@dataclass(frozen=True)
class MediaInfo:
    video_url: str
    image_urls: tuple[str, ...]
    cover_url: str


PLATFORMS: dict[str, dict[str, Any]] = {
    "douyin": {
        "label": "抖音",
        "path": "/story/api/dyData/searchArticle",
        "list_path": ("data", "list"),
        "id": ("workId",),
        "title": ("title",),
        "description": ("content",),
        "url": ("workUrl",),
        "cover": ("coverUrl",),
        "author": ("accountName",),
        "publish_time": ("publishTime",),
        "likes": ("likeCount",),
    },
    "xiaohongshu": {
        "label": "小红书",
        "path": "/story/api/xhsUser/searchArticle",
        "list_path": ("data", "list"),
        "id": ("workId",),
        "title": ("workTitle",),
        "description": ("workDesc",),
        "url": ("workUrl",),
        "cover": ("coverUrl",),
        "author": ("accountNickname",),
        "publish_time": ("workPublishTime",),
        "likes": ("workLikedCount",),
    },
    "gongzhonghao": {
        "label": "公众号",
        "path": "/story/api/gzhData/searchArticle",
        "list_path": ("data", "list"),
        "id": ("workUuid", "workUrl"),
        "title": ("title",),
        "description": ("summary",),
        "url": ("workUrl",),
        "cover": ("coverUrl",),
        "author": ("author",),
        "publish_time": ("publishTime",),
        "likes": ("likeCount",),
    },
    "bilibili": {
        "label": "哔哩哔哩",
        "path": "/story/api/bili/data/workSearch",
        "list_path": ("data", "workList"),
        "id": ("bvId",),
        "title": ("title",),
        "description": ("description",),
        "url": ("url",),
        "cover": ("picUrl",),
        "author": ("author",),
        "publish_time": ("created",),
        "likes": ("likeCount",),
    },
    "jinritoutiao": {
        "label": "今日头条",
        "path": "/story/api/toutiao/searchWork",
        "list_path": ("data",),
        "id": ("opusId",),
        "title": ("title",),
        "description": ("description",),
        "url": ("opusUrl",),
        "cover": ("coverUrl",),
        "author": ("nickname",),
        "publish_time": ("publishTime",),
        "likes": ("likeCount", "diggCount"),
    },
}


def _first(item: dict[str, Any], names: tuple[str, ...], default: Any = "") -> Any:
    for name in names:
        value = item.get(name)
        if value is not None and value != "":
            return value
    return default


def _integer(value: Any) -> int:
    try:
        if isinstance(value, str):
            value = value.replace(",", "").strip()
        return int(float(value or 0))
    except (TypeError, ValueError):
        return 0


def _nested(payload: Any, path: tuple[str, ...]) -> Any:
    value = payload
    for key in path:
        if not isinstance(value, dict):
            return []
        value = value.get(key)
    return value


def parse_publish_datetime(value: Any, now: datetime | None = None) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    now = now or datetime.now().astimezone()
    try:
        timestamp = float(text)
        if timestamp > 10_000_000_000:
            timestamp /= 1000
        return datetime.fromtimestamp(timestamp, tz=now.tzinfo)
    except (OverflowError, OSError, ValueError):
        pass
    normalized = text.replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(normalized)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=now.tzinfo)
        return parsed.astimezone(now.tzinfo)
    except ValueError:
        pass
    for pattern in ("%Y/%m/%d %H:%M:%S", "%Y/%m/%d", "%Y年%m月%d日 %H:%M"):
        try:
            return datetime.strptime(text, pattern).replace(tzinfo=now.tzinfo)
        except ValueError:
            continue
    return None


def is_published_today(work: Work, now: datetime | None = None) -> bool:
    now = now or datetime.now().astimezone()
    published = parse_publish_datetime(work.publish_time, now)
    return published is not None and published.date() == now.date()


def build_request(platform: str, config: dict[str, Any]) -> dict[str, Any]:
    keyword = str(config.get("keyword", "")).strip()
    if platform == "bilibili":
        return {
            "keyword": keyword,
            "page": str(max(1, _integer(config.get("page", 1)))),
            "pageSize": min(50, max(1, _integer(config.get("page_size", 20)))),
            "order": config.get("order", "time"),
        }
    payload: dict[str, Any] = {
        "keyword": keyword,
        "offset": _integer(config.get("offset", 0)),
    }
    if platform in {"douyin", "xiaohongshu", "gongzhonghao"}:
        payload["sortType"] = config.get(
            "sort_type", "_0" if platform == "gongzhonghao" else "default"
        )
    if platform == "jinritoutiao":
        payload["offset"] = str(payload["offset"])
    return payload


def normalize_works(platform: str, payload: dict[str, Any]) -> list[Work]:
    spec = PLATFORMS[platform]
    raw_items = _nested(payload, spec["list_path"])
    if not isinstance(raw_items, list):
        return []
    works: list[Work] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        work_id = str(_first(item, spec["id"])).strip()
        if not work_id:
            continue
        url = str(_first(item, spec["url"])).strip()
        if platform == "bilibili" and not url:
            url = f"https://www.bilibili.com/video/{work_id}"
        works.append(
            Work(
                platform=platform,
                work_id=work_id,
                title=str(_first(item, spec["title"], "无标题")).strip(),
                description=str(_first(item, spec["description"])).strip(),
                url=url,
                cover_url=str(_first(item, spec["cover"])).strip(),
                author=str(_first(item, spec["author"])).strip(),
                publish_time=str(_first(item, spec["publish_time"])).strip(),
                like_count=_integer(_first(item, spec["likes"], 0)),
            )
        )
    return sorted(works, key=lambda work: work.like_count, reverse=True)


class RedFoxClient:
    def __init__(self, api_key: str, timeout_seconds: int = 30):
        self.api_key = api_key
        self.timeout = aiohttp.ClientTimeout(total=max(5, timeout_seconds))
        self.session: aiohttp.ClientSession | None = None

    async def start(self) -> None:
        if self.session is None or self.session.closed:
            self.session = aiohttp.ClientSession(timeout=self.timeout)

    async def close(self) -> None:
        if self.session and not self.session.closed:
            await self.session.close()

    async def search(self, platform: str, config: dict[str, Any]) -> list[Work]:
        if platform not in PLATFORMS:
            raise ValueError(f"不支持的平台: {platform}")
        await self.start()
        assert self.session is not None
        url = BASE_URL + PLATFORMS[platform]["path"]
        headers = {
            "REDFOX_API_KEY": self.api_key,
            "Content-Type": "application/json",
        }
        async with self.session.post(
            url, headers=headers, json=build_request(platform, config)
        ) as response:
            text = await response.text()
            if response.status >= 400:
                raise RuntimeError(f"HTTP {response.status}: {text[:300]}")
            try:
                payload = await response.json(content_type=None)
            except ValueError as exc:
                raise RuntimeError(f"RedFox 返回了非 JSON 内容: {text[:300]}") from exc
        if payload.get("code") != 2000:
            raise RuntimeError(
                f"RedFox 错误 {payload.get('code')}: {payload.get('msg', '未知错误')}"
            )
        return normalize_works(platform, payload)

    async def parse_media(self, work_url: str) -> MediaInfo:
        await self.start()
        assert self.session is not None
        headers = {
            "REDFOX_API_KEY": self.api_key,
            "Content-Type": "application/json",
        }
        async with self.session.post(
            BASE_URL + "/story/api/parseWork/parse",
            headers=headers,
            json={"url": work_url},
        ) as response:
            text = await response.text()
            if response.status >= 400:
                raise RuntimeError(f"媒体解析 HTTP {response.status}: {text[:300]}")
            try:
                payload = await response.json(content_type=None)
            except ValueError as exc:
                raise RuntimeError(f"媒体解析返回非 JSON 内容: {text[:300]}") from exc
        if payload.get("code") != 2000:
            raise RuntimeError(
                f"媒体解析错误 {payload.get('code')}: {payload.get('msg', '未知错误')}"
            )
        data = payload.get("data")
        if not isinstance(data, dict):
            data = {}
        image_urls = data.get("imageUrls", [])
        if isinstance(image_urls, str):
            try:
                import json

                image_urls = json.loads(image_urls)
            except (TypeError, ValueError):
                image_urls = [image_urls] if image_urls.startswith("http") else []
        if not isinstance(image_urls, list):
            image_urls = []
        return MediaInfo(
            video_url=str(data.get("videoUrl") or ""),
            image_urls=tuple(
                str(url) for url in image_urls if str(url).startswith(("http://", "https://"))
            ),
            cover_url=str(data.get("cover") or ""),
        )

    async def download(
        self,
        url: str,
        directory: Path,
        stem: str,
        max_bytes: int,
    ) -> Path:
        await self.start()
        assert self.session is not None
        directory.mkdir(parents=True, exist_ok=True)
        async with self.session.get(url) as response:
            if response.status >= 400:
                raise RuntimeError(f"下载媒体 HTTP {response.status}")
            content_length = _integer(response.headers.get("Content-Length"))
            if content_length and content_length > max_bytes:
                raise RuntimeError(f"媒体文件超过 {max_bytes // 1024 // 1024}MB 限制")
            content_type = response.headers.get("Content-Type", "").split(";", 1)[0]
            suffix_map = {
                "video/mp4": ".mp4",
                "video/webm": ".webm",
                "image/jpeg": ".jpg",
                "image/png": ".png",
                "image/webp": ".webp",
                "image/gif": ".gif",
            }
            suffix = suffix_map.get(content_type)
            if not suffix:
                candidate = Path(urlparse(url).path).suffix.lower()
                suffix = candidate if candidate in {
                    ".mp4", ".webm", ".jpg", ".jpeg", ".png", ".webp", ".gif"
                } else ".bin"
            target = directory / f"{stem}{suffix}"
            temporary = directory / f"{stem}{suffix}.part"
            size = 0
            with temporary.open("wb") as file:
                async for chunk in response.content.iter_chunked(256 * 1024):
                    size += len(chunk)
                    if size > max_bytes:
                        file.close()
                        temporary.unlink(missing_ok=True)
                        raise RuntimeError(
                            f"媒体文件超过 {max_bytes // 1024 // 1024}MB 限制"
                        )
                    file.write(chunk)
            temporary.replace(target)
            return target
