# -*- coding: utf-8 -*-
"""
3DM「人在囧图」抓取器（慢速拟人版，煎蛋同款节奏）

数据源（服务端直出 HTML——没有内容接口，无需登录；抓包里只有广告位/统计/登录态）：
  1. GET /bagua_65_{page}/         → 「人在囧图」子频道文章列表。只用这个子频道：/bagua/ 首页
     是混合流，混着 Cos/女星「福利图赏」；子频道主列表只有囧图系列
  2. GET /bagua/{文章id}[_N].html  → 正文图在 <div class="news_warp_center">，每页约 4 张；
     顺着分页器 next 链接翻到底即整篇（末页 next 为 disabled 无 <a>），一期轻松一刻约 20 页 80 张
     图片 CDN（img.3dmgame.com / pic.rmb.bdstatic.com）实测无防盗链

系列白名单（series_keywords，标题含任一即抓）：默认「3DM轻松一刻第」（站方称每天一期，实际工作日不定期）
+「内涵囧图」（每周一）；「周五福利囧图」偏擦边，不在列。

时间窗（与煎蛋 backfill_days=2 同义）：只抓发布日期落在「最近 N 天（含今天）」内的文章，默认 N=2 即昨天+今天；
发布时间取列表条目的 <span class="time">，按北京时间比日期。更早的不抓也不回补。

拟人策略（与煎蛋一致，慢是特性不是缺陷）：
  - 整轮固定一个真实 Chrome UA + 完整浏览器头（网页仿地址栏访问，图片仿 <img> 加载）
  - requests.Session 复用连接 + 保留服务端下发的 cookie
  - 请求间隔在区间内随机抖动；每 15~25 个请求随机长歇 0.5~1.5 分钟（像人在翻页看图）
  - 启动前随机等待，避免定时任务每次在同一秒打点
  - 403/429/5xx 指数退避重试，连续失败即整轮收手装死，下轮再续
  - 图片连续失败达阈值即熔断装死（疑似被限流时立即收手）
  - 目标文件已存在则幂等跳过（文章抓到一半被打断，下轮重扫不重复下载）
  - 每轮滴灌式上限（篇数/图片数），跑完静默退出，增量状态记在 cache/state.json

每轮范围 = 列表里「命中系列 + 发布日期在时间窗内 + 未抓完」的全部文章（新的在前），通常 0~2 篇。

增量状态：
  - done：已完整抓完的文章 id（记发布日期/标题/页数/张数）；半途中断的不记，下轮重扫
  - 旧版的 floor_id（历史截止线）已被时间窗取代，读到即丢弃

产物落盘到 save_dir（默认 C:\\Users\\w\\Downloads\\3dm），文件名 3dm{文章id}_{页码}_{序号}.ext
（uploader 上传后为 {时间戳}_3dm…，admin 审核 getSourceGroup 据此标「3DM{文章id}」），
由 uploader 的 watch_folders 接力上传 COS（uploader 侧还有 md5/pHash/文案 去重兜底）。

用法：
  py tools/3dm/3dm_scraper.py                     # 默认慢速滴灌
  py tools/3dm/3dm_scraper.py --max-images 5      # 临时改上限
  py tools/3dm/3dm_scraper.py --dry-run           # 只列候选文章/图片，不下载不记状态
  py tools/3dm/3dm_scraper.py --delay-scale 0.2   # 测试用：等比压缩所有延迟（勿常驻）
可选 tools/3dm/config.json 覆盖默认参数（键同 DEFAULT_CONFIG，运行时目录不入库）。
"""

import argparse
import html
import json
import logging
import random
import re
import sys
import time
import warnings
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

# venv 里 requests 启动自检的提示性告警（urllib3 版本不匹配），不影响功能，别污染 GUI 日志
warnings.filterwarnings("ignore", message=".*doesn't match a supported version.*")

import requests

BASE = "https://www.3dmgame.com"
LIST_URL = f"{BASE}/bagua_65_"           # + 页码 + "/"；「人在囧图」子频道
ARTICLE_URL = f"{BASE}/bagua/"           # + {id}.html 或 {id}_N.html

# 列表主区/正文容器的锚点：找不到即视为页面结构变更（宁可报错收手，也不去侧栏推荐里乱抓）
LIST_MARK = '<div class="news_list">'
LIST_ITEM_RE = re.compile(r'<li class="selectpost">(.*?)</li>', re.S)
ITEM_ID_RE = re.compile(r'href="https?://www\.3dmgame\.com/bagua/(\d+)\.html"')
ITEM_TITLE_RE = re.compile(r'<div class="bt">(.*?)</div>', re.S)
ITEM_TIME_RE = re.compile(r'<span class="time">\s*(?:<i>\s*</i>)?\s*(\d{4}-\d{2}-\d{2})')  # 发布日期 YYYY-MM-DD
CONTENT_MARK = '<div class="news_warp_center">'
PAGER_MARK = '<div class="pagewrap">'
NEXT_PAGE_RE = re.compile(r'<li class="next">\s*<a href="([^"]+)"')
IMG_TAG_RE = re.compile(r"<img\b[^>]*>", re.I)
IMG_SRC_RE = re.compile(r'\ssrc="([^"]+)"')
IMG_LAZY_RE = re.compile(r'\sdata-(?:original|src)="([^"]+)"')

# 近两年主流桌面 Chrome，轮换太勤反而假，整轮抽一个固定用
UA_POOL = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
]
PAGE_HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
}
IMG_HEADERS = {
    # 仿浏览器加载 <img>：图片专用 Accept（Referer 按所在页现填）
    "Accept": "image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8",
}

ALLOWED_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"}
MIN_BYTES, MAX_BYTES = 5 * 1024, 25 * 1024 * 1024

DEFAULT_CONFIG = {
    "save_dir": r"C:\Users\w\Downloads\3dm",
    "series_keywords": ["3DM轻松一刻第", "内涵囧图"],  # 标题含任一即抓；「福利囧图」偏擦边不在列
    "page_delay_range": [5, 12],        # 网页请求间隔（列表页/文章页，秒，区间随机）
    "img_delay_range": [5, 12],         # 图片下载间隔（秒，区间随机）
    "rest_every_range": [15, 25],       # 每随机 N 个请求歇一会儿
    "rest_range": [30, 90],             # 长歇时长（秒）
    "start_jitter_range": [10, 70],     # 启动前随机等待（秒）
    "max_images_per_run": 300,          # 单轮图片安全上限，0=不限制；两天窗口全量最多约 3 篇 240 张，此值只兜底异常跑不完的情况
    "max_articles_per_run": 3,          # 每轮最多抓几篇（两天窗口内至多 3 篇：轻松一刻×2 + 内涵囧图；超出留到下轮）
    "backfill_days": 2,                 # 只抓最近 N 天（含今天）发布的文章，默认 2=昨天+今天；更早的不回补
    "max_list_pages_per_run": 3,        # 每轮最多翻的列表页（每页 20 篇 ≈ 1 个月；窗口只有 2 天，翻到早于窗口的那篇即停）
    "max_pages_per_article": 0,         # 每篇最多翻几页，0=不限制（嫌一期 80 张太多可设 5=只取前 20 张）
    "max_consecutive_img_fail": 5,      # 图片连续失败 N 次即熔断装死（疑似被限流时立即收手）
    "connect_timeout": 10,
    "read_timeout": 30,
    "max_retries": 3,
    "retry_backoff_range": [60, 120],   # 403/429/5xx 重试前退避（秒）
}

LOGGER = logging.getLogger("3dm")


# 控制台白名单：阶段/进度/收尾行。逐页逐张明细（PAGE_OK/IMG_OK/IMG_SKIP/IMG_HAVE/PACE_WAIT）只进文件
CONSOLE_PHASE_KEYWORDS = (
    "3DM_RUN_START", "3DM_RUN_END", "3DM_NOTHING",
    "3DM_LIST_OK", "3DM_SERIES_SKIP", "3DM_ARTICLE_START", "3DM_ARTICLE_DONE",
    "3DM_PROGRESS", "3DM_CAP_REACHED", "3DM_ABORT",
    "3DM_CONFIG_LOADED", "3DM_CONFIG_BAD",
)


class _ConsolePhaseFilter(logging.Filter):
    """WARNING+ 一律放行；INFO 按 CONSOLE_PHASE_KEYWORDS 白名单放行"""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.levelno >= logging.WARNING:
            return True
        msg = record.getMessage()
        return any(k in msg for k in CONSOLE_PHASE_KEYWORDS)


def setup_logging(log_dir: Path, console_info: bool = False) -> None:
    log_dir.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
    fh = logging.FileHandler(log_dir / "3dm.log", encoding="utf-8")
    fh.setLevel(logging.INFO)
    fh.setFormatter(fmt)
    # 控制台：WARNING+（失败/退避/熔断）全出；INFO 只出白名单阶段行，GUI 日志不刷屏。
    # --console-info 才放全量逐张明细（排障用）
    sh = logging.StreamHandler(sys.stdout)
    sh.setLevel(logging.INFO)
    sh.setFormatter(fmt)
    if not console_info:
        sh.addFilter(_ConsolePhaseFilter())
    LOGGER.addHandler(fh)
    LOGGER.addHandler(sh)
    LOGGER.setLevel(logging.INFO)


def load_config(base_dir: Path) -> dict:
    cfg = dict(DEFAULT_CONFIG)
    cfg_file = base_dir / "config.json"
    if cfg_file.exists():
        try:
            cfg.update(json.loads(cfg_file.read_text(encoding="utf-8")))
            LOGGER.info("3DM_CONFIG_LOADED 覆盖默认配置: %s", cfg_file)
        except (json.JSONDecodeError, OSError) as e:
            LOGGER.warning("3DM_CONFIG_BAD 配置读取失败，用默认值: %s", e)
    return cfg


def load_state(cache_dir: Path) -> dict:
    f = cache_dir / "state.json"
    if f.exists():
        try:
            return json.loads(f.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            # 状态丢了也只重抓时间窗内的文章，不会把历史整批重下（uploader 去重再兜一层）
            LOGGER.warning("3DM_STATE_BAD 状态文件损坏，按首次运行处理")
    return {}


def date_window(days: int, today: str | None = None) -> tuple:
    """时间窗 (最早日期, 今天)，'YYYY-MM-DD' 字符串可直接比较。

    按北京时间算：站方发布时间就是北京时间，免得本机时区/时钟把窗口挪偏。
    today 可注入（测试用）。
    """
    now = datetime.now(timezone(timedelta(hours=8))) if today is None else datetime.strptime(today, "%Y-%m-%d")
    today_s = now.strftime("%Y-%m-%d")
    days = max(1, int(days))
    return ((now - timedelta(days=days - 1)).strftime("%Y-%m-%d"), today_s)


def save_state(cache_dir: Path, state: dict) -> None:
    cache_dir.mkdir(parents=True, exist_ok=True)
    f = cache_dir / "state.json"
    f.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")


def parse_list_page(text: str) -> list:
    """列表页主区 → [(文章id, 标题, 发布日期'YYYY-MM-DD')]（按页面顺序，新→旧；缺发布时间的日期记 ''）"""
    st = text.find(LIST_MARK)
    if st < 0:
        raise RuntimeError("列表主区 news_list 未找到（页面结构变更或被拦截）")
    en = text.find("</ul>", st)
    items = []
    for block in LIST_ITEM_RE.findall(text[st:en if en > st else len(text)]):
        m_id, m_title, m_time = ITEM_ID_RE.search(block), ITEM_TITLE_RE.search(block), ITEM_TIME_RE.search(block)
        if m_id and m_title:
            title = html.unescape(re.sub(r"<[^>]+>", "", m_title.group(1))).strip()
            items.append((int(m_id.group(1)), title, m_time.group(1) if m_time else ""))
    if not items:
        raise RuntimeError("列表主区没有解析到文章（页面结构变更或被拦截）")
    return items


def parse_article_page(text: str, aid: int) -> tuple:
    """文章页 → (正文图 URL 列表, 下一页 URL 或 None)

    只认 next 链接且必须是同一篇文章的分页；末页分页器为 <li class="next disabled"> 无 <a> → None。
    """
    st = text.find(CONTENT_MARK)
    if st < 0:
        raise RuntimeError("正文容器 news_warp_center 未找到（页面结构变更或被拦截）")
    en = text.find(PAGER_MARK, st)
    if en < 0:
        en = text.find("</div>", st)
    if en < 0:
        raise RuntimeError("正文容器没有结束标记（页面结构变更或被拦截）")
    urls = []
    for tag in IMG_TAG_RE.findall(text[st:en]):
        m = IMG_SRC_RE.search(tag) or IMG_LAZY_RE.search(tag)
        if m and m.group(1):
            urls.append(html.unescape(m.group(1)))
    m = NEXT_PAGE_RE.search(text)
    nxt = m.group(1) if m else None
    if nxt and not re.fullmatch(rf"{ARTICLE_URL}{aid}_\d+\.html", nxt):
        nxt = None  # next 指向别处（非本篇分页）：不跟，防跳到其他文章
    return urls, nxt


class HumanPacer:
    """拟人节奏器：抖动间隔 + 周期性长歇 + 可整体缩放（测试用）"""

    def __init__(self, cfg: dict, scale: float):
        self.cfg = cfg
        self.scale = max(0.0, scale)
        self._req_count = 0
        self._rest_at = random.randint(*cfg["rest_every_range"])

    def _sleep(self, sec: float, reason: str) -> None:
        sec = sec * self.scale
        if sec > 0:
            LOGGER.info("3DM_PACE_WAIT %s %.1fs", reason, sec)
            time.sleep(sec)

    def pace(self, kind: str) -> None:
        lo, hi = self.cfg[f"{kind}_delay_range"]
        self._sleep(random.uniform(lo, hi), f"{kind}_delay")
        self._req_count += 1
        if self._req_count >= self._rest_at:
            lo, hi = self.cfg["rest_range"]
            self._sleep(random.uniform(lo, hi), "rest")
            self._rest_at = self._req_count + random.randint(*self.cfg["rest_every_range"])


class ThreeDmScraper:
    def __init__(self, cfg: dict, dry_run: bool, scale: float, cache_dir=None, today: str | None = None):
        self.cfg = cfg
        self.dry_run = dry_run
        self.pacer = HumanPacer(cfg, scale)
        # 状态目录可注入：离线测试必须重指 tmp，别碰真实水位
        self.cache_dir = Path(cache_dir) if cache_dir else Path(__file__).parent / "cache"
        self.state = load_state(self.cache_dir)
        self.state.setdefault("done", {})
        self.state.pop("floor_id", None)  # 旧版「历史截止线」，已被时间窗取代
        # 时间窗（默认今天+昨天）；today 可注入（测试用，'YYYY-MM-DD'）
        self.window = date_window(cfg.get("backfill_days", 2), today)
        self.newest_desc = ""  # 列表最新一篇（日期+标题），没东西可抓时写进 NOTHING 给用户一个交代
        self.save_dir = Path(cfg["save_dir"])
        if not self.dry_run:
            self.save_dir.mkdir(parents=True, exist_ok=True)
        self.downloaded = 0
        self.candidates = 0
        self.pages_used = 0
        self.articles_done = 0
        self.img_fail_streak = 0
        self.stop_reason = None

        self.sess = requests.Session()
        # trust_env=False：无视 Windows 系统代理。requests 默认经 urllib.getproxies()
        # 读注册表代理（ProxyEnable），VPN 节点抖动/掉线时被劫进隧道的国内流量跟着
        # 陪葬（煎蛋 11-12 ProxyError 实案）。3DM 与图片 CDN 全是国内直连，本就无需代理。
        self.sess.trust_env = False
        self.sess.headers.update({
            "User-Agent": random.choice(UA_POOL),
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        })

    # ---------- 底层请求 ----------

    def _get(self, url: str, headers: dict, **kw) -> requests.Response:
        timeout = (self.cfg["connect_timeout"], self.cfg["read_timeout"])
        last_exc = None
        for attempt in range(1, self.cfg["max_retries"] + 1):
            try:
                r = self.sess.get(url, headers=headers, timeout=timeout, **kw)
                if r.status_code in (403, 429, 500, 502, 503, 504):
                    raise requests.HTTPError(f"HTTP {r.status_code}")
                return r
            except requests.RequestException as e:
                last_exc = e
                if attempt >= self.cfg["max_retries"]:
                    break
                lo, hi = self.cfg["retry_backoff_range"]
                wait = random.uniform(lo, hi) * attempt
                LOGGER.warning("3DM_BACKOFF 第%d次失败(%s) 退避%.0fs", attempt, e, wait)
                time.sleep(wait * self.pacer.scale)
        raise last_exc

    def _fetch_page(self, url: str, referer: str) -> str:
        self.pacer.pace("page")
        self.pages_used += 1
        r = self._get(url, headers={**PAGE_HEADERS, "Referer": referer})
        return r.content.decode("utf-8", "replace")

    # ---------- 列表 ----------

    def series_match(self, title: str) -> bool:
        return any(k in title for k in self.cfg["series_keywords"])

    def get_list_page(self, page: int) -> list:
        referer = f"{LIST_URL}{page - 1}/" if page > 1 else f"{BASE}/bagua/"
        return parse_list_page(self._fetch_page(f"{LIST_URL}{page}/", referer))

    def collect_articles(self) -> list:
        """挑出本轮要抓的文章（新→旧）：标题命中系列、发布日期在时间窗内、未抓完。

        列表翻到「本页最旧一篇早于窗口」即停（再往旧没有窗口内的货）。条目缺发布时间的
        没法证明在窗口内：不抓并告警——页面结构变了要让人看见，而不是默默抓一堆旧文章。
        """
        since, today = self.window
        yesterday = (datetime.strptime(today, "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%d")
        limit = self.cfg["max_articles_per_run"]
        picked, picked_ids = [], set()
        for page in range(1, self.cfg["max_list_pages_per_run"] + 1):
            items = self.get_list_page(page)
            if not self.newest_desc:
                aid, title, dt = items[0]
                self.newest_desc = f"{dt or '????-??-??'}「{title[:20]}」"
            fresh, skipped, stale, undated, done_in = [], [], [], [], []
            for aid, title, dt in items:
                if not self.series_match(title):
                    skipped.append(f"{aid} {dt or '????-??-??'} {title[:16]}")
                elif not dt:
                    undated.append(f"{aid} {title[:16]}")
                elif not since <= dt <= today:
                    stale.append(f"{aid} {dt} {title[:16]}")
                elif str(aid) in self.state["done"]:
                    done_in.append(aid)
                else:
                    fresh.append((aid, title, dt))
            for aid, title, dt in fresh:
                if aid not in picked_ids:  # 同一篇跨列表页重复出现只取一次
                    picked_ids.add(aid)
                    picked.append((aid, title, dt))
            if undated:
                LOGGER.warning("3DM_LIST_DATE_MISS 列表条目缺发布时间，不抓（页面结构变了？）: %s", "; ".join(undated))
            dist = Counter(dt for _, _, dt in picked)
            dist_s = " ".join(
                f"{'今天' if d == today else '昨天' if d == yesterday else d}{n}篇"
                for d, n in sorted(dist.items(), reverse=True)
            )
            LOGGER.info(
                "3DM_LIST_OK p%d %d篇 窗口=%s~%s 待抓%d篇(%s) 窗口内已完成%d篇 窗口外%d篇 非目标系列%d篇 列表最新=%s",
                page, len(items), since[5:], today[5:], len(picked), dist_s or "无",
                len(done_in), len(stale), len(skipped), self.newest_desc,
            )
            if skipped:
                LOGGER.info("3DM_SERIES_SKIP 标题未命中系列白名单: %s", "; ".join(skipped))
            if stale:
                LOGGER.info("3DM_STALE_SKIP 发布日期不在窗口 %s~%s 内，不抓: %s", since, today, "; ".join(stale))
            dated = [dt for _, _, dt in items if dt]
            if (dated and min(dated) < since) or len(picked) >= limit:
                break
        return picked[:limit]

    # ---------- 图片 ----------

    def _img_fail(self, level: int, aid: int, msg: str) -> None:
        """图片失败/跳过统一入口：连击计数，连续失败达到阈值即熔断装死（疑似被限流）"""
        LOGGER.log(level, msg)
        self.img_fail_streak += 1
        if self.img_fail_streak >= self.cfg["max_consecutive_img_fail"]:
            self.stop_reason = f"图片连续失败{self.img_fail_streak}次，疑似被限流，装死收工"
            LOGGER.warning("3DM_IMG_BREAKER %s", self.stop_reason)

    def download_image(self, url: str, aid: int, page_no: int, idx: int, referer: str) -> bool:
        if self.dry_run:
            LOGGER.info("3DM_CAND(DRY) %d p%d-%d %s", aid, page_no, idx, url)
            return True

        ext = Path(url.split("?")[0]).suffix.lower()
        if ext not in ALLOWED_EXTS:
            ext = ""  # 从 Content-Type 补
        path = self.save_dir / f"3dm{aid}_{page_no:02d}_{idx:02d}{ext}"

        # 幂等兜底：目标文件已在本地（上轮抓到一半被打断也不重复下载、不报错）
        if path.exists():
            LOGGER.info("3DM_IMG_HAVE %d %s", aid, path.name)
            return True

        self.pacer.pace("img")
        try:
            r = self._get(url, headers={**IMG_HEADERS, "Referer": referer}, stream=True)
        except requests.RequestException as e:
            self._img_fail(logging.ERROR, aid, f"3DM_IMG_FAIL id={aid} {url} err={e}")
            return False

        ctype = (r.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if r.status_code == 404 or "text/html" in ctype:
            self._img_fail(logging.WARNING, aid, f"3DM_IMG_SKIP id={aid} 无效资源({ctype or r.status_code}) {url}")
            return False
        if not ctype.startswith("image/"):
            self._img_fail(logging.WARNING, aid, f"3DM_IMG_SKIP id={aid} 非图片Content-Type={ctype} {url}")
            return False
        if not ext:
            ext = "." + (ctype.split("/", 1)[1] if "/" in ctype else "jpg")
            ext = ext.replace("jpeg", "jpg")
            path = self.save_dir / f"3dm{aid}_{page_no:02d}_{idx:02d}{ext}"

        size = 0
        tmp = path.with_suffix(path.suffix + ".part")
        try:
            with tmp.open("wb") as f:
                for chunk in r.iter_content(chunk_size=64 * 1024):
                    size += len(chunk)
                    if size > MAX_BYTES:
                        raise ValueError("超过大小上限")
                    f.write(chunk)
            if size < MIN_BYTES:
                tmp.unlink(missing_ok=True)
                self._img_fail(logging.WARNING, aid, f"3DM_IMG_SKIP id={aid} 过小{size}B {url}")
                return False
            tmp.rename(path)
        except Exception as e:  # 下载中途断流/超大
            tmp.unlink(missing_ok=True)
            self._img_fail(logging.ERROR, aid, f"3DM_IMG_FAIL id={aid} size={size}B err={e} {url}")
            return False

        self.downloaded += 1
        self.img_fail_streak = 0
        LOGGER.info("3DM_IMG_OK id=%d %dB %s", aid, size, path.name)
        if self.downloaded % 10 == 0:
            LOGGER.info("3DM_PROGRESS 本轮已下载%d张", self.downloaded)
        return True

    # ---------- 主流程 ----------

    def process_article(self, aid: int, title: str, dt: str) -> None:
        LOGGER.info("3DM_ARTICLE_START %d %s %s", aid, dt or "????-??-??", title)

        url, referer, page_no, got = f"{ARTICLE_URL}{aid}.html", f"{LIST_URL}1/", 0, 0
        while url and not self.stop_reason:
            try:
                imgs, nxt = parse_article_page(self._fetch_page(url, referer), aid)
            except (RuntimeError, requests.RequestException) as e:
                # 连续退避重试后仍失败：装死收手，本篇不记 done，下轮重扫（已有文件幂等跳过）
                self.stop_reason = f"文章页异常:{e}"
                LOGGER.error("3DM_ABORT %s", self.stop_reason)
                break
            page_no, referer = page_no + 1, url
            LOGGER.info("3DM_PAGE_OK %d p%d %d张", aid, page_no, len(imgs))
            for i, u in enumerate(imgs, 1):
                if self.cfg["max_images_per_run"] and self.downloaded >= self.cfg["max_images_per_run"]:
                    self.stop_reason = f"图片数达上限{self.cfg['max_images_per_run']}"
                    LOGGER.info("3DM_CAP_REACHED %s", self.stop_reason)
                    break
                self.candidates += 1
                if self.download_image(u, aid, page_no, i, referer):
                    got += 1
            url = nxt
            if self.cfg["max_pages_per_article"] and page_no >= self.cfg["max_pages_per_article"]:
                LOGGER.info("3DM_CAP_REACHED 文章%d 翻页数达上限%d", aid, self.cfg["max_pages_per_article"])
                break

        if self.stop_reason:
            return  # 半途而废：不记 done，下轮重扫
        if not self.dry_run:
            self.state["done"][str(aid)] = {"date": dt, "title": title[:40], "pages": page_no, "imgs": got}
            save_state(self.cache_dir, self.state)
        self.articles_done += 1
        LOGGER.info("3DM_ARTICLE_DONE %d %s %d页%d张", aid, dt or "????-??-??", page_no, got)

    def run(self) -> None:
        articles = self.collect_articles()
        if not articles:
            LOGGER.info("3DM_NOTHING %s~%s 没有待抓文章（窗口内命中系列的都已处理完） 列表最新=%s",
                        self.window[0], self.window[1], self.newest_desc or "-")
        for aid, title, dt in articles:
            if self.stop_reason:
                break
            self.process_article(aid, title, dt)

        LOGGER.info(
            "3DM_RUN_END 下载%d张 候选%d张 文章完成%d/%d篇 网页%d个 停因=%s",
            self.downloaded, self.candidates, self.articles_done, len(articles),
            self.pages_used, self.stop_reason or "自然跑完",
        )


def main() -> int:
    ap = argparse.ArgumentParser(description="3DM「人在囧图」慢速抓取器")
    ap.add_argument("--max-images", type=int, help="本轮最多下载图片数（默认取配置）")
    ap.add_argument("--max-articles", type=int, help="本轮最多抓几篇文章（默认取配置）")
    ap.add_argument("--backfill-days", type=int, help="只抓最近 N 天（含今天）发布的文章，默认 2=昨天+今天")
    ap.add_argument("--save-dir", help="图片保存目录（默认取配置）")
    ap.add_argument("--cache-dir", help="状态文件目录（默认 tools/3dm/cache；测试用，别碰真实水位）")
    ap.add_argument("--delay-scale", type=float, default=1.0,
                    help="所有延迟等比缩放，仅测试用（0.2=五分之一速）")
    ap.add_argument("--console-info", action="store_true",
                    help="控制台输出 INFO 级逐请求进度（排障用；默认只有阶段行/告警/汇总）")
    ap.add_argument("--dry-run", action="store_true", help="只列候选文章/图片，不下载不记状态")
    args = ap.parse_args()

    base_dir = Path(__file__).parent
    setup_logging(base_dir / "logs", console_info=args.console_info)
    cfg = load_config(base_dir)
    for k, a in (("max_images_per_run", args.max_images), ("max_articles_per_run", args.max_articles),
                 ("backfill_days", args.backfill_days), ("save_dir", args.save_dir)):
        if a is not None:
            cfg[k] = a

    since, today = date_window(cfg.get("backfill_days", 2))
    jitter = random.uniform(*cfg["start_jitter_range"]) * max(0.0, args.delay_scale)
    LOGGER.info("3DM_RUN_START dry_run=%s 窗口=%s~%s（最近%d天） 上限=图%s/篇%d 启动等待%.0fs",
                args.dry_run, since, today, max(1, int(cfg.get("backfill_days", 2))),
                cfg["max_images_per_run"], cfg["max_articles_per_run"], jitter)
    time.sleep(jitter)

    try:
        ThreeDmScraper(cfg, args.dry_run, args.delay_scale, cache_dir=args.cache_dir).run()
    except Exception:
        LOGGER.exception("3DM_FATAL 未预期异常")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
