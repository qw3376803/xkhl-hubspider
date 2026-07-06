import os
import sys
import warnings
from pathlib import Path

warnings.filterwarnings(
    "ignore",
    message=r"Core Pydantic V1 functionality isn't compatible with Python 3\.14 or greater\.",
)

import scrapy
from scrapy.crawler import CrawlerRunner
from scrapy.utils.log import configure_logging
from scrapy.utils.project import get_project_settings
from scrapy.utils.reactor import install_reactor

#极品 10
#动漫 5
#韩国 4
#美女 5
#抖音 4

# =============================================================================
# 统一配置（直接改这里；部分项可用环境变量覆盖，见下方 _apply_env_overrides）
# =============================================================================
KEYWORD = "巨乳"                    # 搜索分类关键词
KEYWORD_SEARCH = "巨乳"             # 搜索关键词专用
MAX_PAGES = 4                      # 搜索分页上限（含第 1 页），0=不限制
DOWNLOAD_DIR = "F:/downloads/"       # 视频下载根目录（相对路径基于项目根目录）
PARSE_THREAD_COUNT = 1              # 解析搜索结果页的线程数
DOWNLOAD_THREAD_COUNT = 3           # 下载视频的线程数
PARSE_PAGE_INTERVAL = 2             # 提交解析任务间隔（秒）
DOWNLOAD_TASK_INTERVAL = 2          # 提交下载任务间隔（秒）
ENABLE_TRANSLATION = False           # 是否翻译英文标题
TRANSLATE_TARGET = "zh-CN"
AUTO_START_DOWNLOAD = True          # parser 写完 video_url.txt 后自动启动下载
LOG_LEVEL = "DEBUG"
# =============================================================================


def _apply_env_overrides() -> None:
    global KEYWORD, KEYWORD_SEARCH, MAX_PAGES, DOWNLOAD_DIR
    global PARSE_THREAD_COUNT, DOWNLOAD_THREAD_COUNT
    global PARSE_PAGE_INTERVAL, DOWNLOAD_TASK_INTERVAL
    global ENABLE_TRANSLATION, TRANSLATE_TARGET, AUTO_START_DOWNLOAD, LOG_LEVEL

    if os.environ.get("HUBSPIDER_KEYWORD"):
        KEYWORD = os.environ["HUBSPIDER_KEYWORD"]
    if os.environ.get("HUBSPIDER_KEYWORD_SEARCH"):
        KEYWORD_SEARCH = os.environ["HUBSPIDER_KEYWORD_SEARCH"]
    if os.environ.get("HUBSPIDER_MAX_PAGES"):
        MAX_PAGES = int(os.environ["HUBSPIDER_MAX_PAGES"])
    if os.environ.get("HUBSPIDER_DOWNLOAD_DIR"):
        DOWNLOAD_DIR = os.environ["HUBSPIDER_DOWNLOAD_DIR"]
    if os.environ.get("HUBSPIDER_PARSE_THREADS"):
        PARSE_THREAD_COUNT = int(os.environ["HUBSPIDER_PARSE_THREADS"])
    if os.environ.get("HUBSPIDER_DOWNLOAD_THREADS"):
        DOWNLOAD_THREAD_COUNT = int(os.environ["HUBSPIDER_DOWNLOAD_THREADS"])
    if os.environ.get("HUBSPIDER_AUTO_DOWNLOAD", "").lower() in ("0", "false", "no"):
        AUTO_START_DOWNLOAD = False


_apply_env_overrides()

BASE_DIR = Path(__file__).resolve().parent.parent
VIDEO_DIR = BASE_DIR / "video"
VIDEO_URL_PATH = VIDEO_DIR / "video_url.txt"
VIDEO_ID_PATH = VIDEO_DIR / "video_id.txt"
SEARCH_KEY_PATH = VIDEO_DIR / "search_key.txt"

key = KEYWORD  # 分类、文件夹 #标签、search_key.txt 等
search_url = f"https://www.xvideos.com/?k={KEYWORD_SEARCH}"
url_list = [search_url]


def resolve_download_dir() -> Path:
    path = Path(DOWNLOAD_DIR)
    return path if path.is_absolute() else BASE_DIR / path


def clear_video_lists() -> None:
    """清空 video_url.txt、video_id.txt。"""
    VIDEO_DIR.mkdir(parents=True, exist_ok=True)
    VIDEO_URL_PATH.write_text("", encoding="utf-8")
    VIDEO_ID_PATH.write_text("", encoding="utf-8")


def clear_video_id_list() -> None:
    """仅清空 video_id.txt（独立跑下载时保留 video_url.txt）。"""
    VIDEO_DIR.mkdir(parents=True, exist_ok=True)
    VIDEO_ID_PATH.write_text("", encoding="utf-8")


def prepare_run() -> None:
    """parser 启动：清空列表并重置搜索入口。"""
    clear_video_lists()
    print("[xvideos_parser] 已清空 video_url.txt、video_id.txt")
    global url_list, search_url
    search_url = f"https://www.xvideos.com/?k={KEYWORD_SEARCH}"
    url_list = [search_url]
    xhub.start_urls = [search_url]


def start_download_pipeline() -> None:
    """parser 完成后启动解析 + 下载。"""
    from hubSpider.spiders.xvideos_download import run_download_pipeline  # pyright: ignore[reportMissingImports]

    print("[xvideos_parser] 开始自动执行下载流程…")
    run_download_pipeline()


class xhub(scrapy.Spider):
    """
    搜索结果页抓取器。

    这里只负责两件事：
    1. 解析关键词对应的总页数；
    2. 把所有搜索结果分页地址写入 video/video_url.txt。
    """

    custom_settings = {
        "LOG_LEVEL": LOG_LEVEL,
        "LOG_FORMAT": "%(asctime)s [%(name)s] %(levelname)s: %(message)s",
        "LOG_SHORT_NAMES": False,
    }

    base_url = "https://www.xvideos.com"
    start_urls = [search_url]
    name = "xhub"
    allowed_domains = ["xvideos.com"]

    def _write_url_list(self):
        VIDEO_DIR.mkdir(parents=True, exist_ok=True)
        unique_urls = list(dict.fromkeys(url_list))
        self.logger.info("搜索分页解析完成，共收集 %s 个 URL，准备写入 %s", len(unique_urls), VIDEO_URL_PATH)
        with open(VIDEO_URL_PATH, mode="w", encoding="utf-8") as f:
            for page_url in unique_urls:
                f.write(page_url + "\n")
                self.logger.debug("写入 URL: %s", page_url)
        SEARCH_KEY_PATH.write_text(key, encoding="utf-8")
        self.logger.info("video_url.txt 写入完成，搜索关键词已写入 %s", SEARCH_KEY_PATH)

        if AUTO_START_DOWNLOAD:
            start_download_pipeline()

    def parse(self, response):
        """
        第一次进入搜索页时解析总页数，然后收集所有分页 URL。
        最后一次进入无下一页按钮的页面时统一落盘。
        """
        self.logger.info("开始解析搜索结果页: %s", response.url)
        next_page = response.xpath("//a[@class='no-page next-page']/@href").extract()
        self.logger.debug("next-page 提取结果: %s", next_page)

        if next_page:
            first = response.xpath("//div[@class='pagination ']/ul/li[last()-1]/a/text()").extract()
            if len(first) == 0:
                first = response.xpath("//div[@class='pagination']/ul/li[last()-1]/a/text()").extract()

            if not first:
                self.logger.warning("检测到存在下一页按钮，但没有解析到总页数，当前页面: %s", response.url)
                return

            total_page = int(first[0])
            pages_to_collect = min(total_page, MAX_PAGES) if MAX_PAGES > 0 else total_page

            if MAX_PAGES > 0:
                self.logger.info(
                    "搜索词 `%s`（分类 `%s`）站点共 %s 页，受页数限制将收集 %s 页",
                    KEYWORD_SEARCH,
                    key,
                    total_page,
                    pages_to_collect,
                )
            else:
                self.logger.info(
                    "搜索词 `%s`（分类 `%s`）共解析到 %s 页结果",
                    KEYWORD_SEARCH,
                    key,
                    total_page,
                )

            for i in range(1, pages_to_collect):
                page_url = f"{search_url}&p={i}"
                url_list.append(page_url)
                self.logger.debug("已收集分页 URL: %s", page_url)

            if MAX_PAGES > 0 and pages_to_collect < total_page:
                self._write_url_list()
                return

            last_page_url = f"{search_url}&p={total_page - 1}"
            self.logger.info("跳转到最后一页确认分页抓取完成: %s", last_page_url)
            yield scrapy.Request(url=last_page_url, callback=self.parse)
        else:
            self._write_url_list()


def _bootstrap_paths() -> None:
    _root = Path(__file__).resolve().parent.parent.parent
    _root_s = str(_root)
    if _root_s not in sys.path:
        sys.path.insert(0, _root_s)
    os.chdir(Path(__file__).resolve().parent.parent)


if __name__ == "__main__":
    _bootstrap_paths()
    prepare_run()

    configure_logging({"LOG_FORMAT": "%(asctime)s [%(name)s] %(levelname)s: %(message)s"})
    settings = get_project_settings()
    settings.set("LOG_LEVEL", LOG_LEVEL, priority="cmdline")
    settings.set(
        "TWISTED_REACTOR",
        "twisted.internet.asyncioreactor.AsyncioSelectorReactor",
        priority="cmdline",
    )

    install_reactor(settings["TWISTED_REACTOR"])
    from twisted.internet import reactor

    print(f"[xvideos_parser] 分类(KEYWORD): {key}")
    print(f"[xvideos_parser] 搜索词(KEYWORD_SEARCH): {KEYWORD_SEARCH}")
    print(f"[xvideos_parser] 页数限制: {'不限制' if MAX_PAGES <= 0 else MAX_PAGES}")
    print(f"[xvideos_parser] 下载目录: {resolve_download_dir()}")
    print(f"[xvideos_parser] 解析/下载线程: {PARSE_THREAD_COUNT}/{DOWNLOAD_THREAD_COUNT}")
    print(f"[xvideos_parser] 自动下载: {AUTO_START_DOWNLOAD}")
    print(f"[xvideos_parser] 搜索入口: {search_url}")

    runner = CrawlerRunner(settings)
    deferred = runner.crawl(xhub)
    deferred.addCallbacks(
        lambda _: print("[xvideos_parser] 爬虫任务执行完成"),
        lambda failure: print(f"[xvideos_parser] 爬虫任务失败: {failure}"),
    )
    deferred.addBoth(lambda _: reactor.stop())
    reactor.run(installSignalHandlers=False)
