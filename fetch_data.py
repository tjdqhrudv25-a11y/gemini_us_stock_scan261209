import json
import math
import os
import time
from datetime import datetime, timezone, timedelta
from io import StringIO

import numpy as np
import pandas as pd
import requests
import yfinance as yf

# ==========================================
# 설정값 (Pine Script v5 전략과 동일)
# ==========================================
EMA_LEN = 200
SQZ_LEN = 20
BB_MULT = 2.0
KC_MULT = 1.5
ST_ATR_LEN = 10
ST_FACTOR = 3.0
ATR_LEN = 14
ATR_STOP_MULT = 1.5
LOOKBACK_OPTIONS = [3, 4, 5]
KEEP_BARS = 260  # 차트 표시용 최근 260거래일 (약 1년)
BATCH_SIZE = 80

DATA_DIR = "data"
STOCKS_DIR = os.path.join(DATA_DIR, "stocks")
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
}


def get_sp500_tickers():
    """Wikipedia에서 S&P 500 종목 및 회사명 수집"""
    url = "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies"
    tickers = {}
    try:
        resp = requests.get(url, headers=HEADERS, timeout=20)
        resp.raise_for_status()
        tables = pd.read_html(StringIO(resp.text))
        df = tables[0]
        for _, row in df.iterrows():
            sym = str(row["Symbol"]).strip().replace(".", "-")
            name = str(row["Security"]).strip()
            if sym and sym != "nan":
                tickers[sym] = name
        print(f"[INFO] S&P 500 로드 완료: {len(tickers)}개")
    except Exception as e:
        print(f"[WARN] S&P 500 로드 실패: {e}")
    return tickers


def get_nasdaq_gs_tickers():
    """Nasdaq 공식 디렉토리에서 Nasdaq Global Select Market (Category == 'Q') 수집"""
    url = "https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqlisted.txt"
    tickers = {}
    try:
        resp = requests.get(url, headers=HEADERS, timeout=20)
        resp.raise_for_status()
        lines = resp.text.splitlines()
        if not lines:
            return tickers
        header = lines[0].split("|")
        idx_sym = header.index("Symbol")
        idx_name = header.index("Security Name")
        idx_cat = header.index("Market Category")
        idx_test = header.index("Test Issue")
        idx_etf = header.index("ETF")

        for line in lines[1:]:
            if line.startswith("File Creation Time"):
                break
            parts = line.split("|")
            if len(parts) <= max(idx_sym, idx_name, idx_cat, idx_test, idx_etf):
                continue
            if parts[idx_cat].strip() == "Q" and parts[idx_test].strip() == "N" and parts[idx_etf].strip() == "N":
                sym = parts[idx_sym].strip().replace(".", "-")
                # 워런트/유닛/우선주 등 특수 티커 제외 (알파벳 1~5자 일반주)
                if sym.isalpha() and 1 <= len(sym) <= 5:
                    raw_name = parts[idx_name].strip()
                    clean_name = raw_name.split(" - ")[0].strip()
                    tickers[sym] = clean_name
        print(f"[INFO] Nasdaq Global Select 로드 완료: {len(tickers)}개")
    except Exception as e:
        print(f"[WARN] Nasdaq GS 로드 실패: {e}")
    return tickers


def rma(series: np.ndarray, length: int) -> np.ndarray:
    """TradingView ta.rma (Wilder's Smoothing)"""
    n = len(series)
    out = np.full(n, np.nan, dtype=float)
    if n < length:
        return out
    out[length - 1] = np.mean(series[:length])
    alpha = 1.0 / length
    for i in range(length, n):
        out[i] = alpha * series[i] + (1.0 - alpha) * out[i - 1]
    return out


def calc_linreg_series(values: np.ndarray, length: int) -> np.ndarray:
    """TradingView ta.linreg(source, length, 0) 정확 구현"""
    n = len(values)
    out = np.full(n, np.nan, dtype=float)
    if n < length:
        return out
    x = np.arange(length, dtype=float)
    x_mean = x.mean()
    denom = np.sum((x - x_mean) ** 2)
    # y_hat at last point x = length - 1
    weights = (1.0 / length) + ((length - 1 - x_mean) * (x - x_mean) / denom)
    for i in range(length - 1, n):
        window = values[i - length + 1 : i + 1]
        if not np.isnan(window).any():
            out[i] = np.dot(weights, window)
    return out


def compute_indicators(df: pd.DataFrame):
    """EMA200, LazyBear SQZMOM_LB, Supertrend(10,3), ATR(14) 계산"""
    close = df["Close"].to_numpy(dtype=float)
    high = df["High"].to_numpy(dtype=float)
    low = df["Low"].to_numpy(dtype=float)
    n = len(close)

    # 1. EMA 200
    ema200 = pd.Series(close).ewm(span=EMA_LEN, adjust=False).mean().to_numpy()

    # 2. True Range
    prev_close = np.roll(close, 1)
    prev_close[0] = close[0]
    tr = np.maximum(high - low, np.maximum(np.abs(high - prev_close), np.abs(low - prev_close)))
    tr[0] = high[0] - low[0]

    # 3. LazyBear Squeeze Momentum (SQZMOM_LB)
    s_close = pd.Series(close)
    s_high = pd.Series(high)
    s_low = pd.Series(low)
    s_tr = pd.Series(tr)

    basis = s_close.rolling(SQZ_LEN).mean().to_numpy()
    dev = BB_MULT * s_close.rolling(SQZ_LEN).std(ddof=0).to_numpy()
    upper_bb = basis + dev
    lower_bb = basis - dev

    rangema = s_tr.rolling(SQZ_LEN).mean().to_numpy()
    upper_kc = basis + rangema * KC_MULT
    lower_kc = basis - rangema * KC_MULT

    sqz_on = (lower_bb > lower_kc) & (upper_bb < upper_kc)
    sqz_off = (lower_bb < lower_kc) & (upper_bb > upper_kc)

    hh = s_high.rolling(SQZ_LEN).max().to_numpy()
    ll = s_low.rolling(SQZ_LEN).min().to_numpy()
    mid = ((hh + ll) / 2.0 + basis) / 2.0
    sqz_val = calc_linreg_series(close - mid, SQZ_LEN)

    # 4. Supertrend (10, 3.0) - TradingView ta.supertrend 방식
    st_atr = rma(tr, ST_ATR_LEN)
    hl2 = (high + low) / 2.0
    upper_basic = hl2 + ST_FACTOR * st_atr
    lower_basic = hl2 - ST_FACTOR * st_atr

    final_upper = np.copy(upper_basic)
    final_lower = np.copy(lower_basic)
    st_dir = np.ones(n, dtype=int)  # 1: 상승(초록), -1: 하락(빨강)
    st_val = np.full(n, np.nan, dtype=float)

    for i in range(1, n):
        if np.isnan(st_atr[i]):
            continue
        if np.isnan(final_upper[i - 1]):
            final_upper[i] = upper_basic[i]
            final_lower[i] = lower_basic[i]
            st_dir[i] = 1
            st_val[i] = final_lower[i]
            continue

        final_upper[i] = (
            upper_basic[i]
            if (upper_basic[i] < final_upper[i - 1] or close[i - 1] > final_upper[i - 1])
            else final_upper[i - 1]
        )
        final_lower[i] = (
            lower_basic[i]
            if (lower_basic[i] > final_lower[i - 1] or close[i - 1] < final_lower[i - 1])
            else final_lower[i - 1]
        )

        if st_dir[i - 1] == 1:
            if close[i] < final_lower[i]:
                st_dir[i] = -1
                st_val[i] = final_upper[i]
            else:
                st_dir[i] = 1
                st_val[i] = final_lower[i]
        else:
            if close[i] > final_upper[i]:
                st_dir[i] = 1
                st_val[i] = final_lower[i]
            else:
                st_dir[i] = -1
                st_val[i] = final_upper[i]

    # 5. ATR(14) 손절용
    atr14 = rma(tr, ATR_LEN)

    return {
        "ema200": ema200,
        "sqz_on": sqz_on,
        "sqz_off": sqz_off,
        "sqz_val": sqz_val,
        "st_val": st_val,
        "st_dir": st_dir,
        "atr14": atr14,
    }


def simulate_strategy(close, low, ind, lookback: int):
    """Pine Script v5 전략과 동일한 매수/매도 백테스트"""
    n = len(close)
    ema200 = ind["ema200"]
    sqz_on = ind["sqz_on"]
    sqz_off = ind["sqz_off"]
    sqz_val = ind["sqz_val"]
    st_dir = ind["st_dir"]
    atr14 = ind["atr14"]

    in_pos = False
    entry_price = 0.0
    stop_price = 0.0
    bars_since_release = 9999

    last_buy_idx = -1
    last_sell_idx = -1
    last_sell_type = ""
    wins = 0
    total_trades = 0
    cum_ret = 1.0

    for i in range(1, n):
        if sqz_off[i] and sqz_on[i - 1]:
            bars_since_release = 0
        else:
            bars_since_release += 1

        if i < EMA_LEN or np.isnan(sqz_val[i]) or np.isnan(sqz_val[i - 1]) or np.isnan(atr14[i]):
            continue

        if in_pos:
            # 1) ATR 손절 체크 (저가가 손절가 터치)
            if low[i] <= stop_price:
                exit_p = stop_price
                ret = (exit_p - entry_price) / entry_price
                cum_ret *= (1.0 + ret)
                total_trades += 1
                if ret > 0:
                    wins += 1
                in_pos = False
                last_sell_idx = i
                last_sell_type = "STOP"
                continue

            # 2) Supertrend 하락 전환 시 청산
            if st_dir[i] < 0:
                exit_p = close[i]
                ret = (exit_p - entry_price) / entry_price
                cum_ret *= (1.0 + ret)
                total_trades += 1
                if ret > 0:
                    wins += 1
                in_pos = False
                last_sell_idx = i
                last_sell_type = "SELL"
                continue
        else:
            trend_up = close[i] > ema200[i]
            recent_sqz = bars_since_release <= lookback
            mom_up = sqz_val[i] > 0 and sqz_val[i] > sqz_val[i - 1]

            if trend_up and recent_sqz and mom_up:
                in_pos = True
                entry_price = close[i]
                stop_price = close[i] - atr14[i] * ATR_STOP_MULT
                last_buy_idx = i

    last_idx = n - 1
    buy_ago = (last_idx - last_buy_idx) if last_buy_idx >= 0 else 999
    sell_ago = (last_idx - last_sell_idx) if last_sell_idx >= 0 else 999
    win_rate = round((wins / total_trades) * 100.0, 1) if total_trades > 0 else 0.0
    total_return = round((cum_ret - 1.0) * 100.0, 1)

    return {
        "in_pos": in_pos,
        "buy_ago": int(buy_ago),
        "sell_ago": int(sell_ago),
        "sell_type": last_sell_type,
        "win_rate": win_rate,
        "ret": total_return,
        "trades": total_trades,
    }


def safe_round(val, digits=2):
    if val is None or (isinstance(val, float) and (math.isnan(val) or math.isinf(val))):
        return None
    return round(float(val), digits)


def main():
    os.makedirs(STOCKS_DIR, exist_ok=True)

    sp500 = get_sp500_tickers()
    nasdaq_gs = get_nasdaq_gs_tickers()

    # 유니버스 통합
    universe = {}
    for sym, name in sp500.items():
        universe[sym] = {"name": name, "sp500": True, "nasdaq_gs": False}
    for sym, name in nasdaq_gs.items():
        if sym in universe:
            universe[sym]["nasdaq_gs"] = True
        else:
            universe[sym] = {"name": name, "sp500": False, "nasdaq_gs": True}

    all_tickers = sorted(universe.keys())
    print(f"[INFO] 총 스캔 대상 종목 수: {len(all_tickers)}개")

    summary_stocks = []
    success_count = 0

    for start in range(0, len(all_tickers), BATCH_SIZE):
        batch = all_tickers[start : start + BATCH_SIZE]
        print(f"[INFO] 배치 다운로드 중 ({start + 1} ~ {min(start + BATCH_SIZE, len(all_tickers))} / {len(all_tickers)})...")
        try:
            raw = yf.download(
                tickers=batch,
                period="2y",
                interval="1d",
                group_by="ticker",
                auto_adjust=False,
                progress=False,
                threads=True,
            )
        except Exception as e:
            print(f"[WARN] 배치 다운로드 오류: {e}")
            continue

        if raw is None or raw.empty:
            continue

        is_multi = isinstance(raw.columns, pd.MultiIndex)

        for sym in batch:
            try:
                if is_multi:
                    if sym not in raw.columns.get_level_values(0):
                        continue
                    df = raw[sym].copy()
                else:
                    if len(batch) == 1:
                        df = raw.copy()
                    else:
                        continue

                df = df[["Open", "High", "Low", "Close", "Volume"]].dropna()
                if len(df) < EMA_LEN + 10:
                    continue

                ind = compute_indicators(df)
                close_arr = df["Close"].to_numpy(dtype=float)
                low_arr = df["Low"].to_numpy(dtype=float)

                # N=3, 4, 5 각각 백테스트 요약
                signals = {}
                for lb in LOOKBACK_OPTIONS:
                    signals[str(lb)] = simulate_strategy(close_arr, low_arr, ind, lb)

                # 최근 260봉만 잘라 경량 JSON 저장
                slice_start = max(0, len(df) - KEEP_BARS)
                sub = df.iloc[slice_start:]
                dates = [d.strftime("%Y-%m-%d") for d in sub.index]

                bars = []
                for idx_local, idx_global in enumerate(range(slice_start, len(df))):
                    bars.append({
                        "t": dates[idx_local],
                        "o": safe_round(df["Open"].iloc[idx_global], 2),
                        "h": safe_round(df["High"].iloc[idx_global], 2),
                        "l": safe_round(df["Low"].iloc[idx_global], 2),
                        "c": safe_round(df["Close"].iloc[idx_global], 2),
                        "v": int(df["Volume"].iloc[idx_global]),
                        "e": safe_round(ind["ema200"][idx_global], 2),
                        "st": safe_round(ind["st_val"][idx_global], 2),
                        "sd": int(ind["st_dir"][idx_global]),
                        "sq": safe_round(ind["sqz_val"][idx_global], 3),
                        "so": 1 if bool(ind["sqz_on"][idx_global]) else 0,
                        "sf": 1 if bool(ind["sqz_off"][idx_global]) else 0,
                        "a": safe_round(ind["atr14"][idx_global], 3),
                    })

                stock_payload = {
                    "ticker": sym,
                    "name": universe[sym]["name"],
                    "sp500": universe[sym]["sp500"],
                    "nasdaq_gs": universe[sym]["nasdaq_gs"],
                    "bars": bars,
                }
                with open(os.path.join(STOCKS_DIR, f"{sym}.json"), "w", encoding="utf-8") as f:
                    json.dump(stock_payload, f, separators=(",", ":"))

                last_c = float(close_arr[-1])
                prev_c = float(close_arr[-2]) if len(close_arr) >= 2 else last_c
                chg_pct = round(((last_c - prev_c) / prev_c) * 100.0, 2) if prev_c else 0.0

                summary_stocks.append({
                    "t": sym,
                    "n": universe[sym]["name"],
                    "sp": 1 if universe[sym]["sp500"] else 0,
                    "nq": 1 if universe[sym]["nasdaq_gs"] else 0,
                    "p": round(last_c, 2),
                    "ch": chg_pct,
                    "ema": safe_round(ind["ema200"][-1], 2),
                    "sd": int(ind["st_dir"][-1]),
                    "sq": safe_round(ind["sqz_val"][-1], 2),
                    "so": 1 if bool(ind["sqz_on"][-1]) else 0,
                    "s": signals,
                })
                success_count += 1
            except Exception:
                continue

        time.sleep(0.5)

    kst = timezone(timedelta(hours=9))
    summary = {
        "updated_at": datetime.now(kst).strftime("%Y-%m-%d %H:%M KST"),
        "total_count": success_count,
        "stocks": summary_stocks,
    }
    with open(os.path.join(DATA_DIR, "summary.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, separators=(",", ":"), ensure_ascii=False)

    print(f"[DONE] 총 {success_count}개 종목 데이터 저장 완료!")


if __name__ == "__main__":
    main()
