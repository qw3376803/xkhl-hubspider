import logging
import os
import re
from pathlib import Path
from typing import Optional

import requests

try:
    from deep_translator import GoogleTranslator
except ImportError:  # pragma: no cover - 依赖未安装时走降级逻辑
    GoogleTranslator = None


DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/90.0.4430.212 Safari/537.36"
)


class SpiderToolkit:
    """
    通用工具类，集中处理请求、翻译、下载和文件名清洗。
    站点差异通过初始化参数注入，避免工具类绑定到某个具体网站。
    """

    def __init__(
        self,
        work_dir: Path,
        logger=None,
        *,
        site_name: str = "site",
        cookie_env_var: str = "HUBSPIDER_COOKIES",
        cookie_file_name: str = "cookies.txt",
        user_agent: str = DEFAULT_USER_AGENT,
        default_headers: Optional[dict] = None,
        enable_translation: bool = True,
        translate_target: str = "zh-CN",
    ):
        self.work_dir = Path(work_dir)
        self.logger = logger or logging.getLogger(__name__)
        self.site_name = site_name
        self.cookie_env_var = cookie_env_var
        self.cookie_file_name = cookie_file_name
        self.enable_translation = enable_translation
        self.translate_target = translate_target
        self.cookies = self._load_cookies()
        self.headers = dict(default_headers or {})
        self.headers.setdefault("User-Agent", user_agent)
        if self.cookies:
            self.headers["Cookie"] = self.cookies
        self.session = requests.Session()
        self.session.headers.update(self.headers)
        self._translator = self._build_translator()
        self._translation_cache = {}

    def _load_cookies(self) -> str:
        """
        读取 Cookie，优先级如下：
        1. 指定环境变量
        2. 工作目录下的 cookie 文件
        """
        env = os.environ.get(self.cookie_env_var, "").strip()
        if env:
            self.logger.info("从环境变量 %s 读取到 Cookie，长度=%s", self.cookie_env_var, len(env))
            return env

        path = self.work_dir / self.cookie_file_name
        try:
            if path.is_file():
                raw = path.read_text(encoding="utf-8").strip()
                self.logger.info("从 %s 读取到 Cookie，长度=%s", path, len(raw))
                return raw
        except OSError as exc:
            self.logger.debug("读取 cookies.txt 失败: %s", exc)
        return ""

    def _build_translator(self):
        if not self.enable_translation:
            return None
        if GoogleTranslator is None:
            self.logger.debug("未安装 deep-translator，标题翻译功能将自动跳过")
            return None
        try:
            return GoogleTranslator(source="auto", target=self.translate_target)
        except Exception as exc:  # pragma: no cover - 第三方库初始化失败
            self.logger.warning("初始化翻译器失败，已跳过翻译功能: %s", exc)
            return None

    def get_response(self, url: str, timeout: int = 30, **kwargs) -> requests.Response:
        response = self.session.get(url=url, timeout=timeout, **kwargs)
        response.raise_for_status()
        return response

    def get_text(self, url: str, timeout: int = 30) -> str:
        return self.get_response(url=url, timeout=timeout).text

    def download_binary(self, url: str, output_path: Path, kind: str, timeout: int = 120) -> None:
        self.logger.info("开始下载%s: %s", kind, url)
        response = self.get_response(url=url, timeout=timeout)
        with open(output_path, mode="wb") as f:
            f.write(response.content)
        self.logger.info("%s保存成功: %s", kind, output_path)

    def translate_title_if_english(self, title: str) -> str:
        """
        标题看起来像英文时，尝试翻译成中文；失败则回退原标题。
        """
        normalized = (title or "").strip()
        if not normalized:
            return title

        cached = self._translation_cache.get(normalized)
        if cached is not None:
            return cached

        if not self._looks_like_english(normalized) or self._translator is None:
            self._translation_cache[normalized] = normalized
            return normalized

        try:
            translated = self._translator.translate(normalized) or normalized
            self.logger.debug("标题翻译成功: %s -> %s", normalized, translated)
        except Exception as exc:  # pragma: no cover - 第三方服务调用失败
            self.logger.warning("标题翻译失败，保留原标题: %s, error=%s", normalized, exc)
            translated = normalized

        self._translation_cache[normalized] = translated
        return translated

    def safe_file_name(self, file_name: str) -> str:
        cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", file_name).strip()
        return cleaned or "video"

    def build_output_name(self, title: str) -> str:
        translated = self.translate_title_if_english(title)
        return self.safe_file_name(translated)

    def _looks_like_english(self, text: str) -> bool:
        ascii_words = re.findall(r"[A-Za-z]{3,}", text)
        non_ascii = re.findall(r"[^\x00-\x7f]", text)
        return bool(ascii_words) and len(ascii_words) >= max(1, len(non_ascii))
