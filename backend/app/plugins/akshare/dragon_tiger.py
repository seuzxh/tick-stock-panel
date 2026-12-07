"""Read one complete AKShare day. Amounts are yuan; rates remain percent here."""
from datetime import datetime

from app.data_providers.base import ProviderRequestError

# Keep only fields consumed by the recap; never carry forward-looking returns.
_FIELDS = {
    'all': {
        '代码': 'ticker', '名称': 'name', '上榜日': 'trade_date',
        '上榜原因': 'listing_reason', '涨跌幅': 'change',
        '龙虎榜净买额': 'net_value', '龙虎榜买入额': 'buy_value',
        '龙虎榜卖出额': 'sell_value', '净买额占总成交比': 'net_rate',
    },
    'org': {
        '代码': 'ticker', '名称': 'name', '上榜日期': 'trade_date',
        '上榜原因': 'listing_reason', '涨跌幅': 'change',
        '机构买入净额': 'net_value', '机构买入总额': 'buy_value',
        '机构卖出总额': 'sell_value', '机构净买额占总成交额比': 'net_rate',
        '买方机构数': 'org_buy_num', '卖方机构数': 'org_sell_num',
    },
    'brokerages': {
        '营业部代码': 'code', '营业部名称': 'name', '上榜日': 'trade_date',
        '买入总金额': 'buy_value', '卖出总金额': 'sell_value', '总买卖净额': 'net_value',
        '买入个股数': 'buy_stock_count', '卖出个股数': 'sell_stock_count',
    },
}


def fetch_dragon_tiger_day(trade_date: str) -> dict[str, list[dict]]:
    """All three SDK calls must succeed; a bare empty frame proves no publication."""
    try:
        import akshare as ak

        target = datetime.strptime(trade_date, '%Y%m%d').date()
        result = {}
        for key, fetch in (
            ('all', ak.stock_lhb_detail_em),
            ('org', ak.stock_lhb_jgmmtj_em),
            ('brokerages', ak.stock_lhb_hyyyb_em),
        ):
            frame = fetch(start_date=trade_date, end_date=trade_date)
            mapping = _FIELDS[key]
            if not set(mapping).issubset(frame.columns) or (key == 'all' and frame.empty):
                raise ValueError('incomplete publication')
            rows = frame[list(mapping)].rename(columns=mapping).to_dict('records')
            for row in rows:
                if row['trade_date'] != target:
                    raise ValueError('inconsistent date')
                row['trade_date'] = target.isoformat()
            result[key] = rows
        return result
    except Exception:  # noqa: BLE001 — redact third-party diagnostics
        # Also sanitize direct invocations; the worker separately redacts SDK output.
        raise ProviderRequestError('AKShare 龙虎榜未取得完整榜单，请稍后重试') from None
