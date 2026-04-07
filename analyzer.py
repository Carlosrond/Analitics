"""
Analisador de Mercado - Motor de análise com Claude AI
Suporta: Café Conilon 7/8, Bitcoin, Ethereum e Altcoins
"""

import os
import json
import logging
import requests
import numpy as np
import pandas as pd
from datetime import datetime, timedelta
from bs4 import BeautifulSoup
from dotenv import load_dotenv

_env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
load_dotenv(_env_path, override=True)
# Fallback: ler diretamente do arquivo se load_dotenv falhar
if not os.getenv("ANTHROPIC_API_KEY"):
    try:
        with open(_env_path) as _f:
            for _line in _f:
                _line = _line.strip()
                if _line.startswith("ANTHROPIC_API_KEY="):
                    os.environ["ANTHROPIC_API_KEY"] = _line.split("=", 1)[1]
                    break
    except Exception:
        pass
logger = logging.getLogger(__name__)

def _get_api_key():
    key = os.getenv("ANTHROPIC_API_KEY", "")
    if not key:
        # Ler diretamente do arquivo .env
        env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
        try:
            with open(env_path) as f:
                for line in f:
                    line = line.strip()
                    if line.startswith("ANTHROPIC_API_KEY="):
                        key = line.split("=", 1)[1].strip()
                        os.environ["ANTHROPIC_API_KEY"] = key
                        break
        except Exception:
            pass
    return key

PRODUCTS = {
    "cafe_conilon": {
        "nome": "Café Conilon 7/8",
        "emoji": "☕",
        "moeda": "BRL",
        "unidade": "R$/saca 60kg",
        "cor": "#8B4513",
        "cor_clara": "#D2691E",
        "tipo": "commodity",
    },
    "cafe_arabica": {
        "nome": "Café Arábica (ICE)",
        "emoji": "☕",
        "moeda": "USD",
        "unidade": "USD/libra",
        "cor": "#6F4E37",
        "cor_clara": "#A0522D",
        "tipo": "commodity_yf",
        "ticker": "KC=F",
    },
    "petroleo_wti": {
        "nome": "Petróleo WTI",
        "emoji": "🛢",
        "moeda": "USD",
        "unidade": "USD/barril",
        "cor": "#2C3E50",
        "cor_clara": "#4A6FA5",
        "tipo": "commodity_yf",
        "ticker": "CL=F",
    },
    "bitcoin": {
        "nome": "Bitcoin",
        "emoji": "₿",
        "moeda": "USD",
        "unidade": "USD",
        "cor": "#F7931A",
        "cor_clara": "#FFB347",
        "tipo": "crypto",
        "coingecko_id": "bitcoin",
    },
    "ethereum": {
        "nome": "Ethereum",
        "emoji": "Ξ",
        "moeda": "USD",
        "unidade": "USD",
        "cor": "#627EEA",
        "cor_clara": "#8FA8FF",
        "tipo": "crypto",
        "coingecko_id": "ethereum",
    },
    "solana": {
        "nome": "Solana",
        "emoji": "◎",
        "moeda": "USD",
        "unidade": "USD",
        "cor": "#9945FF",
        "cor_clara": "#C084FC",
        "tipo": "crypto",
        "coingecko_id": "solana",
    },
    "bnb": {
        "nome": "BNB",
        "emoji": "⬡",
        "moeda": "USD",
        "unidade": "USD",
        "cor": "#F3BA2F",
        "cor_clara": "#FFD700",
        "tipo": "crypto",
        "coingecko_id": "binancecoin",
    },
}

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}


# ─────────────────────────────────────────────────────────────
#  SCRAPERS DE DADOS
# ─────────────────────────────────────────────────────────────

def scrape_cepea_conilon():
    """Busca preço e histórico do Café Conilon no CEPEA/ESALQ."""
    result = {"preco_atual": None, "historico": [], "fonte": "CEPEA/ESALQ", "erro": None}
    try:
        url = "https://cepea.esalq.usp.br/br/indicador/cafe-robusta-conilon.aspx"
        resp = requests.get(url, headers=HEADERS, timeout=15)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "lxml")

        # Tabela de preços
        table = soup.find("table", {"id": "imagenet-indicador1"}) or soup.find(
            "table", class_=lambda c: c and "tabelaDados" in c
        )
        if not table:
            tables = soup.find_all("table")
            for t in tables:
                if t.find("td") and "R$" in t.get_text():
                    table = t
                    break

        if table:
            rows = table.find_all("tr")
            historico = []
            for row in rows[1:15]:  # últimas 14 linhas
                cols = row.find_all("td")
                if len(cols) >= 2:
                    try:
                        data_str = cols[0].get_text(strip=True)
                        preco_str = cols[1].get_text(strip=True).replace(".", "").replace(",", ".")
                        preco_str = "".join(c for c in preco_str if c.isdigit() or c == ".")
                        if preco_str:
                            preco = float(preco_str)
                            if 200 < preco < 5000:  # sanidade
                                historico.append({"data": data_str, "preco": preco})
                    except (ValueError, IndexError):
                        continue

            if historico:
                result["preco_atual"] = historico[0]["preco"]
                result["historico"] = historico
                logger.info(f"CEPEA: Preço atual R$ {result['preco_atual']:.2f}")
    except Exception as e:
        result["erro"] = str(e)
        logger.warning(f"Erro CEPEA scraping: {e}")
    return result


def scrape_paineldocafe():
    """Busca dados do Painel do Café."""
    result = {"preco": None, "dados": {}, "fonte": "PaineldoCafe", "erro": None}
    try:
        url = "https://www.paineldocafe.com.br/"
        resp = requests.get(url, headers=HEADERS, timeout=15)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "lxml")

        text = soup.get_text()
        import re
        # Buscar padrões de preço
        matches = re.findall(r"R\$\s*[\d.,]+", text)
        if matches:
            result["dados"]["precos_encontrados"] = matches[:5]

        result["dados"]["titulos"] = [h.get_text(strip=True) for h in soup.find_all(["h1", "h2", "h3"])[:5]]
        logger.info("PaineldoCafe: dados coletados")
    except Exception as e:
        result["erro"] = str(e)
        logger.warning(f"Erro PaineldoCafe: {e}")
    return result


def get_weather_coffee_regions():
    """Busca dados climáticos para regiões cafeeiras do Brasil via Open-Meteo."""
    regioes = {
        "Espírito Santo (Conilon)": {"lat": -19.7333, "lon": -40.7194},
        "Rondônia (Conilon)": {"lat": -10.9472, "lon": -62.0172},
        "Bahia (Planalto)": {"lat": -14.8620, "lon": -40.8437},
        "Minas Gerais (Cerrado)": {"lat": -18.5122, "lon": -44.5450},
    }
    dados = {}
    for regiao, coords in regioes.items():
        try:
            url = (
                f"https://api.open-meteo.com/v1/forecast"
                f"?latitude={coords['lat']}&longitude={coords['lon']}"
                f"&daily=precipitation_sum,temperature_2m_max,temperature_2m_min"
                f"&past_days=30&forecast_days=14"
                f"&timezone=America%2FSao_Paulo"
            )
            resp = requests.get(url, timeout=10)
            if resp.status_code == 200:
                data = resp.json()
                daily = data.get("daily", {})
                precip = daily.get("precipitation_sum", [])
                temp_max = daily.get("temperature_2m_max", [])
                precip_30d = sum(p for p in precip[:30] if p is not None)
                temp_media = np.mean([t for t in temp_max[:30] if t is not None]) if temp_max else None
                dados[regiao] = {
                    "precipitacao_30d_mm": round(precip_30d, 1),
                    "temperatura_media": round(temp_media, 1) if temp_media else None,
                    "previsao_chuva_14d": round(sum(p for p in precip[30:] if p is not None), 1),
                }
        except Exception as e:
            dados[regiao] = {"erro": str(e)}
    return dados


def get_usda_coffee_estimate():
    """Estimativas de produção global de café (dados estáticos atualizados)."""
    # Dados baseados no relatório USDA WASDE mais recente (2024/2025)
    return {
        "producao_global_2024_25_Msacas": 174.9,
        "consumo_global_2024_25_Msacas": 177.2,
        "estoques_finais_2024_25_Msacas": 22.8,
        "deficit_Msacas": -2.3,
        "brasil_producao_Msacas": 66.4,
        "vietnam_producao_Msacas": 28.5,
        "colombia_producao_Msacas": 12.6,
        "indonesia_producao_Msacas": 11.0,
        "robusta_share_pct": 42,
        "arabica_share_pct": 58,
        "fonte": "USDA WASDE 2024/25",
        "observacao": "Dados do ciclo 2024/25 - déficit de oferta projetado",
    }


def get_crypto_data(coingecko_id: str):
    """Busca dados de criptomoeda via CoinGecko API (gratuita)."""
    result = {"preco": None, "historico": [], "dados": {}, "erro": None}
    try:
        # Dados atuais
        url = f"https://api.coingecko.com/api/v3/coins/{coingecko_id}"
        params = {
            "localization": "false",
            "tickers": "false",
            "market_data": "true",
            "community_data": "false",
        }
        resp = requests.get(url, params=params, timeout=15)
        resp.raise_for_status()
        data = resp.json()
        mkt = data.get("market_data", {})

        result["preco"] = mkt.get("current_price", {}).get("usd")
        result["dados"] = {
            "preco_usd": mkt.get("current_price", {}).get("usd"),
            "market_cap_usd": mkt.get("market_cap", {}).get("usd"),
            "market_cap_rank": data.get("market_cap_rank"),
            "variacao_24h_pct": mkt.get("price_change_percentage_24h"),
            "variacao_7d_pct": mkt.get("price_change_percentage_7d"),
            "variacao_30d_pct": mkt.get("price_change_percentage_30d"),
            "volume_24h_usd": mkt.get("total_volume", {}).get("usd"),
            "ath_usd": mkt.get("ath", {}).get("usd"),
            "ath_data": mkt.get("ath_date", {}).get("usd", "")[:10],
            "ath_variacao_pct": mkt.get("ath_change_percentage", {}).get("usd"),
            "high_24h": mkt.get("high_24h", {}).get("usd"),
            "low_24h": mkt.get("low_24h", {}).get("usd"),
            "circulacao": mkt.get("circulating_supply"),
            "supply_max": mkt.get("max_supply"),
            "descricao": data.get("description", {}).get("pt", "")[:300] or data.get("description", {}).get("en", "")[:300],
        }

        # Histórico 90 dias
        hist_url = f"https://api.coingecko.com/api/v3/coins/{coingecko_id}/market_chart"
        hist_resp = requests.get(hist_url, params={"vs_currency": "usd", "days": 90}, timeout=15)
        if hist_resp.status_code == 200:
            prices = hist_resp.json().get("prices", [])
            result["historico"] = [
                {"ts": int(p[0] / 1000), "preco": p[1]} for p in prices[-90:]
            ]

        logger.info(f"CoinGecko {coingecko_id}: ${result['preco']:,.2f}")
    except Exception as e:
        result["erro"] = str(e)
        logger.warning(f"Erro CoinGecko {coingecko_id}: {e}")
    return result


def get_fear_greed_index():
    """Índice Fear & Greed do mercado crypto."""
    try:
        resp = requests.get("https://api.alternative.me/fng/?limit=7", timeout=10)
        if resp.status_code == 200:
            data = resp.json().get("data", [])
            if data:
                atual = data[0]
                return {
                    "valor": int(atual.get("value", 50)),
                    "classificacao": atual.get("value_classification", "Neutral"),
                    "historico_7d": [
                        {"valor": int(d.get("value", 50)), "classe": d.get("value_classification")}
                        for d in data
                    ],
                }
    except Exception as e:
        logger.warning(f"Erro Fear & Greed: {e}")
    return {"valor": 50, "classificacao": "Neutral", "historico_7d": []}


def get_usd_brl():
    """Taxa de câmbio USD/BRL."""
    try:
        resp = requests.get(
            "https://api.frankfurter.app/latest?from=USD&to=BRL", timeout=10
        )
        if resp.status_code == 200:
            data = resp.json()
            return data.get("rates", {}).get("BRL")
    except Exception:
        pass
    # Fallback via AwesomeAPI
    try:
        resp = requests.get("https://economia.awesomeapi.com.br/json/last/USD-BRL", timeout=10)
        if resp.status_code == 200:
            data = resp.json()
            return float(data.get("USDBRL", {}).get("bid", 5.0))
    except Exception:
        pass
    return 5.0  # fallback


def get_commodity_yfinance(ticker: str, period: str = "1y"):
    """Busca dados de commodities via yfinance (petróleo, café arábica, etc.)."""
    try:
        import yfinance as yf
        stock = yf.Ticker(ticker)
        hist = stock.history(period=period)

        if hist.empty:
            return {"preco": None, "historico": [], "dados": {}, "erro": "Sem dados"}

        preco = float(hist["Close"].iloc[-1])
        historico = [
            {"ts": int(ts.timestamp()), "preco": float(price)}
            for ts, price in zip(hist.index, hist["Close"])
        ]

        var1d = float((hist["Close"].iloc[-1] / hist["Close"].iloc[-2] - 1) * 100) if len(hist) > 1 else None
        var7d = float((hist["Close"].iloc[-1] / hist["Close"].iloc[-7] - 1) * 100) if len(hist) >= 7 else None
        var30d = float((hist["Close"].iloc[-1] / hist["Close"].iloc[-30] - 1) * 100) if len(hist) >= 30 else None

        return {
            "preco": preco,
            "historico": historico,
            "dados": {
                "preco_atual": preco,
                "variacao_1d": round(var1d, 2) if var1d is not None else None,
                "variacao_7d": round(var7d, 2) if var7d is not None else None,
                "variacao_30d": round(var30d, 2) if var30d is not None else None,
                "maximo_52s": round(float(hist["High"].max()), 4),
                "minimo_52s": round(float(hist["Low"].min()), 4),
                "volume_medio": round(float(hist["Volume"].mean()), 0),
                "ticker": ticker,
            },
            "erro": None,
        }
    except Exception as e:
        logger.warning(f"Erro yfinance {ticker}: {e}")
        return {"preco": None, "historico": [], "dados": {}, "erro": str(e)}


def get_oil_fundamentals():
    """Estimativas de produção e consumo de petróleo (OPEC/EIA 2025)."""
    return {
        "producao_global_mb_dia": 102.3,
        "consumo_global_mb_dia": 103.1,
        "deficit_mb_dia": -0.8,
        "opec_producao_mb_dia": 26.8,
        "eua_producao_mb_dia": 13.3,
        "russia_producao_mb_dia": 9.5,
        "arabia_saudita_mb_dia": 9.0,
        "brasil_producao_mb_dia": 3.4,
        "estoques_ocde_dias_consumo": 58.2,
        "capacidade_reserva_opec_mb_dia": 5.8,
        "cortes_opec_plus_vigentes_mb_dia": 3.66,
        "fonte": "OPEC OMR + EIA STEO Q1 2025",
        "observacao": "Leve déficit de oferta projetado para 2025",
        "tendencia_transicao_energetica": "Pico da demanda esperado entre 2028-2030 (IEA WEO 2024)",
    }


# ─────────────────────────────────────────────────────────────
#  INDICADORES TÉCNICOS
# ─────────────────────────────────────────────────────────────

def calculate_technicals(prices: list):
    """Calcula RSI, MACD, Bollinger Bands e Médias Móveis."""
    if len(prices) < 20:
        return {"erro": "Dados insuficientes para análise técnica"}

    try:
        import ta
        series = pd.Series([float(p) for p in prices])

        # RSI
        rsi_series = ta.momentum.RSIIndicator(series, window=14).rsi()
        rsi = rsi_series.dropna().iloc[-1] if not rsi_series.dropna().empty else 50.0

        # MACD
        macd_obj = ta.trend.MACD(series, window_slow=26, window_fast=12, window_sign=9)
        macd_val = macd_obj.macd().dropna().iloc[-1] if not macd_obj.macd().dropna().empty else 0
        macd_sig = macd_obj.macd_signal().dropna().iloc[-1] if not macd_obj.macd_signal().dropna().empty else 0
        macd_hist = macd_obj.macd_diff().dropna().iloc[-1] if not macd_obj.macd_diff().dropna().empty else 0

        # Bollinger Bands
        bb = ta.volatility.BollingerBands(series, window=20, window_dev=2)
        bb_upper = bb.bollinger_hband().dropna().iloc[-1] if not bb.bollinger_hband().dropna().empty else 0
        bb_lower = bb.bollinger_lband().dropna().iloc[-1] if not bb.bollinger_lband().dropna().empty else 0
        bb_mid = bb.bollinger_mavg().dropna().iloc[-1] if not bb.bollinger_mavg().dropna().empty else 0

        # Médias Móveis
        sma20 = series.rolling(20).mean().iloc[-1] if len(series) >= 20 else None
        sma50 = series.rolling(50).mean().iloc[-1] if len(series) >= 50 else None
        sma200 = series.rolling(200).mean().iloc[-1] if len(series) >= 200 else None

        preco_atual = float(series.iloc[-1])

        # Sinais
        rsi_signal = "Sobrecomprado" if rsi > 70 else ("Sobrevendido" if rsi < 30 else "Neutro")
        macd_signal = "Alta" if macd_hist > 0 else "Baixa"

        bb_pos = "Acima da Banda Superior" if preco_atual > bb_upper else (
            "Abaixo da Banda Inferior" if preco_atual < bb_lower else "Dentro das Bandas"
        )

        tendencia = "Indefinida"
        if sma20 and sma50:
            if preco_atual > sma20 > sma50:
                tendencia = "Alta Forte"
            elif preco_atual > sma20 and sma20 > sma50:
                tendencia = "Alta"
            elif preco_atual < sma20 < sma50:
                tendencia = "Baixa Forte"
            elif preco_atual < sma20:
                tendencia = "Baixa"
            else:
                tendencia = "Lateral"

        # Volatilidade
        retornos = series.pct_change().dropna()
        volatilidade_30d = float(retornos.tail(30).std() * np.sqrt(252) * 100) if len(retornos) >= 30 else None

        return {
            "rsi": round(float(rsi), 2),
            "rsi_signal": rsi_signal,
            "macd": round(float(macd_val), 4),
            "macd_sinal": round(float(macd_sig), 4),
            "macd_histograma": round(float(macd_hist), 4),
            "macd_signal": macd_signal,
            "bb_superior": round(float(bb_upper), 2),
            "bb_inferior": round(float(bb_lower), 2),
            "bb_media": round(float(bb_mid), 2),
            "bb_posicao": bb_pos,
            "sma20": round(float(sma20), 2) if sma20 else None,
            "sma50": round(float(sma50), 2) if sma50 else None,
            "sma200": round(float(sma200), 2) if sma200 else None,
            "tendencia": tendencia,
            "volatilidade_anual_pct": round(volatilidade_30d, 1) if volatilidade_30d else None,
            "variacao_30d_pct": round(
                (preco_atual / float(series.iloc[-30]) - 1) * 100, 2
            ) if len(series) >= 30 else None,
            "variacao_7d_pct": round(
                (preco_atual / float(series.iloc[-7]) - 1) * 100, 2
            ) if len(series) >= 7 else None,
        }
    except Exception as e:
        logger.error(f"Erro ao calcular indicadores técnicos: {e}")
        return {"erro": str(e)}


# ─────────────────────────────────────────────────────────────
#  COLETA DE DADOS POR PRODUTO
# ─────────────────────────────────────────────────────────────

def collect_data(product_id: str):
    """Coleta todos os dados relevantes para o produto selecionado."""
    config = PRODUCTS.get(product_id, {})
    data = {
        "produto_id": product_id,
        "produto_nome": config.get("nome", product_id),
        "coletado_em": datetime.now().isoformat(),
        "preco_atual": None,
        "historico_precos": [],
        "technicals": {},
        "fundamentals": {},
        "extras": {},
    }

    if config.get("tipo") == "commodity" and product_id == "cafe_conilon":
        # Câmbio
        usd_brl = get_usd_brl()
        data["extras"]["usd_brl"] = usd_brl

        # CEPEA
        cepea = scrape_cepea_conilon()
        if cepea.get("preco_atual"):
            data["preco_atual"] = cepea["preco_atual"]
            data["historico_precos"] = [h["preco"] for h in cepea["historico"]]

        # PaineldoCafe
        painel = scrape_paineldocafe()
        data["extras"]["paineldocafe"] = painel.get("dados", {})

        # USDA
        data["fundamentals"]["usda"] = get_usda_coffee_estimate()

        # Clima
        data["extras"]["clima"] = get_weather_coffee_regions()

        # Técnicos (se tiver histórico suficiente)
        if len(data["historico_precos"]) >= 5:
            data["technicals"] = calculate_technicals(data["historico_precos"])

    elif config.get("tipo") == "crypto":
        coingecko_id = config.get("coingecko_id", "bitcoin")

        crypto = get_crypto_data(coingecko_id)
        data["preco_atual"] = crypto.get("preco")
        data["fundamentals"]["crypto"] = crypto.get("dados", {})

        if crypto.get("historico"):
            data["historico_precos"] = [h["preco"] for h in crypto["historico"]]
            data["historico_ts"] = [h["ts"] for h in crypto["historico"]]

        # Fear & Greed
        data["extras"]["fear_greed"] = get_fear_greed_index()

        # USD/BRL
        data["extras"]["usd_brl"] = get_usd_brl()

        # Técnicos
        if len(data["historico_precos"]) >= 20:
            data["technicals"] = calculate_technicals(data["historico_precos"])

    elif config.get("tipo") == "commodity_yf":
        ticker = config.get("ticker")
        usd_brl = get_usd_brl()
        data["extras"]["usd_brl"] = usd_brl

        yf_data = get_commodity_yfinance(ticker)
        data["preco_atual"] = yf_data.get("preco")
        data["fundamentals"]["yfinance"] = yf_data.get("dados", {})

        if yf_data.get("historico"):
            data["historico_precos"] = [h["preco"] for h in yf_data["historico"]]
            data["historico_ts"] = [h["ts"] for h in yf_data["historico"]]

        if product_id == "petroleo_wti":
            data["fundamentals"]["oil"] = get_oil_fundamentals()
        elif product_id == "cafe_arabica":
            data["fundamentals"]["usda"] = get_usda_coffee_estimate()

        if len(data["historico_precos"]) >= 20:
            data["technicals"] = calculate_technicals(data["historico_precos"])

    return data


# ─────────────────────────────────────────────────────────────
#  PROMPTS PARA CLAUDE
# ─────────────────────────────────────────────────────────────

SYSTEM_COFFEE = """Você é um especialista sênior em análise de mercado de café, com foco em
Café Conilon (Robusta) brasileiro, especialmente o tipo 7/8 produzido no Espírito Santo e Rondônia.

Você tem profundo conhecimento em:
- Mercado físico e futuro de café no Brasil e no mundo
- Análise técnica de commodities agrícolas
- Fundamentos de oferta e demanda global de café
- Impactos climáticos (El Niño/La Niña) na produção cafeeira
- Comportamento do USD/BRL e seu impacto na exportação
- Safras brasileiras, vietnamitas e africanas
- Contratos futuros LIFFE, ICE e BMF/Bovespa

REGRAS DE FORMATO:
1. Sempre inclua um bloco JSON estruturado no início da resposta, delimitado por [JSON_DADOS] e [/JSON_DADOS]
2. Após o JSON, escreva a análise narrativa detalhada em Markdown
3. Seja direto, use dados concretos, não seja genérico
4. Identifique níveis técnicos específicos de suporte/resistência
5. Dê projeções com faixas de preço REALISTAS baseadas nos dados fornecidos"""

SYSTEM_CRYPTO = """Você é um analista sênior de criptoativos, especialista em análise técnica e
on-chain de Bitcoin e principais altcoins.

Você tem profundo conhecimento em:
- Análise técnica avançada (Elliott Wave, Wyckoff, Price Action)
- Métricas on-chain (MVRV, NVT, Dormancy, Exchange Flows)
- Macro cripto: halvings, ciclos de mercado, dominância BTC
- DeFi, Layer 2s e narrativas de mercado
- Correlação crypto/macro global (Fed, DXY, ouro)
- Psicologia de mercado e sentiment analysis

REGRAS DE FORMATO:
1. Sempre inclua um bloco JSON estruturado no início da resposta, delimitado por [JSON_DADOS] e [/JSON_DADOS]
2. Após o JSON, escreva a análise narrativa detalhada em Markdown
3. Mencione níveis técnicos específicos e relevantes
4. Identifique suporte e resistência com preços exatos
5. Dê probabilidades percentuais para cenários Bull/Bear/Base"""

SYSTEM_OIL = """Você é um analista sênior especializado em mercados de energia, com foco em
petróleo WTI e Brent, com domínio em análise técnica e fundamentos geopolíticos.

Você tem profundo conhecimento em:
- Dinâmicas de oferta e demanda global de petróleo
- Decisões e estratégia da OPEC+ (cortes, quotas, capacidade de reserva)
- Geopolítica: Oriente Médio, Rússia, Venezuela, EUA (shale oil)
- Análise técnica de commodities energéticas
- Transição energética e impacto nas perspectivas de longo prazo (IEA, BP Energy Outlook)
- Ciclos de estoques (EIA Weekly), sazonalidade de demanda
- Correlação WTI vs DXY, inflação, Fed e spreads de refino

REGRAS DE FORMATO:
1. Sempre inclua um bloco JSON estruturado no início da resposta, delimitado por [JSON_DADOS] e [/JSON_DADOS]
2. Após o JSON, escreva a análise narrativa detalhada em Markdown
3. Mencione decisões recentes da OPEC+ e seu impacto
4. Inclua perspectiva de transição energética para projeções de longo prazo
5. Dê projeções realistas em USD/barril com justificativas geopolíticas e técnicas"""

SYSTEM_ARABICA = """Você é um especialista sênior em mercado de café Arábica, com domínio nas
bolsas ICE Futures (Nova York - Contrato KC), LIFFE e mercados físicos globais.

Você tem profundo conhecimento em:
- Contrato "C" de café Arábica na ICE (KC=F) e sua estrutura de futuros
- Diferencial de preços Brasil vs. benchmark ICE (differentials)
- Oferta e demanda global de Arábica (Brasil, Colômbia, Etiópia, Honduras)
- Impacto climático (geadas, secas, El Niño/La Niña) nas regiões cafeeiras
- Tendências de consumo: specialty coffee, cafés de origem, mercados emergentes
- Correlação Arábica vs. Robusta (spread ICE-LIFFE)
- Comportamento do USD/BRL e seu impacto nas exportações brasileiras

REGRAS DE FORMATO:
1. Sempre inclua um bloco JSON estruturado no início da resposta, delimitado por [JSON_DADOS] e [/JSON_DADOS]
2. Após o JSON, escreva a análise narrativa detalhada em Markdown
3. Use preços em USD/libra (benchmark ICE) como referência principal
4. Mencione diferenciais de qualidade, origem e certificação
5. Dê projeções com horizonte de 5 anos com justificativas climáticas e de demanda"""


def _fmt(val, fmt=".2f", fallback="N/D"):
    """Formata valor com segurança, retorna fallback se None."""
    if val is None:
        return fallback
    try:
        return format(val, fmt)
    except Exception:
        return str(val)


def build_coffee_prompt(data: dict) -> str:
    fund = data.get("fundamentals", {}).get("usda", {})
    tech = data.get("technicals", {})
    clima = data.get("extras", {}).get("clima", {})
    usd_brl = data.get("extras", {}).get("usd_brl") or 5.0
    preco = data.get("preco_atual")

    clima_txt = ""
    for regiao, vals in clima.items():
        if isinstance(vals, dict) and "precipitacao_30d_mm" in vals:
            clima_txt += f"\n  - {regiao}: {vals['precipitacao_30d_mm']}mm/30d, previsão 14d: {vals.get('previsao_chuva_14d', 'N/D')}mm"

    preco_str = f"R$ {_fmt(preco)}/saca 60kg" if preco else "R$ (indisponível - estime com base nos dados mais recentes)"
    preco_usd_str = f"~US$ {_fmt(preco / usd_brl / 1.35)}/lb" if preco else "N/D"

    return f"""Analise o mercado de CAFÉ CONILON 7/8 com os seguintes dados:

## DADOS DE MERCADO
- Preço atual (CEPEA): {preco_str}
- Câmbio USD/BRL: {_fmt(usd_brl, '.4f')}
- Preço em USD: {preco_usd_str}
- Data da análise: {datetime.now().strftime('%d/%m/%Y %H:%M')}

## INDICADORES TÉCNICOS
- RSI (14): {tech.get('rsi', 'N/D')} → {tech.get('rsi_signal', 'N/D')}
- MACD: {tech.get('macd', 'N/D')} | Sinal: {tech.get('macd_signal', 'N/D')}
- Bollinger Bands: Superior R${tech.get('bb_superior', 'N/D')} | Média R${tech.get('bb_media', 'N/D')} | Inferior R${tech.get('bb_inferior', 'N/D')}
- Posição BB: {tech.get('bb_posicao', 'N/D')}
- SMA20: R${tech.get('sma20', 'N/D')} | SMA50: R${tech.get('sma50', 'N/D')}
- Tendência: {tech.get('tendencia', 'N/D')}
- Variação 7d: {tech.get('variacao_7d_pct', 'N/D')}% | 30d: {tech.get('variacao_30d_pct', 'N/D')}%
- Volatilidade anualizada: {tech.get('volatilidade_anual_pct', 'N/D')}%

## FUNDAMENTOS GLOBAIS (USDA 2024/25)
- Produção global: {fund.get('producao_global_2024_25_Msacas', 'N/D')} milhões de sacas
- Consumo global: {fund.get('consumo_global_2024_25_Msacas', 'N/D')} milhões de sacas
- Estoques finais: {fund.get('estoques_finais_2024_25_Msacas', 'N/D')} milhões de sacas
- Balanço: {fund.get('deficit_Msacas', 'N/D')} milhões de sacas (negativo = déficit)
- Brasil: {fund.get('brasil_producao_Msacas', 'N/D')}M sacas | Vietnam: {fund.get('vietnam_producao_Msacas', 'N/D')}M sacas
- Share Robusta: {fund.get('robusta_share_pct', 'N/D')}% do mercado global

## DADOS CLIMÁTICOS (REGIÕES CAFEEIRAS){clima_txt or " Dados não disponíveis"}

## TAREFA
Forneça uma análise COMPLETA incluindo obrigatoriamente:

**[JSON_DADOS]**
{{
  "preco_referencia": {preco if preco else 'null'},
  "tendencia_geral": "alta|baixa|lateral",
  "sinal_geral": "COMPRA|VENDA|NEUTRO|AGUARDAR",
  "forca_sinal": "Fraco|Moderado|Forte",
  "projecoes": {{
    "3_meses": {{"minimo": X, "maximo": Y, "central": Z, "confianca": "baixa|media|alta"}},
    "6_meses": {{"minimo": X, "maximo": Y, "central": Z, "confianca": "baixa|media|alta"}},
    "12_meses": {{"minimo": X, "maximo": Y, "central": Z, "confianca": "baixa|media|alta"}},
    "24_meses": {{"minimo": X, "maximo": Y, "central": Z, "confianca": "baixa|media|alta"}},
    "36_meses": {{"minimo": X, "maximo": Y, "central": Z, "confianca": "baixa|media|alta"}},
    "48_meses": {{"minimo": X, "maximo": Y, "central": Z, "confianca": "baixa|media|alta"}},
    "60_meses": {{"minimo": X, "maximo": Y, "central": Z, "confianca": "baixa|media|alta"}}
  }},
  "suportes": [X, Y],
  "resistencias": [X, Y],
  "stop_loss_sugerido": X,
  "alvo_primario": X,
  "score_bullish": 0-100
}}
**[/JSON_DADOS]**

Depois do JSON, escreva análise narrativa detalhada cobrindo:
1. **Análise Técnica** - tendências, padrões, níveis críticos
2. **Análise Fundamental** - oferta/demanda, estoques, impacto climático
3. **Projeções por Período** - justificativa para cada projeção
4. **Fatores de Risco** - bullish e bearish
5. **Safra por País** - Brasil, Vietnam, outros produtores de Conilon
6. **Impacto Climático** - análise detalhada das chuvas e temperatura
7. **Recomendação Operacional** - para produtores, exportadores e especuladores
8. **Score de Oportunidade** - análise de risco/retorno atual"""


def build_crypto_prompt(data: dict, product_id: str) -> str:
    fund = data.get("fundamentals", {}).get("crypto", {})
    tech = data.get("technicals", {})
    fg = data.get("extras", {}).get("fear_greed", {})
    usd_brl = data.get("extras", {}).get("usd_brl") or 5.0
    preco = data.get("preco_atual") or 0
    nome = PRODUCTS[product_id]["nome"]

    mktcap = fund.get('market_cap_usd') or 0
    vol24 = fund.get('volume_24h_usd') or 0
    ath = fund.get('ath_usd') or 0
    ath_pct = fund.get('ath_variacao_pct') or 0
    high24 = fund.get('high_24h') or 0
    low24 = fund.get('low_24h') or 0
    circ = fund.get('circulacao') or 0
    var24 = fund.get('variacao_24h_pct') or 0
    var7 = fund.get('variacao_7d_pct') or 0
    var30 = fund.get('variacao_30d_pct') or 0

    bb_sup = tech.get('bb_superior') or 0
    bb_mid = tech.get('bb_media') or 0
    bb_inf = tech.get('bb_inferior') or 0
    sma20 = tech.get('sma20') or 0
    sma50 = tech.get('sma50') or 0

    return f"""Analise o mercado de {nome} com os seguintes dados:

## DADOS DE MERCADO
- Preço atual: ${preco:,.2f} USD (R$ {preco * usd_brl:,.2f})
- Market Cap: ${mktcap / 1e9:.2f}B USD (#{fund.get('market_cap_rank', 'N/D')})
- Volume 24h: ${vol24 / 1e6:.0f}M USD
- Variação 24h: {var24:.2f}%
- Variação 7d: {var7:.2f}%
- Variação 30d: {var30:.2f}%
- ATH: ${ath:,.2f} ({ath_pct:.1f}% do ATH)
- Máx 24h: ${high24:,.2f} | Mín 24h: ${low24:,.2f}
- Câmbio USD/BRL: {usd_brl:.4f}
- Data: {datetime.now().strftime('%d/%m/%Y %H:%M')}

## INDICADORES TÉCNICOS
- RSI (14): {tech.get('rsi', 'N/D')} → {tech.get('rsi_signal', 'N/D')}
- MACD: {tech.get('macd', 'N/D')} | Sinal: {tech.get('macd_signal', 'N/D')} | Histograma: {tech.get('macd_histograma', 'N/D')}
- Bollinger Bands: Superior ${bb_sup:,.2f} | Média ${bb_mid:,.2f} | Inferior ${bb_inf:,.2f}
- Posição BB: {tech.get('bb_posicao', 'N/D')}
- SMA20: ${sma20:,.2f} | SMA50: ${sma50:,.2f}
- Tendência: {tech.get('tendencia', 'N/D')}
- Volatilidade anualizada: {tech.get('volatilidade_anual_pct', 'N/D')}%

## SENTIMENT
- Fear & Greed Index: {fg.get('valor', 50)}/100 - {fg.get('classificacao', 'N/D')}
- Circulação: {circ:,.0f} {nome.split()[0] if nome else ''}
- Supply máximo: {fund.get('supply_max', 'N/D')}

## TAREFA
Forneça análise COMPLETA incluindo obrigatoriamente:

**[JSON_DADOS]**
{{
  "preco_referencia": {preco},
  "tendencia_geral": "alta|baixa|lateral",
  "sinal_geral": "COMPRA|VENDA|NEUTRO|AGUARDAR",
  "forca_sinal": "Fraco|Moderado|Forte",
  "projecoes": {{
    "3_meses": {{"minimo": X, "maximo": Y, "central": Z, "confianca": "baixa|media|alta"}},
    "6_meses": {{"minimo": X, "maximo": Y, "central": Z, "confianca": "baixa|media|alta"}},
    "12_meses": {{"minimo": X, "maximo": Y, "central": Z, "confianca": "baixa|media|alta"}},
    "24_meses": {{"minimo": X, "maximo": Y, "central": Z, "confianca": "baixa|media|alta"}},
    "36_meses": {{"minimo": X, "maximo": Y, "central": Z, "confianca": "baixa|media|alta"}},
    "48_meses": {{"minimo": X, "maximo": Y, "central": Z, "confianca": "baixa|media|alta"}},
    "60_meses": {{"minimo": X, "maximo": Y, "central": Z, "confianca": "baixa|media|alta"}}
  }},
  "suportes": [X, Y, Z],
  "resistencias": [X, Y, Z],
  "stop_loss_sugerido": X,
  "alvo_primario": X,
  "alvo_secundario": X,
  "score_bullish": 0-100,
  "probabilidade_bull": 0-100,
  "probabilidade_bear": 0-100
}}
**[/JSON_DADOS]**

Depois do JSON, análise narrativa detalhada:
1. **Análise Técnica Avançada** - Price Action, padrões, níveis críticos, Elliott Wave se aplicável
2. **Análise On-Chain** (Bitcoin: MVRV, dormancy, exchange flows; outros: TVL, atividade)
3. **Projeções com Justificativa** - bull/bear/base case para cada período
4. **Macro Cripto** - ciclos de halving, dominância, correlação macro
5. **Fatores de Risco** - regulatório, técnico, macro
6. **Níveis Operacionais** - entrada, stop, alvo com risk/reward
7. **Score e Recomendação** - análise final de convicção"""


def build_oil_prompt(data: dict) -> str:
    fund = data.get("fundamentals", {}).get("oil", {})
    tech = data.get("technicals", {})
    preco = data.get("preco_atual") or 0
    usd_brl = data.get("extras", {}).get("usd_brl") or 5.0
    dados_yf = data.get("fundamentals", {}).get("yfinance", {})

    var1d = dados_yf.get("variacao_1d") or 0
    var7d = dados_yf.get("variacao_7d") or 0
    var30d = dados_yf.get("variacao_30d") or 0
    max52s = dados_yf.get("maximo_52s") or 0
    min52s = dados_yf.get("minimo_52s") or 0

    bb_sup = tech.get("bb_superior") or 0
    bb_mid = tech.get("bb_media") or 0
    bb_inf = tech.get("bb_inferior") or 0
    sma20 = tech.get("sma20") or 0
    sma50 = tech.get("sma50") or 0

    return f"""Analise o mercado de PETRÓLEO WTI com os seguintes dados:

## DADOS DE MERCADO
- Preço atual WTI (CL=F): ${preco:.2f}/barril (R$ {preco * usd_brl:.2f})
- Variação 1d: {var1d:.2f}% | 7d: {var7d:.2f}% | 30d: {var30d:.2f}%
- Máximo 52 semanas: ${max52s:.2f} | Mínimo 52 semanas: ${min52s:.2f}
- Câmbio USD/BRL: {usd_brl:.4f}
- Data: {datetime.now().strftime('%d/%m/%Y %H:%M')}

## INDICADORES TÉCNICOS
- RSI (14): {tech.get('rsi', 'N/D')} → {tech.get('rsi_signal', 'N/D')}
- MACD: {tech.get('macd', 'N/D')} | Sinal: {tech.get('macd_signal', 'N/D')} | Histograma: {tech.get('macd_histograma', 'N/D')}
- Bollinger Bands: Superior ${bb_sup:.2f} | Média ${bb_mid:.2f} | Inferior ${bb_inf:.2f}
- Posição BB: {tech.get('bb_posicao', 'N/D')}
- SMA20: ${sma20:.2f} | SMA50: ${sma50:.2f}
- Tendência: {tech.get('tendencia', 'N/D')}
- Volatilidade anualizada: {tech.get('volatilidade_anual_pct', 'N/D')}%

## FUNDAMENTOS GLOBAIS (OPEC/EIA 2025)
- Produção global: {fund.get('producao_global_mb_dia', 'N/D')} Mb/dia
- Consumo global: {fund.get('consumo_global_mb_dia', 'N/D')} Mb/dia
- Balanço: {fund.get('deficit_mb_dia', 'N/D')} Mb/dia (negativo = déficit)
- OPEC+ produção: {fund.get('opec_producao_mb_dia', 'N/D')} Mb/dia
- EUA (shale): {fund.get('eua_producao_mb_dia', 'N/D')} Mb/dia
- Rússia: {fund.get('russia_producao_mb_dia', 'N/D')} Mb/dia
- Arábia Saudita: {fund.get('arabia_saudita_mb_dia', 'N/D')} Mb/dia
- Brasil (pré-sal): {fund.get('brasil_producao_mb_dia', 'N/D')} Mb/dia
- Estoques OCDE: {fund.get('estoques_ocde_dias_consumo', 'N/D')} dias de consumo
- Cortes OPEC+ vigentes: {fund.get('cortes_opec_plus_vigentes_mb_dia', 'N/D')} Mb/dia
- Capacidade de reserva OPEC: {fund.get('capacidade_reserva_opec_mb_dia', 'N/D')} Mb/dia
- Transição energética: {fund.get('tendencia_transicao_energetica', 'N/D')}

## TAREFA
Forneça análise COMPLETA incluindo obrigatoriamente:

**[JSON_DADOS]**
{{
  "preco_referencia": {preco},
  "tendencia_geral": "alta|baixa|lateral",
  "sinal_geral": "COMPRA|VENDA|NEUTRO|AGUARDAR",
  "forca_sinal": "Fraco|Moderado|Forte",
  "projecoes": {{
    "3_meses": {{"minimo": X, "maximo": Y, "central": Z, "confianca": "baixa|media|alta"}},
    "6_meses": {{"minimo": X, "maximo": Y, "central": Z, "confianca": "baixa|media|alta"}},
    "12_meses": {{"minimo": X, "maximo": Y, "central": Z, "confianca": "baixa|media|alta"}},
    "24_meses": {{"minimo": X, "maximo": Y, "central": Z, "confianca": "baixa|media|alta"}},
    "36_meses": {{"minimo": X, "maximo": Y, "central": Z, "confianca": "baixa|media|alta"}},
    "48_meses": {{"minimo": X, "maximo": Y, "central": Z, "confianca": "baixa|media|alta"}},
    "60_meses": {{"minimo": X, "maximo": Y, "central": Z, "confianca": "baixa|media|alta"}}
  }},
  "suportes": [X, Y, Z],
  "resistencias": [X, Y, Z],
  "stop_loss_sugerido": X,
  "alvo_primario": X,
  "score_bullish": 0-100
}}
**[/JSON_DADOS]**

Depois do JSON, análise narrativa detalhada:
1. **Análise Técnica** - níveis críticos, padrões gráficos, tendências
2. **Fundamentos OPEC+** - estratégia atual, cortes, capacidade de reserva
3. **Geopolítica** - Oriente Médio, Rússia/Ucrânia, Venezuela, EUA (shale)
4. **Demanda Global** - China, Índia, EUA, Europa; impacto de recessão ou crescimento
5. **Projeções 5 Anos** - justificativa para 3m, 6m, 1a, 2a, 3a, 4a e 5a
6. **Transição Energética** - impacto no longo prazo (VEs, renováveis, pico da demanda)
7. **Fatores de Risco** - bull e bear cases
8. **Recomendação** - para traders, importadores, exportadores e hedge"""


def build_arabica_prompt(data: dict) -> str:
    fund = data.get("fundamentals", {}).get("usda", {})
    tech = data.get("technicals", {})
    preco = data.get("preco_atual") or 0
    usd_brl = data.get("extras", {}).get("usd_brl") or 5.0
    dados_yf = data.get("fundamentals", {}).get("yfinance", {})

    var1d = dados_yf.get("variacao_1d") or 0
    var7d = dados_yf.get("variacao_7d") or 0
    var30d = dados_yf.get("variacao_30d") or 0
    max52s = dados_yf.get("maximo_52s") or 0
    min52s = dados_yf.get("minimo_52s") or 0

    bb_sup = tech.get("bb_superior") or 0
    bb_mid = tech.get("bb_media") or 0
    bb_inf = tech.get("bb_inferior") or 0
    sma20 = tech.get("sma20") or 0
    sma50 = tech.get("sma50") or 0
    preco_saca_brl = preco * usd_brl * 2.20462 / 60 * 60  # USD/lb → BRL/saca

    return f"""Analise o mercado de CAFÉ ARÁBICA (Contrato "C" ICE - KC=F) com os seguintes dados:

## DADOS DE MERCADO
- Preço ICE (KC=F): ${preco:.4f}/libra (R$ {preco * usd_brl:.2f}/libra)
- Equivalente aprox.: R$ {preco_saca_brl:.0f}/saca 60kg (base câmbio)
- Variação 1d: {var1d:.2f}% | 7d: {var7d:.2f}% | 30d: {var30d:.2f}%
- Máximo 52 semanas: ${max52s:.4f} | Mínimo 52 semanas: ${min52s:.4f}
- Câmbio USD/BRL: {usd_brl:.4f}
- Data: {datetime.now().strftime('%d/%m/%Y %H:%M')}

## INDICADORES TÉCNICOS
- RSI (14): {tech.get('rsi', 'N/D')} → {tech.get('rsi_signal', 'N/D')}
- MACD: {tech.get('macd', 'N/D')} | Sinal: {tech.get('macd_signal', 'N/D')} | Histograma: {tech.get('macd_histograma', 'N/D')}
- Bollinger Bands: Superior ${bb_sup:.4f} | Média ${bb_mid:.4f} | Inferior ${bb_inf:.4f}
- Posição BB: {tech.get('bb_posicao', 'N/D')}
- SMA20: ${sma20:.4f} | SMA50: ${sma50:.4f}
- Tendência: {tech.get('tendencia', 'N/D')}
- Volatilidade anualizada: {tech.get('volatilidade_anual_pct', 'N/D')}%

## FUNDAMENTOS GLOBAIS (USDA 2024/25)
- Produção global: {fund.get('producao_global_2024_25_Msacas', 'N/D')} milhões de sacas
- Consumo global: {fund.get('consumo_global_2024_25_Msacas', 'N/D')} milhões de sacas
- Estoques finais: {fund.get('estoques_finais_2024_25_Msacas', 'N/D')} milhões de sacas
- Balanço: {fund.get('deficit_Msacas', 'N/D')} Msacas (negativo = déficit)
- Brasil: {fund.get('brasil_producao_Msacas', 'N/D')}M sacas | Colômbia: {fund.get('colombia_producao_Msacas', 'N/D')}M sacas
- Share Arábica: {fund.get('arabica_share_pct', 'N/D')}% do mercado global

## TAREFA
Forneça análise COMPLETA incluindo obrigatoriamente:

**[JSON_DADOS]**
{{
  "preco_referencia": {preco},
  "tendencia_geral": "alta|baixa|lateral",
  "sinal_geral": "COMPRA|VENDA|NEUTRO|AGUARDAR",
  "forca_sinal": "Fraco|Moderado|Forte",
  "projecoes": {{
    "3_meses": {{"minimo": X, "maximo": Y, "central": Z, "confianca": "baixa|media|alta"}},
    "6_meses": {{"minimo": X, "maximo": Y, "central": Z, "confianca": "baixa|media|alta"}},
    "12_meses": {{"minimo": X, "maximo": Y, "central": Z, "confianca": "baixa|media|alta"}},
    "24_meses": {{"minimo": X, "maximo": Y, "central": Z, "confianca": "baixa|media|alta"}},
    "36_meses": {{"minimo": X, "maximo": Y, "central": Z, "confianca": "baixa|media|alta"}},
    "48_meses": {{"minimo": X, "maximo": Y, "central": Z, "confianca": "baixa|media|alta"}},
    "60_meses": {{"minimo": X, "maximo": Y, "central": Z, "confianca": "baixa|media|alta"}}
  }},
  "suportes": [X, Y],
  "resistencias": [X, Y],
  "stop_loss_sugerido": X,
  "alvo_primario": X,
  "score_bullish": 0-100
}}
**[/JSON_DADOS]**

Depois do JSON, análise narrativa detalhada:
1. **Análise Técnica ICE KC** - padrões gráficos, níveis críticos, estrutura de futuros
2. **Oferta e Demanda** - safra brasileira (bienal), colombiana, etíope, hondurenha
3. **Impacto Climático** - geadas em MG/SP, seca, El Niño, floração
4. **Projeções 5 Anos** - justificativa completa para 3m, 6m, 1a, 2a, 3a, 4a e 5a
5. **Tendências de Consumo** - specialty coffee, cafés de origem, mercados emergentes
6. **Fatores de Risco** - climáticos, cambiais, geopolíticos, logísticos
7. **Diferencial de Preço** - relação com Conilon/Robusta (spread ICE-LIFFE)
8. **Recomendação** - para produtores, exportadores, traders e especuladores"""


def extract_json_from_analysis(text: str) -> dict:
    """Extrai o bloco JSON estruturado da resposta do Claude."""
    import re
    pattern = r'\[JSON_DADOS\](.*?)\[/JSON_DADOS\]'
    match = re.search(pattern, text, re.DOTALL)
    if match:
        json_str = match.group(1).strip()
        # Remove markdown bold markers
        json_str = json_str.replace("**", "").strip()
        try:
            return json.loads(json_str)
        except json.JSONDecodeError:
            # Try to fix common issues
            json_str = re.sub(r'//.*', '', json_str)
            try:
                return json.loads(json_str)
            except Exception:
                pass
    return {}


# ─────────────────────────────────────────────────────────────
#  ANÁLISE COM CLAUDE (STREAMING)
# ─────────────────────────────────────────────────────────────

def run_analysis_stream(product_id: str):
    """
    Generator que produz eventos SSE com a análise completa.
    Cada yield retorna uma string JSON para ser enviada como SSE.
    """
    import anthropic

    ANTHROPIC_API_KEY = _get_api_key()
    if not ANTHROPIC_API_KEY:
        yield json.dumps({"tipo": "erro", "mensagem": "ANTHROPIC_API_KEY não configurada no .env"})
        return

    config = PRODUCTS.get(product_id)
    if not config:
        yield json.dumps({"tipo": "erro", "mensagem": f"Produto desconhecido: {product_id}"})
        return

    # 1. Coletar dados
    yield json.dumps({"tipo": "status", "mensagem": f"Coletando dados de mercado para {config['nome']}..."})

    try:
        data = collect_data(product_id)
    except Exception as e:
        yield json.dumps({"tipo": "erro", "mensagem": f"Erro ao coletar dados: {e}"})
        return

    preco = data.get("preco_atual")
    if preco:
        yield json.dumps({"tipo": "preco", "valor": preco, "moeda": config["moeda"]})

    # 2. Dados de mercado coletados
    yield json.dumps({"tipo": "dados_mercado", "dados": {
        "preco": preco,
        "technicals": data.get("technicals", {}),
        "fundamentals": data.get("fundamentals", {}),
        "extras": {
            k: v for k, v in data.get("extras", {}).items()
            if k not in ["clima"]  # clima é grande, enviamos separado
        },
    }})

    if data.get("extras", {}).get("clima"):
        yield json.dumps({"tipo": "clima", "dados": data["extras"]["clima"]})

    # 3. Iniciar análise IA
    yield json.dumps({"tipo": "status", "mensagem": "Analisando com Claude Opus (IA)..."})

    # Construir prompt
    if config["tipo"] == "commodity" and product_id == "cafe_conilon":
        system_prompt = SYSTEM_COFFEE
        user_prompt = build_coffee_prompt(data)
    elif config["tipo"] == "commodity_yf" and product_id == "cafe_arabica":
        system_prompt = SYSTEM_ARABICA
        user_prompt = build_arabica_prompt(data)
    elif config["tipo"] == "commodity_yf" and product_id == "petroleo_wti":
        system_prompt = SYSTEM_OIL
        user_prompt = build_oil_prompt(data)
    elif config["tipo"] == "crypto":
        system_prompt = SYSTEM_CRYPTO
        user_prompt = build_crypto_prompt(data, product_id)
    else:
        system_prompt = SYSTEM_CRYPTO
        user_prompt = build_crypto_prompt(data, product_id)

    # 4. Streaming da análise
    client = anthropic.Anthropic(api_key=_get_api_key())
    full_text = ""

    try:
        with client.messages.stream(
            model="claude-sonnet-4-6",
            max_tokens=6000,
            system=system_prompt,
            messages=[{"role": "user", "content": user_prompt}],
        ) as stream:
            for text in stream.text_stream:
                full_text += text
                yield json.dumps({"tipo": "texto", "conteudo": text})

        # 5. Extrair JSON estruturado
        structured = extract_json_from_analysis(full_text)
        if structured:
            yield json.dumps({"tipo": "estruturado", "dados": structured})

        # 6. Texto sem o bloco JSON
        import re
        clean_text = re.sub(r'\*?\*?\[JSON_DADOS\].*?\[/JSON_DADOS\]\*?\*?', '', full_text, flags=re.DOTALL).strip()

        # 7. Salvar no banco (via callback)
        yield json.dumps({
            "tipo": "completo",
            "mensagem": "Análise concluída com sucesso",
            "save_data": {
                "produto": product_id,
                "preco": preco,
                "texto_completo": full_text,
                "texto_limpo": clean_text,
                "estruturado": structured,
                "technicals": data.get("technicals", {}),
                "timestamp": datetime.now().isoformat(),
            }
        })

    except anthropic.AuthenticationError:
        yield json.dumps({"tipo": "erro", "mensagem": "Chave API inválida. Verifique ANTHROPIC_API_KEY no .env"})
    except anthropic.RateLimitError:
        yield json.dumps({"tipo": "erro", "mensagem": "Limite de rate atingido. Aguarde alguns minutos."})
    except Exception as e:
        yield json.dumps({"tipo": "erro", "mensagem": f"Erro na análise IA: {str(e)}"})
