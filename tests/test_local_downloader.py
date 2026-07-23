import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from local_downloader import VIDEO_SUFFIXES, YtDlpDownloader


class LocalDownloaderTests(unittest.TestCase):
    def test_media_file_filter_ignores_partial_and_metadata(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            (directory / "video.mp4").write_bytes(b"video")
            (directory / "video.mp4.part").write_bytes(b"partial")
            (directory / "info.json").write_text("{}")
            files = YtDlpDownloader._media_files(directory)
            self.assertEqual([directory / "video.mp4"], files)

    def test_video_suffixes_include_mp4(self):
        self.assertIn(".mp4", VIDEO_SUFFIXES)


if __name__ == "__main__":
    unittest.main()
