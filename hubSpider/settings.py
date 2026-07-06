"""
hubSpider 的 Scrapy 配置。

当前项目只把 Scrapy 用在“搜索结果分页收集”这一步，
因此这里只保留实际仍然生效的最小配置集合。
"""

BOT_NAME = "hubSpider"

SPIDER_MODULES = ["hubSpider.spiders"]
NEWSPIDER_MODULE = "hubSpider.spiders"

# 本项目用于目标站点内容抓取，不遵循 robots.txt。
ROBOTSTXT_OBEY = False

# 搜索分页请求使用的默认请求头。
DEFAULT_REQUEST_HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en",
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/85.0.4183.121 Safari/537.36"
    ),
}
