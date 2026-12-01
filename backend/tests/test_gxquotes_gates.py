from datetime import date, datetime
from unittest.mock import Mock

import polars as pl
import pytest

from app.services import instrument_sync, kline_sync, preferences


@pytest.mark.parametrize('source', ['tickflow', 'fuyao', 'tdxquant', '', 'missing'])
def test_old_sources_rejected_before_loading(monkeypatch, tmp_path, source):
    monkeypatch.setattr(preferences, 'get_daily_data_provider', lambda: source)
    monkeypatch.setattr(preferences, 'get_adj_factor_provider', lambda: source)
    legacy = Mock(side_effect=AssertionError('legacy request'))
    monkeypatch.setattr(kline_sync, 'get_client', legacy)
    monkeypatch.setattr(instrument_sync, 'get_client', legacy)
    from app.data_providers.base import ProviderRequestError
    for call in [
        lambda: instrument_sync.sync_instruments(tmp_path),
        lambda: kline_sync.sync_daily_batch(['600519.SH']),
        lambda: list(kline_sync.iter_daily_frames(['600519.SH'], Mock(), start_time=datetime(2026, 1, 1), end_time=datetime(2026, 1, 2))),
        lambda: kline_sync.fetch_adj_factor_single('600519.SH'),
    ]:
        with pytest.raises(ProviderRequestError):
            call()
    legacy.assert_not_called()


def test_cached_adjusted_data_is_blocked(monkeypatch):
    from app.data_providers import custom
    from app.services.daily_health import DailyIntegrityError
    from app.tickflow.repository import KlineRepository
    monkeypatch.setattr(preferences, 'get_adj_factor_provider', lambda: 'gxquotes')
    monkeypatch.setattr(custom, 'provider_has_dataset', lambda *args: False)
    repo = object.__new__(KlineRepository)
    repo._enriched_cache = pl.DataFrame({'symbol': ['600519.SH']})
    repo._enriched_cache_date = date(2026, 1, 1)
    with pytest.raises(DailyIntegrityError, match='除权因子不可用'):
        repo.get_enriched_latest()


def test_install_restart_and_repeat_daily(monkeypatch, tmp_path):
    import io
    import zipfile
    from pathlib import Path

    import httpx

    from app.data_providers.custom import loader, packages
    monkeypatch.setenv('KLINE_API_BASE_URL', 'https://quotes.invalid')
    monkeypatch.setattr(packages.settings, 'data_dir', tmp_path)
    monkeypatch.setattr(loader, 'plugins_dir', lambda: tmp_path / 'builtins')
    monkeypatch.setattr(loader, '_PROVIDERS', {})
    monkeypatch.setattr(loader, '_PLUGIN_STATUS', {})
    monkeypatch.setattr(packages, '_started', set())
    out = io.BytesIO()
    directory = Path(__file__).parents[2] / 'examples/gxquotes-data-source'
    with zipfile.ZipFile(out, 'w') as archive:
        for name in ['plugin.yaml', 'client.py', 'provider.py']:
            archive.writestr(name, (directory / name).read_bytes())
    data = out.getvalue()
    preview, _ = packages.inspect_archive(data)
    packages.install(data, preview['digest'])
    provider = loader.get_provider('gxquotes')
    provider.close()
    loader._PROVIDERS.clear()
    loader._PLUGIN_STATUS.clear()
    packages._started.clear()
    packages.discover()
    provider = loader.get_provider('gxquotes')
    provider.client._session.close()
    provider.client._session = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, json={
        'ErrorNo': 0, 'DayKLine': [[dict(Time=20261127000000, OpenPrice=10000000,
            HighPrice=12000000, LowPrice=9000000, ClosePrice=11000000,
            PeriodVolume=235, PeriodTurnover=25850000)]],
    })))
    from app.tickflow.repository import DataStore, KlineRepository
    repo = KlineRepository(DataStore(tmp_path))
    monkeypatch.setattr(preferences, 'get_daily_data_provider', lambda: 'gxquotes')
    try:
        for _ in range(2):
            assert kline_sync.sync_and_persist_daily_batch(['600519.SH'], repo, Mock(),
                start_date=datetime(2026, 11, 27), end_date=datetime(2026, 11, 27)) == 1
        files = list((tmp_path / 'kline_daily').rglob('*.parquet'))
        result = pl.concat([pl.read_parquet(p) for p in files])
        assert result.height == 1
        assert result['close'].item() == 11.0
        assert result['volume'].item() == 2.35
    finally:
        provider.close()


def test_adjustment_gate_blocks_calculation_and_minutes(monkeypatch, tmp_path):
    from app.indicators.pipeline import compute_enriched
    from app.services.daily_health import DailyIntegrityError
    from app.services.minute_adjust import apply_minute_adjustment
    monkeypatch.setattr(preferences, 'get_adj_factor_provider', lambda: 'tickflow')
    frame = pl.DataFrame({'datetime': [datetime(2026, 11, 27, 10)], 'close': [10.]})
    with pytest.raises(DailyIntegrityError):
        compute_enriched(pl.DataFrame())
    with pytest.raises(DailyIntegrityError):
        apply_minute_adjustment(frame, tmp_path)
    assert apply_minute_adjustment(frame, tmp_path, 'index').equals(frame)


def test_error_handlers_expose_unavailable_reason():
    import asyncio

    from app.data_providers.base import ProviderRequestError
    from app.main import daily_integrity_error_handler, provider_request_error_handler
    from app.services.base_market_policy import reject_legacy_daily
    from app.services.daily_health import DailyIntegrityError
    with pytest.raises(ProviderRequestError) as caught:
        reject_legacy_daily()
    response = asyncio.run(provider_request_error_handler(None, caught.value))
    assert response.status_code == 502
    assert 'GXQuotes' in response.body.decode()
    response = asyncio.run(daily_integrity_error_handler(None, DailyIntegrityError('除权因子不可用')))
    assert response.status_code == 409
    assert '除权因子不可用' in response.body.decode()
