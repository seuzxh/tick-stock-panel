"""未核验能力必须关闭；旧源可用、空响应、异常均不得重新启用。"""
from datetime import date
from unittest.mock import Mock

import pytest

from app.services import auction_benchmark, dragon_tiger


@pytest.mark.parametrize('module, getter, cache_name, label', [
    (auction_benchmark, auction_benchmark.get_auction_benchmark, 'auction_benchmark', '竞价基准'),
])
@pytest.mark.parametrize('target', [None, date(2026, 8, 27), date(2026, 8, 30)])
@pytest.mark.parametrize('legacy_result', [{'state': 'ok'}, {}, RuntimeError('旧源异常')])
def test_unverified_capability_never_reads_legacy_source(
    tmp_path, monkeypatch, module, getter, cache_name, label, target, legacy_result,
):
    from app.data_providers import custom

    provider = Mock()
    if isinstance(legacy_result, Exception):
        provider.side_effect = legacy_result
    else:
        provider.return_value = legacy_result
    monkeypatch.setattr(custom, 'get_provider', provider)
    monkeypatch.setattr(custom, 'is_custom_provider', lambda name: True)
    # 即使有历史成功缓存，也不能把旧源的数据冒充新源数据。
    cache = tmp_path / cache_name / 'date=2026-08-27.json'
    cache.parent.mkdir()
    cached = '{"state":"ok","trade_date":"2026-08-27","items":[{"name":"旧数据"}]}'
    cache.write_text(cached, encoding='utf-8')
    (tmp_path / 'kline_daily' / 'date=2026-08-27').mkdir(parents=True)

    result = getter(tmp_path, target)
    assert result['state'] == 'source_unavailable'
    assert 'GXQuotes' in result['message']
    assert label in result['message']
    assert '未核验' in result['message']
    assert not any(key in result for key in ('items', 'all', 'trade_date'))
    assert '不可用' in module.build_recap_context(tmp_path)
    provider.assert_not_called()
    assert cache.read_text(encoding='utf-8') == cached


@pytest.mark.parametrize('module, getter', [
    (auction_benchmark, auction_benchmark.get_auction_benchmark),
])
def test_missing_or_broken_data_directory_does_not_activate_fallback(tmp_path, module, getter):
    data_dir = tmp_path / 'not-a-directory'
    data_dir.write_text('unreadable as directory', encoding='utf-8')
    assert getter(data_dir)['state'] == 'source_unavailable'
    assert '不可用' in module.build_recap_context(data_dir)


def test_local_trading_days_remains_available_to_extension_backfill(tmp_path):
    for day in ('2026-08-28', 'invalid', '2026-02-30', '2026-08-27'):
        (tmp_path / 'kline_daily' / f'date={day}').mkdir(parents=True)
    assert dragon_tiger._local_trading_days(tmp_path) == [date(2026, 8, 27), date(2026, 8, 28)]
    assert dragon_tiger._local_trading_days(tmp_path / 'missing') == []


# Synthetic canonical adapter rows; all figures are deliberately hand-checkable.
def day_rows(day='2026-12-04'):
    row = dict(ticker='000001', name='样本股', trade_date=day,
               listing_reason='日涨幅偏离值达到7%', change=5.0,
               net_value=120.0, buy_value=200.0, sell_value=80.0, net_rate=2.0)
    return {'all': [row, {**row, 'listing_reason': '连续三个交易日涨幅偏离值累计达到20%'}],
            'org': [{**row, 'net_value': 20.0, 'buy_value': 30.0, 'sell_value': 10.0,
                     'org_buy_num': 2, 'org_sell_num': 1}],
            'brokerages': [dict(code='001', name='样本证券营业部', trade_date=day,
                               buy_value=90.0, sell_value=30.0, net_value=60.0,
                               buy_stock_count=2, sell_stock_count=1)]}


@pytest.fixture()
def daily_repo(tmp_path, monkeypatch):
    from types import SimpleNamespace

    import polars as pl

    from app.data_providers import custom

    for day in ('2026-12-03', '2026-12-04', '2026-12-07'):
        (tmp_path / 'kline_daily' / f'date={day}').mkdir(parents=True)
    repo = SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path),
                           get_instruments=lambda: pl.DataFrame({'symbol': ['000001.SZ']}))
    def load(name):
        assert name == 'akshare'
        return SimpleNamespace(get_dragon_tiger_day=lambda day: day_rows(day.isoformat()))
    monkeypatch.setattr(custom, 'get_provider', load)
    return repo


def test_complete_snapshot_units_counts_reasons_and_cache(daily_repo):
    result = dragon_tiger.get_dragon_tiger(daily_repo, date(2026, 12, 4))
    assert result['state'] == 'ok'
    assert result['source'] == 'akshare'
    assert result['all']['count'] == 2
    assert result['all']['stock_count'] == 1
    first, second = result['all']['stock_items']
    assert first['thscode'] == '000001.SZ'
    assert first['net_value'] == 120.0
    assert first['change'] == 0.05
    assert first['net_rate'] == 0.02
    assert first['range_days'] == 1
    assert second['range_days'] == 3
    assert first['listing_reason'] != second['listing_reason']
    assert result['org']['stock_items'][0]['org_net_value'] == 20.0
    assert result['brokerages']['brokerage_items'][0]['net_value'] == 60.0
    assert 'hot_money' not in result
    assert (daily_repo.store.data_dir / 'dragon_tiger_akshare/date=2026-12-04.json').is_file()


@pytest.mark.parametrize('reason', ['异常波动', '连续十个交易日异常波动', ''])
def test_unknown_range_is_not_daily(daily_repo, monkeypatch, reason):
    from app.data_providers import custom
    data = day_rows()
    data['all'][0]['listing_reason'] = reason
    monkeypatch.setattr(custom, 'get_provider', lambda _: Mock(get_dragon_tiger_day=lambda day: data))
    result = dragon_tiger.get_dragon_tiger(daily_repo, date(2026, 12, 4))
    assert result['all']['stock_items'][0]['range_days'] is None


@pytest.mark.parametrize('problem', ['typeerror', 'timeout', 'missing_list', 'wrong_date', 'nan', 'empty_total'])
def test_failure_never_overwrites_success_and_falls_back(daily_repo, monkeypatch, problem):
    from app.data_providers import custom
    dragon_tiger.get_dragon_tiger(daily_repo, date(2026, 12, 4))
    cache = daily_repo.store.data_dir / 'dragon_tiger_akshare/date=2026-12-04.json'
    before = cache.read_bytes()
    def fetch(day):
        if problem == 'typeerror':
            raise TypeError('private diagnostic')
        if problem == 'timeout':
            raise TimeoutError('private diagnostic')
        data = day_rows(day.isoformat())
        if problem == 'missing_list':
            del data['org']
        elif problem == 'wrong_date':
            data['brokerages'][0]['trade_date'] = '2026-12-08'
        elif problem == 'nan':
            data['all'][0]['net_value'] = float('nan')
        else:
            data['all'] = []
        return data
    monkeypatch.setattr(custom, 'get_provider', lambda _: Mock(get_dragon_tiger_day=fetch))
    result = dragon_tiger.get_dragon_tiger(daily_repo, date(2026, 12, 7))
    assert result['state'] == 'fallback_prev'
    assert result['trade_date'] == '2026-12-04'
    assert result['requested_date'] == '2026-12-07'
    assert 'private' not in str(result)
    assert cache.read_bytes() == before
    assert not cache.with_name('date=2026-12-07.json').exists()


def test_weekend_and_future_cache_cannot_leak(daily_repo, monkeypatch):
    from app.data_providers import custom
    dragon_tiger.get_dragon_tiger(daily_repo, date(2026, 12, 7))
    result = dragon_tiger.get_dragon_tiger(daily_repo, date(2026, 12, 6))
    assert result['state'] == 'fallback_prev'
    assert result['trade_date'] == '2026-12-04'
    monkeypatch.setattr(custom, 'get_provider', Mock(side_effect=ValueError('private diagnostic')))
    result = dragon_tiger.get_dragon_tiger(daily_repo, date(2026, 12, 3))
    assert result['state'] == 'source_unavailable'
    assert 'all' not in result
    assert 'private' not in str(result)


def test_no_trading_days_is_no_data_not_no_stocks(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from app.data_providers import custom
    provider = Mock(side_effect=AssertionError('should not fetch without calendar'))
    monkeypatch.setattr(custom, 'get_provider', provider)
    repo = SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path))
    result = dragon_tiger.get_dragon_tiger(repo, date(2026, 12, 4))
    assert result['state'] == 'no_data'
    assert '交易日' in result['message']
    provider.assert_not_called()


def test_unknown_and_ambiguous_market_mapping_is_skipped_even_on_cache_hit(daily_repo):
    import polars as pl
    dragon_tiger.get_dragon_tiger(daily_repo, date(2026, 12, 4))
    for symbols in ([], ['000001.SH', '000001.SZ']):
        daily_repo.get_instruments = lambda symbols=symbols: pl.DataFrame({'symbol': symbols}, schema={'symbol': pl.String})
        result = dragon_tiger.get_dragon_tiger(daily_repo, date(2026, 12, 4))
        assert result['all']['stock_items'] == []
        assert result['all']['count'] == 2
        assert result['all']['skipped_count'] == 2
        assert '2' in result['message']


def test_legacy_and_partial_files_ignored(daily_repo, monkeypatch):
    from app.data_providers import custom
    for directory in ('dragon_tiger', 'dragon_tiger_akshare'):
        folder = daily_repo.store.data_dir / directory
        folder.mkdir()
        (folder / 'date=2026-12-04.json').write_text('{"state":"ok", "all":')
        (folder / 'temporary.json').write_text('{')
    monkeypatch.setattr(custom, 'get_provider', Mock(side_effect=ValueError('missing plugin')))
    assert dragon_tiger.get_dragon_tiger(daily_repo, date(2026, 12, 4))['state'] == 'source_unavailable'


def test_atomic_publication_readers_only_see_complete_file(daily_repo, monkeypatch):
    import json
    import os
    original = os.replace
    def inspect_replace(src, dest):
        assert src.parent == dest.parent
        data = json.loads(src.read_text())
        assert all(k in data for k in ('all', 'org', 'brokerages', 'source', 'fetched_at'))
        assert not dest.exists()
        original(src, dest)
    monkeypatch.setattr(dragon_tiger.os, 'replace', inspect_replace)
    assert dragon_tiger.get_dragon_tiger(daily_repo, date(2026, 12, 4))['state'] == 'ok'


def test_ai_context_names_real_date_and_no_invented_trader(daily_repo):
    context = dragon_tiger.build_recap_context(daily_repo, date(2026, 12, 6))
    assert '2026-12-04' in context
    assert 'AKShare' in context
    assert '营业部' in context
    assert '样本股' in context
    assert '游资' not in context
    assert '上一期' in context


def test_counts_measure_rows_and_distinct_codes_before_mapping(daily_repo, monkeypatch):
    from app.data_providers import custom
    data = day_rows()
    base = data['all'][0]
    data['all'] = [{**base, 'ticker': f'{n + 1:06d}'} for n in range(76)]
    data['all'] += [{**row, 'listing_reason': '连续三个交易日异常波动'} for row in data['all'][:11]]
    monkeypatch.setattr(custom, 'get_provider', lambda _: Mock(get_dragon_tiger_day=lambda day: data))
    result = dragon_tiger.get_dragon_tiger(daily_repo, date(2026, 12, 4))
    assert result['all']['count'] == 87
    assert result['all']['stock_count'] == 76
    assert len(result['all']['stock_items']) == 2
    assert result['all']['skipped_count'] == 85


def test_empty_org_and_brokerages_with_dated_total_are_valid(daily_repo, monkeypatch):
    from app.data_providers import custom
    data = day_rows()
    data.update(org=[], brokerages=[])
    monkeypatch.setattr(custom, 'get_provider', lambda _: Mock(get_dragon_tiger_day=lambda day: data))
    result = dragon_tiger.get_dragon_tiger(daily_repo, date(2026, 12, 4))
    assert result['state'] == 'ok'
    assert result['org']['count'] == result['brokerages']['count'] == 0


def test_cache_hit_does_not_call_provider_and_readonly_disk_still_returns_complete_day(daily_repo, monkeypatch):
    from app.data_providers import custom
    dragon_tiger.get_dragon_tiger(daily_repo, date(2026, 12, 4))
    provider = Mock(side_effect=AssertionError('cache hit must not fetch'))
    monkeypatch.setattr(custom, 'get_provider', provider)
    assert dragon_tiger.get_dragon_tiger(daily_repo, date(2026, 12, 4))['state'] == 'ok'
    provider.assert_not_called()
    monkeypatch.setattr(custom, 'get_provider', lambda _: Mock(get_dragon_tiger_day=lambda day: day_rows(day.isoformat())))
    monkeypatch.setattr(dragon_tiger, '_write_cache', Mock(side_effect=PermissionError('read only')))
    assert dragon_tiger.get_dragon_tiger(daily_repo, date(2026, 12, 7))['state'] == 'ok'


def test_concurrent_publications_remain_readable(daily_repo):
    import json
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: dragon_tiger.get_dragon_tiger(daily_repo, date(2026, 12, 4)), range(12)))
    assert all(r['state'] == 'ok' and r['all']['count'] == 2 for r in results)
    cache_dir = daily_repo.store.data_dir / 'dragon_tiger_akshare'
    assert json.loads((cache_dir / 'date=2026-12-04.json').read_text())['source'] == 'akshare'
    assert not list(cache_dir.glob('*.tmp'))


def test_rest_returns_success_fallback_and_sanitized_failure(daily_repo, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api.market_recap import router
    from app.data_providers import custom
    app = FastAPI()
    app.state.repo = daily_repo
    app.include_router(router)
    with TestClient(app) as client:
        response = client.get('/api/market-recap/dragon-tiger?date=2026-12-04')
        assert response.status_code == 200
        assert response.json()['all']['stock_count'] == 1
        assert response.json()['all']['stock_items'][0]['change'] == 0.05
        assert client.get('/api/market-recap/dragon-tiger?date=2026-12-06').json()['state'] == 'fallback_prev'
        monkeypatch.setattr(custom, 'get_provider', Mock(side_effect=ValueError('private diagnostic')))
        response = client.get('/api/market-recap/dragon-tiger?date=2026-12-03')
        assert response.status_code == 200
        assert response.json()['state'] == 'source_unavailable'
        assert 'private' not in response.text


@pytest.mark.parametrize('side', ['buy', 'sell'])
def test_brokerage_zero_stock_side_can_have_missing_amount_without_inventing_zero(daily_repo, monkeypatch, side):
    from app.data_providers import custom
    data = day_rows()
    data['brokerages'][0][f'{side}_value'] = float('nan')
    data['brokerages'][0][f'{side}_stock_count'] = 0
    data['brokerages'][0]['net_value'] = -30 if side == 'buy' else 90
    monkeypatch.setattr(custom, 'get_provider', lambda _: Mock(get_dragon_tiger_day=lambda day: data))
    result = dragon_tiger.get_dragon_tiger(daily_repo, date(2026, 12, 4))
    assert result['state'] == 'ok'
    assert result['brokerages']['brokerage_items'][0][f'{side}_value'] is None
    assert '—' in dragon_tiger.build_recap_context(daily_repo, date(2026, 12, 4))


@pytest.mark.parametrize('board', ['all', 'org', 'brokerages'])
def test_inconsistent_net_amount_is_never_published(daily_repo, monkeypatch, board):
    from app.data_providers import custom
    data = day_rows()
    data[board][0]['net_value'] += 2
    monkeypatch.setattr(custom, 'get_provider', lambda _: Mock(get_dragon_tiger_day=lambda day: data))
    result = dragon_tiger.get_dragon_tiger(daily_repo, date(2026, 12, 4))
    assert result['state'] == 'source_unavailable'
    assert not (daily_repo.store.data_dir / 'dragon_tiger_akshare/date=2026-12-04.json').exists()


@pytest.mark.parametrize('side', ['buy', 'sell'])
def test_missing_brokerage_side_does_not_license_wrong_net_sign(daily_repo, monkeypatch, side):
    from app.data_providers import custom
    data = day_rows()
    data['brokerages'][0][f'{side}_stock_count'] = 0
    data['brokerages'][0][f'{side}_value'] = None
    data['brokerages'][0]['net_value'] = 60 if side == 'buy' else -60
    monkeypatch.setattr(custom, 'get_provider', lambda _: Mock(get_dragon_tiger_day=lambda day: data))
    assert dragon_tiger.get_dragon_tiger(daily_repo, date(2026, 12, 4))['state'] == 'source_unavailable'


def test_cache_with_inconsistent_amounts_is_ignored_for_previous_day(daily_repo, monkeypatch):
    import json

    from app.data_providers import custom
    dragon_tiger.get_dragon_tiger(daily_repo, date(2026, 12, 3))
    dragon_tiger.get_dragon_tiger(daily_repo, date(2026, 12, 4))
    cache = daily_repo.store.data_dir / 'dragon_tiger_akshare/date=2026-12-04.json'
    corrupted = json.loads(cache.read_text())
    corrupted['brokerages'][0]['net_value'] = -999
    cache.write_text(json.dumps(corrupted))
    monkeypatch.setattr(custom, 'get_provider', Mock(side_effect=TimeoutError('synthetic timeout')))
    result = dragon_tiger.get_dragon_tiger(daily_repo, date(2026, 12, 4))
    assert result['state'] == 'fallback_prev'
    assert result['trade_date'] == '2026-12-03'
    assert result['brokerages']['brokerage_items'][0]['net_value'] == 60
