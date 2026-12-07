"""Synthetic SDK frames: dates, completeness and process-boundary safety."""
import sys
from datetime import date
from types import SimpleNamespace

import pandas as pd
import pytest

from app.data_providers.base import ProviderRequestError
from app.plugins.akshare.provider import Provider

DAY = date(2026, 12, 4)


def frames():
    return {
        'all': pd.DataFrame([{'代码': '000001', '名称': '样本股', '上榜日': DAY,
            '涨跌幅': 5.0, '龙虎榜净买额': 120.0, '龙虎榜买入额': 200.0,
            '龙虎榜卖出额': 80.0, '净买额占总成交比': 2.0,
            '上榜原因': '日涨幅偏离值达到7%'}]),
        'org': pd.DataFrame([{'代码': '000001', '名称': '样本股', '上榜日期': DAY,
            '涨跌幅': 5.0, '机构买入净额': 20.0, '机构买入总额': 30.0,
            '机构卖出总额': 10.0, '机构净买额占总成交额比': 0.5,
            '买方机构数': 2, '卖方机构数': 1, '上榜原因': '日涨幅偏离值达到7%'}]),
        'brokerages': pd.DataFrame([{'营业部名称': '样本证券营业部', '营业部代码': '001',
            '上榜日': DAY, '买入总金额': 90.0, '卖出总金额': 30.0,
            '总买卖净额': 60.0, '买入个股数': 2, '卖出个股数': 1}]),
    }


def install_sdk(monkeypatch, data):
    def fetch(key):
        def run(*, start_date, end_date):
            assert start_date == end_date == '20261204'
            value = data[key]
            if isinstance(value, Exception):
                raise value
            return value
        return run
    monkeypatch.setitem(sys.modules, 'akshare', SimpleNamespace(
        stock_lhb_detail_em=fetch('all'), stock_lhb_jgmmtj_em=fetch('org'),
        stock_lhb_hyyyb_em=fetch('brokerages'),
    ))


def fetch_day():
    from app.plugins.akshare import dragon_tiger
    return dragon_tiger.fetch_dragon_tiger_day('20261204')


def test_fetch_complete_day_preserves_reason_and_brokerage_id(monkeypatch):
    install_sdk(monkeypatch, frames())
    result = fetch_day()
    assert set(result) == {'all', 'org', 'brokerages'}
    assert result['all'][0]['listing_reason'] == '日涨幅偏离值达到7%'
    assert result['all'][0]['trade_date'] == '2026-12-04'
    assert result['all'][0]['net_value'] == 120.0
    assert result['brokerages'][0]['code'] == '001'
    assert 'rows' not in result['brokerages'][0]


@pytest.mark.parametrize('key', ['all', 'org', 'brokerages'])
@pytest.mark.parametrize('bad', [TypeError('private upstream diagnostic'), TimeoutError('private upstream diagnostic'), pd.DataFrame()])
def test_partial_or_unpublished_day_is_never_returned(monkeypatch, key, bad):
    data = frames()
    data[key] = bad
    install_sdk(monkeypatch, data)
    with pytest.raises(ProviderRequestError, match='龙虎榜') as caught:
        fetch_day()
    assert 'private' not in str(caught.value)


def test_empty_subsidiary_lists_require_schema_and_published_total(monkeypatch):
    data = frames()
    data['org'] = data['org'].iloc[:0]
    data['brokerages'] = data['brokerages'].iloc[:0]
    install_sdk(monkeypatch, data)
    assert fetch_day()['org'] == []
    data['all'] = data['all'].iloc[:0]
    with pytest.raises(ProviderRequestError):
        fetch_day()


def test_mismatched_dates_rejected(monkeypatch):
    data = frames()
    data['brokerages']['上榜日'] = date(2026, 12, 3)
    install_sdk(monkeypatch, data)
    with pytest.raises(ProviderRequestError):
        fetch_day()


def test_provider_uses_cancellable_isolated_worker(monkeypatch):
    from app.plugins.akshare import provider
    def isolated(func, trade_date, *, cancel):
        assert func.__name__ == 'fetch_dragon_tiger_day'
        assert trade_date == '20261204'
        assert not cancel.is_set()
        return {'all': [], 'org': [], 'brokerages': []}
    monkeypatch.setattr(provider, 'run_isolated', isolated)
    instance = Provider()
    assert instance.get_dragon_tiger_day(DAY) == {'all': [], 'org': [], 'brokerages': []}


def test_closed_provider_does_not_start_sdk():
    instance = Provider()
    instance.close()
    with pytest.raises(ProviderRequestError, match='取消'):
        instance.get_dragon_tiger_day(DAY)
