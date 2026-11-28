"""未核验能力必须关闭；旧源可用、空响应、异常均不得重新启用。"""
from datetime import date
from unittest.mock import Mock

import pytest

from app.services import auction_benchmark, dragon_tiger


@pytest.mark.parametrize('module, getter, cache_name, label', [
    (dragon_tiger, dragon_tiger.get_dragon_tiger, 'dragon_tiger', '龙虎榜'),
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
    (dragon_tiger, dragon_tiger.get_dragon_tiger),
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
