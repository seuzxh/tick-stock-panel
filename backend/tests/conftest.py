"""Keep backend unit tests offline when production defaults include a live gateway URL."""

import os

# Must run before app.config / app.data_providers.custom.loader are imported,
# because the bundled gxquotes adapter captures the default gateway at load time.
os.environ.setdefault("KLINE_API_BASE_URL", "")
