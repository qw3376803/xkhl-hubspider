import logging
import os
import re
import sys
import time
import warnings
from pathlib import Path
from threading import Lock
from typing import Optional

warnings.filterwarnings(
    "ignore",
    message=r"Core Pydantic V1 functionality isn't compatible with Python 3\.14 or greater\.",
)

import parsel

from hubSpider.spiders import xvideos_parser as cfg  # pyright: ignore[reportMissingImports]
from hubSpider.spiders.downloader import SpiderToolkit  # pyright: ignore[reportMissingImports]
from hubSpider.spiders.ThreadPool import ThreadPool  # pyright: ignore[reportMissingImports]

BASE_DIR = cfg.BASE_DIR
VIDEO_DIR = cfg.VIDEO_DIR
SEARCH_KEY_PATH = cfg.SEARCH_KEY_PATH

ROOT_PATH = str(BASE_DIR.parent)
if ROOT_PATH not in sys.path:
    sys.path.append(ROOT_PATH)

logging.basicConfig(
    level=getattr(logging, cfg.LOG_LEVEL.upper(), logging.DEBUG),
    format="%(asctime)s [%(levelname)s] [%(threadName)s] %(message)s",
)
logger = logging.getLogger(__name__)


class xhub:
    """
    下载器：读取 video_url.txt → 生成 video_id.txt → 下载到配置的 DOWNLOAD_DIR。
    配置统一由 xvideos_parser 模块提供。
    """

    sp_str = "!-_-!"

    def __init__(self):
        self.video_dir = VIDEO_DIR
        self.download_dir = cfg.resolve_download_dir()
        self.video_url_path = cfg.VIDEO_URL_PATH
        self.video_id_path = cfg.VIDEO_ID_PATH
        self.downloaded_ids_path = self.video_dir / "downloaded_ids.txt"
        self.downloaded_meta_path = self.video_dir / "downloaded_meta.txt"
        self.parse_thread_count = cfg.PARSE_THREAD_COUNT
        self.download_thread_count = cfg.DOWNLOAD_THREAD_COUNT
        self.parse_page_interval = cfg.PARSE_PAGE_INTERVAL
        self.download_task_interval = cfg.DOWNLOAD_TASK_INTERVAL

        self.video_dir.mkdir(parents=True, exist_ok=True)
        self.download_dir.mkdir(parents=True, exist_ok=True)

        self.parse_count = 0
        self._parse_lock = Lock()
        self._file_lock = Lock()
        self._downloaded_ids: set[str] = set()
        self._downloaded_meta: dict[str, dict] = {}
        self._load_download_registry()
        self.search_key = self._load_search_key()

        self.toolkit = SpiderToolkit(
            work_dir=self.video_dir,
            logger=logger,
            site_name="xvideos",
            cookie_env_var="HUBSPIDER_COOKIES",
            cookie_file_name="cookies.txt",
            enable_translation=cfg.ENABLE_TRANSLATION,
            translate_target=cfg.TRANSLATE_TARGET,
        )

        if not (self.toolkit.headers.get("Cookie") or "").strip():
            logger.warning(
                "未配置 Cookie：请设置环境变量 HUBSPIDER_COOKIES，或将 Cookie 写入 %s",
                self.video_dir / "cookies.txt",
            )
        if cfg.ENABLE_TRANSLATION and self.toolkit._translator is None:
            logger.warning(
                "ENABLE_TRANSLATION=True 但翻译器未就绪：请执行 pip install deep-translator，"
                "并确保运行环境能访问 Google 翻译服务"
            )
        elif cfg.ENABLE_TRANSLATION:
            logger.info("标题翻译已启用，目标语言: %s", cfg.TRANSLATE_TARGET)
        logger.info(
            "下载器就绪: 元数据=%s, 下载目录=%s, 关键词=%s, 已下载 %s 条",
            self.video_dir,
            self.download_dir,
            self.search_key,
            len(self._downloaded_ids),
        )

    def _load_search_key(self) -> str:
        if SEARCH_KEY_PATH.is_file():
            try:
                stored = SEARCH_KEY_PATH.read_text(encoding="utf-8").strip()
                if stored:
                    return stored
            except OSError as exc:
                logger.warning("读取搜索关键词失败: %s", exc)
        return cfg.key

    def _safe_category(self, search_key: str) -> str:
        return self.toolkit.safe_file_name((search_key or "").strip())

    def _load_download_registry(self) -> None:
        """加载已下载记录，并扫描磁盘补齐缺失的元数据。"""
        ids: set[str] = set()
        meta: dict[str, dict] = {}

        if self.downloaded_meta_path.is_file():
            try:
                for line in self.downloaded_meta_path.read_text(encoding="utf-8").splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    parts = line.split(self.sp_str)
                    if len(parts) < 3:
                        continue
                    video_id = parts[0].strip()
                    categories = [c for c in parts[1].split("|") if c]
                    rel_path = parts[2].replace("/", "\\") if os.name == "nt" else parts[2]
                    item_dir = self.download_dir / rel_path
                    base_name = parts[3] if len(parts) > 3 else ""
                    if not base_name and item_dir.is_dir():
                        base_name, categories = self._parse_folder_categories(item_dir.name)
                    meta[video_id] = {
                        "categories": categories,
                        "path": item_dir,
                        "base_name": base_name,
                    }
                    ids.add(video_id)
            except OSError as exc:
                logger.warning("读取 downloaded_meta.txt 失败: %s", exc)

        if self.downloaded_ids_path.is_file():
            try:
                for line in self.downloaded_ids_path.read_text(encoding="utf-8").splitlines():
                    vid = line.strip()
                    if vid:
                        ids.add(vid)
            except OSError as exc:
                logger.warning("读取 downloaded_ids.txt 失败: %s", exc)

        for video_id, entry in self._scan_download_dir().items():
            if video_id not in meta:
                meta[video_id] = entry
            ids.add(video_id)

        self._downloaded_ids = ids
        self._downloaded_meta = meta
        self._persist_download_registry()

    def _scan_download_dir(self) -> dict[str, dict]:
        """从 .video_id 标记文件反查已下载目录。"""
        found: dict[str, dict] = {}
        if not self.download_dir.is_dir():
            return found
        for marker in self.download_dir.rglob(".video_id"):
            try:
                video_id = marker.read_text(encoding="utf-8").strip()
            except OSError:
                continue
            if not video_id:
                continue
            item_dir = marker.parent
            base_name, categories = self._parse_folder_categories(item_dir.name)
            rel = item_dir.relative_to(self.download_dir).as_posix()
            found[video_id] = {
                "categories": categories,
                "path": item_dir,
                "base_name": base_name,
                "rel_path": rel,
            }
        return found

    @staticmethod
    def _parse_folder_categories(folder_name: str) -> tuple[str, list[str]]:
        """解析文件夹名：标题 #分类1 #分类2"""
        if " #" in folder_name:
            parts = folder_name.split(" #")
            base = parts[0].strip()
            categories = [p.strip() for p in parts[1:] if p.strip()]
            return base, categories
        return folder_name.strip(), []

    def _build_folder_name(self, base_name: str, categories: list[str]) -> str:
        clean_name = self._clean_video_name(base_name)
        keys = []
        seen: set[str] = set()
        for raw in categories:
            key = self._safe_category(raw)
            if key and key not in seen:
                seen.add(key)
                keys.append(key)
        if keys:
            return clean_name + "".join(f" #{k}" for k in keys)
        return clean_name

    def _rel_path(self, item_dir: Path) -> str:
        return item_dir.relative_to(self.download_dir).as_posix()

    def _persist_download_registry(self) -> None:
        """写回 downloaded_ids.txt 与 downloaded_meta.txt。"""
        lines_meta = []
        for video_id in sorted(self._downloaded_meta.keys()):
            entry = self._downloaded_meta[video_id]
            item_dir: Path = entry["path"]
            if not item_dir.is_dir():
                continue
            cats = "|".join(entry.get("categories") or [])
            base_name = entry.get("base_name") or self._parse_folder_categories(item_dir.name)[0]
            rel = self._rel_path(item_dir)
            lines_meta.append(self.sp_str.join([video_id, cats, rel, base_name]))

        self.downloaded_meta_path.write_text("\n".join(lines_meta) + ("\n" if lines_meta else ""), encoding="utf-8")
        self.downloaded_ids_path.write_text(
            "\n".join(sorted(self._downloaded_meta.keys())) + ("\n" if self._downloaded_meta else ""),
            encoding="utf-8",
        )
        self._downloaded_ids = set(self._downloaded_meta.keys())

    def _register_download(
        self,
        video_id: str,
        item_dir: Path,
        base_name: str,
        categories: list[str],
    ) -> None:
        with self._file_lock:
            self._downloaded_meta[video_id] = {
                "categories": list(categories),
                "path": item_dir,
                "base_name": self._clean_video_name(base_name),
            }
            self._downloaded_ids.add(video_id)
            self._persist_download_registry()
        logger.debug("已登记下载: id=%s, 分类=%s, 目录=%s", video_id, categories, item_dir)

    def _get_download_entry(self, video_id: str) -> Optional[dict]:
        with self._file_lock:
            entry = self._downloaded_meta.get(video_id)
            if entry and entry["path"].is_dir():
                return entry
            if entry and not entry["path"].is_dir():
                self._downloaded_meta.pop(video_id, None)
                self._downloaded_ids.discard(video_id)
            return None

    def _merge_category_for_existing(
        self,
        video_id: str,
        file_name: str,
        search_key: str,
    ) -> bool:
        """
        已下载视频追加新分类，并同步重命名文件夹。
        格式：标题 #分类1 #分类2
        """
        entry = self._get_download_entry(video_id)
        if entry is None:
            return False

        new_key = self._safe_category(search_key)
        if not new_key:
            logger.info("分类名为空，跳过合并: video_id=%s", video_id)
            return True

        categories: list[str] = list(entry.get("categories") or [])
        if new_key in categories:
            logger.info(
                "已下载且已有该分类，跳过: video_id=%s, 分类=%s, 目录=%s",
                video_id,
                new_key,
                entry["path"],
            )
            return True

        base_name = entry.get("base_name") or self._clean_video_name(file_name)
        if not entry.get("base_name"):
            entry["base_name"] = base_name

        old_dir: Path = entry["path"]
        categories.append(new_key)
        new_folder_name = self._build_folder_name(base_name, categories)
        new_dir = self._rename_item_dir(old_dir, new_folder_name, video_id)

        with self._file_lock:
            entry["categories"] = categories
            entry["path"] = new_dir
            entry["base_name"] = base_name
            self._persist_download_registry()

        logger.info(
            "已合并分类: video_id=%s, 分类=%s, 新目录名=%s",
            video_id,
            categories,
            new_dir.name,
        )
        return True

    def _rename_item_dir(self, item_dir: Path, new_folder_name: str, video_id: str = "") -> Path:
        new_dir = item_dir.parent / new_folder_name
        if new_dir == item_dir:
            return item_dir
        if new_dir.exists():
            new_dir = item_dir.parent / f"{new_folder_name}_{video_id or 'dup'}"
        item_dir.rename(new_dir)
        logger.info("目录已重命名: %s -> %s", item_dir, new_dir)
        return new_dir

    @staticmethod
    def _clean_video_name(file_name: str) -> str:
        return file_name.replace("#", "").strip() or "video"

    def _category_dir(self, search_key: str) -> Path:
        key_name = self.toolkit.safe_file_name((search_key or self.search_key or "").strip())
        if not key_name:
            key_name = "uncategorized"
        category_dir = self.download_dir / key_name
        category_dir.mkdir(parents=True, exist_ok=True)
        return category_dir

    def _item_dir_for(self, file_name: str, video_id: str, search_key: str) -> Path:
        category_dir = self._category_dir(search_key)
        folder_name = self._build_folder_name(file_name, [search_key])
        item_dir = category_dir / folder_name
        if item_dir.exists():
            marker = item_dir / ".video_id"
            if marker.is_file() and marker.read_text(encoding="utf-8").strip() == video_id:
                return item_dir
            item_dir = category_dir / f"{folder_name}_{video_id}"
        item_dir.mkdir(parents=True, exist_ok=True)
        return item_dir

    @staticmethod
    def _poster_path(item_dir: Path, cover_url: str) -> Path:
        ext = ".jpg"
        if cover_url:
            match = re.search(r"\.(jpe?g|png|webp)(?:\?|$)", cover_url, re.IGNORECASE)
            if match:
                ext = "." + match.group(1).lower().replace("jpeg", "jpg")
        return item_dir / f"poster{ext}"

    def login_y_n(self) -> bool:
        home_url = "https://www.xvideos.com/"
        logger.info("开始检测登录状态: %s", home_url)
        response_text = self.toolkit.get_text(url=home_url, timeout=30)
        user = parsel.Selector(response_text).xpath("//span[@class='icon-f icf-user-o']/@title").get()
        if not user:
            logger.warning("登录状态检测失败，Cookie 可能已失效")
            return False
        logger.info("登录状态检测成功")
        return True

    def parse_url(self, url: str) -> None:
        logger.info("开始解析页面: %s，分类: %s", url, self.search_key)
        html = self.toolkit.get_text(url=url, timeout=30)
        selector = parsel.Selector(html)

        id_list = selector.xpath("//div[@data-id and @data-eid]/@data-id").getall()
        eid_list = selector.xpath("//div[@class='thumb-under']/p[@class='title']/a/@href").getall()
        title_list = selector.xpath("//div[@class='thumb-under']/p[@class='title']/a/@title").getall()

        row_count = min(len(id_list), len(eid_list), len(title_list))
        with self._file_lock:
            with open(self.video_id_path, mode="a", encoding="utf-8") as f:
                for i in range(row_count):
                    title = self.toolkit.translate_title_if_english(title_list[i])
                    line = self.sp_str.join([id_list[i], eid_list[i], title, self.search_key])
                    f.write(line + "\n")

        with self._parse_lock:
            self.parse_count += 1
            current_count = self.parse_count

        logger.info("已解析页面: %s，累计 %s 页", url, current_count)

    def download(self, id_string: str) -> bool:
        parts = id_string.split(self.sp_str)
        if len(parts) < 3:
            logger.error("视频元信息格式错误: %s", id_string)
            return False

        video_id = parts[0].strip()
        video_eid = parts[1]
        title = parts[2]
        search_key = parts[3] if len(parts) > 3 else self.search_key
        file_name = self.toolkit.build_output_name(title)
        base_name = self._clean_video_name(file_name)

        if video_id in self._downloaded_ids or self._get_download_entry(video_id):
            return self._merge_category_for_existing(video_id, base_name, search_key)

        url = f"https://www.xvideos.com{video_eid}"
        logger.info("请求下载: video_id=%s, 分类=%s", video_id, search_key)

        response_text = self.toolkit.get_text(url=url, timeout=30)
        selector = parsel.Selector(response_text)
        script_text = selector.xpath(
            "//script[@crossorigin='anonymous' and contains(text(), 'setVideoUrlHigh')]/text()"
        ).get("")
        img_text = selector.xpath(
            "//script[@crossorigin='anonymous' and contains(text(), 'setThumbUrl')]/text()"
        ).get("")

        if not script_text:
            logger.error("未解析到视频脚本: %s", url)
            return False

        video_match = re.search(r"setVideoUrlHigh\('(.*?)'\)", script_text)
        if video_match is None:
            logger.error("未解析到高清地址: %s", url)
            return False

        video_url = video_match.group(1)
        cover_url = ""
        thumb_match = re.search(r"setThumbUrl\('(.*?)'\)", img_text) if img_text else None
        if thumb_match is not None:
            cover_url = thumb_match.group(1)

        item_dir = self._item_dir_for(base_name, video_id, search_key)
        video_path = item_dir / f"{base_name}.mp4"
        self.toolkit.download_binary(video_url, video_path, kind="视频")
        if cover_url:
            self.toolkit.download_binary(
                cover_url,
                self._poster_path(item_dir, cover_url),
                kind="封面",
            )
        (item_dir / ".video_id").write_text(video_id, encoding="utf-8")
        safe_key = self._safe_category(search_key)
        self._register_download(
            video_id,
            item_dir,
            base_name,
            [safe_key] if safe_key else [],
        )
        return True

    def parse_all(self) -> int:
        if not self.video_url_path.is_file() or not self.video_url_path.read_text(encoding="utf-8").strip():
            logger.error("video_url.txt 为空，请先运行 xvideos_parser")
            return 0

        logger.info("批量解析分页，线程=%s", self.parse_thread_count)
        pool = ThreadPool(self.parse_thread_count)

        with open(self.video_url_path, mode="r", encoding="utf-8") as f:
            lines = [line.strip() for line in f if line.strip()]

        for page_url in lines:
            pool.run(func=self.parse_url, args=(page_url,))
            time.sleep(self.parse_page_interval)

        pool.close()
        logger.info("分页解析完成，共 %s 页", len(lines))
        return len(lines)

    def download_all(self) -> None:
        if not self.video_id_path.is_file() or not self.video_id_path.read_text(encoding="utf-8").strip():
            logger.error("video_id.txt 为空，请先完成分页解析")
            return

        logger.info("批量下载，线程=%s", self.download_thread_count)
        pool = ThreadPool(self.download_thread_count)

        with open(self.video_id_path, mode="r", encoding="utf-8") as f:
            for line in f:
                video_meta = line.strip()
                if not video_meta:
                    continue
                pool.run(func=self.download, args=(video_meta,))
                time.sleep(self.download_task_interval)

        pool.close()
        logger.info("下载任务全部完成")


def run_download_pipeline() -> bool:
    """
    完整下载流程：解析 video_url → 检查登录 → 下载。
    由 xvideos_parser 在写入 video_url.txt 后自动调用。
    """
    cfg._bootstrap_paths()
    cfg.clear_video_id_list()
    client = xhub()

    if not client.parse_all():
        return False

    logger.info("%s 分页解析完成 %s", "." * 30, "." * 30)
    if not client.login_y_n():
        logger.error(
            "登录失败：请配置 Cookie（HUBSPIDER_COOKIES 或 %s）",
            client.video_dir / "cookies.txt",
        )
        return False

    client.download_all()
    return True


if __name__ == "__main__":
    cfg._bootstrap_paths()
    cfg.clear_video_id_list()
    logger.info("独立运行下载：已清空 video_id.txt，目录: %s", cfg.resolve_download_dir())
    run_download_pipeline()
