"""复盘 HTTP 入口保持日期校验，并显式报告未核验能力。"""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.market_recap import router


@pytest.fixture()
def client(tmp_path, monkeypatch):
    from app.data_providers import custom

    provider = Mock(side_effect=AssertionError('不得加载旧行情源'))
    monkeypatch.setattr(custom, 'get_provider', provider)
    app = FastAPI()
    app.state.repo = SimpleNamespace(store=SimpleNamespace(data_dir=tmp_path))
    app.include_router(router)
    with TestClient(app) as client:
        yield client
    provider.assert_not_called()


@pytest.mark.parametrize('endpoint', ['dragon-tiger', 'auction-benchmark'])
@pytest.mark.parametrize('query', ['', '?date=2026-08-27', '?date=2026-08-30'])
def test_endpoint_reports_unavailable(client, endpoint, query):
    response = client.get(f'/api/market-recap/{endpoint}{query}')
    assert response.status_code == 200
    assert response.json()['state'] == ('source_unavailable' if endpoint == 'auction-benchmark' else 'no_data')
    assert ('GXQuotes' if endpoint == 'auction-benchmark' else '交易日') in response.json()['message']


@pytest.mark.parametrize('endpoint', ['dragon-tiger', 'auction-benchmark'])
@pytest.mark.parametrize('invalid', ['invalid', '2026-02-30'])
def test_invalid_date_still_rejected(client, endpoint, invalid):
    response = client.get(f'/api/market-recap/{endpoint}', params={'date': invalid})
    assert response.status_code == 400
    assert 'date 格式' in response.json()['detail']
