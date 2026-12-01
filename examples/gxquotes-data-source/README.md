# GXQuotes 原价日 K 包

安装沿用宿主外部数据源包入口。网关环境变量优先使用
`GXQUOTES_BASE_URL`，兼容 `KLINE_API_BASE_URL`。

在本目录打包：

```bash
python -m zipfile -c gxquotes.zip plugin.yaml provider.py client.py
```

在设置页安装 ZIP，日 K 来源选择 `gxquotes`。
分钟数据由独立的 `gxquotes_minute` 包提供。
完整标的目录、ETF 日 K、除权因子均未核验。
当前包仅声明 `daily`，不会回退旧源。

协议口径、错误行为和验证范围见
[基础行情报告](../../docs/gxquotes-base-market-data.md)。
