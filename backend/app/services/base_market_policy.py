"""GXQuotes 基础行情准入；不读取或迁移旧因子。"""
from app.data_providers.base import ProviderRequestError


def require_daily_source():
    from app.services import preferences

    if preferences.get_daily_data_provider() != "gxquotes":
        raise ProviderRequestError("日K与标的仅支持 GXQuotes，请切换数据源")


def reject_legacy_daily():
    raise ProviderRequestError("旧源日K直连已停用，请通过 GXQuotes 数据源同步")


def require_adjustment(asset_type="stock"):
    if asset_type == "index":
        return
    from app.data_providers import custom
    from app.services import preferences
    from app.services.daily_health import DailyIntegrityError

    source = preferences.get_adj_factor_provider()
    if source != "gxquotes" or not custom.provider_has_dataset(source, "adj_factor"):
        raise DailyIntegrityError("除权因子不可用，前复权功能已停用；请配置经核验的 GXQuotes 因子")


def require_factor_source():
    from app.services import preferences

    if preferences.get_adj_factor_provider() != "gxquotes":
        raise ProviderRequestError("除权因子仅支持 GXQuotes，当前不可用")
