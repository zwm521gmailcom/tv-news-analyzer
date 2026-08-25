"""
Backup Trade - dump 4 张 AI 交易表到 SQL 文件。

跟项目"永不删数据"红线对齐：脚本只生成 INSERT + CREATE TABLE，
不做 DELETE / DROP / UPDATE。

用法:
    python -m scripts.backup_trade                          # 默认 backups/trade_YYYYMMDD_HHMMSS.sql
    python -m scripts.backup_trade --out my.sql             # 指定输出
    python -m scripts.backup_trade --tables trade_decisions,trade_positions
    python -m scripts.backup_trade --force                  # 覆盖已存在文件
"""
from __future__ import annotations

import argparse
import os
import sqlite3
import sys
import time
from typing import Iterable


# 4 张表 — 顺序固定
TRADE_TABLES: tuple[str, ...] = (
    "trade_decisions",
    "trade_positions",
    "trade_history",
    "strategy_adjustments",
)


def _project_root() -> str:
    """项目根目录 (scripts/ 上一级)"""
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _default_out_path() -> str:
    """backups/trade_YYYYMMDD_HHMMSS.sql"""
    stamp = time.strftime("%Y%m%d_%H%M%S", time.localtime())
    backups_dir = os.path.join(_project_root(), "backups")
    os.makedirs(backups_dir, exist_ok=True)
    return os.path.join(backups_dir, f"trade_{stamp}.sql")


def _get_db_path() -> str:
    """从 config.settings 读 DB_PATH"""
    sys.path.insert(0, _project_root())
    from config import settings

    return getattr(settings, "DB_PATH", os.path.join(_project_root(), "data", "tv_news.db"))


def _read_schema(conn: sqlite3.Connection, table: str) -> str | None:
    """从 sqlite_master 读 CREATE TABLE 语句。
    返回原始 SQL (含 CREATE TABLE IF NOT EXISTS <name> (...))
    如果表不存在则返回 None。
    """
    cur = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
        (table,),
    )
    row = cur.fetchone()
    if not row or not row[0]:
        return None
    # row[0] 是 "CREATE TABLE <name> (...)" — 重写成 IF NOT EXISTS 以确保幂等
    sql = row[0]
    # 保险起见：手工重写前缀
    sql = sql.replace("CREATE TABLE ", "CREATE TABLE IF NOT EXISTS ", 1)
    return sql + ";"


def _escape_sql_string(value) -> str:
    """转义 SQL 字符串字面量 (单引号加倍)。None → NULL。"""
    if value is None:
        return "NULL"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, bytes):
        # SQLite BLOB — 用 X'hex'
        return "X'" + value.hex() + "'"
    # 其余当字符串处理
    s = str(value).replace("'", "''")
    return f"'{s}'"


def _format_value(v) -> str:
    """单值 → SQL 字面量。None → NULL。bytes → X'...'。"""
    return _escape_sql_string(v)


def _dump_table(conn: sqlite3.Connection, table: str, fh) -> int:
    """dump 单张表到文件句柄 fh。返回行数。"""
    schema_sql = _read_schema(conn, table)
    if schema_sql is None:
        fh.write(f"-- (skip) table {table} not found in sqlite_master\n\n")
        return 0

    fh.write(f"-- ── {table} ──\n")
    fh.write(schema_sql + "\n\n")

    cur = conn.execute(f'SELECT * FROM "{table}"')
    cols = [d[0] for d in cur.description]
    rows = cur.fetchall()
    if not rows:
        fh.write(f"-- (empty: 0 rows)\n\n")
        return 0

    col_list = ", ".join(f'"{c}"' for c in cols)
    fh.write(f"INSERT INTO {table} ({col_list}) VALUES\n")
    lines = []
    for r in rows:
        values_sql = ", ".join(_format_value(v) for v in r)
        lines.append(f"  ({values_sql})")
    fh.write(",\n".join(lines))
    fh.write(";\n\n")
    return len(rows)


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    cur = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (table,),
    )
    return cur.fetchone() is not None


def _count_rows(conn: sqlite3.Connection, tables: Iterable[str]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for t in tables:
        if not _table_exists(conn, t):
            counts[t] = -1  # sentinel: 不存在
            continue
        row = conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()
        counts[t] = int(row[0]) if row else 0
    return counts


def backup(
    out_path: str,
    tables: tuple[str, ...] = TRADE_TABLES,
    db_path: str | None = None,
    force: bool = False,
) -> dict:
    """主入口：dump tables → out_path。

    Returns: {"ok", "out_path", "tables", "row_counts", "total_rows", "bytes"}
    """
    db_path = db_path or _get_db_path()
    if not os.path.exists(db_path):
        return {"ok": False, "error": f"db_not_found:{db_path}"}

    if os.path.exists(out_path) and not force:
        return {
            "ok": False,
            "error": f"output_exists:{out_path} (use --force to overwrite)",
        }

    conn = sqlite3.connect(db_path)
    try:
        # 先统计行数（dump 前）
        row_counts_before = _count_rows(conn, tables)

        total_rows = sum(max(0, n) for n in row_counts_before.values())

        # 写文件头注释
        timestamp = time.strftime("%Y-%m-%d %H:%M:%S %Z", time.localtime())
        with open(out_path, "w", encoding="utf-8") as fh:
            fh.write(f"-- Trade backup\n")
            fh.write(f"-- generated_at: {timestamp}\n")
            fh.write(f"-- source_db: {db_path}\n")
            fh.write(f"-- total_rows: {total_rows}\n")
            for t in tables:
                fh.write(f"--   {t}: {row_counts_before.get(t, -1)} rows\n")
            fh.write(f"-- generated_by: scripts/backup_trade.py\n")
            fh.write(f"-- note: append-only dump (no DELETE / DROP / UPDATE)\n")
            fh.write("\n")
            fh.write("BEGIN TRANSACTION;\n\n")

            dumped_counts: dict[str, int] = {}
            for t in tables:
                if not _table_exists(conn, t):
                    fh.write(f"-- (skip) {t}: not present in db\n\n")
                    dumped_counts[t] = 0
                    continue
                n = _dump_table(conn, t, fh)
                dumped_counts[t] = n

            fh.write("COMMIT;\n")

        size = os.path.getsize(out_path)
        return {
            "ok": True,
            "out_path": out_path,
            "tables": list(tables),
            "row_counts": dumped_counts,
            "total_rows": sum(dumped_counts.values()),
            "bytes": size,
        }
    finally:
        conn.close()


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="backup_trade",
        description="dump 4 张 AI 交易表 → SQL 文件 (INSERT-only)",
    )
    parser.add_argument(
        "--out",
        default=None,
        help="输出路径 (默认 backups/trade_YYYYMMDD_HHMMSS.sql)",
    )
    parser.add_argument(
        "--tables",
        default=",".join(TRADE_TABLES),
        help=f"指定要 dump 的表 (逗号分隔, 默认 {','.join(TRADE_TABLES)})",
    )
    parser.add_argument(
        "--db",
        default=None,
        help="覆盖 DB 路径 (默认从 config.settings.DB_PATH 取)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="覆盖已存在的输出文件",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    tables: tuple[str, ...] = tuple(t.strip() for t in args.tables.split(",") if t.strip())
    out_path = args.out or _default_out_path()

    # 确保 output 目录存在
    out_dir = os.path.dirname(os.path.abspath(out_path))
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)

    result = backup(
        out_path=out_path,
        tables=tables,
        db_path=args.db,
        force=args.force,
    )

    if result.get("ok"):
        print(f"[OK] backup → {result['out_path']}")
        print(f"     tables: {', '.join(result['tables'])}")
        print(f"     total_rows: {result['total_rows']}")
        print(f"     bytes: {result['bytes']}")
        for t, n in result["row_counts"].items():
            print(f"       - {t}: {n}")
        return 0
    else:
        print(f"[FAIL] {result.get('error')}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
