"""
Tests for trade.phase.* i18n keys (v1.3 Phase 3).

覆盖：
- zh-Hans 和 en 模式下都存在 trade.phase.* 所有键
- 缺失键 t() 返回 key 本身（I18N 标准行为）
- 中英双语值都不为空，且 emoji 都被保留

不真的跑 JS（用 Python re 解析 i18n.js 文件，提取 DICT 字面量）。
"""
import os
import re
import sys
import unittest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
I18N_JS_PATH = os.path.join(PROJECT_ROOT, "web", "i18n.js")


# 期望存在的键（统一权威表 — 修改时同步 zh / en）
EXPECTED_PHASE_KEYS = [
    "global_narrative",
    "review",
    "period_insights",
    "trade_daily",
    "trade_reflector",
    "alert",
    "schedule_6h",
    "schedule_daily_4am",
    "schedule_daily_4_01",
    "schedule_daily_23",
    "status_ok",
    "status_fail",
    "status_never",
    "fail_count",
    "alert_active",
    "alert_inactive",
]

EXPECTED_FULL_KEYS = [f"trade.phase.{k}" for k in EXPECTED_PHASE_KEYS]


def _extract_brace_block(src, start_idx):
    """从 src[start_idx]（应当是 `{`）开始，提取匹配的 `...` 块。
    返回 (block_content, end_idx)，其中 end_idx 是匹配的 `}` 之后的位置。
    """
    assert src[start_idx] == "{", f"expected '{{' at {start_idx}, got {src[start_idx]!r}"
    depth = 1
    i = start_idx + 1
    in_string = None
    in_line_comment = False
    in_block_comment = False
    while i < len(src):
        c = src[i]
        # 注释处理
        if in_line_comment:
            if c == "\n":
                in_line_comment = False
            i += 1
            continue
        if in_block_comment:
            if c == "*" and i + 1 < len(src) and src[i + 1] == "/":
                in_block_comment = False
                i += 2
                continue
            i += 1
            continue
        if in_string:
            if c == "\\" and i + 1 < len(src):
                i += 2
                continue
            if c == in_string:
                in_string = None
            i += 1
            continue
        if c in ('"', "'", "`"):
            in_string = c
            i += 1
            continue
        if c == "/" and i + 1 < len(src):
            nx = src[i + 1]
            if nx == "/":
                in_line_comment = True
                i += 2
                continue
            if nx == "*":
                in_block_comment = True
                i += 2
                continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return src[start_idx + 1:i], i + 1
        i += 1
    raise ValueError("unterminated brace block")


def _find_key_block(src, key, after=0):
    """在 src[after:] 之后找 `key: { ... }` 块，返回内层 dict 字符串。
    key 必须是裸 JS 标识符（无引号）。
    """
    # 用 lookahead 找 `key:` 紧跟 `{`
    pattern = re.compile(rf"\b{re.escape(key)}\s*:\s*\{{")
    m = pattern.search(src, after)
    if not m:
        return None
    brace_start = m.end() - 1  # position of '{'
    block, _ = _extract_brace_block(src, brace_start)
    return block


def _parse_dict_strings(block):
    """
    把 JS object 字面量（key: 'value' 形式）解析为 { key: value_str }。
    只能处理单层（嵌套对象只会跳过）。
    用于扁平化 phase 子 dict。
    """
    out = {}
    # 匹配 key: 'value' 或 key: "value" — value 里可能有 escaped quote
    # 用非贪婪 + 回溯，避免吞掉逗号后的内容
    pattern = re.compile(
        r"""\b([A-Za-z_][A-Za-z0-9_]*)\s*:\s*['"](.+?)['"]""",
        re.DOTALL,
    )
    for m in pattern.finditer(block):
        key = m.group(1)
        val = m.group(2)
        # 解码 \\n \\t \\\\ \\' \\" 等常见 JS 字符串转义
        # 但保留非 ASCII 字符（emoji、中文）原样
        try:
            # 先按 latin-1 解码得到原始字节，再用 unicode_escape 处理 ASCII 部分
            val = val.encode("latin-1").decode("unicode_escape").encode("latin-1").decode("utf-8")
        except (UnicodeDecodeError, UnicodeEncodeError):
            # 退路：原样保留
            pass
        out[key] = val
    return out


def _parse_i18n_phase_dicts():
    """提取 DICT['zh-Hans']['trade']['phase'] 和 DICT['en']['trade']['phase']。"""
    with open(I18N_JS_PATH, "r", encoding="utf-8") as f:
        src = f.read()

    out = {}
    for lang in ("zh-Hans", "en"):
        # 找 `'lang': {` 起点
        m = re.search(rf"['\"]({re.escape(lang)})['\"]\s*:\s*\{{", src)
        if not m:
            out[lang] = {}
            continue
        lang_brace_start = m.end() - 1
        lang_block, lang_end = _extract_brace_block(src, lang_brace_start)
        out[lang] = lang_block
    return out


class I18nPhaseKeysTest(unittest.TestCase):
    """trade.phase.* 双语键存在性 + 值完整性"""

    phase_dicts = {}  # class-level, filled by setUpClass
    lang_blocks = {}

    @classmethod
    def setUpClass(cls):
        cls.lang_blocks = _parse_i18n_phase_dicts()
        # 从 lang block 里提取 trade → phase → key/values
        cls.phase_dicts = {}
        for lang, lang_block in cls.lang_blocks.items():
            trade_block = _find_key_block(lang_block, "trade")
            if trade_block is None:
                cls.phase_dicts[lang] = {}
                continue
            phase_block = _find_key_block(trade_block, "phase")
            if phase_block is None:
                cls.phase_dicts[lang] = {}
                continue
            cls.phase_dicts[lang] = _parse_dict_strings(phase_block)
        # 让另一个 test class 也能拿到
        I18nFallbackTest._phase_dicts_holder = cls.phase_dicts

    def test_i18n_file_exists(self):
        self.assertTrue(os.path.exists(I18N_JS_PATH), f"找不到 {I18N_JS_PATH}")

    def test_zh_phase_dict_nonempty(self):
        self.assertGreater(len(self.phase_dicts["zh-Hans"]), 10,
                           "zh-Hans phase 字典解析结果太小，可能解析失败")

    def test_en_phase_dict_nonempty(self):
        self.assertGreater(len(self.phase_dicts["en"]), 10,
                           "en phase 字典解析结果太小，可能解析失败")

    def test_zh_has_all_phase_keys(self):
        """zh-Hans 模式下所有 trade.phase.* 键都存在"""
        zh = self.phase_dicts["zh-Hans"]
        for k in EXPECTED_PHASE_KEYS:
            self.assertIn(k, zh, f"zh-Hans 缺少 trade.phase.{k}")
            self.assertTrue(zh[k].strip(),
                            f"zh-Hans trade.phase.{k} 值为空")

    def test_en_has_all_phase_keys(self):
        """en 模式下所有 trade.phase.* 键都存在"""
        en = self.phase_dicts["en"]
        for k in EXPECTED_PHASE_KEYS:
            self.assertIn(k, en, f"en 缺少 trade.phase.{k}")
            self.assertTrue(en[k].strip(),
                            f"en trade.phase.{k} 值为空")

    def test_zh_en_keys_symmetric(self):
        """中英双语键集合完全一致（无遗漏）"""
        self.assertEqual(set(self.phase_dicts["zh-Hans"].keys()),
                         set(self.phase_dicts["en"].keys()),
                         "phase 键不对称")

    def test_expected_full_keys_subset(self):
        """期望的 16 个键全部命中"""
        zh = self.phase_dicts["zh-Hans"]
        en = self.phase_dicts["en"]
        for k in EXPECTED_PHASE_KEYS:
            self.assertIn(k, zh)
            self.assertIn(k, en)

    def test_zh_values_have_emoji(self):
        """zh phase 角色卡片标签应保留 emoji"""
        zh = self.phase_dicts["zh-Hans"]
        for k in ("global_narrative", "review", "period_insights",
                  "trade_daily", "trade_reflector", "alert"):
            val = zh[k]
            # emoji 范围覆盖到 BMP 杂项符号（U+2600+）和 SMP 表情（U+1F000+）
            has_emoji = any(ord(ch) > 0x2600 for ch in val)
            self.assertTrue(has_emoji,
                            f"zh trade.phase.{k} 应含 emoji，实际: {val!r}")

    def test_zh_status_values_nonempty(self):
        """zh 状态值非空且可读"""
        zh = self.phase_dicts["zh-Hans"]
        for k in ("status_ok", "status_fail", "status_never",
                  "alert_active", "alert_inactive"):
            self.assertTrue(zh[k].strip(), f"zh {k} 为空")
        # sanity
        self.assertIn("从未", zh["status_never"])
        self.assertIn("正常", zh["status_ok"])

    def test_en_status_values_nonempty(self):
        """en 状态值非空且语义正确"""
        en = self.phase_dicts["en"]
        for k in ("status_ok", "status_fail", "status_never",
                  "alert_active", "alert_inactive"):
            self.assertTrue(en[k].strip(), f"en {k} 为空")
        self.assertEqual(en["status_never"], "Never run")
        self.assertEqual(en["status_ok"], "✓ OK")

    def test_zh_en_values_differ(self):
        """中英文值不应完全相同（说明翻译过了）"""
        zh = self.phase_dicts["zh-Hans"]
        en = self.phase_dicts["en"]
        # 至少 14 个键的 zh/en 值不同（schedule_* 可能巧合相同 — 实际不会）
        same_count = sum(1 for k in EXPECTED_PHASE_KEYS if zh[k] == en[k])
        self.assertLess(same_count, 3,
                        f"zh/en 太多键完全相同 ({same_count}/{len(EXPECTED_PHASE_KEYS)})")


class I18nFallbackTest(unittest.TestCase):
    """t() 函数在缺失键时返回 key 本身（I18N 标准行为）"""

    def test_real_t_function_signature_in_i18n_js(self):
        """检查 i18n.js 里 t() 函数源码里有 fallback 逻辑"""
        with open(I18N_JS_PATH, "r", encoding="utf-8") as f:
            src = f.read()
        # 找 function t(path) {...} 的定义
        m = re.search(r"function\s+t\s*\(\s*path\s*\)\s*\{(.*?)\n\s*\}",
                      src, re.DOTALL)
        self.assertIsNotNone(m, "找不到 t() 函数定义")
        body = m.group(1)
        # 应有 "return v != null ? v : path" 或类似 fallback
        self.assertRegex(body, r"return\s+.*\s*:\s*path",
                         "t() 缺 fallback，应在缺失键时返回 path")

    def test_fake_t_behavior(self):
        """模拟 I18N.t() 行为：缺失键时返回 path 本身"""
        lang_blocks = _parse_i18n_phase_dicts()
        phase_dicts = {}
        for lang, lang_block in lang_blocks.items():
            trade_block = _find_key_block(lang_block, "trade")
            if trade_block is None:
                phase_dicts[lang] = {}
                continue
            phase_block = _find_key_block(trade_block, "phase")
            if phase_block is None:
                phase_dicts[lang] = {}
                continue
            phase_dicts[lang] = _parse_dict_strings(phase_block)

        zh_dict = {"trade": {"phase": phase_dicts["zh-Hans"]}}
        en_dict = {"trade": {"phase": phase_dicts["en"]}}

        def fake_t(lang_dict, path):
            parts = path.split(".")
            v = lang_dict
            for p in parts:
                v = (v or {}).get(p) if isinstance(v, dict) else None
            return v if v is not None else path

        # 存在的键
        self.assertEqual(fake_t(zh_dict, "trade.phase.global_narrative"),
                         "🌍 全局叙事")
        self.assertEqual(fake_t(en_dict, "trade.phase.global_narrative"),
                         "🌍 Global Narrative")

        # 不存在的键 — 返回 key 本身
        self.assertEqual(fake_t(zh_dict, "trade.phase.totally_made_up"),
                         "trade.phase.totally_made_up")
        self.assertEqual(fake_t(en_dict, "trade.field.nonexistent"),
                         "trade.field.nonexistent")


if __name__ == "__main__":
    unittest.main()
