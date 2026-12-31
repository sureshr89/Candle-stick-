import pandas as pd

from dhan_signal_engine.backtest import backtest_long_options


def test_backtest_empty_inputs_returns_empty_frame():
    assert backtest_long_options(pd.DataFrame(), pd.DataFrame(), 25, 75000).empty
