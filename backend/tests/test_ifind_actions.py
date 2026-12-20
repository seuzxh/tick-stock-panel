import json
from datetime import date
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import polars as pl
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import pipeline, settings
from app.api.auth import require_management
from app.config import settings as config
from app.data_providers import rate_limits
from app.data_providers.base import ProviderRequestError
from app.data_providers.custom import loader
from app.data_providers.custom.managed import ManagedProvider
from app.plugins.ifind import provider
from app.plugins.ifind.client import IFindClient
from app.services import adj_factor_store, kline_sync, preferences

URL = '/api/pipeline/adj-factor/details'
SH = '600519.SH'
DAY = date(2025, 6, 26)
CASH = {
    'ex_dividend_date': '20250626', 'dividend_ps_before_tax': 27.673,
    'dividend_ps_before_tax_inspe': 27.673, 'bonus_shares_ps': None,
    'conversion_increase_shareps': None, 'dividend_implement_ad': '20250620',
    'dividend_equity_rd': '20250625', 'interest_paid_date': '20250626',
    'listed_td_of_bonus_shares': None, 'dividend_progress': '实施方案',
}
RIGHTS = {
    'allot_exright_date': '20220127', 'allot_num_ps': 0.15, 'allot_price': 14.43,
    'allot_listing_date': '20220215', 'payment_sd': '20220119', 'payment_ed': '20220125',
    'allot_progess': '已实施', 'allot_ad': '20220114',
}


@pytest.fixture
def source(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'data_dir', tmp_path)
    monkeypatch.setattr(provider, 'cn_today', lambda: date(2026, 12, 21))
    monkeypatch.setattr(rate_limits, '_next_slot', {})
    monkeypatch.setattr(rate_limits, 'time', SimpleNamespace(monotonic=lambda: 0.0, sleep=lambda _: None))
    preferences._invalidate_cache()
    preferences.save({'adj_factor_provider': 'ifind', 'provider_routes_version': 3})
    state = SimpleNamespace(periods={'20241231': CASH.copy()}, calls=[], error=None,
                            prices={'2025-06-25': (1435.86, 20, 1440), '2025-06-26': (1420, 10, 1408.26)})

    def handle(req):
        endpoint = req.url.path.split('/')[-1]
        if endpoint == 'get_access_token':
            return httpx.Response(200, json={'data': {'access_token': 'private'}})
        body = json.loads(req.content)
        state.calls.append((endpoint, body))
        if state.error:
            return httpx.Response(200, json={'errorcode': -1, 'errmsg': 'sensitive'})
        if endpoint == 'get_trade_dates':
            tables = {'time': [day for day in state.prices if body['startdate'] <= day <= body['enddate']]}
        elif endpoint == 'basic_data_service':
            params = body['indipara']
            period, = {p['indiparams'][0] for p in params}
            fields = RIGHTS if len(period) == 4 else CASH
            assert {p['indicator'] for p in params} == {f'ths_{f}_stock' for f in fields}
            row = state.periods.get(period, {k: '' if k.endswith(('progress', 'progess')) else None for k in fields})
            table = {f'ths_{k}_stock': [v] for k, v in row.items()}
            tables = [{'thscode': body['codes'], 'table': table}]
        else:
            assert endpoint == 'history_data'
            query = body['reqBody']
            assert query['functionpara'] == {'Fill': 'Omit'}
            assert query['indicators'] == 'close,volume,pre_close'
            table = {k: [row[i] for row in state.prices.values()] for i, k in enumerate(('close', 'volume', 'pre_close'))}
            tables = [{'thscode': query['codes'], 'time': list(state.prices), 'table': table}]
        return httpx.Response(200, json={'errorcode': 0, 'tables': tables})

    with IFindClient(refresh_token='fixture', transport=httpx.MockTransport(handle)) as client:
        state.feed = provider.Provider(client=client)
        state.plugin = {'origin': 'builtin', 'name': 'ifind', 'available': True, 'datasets': ['adj_factor']}
        monkeypatch.setattr(loader, '_PLUGIN_STATUS', {'ifind': state.plugin})
        monkeypatch.setattr(loader, '_PROVIDERS', {'ifind': ManagedProvider(state.feed)})
        yield state
    preferences._invalidate_cache()


@pytest.fixture
def web(source, tmp_path):
    app = FastAPI()
    app.include_router(pipeline.router)
    app.state.repo = SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path), refresh_view=Mock(return_value=True))
    app.dependency_overrides[require_management] = lambda: None
    with TestClient(app) as api:
        yield api


def seed(root, provider_id=adj_factor_store.IFIND_PRICE_ID):
    path = root / 'adj_factor/all.parquet'
    factors = pl.DataFrame({'symbol': [SH, '000001.SZ'], 'trade_date': [DAY, DAY],
                            'ex_factor': [1435.86 / 1408.26, 1.1], 'dividend': [None, 0.1]})
    kline_sync._merge_adj_factor_store(path, factors, provider=provider_id)
    return path


def test_preview_apply_and_price_sync_preserve_details(web, tmp_path):
    path = seed(tmp_path)
    before = path.read_bytes()
    assert next(r for r in settings.get_capability_matrix()['capabilities'] if r['id'] == 'adj_factor')['event_details']
    query = {'symbol': SH, 'year': 2024}
    response = web.post(URL, json=query)
    assert response.status_code == 200, response.text
    preview = response.json()
    assert preview['revision'] and not preview['written'] and path.read_bytes() == before
    event, = preview['events']
    assert event['matched'] and event['trade_date'] == '2025-06-26' and event['period'] == '2024-12-31'
    assert event['record_date'] == '2025-06-25' and event['pay_date'] == '2025-06-26'
    assert event['cash_adjusted_close'] == pytest.approx(1408.187)
    assert event['bonus'] is None and event['entitlement'] is None
    response = web.post(URL, json={**query, 'expected_revision': preview['revision']})
    assert response.status_code == 200 and response.json()['written'] == 1
    web.app.state.repo.refresh_view.assert_called_once()
    frame = pl.read_parquet(path)
    assert frame['dividend'].to_list() == [0.1, 27.673]
    assert frame['prev_close'].to_list() == [None, 1435.86]
    assert adj_factor_store.matches_provider(path, adj_factor_store.IFIND_PRICE_ID)
    prices = frame.select('symbol', 'trade_date', 'ex_factor')
    assert kline_sync._merge_adj_factor_store(path, prices, provider=adj_factor_store.IFIND_PRICE_ID) == (0, [])
    assert pl.read_parquet(path).equals(frame)
    changed = prices.filter(pl.col('symbol') == SH).with_columns(pl.lit(1.11).alias('ex_factor'))
    kline_sync._merge_adj_factor_store(path, changed, provider=adj_factor_store.IFIND_PRICE_ID)
    assert pl.read_parquet(path)['dividend'].to_list() == [0.1, None]


def test_rights_use_last_traded_close_and_no_automatic_entitlement(source):
    source.periods = {'2022': RIGHTS}
    source.prices = {'2022-01-18': (25.7, 23, 25.03), '2022-01-19': (99, None, 25.7),
                     '2022-01-26': (99, 0, 25.7), '2022-01-27': (24.15, 13, 24.23)}
    event, = source.feed.get_factor_details('600030.SH', 2022)
    assert event['prev_close'] == 25.7 and event['allot'] == 0.15 and event['allot_price'] == 14.43
    assert event['record_date'] is None and event['listing_date'] == date(2022, 2, 15)
    assert event['payment_start'] == date(2022, 1, 19) and event['payment_end'] == date(2022, 1, 25)


def test_bonus_and_conversion_are_additive(source):
    source.periods['20241231'].update(bonus_shares_ps=0.22, conversion_increase_shareps=0.18,
                                      listed_td_of_bonus_shares='20250626')
    row, = source.feed.get_factor_details(SH, 2024)
    assert row['bonus'] == 0.4


@pytest.mark.parametrize('problem', ['missing', 'negative', 'nan', 'boolean', 'date', 'special', 'duplicate', 'pay', 'volume'])
def test_invalid_or_conflicting_reports_never_publish(web, source, tmp_path, problem):
    path = seed(tmp_path)
    original = path.read_bytes()
    row = source.periods['20241231']
    if problem == 'missing':
        row.pop('bonus_shares_ps')
    elif problem == 'special':
        row['dividend_ps_before_tax_inspe'] = 60
    elif problem == 'duplicate':
        source.periods['20240930'] = row.copy()
    elif problem == 'date':
        row['dividend_equity_rd'] = '20250627'
    elif problem == 'pay':
        row['interest_paid_date'] = None
    elif problem == 'volume':
        source.prices['2025-06-25'] = (20, -1, 21)
    else:
        row['bonus_shares_ps'] = {'negative': -0.2, 'nan': 'NaN', 'boolean': True}[problem]
    r = web.post(URL, json={'symbol': SH, 'year': 2024, 'expected_revision': '0' * 64})
    assert r.status_code == 502 and path.read_bytes() == original


def test_unimplemented_and_empty_are_not_events(web, source):
    source.periods = {'20240630': {k: '董事会预案' if k == 'dividend_progress' else None for k in CASH}}
    r = web.post(URL, json={'symbol': SH, 'year': 2024})
    assert r.status_code == 200 and r.json()['events'] == [] and not r.json()['revision']
    assert [x[0] for x in source.calls] == ['basic_data_service'] * 5


@pytest.mark.parametrize('problem', ['foreign', 'changed', 'wrong_ratio', 'unavailable', 'external', 'denied', 'empty'])
def test_mismatched_preview_or_source_never_writes(web, source, tmp_path, problem):
    path = seed(tmp_path, 'ifind' if problem == 'foreign' else adj_factor_store.IFIND_PRICE_ID)
    query = {'symbol': SH, 'year': 2024}
    if problem == 'unavailable':
        preferences.save({'adj_factor_provider': ''})
    elif problem == 'external':
        source.plugin['origin'] = 'external'
    elif problem == 'denied':
        source.error = True
    elif problem == 'wrong_ratio':
        source.prices['2025-06-26'] = (1420, 10, 1410)
    elif problem == 'empty':
        source.periods = {}
    elif problem == 'changed':
        query['expected_revision'] = web.post(URL, json=query).json()['revision']
        source.periods['20241231'].update(dividend_ps_before_tax=12, dividend_ps_before_tax_inspe=12)
    before = path.read_bytes()
    res = web.post(URL, json=query)
    if problem in {'unavailable', 'external'}:
        assert res.status_code == 409 and not source.calls
    elif problem == 'denied':
        assert res.status_code == 502 and 'sensitive' not in res.text and len(source.calls) == 1
    elif problem == 'changed':
        assert res.status_code == 409
    else:
        assert res.status_code == 200 and res.json()['revision'] is None
    assert path.read_bytes() == before


@pytest.mark.parametrize('change', [
    {'listed_td_of_bonus_shares': '20250626'},
    {'dividend_ps_before_tax': None, 'dividend_ps_before_tax_inspe': None,
     'bonus_shares_ps': 0.3, 'listed_td_of_bonus_shares': '20250626'},
])
def test_payment_and_listing_dates_require_matching_amounts(source, change):
    source.periods['20241231'].update(change)
    with pytest.raises(ProviderRequestError):
        source.feed.get_factor_details(SH, 2024)


def test_preview_rejects_duplicate_prior_adjustments(web, tmp_path):
    from app.strategy import paper

    paper.create_account(tmp_path, 50000)
    paper._append_fill(tmp_path, {'date': '2024-01-01', 'symbol': SH, 'side': 'buy', 'price': 1, 'qty': 300})
    for _ in range(2):
        paper._append_fill(tmp_path, {'date': '2024-06-20', 'symbol': SH, 'kind': 'corp_action', 'factor': 1.2})
    res = web.post(URL, json={'symbol': SH, 'year': 2024, 'account': 'default'})
    assert res.status_code == 400 and '台账' in res.text


def test_application_rechecks_route_and_observations(web, tmp_path, source, monkeypatch):
    path = seed(tmp_path)
    original = path.read_bytes()
    query = {'symbol': SH, 'year': 2024}
    revision = web.post(URL, json=query).json()['revision']
    fetch = source.feed.get_factor_details

    def switch_source(*args):
        result = fetch(*args)
        preferences.save({'adj_factor_provider': 'baostock'})
        return result

    monkeypatch.setattr(source.feed, 'get_factor_details', switch_source)
    res = web.post(URL, json={**query, 'expected_revision': revision})
    assert res.status_code in (409, 502)
    assert path.read_bytes() == original


def test_preview_with_paper_account_and_no_write_on_stale_observation(web, tmp_path):
    from app.strategy import paper

    path = seed(tmp_path)
    before = path.read_bytes()
    paper.create_account(tmp_path, 100000)
    paper._append_fill(tmp_path, {'date': '2025-06-24', 'symbol': SH, 'side': 'buy', 'price': 1, 'qty': 300})
    query = {'symbol': SH, 'year': 2024, 'account': 'default'}
    preview = web.post(URL, json=query).json()
    assert preview['events'][0]['entitlement'] == {'quantity': 300, 'cash': 8301.9, 'shares': None}
    paper._append_fill(tmp_path, {'date': '2025-06-25', 'symbol': SH, 'side': 'sell', 'price': 1, 'qty': 200})
    assert web.post(URL, json={**query, 'expected_revision': preview['revision']}).status_code == 409
    assert path.read_bytes() == before


def test_busy_writer_prevents_backfill(web, tmp_path):
    from app.services import pipeline_jobs

    path = seed(tmp_path)
    before = path.read_bytes()
    query = {'symbol': SH, 'year': 2024}
    revision = web.post(URL, json=query).json()['revision']
    assert pipeline_jobs.try_acquire_run_slot('other-sync')
    try:
        assert web.post(URL, json={**query, 'expected_revision': revision}).status_code == 409
        assert path.read_bytes() == before
    finally:
        pipeline_jobs.release_run_slot('other-sync')


def test_reject_bad_inputs_and_non_management_before_network(web, source):
    for symbol in ('510300.SH', '920001.BJ', '600519.SH,000001.SZ'):
        assert web.post(URL, json={'symbol': symbol, 'year': 2024}).status_code == 422
    with pytest.raises(ProviderRequestError):
        source.feed.get_factor_details(SH, 2099)
    web.app.dependency_overrides.clear()
    assert web.post(URL, json={'symbol': SH, 'year': 2024}, headers={'Authorization': 'Bearer fixture'}).status_code == 403
    assert not source.calls
