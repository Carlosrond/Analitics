"""
Motor de análise cripto: dados de mercado, indicadores técnicos, níveis,
sinal de compra/venda explicado, projeções e notícias.

Fontes (modo híbrido):
- CoinMarketCap (se CMC_API_KEY estiver definida): cotações, dominância,
  market cap global e Fear & Greed da própria CMC.
- CoinGecko / alternative.me: as mesmas informações quando não há chave da CMC
  (ou se a CMC falhar).
- Kraken: histórico diário e semanal (OHLC) para os indicadores.
  Moedas que não estão na Kraken usam o histórico diário da CoinGecko (365 dias).
- RSS de portais (CoinDesk, Cointelegraph, Decrypt, The Block, CryptoSlate,
  Bitcoin Magazine, Livecoins) para notícias.

Nada aqui é recomendação de investimento: o sinal é uma regra transparente,
com o peso de cada fator exposto para conferência.
"""

import math
import os
import re
import threading
import time
import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import numpy as np
import pandas as pd
import requests
from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)

HTTP_HEADERS = {"User-Agent": "Analitics/1.0 (+market-analyzer)", "Accept": "application/json"}
STABLECOINS = {"USDT", "USDC", "DAI", "USDE", "USDS", "FDUSD", "TUSD", "PYUSD", "USDD", "BUSD", "USD1", "RLUSD"}
KRAKEN_ALIASES = {"BTC": "XBT", "DOGE": "XDG"}

FIB_RATIOS = [0.236, 0.382, 0.5, 0.618, 0.786]


# ─────────────────────────────────────────────────────────────
#  CACHE SIMPLES EM MEMÓRIA
# ─────────────────────────────────────────────────────────────

_cache = {}
_cache_lock = threading.Lock()


def cached(key, ttl, fn):
    """Devolve o valor em cache se ainda válido; senão calcula e guarda."""
    now = time.time()
    with _cache_lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < ttl:
            return hit[1]
    value = fn()
    if value is not None:
        with _cache_lock:
            _cache[key] = (now, value)
    return value


def clear_cache():
    with _cache_lock:
        _cache.clear()


def _get_json(url, params=None, headers=None, timeout=15):
    h = dict(HTTP_HEADERS)
    if headers:
        h.update(headers)
    resp = requests.get(url, params=params, headers=h, timeout=timeout)
    if resp.status_code == 429:  # limite de uso: espera um pouco e tenta de novo uma vez
        time.sleep(2)
        resp = requests.get(url, params=params, headers=h, timeout=timeout)
    resp.raise_for_status()
    return resp.json()


def _cg_headers():
    key = os.getenv("COINGECKO_API_KEY", "").strip()
    return {"x-cg-demo-api-key": key} if key else None


def cmc_key():
    return os.getenv("CMC_API_KEY", "").strip()


def _cmc_get(path, params=None):
    return _get_json(
        "https://pro-api.coinmarketcap.com" + path,
        params=params,
        headers={"X-CMC_PRO_API_KEY": cmc_key()},
    )


def _num(v):
    try:
        f = float(v)
        return f if math.isfinite(f) else None
    except (TypeError, ValueError):
        return None


def _r(v, nd=2):
    v = _num(v)
    return None if v is None else round(v, nd)


# ─────────────────────────────────────────────────────────────
#  BUSCA DE ATIVOS E COTAÇÕES
# ─────────────────────────────────────────────────────────────

def search_assets(query):
    """Busca moedas pelo nome ou símbolo (CoinGecko, sem chave)."""
    q = (query or "").strip()
    if len(q) < 2:
        return []

    def fetch():
        data = _get_json("https://api.coingecko.com/api/v3/search", {"query": q}, _cg_headers())
        out = []
        for c in data.get("coins", [])[:12]:
            out.append({
                "id": c.get("id"),
                "simbolo": (c.get("symbol") or "").upper(),
                "nome": c.get("name"),
                "rank": c.get("market_cap_rank"),
                "imagem": c.get("thumb"),
            })
        return out

    return cached(("search", q.lower()), 3600, fetch)


def _quotes_coingecko(ids):
    data = _get_json(
        "https://api.coingecko.com/api/v3/coins/markets",
        {
            "vs_currency": "usd",
            "ids": ",".join(ids),
            "price_change_percentage": "24h,7d,30d",
            "per_page": 250,
        },
        _cg_headers(),
    )
    out = {}
    for c in data:
        out[c["id"]] = {
            "preco": _num(c.get("current_price")),
            "var_24h": _num(c.get("price_change_percentage_24h_in_currency")),
            "var_7d": _num(c.get("price_change_percentage_7d_in_currency")),
            "var_30d": _num(c.get("price_change_percentage_30d_in_currency")),
            "market_cap": _num(c.get("market_cap")),
            "volume_24h": _num(c.get("total_volume")),
            "rank": c.get("market_cap_rank"),
            "ath": _num(c.get("ath")),
            "ath_var": _num(c.get("ath_change_percentage")),
            "imagem": c.get("image"),
            "fonte": "CoinGecko",
        }
    return out


def _quotes_cmc(assets):
    symbols = sorted({a["simbolo"].upper() for a in assets if a.get("simbolo")})
    if not symbols:
        return {}
    data = _cmc_get("/v2/cryptocurrency/quotes/latest", {"symbol": ",".join(symbols), "convert": "USD"})
    by_symbol = {}
    for sym, entries in (data.get("data") or {}).items():
        if isinstance(entries, dict):
            entries = [entries]
        ranked = [e for e in entries if e.get("cmc_rank")] or entries
        if not ranked:
            continue
        best = min(ranked, key=lambda e: e.get("cmc_rank") or 10 ** 9)
        q = (best.get("quote") or {}).get("USD") or {}
        by_symbol[sym.upper()] = {
            "preco": _num(q.get("price")),
            "var_24h": _num(q.get("percent_change_24h")),
            "var_7d": _num(q.get("percent_change_7d")),
            "var_30d": _num(q.get("percent_change_30d")),
            "market_cap": _num(q.get("market_cap")),
            "volume_24h": _num(q.get("volume_24h")),
            "rank": best.get("cmc_rank"),
            "fonte": "CoinMarketCap",
        }
    out = {}
    for a in assets:
        q = by_symbol.get((a.get("simbolo") or "").upper())
        if q:
            out[a["id"]] = q
    return out


def get_quotes(assets):
    """
    Cotações atuais. assets = [{"id": coingecko_id, "simbolo": "BTC"}, ...]
    Devolve {coingecko_id: {...}}. Tenta CMC (se houver chave) e completa com CoinGecko.
    """
    assets = [a for a in assets if a.get("id")]
    if not assets:
        return {}
    key = ("quotes", tuple(sorted(a["id"] for a in assets)), bool(cmc_key()))

    def fetch():
        out = {}
        if cmc_key():
            try:
                out.update(_quotes_cmc(assets))
            except Exception as e:  # noqa: BLE001
                logger.warning(f"CMC cotações falhou, usando CoinGecko: {e}")
        missing = [a["id"] for a in assets if a["id"] not in out]
        if missing:
            try:
                cg = _quotes_coingecko(missing)
                out.update(cg)
            except Exception as e:  # noqa: BLE001
                logger.warning(f"CoinGecko cotações falhou: {e}")
        # Completa campos que a CMC não traz (imagem, ATH) quando possível
        return out

    return cached(key, 60, fetch) or {}


def top_markets(limit=20):
    def fetch():
        data = _get_json(
            "https://api.coingecko.com/api/v3/coins/markets",
            {"vs_currency": "usd", "order": "market_cap_desc", "per_page": limit, "page": 1,
             "price_change_percentage": "24h,7d,30d"},
            _cg_headers(),
        )
        return [{
            "id": c["id"], "simbolo": c["symbol"].upper(), "nome": c["name"],
            "preco": _num(c.get("current_price")), "market_cap": _num(c.get("market_cap")),
            "var_24h": _num(c.get("price_change_percentage_24h_in_currency")),
            "var_7d": _num(c.get("price_change_percentage_7d_in_currency")),
            "var_30d": _num(c.get("price_change_percentage_30d_in_currency")),
            "ath_var": _num(c.get("ath_change_percentage")), "imagem": c.get("image"),
            "rank": c.get("market_cap_rank"),
        } for c in data]

    return cached(("top", limit), 120, fetch) or []


# ─────────────────────────────────────────────────────────────
#  VISÃO GERAL DO MERCADO
# ─────────────────────────────────────────────────────────────

def _fear_greed_alternative():
    data = _get_json("https://api.alternative.me/fng/", {"limit": 30}).get("data", [])
    hist = [{
        "data": datetime.fromtimestamp(int(d["timestamp"]), timezone.utc).strftime("%Y-%m-%d"),
        "valor": int(d["value"]),
        "classe": d.get("value_classification"),
    } for d in data]
    hist.reverse()
    atual = hist[-1] if hist else None
    return {"valor": atual["valor"] if atual else None, "classe": atual["classe"] if atual else None,
            "historico": hist, "fonte": "alternative.me"}


def _fear_greed_cmc():
    latest = _cmc_get("/v3/fear-and-greed/latest").get("data") or {}
    hist = []
    try:
        raw = _cmc_get("/v3/fear-and-greed/historical", {"limit": 30}).get("data") or []
        for d in raw:
            ts = d.get("timestamp")
            dia = datetime.fromtimestamp(int(ts), timezone.utc).strftime("%Y-%m-%d") if str(ts).isdigit() \
                else str(ts)[:10]
            hist.append({"data": dia, "valor": int(d.get("value")), "classe": d.get("value_classification")})
        hist.sort(key=lambda x: x["data"])
    except Exception as e:  # noqa: BLE001
        logger.info(f"Histórico F&G CMC indisponível: {e}")
    return {"valor": int(latest.get("value")), "classe": latest.get("value_classification"),
            "historico": hist, "fonte": "CoinMarketCap"}


def classify_fear_greed(v):
    if v is None:
        return "Sem dado"
    if v < 25:
        return "Medo extremo"
    if v < 45:
        return "Medo"
    if v <= 55:
        return "Neutro"
    if v <= 75:
        return "Ganância"
    return "Ganância extrema"


def get_fear_greed():
    def fetch():
        if cmc_key():
            try:
                return _fear_greed_cmc()
            except Exception as e:  # noqa: BLE001
                logger.warning(f"F&G CMC falhou, usando alternative.me: {e}")
        try:
            return _fear_greed_alternative()
        except Exception as e:  # noqa: BLE001
            logger.warning(f"F&G alternative.me falhou: {e}")
            return {"valor": None, "classe": None, "historico": [], "fonte": None}

    fg = cached(("fng", bool(cmc_key())), 600, fetch)
    fg = dict(fg)
    fg["classe_pt"] = classify_fear_greed(fg.get("valor"))
    return fg


def _global_cmc():
    d = _cmc_get("/v1/global-metrics/quotes/latest").get("data") or {}
    q = (d.get("quote") or {}).get("USD") or {}
    total = _num(q.get("total_market_cap"))
    stable = _num(q.get("stablecoin_market_cap")) or _num(d.get("stablecoin_market_cap"))
    return {
        "market_cap_total": total,
        "volume_24h": _num(q.get("total_volume_24h")),
        "var_market_cap_24h": _num(q.get("total_market_cap_yesterday_percentage_change")),
        "dominancia_btc": _num(d.get("btc_dominance")),
        "dominancia_eth": _num(d.get("eth_dominance")),
        "dominancia_stablecoins": (stable / total * 100) if stable and total else None,
        "fonte": "CoinMarketCap",
    }


def _global_coingecko():
    d = _get_json("https://api.coingecko.com/api/v3/global", headers=_cg_headers()).get("data") or {}
    pct = d.get("market_cap_percentage") or {}
    stable = sum(v for k, v in pct.items() if k.upper() in STABLECOINS)
    return {
        "market_cap_total": _num((d.get("total_market_cap") or {}).get("usd")),
        "volume_24h": _num((d.get("total_volume") or {}).get("usd")),
        "var_market_cap_24h": _num(d.get("market_cap_change_percentage_24h_usd")),
        "dominancia_btc": _num(pct.get("btc")),
        "dominancia_eth": _num(pct.get("eth")),
        "dominancia_stablecoins": stable or None,
        "fonte": "CoinGecko",
    }


def get_usd_brl():
    def fetch():
        try:
            d = _get_json("https://api.frankfurter.dev/v1/latest", {"from": "USD", "to": "BRL"})
            v = _num((d.get("rates") or {}).get("BRL"))
            if v:
                return {"valor": v, "fonte": "Frankfurter (BCE)", "data": d.get("date")}
        except Exception as e:  # noqa: BLE001
            logger.warning(f"Frankfurter falhou: {e}")
        try:
            d = _get_json("https://api.coingecko.com/api/v3/simple/price",
                          {"ids": "tether", "vs_currencies": "brl"}, _cg_headers())
            v = _num(d.get("tether", {}).get("brl"))
            if v:
                return {"valor": v, "fonte": "CoinGecko (USDT/BRL)", "data": None}
        except Exception as e:  # noqa: BLE001
            logger.warning(f"Câmbio CoinGecko falhou: {e}")
        return None

    return cached("usdbrl", 1800, fetch) or {"valor": None, "fonte": None, "data": None}


def get_market_overview():
    def fetch():
        g = None
        if cmc_key():
            try:
                g = _global_cmc()
            except Exception as e:  # noqa: BLE001
                logger.warning(f"Global CMC falhou, usando CoinGecko: {e}")
        if g is None:
            try:
                g = _global_coingecko()
            except Exception as e:  # noqa: BLE001
                logger.warning(f"Global CoinGecko falhou: {e}")
                g = {"fonte": None}
        return g

    g = dict(cached(("global", bool(cmc_key())), 120, fetch))
    g["fear_greed"] = get_fear_greed()
    g["usd_brl"] = get_usd_brl()
    g["leitura"] = market_reading(g)
    g["atualizado_em"] = datetime.now(timezone.utc).isoformat()
    g["cmc_ativa"] = bool(cmc_key())
    return g


def market_reading(g):
    """Frases curtas que explicam o que os números de mercado indicam."""
    out = []
    fg = (g.get("fear_greed") or {}).get("valor")
    if fg is not None:
        if fg < 25:
            out.append(f"Fear & Greed em {fg}: medo extremo. Historicamente perto de fundos, mas pode durar semanas.")
        elif fg > 75:
            out.append(f"Fear & Greed em {fg}: ganância extrema. Mercado eufórico, risco de correção maior.")
        else:
            out.append(f"Fear & Greed em {fg}: sentimento {classify_fear_greed(fg).lower()}.")
    dom = g.get("dominancia_btc")
    if dom is not None:
        if dom >= 55:
            out.append(f"Dominância do BTC alta ({dom:.1f}%): dinheiro concentrado no Bitcoin, altcoins tendem a sofrer mais.")
        elif dom <= 45:
            out.append(f"Dominância do BTC baixa ({dom:.1f}%): ambiente mais favorável a altcoins ('altseason').")
        else:
            out.append(f"Dominância do BTC em {dom:.1f}%: equilíbrio entre BTC e altcoins.")
    st = g.get("dominancia_stablecoins")
    if st is not None and st >= 10:
        out.append(f"Stablecoins somam {st:.1f}% do mercado: há capital parado em 'dólar digital', que pode voltar às compras.")
    return out


# ─────────────────────────────────────────────────────────────
#  HISTÓRICO DE PREÇOS
# ─────────────────────────────────────────────────────────────

def _kraken_pairs():
    def fetch():
        d = _get_json("https://api.kraken.com/0/public/AssetPairs")
        out = {}
        for key, p in (d.get("result") or {}).items():
            ws = p.get("wsname") or ""
            if ws.endswith("/USD") and ".d" not in key:
                out[ws.split("/")[0].upper()] = p.get("altname") or key
        return out

    return cached("kraken_pairs", 86400, fetch) or {}


def _kraken_ohlc(pair, interval):
    d = _get_json("https://api.kraken.com/0/public/OHLC", {"pair": pair, "interval": interval})
    if d.get("error"):
        raise RuntimeError(", ".join(d["error"]))
    res = d.get("result") or {}
    rows = next(v for k, v in res.items() if k != "last")
    df = pd.DataFrame(rows, columns=["t", "o", "h", "l", "c", "vwap", "v", "n"])
    df["t"] = pd.to_datetime(df["t"].astype(int), unit="s", utc=True)
    for col in ["o", "h", "l", "c", "v"]:
        df[col] = df[col].astype(float)
    return df[["t", "o", "h", "l", "c", "v"]].set_index("t")


def _coingecko_daily(cg_id):
    d = _get_json(f"https://api.coingecko.com/api/v3/coins/{cg_id}/market_chart",
                  {"vs_currency": "usd", "days": 365, "interval": "daily"}, _cg_headers())
    prices = d.get("prices") or []
    vols = {int(v[0]): v[1] for v in d.get("total_volumes") or []}
    df = pd.DataFrame([{
        "t": pd.to_datetime(int(p[0]), unit="ms", utc=True).normalize(),
        "c": float(p[1]),
        "v": float(vols.get(int(p[0]), 0.0)),
    } for p in prices])
    if df.empty:
        return df
    df = df.groupby("t").last()
    df["o"] = df["c"].shift(1).fillna(df["c"])
    df["h"] = df[["o", "c"]].max(axis=1)
    df["l"] = df[["o", "c"]].min(axis=1)
    return df[["o", "h", "l", "c", "v"]]


def _to_weekly(daily):
    w = daily.resample("W-MON", label="left", closed="left").agg(
        {"o": "first", "h": "max", "l": "min", "c": "last", "v": "sum"})
    return w.dropna()


def get_history(simbolo, cg_id):
    """Histórico diário e semanal. Kraken (com máxima/mínima reais) ou CoinGecko (só fechamentos)."""
    sym = (simbolo or "").upper()

    def fetch():
        pair = _kraken_pairs().get(KRAKEN_ALIASES.get(sym, sym))
        if pair:
            try:
                daily = _kraken_ohlc(pair, 1440)
                weekly = _kraken_ohlc(pair, 10080)
                return {"diario": daily, "semanal": weekly, "fonte": f"Kraken ({pair})", "ohlc_real": True}
            except Exception as e:  # noqa: BLE001
                logger.warning(f"Kraken {pair} falhou, usando CoinGecko: {e}")
        if not cg_id:
            return None
        try:
            daily = _coingecko_daily(cg_id)
        except Exception as e:  # noqa: BLE001
            logger.warning(f"Histórico CoinGecko {cg_id} indisponível: {e}")
            return None
        if daily.empty:
            return None
        return {"diario": daily, "semanal": _to_weekly(daily), "fonte": "CoinGecko (365 dias)", "ohlc_real": False}

    return cached(("hist", sym, cg_id), 900, fetch)


# ─────────────────────────────────────────────────────────────
#  INDICADORES
# ─────────────────────────────────────────────────────────────

def sma(s, n):
    return s.rolling(n).mean()


def ema(s, n):
    return s.ewm(span=n, adjust=False).mean()


def rsi(close, n=14):
    """RSI de Wilder (média RMA iniciada pela média simples), como no TradingView."""
    c = pd.Series(close, dtype=float).reset_index(drop=True)
    delta = c.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    out = pd.Series(np.nan, index=c.index)
    if len(c) <= n:
        return pd.Series(out.values, index=getattr(close, "index", None))
    avg_g = gain.iloc[1:n + 1].mean()
    avg_l = loss.iloc[1:n + 1].mean()
    out.iloc[n] = 100.0 if avg_l == 0 else 100 - 100 / (1 + avg_g / avg_l)
    for i in range(n + 1, len(c)):
        avg_g = (avg_g * (n - 1) + gain.iloc[i]) / n
        avg_l = (avg_l * (n - 1) + loss.iloc[i]) / n
        out.iloc[i] = 100.0 if avg_l == 0 else 100 - 100 / (1 + avg_g / avg_l)
    return pd.Series(out.values, index=getattr(close, "index", None))


def bollinger(close, n=20, k=2.0):
    mid = close.rolling(n).mean()
    sd = close.rolling(n).std(ddof=0)
    upper = mid + k * sd
    lower = mid - k * sd
    pct_b = (close - lower) / (upper - lower)
    width = (upper - lower) / mid
    return mid, upper, lower, pct_b, width


def macd(close, fast=12, slow=26, signal=9):
    line = ema(close, fast) - ema(close, slow)
    sig = ema(line, signal)
    return line, sig, line - sig


def atr(df, n=14):
    prev = df["c"].shift(1)
    tr = pd.concat([df["h"] - df["l"], (df["h"] - prev).abs(), (df["l"] - prev).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False).mean()


def find_pivots(df, left=5, right=5):
    """Topos e fundos locais: máxima/mínima maior que as `left` velas antes e `right` depois."""
    highs, lows = df["h"].values, df["l"].values
    idx = df.index
    out = []
    for i in range(left, len(df) - right):
        if highs[i] == highs[i - left:i + right + 1].max():
            out.append({"tipo": "topo", "data": idx[i], "preco": float(highs[i])})
        if lows[i] == lows[i - left:i + right + 1].min():
            out.append({"tipo": "fundo", "data": idx[i], "preco": float(lows[i])})
    return out


def fibonacci(df, lookback):
    """
    Retração de Fibonacci entre a máxima e a mínima do período.
    Se a máxima veio depois da mínima, o movimento foi de alta (níveis medidos a partir do topo).
    Se a mínima veio depois, o movimento foi de queda (níveis medidos a partir do fundo).
    """
    w = df.tail(lookback)
    if len(w) < 10:
        return None
    hi_t, lo_t = w["h"].idxmax(), w["l"].idxmin()
    hi, lo = float(w["h"].max()), float(w["l"].min())
    if hi <= lo:
        return None
    alta = hi_t > lo_t
    niveis = []
    for f in FIB_RATIOS:
        preco = hi - (hi - lo) * f if alta else lo + (hi - lo) * f
        niveis.append({"razao": f, "rotulo": f"{f * 100:.1f}%", "preco": round(preco, 8)})
    return {
        "direcao": "alta" if alta else "queda",
        "maxima": hi, "data_maxima": hi_t.strftime("%Y-%m-%d"),
        "minima": lo, "data_minima": lo_t.strftime("%Y-%m-%d"),
        "niveis": niveis,
    }


def build_levels(daily, weekly, price, extra):
    """
    Junta candidatos a suporte/resistência (topos e fundos diários e semanais,
    médias longas e Fibonacci) e agrupa os próximos em faixas.
    Cada faixa recebe uma força (soma dos pesos) e a lista de motivos.
    """
    cands = []
    year_ago = daily.index[-1] - pd.Timedelta(days=400)
    for p in find_pivots(daily, 5, 5):
        if p["data"] >= year_ago:
            label = "Topo" if p["tipo"] == "topo" else "Fundo"
            cands.append((p["preco"], 1.0, f"{label} diário {p['data'].strftime('%d/%m/%Y')}"))
    four_years = weekly.index[-1] - pd.Timedelta(days=365 * 6)
    for p in find_pivots(weekly, 3, 3):
        if p["data"] >= four_years:
            label = "Topo" if p["tipo"] == "topo" else "Fundo"
            cands.append((p["preco"], 2.0, f"{label} semanal {p['data'].strftime('%m/%Y')}"))
    for preco, peso, motivo in extra:
        if preco:
            cands.append((float(preco), peso, motivo))
    cands = [c for c in cands if c[0] > 0 and 0.25 * price < c[0] < 4 * price]
    if not cands:
        return [], []
    cands.sort(key=lambda c: c[0])

    clusters, cur = [], [cands[0]]
    for c in cands[1:]:
        center = np.average([x[0] for x in cur], weights=[x[1] for x in cur])
        if abs(c[0] - center) / center <= 0.02:
            cur.append(c)
        else:
            clusters.append(cur)
            cur = [c]
    clusters.append(cur)

    zonas = []
    for cl in clusters:
        precos = [x[0] for x in cl]
        pesos = [x[1] for x in cl]
        forca = sum(pesos)
        motivos = []
        for x in sorted(cl, key=lambda x: -x[1]):
            if x[2] not in motivos:
                motivos.append(x[2])
        zonas.append({
            "centro": float(np.average(precos, weights=pesos)),
            "de": float(min(precos)), "ate": float(max(precos)),
            "forca": round(forca, 1),
            "motivos": motivos[:5],
        })

    sup = sorted([z for z in zonas if z["centro"] < price * 0.995 and z["forca"] >= 1.5],
                 key=lambda z: -z["centro"])[:4]
    res = sorted([z for z in zonas if z["centro"] > price * 1.005 and z["forca"] >= 1.5],
                 key=lambda z: z["centro"])[:4]
    for i, z in enumerate(sup, 1):
        z["nome"] = f"S{i}"
        z["distancia_pct"] = round((z["centro"] / price - 1) * 100, 1)
    for i, z in enumerate(res, 1):
        z["nome"] = f"R{i}"
        z["distancia_pct"] = round((z["centro"] / price - 1) * 100, 1)
    return sup, res


# Freio da elasticidade: ajustado com dados até 2021 (BTC, ETH, SOL, XRP, DOT) e conferido de 2022 em diante.
ELASTICIDADE_LIMIAR = 0.30   # só age com o preço a mais de ~30% (em log) da média de 200 dias
ELASTICIDADE_PESO = 0.40
ELASTICIDADE_TAU = 180       # dias


def projections(close, price, score=None, suportes=None, resistencias=None):
    """
    Projeção realista: mediana + faixas de 50% e 80%.
    - Volatilidade: a maior entre últimos 90 dias e último ano.
    - Calibração: compara quanto o preço DE FATO andou em 30 dias com o que a
      volatilidade previa, e alarga mais 15% (folga medida no teste histórico).
    - Rumo: impulso dos últimos 180 dias com peso de 1/4 (limite ±60%/ano)
      + sinal atual (técnico, notícias, medo/ganância) até ±15%/ano.
    - Elasticidade: com o preço muito longe da média de 200 dias, o rumo é freado
      (o preço costuma andar menos do que o impulso sugere). Ajuste até 2021, teste 2022+:
      não piorou em nenhum grupo e corrigiu o exagero nos extremos.
    Teste histórico (BTC, ETH, SOL, DOT, XRP, 2 anos, só com o que se sabia no dia):
    o preço ficou na faixa de 80% em 79% dos casos em 30 dias e 91% em 90 dias.
    A tendência longa de 4 anos e o ciclo do halving foram testados e não melhoraram
    de forma consistente: ficaram de fora da conta (o ciclo aparece só como informação).
    """
    lr = np.log(close / close.shift(1)).dropna()
    if len(lr) < 200:
        return None
    sigma = max(float(lr.tail(90).std()), float(lr.tail(365).std()))

    r30 = np.log(close.shift(-30) / close).dropna()
    vol_prev = lr.rolling(90).std().reindex(r30.index)
    z = (r30 / (vol_prev * math.sqrt(30))).replace([np.inf, -np.inf], np.nan).dropna()
    calib = 1.15 * (float(np.clip(np.quantile(np.abs(z), 0.8) / 1.2816, 0.8, 2.0)) if len(z) >= 60 else 1.2)

    impulso_180 = math.log(float(close.iloc[-1]) / float(close.iloc[-181]))  # log-retorno de 180 dias
    mu_imp = float(np.clip(0.25 * impulso_180 * 365 / 180, -0.6, 0.6))
    mu_sinal = 0.15 * (score or 0) / 100
    mu = mu_imp + mu_sinal  # log-retorno anual esperado

    media200 = float(close.tail(200).mean())
    z200 = math.log(price / media200)
    excesso = math.copysign(max(abs(z200) - ELASTICIDADE_LIMIAR, 0.0), z200)

    def log_med(d):
        return mu * d / 365 - ELASTICIDADE_PESO * excesso * (1 - math.exp(-d / ELASTICIDADE_TAU))

    def ponto(d):
        lm = log_med(d)
        med = price * math.exp(lm)
        s = sigma * math.sqrt(d) * calib
        return {"dias": d, "mediana": med,
                "min_50": med * math.exp(-0.6745 * s), "max_50": med * math.exp(0.6745 * s),
                "min_80": med * math.exp(-1.2816 * s), "max_80": med * math.exp(1.2816 * s),
                "prob_alta": round(100 * 0.5 * (1 + math.erf(lm / (s * math.sqrt(2)))))}

    caminhos = _simular(lr, mu, calib, sigma, [log_med(d) for d in range(1, 181)])
    return {
        "cenarios": _cenarios(caminhos, price),
        "proximo_nivel": proximo_nivel(caminhos, price, suportes, resistencias),
        "volatilidade_anual_pct": round(sigma * math.sqrt(365) * 100, 1),
        "calibracao": round(calib, 2),
        "impulso_6m_pct": round((math.exp(impulso_180) - 1) * 100, 1),
        "impulso_anual_pct": round((math.exp(mu_imp) - 1) * 100, 1),
        "sinal_anual_pct": round((math.exp(mu_sinal) - 1) * 100, 1),
        "esperado_anual_pct": round((math.exp(mu) - 1) * 100, 1),
        "elasticidade": {"distancia_media200_pct": round((math.exp(z200) - 1) * 100, 1),
                         "ativa": excesso != 0,
                         "efeito_6m_pct": round((math.exp(log_med(180) - mu * 180 / 365) - 1) * 100, 1)},
        "teste": {"faixa80_30d": 79, "faixa80_90d": 91, "moedas": "BTC, ETH, SOL, DOT, XRP", "anos": 2},
        "faixas": [ponto(d) for d in (7, 30, 90, 180, 365)],
        "linha": [ponto(d) for d in range(1, 181)],
    }


def _simular(lr, mu, calib, sigma, mediana_log, n=1000, bloco=10):
    """
    Caminhos possíveis com as oscilações reais da moeda. Cada caminho emenda trechos de 10 dias
    tirados do histórico da própria moeda (sorteio em blocos: mantém os dias agitados juntos,
    como no mercado de verdade), com a volatilidade diária real (sigma). A folga extra das faixas
    (calibração) vem de o rumo mudar: cada caminho recebe um rumo próprio sorteado, de modo que
    o espalhamento em 6 meses bate com as faixas. Por fim, o "meio" dos caminhos é alinhado, dia a
    dia, com a mediana da projeção (cripto tem quedas raras e fortes, que puxam a média para baixo
    da mediana). O sorteio é fixo para o mesmo histórico: o desenho não muda a cada recarga.
    Devolve log(preço/preço_hoje) de cada caminho em cada dia (n x dias), ou None.
    """
    dias = len(mediana_log)
    hist = lr.tail(730).to_numpy()
    if len(hist) < 2 * bloco:
        return None
    desvio = float(hist.std())
    if not desvio > 0:
        return None
    base = (hist - hist.mean()) / desvio * sigma + mu / 365
    semente = int(abs(round(float(lr.sum()) * 1e6))) % (2 ** 32)
    rng = np.random.default_rng(semente)
    nb = -(-dias // bloco)
    inicios = rng.integers(0, len(base) - bloco + 1, size=(n, nb))
    passos = base[inicios[..., None] + np.arange(bloco)].reshape(n, nb * bloco)[:, :dias]
    s_rumo = sigma * math.sqrt(max(calib ** 2 - 1, 0) / dias)  # variância total = (sigma*calib)^2 * dias
    passos = passos + rng.normal(0, s_rumo, size=(n, 1))
    log_cam = np.cumsum(passos, axis=1)
    return log_cam + np.asarray(mediana_log) - np.median(log_cam, axis=0)


def _cenarios(log_cam, price):
    """3 caminhos típicos: os que terminam no percentil 20 (pessimista), 50 (central) e 80
    (otimista) e mais o acompanham ao longo dos 6 meses."""
    if log_cam is None:
        return None
    dias = log_cam.shape[1]
    marcos = np.arange(29, dias, 30)  # dias 30, 60, ..., 180
    saida = []
    for nome, q in (("pessimista", 20), ("central", 50), ("otimista", 80)):
        alvo = np.percentile(log_cam[:, marcos], q, axis=0)
        perto_do_fim = np.argsort(np.abs(log_cam[:, -1] - alvo[-1]))[:15]
        erro = ((log_cam[perto_do_fim][:, marcos[:-1]] - alvo[:-1]) ** 2).sum(axis=1)
        i = int(perto_do_fim[np.argmin(erro)])
        # inclinação mínima (poucos %) para terminar exatamente no percentil
        valores = price * np.exp(log_cam[i] + (alvo[-1] - log_cam[i, -1]) * np.arange(1, dias + 1) / dias)
        saida.append({"nome": nome, "percentil": q,
                      "pontos": [{"dias": d + 1, "preco": float(v)} for d, v in enumerate(valores)]})
    return saida


def primeiro_toque(log_cam, sobe, desce):
    """Fração dos caminhos que tocam primeiro +sobe ou -desce (em log), e dias até o toque."""
    dias = log_cam.shape[1]
    acima, abaixo = log_cam >= sobe, log_cam <= -desce
    t_up = np.where(acima.any(axis=1), acima.argmax(axis=1), dias)
    t_dn = np.where(abaixo.any(axis=1), abaixo.argmax(axis=1), dias)
    up_primeiro, dn_primeiro = t_up < t_dn, t_dn < t_up
    return {"p_sobe": float(up_primeiro.mean()), "p_desce": float(dn_primeiro.mean()),
            "dias_sobe": float(np.median(t_up[up_primeiro]) + 1) if up_primeiro.any() else None,
            "dias_desce": float(np.median(t_dn[dn_primeiro]) + 1) if dn_primeiro.any() else None}


def proximo_nivel(log_cam, price, suportes, resistencias):
    """Qual nível o preço deve tocar primeiro (fechamento diário), S1 ou R1, nos próximos 6 meses."""
    if log_cam is None or not suportes or not resistencias:
        return None
    s1, r1 = suportes[0], resistencias[0]
    t = primeiro_toque(log_cam, math.log(r1["centro"] / price), math.log(price / s1["centro"]))
    resist = {"nome": r1["nome"], "preco": r1["centro"], "distancia_pct": r1["distancia_pct"],
              "prob_pct": round(100 * t["p_sobe"]), "dias": t["dias_sobe"]}
    suporte = {"nome": s1["nome"], "preco": s1["centro"], "distancia_pct": s1["distancia_pct"],
               "prob_pct": round(100 * t["p_desce"]), "dias": t["dias_desce"]}
    mais = resist if t["p_sobe"] >= t["p_desce"] else suporte
    return {"resistencia": resist, "suporte": suporte,
            "nenhum_pct": max(0, 100 - resist["prob_pct"] - suporte["prob_pct"]),
            "mais_provavel": mais["nome"], "prazo_dias": log_cam.shape[1]}


# ─────────────────────────────────────────────────────────────
#  CICLO DO HALVING (só informação: não entra na projeção)
# ─────────────────────────────────────────────────────────────

HALVINGS_BTC = ["2012-11-28", "2016-07-09", "2020-05-11", "2024-04-20"]


def _btc_historico_longo():
    """Fechamentos diários do BTC desde 2014 (Yahoo Finance), guardados por 1 dia."""
    def fetch():
        try:
            import yfinance as yf
            s = yf.Ticker("BTC-USD").history(period="max", interval="1d", auto_adjust=True)["Close"].dropna()
            s.index = pd.to_datetime(s.index).tz_localize(None).normalize()
            return s[s > 0] if len(s) > 1000 else None
        except Exception as e:  # noqa: BLE001
            logger.warning("Histórico longo do BTC indisponível: %s", e)
            return None
    return cached("btc_historico_longo", 86400, fetch)


def ciclo_btc(hoje=None, historico=None):
    """Em que ponto do ciclo de 4 anos o BTC está e o que fez nos ciclos anteriores no mesmo ponto."""
    hist = historico if historico is not None else _btc_historico_longo()
    if hist is None or not len(hist):
        return None
    hoje = pd.Timestamp(hoje or hist.index[-1]).normalize()
    halvings = [pd.Timestamp(h) for h in HALVINGS_BTC if pd.Timestamp(h) <= hoje]
    if not halvings:
        return None
    fase = (hoje - halvings[-1]).days
    anteriores = []
    for hv in halvings[:-1]:
        a = hv + pd.Timedelta(days=fase)
        if a < hist.index[0]:
            continue
        linha = {"halving": hv.strftime("%Y-%m-%d"), "data": a.strftime("%Y-%m-%d"), "preco": float(hist.asof(a))}
        for h in (90, 180):
            b = a + pd.Timedelta(days=h)
            linha[f"var_{h}d_pct"] = round((float(hist.asof(b)) / linha["preco"] - 1) * 100) if b <= hist.index[-1] else None
        anteriores.append(linha)
    ciclo_ant = [a for a in anteriores if a["var_180d_pct"] is not None]
    return {"dias_desde_halving": fase, "ultimo_halving": halvings[-1].strftime("%Y-%m-%d"),
            "proximo_halving_aprox": (halvings[-1] + pd.Timedelta(days=1458)).strftime("%Y-%m"),
            "anteriores": anteriores,
            "subiram_6m": sum(1 for a in ciclo_ant if a["var_180d_pct"] > 0), "total": len(ciclo_ant),
            "teste": "No teste histórico, somar o ciclo à projeção melhorou só 1,7% e acertou em 2 de 5 anos. "
                     "Por isso ele aparece aqui como referência e não entra na conta da projeção."}


# ─────────────────────────────────────────────────────────────
#  NOTÍCIAS
# ─────────────────────────────────────────────────────────────

NEWS_FEEDS = [
    ("CoinDesk", "https://www.coindesk.com/arc/outboundfeeds/rss/"),
    ("Cointelegraph", "https://cointelegraph.com/rss"),
    ("Decrypt", "https://decrypt.co/feed"),
    ("The Block", "https://www.theblock.co/rss.xml"),
    ("CryptoSlate", "https://cryptoslate.com/feed/"),
    ("Bitcoin Magazine", "https://bitcoinmagazine.com/feed"),
    ("Livecoins", "https://livecoins.com.br/feed/"),
]

# Termo -> peso. Termos com * casam com o início da palavra (ex.: liquidat* = liquidation, liquidated).
POSITIVE_TERMS = {
    "approval": 2, "approved": 2, "approves": 2, "inflow*": 1.5, "rally*": 1.5, "surge*": 1.5,
    "soar*": 1.5, "record high": 2, "all-time high": 2, "bullish": 1.5, "adoption": 1,
    "partnership": 1, "rate cut*": 2, "cuts rates": 2, "accumulat*": 1, "rebound*": 1.2,
    "recover*": 1, "gains": 0.8, "jump*": 1, "upgrade*": 0.8, "breakout": 1.2, "buyback": 1,
    "dispara": 1.5, "sobe": 1, "subiu": 1, "recorde": 1.5, "aprova*": 1.5, "valoriza*": 1.2,
    "alta de": 0.8, "otimismo": 1, "recupera*": 1, "corte de juros": 2,
}
NEGATIVE_TERMS = {
    "hack*": 2, "exploit*": 2, "breach": 1.5, "outflow*": 1.5, "crash*": 2, "plunge*": 2,
    "selloff": 1.5, "sell-off": 1.5, "liquidat*": 1.5, "bearish": 1.5, "lawsuit": 1.5, "sues": 1.5,
    "ban": 1.5, "bans": 1.5, "banned": 1.5, "fraud*": 2, "bankrupt*": 2, "rate hike*": 2,
    "fear*": 1, "panic*": 1.5, "slump*": 1.5, "drops": 1, "falls": 1, "tumble*": 1.5,
    "lowest": 1, "capitulat*": 1.5, "delist*": 1.5, "investigation": 1, "losses": 1,
    "queda": 1.2, "cai": 1, "caiu": 1, "despenca*": 2, "derrete": 1.5, "pânico": 1.5, "medo": 1,
    "golpe": 2, "proibi*": 1.5, "liquidaç*": 1.5, "prejuízo": 1, "alta de juros": 2,
}
IMPACT_TOPICS = {
    "Juros / Fed": ["fed", "fomc", "interest rate*", "powell", "rate hike*", "rate cut*", "juros", "copom"],
    "Inflação / Macro": ["cpi", "inflation", "inflação", "jobs report", "payroll*", "recession", "tariff*", "treasury yield*"],
    "ETF / Institucional": ["etf*", "blackrock", "ibit", "grayscale", "microstrategy", "strategy inc", "treasury compan*"],
    "Regulação": ["sec", "regulat*", "regula*", "lawsuit", "cftc", "mica", "stablecoin bill", "genius act", "clarity act"],
    "Segurança": ["hack*", "exploit*", "quantum", "breach", "vulnerab*", "quântic*"],
    "Liquidações / Alavancagem": ["liquidat*", "liquidaç*", "leverage", "open interest", "funding rate*"],
}
COIN_ALIASES = {
    "BTC": ["bitcoin", "btc"], "ETH": ["ethereum", "ether", "eth"], "SOL": ["solana"],
    "XRP": ["xrp", "ripple"], "BNB": ["bnb", "binance coin"], "DOGE": ["dogecoin", "doge"],
    "ADA": ["cardano"], "LINK": ["chainlink"], "TRX": ["tron"], "HYPE": ["hyperliquid"],
    "AVAX": ["avalanche", "avax"], "DOT": ["polkadot"], "LTC": ["litecoin"], "TON": ["toncoin"],
    "XMR": ["monero", "xmr"], "ZEC": ["zcash", "zec"], "SUI": ["sui network", "sui token"],
}


def _term_regex(term):
    t = re.escape(term.rstrip("*"))
    return re.compile(r"(?<![\w])" + t + (r"\w*" if term.endswith("*") else r"(?![\w])"), re.I)


_POS_RX = [(_term_regex(t), w) for t, w in POSITIVE_TERMS.items()]
_NEG_RX = [(_term_regex(t), w) for t, w in NEGATIVE_TERMS.items()]
_TOPIC_RX = {k: [_term_regex(t) for t in v] for k, v in IMPACT_TOPICS.items()}


def score_text(text):
    """Pontua um texto entre -1 (negativo) e +1 (positivo) por palavras-chave."""
    pos = sum(w for rx, w in _POS_RX if rx.search(text))
    neg = sum(w for rx, w in _NEG_RX if rx.search(text))
    if pos + neg == 0:
        return 0.0
    return round((pos - neg) / max(pos + neg, 2.0), 2)


def detect_topics(text):
    return [k for k, rxs in _TOPIC_RX.items() if any(rx.search(text) for rx in rxs)]


def detect_coins(text, extra_aliases=None):
    aliases = dict(COIN_ALIASES)
    for sym, names in (extra_aliases or {}).items():
        aliases.setdefault(sym, [])
        aliases[sym] = list({*aliases[sym], *names})
    found = []
    for sym, names in aliases.items():
        for n in names:
            if n and _term_regex(n).search(text):
                found.append(sym)
                break
    return found


def _parse_date(s):
    if not s:
        return None
    try:
        d = parsedate_to_datetime(s)
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except Exception:  # noqa: BLE001
        try:
            return datetime.fromisoformat(s.replace("Z", "+00:00"))
        except Exception:  # noqa: BLE001
            return None


def _fetch_feed(name, url):
    resp = requests.get(url, headers={"User-Agent": HTTP_HEADERS["User-Agent"]}, timeout=12)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.content, "xml")
    items = []
    for it in soup.find_all("item")[:25]:
        title = (it.title.get_text(strip=True) if it.title else "").strip()
        link = (it.link.get_text(strip=True) if it.link else "").strip()
        if not title or not link.startswith(("http://", "https://")):
            continue
        desc_raw = it.description.get_text() if it.description else ""
        desc = BeautifulSoup(desc_raw, "html.parser").get_text(" ", strip=True)[:280]
        pub = _parse_date(it.pubDate.get_text(strip=True) if it.pubDate else None)
        items.append({"fonte": name, "titulo": title, "link": link, "resumo": desc,
                      "data": pub.isoformat() if pub else None,
                      "idioma": "pt" if name == "Livecoins" else "en"})
    return items


def get_news(extra_aliases=None):
    """Notícias recentes classificadas por tom (alta/baixa/neutra), tema e moedas citadas."""

    def fetch():
        with ThreadPoolExecutor(max_workers=7) as ex:
            futs = {ex.submit(_fetch_feed, n, u): n for n, u in NEWS_FEEDS}
            raw, falhas = [], []
            for f, n in futs.items():
                try:
                    raw.extend(f.result())
                except Exception as e:  # noqa: BLE001
                    falhas.append(n)
                    logger.warning(f"Feed {n} falhou: {e}")
        return {"itens": raw, "falhas": falhas}

    data = cached("news_raw", 600, fetch) or {"itens": [], "falhas": []}
    seen, out = set(), []
    for n in data["itens"]:
        key = n["titulo"].lower()[:80]
        if key in seen:
            continue
        seen.add(key)
        text = f"{n['titulo']}. {n['resumo']}"
        s = score_text(text)
        topics = detect_topics(text)
        item = dict(n)
        item["score"] = s
        item["tom"] = "alta" if s > 0.2 else ("baixa" if s < -0.2 else "neutra")
        item["temas"] = topics
        item["alto_impacto"] = bool(topics)
        item["moedas"] = detect_coins(text, extra_aliases)
        out.append(item)
    out.sort(key=lambda x: x["data"] or "", reverse=True)
    return {"itens": out[:120], "falhas": data["falhas"], "fontes": [n for n, _ in NEWS_FEEDS]}


def news_sentiment(news_items, simbolo, hours=72):
    """Média do tom das notícias recentes sobre a moeda (ou do mercado em geral)."""
    now = datetime.now(timezone.utc)
    recent = []
    for n in news_items:
        d = _parse_date(n.get("data")) if n.get("data") else None
        if d and (now - d).total_seconds() <= hours * 3600:
            recent.append(n)
    coin = [n["score"] for n in recent if simbolo in n.get("moedas", [])]
    market = [n["score"] for n in recent if not n.get("moedas") or "BTC" in n.get("moedas", [])]
    m_avg = float(np.mean(market)) if market else 0.0
    if len(coin) >= 2:
        val = 0.7 * float(np.mean(coin)) + 0.3 * m_avg
    else:
        val = m_avg * 0.5 + (float(np.mean(coin)) * 0.5 if coin else 0.0)
    return {"valor": round(val, 2), "n_moeda": len(coin), "n_mercado": len(market)}


# ─────────────────────────────────────────────────────────────
#  SINAL (SCORE EXPLICADO)
# ─────────────────────────────────────────────────────────────

def _clip(x, lo=-1.0, hi=1.0):
    return max(lo, min(hi, x))


def _sign(a, b):
    if a is None or b is None:
        return None
    return 1.0 if a > b else -1.0


def compute_signal(ind, levels, fear_greed, news_score, dominancia_btc, simbolo):
    """
    Score de -100 (venda forte) a +100 (compra forte) a partir de fatores com peso fixo.
    Cada fator devolve um valor entre -1 e +1 e uma explicação em português.
    """
    fatores = []
    p = ind["preco"]

    # 1. Tendência de longo prazo
    partes = [x for x in (
        _sign(p, ind.get("sma200")), _sign(ind.get("sma50"), ind.get("sma200")), _sign(p, ind.get("sma200w"))
    ) if x is not None]
    if partes:
        v = sum(partes) / len(partes)
        txt = "Preço " + ("acima" if p > (ind.get("sma200") or 0) else "abaixo") + " da média de 200 dias"
        if ind.get("sma50") and ind.get("sma200"):
            txt += "; média de 50 " + ("acima" if ind["sma50"] > ind["sma200"] else "abaixo") + " da de 200 " + \
                   ("(cruz dourada)" if ind["sma50"] > ind["sma200"] else "(cruz da morte)")
        fatores.append({"fator": "Tendência longa", "grupo": "tendencia", "peso": 25, "valor": v, "explicacao": txt})

    # 2. Tendência curta (EMA21 + MACD)
    partes = [x for x in (_sign(p, ind.get("ema21")),
                          (1.0 if ind.get("macd_hist", 0) > 0 else -1.0) if ind.get("macd_hist") is not None else None)
              if x is not None]
    if partes:
        v = sum(partes) / len(partes)
        txt = ("Preço acima" if p > (ind.get("ema21") or 0) else "Preço abaixo") + " da média de 21 dias; MACD " + \
              ("positivo" if (ind.get("macd_hist") or 0) > 0 else "negativo")
        fatores.append({"fator": "Tendência curta", "grupo": "tendencia", "peso": 15, "valor": v, "explicacao": txt})

    # 3. RSI (leitura contrária: sobrevendido favorece compra, sobrecomprado favorece venda)
    r = ind.get("rsi")
    if r is not None:
        if r < 30:
            v = _clip((30 - r) / 20 + 0.5)
            txt = f"RSI {r:.0f}: sobrevendido (caiu rápido demais), costuma haver repique"
        elif r > 70:
            v = -_clip((r - 70) / 20 + 0.5)
            txt = f"RSI {r:.0f}: sobrecomprado (subiu rápido demais), risco de correção"
        else:
            v = (50 - r) / 40
            txt = f"RSI {r:.0f}: zona neutra"
        rw = ind.get("rsi_semanal")
        if rw is not None and (rw < 30 or rw > 70):
            v = _clip(v + (0.3 if rw < 30 else -0.3))
            txt += f"; RSI semanal {rw:.0f} " + ("também sobrevendido" if rw < 30 else "também sobrecomprado")
        fatores.append({"fator": "RSI (momento)", "grupo": "momento", "peso": 15, "valor": v, "explicacao": txt})

    # 4. Bandas de Bollinger
    b = ind.get("bb_pct_b")
    if b is not None:
        if b < 0:
            v, txt = 1.0, "Preço abaixo da banda inferior: esticado para baixo"
        elif b < 0.2:
            v, txt = 0.5, "Preço perto da banda inferior"
        elif b > 1:
            v, txt = -1.0, "Preço acima da banda superior: esticado para cima"
        elif b > 0.8:
            v, txt = -0.5, "Preço perto da banda superior"
        else:
            v, txt = 0.0, "Preço no meio das bandas"
        fatores.append({"fator": "Bandas de Bollinger", "grupo": "momento", "peso": 10, "valor": v, "explicacao": txt})

    # 5. Fear & Greed (contrário)
    if fear_greed is not None:
        v = _clip((50 - fear_greed) / 50)
        fatores.append({"fator": "Fear & Greed", "grupo": "momento", "peso": 10, "valor": v,
                        "explicacao": f"Índice em {fear_greed} ({classify_fear_greed(fear_greed).lower()}); "
                                      "leitura contrária: medo favorece compra, euforia favorece venda"})

    # 6. Posição entre suporte e resistência (risco x retorno)
    sup, res = levels
    if sup and res:
        up = res[0]["centro"] - p
        down = p - sup[0]["centro"]
        rr = up / down if down > 0 else 3.0
        v = _clip((rr - 1) / 2)
        fatores.append({"fator": "Suporte x resistência", "grupo": "momento", "peso": 10, "valor": v,
                        "explicacao": f"Até R1: {up / p * 100:+.1f}% | até S1: {-down / p * 100:.1f}% "
                                      f"(retorno/risco {rr:.1f}x)"})

    # 7. Notícias
    if news_score is not None:
        v = _clip(news_score["valor"] * 1.5)
        fatores.append({"fator": "Notícias (72h)", "grupo": "momento", "peso": 10, "valor": v,
                        "explicacao": f"Tom médio {news_score['valor']:+.2f} em {news_score['n_moeda']} notícias da moeda "
                                      f"e {news_score['n_mercado']} do mercado (classificação por palavras-chave)"})

    # 8. Dominância do BTC (só altcoins)
    if dominancia_btc is not None and simbolo not in ("BTC",):
        if dominancia_btc >= 55:
            v, txt = -0.6, f"Dominância do BTC alta ({dominancia_btc:.1f}%): desfavorável às altcoins"
        elif dominancia_btc <= 45:
            v, txt = 0.6, f"Dominância do BTC baixa ({dominancia_btc:.1f}%): favorável às altcoins"
        else:
            v, txt = 0.0, f"Dominância do BTC neutra ({dominancia_btc:.1f}%)"
        fatores.append({"fator": "Dominância BTC", "grupo": "tendencia", "peso": 5, "valor": v, "explicacao": txt})

    if not fatores:
        return None

    def group_score(g):
        fs = [f for f in fatores if g is None or f["grupo"] == g]
        tw = sum(f["peso"] for f in fs)
        return round(100 * sum(f["peso"] * f["valor"] for f in fs) / tw) if tw else 0

    total = group_score(None)
    s_tend = group_score("tendencia")
    s_mom = group_score("momento")
    for f in fatores:
        f["valor"] = round(f["valor"], 2)
        f["contribuicao"] = round(f["peso"] * f["valor"], 1)

    if total >= 40:
        sinal, acao = "COMPRA FORTE", "comprar"
    elif total >= 15:
        sinal, acao = "COMPRA", "comprar"
    elif total > -15:
        sinal, acao = "NEUTRO", "manter"
    elif total > -40:
        sinal, acao = "VENDA", "reduzir"
    else:
        sinal, acao = "VENDA FORTE", "vender"

    concordam = (s_tend >= 0) == (s_mom >= 0)
    confianca = "alta" if concordam and abs(total) >= 30 else ("média" if concordam else "baixa")

    if s_tend <= -30 and s_mom >= 30:
        leitura = "Tendência de baixa, mas o preço está esticado para baixo: chance de repique. Compra só em parcelas, com stop."
    elif s_tend >= 30 and s_mom <= -30:
        leitura = "Tendência de alta, mas o preço está esticado para cima: bom momento para realizar parte do lucro."
    elif s_tend >= 30 and s_mom >= 0:
        leitura = "Tendência de alta confirmada pelo momento."
    elif s_tend <= -30 and s_mom <= 0:
        leitura = "Tendência de baixa confirmada pelo momento: cautela."
    else:
        leitura = "Sinais mistos, sem direção clara."

    return {"score": total, "score_tendencia": s_tend, "score_momento": s_mom, "sinal": sinal,
            "acao_base": acao, "confianca": confianca, "leitura": leitura, "fatores": fatores}


def trend_labels(ind):
    p = ind["preco"]

    def lab(a, b):
        if a is None or b is None:
            return "sem dado"
        return "alta" if a > b else "baixa"

    return {
        "curta": lab(p, ind.get("ema21")),
        "media": lab(p, ind.get("sma50")),
        "longa": lab(p, ind.get("sma200")),
    }


# ─────────────────────────────────────────────────────────────
#  ANÁLISE COMPLETA DE UM ATIVO
# ─────────────────────────────────────────────────────────────

def _series_points(s, nd=8):
    return [{"time": int(t.timestamp()), "value": round(float(v), nd)} for t, v in s.dropna().items()]


def analyze_asset(simbolo, cg_id, quote=None, market=None, news=None, include_series=False):
    simbolo = (simbolo or "").upper()
    if simbolo in STABLECOINS:
        return {"simbolo": simbolo, "id": cg_id, "estavel": True,
                "sinal": {"sinal": "ESTÁVEL", "score": 0, "leitura": "Stablecoin: acompanha o dólar, sem análise técnica."}}

    hist = get_history(simbolo, cg_id)
    if not hist:
        return {"simbolo": simbolo, "id": cg_id, "erro": "Sem histórico de preços disponível para esta moeda."}

    d, w = hist["diario"], hist["semanal"]
    c = d["c"]
    quote = dict(quote or {})
    price = quote.get("preco") or float(c.iloc[-1])
    if not quote.get("preco"):
        quote.update({"preco": price, "fonte": hist["fonte"]})
    for campo, dias in (("var_24h", 1), ("var_7d", 7), ("var_30d", 30)):
        if quote.get(campo) is None and len(c) > dias:
            quote[campo] = (price / float(c.iloc[-1 - dias]) - 1) * 100

    r_d = rsi(c)
    r_w = rsi(w["c"]) if len(w) > 15 else None
    mid, up, lo, pct_b, width = bollinger(c)
    m_line, m_sig, m_hist = macd(c)
    s20, s50, s200 = sma(c, 20), sma(c, 50), sma(c, 200)
    e21 = ema(c, 21)
    s200w = sma(w["c"], 200) if len(w) >= 200 else None
    s50w = sma(w["c"], 50) if len(w) >= 50 else None
    a = atr(d)

    def last(s):
        if s is None:
            return None
        s = s.dropna()
        return float(s.iloc[-1]) if len(s) else None

    ind = {
        "preco": price,
        "rsi": _r(last(r_d), 1), "rsi_semanal": _r(last(r_w), 1) if r_w is not None else None,
        "bb_superior": last(up), "bb_media": last(mid), "bb_inferior": last(lo),
        "bb_pct_b": _r(last(pct_b), 2), "bb_largura_pct": _r((last(width) or 0) * 100, 1),
        "macd": last(m_line), "macd_sinal": last(m_sig), "macd_hist": last(m_hist),
        "sma20": last(s20), "sma50": last(s50), "sma200": last(s200), "ema21": last(e21),
        "sma50w": last(s50w), "sma200w": last(s200w),
        "atr": last(a), "atr_pct": _r((last(a) or 0) / price * 100, 2),
    }
    # Bollinger: posição atual medida com o preço de agora
    if ind["bb_superior"] and ind["bb_inferior"] and ind["bb_superior"] > ind["bb_inferior"]:
        ind["bb_pct_b"] = round((price - ind["bb_inferior"]) / (ind["bb_superior"] - ind["bb_inferior"]), 2)

    fib_ciclo = fibonacci(w, 208)
    fib_recente = fibonacci(d, 90)

    extra = []
    for nome, val, peso in (("Média 200 dias", ind["sma200"], 1.5), ("Média 50 dias", ind["sma50"], 1.0),
                            ("Média 200 semanas", ind["sma200w"], 2.0), ("Média 50 semanas", ind["sma50w"], 1.0)):
        if val:
            extra.append((val, peso, nome))
    for fib, nome in ((fib_ciclo, "Fibonacci ciclo"), (fib_recente, "Fibonacci 90d")):
        if fib:
            for n in fib["niveis"]:
                extra.append((n["preco"], 1.0 if nome == "Fibonacci ciclo" else 0.7, f"{nome} {n['rotulo']}"))
    sup, res = build_levels(d, w, price, extra)

    fg = ((market or {}).get("fear_greed") or {}).get("valor")
    dom = (market or {}).get("dominancia_btc")
    ns = news_sentiment(news.get("itens", []), simbolo) if news else None
    sig = compute_signal(ind, (sup, res), fg, ns, dom, simbolo)

    # Níveis operacionais
    atr_v = ind["atr"] or price * 0.03
    operacional = {}
    if sup:
        operacional["zona_compra"] = [sup[0]["de"], sup[0]["ate"]]
        operacional["stop"] = sup[0]["de"] - 0.5 * atr_v
        if len(sup) > 1:
            operacional["stop_largo"] = sup[1]["de"] - 0.5 * atr_v
    if res:
        operacional["alvo_1"] = res[0]["centro"]
        if len(res) > 1:
            operacional["alvo_2"] = res[1]["centro"]

    out = {
        "simbolo": simbolo, "id": cg_id, "preco": price,
        "fonte_historico": hist["fonte"], "ohlc_real": hist["ohlc_real"],
        "ultima_vela": d.index[-1].strftime("%Y-%m-%d"),
        "cotacao": quote,
        "indicadores": {k: (_r(v, 8) if isinstance(v, float) else v) for k, v in ind.items()},
        "tendencias": trend_labels(ind),
        "fibonacci": {"ciclo": fib_ciclo, "recente": fib_recente},
        "suportes": sup, "resistencias": res,
        "operacional": operacional,
        "projecoes": projections(c, price, (sig or {}).get("score"), sup, res),
        "ciclo": ciclo_btc() if simbolo == "BTC" else None,
        "sinal": sig,
        "noticias_score": ns,
    }
    if include_series:
        tail = d.tail(400)
        idx = tail.index
        out["series"] = {
            "velas": [{"time": int(t.timestamp()), "open": float(r.o), "high": float(r.h), "low": float(r.l),
                       "close": float(r.c)} for t, r in tail.iterrows()],
            "sma50": _series_points(s50.loc[idx]), "sma200": _series_points(s200.loc[idx]),
            "bb_superior": _series_points(up.loc[idx]), "bb_inferior": _series_points(lo.loc[idx]),
            "bb_media": _series_points(mid.loc[idx]),
            "rsi": _series_points(r_d.loc[idx] if hasattr(r_d, "loc") else r_d, 2),
        }
    return out


def position_advice(analysis, quantidade, preco_medio, peso_carteira_pct):
    """Transforma o sinal do ativo numa sugestão concreta para a posição do usuário."""
    if analysis.get("estavel"):
        return "Stablecoin: reserva em dólar. Use para comprar nas zonas de suporte de outros ativos."
    sig = analysis.get("sinal")
    if not sig:
        return "Sem dados suficientes para sugerir uma ação."
    p = analysis["preco"]
    op = analysis.get("operacional", {})
    fmt = _fmt_price
    partes = []
    pnl = (p / preco_medio - 1) * 100 if preco_medio else None
    rsi_v = (analysis.get("indicadores") or {}).get("rsi")

    if sig["sinal"].startswith("COMPRA"):
        if op.get("zona_compra"):
            z = op["zona_compra"]
            partes.append(f"Comprar em parcelas perto do suporte {fmt(z[0])}–{fmt(z[1])}")
        else:
            partes.append("Comprar em parcelas")
        if op.get("stop"):
            partes.append(f"stop abaixo de {fmt(op['stop'])}")
    elif sig["sinal"] == "NEUTRO":
        txt = "Manter"
        if op.get("stop") and op.get("alvo_1"):
            txt += f"; reavaliar se fechar abaixo de {fmt(op['stop'])} ou acima de {fmt(op['alvo_1'])}"
        partes.append(txt)
    else:
        if op.get("alvo_1"):
            partes.append(f"Reduzir a posição em repiques até {fmt(op['alvo_1'])}")
        else:
            partes.append("Reduzir a posição")
        if op.get("stop"):
            partes.append(f"saída total se fechar abaixo de {fmt(op['stop'])}")

    if pnl is not None and pnl > 50 and rsi_v and rsi_v > 65:
        partes.append(f"lucro de {pnl:.0f}% com RSI alto: considere realizar uma parte")
    if peso_carteira_pct and peso_carteira_pct > 40:
        partes.append(f"atenção: {peso_carteira_pct:.0f}% da carteira num só ativo")
    return "; ".join(partes) + "."


def _fmt_price(v):
    if v is None:
        return "—"
    if v >= 1000:
        return f"US$ {v:,.0f}".replace(",", ".")
    if v >= 1:
        return f"US$ {v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"US$ {v:.4f}".replace(".", ",")


def analyze_portfolio(posicoes):
    """
    posicoes: lista de dicts com id, simbolo, nome, quantidade, preco_medio.
    Devolve cada posição com valor, resultado, sinal e sugestão, mais os totais.
    """
    market = get_market_overview()
    usd_brl = (market.get("usd_brl") or {}).get("valor")
    aliases = {p["simbolo"].upper(): [p["nome"].lower()] for p in posicoes if p.get("nome")}
    try:
        news = get_news(aliases)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"Notícias indisponíveis: {e}")
        news = None
    quotes = get_quotes([{"id": p["id"], "simbolo": p["simbolo"]} for p in posicoes])

    def one(p):
        try:
            return analyze_asset(p["simbolo"], p["id"], quotes.get(p["id"]), market, news)
        except Exception as e:  # noqa: BLE001
            logger.exception(f"Falha ao analisar {p['simbolo']}")
            return {"simbolo": p["simbolo"], "id": p["id"], "erro": f"Falha na análise: {e}"}

    with ThreadPoolExecutor(max_workers=4) as ex:
        analyses = list(ex.map(one, posicoes))

    linhas = []
    total = 0.0
    custo = 0.0
    valor_com_custo = 0.0  # resultado só compara moedas com preço médio informado
    for p, an in zip(posicoes, analyses):
        preco = (quotes.get(p["id"]) or {}).get("preco") or an.get("preco")
        valor = preco * p["quantidade"] if preco else None
        investido = p["preco_medio"] * p["quantidade"] if p.get("preco_medio") else None
        if valor is not None:
            total += valor
        if investido is not None and valor is not None:
            custo += investido
            valor_com_custo += valor
        linhas.append({"posicao": p, "analise": an, "preco": preco, "valor": valor, "investido": investido})

    for l in linhas:
        l["peso_pct"] = (l["valor"] / total * 100) if l["valor"] and total else None
        inv = l["investido"]
        l["resultado"] = (l["valor"] - inv) if l["valor"] is not None and inv else None
        l["resultado_pct"] = (l["valor"] / inv - 1) * 100 if l["valor"] is not None and inv else None
        if l["analise"].get("erro"):
            l["sugestao"] = l["analise"]["erro"]
        else:
            l["sugestao"] = position_advice(l["analise"], l["posicao"]["quantidade"],
                                            l["posicao"].get("preco_medio"), l["peso_pct"])

    return {
        "linhas": linhas,
        "totais": {
            "valor_usd": total, "valor_brl": total * usd_brl if usd_brl else None,
            "investido_usd": custo, "resultado_usd": valor_com_custo - custo if custo else None,
            "resultado_pct": (valor_com_custo / custo - 1) * 100 if custo else None,
            "usd_brl": usd_brl,
        },
        "mercado": market,
        "atualizado_em": datetime.now(timezone.utc).isoformat(),
    }
