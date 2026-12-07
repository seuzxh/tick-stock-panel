"""AKShare 龙虎榜专题：完整日榜、来源隔离缓存和有日期的回退。"""
from __future__ import annotations

import json
import math
import os
import re
from contextlib import suppress
from datetime import date, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

from app.data_providers import custom

if TYPE_CHECKING:
    from app.market_repository import MarketRepository

_MAX_FETCH_DAYS = 3
_UNAVAILABLE_MESSAGE = "AKShare 龙虎榜未取得完整榜单（可能尚未发布或请求失败），当前不可用。"


# 扩展数据历史回填仍复用本地日期扫描，保留其契约。
_DATE_DIR_RE = re.compile(r"^date=(\d{4}-\d{2}-\d{2})$")


def _local_trading_days(data_dir: Path) -> list[date]:
    """本地日K分区日期 = 已知交易日集合 (升序)。扫描失败返回空。"""
    root = data_dir / "kline_daily"
    out: list[date] = []
    try:
        for d in root.iterdir():
            m = _DATE_DIR_RE.match(d.name)
            if d.is_dir() and m:
                try:
                    out.append(date.fromisoformat(m.group(1)))
                except ValueError:
                    continue
    except OSError:
        return []
    return sorted(out)



def _number(value, *, optional=False, count=False):
    if optional and (value is None or (isinstance(value, float) and math.isnan(value))):
        return None
    if isinstance(value, bool):
        raise ValueError("invalid number")
    number = float(value)
    if not math.isfinite(number) or (count and (number < 0 or not number.is_integer())):
        raise ValueError("invalid number")
    return int(number) if count else number


def _range_days(reason: str) -> int | None:
    if re.search(r"连续(?:三个|三|3个|3)交易日", reason):
        return 3
    if reason.startswith(("日涨", "日跌", "日换手率", "日振幅", "当日")):
        return 1
    return None


def _normalize_day(data: dict, day: date, *, percent: bool) -> dict:
    """Validate the complete snapshot before any write, including unmappable rows."""
    result = {}
    for key in ('all', 'org', 'brokerages'):
        rows = data[key]
        if not isinstance(rows, list) or (key == 'all' and not rows):
            raise ValueError("incomplete day")
        cleaned = []
        for row in rows:
            if row['trade_date'] != day.isoformat():
                raise ValueError("inconsistent date")
            name = row['name']
            if not isinstance(name, str) or not name.strip():
                raise ValueError("missing name")
            item = {'name': name, 'trade_date': day.isoformat()}
            for field in ('buy_value', 'sell_value', 'net_value'):
                # AKShare emits NaN for a brokerage side with no listed stocks.
                missing_side = (key == 'brokerages' and field != 'net_value'
                                and row.get(field.replace('_value', '_stock_count')) == 0)
                item[field] = _number(row[field], optional=missing_side)
            if any(item[f] is not None and item[f] < 0 for f in ('buy_value', 'sell_value')):
                raise ValueError("negative gross amount")
            # Missing zero-stock sides stay null; use zero only for reconciliation.
            if abs((item['buy_value'] or 0) - (item['sell_value'] or 0) - item['net_value']) > 1:
                raise ValueError("inconsistent net amount")
            if key == 'brokerages':
                code = row['code']
                if not isinstance(code, str) or not code.strip():
                    raise ValueError("missing brokerage code")
                item['code'] = code
                for field in ('buy_stock_count', 'sell_stock_count'):
                    item[field] = _number(row[field], count=True)
            else:
                ticker = row['ticker']
                if not isinstance(ticker, str) or not re.fullmatch(r"[0-9]{6}", ticker):
                    raise ValueError("invalid ticker")
                reason = row['listing_reason']
                if not isinstance(reason, str):
                    raise ValueError("missing listing reason")
                item.update(ticker=ticker, listing_reason=reason, range_days=_range_days(reason))
                for field in ('change', 'net_rate'):
                    value = _number(row[field], optional=True)
                    item[field] = value / 100 if percent and value is not None else value
                if key == 'org':
                    for field in ('org_buy_num', 'org_sell_num'):
                        item[field] = _number(row[field], count=True)
                    item.update(org_net_value=item['net_value'], org_net_rate=item['net_rate'])
            cleaned.append(item)
        result[key] = cleaned
    return result


def _read_cache(path: Path, day: date) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        if (data['source'] != 'akshare' or data['schema_version'] != 1
                or data['trade_date'] != day.isoformat() or data['rate_unit'] != 'ratio'):
            return None
        datetime.fromisoformat(data['fetched_at'])
        return {**data, **_normalize_day(data, day, percent=False)}
    except (OSError, ValueError, KeyError, TypeError, OverflowError):
        return None


def _write_cache(path: Path, snapshot: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent,
                                prefix='.pending-', suffix='.tmp', delete=False) as handle:
            temp = Path(handle.name)
            json.dump(snapshot, handle, ensure_ascii=False, allow_nan=False)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def _response(repo: MarketRepository, snapshot: dict, target: date) -> dict:
    # Resolve again on cache hits: a refreshed directory may fix missing mappings.
    mapping: dict[str, set[str]] = {}
    instruments = repo.get_instruments()
    if 'symbol' in instruments.columns:
        for symbol in instruments['symbol'].to_list():
            if isinstance(symbol, str) and re.fullmatch(r"[0-9]{6}\.(SH|SZ|BJ)", symbol):
                mapping.setdefault(symbol[:6], set()).add(symbol)
    day = snapshot['trade_date']
    fallback = day != target.isoformat()
    result = dict(source='akshare', state='fallback_prev' if fallback else 'ok',
                  trade_date=day, requested_date=target.isoformat(), fetched_at=snapshot['fetched_at'])
    messages = [f"目标日未取得完整榜单，显示上一期 {day}。"] if fallback else []
    for key in ('all', 'org'):
        rows = snapshot[key]
        items = [{**r, 'thscode': next(iter(mapping[r['ticker']]))} for r in rows
                 if len(mapping.get(r['ticker'], ())) == 1]
        skipped = len(rows) - len(items)
        result[key] = dict(trade_date=day, count=len(rows),
                           stock_count=len({r['ticker'] for r in rows}),
                           stock_items=items, skipped_count=skipped)
        if skipped:
            messages.append(f"{'总榜' if key == 'all' else '机构榜'}跳过 {skipped} 行：本地证券目录无法唯一匹配市场。")
    result['brokerages'] = dict(trade_date=day, count=len(snapshot['brokerages']),
                               brokerage_items=sorted(snapshot['brokerages'],
                                                      key=lambda r: (-r['net_value'], r['code'])))
    result['message'] = ' '.join(messages)
    return result


def get_dragon_tiger(repo: MarketRepository, target: date | None = None) -> dict:
    target = target or datetime.now(ZoneInfo('Asia/Shanghai')).date()
    data_dir = repo.store.data_dir
    cache_dir = data_dir / 'dragon_tiger_akshare'
    local_days = {d for d in _local_trading_days(data_dir) if d <= target}
    cache_days = set()
    for path in cache_dir.glob('date=*.json'):
        try:
            day = date.fromisoformat(path.stem.removeprefix('date='))
            if day <= target:
                cache_days.add(day)
        except ValueError:
            continue
    candidates = sorted(local_days | cache_days, reverse=True)
    if not candidates:
        return dict(state='no_data', source='akshare', requested_date=target.isoformat(),
                    message='缺少目标日及之前的本地交易日或已发布榜单，不能判断是否有股票上榜。')
    attempts = 0
    provider = None
    for day in candidates:
        path = cache_dir / f'date={day.isoformat()}.json'
        snapshot = _read_cache(path, day)
        if snapshot is None and day in local_days and attempts < _MAX_FETCH_DAYS:
            attempts += 1
            try:
                if provider is None:
                    provider = custom.get_provider('akshare')
                raw = provider.get_dragon_tiger_day(day)
                snapshot = dict(source='akshare', schema_version=1, rate_unit='ratio',
                                trade_date=day.isoformat(),
                                fetched_at=datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(),
                                **_normalize_day(raw, day, percent=True))
            except Exception:  # noqa: BLE001 — optional plugin diagnostics must not reach REST/AI
                continue
            # A complete result remains usable on read-only installations.
            with suppress(OSError):
                _write_cache(path, snapshot)
        if snapshot is not None:
            return _response(repo, snapshot, target)
    return dict(state='source_unavailable', source='akshare', requested_date=target.isoformat(),
                message=_UNAVAILABLE_MESSAGE)


def build_recap_context(repo: MarketRepository, target: date | None = None) -> str:
    result = get_dragon_tiger(repo, target)
    if result['state'] not in ('ok', 'fallback_prev'):
        return result['message']
    lines = [f"龙虎榜来源：AKShare / 东方财富；真实榜单日期：{result['trade_date']}。",
             result['message'], '金额单位：元。不同上榜原因可能重叠，不能将各行金额相加作为全市场资金流。']
    for key, label in (('all', '总榜'), ('org', '机构榜')):
        board = result[key]
        lines.append(f"{label}：{board['count']} 行 / {board['stock_count']} 只证券。")
        for row in sorted(board['stock_items'], key=lambda r: -r['net_value'])[:10]:
            lines.append(f"{row['name']} {row['thscode']}，净买额 {row['net_value']:.2f}，"
                         f"上榜原因：{row['listing_reason'] or '未知'}")
    lines.append('营业部（日汇总，不代表逐股席位净额）：')
    for row in result['brokerages']['brokerage_items'][:5]:
        buy = '—' if row['buy_value'] is None else f"{row['buy_value']:.2f}"
        sell = '—' if row['sell_value'] is None else f"{row['sell_value']:.2f}"
        lines.append(f"{row['name']}，买入 {buy}，卖出 {sell}，净额 {row['net_value']:.2f}")
    return '\n'.join(lines)
