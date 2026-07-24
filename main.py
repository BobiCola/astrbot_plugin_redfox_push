from __future__ import annotations

import asyncio
from dataclasses import asdict
from datetime import datetime, timedelta
from pathlib import Path
import shutil
from typing import Any

import astrbot.api.message_components as Comp
from astrbot.api import AstrBotConfig, logger
from astrbot.api.event import AstrMessageEvent, MessageChain, filter
from astrbot.api.star import Context, Star
from astrbot.api.web import error_response, json_response, request
from astrbot.core.utils.astrbot_path import get_astrbot_data_path

from .local_downloader import LocalDownloadError, YtDlpDownloader
from .redfox import PLATFORMS, RedFoxClient, Work, is_published_today
from .scheduling import next_run

PLUGIN_NAME = "astrbot_plugin_redfox_push"


class RedFoxPushPlugin(Star):
    def __init__(self, context: Context, config: AstrBotConfig):
        super().__init__(context)
        self.config = config
        self.client = RedFoxClient(
            str(config.get("api_key", "")).strip(),
            int(config.get("request_timeout_seconds", 30)),
        )
        self._tasks: dict[str, asyncio.Task] = {}
        self._stopping = False
        self._started = False
        self._scheduler_state: dict[str, dict[str, Any]] = {
            platform: {
                "next_run": "",
                "last_run": "",
                "last_result": "尚未运行",
                "last_error": "",
            }
            for platform in PLATFORMS
        }
        self._run_locks = {platform: asyncio.Lock() for platform in PLATFORMS}
        self._start_lock = asyncio.Lock()
        self._cache_lock = asyncio.Lock()
        self._cache_root = (
            Path(get_astrbot_data_path()) / "plugin_data" / PLUGIN_NAME / "cache"
        )
        context.register_web_api(
            f"/{PLUGIN_NAME}/daily",
            self.web_daily,
            ["GET"],
            "获取今日拉取作品",
        )
        context.register_web_api(
            f"/{PLUGIN_NAME}/refresh",
            self.web_refresh,
            ["POST"],
            "立即拉取平台作品",
        )
        context.register_web_api(
            f"/{PLUGIN_NAME}/push",
            self.web_push,
            ["POST"],
            "推送指定作品",
        )
        try:
            self._bootstrap_task: asyncio.Task | None = asyncio.create_task(
                self._bootstrap(),
                name="redfox-push-bootstrap",
            )
        except RuntimeError:
            self._bootstrap_task = None

    async def _bootstrap(self) -> None:
        await self._cleanup_old_cache()
        await self._ensure_started()

    @filter.on_astrbot_loaded()
    async def on_astrbot_loaded(self):
        """AstrBot 完成初始化后启动所有平台调度器。"""
        await self._bootstrap()

    async def _ensure_started(self) -> None:
        async with self._start_lock:
            if self._started:
                return
            await self.client.start()
            self._started = True
            for platform in PLATFORMS:
                platform_config = self._platform_config(platform)
                if platform_config.get("enabled") and str(
                    platform_config.get("keyword", "")
                ).strip():
                    self._tasks[platform] = asyncio.create_task(
                        self._scheduler_loop(platform),
                        name=f"redfox-push-{platform}",
                    )

    def _platform_config(self, platform: str) -> dict[str, Any]:
        value = self.config.get(platform, {})
        return value if isinstance(value, dict) else {}

    async def _scheduler_loop(self, platform: str) -> None:
        first_run = True
        while not self._stopping:
            try:
                now = datetime.now().astimezone()
                if first_run and self.config.get("run_on_startup", True):
                    platform_index = list(PLATFORMS).index(platform)
                    delay_seconds = max(
                        1, int(self.config.get("startup_delay_seconds", 15))
                    ) + platform_index * 10
                    run_at = now + timedelta(seconds=delay_seconds)
                else:
                    run_at = next_run(now, self._platform_config(platform))
                first_run = False
                state = self._scheduler_state[platform]
                state["next_run"] = run_at.isoformat(timespec="seconds")
                delay = max(1.0, (run_at - datetime.now().astimezone()).total_seconds())
                logger.info(
                    "[RedFox推送] %s 下次运行: %s",
                    PLATFORMS[platform]["label"],
                    run_at.isoformat(timespec="seconds"),
                )
                await asyncio.sleep(delay)
                state["last_run"] = datetime.now().astimezone().isoformat(
                    timespec="seconds"
                )
                state["last_error"] = ""
                try:
                    work = await self._search_and_push(platform)
                    state["last_result"] = (
                        f"已推送：{work.title}"
                        if work
                        else "没有当天发布且未发送的作品"
                    )
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    state["last_result"] = "运行失败"
                    state["last_error"] = str(exc)
                    logger.exception("[RedFox推送] %s 自动运行失败", platform)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("[RedFox推送] %s 调度失败", platform)
                self._scheduler_state[platform]["last_error"] = "调度器异常"
                await asyncio.sleep(60)

    async def _history(self, platform: str) -> list[str]:
        value = await self.get_kv_data(f"sent:{platform}", [])
        return [str(item) for item in value] if isinstance(value, list) else []

    async def _remember(self, platform: str, work_id: str) -> None:
        history = await self._history(platform)
        if work_id in history:
            history.remove(work_id)
        history.append(work_id)
        limit = max(100, int(self.config.get("history_limit", 5000)))
        await self.put_kv_data(f"sent:{platform}", history[-limit:])

    @staticmethod
    def _today() -> str:
        return datetime.now().astimezone().date().isoformat()

    async def _daily_items(self) -> list[dict[str, Any]]:
        value = await self.get_kv_data(f"daily:{self._today()}", [])
        return value if isinstance(value, list) else []

    async def _store_daily(self, works: list[Work]) -> None:
        if not works:
            return
        items = await self._daily_items()
        by_key = {
            f"{item.get('platform')}:{item.get('work_id')}": item
            for item in items
            if isinstance(item, dict)
        }
        fetched_at = datetime.now().astimezone().isoformat(timespec="seconds")
        for work in works:
            item = asdict(work)
            item["fetched_at"] = fetched_at
            by_key[f"{work.platform}:{work.work_id}"] = item
        merged = sorted(
            by_key.values(),
            key=lambda item: (
                str(item.get("platform", "")),
                -int(item.get("like_count", 0) or 0),
            ),
        )
        await self.put_kv_data(f"daily:{self._today()}", merged)

    async def _daily_payload(self) -> dict[str, Any]:
        items = await self._daily_items()
        sent_by_platform = {
            platform: set(await self._history(platform)) for platform in PLATFORMS
        }
        result = []
        for item in items:
            if not isinstance(item, dict):
                continue
            row = dict(item)
            row["sent"] = str(row.get("work_id")) in sent_by_platform.get(
                str(row.get("platform")), set()
            )
            row["platform_label"] = PLATFORMS.get(
                str(row.get("platform")), {}
            ).get("label", row.get("platform", "未知"))
            result.append(row)
        result.sort(key=lambda item: int(item.get("like_count", 0) or 0), reverse=True)
        return {
            "date": self._today(),
            "target_configured": bool(self._target_umo()),
            "items": result,
            "platforms": [
                {
                    "code": code,
                    "label": spec["label"],
                    "enabled": bool(self._platform_config(code).get("enabled")),
                    "keyword": str(self._platform_config(code).get("keyword", "")),
                    "scheduler": dict(self._scheduler_state[code]),
                }
                for code, spec in PLATFORMS.items()
            ],
        }

    async def _daily_works(self, platform: str) -> list[Work]:
        works = []
        for item in await self._daily_items():
            if not isinstance(item, dict) or item.get("platform") != platform:
                continue
            works.append(
                Work(
                    platform=platform,
                    work_id=str(item.get("work_id", "")),
                    title=str(item.get("title", "")),
                    description=str(item.get("description", "")),
                    url=str(item.get("url", "")),
                    cover_url=str(item.get("cover_url", "")),
                    author=str(item.get("author", "")),
                    publish_time=str(item.get("publish_time", "")),
                    like_count=int(item.get("like_count", 0) or 0),
                )
            )
        return sorted(works, key=lambda work: work.like_count, reverse=True)

    async def _select_unsent(self, platform: str, works: list[Work]) -> Work | None:
        sent = set(await self._history(platform))
        now = datetime.now().astimezone()
        candidates = (
            work
            for work in works
            if is_published_today(work, now) and work.work_id not in sent
        )
        return next(candidates, None)

    def _target_umo(self) -> str:
        return str(self.config.get("target_umo", "")).strip()

    def _format_work(self, work: Work) -> str:
        label = PLATFORMS[work.platform]["label"]
        description = " ".join(work.description.split())
        if len(description) > 260:
            description = description[:257] + "..."
        lines = [
            f"【{label} · 关键词热度推送】",
            work.title or "无标题",
        ]
        if work.author:
            lines.append(f"作者：{work.author}")
        lines.append(f"点赞：{work.like_count}")
        if work.publish_time:
            lines.append(f"发布时间：{work.publish_time}")
        if description:
            lines.append(f"内容：{description}")
        return "\n".join(lines)

    async def _cleanup_old_cache(self) -> None:
        async with self._cache_lock:
            if not self._cache_root.exists():
                return
            today = self._today()
            for child in self._cache_root.iterdir():
                if child.is_dir() and child.name != today:
                    shutil.rmtree(child, ignore_errors=True)

    @staticmethod
    def _safe_stem(value: str) -> str:
        safe = "".join(char if char.isalnum() or char in "-_" else "_" for char in value)
        return safe[:80] or "work"

    async def _download_work_media(self, work: Work) -> tuple[list[Path], bool]:
        await self._cleanup_old_cache()
        if not work.url.startswith(("http://", "https://")):
            return [], False
        directory = self._cache_root / self._today() / work.platform / self._safe_stem(
            work.work_id
        )
        max_bytes = max(1, int(self.config.get("max_download_mb", 100))) * 1024 * 1024

        if self.config.get("local_download_enabled", True):
            local_downloader = YtDlpDownloader(
                format_selector=str(
                    self.config.get("ytdlp_format", "best[ext=mp4]/best")
                ),
                cookies_file=str(self.config.get("ytdlp_cookies_file", "")),
                proxy=str(self.config.get("ytdlp_proxy", "")),
            )
            try:
                paths, is_video = await local_downloader.download(
                    work.url, directory, max_bytes
                )
                logger.info(
                    "[RedFox推送] 本地 yt-dlp 下载成功 %s/%s",
                    work.platform,
                    work.work_id,
                )
                return paths, is_video
            except LocalDownloadError as exc:
                logger.warning(
                    "[RedFox推送] 本地 yt-dlp 下载失败 %s/%s: %s，改用 RedFox",
                    work.platform,
                    work.work_id,
                    exc,
                )

        media = await self.client.parse_media(work.url)
        paths: list[Path] = []
        if media.video_url:
            path = await self.client.download(
                media.video_url, directory, "video", max_bytes
            )
            logger.info(
                "[RedFox推送] RedFox 视频解析下载成功 %s/%s",
                work.platform,
                work.work_id,
            )
            return [path], True
        image_limit = max(1, int(self.config.get("max_images_per_work", 9)))
        for index, url in enumerate(media.image_urls[:image_limit], start=1):
            try:
                paths.append(
                    await self.client.download(
                        url, directory, f"image_{index:02d}", max_bytes
                    )
                )
            except Exception:
                logger.exception(
                    "[RedFox推送] 图片下载失败 %s/%s #%d",
                    work.platform,
                    work.work_id,
                    index,
                )
        if paths:
            logger.info(
                "[RedFox推送] RedFox 图集解析下载成功 %s/%s，共 %d 张",
                work.platform,
                work.work_id,
                len(paths),
            )
        return paths, False

    async def _message_chain(self, work: Work) -> MessageChain:
        components = [Comp.Plain(self._format_work(work))]
        try:
            paths, is_video = await self._download_work_media(work)
            if is_video and paths:
                components.append(Comp.Video.fromFileSystem(str(paths[0])))
            else:
                components.extend(
                    Comp.Image.fromFileSystem(str(path)) for path in paths
                )
        except Exception:
            logger.exception(
                "[RedFox推送] 作品媒体解析或下载失败 %s/%s",
                work.platform,
                work.work_id,
            )
        if len(components) == 1 and self.config.get("include_cover", True):
            if work.cover_url.startswith(("http://", "https://")):
                try:
                    directory = (
                        self._cache_root
                        / self._today()
                        / work.platform
                        / self._safe_stem(work.work_id)
                    )
                    max_bytes = (
                        max(1, int(self.config.get("max_download_mb", 100)))
                        * 1024
                        * 1024
                    )
                    cover = await self.client.download(
                        work.cover_url, directory, "cover", max_bytes
                    )
                    components.append(Comp.Image.fromFileSystem(str(cover)))
                except Exception:
                    logger.exception(
                        "[RedFox推送] 封面下载失败 %s/%s",
                        work.platform,
                        work.work_id,
                    )
        return MessageChain(chain=components)

    async def _search_and_push(self, platform: str) -> Work | None:
        async with self._run_locks[platform]:
            api_key = str(self.config.get("api_key", "")).strip()
            target = self._target_umo()
            platform_config = self._platform_config(platform)
            keyword = str(platform_config.get("keyword", "")).strip()
            if not api_key:
                raise RuntimeError("未配置 RedFox API Key")
            if not target:
                raise RuntimeError("未配置 QQ 推送目标 UMO，请发送 /redfox_bind")
            if not keyword:
                raise RuntimeError(f"{PLATFORMS[platform]['label']} 未配置关键词")

            self.client.api_key = api_key
            works = await self.client.search(platform, platform_config)
            await self._store_daily(works)
            selected = await self._select_unsent(
                platform, await self._daily_works(platform)
            )
            if selected is None:
                logger.info(
                    "[RedFox推送] %s 本次返回 %d 条，但没有当天发布且未发送的作品",
                    PLATFORMS[platform]["label"],
                    len(works),
                )
                return None

            delivered = await self.context.send_message(
                target, await self._message_chain(selected)
            )
            if not delivered:
                raise RuntimeError("未找到与目标 UMO 匹配的消息平台，消息未发送")
            # 只有主动消息发送成功后才记录，失败时下次仍会重试。
            await self._remember(platform, selected.work_id)
            logger.info(
                "[RedFox推送] 已发送 %s/%s，点赞=%d",
                platform,
                selected.work_id,
                selected.like_count,
            )
            return selected

    async def _refresh_daily(self, platform: str) -> int:
        if platform not in PLATFORMS:
            raise ValueError("平台无效")
        api_key = str(self.config.get("api_key", "")).strip()
        platform_config = self._platform_config(platform)
        if not api_key:
            raise RuntimeError("未配置 RedFox API Key")
        if not str(platform_config.get("keyword", "")).strip():
            raise RuntimeError(f"{PLATFORMS[platform]['label']} 未配置关键词")
        async with self._run_locks[platform]:
            self.client.api_key = api_key
            works = await self.client.search(platform, platform_config)
            await self._store_daily(works)
            return len(works)

    async def web_daily(self):
        return json_response(await self._daily_payload())

    async def web_refresh(self):
        payload = await request.json(default={})
        platform = str(payload.get("platform", "")).strip()
        try:
            count = await self._refresh_daily(platform)
            return json_response(
                {"ok": True, "count": count, "daily": await self._daily_payload()}
            )
        except (ValueError, RuntimeError) as exc:
            return error_response(str(exc), status_code=400)
        except Exception as exc:
            logger.exception("[RedFox推送] WebUI 拉取 %s 失败", platform)
            return error_response(f"拉取失败：{exc}", status_code=502)

    async def web_push(self):
        payload = await request.json(default={})
        platform = str(payload.get("platform", "")).strip()
        work_id = str(payload.get("work_id", "")).strip()
        if platform not in PLATFORMS or not work_id:
            return error_response("平台或作品 ID 无效", status_code=400)
        target = self._target_umo()
        if not target:
            return error_response("未配置推送目标，请先在 QQ 中执行 /redfox_bind", status_code=400)
        items = await self._daily_items()
        item = next(
            (
                row
                for row in items
                if isinstance(row, dict)
                and row.get("platform") == platform
                and str(row.get("work_id")) == work_id
            ),
            None,
        )
        if item is None:
            return error_response("今日列表中找不到该作品", status_code=404)
        work = Work(
            platform=platform,
            work_id=work_id,
            title=str(item.get("title", "")),
            description=str(item.get("description", "")),
            url=str(item.get("url", "")),
            cover_url=str(item.get("cover_url", "")),
            author=str(item.get("author", "")),
            publish_time=str(item.get("publish_time", "")),
            like_count=int(item.get("like_count", 0) or 0),
        )
        try:
            delivered = await self.context.send_message(
                target, await self._message_chain(work)
            )
            if not delivered:
                raise RuntimeError("未找到与目标 UMO 匹配的消息平台")
            await self._remember(platform, work_id)
            return json_response({"ok": True, "daily": await self._daily_payload()})
        except Exception as exc:
            logger.exception("[RedFox推送] WebUI 推送 %s/%s 失败", platform, work_id)
            return error_response(f"推送失败：{exc}", status_code=502)

    @filter.command("redfox_bind")
    async def bind_target(self, event: AstrMessageEvent):
        """将当前 QQ 群或私聊绑定为 RedFox 主动推送目标。"""
        self.config["target_umo"] = event.unified_msg_origin
        self.config.save_config()
        yield event.plain_result(f"已绑定推送目标：{event.unified_msg_origin}")

    @filter.command("redfox_run")
    async def run_now(self, event: AstrMessageEvent, platform: str = "all"):
        """立即执行指定平台；可用值：douyin/xiaohongshu/gongzhonghao/bilibili/jinritoutiao/all。"""
        await self._ensure_started()
        targets = list(PLATFORMS) if platform == "all" else [platform]
        invalid = [item for item in targets if item not in PLATFORMS]
        if invalid:
            yield event.plain_result("平台无效：" + ", ".join(invalid))
            return
        results = []
        for item in targets:
            config = self._platform_config(item)
            if platform == "all" and not config.get("enabled"):
                continue
            try:
                work = await self._search_and_push(item)
                results.append(
                    f"{PLATFORMS[item]['label']}："
                    + (f"已推送《{work.title}》" if work else "没有新的未发送作品")
                )
            except Exception as exc:
                logger.exception("[RedFox推送] 手动运行 %s 失败", item)
                results.append(f"{PLATFORMS[item]['label']}：失败 - {exc}")
        yield event.plain_result("\n".join(results) or "没有已启用的平台")

    @filter.command("redfox_status")
    async def status(self, event: AstrMessageEvent):
        """查看各平台配置、发送记录数和调度状态。"""
        await self._ensure_started()
        lines = [f"推送目标：{self._target_umo() or '未绑定'}"]
        for platform, spec in PLATFORMS.items():
            config = self._platform_config(platform)
            history = await self._history(platform)
            task = self._tasks.get(platform)
            state = self._scheduler_state[platform]
            lines.append(
                f"{spec['label']}："
                f"{'启用' if config.get('enabled') else '停用'}，"
                f"关键词={config.get('keyword') or '未设置'}，"
                f"已发送={len(history)}，"
                f"调度={'运行中' if task and not task.done() else '未运行'}，"
                f"下次={state['next_run'] or '无'}，"
                f"上次={state['last_result']}"
                + (f"，错误={state['last_error']}" if state["last_error"] else "")
            )
        yield event.plain_result("\n".join(lines))

    @filter.command("redfox_clear")
    async def clear_history(self, event: AstrMessageEvent, platform: str):
        """清除指定平台的已发送记录。"""
        if platform not in PLATFORMS:
            yield event.plain_result("平台无效：" + ", ".join(PLATFORMS))
            return
        await self.delete_kv_data(f"sent:{platform}")
        yield event.plain_result(f"已清除 {PLATFORMS[platform]['label']} 的发送记录")

    async def terminate(self) -> None:
        self._stopping = True
        if self._bootstrap_task and not self._bootstrap_task.done():
            self._bootstrap_task.cancel()
        tasks = list(self._tasks.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        if self._bootstrap_task:
            await asyncio.gather(self._bootstrap_task, return_exceptions=True)
        self._tasks.clear()
        await self.client.close()
