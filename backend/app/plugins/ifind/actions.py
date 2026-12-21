"""Implemented A-share distributions by report period and allotments by issue year."""

from datetime import date, timedelta
from decimal import Decimal
from math import isfinite

from app.data_providers.base import ProviderRequestError
from app.data_providers.rate_limits import sleep_between_batches

from .client import IFindError
from .factors import _RPM, _groups, _parse_day, _values, supports_adj_factor
from .financials import _amount, _single_value

_DIVIDEND = {
    'status': 'ths_dividend_progress_stock',
    'announcement_date': 'ths_dividend_implement_ad_stock',
    'record_date': 'ths_dividend_equity_rd_stock',
    'trade_date': 'ths_ex_dividend_date_stock',
    'pay_date': 'ths_interest_paid_date_stock',
    'listing_date': 'ths_listed_td_of_bonus_shares_stock',
    'dividend': 'ths_dividend_ps_before_tax_stock',
    'including_special': 'ths_dividend_ps_before_tax_inspe_stock',
    'shares': 'ths_bonus_shares_ps_stock',
    'conversion': 'ths_conversion_increase_shareps_stock',
}
_RIGHTS = {
    'status': 'ths_allot_progess_stock',
    'announcement_date': 'ths_allot_ad_stock',
    'payment_start': 'ths_payment_sd_stock',
    'payment_end': 'ths_payment_ed_stock',
    'trade_date': 'ths_allot_exright_date_stock',
    'listing_date': 'ths_allot_listing_date_stock',
    'allot': 'ths_allot_num_ps_stock',
    'allot_price': 'ths_allot_price_stock',
}


def _nonnegative(value):
    amount = _amount(value)
    if amount is not None and amount < 0:
        raise IFindError('response')
    return amount


def _event(client, symbol, period, as_of):
    rights = len(period) == 4
    fields = _RIGHTS if rights else _DIVIDEND
    sleep_between_batches(1, _RPM)
    data = client.request('basic_data_service', {
        'codes': symbol,
        'indipara': [{'indicator': code, 'indiparams': [period]} for code in fields.values()],
    })
    table = _groups(data, [symbol])[symbol].get('table')
    if not isinstance(table, dict):
        raise IFindError('response')
    row = {name: _single_value(table, code) for name, code in fields.items()}
    status = row.pop('status')
    if status != ('已实施' if rights else '实施方案'):
        if not isinstance(status, str) or row['trade_date'] is not None:
            raise IFindError('response')
        return None
    day = _parse_day(row['trade_date'], compact=True)
    announcement = _parse_day(row['announcement_date'], compact=True)
    if announcement > day:
        raise IFindError('response')
    if day > as_of:
        return None
    event = dict(symbol=symbol, kind='rights' if rights else 'dividend', trade_date=day,
                 announcement_date=announcement, period=period, dividend=None, bonus=None,
                 allot=None, allot_price=None, record_date=None, pay_date=None,
                 payment_start=None, payment_end=None, listing_date=None)
    if rights:
        start = _parse_day(row['payment_start'], compact=True)
        end = _parse_day(row['payment_end'], compact=True)
        listing = _parse_day(row['listing_date'], compact=True)
        amount, price = _nonnegative(row['allot']), _nonnegative(row['allot_price'])
        if not (announcement <= start <= end <= day <= listing and amount and price):
            raise IFindError('response')
        event.update(payment_start=start, payment_end=end, listing_date=listing, allot=amount, allot_price=price)
    else:
        report = _parse_day(period, compact=True)
        record = _parse_day(row['record_date'], compact=True)
        cash = _nonnegative(row['dividend'])
        shares = [_nonnegative(row[k]) for k in ('shares', 'conversion') if row[k] is not None]
        bonus = float(sum(Decimal(str(v)) for v in shares)) if shares else None
        if not report <= announcement <= record < day or not (cash or bonus):
            raise IFindError('response')
        if cash != _nonnegative(row['including_special']) or (bonus and not isfinite(bonus)):
            raise IFindError('response')
        if bool(cash) != (row['pay_date'] is not None) or bool(bonus) != (row['listing_date'] is not None):
            raise IFindError('response')
        if cash:
            event['pay_date'] = _parse_day(row['pay_date'], compact=True)
            if event['pay_date'] < day:
                raise IFindError('response')
        if bonus:
            event['listing_date'] = _parse_day(row['listing_date'], compact=True)
            if event['listing_date'] < day:
                raise IFindError('response')
        event.update(period=report.isoformat(), dividend=cash, bonus=bonus, record_date=record)
    return event


def _prices(client, trading_days, symbol, day):
    # Suspended sessions may have a repeated close even with Fill=Omit.
    start = day - timedelta(days=30)
    sleep_between_batches(1, _RPM)
    data = client.request('history_data', {'reqBody': {
        'codes': symbol, 'indicators': 'close,volume,pre_close',
        'startdate': start.isoformat(), 'enddate': day.isoformat(), 'functionpara': {'Fill': 'Omit'},
    }})
    group = _groups(data, [symbol])[symbol]
    times = group.get('time')
    columns = [_values(group, field) for field in ('close', 'volume', 'pre_close')]
    if not isinstance(times, list) or any(len(col) != len(times) for col in columns):
        raise IFindError('response')
    quotes = {}
    for stamp, close, volume, previous in zip(times, *columns, strict=True):
        session = _parse_day(stamp)
        if not start <= session <= day or session in quotes:
            raise IFindError('response')
        quotes[session] = (_nonnegative(close), _nonnegative(volume), _nonnegative(previous))
    traded = [d for d, (_, volume, _) in quotes.items() if d < day and volume]
    if not traded or day not in quotes:
        return None, None
    last = max(traded)
    sleep_between_batches(1, _RPM)
    sessions = trading_days(last, day)
    if {d for d in quotes if d >= last} != sessions:
        return None, None
    close = quotes[last][0]
    reference = quotes[day][2]
    if not close or not reference:
        raise IFindError('response')
    return close, reference


def fetch_factor_details(client, trading_days, symbol: str, year: int, *, as_of: date) -> list[dict]:
    if not supports_adj_factor(symbol, 'stock') or type(year) is not int or not 2000 <= year <= as_of.year:
        raise ProviderRequestError('仅支持沪深 A 股和有效的历史报告年度')
    periods = [d.strftime('%Y%m%d') for month, end in ((3, 31), (6, 30), (9, 30), (12, 31))
               if (d := date(year, month, end)) <= as_of]
    events = {}
    try:
        for period in [*periods, str(year)]:
            event = _event(client, symbol, period, as_of)
            if event is None:
                continue
            day = event['trade_date']
            if day in events:
                raise IFindError('response')
            events[day] = event
        for day, event in events.items():
            close, reference = _prices(client, trading_days, symbol, day)
            event.update(prev_close=close, reference_price=reference)
    except IFindError as exc:
        raise ProviderRequestError(f'iFinD 分红送配查询未完成：{exc}') from None
    return [events[d] for d in sorted(events)]
