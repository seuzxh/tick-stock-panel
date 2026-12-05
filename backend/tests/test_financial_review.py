from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.custom.assistant import tools
from app.data_providers import custom
from app.data_providers.capabilities import build_capability_matrix
from app.services import financial_sync, preferences
from app.tickflow import policy
from app.tickflow.capabilities import Cap, CapabilitySet


@pytest.mark.parametrize('source', ['tickflow', 'fuyao', 'gxquotes', 'removed', '', None])
def test_all_financial_sources_fail_closed(monkeypatch, tmp_path, source):
    monkeypatch.setattr(preferences, 'load', lambda: {'financial_data_provider': source})
    monkeypatch.setattr(custom, 'provider_has_dataset', lambda *args: True)
    provider = Mock(side_effect=AssertionError('must not access old source'))
    monkeypatch.setattr(custom, 'get_provider', provider)
    caps = CapabilitySet()
    caps.grant(Cap.FINANCIAL)
    scheduler = financial_sync.FinancialScheduler()
    scheduler._capset = caps
    scheduler._data_dir = tmp_path
    assert scheduler.trigger()['started'] is False
    with pytest.raises(RuntimeError, match='财务数据不可用'):
        financial_sync.sync_all(tmp_path, caps)
    assert scheduler.last_sync == {}
    assert not financial_sync._financial_is_custom()
    assert financial_sync.get_financial_df(tmp_path, 'metrics').is_empty()
    policy._augment_custom_sources(caps)
    assert not caps.has(Cap.FINANCIAL)
    provider.assert_not_called()


@pytest.mark.parametrize('source', ['tickflow', 'fuyao', 'gxquotes'])
def test_matrix_cannot_offer_financial_sources(monkeypatch, source):
    monkeypatch.setattr(custom, 'list_plugins', lambda: [])
    monkeypatch.setattr(custom, 'list_sources', lambda: [{'name': source, 'datasets': ['financial']}])
    result = build_capability_matrix({'financial_data_provider': source}, 'expert')
    row = next(row for row in result['capabilities'] if row['id'] == 'financial')
    assert not row['usable']
    assert not row['candidates']


@pytest.mark.asyncio
@pytest.mark.parametrize('detail', [{'started': False, 'reason': '财务数据不可用'}, {'started': False, 'reason': 'already running'}, {}])
async def test_assistant_reports_scheduler_refusal(tmp_path, detail):
    scheduler = SimpleNamespace(trigger=lambda table: detail)
    ctx = tools.ToolContext.build(data_dir=tmp_path, financial_scheduler=scheduler)
    result = await tools._sync_data({'kind': 'financials'}, ctx)
    assert result['started'] is False
    assert '已在后台执行' not in result['note']


def test_detect_removes_cached_financial_capability(monkeypatch):
    cached = CapabilitySet()
    cached.grant(Cap.FINANCIAL)
    cached.grant(Cap.KLINE_DAILY_BATCH)
    monkeypatch.setattr(policy, '_detect_tickflow_caps', lambda force=False: cached)
    monkeypatch.setattr(custom, 'provider_has_dataset', lambda *args: False)
    caps = policy.detect_capabilities()
    assert not caps.has(Cap.FINANCIAL)
    assert caps.has(Cap.KLINE_DAILY_BATCH)


def test_financial_probe_never_requests_tickflow(monkeypatch):
    import tickflow

    from app.tickflow import client

    sdk = Mock()
    monkeypatch.setattr(tickflow, 'TickFlow', lambda **kwargs: sdk)
    monkeypatch.setattr(policy.secrets_store, 'get_tickflow_key', lambda: 'test-only')
    monkeypatch.setattr(client, '_base_url', lambda: 'https://example.invalid')
    caps, _, _ = policy._probe_real({})
    sdk.financials.metrics.assert_not_called()
    assert not caps.has(Cap.FINANCIAL)
    assert caps.has(Cap.WEBSOCKET)


@pytest.mark.parametrize('with_history', [False, True])
def test_unverified_history_never_uses_current_shares(with_history, monkeypatch):
    from datetime import date

    import polars as pl

    from app.indicators import pipeline
    from app.share_capital import apply_historical_float_shares

    today = date(2026, 11, 30)
    rows = pl.DataFrame({
        'symbol': ['A', 'A', 'B'],
        'date': [date(2026, 8, 1), today, date(2026, 8, 1)],
        'float_shares': [1000000.0] * 3,
    })
    shares = pl.DataFrame({
        'symbol': ['A'], 'period_end': [date(2026, 6, 30)],
        'announce_date': [date(2026, 7, 30)], 'float_shares': [800000.0],
    }) if with_history else pl.DataFrame()
    actual = apply_historical_float_shares(rows, shares, today=today)
    assert actual['float_shares'].to_list() == [None, 1000000.0, None]
    monkeypatch.setattr(pipeline, 'cn_today', lambda: today)
    result = pipeline.compute_limit_signals(
        rows.drop('float_shares').with_columns(pl.lit(1004.0).alias('volume')),
        rows.select('symbol', 'float_shares').unique(),
        needed={'turnover_rate'}, historical_shares=shares,
    )
    assert result['turnover_rate'].to_list() == [None, 10.04, None]


def test_disabled_financial_route_does_not_prevent_source_cleanup(monkeypatch):
    from app.data_providers.custom.packages import referenced_by

    prefs = {'financial_data_provider': 'fuyao'}
    monkeypatch.setattr(preferences, 'load', lambda: prefs)
    assert referenced_by('fuyao') == []
    prefs['daily_data_provider'] = 'fuyao'
    assert referenced_by('fuyao')  # 活跃行情能力仍阻止卸载。


def test_settings_financial_test_rejects_before_provider_creation(monkeypatch):
    from fastapi import HTTPException

    from app.api import settings

    factory = Mock(side_effect=AssertionError('provider must not load'))
    monkeypatch.setattr(custom, 'get_provider', factory)
    monkeypatch.setattr(custom, 'create_provider', factory)
    req = SimpleNamespace(dataset='financial', provider='fuyao', config={'test': True})
    with pytest.raises(HTTPException) as exc:
        settings.test_data_source(req)
    assert exc.value.status_code == 503
    factory.assert_not_called()
