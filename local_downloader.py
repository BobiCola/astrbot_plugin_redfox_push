from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any


MEDIA_SUFFIXES = {
    ".mp4",
    ".mkv",
    ".webm",
    ".mov",
    ".flv",
    ".m4v",
    ".jpg",
    ".jpeg",
    ".png",
    ".webp",
    ".gif",
}

VIDEO_SUFFIXES = {".mp4", ".mkv", ".webm", ".mov", ".flv", ".m4v"}


class LocalDownloadError(RuntimeError):
    pass


class YtDlpDownloader:
    def __init__(
        self,
        *,
        format_selector: str = "best[ext=mp4]/best",
        cookies_file: str = "",
        proxy: str = "",
    ):
        self.format_selector = format_selector or "best[ext=mp4]/best"
        self.cookies_file = cookies_file.strip()
        self.proxy = proxy.strip()

    async def download(
        self,
        url: str,
        directory: Path,
        max_bytes: int,
    ) -> tuple[list[Path], bool]:
        return await asyncio.to_thread(
            self._download_sync, url, directory, max_bytes
        )

    def _download_sync(
        self,
        url: str,
        directory: Path,
        max_bytes: int,
    ) -> tuple[list[Path], bool]:
        try:
            import yt_dlp
        except ImportError as exc:
            raise LocalDownloadError("未安装 yt-dlp") from exc

        directory.mkdir(parents=True, exist_ok=True)
        existing = self._media_files(directory)
        if existing:
            return existing, any(path.suffix.lower() in VIDEO_SUFFIXES for path in existing)

        options: dict[str, Any] = {
            "format": self.format_selector,
            "outtmpl": str(directory / "local_%(id)s.%(ext)s"),
            "noplaylist": True,
            "quiet": True,
            "no_warnings": True,
            "restrictfilenames": True,
            "max_filesize": max_bytes,
            "overwrites": False,
            "continuedl": True,
        }
        if self.cookies_file:
            cookie_path = Path(self.cookies_file).expanduser()
            if not cookie_path.is_file():
                raise LocalDownloadError(f"Cookies 文件不存在: {cookie_path}")
            options["cookiefile"] = str(cookie_path)
        if self.proxy:
            options["proxy"] = self.proxy

        try:
            with yt_dlp.YoutubeDL(options) as downloader:
                info = downloader.extract_info(url, download=True)
        except Exception as exc:
            raise LocalDownloadError(str(exc)) from exc
        if not info:
            raise LocalDownloadError("yt-dlp 未返回作品信息")

        files = self._media_files(directory)
        if not files:
            raise LocalDownloadError("yt-dlp 没有生成可发送的媒体文件")
        oversized = [path for path in files if path.stat().st_size > max_bytes]
        for path in oversized:
            path.unlink(missing_ok=True)
        files = [path for path in files if path not in oversized]
        if not files:
            raise LocalDownloadError("yt-dlp 下载文件超过体积限制")
        is_video = any(path.suffix.lower() in VIDEO_SUFFIXES for path in files)
        return files, is_video

    @staticmethod
    def _media_files(directory: Path) -> list[Path]:
        if not directory.exists():
            return []
        return sorted(
            path
            for path in directory.iterdir()
            if path.is_file() and path.suffix.lower() in MEDIA_SUFFIXES
        )
