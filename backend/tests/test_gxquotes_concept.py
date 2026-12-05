from __future__ import annotations

import importlib.util
import sys
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
from app.extensions import ExtCollectorContext
from fastapi import FastAPI
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2] / 'extensions/gxquotes-concept'
spec = importlib.util.spec_from_file_location('gx_concept', ROOT / 'backend/__init__.py', submodule_search_locations=[str(ROOT / 'backend')])
pkg = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = pkg
spec.loader.exec_module(pkg)
from gx_concept import client, extension, service  # noqa: E402


def catalog():
    return {'StockCode': ['994001', '994002'], 'MarketSN': [44, 44], 'StockName': ['甲', '乙'], 'max': 2}


def members(code='000001'):
    return {'StockCode': ['994001', code, code], 'MarketSN': [44, 0, 0], 'StockName': ['甲', '股票', '股票'], 'QuoteLast': [1000000, 12340000, 12340000], 'PxChgPct': [0, 1234, 1234], 'Volume': [0, 1200, 1200], 'Turnover': [0, 123400, 123400], 'max': 2}


def test_members_units_dedupe_and_self():
    r = service.fetch_concept_members('994001', requester=lambda p: members())
    assert r['member_count'] == 1
    assert r['plate_self_filtered'] == 1
    assert r['duplicate_count'] == 1
    row = r['members'][0]
    assert row['symbol'] == '000001.SZ'
    assert (row['last_price'], row['change_pct'], row['volume_lots'], row['amount']) == (12.34, .01234, 12, 12.34)


def test_empty_members_and_changed_members():
    assert service.fetch_concept_members('994001', requester=lambda p: {'StockCode': []})['members'] == []
    assert service.fetch_concept_members('994001', requester=lambda p: members('000002'))['members'][0]['symbol'] == '000002.SZ'


@pytest.mark.parametrize('payload', [{}, {'StockCode': ['000001']}, {'StockCode': '000001'}])
def test_malformed_members_rejected(payload):
    with pytest.raises(client.GXQuotesPayloadError):
        service.fetch_concept_members('994001', requester=lambda p: payload)


def test_member_paging_excludes_self_from_offset():
    calls = []
    def request(p):
        calls.append(p['start'])
        return {'StockCode': ['994001', '00000' + str(p['start'] + 1)], 'MarketSN': [44, 0], 'max': 2}
    r = service.fetch_concept_members('994001', requester=request, page_size=1)
    assert calls == [0, 1]
    assert r['member_count'] == 2
    assert not r['is_consistent_snapshot']


def test_partial_collection_refuses_replacement(tmp_path):
    def request(p):
        if p['Action'] == 10007:
            return catalog()
        if p['block'] == '994002':
            raise client.GXQuotesTransportError('offline')
        return members()
    ctx = ExtCollectorContext(1, tmp_path, service.cn_today(), service.EXT_CONFIG_ID)
    with pytest.raises(client.GXQuotesPayloadError):
        service.GXQuotesConceptMembersCollector(requester=request).collect(ctx)


@pytest.mark.parametrize('delta', [-1, 1])
def test_collector_only_today(tmp_path, delta):
    ctx = ExtCollectorContext(1, tmp_path, service.cn_today() + timedelta(days=delta), service.EXT_CONFIG_ID)
    with pytest.raises(client.GXQuotesUnsupportedError):
        service.GXQuotesConceptMembersCollector(requester=lambda p: pytest.fail('network')).collect(ctx)


def test_missing_kline_rejected():
    with pytest.raises(client.GXQuotesPayloadError):
        service.fetch_concept_kline('994001', requester=lambda p: {})


def test_kline_units_and_order():
    def bar(day):
        return dict(HqDate=day, OpenPrice=1000000, HighPrice=2000000, LowPrice=1000000, ClosePrice=2000000, PeriodVolume=100, PeriodTurnover=100000)
    r = service.fetch_concept_kline('994001', requester=lambda p: {'DayKLine': [[bar(20261127), bar(20261126)]]})
    assert [b['date'] for b in r['bars']] == ['2026-11-26', '2026-11-27']
    assert r['bars'][0]['close'] == 2
    assert r['bars'][0]['amount'] == 10


@pytest.mark.parametrize('path', ['/plates/994001/trend', '/plates/994001/history-members', '/plates/994001/members?as_of=2020-01-01'])
def test_api_unsupported_no_network(path):
    app = FastAPI()
    app.state.gxquotes_concept_requester = lambda p: pytest.fail('network')
    app.include_router(extension.build_router())
    r = TestClient(app).get(extension.ROUTE_PREFIX + path)
    assert r.status_code == 501
    assert r.json()['code'] == 'unsupported_capability'


def test_http_business_error_is_redacted():
    c = client.GXQuotesHttpClient(base_url='https://example.invalid', transport=httpx.MockTransport(lambda r: httpx.Response(200, json={'ErrorNo': -2300, 'ErrorMessage': 'secret-url'})))
    with pytest.raises(client.GXQuotesAPIError) as e:
        c.request({'Action': 10005})
    assert 'secret-url' not in str(e.value)


def test_package_installs_registers_collector_and_restarts(tmp_path):
    from types import SimpleNamespace

    from app.extensions.contracts import ExtensionContext
    from app.extensions.packages import ExtensionPackageStore, start_managed_extensions
    from app.extensions.registry import BackendExtensionRegistry
    from app.services.ext_data import ExtConfigStore
    build_spec = importlib.util.spec_from_file_location('gx_build', ROOT / 'build.py')
    build = importlib.util.module_from_spec(build_spec)
    build_spec.loader.exec_module(build)
    store = ExtensionPackageStore(tmp_path)
    data = build.build_archive_bytes()
    preview = store.inspect(data)
    assert preview['errors'] == []
    store.install(data, preview['digest'], preview['revision'])
    for _ in range(2):
        app = FastAPI()
        registry = BackendExtensionRegistry()
        registry.freeze()
        app.state.extension_registry = registry
        start_managed_extensions(app, ExtensionContext(1, tmp_path, SimpleNamespace()))
        assert app.state.extension_registry.get_ext_collector(service.COLLECTOR_ID)
        assert TestClient(app).get(extension.ROUTE_PREFIX + '/status').status_code == 200
        assert not ExtConfigStore(tmp_path).get('ext_gn_ths').pull.enabled


@pytest.mark.parametrize('gx_state', ['present', 'deleted', 'never_created'])
@pytest.mark.parametrize('entry', ['snapshot', 'overview', 'sector', 'pull'])
def test_legacy_data_and_pull_are_blocked_without_deleting(tmp_path, monkeypatch, gx_state, entry):
    import asyncio
    from types import SimpleNamespace

    import polars as pl
    from fastapi import HTTPException

    from app.api.ext_data import _read_ext_dataframe
    from app.services import ext_pull
    from app.services.ext_data import ExtConfigStore
    from app.services.ext_presets import _concept_preset
    from app.services.ext_pull import fetch_and_ingest
    from app.services.market_overview_builder import _read_ext_rows
    from app.services.sector_monitor import SectorMonitorService

    if gx_state != 'never_created':
        extension.ensure_gx_concept_config(tmp_path)
    if gx_state == 'deleted':
        assert ExtConfigStore(tmp_path).delete(service.EXT_CONFIG_ID)
    # Persist an enabled factory preset, as restored old configurations can be.
    preset = _concept_preset()
    preset.pull.enabled = True
    ExtConfigStore(tmp_path).upsert(preset)
    cfg = ExtConfigStore(tmp_path).get('ext_gn_ths')
    marker = tmp_path / 'ext_data/ext_gn_ths/part.parquet'
    pl.DataFrame({'symbol': ['000001.SZ'], '概念': ['旧概念']}).write_parquet(marker)
    before = marker.read_bytes()

    async def no_request(*args, **kwargs):
        pytest.fail('retired concept attempted a source request')

    monkeypatch.setattr(ext_pull, '_request_json', no_request)
    if entry == 'overview':
        assert _read_ext_rows(tmp_path, cfg, '概念') == []
    elif entry == 'sector':
        repo = SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path))
        assert SectorMonitorService(repo)._read_ext_dataframe(cfg).is_empty()
    elif entry == 'snapshot':
        with pytest.raises(HTTPException) as e:
            _read_ext_dataframe(cfg, tmp_path)
        assert e.value.status_code == 409
        assert '停用' in e.value.detail
    else:
        with pytest.raises(ValueError, match='停用'):
            asyncio.run(fetch_and_ingest(cfg, tmp_path))
    assert marker.read_bytes() == before
    assert ExtConfigStore(tmp_path).get('ext_gn_ths').pull.enabled


def test_legacy_guard_survives_process_restart(tmp_path):
    import subprocess
    import textwrap

    import polars as pl

    from app.services.ext_data import ExtConfigStore
    from app.services.ext_presets import _concept_preset

    extension.ensure_gx_concept_config(tmp_path)
    ExtConfigStore(tmp_path).upsert(_concept_preset())
    marker = tmp_path / 'ext_data/ext_gn_ths/part.parquet'
    pl.DataFrame({'symbol': ['000001.SZ'], '概念': ['旧概念']}).write_parquet(marker)
    before = marker.read_bytes()
    assert ExtConfigStore(tmp_path).delete(service.EXT_CONFIG_ID)
    code = textwrap.dedent('''
        import asyncio
        import sys
        from pathlib import Path
        from types import SimpleNamespace
        from fastapi import HTTPException
        from app.api.ext_data import _read_ext_dataframe
        from app.services.ext_data import ExtConfigStore, is_retired_concept
        from app.services.ext_pull import fetch_and_ingest
        from app.services.market_overview_builder import _read_ext_rows
        from app.services.sector_monitor import SectorMonitorService
        root = Path(sys.argv[1])
        assert ExtConfigStore(root).get('ext_gn_gx') is None
        cfg = ExtConfigStore(root).get('ext_gn_ths')
        assert is_retired_concept(cfg, root)
        from app.api import ext_data as api
        from app.factors import ext_factors
        async def no_request(*args, **kwargs):
            raise AssertionError('retired source requested after restart')
        api._request_json = no_request
        request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(
            repo=SimpleNamespace(store=SimpleNamespace(data_dir=root)))))
        try:
            asyncio.run(api.test_pull(request, cfg.id))
        except HTTPException as exc:
            assert exc.status_code == 409
        else:
            raise AssertionError('retired test pull accepted after restart')
        assert not ext_factors.ext_string_field_entries(root)
        import polars as pl
        frame = pl.DataFrame({'symbol': ['000001.SZ']})
        assert ext_factors.attach_ext_columns(
            frame, include_snapshot=True, data_dir=root).to_dicts() == frame.to_dicts()
        assert _read_ext_rows(root, cfg, '概念') == []
        repo = SimpleNamespace(store=SimpleNamespace(data_dir=root))
        assert SectorMonitorService(repo)._read_ext_dataframe(cfg).is_empty()
        try:
            _read_ext_dataframe(cfg, root)
        except HTTPException as exc:
            assert exc.status_code == 409
            assert '停用' in exc.detail
        else:
            raise AssertionError('retired snapshot was readable after restart')
        try:
            asyncio.run(fetch_and_ingest(cfg, root))
        except ValueError as exc:
            assert '停用' in str(exc)
        else:
            raise AssertionError('retired pull was accepted after restart')
    ''')
    result = subprocess.run(
        [sys.executable, '-c', code, str(tmp_path)],
        capture_output=True, text=True, timeout=30, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert marker.read_bytes() == before


@pytest.mark.parametrize('config_id', ['ext_gn_gx', 'ext_custom_concept'])
def test_other_concept_snapshots_remain_readable(tmp_path, config_id):
    import polars as pl

    from app.api.ext_data import _read_ext_dataframe
    from app.services.ext_data import ExtConfigStore, is_retired_concept

    cfg = extension.build_default_gx_concept_config()
    cfg.id = config_id
    ExtConfigStore(tmp_path).upsert(cfg)
    expected = pl.DataFrame({'symbol': ['000001.SZ'], '概念': ['中焯概念']})
    expected.write_parquet(tmp_path / 'ext_data' / config_id / 'part.parquet')
    assert not is_retired_concept(cfg, tmp_path)
    frame, _ = _read_ext_dataframe(cfg, tmp_path)
    assert frame.to_dicts() == expected.to_dicts()


def test_snapshot_replaces_removed_member_and_preserves_on_failure(tmp_path):
    import asyncio
    from types import SimpleNamespace

    import polars as pl
    from app.extensions.registry import BackendExtensionRegistrar, BackendExtensionRegistry
    from app.services.ext_pull import fetch_and_ingest
    config = extension.ensure_gx_concept_config(tmp_path)
    current = {'code': '000001', 'fail': False}
    def request(p):
        if p['Action'] == 10007:
            return catalog()
        if current['fail'] and p['block'] == '994002':
            raise client.GXQuotesTransportError('offline')
        return members(current['code'])
    registrar = BackendExtensionRegistrar('gxquotes.concept', api_version=1)
    registrar.register_ext_collector(service.COLLECTOR_ID, service.GXQuotesConceptMembersCollector(requester=request))
    registry = BackendExtensionRegistry()
    registry.register(registrar)
    registry.freeze()
    state = SimpleNamespace(extension_registry=registry, repo=None)
    path = tmp_path / 'ext_data/ext_gn_gx/part.parquet'
    for code in ['000001', '000002']:
        current['code'] = code
        asyncio.run(fetch_and_ingest(config, tmp_path, app_state=state))
        assert pl.read_parquet(path)['symbol'].to_list() == [code + '.SZ']
    before = path.read_bytes()
    current['fail'] = True
    with pytest.raises(client.GXQuotesPayloadError):
        asyncio.run(fetch_and_ingest(config, tmp_path, app_state=state))
    assert before == path.read_bytes()


@pytest.mark.parametrize('gx_state', ['present', 'deleted', 'never_created'])
@pytest.mark.parametrize('entry', ['test', 'run'])
def test_legacy_pull_http_rejected(tmp_path, monkeypatch, gx_state, entry):
    from types import SimpleNamespace

    from app.api import ext_data as api
    from app.services import ext_pull
    from app.services.ext_data import ExtConfigStore
    from app.services.ext_presets import _concept_preset

    if gx_state != 'never_created':
        extension.ensure_gx_concept_config(tmp_path)
    if gx_state == 'deleted':
        assert ExtConfigStore(tmp_path).delete(service.EXT_CONFIG_ID)
    ExtConfigStore(tmp_path).upsert(_concept_preset())

    async def no_request(*args, **kwargs):
        pytest.fail('retired concept attempted a source request')

    monkeypatch.setattr(api, '_request_json', no_request)
    monkeypatch.setattr(ext_pull, '_request_json', no_request)
    app = FastAPI()
    app.state.repo = SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path))
    app.include_router(api.router)
    response = TestClient(app).post(f'/api/ext-data/ext_gn_ths/pull/{entry}')
    assert response.status_code == (409 if entry == 'test' else 400)
    assert '停用' in response.json()['detail']


@pytest.mark.parametrize('gx_state', ['present', 'deleted', 'never_created'])
@pytest.mark.parametrize('config_id', ['ext_gn_ths', 'ext_gn_gx', 'ext_custom_concept'])
@pytest.mark.parametrize('injected', [False, True])
def test_concept_factor_entries_and_frames(tmp_path, gx_state, config_id, injected):
    from types import SimpleNamespace

    import polars as pl

    from app.factors import ext_factors
    from app.services.ext_data import ExtConfigStore, ExtField

    if gx_state != 'never_created':
        extension.ensure_gx_concept_config(tmp_path)
    if gx_state == 'deleted':
        assert ExtConfigStore(tmp_path).delete(service.EXT_CONFIG_ID)
    cfg = extension.build_default_gx_concept_config()
    cfg.id = config_id
    cfg.fields = [ExtField('concept', 'string', '概念'), ExtField('value', 'float', '数值')]
    ExtConfigStore(tmp_path).upsert(cfg)
    path = tmp_path / 'ext_data' / config_id / 'part.parquet'
    pl.DataFrame({'symbol': ['000001.SZ'], 'concept': ['测试概念'], 'value': [1.0]}).write_parquet(path)
    before = path.read_bytes()
    # Warm the frame cache to verify the gate also excludes already cached data.
    ext_factors._snapshot_frame(tmp_path, cfg, cfg.fields)
    frame = pl.DataFrame({'symbol': ['000001.SZ'], 'close': [10.0]})
    inputs = SimpleNamespace(configs=lambda: [cfg]) if injected else None
    out = ext_factors.attach_ext_columns(frame, include_snapshot=True, data_dir=tmp_path, inputs=inputs)
    column = ext_factors.ext_column_name(config_id, 'concept')
    factor = ext_factors.ext_column_name(config_id, 'value')
    entries = {e['key'] for e in ext_factors.ext_string_field_entries(tmp_path)}
    factors = ext_factors.ext_factor_ids(tmp_path)
    if config_id == 'ext_gn_ths':
        assert out.to_dicts() == frame.to_dicts()
        assert column not in entries
        assert factor not in factors
    else:
        assert out[column].to_list() == ['测试概念']
        assert out[factor].to_list() == [1.0]
        assert column in entries
        assert factor in factors
    assert path.read_bytes() == before


def test_retired_injected_timeseries_not_whitelisted_or_read(tmp_path):
    from types import SimpleNamespace

    import polars as pl

    from app.factors import ext_factors
    from app.services.ext_data import ExtField

    cfg = extension.build_default_gx_concept_config()
    cfg.id = 'ext_gn_ths'
    cfg.mode = 'timeseries'
    cfg.fields = [ExtField('value', 'float', '数值')]
    inputs = SimpleNamespace(
        configs=lambda: [cfg],
        legacy_frame=lambda _: pytest.fail('retired timeseries read'),
    )
    assert not ext_factors.numeric_timeseries_ext_columns(tmp_path, inputs=inputs)
    frame = pl.DataFrame({'symbol': ['000001.SZ'], 'date': ['2026-11-30']})
    out = ext_factors.attach_ext_columns(frame, include_snapshot=False, data_dir=tmp_path, inputs=inputs)
    assert out.to_dicts() == frame.to_dicts()


@pytest.mark.parametrize('cached', [False, True])
@pytest.mark.parametrize('has_config', [False, True])
def test_retired_value_maps_ignore_cache_and_database(tmp_path, monkeypatch, cached, has_config):
    from types import SimpleNamespace

    import polars as pl

    from app.api import screener
    from app.services.ext_data import ExtConfigStore
    from app.services.ext_presets import _concept_preset

    cfg = _concept_preset()
    if has_config:
        ExtConfigStore(tmp_path).upsert(cfg)
    path = tmp_path / 'ext_data/ext_gn_ths/part.parquet'
    path.parent.mkdir(parents=True, exist_ok=True)
    pl.DataFrame({'symbol': ['000001.SZ'], '所属概念': ['旧概念']}).write_parquet(path)
    cache = {}
    if cached:
        cache[('ext_gn_ths', '所属概念', '', '')] = (
            screener._ext_parquet_signature(cfg, tmp_path), {'000001.SZ': '旧概念'},
        )
    monkeypatch.setattr(screener, '_ext_value_map_cache', cache)
    db = SimpleNamespace(query=lambda _: pytest.fail('retired database view read'))
    repo = SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path, db=db))
    assert screener._load_ext_value_maps(repo, 'ext_gn_ths.所属概念') == {}


@pytest.mark.parametrize('gx_state', ['present', 'deleted', 'never_created'])
@pytest.mark.parametrize('mode', ['snapshot', 'timeseries'])
def test_retired_backfill_never_requests_source(tmp_path, monkeypatch, gx_state, mode):
    from types import SimpleNamespace

    from app.api import ext_data as api
    from app.services import ext_pull
    from app.services.ext_data import ExtConfigStore
    from app.services.ext_presets import _concept_preset

    if gx_state != 'never_created':
        extension.ensure_gx_concept_config(tmp_path)
    if gx_state == 'deleted':
        assert ExtConfigStore(tmp_path).delete(service.EXT_CONFIG_ID)
    cfg = _concept_preset()
    cfg.mode = mode
    cfg.pull.date_param = 'date'
    ExtConfigStore(tmp_path).upsert(cfg)

    async def no_request(*args, **kwargs):
        pytest.fail('retired backfill requested source')

    monkeypatch.setattr(ext_pull, 'fetch_rows_for_date', no_request)
    monkeypatch.setattr('app.services.dragon_tiger._local_trading_days', lambda _: [service.cn_today()])
    app = FastAPI()
    app.state.repo = SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path))
    app.include_router(api.router)
    day = service.cn_today().isoformat()
    result = TestClient(app).post('/api/ext-data/ext_gn_ths/backfill', params={'start': day, 'end': day})
    assert result.status_code == 400
    assert '停用' in result.json()['detail']
    assert not list((tmp_path / 'ext_data/ext_gn_ths').rglob('*.parquet'))


def test_retired_rotation_flow_is_not_read(tmp_path, monkeypatch):
    from app.services import sector_rotation
    from app.services.ext_data import ExtConfigStore
    from app.services.ext_presets import _concept_preset

    ExtConfigStore(tmp_path).upsert(_concept_preset())
    path = tmp_path / 'ext_data/ext_gn_ths/part.parquet'
    path.write_bytes(b'archived snapshot')
    calls = []

    def read(*args, **kwargs):
        calls.append(args)
        raise AssertionError('retired rotation cache read')

    monkeypatch.setattr(sector_rotation.pl, 'read_parquet', read)
    assert sector_rotation._load_sector_flow(tmp_path, 'ext_gn_ths.value') is None
    assert calls == []
    assert path.read_bytes() == b'archived snapshot'
