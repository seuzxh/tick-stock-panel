import importlib.util
from types import SimpleNamespace

import pytest

from tivelo_contracts.errors import ErrorCode, TiveloError
from tivelo_data.cli import _stock_source, main


def test_only_supported_profiles(capsys):
    with pytest.raises(SystemExit) as result:
        main(["--help"])
    help_text = capsys.readouterr().out
    assert result.value.code == 0 and "tickflow" not in help_text.lower()
    assert all(x in help_text for x in ("plan-repository", "sync-http", "import-fuyao"))
    for module in ("tickflow_daily", "tickflow_connection", "tickflow_factors"):
        assert importlib.util.find_spec("tivelo_data." + module) is None


@pytest.mark.parametrize("profile", ["unknown", "tickflow", "tickflow-factors", "fuyao-unknown"])
def test_unknown_profiles_do_not_dispatch_to_a_different_adapter(profile):
    with pytest.raises(TiveloError) as error:
        _stock_source(SimpleNamespace(command="plan-" + profile))
    assert error.value.code == ErrorCode.UNSUPPORTED_CAPABILITY
