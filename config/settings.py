import os
from dotenv import load_dotenv

load_dotenv()

# ── TradingView ───────────────────────────────────────────
TV_NEWS_BASE_URL = "https://news-mediator.tradingview.com"
TV_NEWS_LIST_PATH = "/news-flow/v2/news"
TV_NEWS_LIST_PATH_PUBLIC = "/public/news-flow/v2/news"
TV_NEWS_DETAIL_PATH = "/public/news/v1/story"

TV_FILTER_LANG = os.getenv("TV_FILTER_LANG", "en")   # 保留向后兼容


def _parse_list(env_key: str, default: str = "") -> list[str]:
    raw = os.getenv(env_key, default).strip()
    return [s.strip() for s in raw.split(",") if s.strip()] if raw else []


TV_FETCH_LANGS: list[str] = _parse_list("TV_FETCH_LANGS", "en,zh-Hans")


# ── 新闻筛选自选表 ────────────────────────────────────────
TV_FILTER_SYMBOLS: list[str] = _parse_list("TV_FILTER_SYMBOLS", "")
TV_FILTER_MARKETS: list[str] = _parse_list(
    "TV_FILTER_MARKETS",
    "bond,corp_bond,crypto,economic,etf,forex,futures,index",
)
TV_FILTER_CORP_ACTIVITIES: list[str] = _parse_list("TV_FILTER_CORP_ACTIVITIES", "")
TV_FILTER_ECONOMIC_CATEGORIES: list[str] = _parse_list("TV_FILTER_ECONOMIC_CATEGORIES", "")
TV_FILTER_PROVIDERS: list[str] = _parse_list("TV_FILTER_PROVIDERS", "")

# 是否抓取新闻正文
FETCH_STORY_BODY = os.getenv("FETCH_STORY_BODY", "false").lower() == "true"

# ── Pipeline ──────────────────────────────────────────────
POLL_INTERVAL_SECONDS = 60
TV_MAX_PAGES = 3
MIN_URGENCY = 1
BLOCKED_PROVIDERS: list[str] = []
BLOCKED_KEYWORDS: list[str] = ["advertisement", "sponsored", "press release"]

# ── Database ──────────────────────────────────────────────
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.path.join(BASE_DIR, "data", "tv_news.db")
COOKIE_PATH = os.path.join(BASE_DIR, "data", "cookies.json")
LOG_PATH = os.path.join(BASE_DIR, "logs", "tv_news.log")
NEWS_RETENTION_DAYS = 30

# ── Proxy ─────────────────────────────────────────────────
HTTP_PROXY = os.getenv("HTTP_PROXY", os.getenv("ALL_PROXY", ""))

# ── WebSocket 实时行情 ────────────────────────────────────
TV_PRICE_SYMBOLS: list[str] = _parse_list(
    "TV_PRICE_SYMBOLS",
    "BINANCE:BTCUSDT,BINANCE:ETHUSDT,BINANCE:SOLUSDT,BINANCE:BNBUSDT,BINANCE:XRPUSDT"
)
ENABLE_PRICE_TRACKER = os.getenv("ENABLE_PRICE_TRACKER", "false").lower() == "true"

# ── AI Provider ────────────────────────────────────────────
# MiniMax API 配置。v1.3 起洞察模块已移除，这里只保留 provider 配置本身，
# 供 /system 与 /config/backfill 展示；新的洞察方案接入时再决定如何使用。
MINIMAX_API_KEY: str = os.getenv("MINIMAX_API_KEY", "")
MINIMAX_BASE_URL: str = os.getenv("MINIMAX_BASE_URL", "https://api.minimaxi.com/anthropic/v1")
MINIMAX_MODEL: str = os.getenv("MINIMAX_MODEL", "MiniMax-M3")

# ── 情报板块推理通道（v1.4 P2）────────────────────────────────
# 千问 Token Plan，OpenAI 兼容端点。实测可用模型 deepseek-v4.1-flash-1017。
# API key 不在此处、也不在 .env：由 core/qianwen_client 在调用时从
# ~/.dsh/.credentials.yaml 的 DASHSCOPE_API_KEY 读取，避免密钥散落。
INTEL_MODEL: str = os.getenv("INTEL_MODEL", "deepseek-v4.1-flash-1017")
INTEL_BASE_URL: str = os.getenv(
    "INTEL_BASE_URL", "https://token-plan.maas.qianwenaiapi.com/compatible-mode/v1"
)
INTEL_REASONING_EFFORT: str = os.getenv("INTEL_REASONING_EFFORT", "high")
# 思考与回答共享此预算：实测 high 档思考约 7.9k token，8192 会把回答截断。
INTEL_MAX_TOKENS: int = int(os.getenv("INTEL_MAX_TOKENS", "24000"))
INTEL_TIMEOUT_SECONDS: int = int(os.getenv("INTEL_TIMEOUT_SECONDS", "300"))
# 任务包 / 原始响应 / 结果 / receipt 的落盘根目录（gitignored）。
INTEL_TASK_ROOT: str = os.getenv("INTEL_TASK_ROOT", "")

# 每日自动推演。**默认关闭**：一次 run 实测约 5.8 万 token，需显式开启。
# 开启后每天 INTEL_AUTO_HOUR:INTEL_AUTO_MINUTE（Asia/Shanghai）跑一次并 sweep。
# 失败只记 system_state，不影响新闻轮询；当天已尝试则不再重试。
INTEL_AUTO_RUN: bool = os.getenv("INTEL_AUTO_RUN", "").lower() in ("1", "true", "yes")
INTEL_AUTO_HOUR: int = int(os.getenv("INTEL_AUTO_HOUR", "4"))
INTEL_AUTO_MINUTE: int = int(os.getenv("INTEL_AUTO_MINUTE", "10"))

# 话题分类循环（U1）。默认开启：实测 6h 窗口仅约 1 条需 LLM，
# 其余全由确定性规则覆盖，成本近乎为零。事件生命周期中位 1.3h，
# 日频会让事件上台时已过期约 20h，故按 2h 增量。
INTEL_CLASSIFY_RUN: bool = os.getenv("INTEL_CLASSIFY_RUN", "true").lower() in ("1", "true", "yes")
INTEL_CLASSIFY_INTERVAL_H: int = int(os.getenv("INTEL_CLASSIFY_INTERVAL_H", "2"))
INTEL_CLASSIFY_WINDOW_H: int = int(os.getenv("INTEL_CLASSIFY_WINDOW_H", "6"))

# 新闻抽取日程循环（U2）。默认开启：实测前瞻线索仅约 2%，
# 6h 窗口通常只有几条候选（约 500 token），成本极低；
# 但抽出的日程多在未来 0-3 天，不常跑就会「抽出来就过期」。
INTEL_SCHEDULE_RUN: bool = os.getenv("INTEL_SCHEDULE_RUN", "true").lower() in ("1", "true", "yes")
INTEL_SCHEDULE_INTERVAL_H: int = int(os.getenv("INTEL_SCHEDULE_INTERVAL_H", "6"))
INTEL_SCHEDULE_WINDOW_H: int = int(os.getenv("INTEL_SCHEDULE_WINDOW_H", "6"))
