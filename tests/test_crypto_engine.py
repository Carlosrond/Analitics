"""Testes com entradas conhecidas para o motor cripto e as rotas da carteira.

Rodar: python -m unittest discover -s tests -v
Não acessam a internet: as funções de rede são substituídas por dados fixos.
"""
import importlib
import os
import sys
import tempfile
import unittest
from unittest import mock

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import crypto_engine as ce  # noqa: E402


def _df_from_closes(closes, start="2024-01-01", freq="D", spread=0.0):
    idx = pd.date_range(start, periods=len(closes), freq=freq, tz="UTC")
    c = pd.Series(closes, index=idx, dtype=float)
    return pd.DataFrame({"o": c.shift(1).fillna(c), "h": c * (1 + spread), "l": c * (1 - spread), "c": c, "v": 1.0})


class TestIndicadores(unittest.TestCase):
    def test_rsi_calculado_a_mao(self):
        # n=2, fechamentos 10, 11, 10, 12 -> variações +1, -1, +2
        # 1º RSI: ganho médio (1+0)/2=0,5; perda média (0+1)/2=0,5 -> RS=1 -> RSI=50
        # 2º RSI (Wilder): ganho (0,5*1+2)/2=1,25; perda (0,5*1+0)/2=0,25 -> RS=5 -> RSI=83,33
        r = ce.rsi(pd.Series([10.0, 11.0, 10.0, 12.0]), n=2)
        self.assertTrue(np.isnan(r.iloc[1]))
        self.assertAlmostEqual(r.iloc[2], 50.0)
        self.assertAlmostEqual(r.iloc[3], 100 - 100 / 6)

    def test_rsi_igual_a_biblioteca_ta(self):
        try:
            import ta
        except ImportError:
            self.skipTest("biblioteca ta não instalada")
        rng = np.random.default_rng(3)
        s = pd.Series(100 * np.exp(np.cumsum(rng.normal(0, 0.02, 600))))
        diff = (ce.rsi(s) - ta.momentum.RSIIndicator(s, 14).rsi()).iloc[200:].abs().max()
        self.assertLess(diff, 0.001)  # mesmas médias de Wilder depois do aquecimento

    def test_rsi_extremos(self):
        self.assertEqual(ce.rsi(pd.Series(range(1, 40))).iloc[-1], 100.0)
        self.assertAlmostEqual(ce.rsi(pd.Series(range(40, 1, -1))).iloc[-1], 0.0)

    def test_bollinger_valores_conhecidos(self):
        c = pd.Series(range(1, 21), dtype=float)
        mid, up, lo, pct_b, width = ce.bollinger(c)
        sd = np.sqrt((20 ** 2 - 1) / 12)  # desvio-padrão populacional de 1..20
        self.assertAlmostEqual(mid.iloc[-1], 10.5)
        self.assertAlmostEqual(up.iloc[-1], 10.5 + 2 * sd)
        self.assertAlmostEqual(lo.iloc[-1], 10.5 - 2 * sd)
        self.assertAlmostEqual(pct_b.iloc[-1], (20 - lo.iloc[-1]) / (up.iloc[-1] - lo.iloc[-1]))

    def test_fibonacci_alta_e_queda(self):
        alta = _df_from_closes(np.linspace(100, 200, 50))
        f = ce.fibonacci(alta, 50)
        self.assertEqual(f["direcao"], "alta")
        precos = {n["razao"]: n["preco"] for n in f["niveis"]}
        self.assertAlmostEqual(precos[0.618], 200 - 100 * 0.618)
        self.assertAlmostEqual(precos[0.5], 150)
        queda = _df_from_closes(np.linspace(200, 100, 50))
        f = ce.fibonacci(queda, 50)
        self.assertEqual(f["direcao"], "queda")
        self.assertAlmostEqual({n["razao"]: n["preco"] for n in f["niveis"]}[0.382], 100 + 100 * 0.382)

    def test_suporte_onde_o_preco_bateu_varias_vezes(self):
        # Preço oscila entre 100 e 130 várias vezes e termina em 115
        ciclo = list(np.linspace(130, 100, 15)) + list(np.linspace(100, 130, 15))
        closes = ciclo * 6 + list(np.linspace(130, 115, 8))
        d = _df_from_closes(closes, spread=0.002)
        w = d.resample("W-MON").agg({"o": "first", "h": "max", "l": "min", "c": "last", "v": "sum"}).dropna()
        sup, res = ce.build_levels(d, w, 115.0, [])
        self.assertTrue(sup, "deveria achar suporte")
        self.assertTrue(res, "deveria achar resistência")
        self.assertAlmostEqual(sup[0]["centro"], 100, delta=2)
        self.assertAlmostEqual(res[0]["centro"], 130, delta=2.6)
        self.assertEqual(sup[0]["nome"], "S1")
        self.assertLess(sup[0]["distancia_pct"], 0)

    def test_projecao_sem_historico_suficiente(self):
        self.assertIsNone(ce.projections(pd.Series([1.0, 2.0, 3.0]), 3.0))

    def test_projecao_simetrica_em_log(self):
        rng = np.random.default_rng(1)
        c = pd.Series(100 * np.exp(np.cumsum(rng.normal(0, 0.02, 300))))
        p = ce.projections(c, 100.0)
        f30 = next(f for f in p["faixas"] if f["dias"] == 30)
        self.assertAlmostEqual(f30["max_68"] * f30["min_68"], 100.0 ** 2, places=6)
        self.assertLess(f30["min_95"], f30["min_68"])


class TestSinal(unittest.TestCase):
    def _ind(self, **kw):
        base = dict(preco=100.0, sma200=80.0, sma50=90.0, sma200w=70.0, ema21=95.0, macd_hist=1.0,
                    rsi=55.0, rsi_semanal=55.0, bb_pct_b=0.6)
        base.update(kw)
        return base

    def test_tendencia_de_alta_sem_exagero_e_compra(self):
        sup = [{"centro": 95.0}]
        res = [{"centro": 115.0}]
        s = ce.compute_signal(self._ind(), (sup, res), 50, {"valor": 0.0, "n_moeda": 0, "n_mercado": 0}, 50, "BTC")
        self.assertGreaterEqual(s["score"], 15)
        self.assertTrue(s["sinal"].startswith("COMPRA"))
        self.assertEqual(sum(f["peso"] for f in s["fatores"]), 95)  # sem dominância para o BTC

    def test_queda_forte_sem_sobrevenda_e_venda(self):
        ind = self._ind(sma200=130.0, sma50=120.0, sma200w=140.0, ema21=110.0, macd_hist=-1.0, rsi=45.0, bb_pct_b=0.4)
        s = ce.compute_signal(ind, ([{"centro": 90.0}], [{"centro": 103.0}]), 60, {"valor": -0.5, "n_moeda": 3, "n_mercado": 10}, 50, "BTC")
        self.assertLessEqual(s["score"], -15)
        self.assertTrue(s["sinal"].startswith("VENDA"))

    def test_baixa_com_sobrevenda_tem_confianca_baixa(self):
        ind = self._ind(sma200=130.0, sma50=120.0, sma200w=140.0, ema21=110.0, macd_hist=-1.0, rsi=12.0, rsi_semanal=25.0, bb_pct_b=-0.2)
        s = ce.compute_signal(ind, ([{"centro": 97.0}], [{"centro": 112.0}]), 9, {"valor": 0.0, "n_moeda": 0, "n_mercado": 0}, 52, "BTC")
        self.assertLess(s["score_tendencia"], 0)
        self.assertGreater(s["score_momento"], 0)
        self.assertEqual(s["confianca"], "baixa")
        self.assertIn("repique", s["leitura"])

    def test_dominancia_so_pesa_em_altcoin(self):
        ind = self._ind()
        btc = ce.compute_signal(ind, ([], []), 50, None, 60, "BTC")
        sol = ce.compute_signal(ind, ([], []), 50, None, 60, "SOL")
        self.assertNotIn("Dominância BTC", [f["fator"] for f in btc["fatores"]])
        self.assertIn("Dominância BTC", [f["fator"] for f in sol["fatores"]])
        self.assertLess(sol["score"], btc["score"])


class TestNoticias(unittest.TestCase):
    def test_tom_e_temas(self):
        self.assertGreater(ce.score_text("Bitcoin ETF inflows surge to record high"), 0.2)
        self.assertLess(ce.score_text("Exchange hacked as prices plunge"), -0.2)
        self.assertLess(ce.score_text("Bitcoin despenca e mercado entra em pânico"), -0.2)
        self.assertEqual(ce.score_text("Weekly newsletter"), 0.0)
        self.assertIn("Juros / Fed", ce.detect_topics("Fed signals rate hike in December"))
        self.assertIn("Segurança", ce.detect_topics("Quantum computing threat to wallets"))

    def test_moedas_citadas_sem_falso_positivo(self):
        self.assertEqual(ce.detect_coins("Ethereum and Solana rally"), ["ETH", "SOL"])
        self.assertNotIn("ETH", ce.detect_coins("Something else entirely"))
        self.assertNotIn("BTC", ce.detect_coins("Rebtcoin"))  # 'btc' dentro de outra palavra não conta


class TestCarteiraRotas(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        os.environ["DB_PATH"] = os.path.join(cls.tmp.name, "teste.db")
        os.environ.pop("APP_PASSWORD", None)
        import app as app_module
        cls.app_module = importlib.reload(app_module)
        cls.client = cls.app_module.app.test_client()

    @classmethod
    def tearDownClass(cls):
        os.environ.pop("DB_PATH", None)
        cls.tmp.cleanup()

    def test_fluxo_criar_editar_excluir(self):
        mercado = {"fear_greed": {"valor": 50}, "usd_brl": {"valor": 5.0}}
        with mock.patch.object(ce, "get_market_overview", return_value=mercado):
            r = self.client.get("/api/carteira")
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.get_json()["linhas"], [])  # estado vazio

            r = self.client.post("/api/carteira", json={"coingecko_id": "bitcoin", "simbolo": "btc", "nome": "Bitcoin",
                                                        "quantidade": "0,5", "preco_medio": "60000"})
            self.assertEqual(r.status_code, 201)
            pid = r.get_json()["id"]

            # reabre: o registro persiste com os valores normalizados
            linhas = self.client.get("/api/carteira?analise=0").get_json()["linhas"]
            self.assertEqual(len(linhas), 1)
            self.assertEqual(linhas[0]["posicao"]["simbolo"], "BTC")
            self.assertEqual(linhas[0]["posicao"]["quantidade"], 0.5)

            r = self.client.put(f"/api/carteira/{pid}", json={"quantidade": 2, "preco_medio": None})
            self.assertEqual(r.status_code, 200)
            pos = self.client.get("/api/carteira?analise=0").get_json()["linhas"][0]["posicao"]
            self.assertEqual(pos["quantidade"], 2.0)
            self.assertIsNone(pos["preco_medio"])

            self.assertEqual(self.client.delete(f"/api/carteira/{pid}").status_code, 200)
            self.assertEqual(self.client.delete(f"/api/carteira/{pid}").status_code, 404)

    def test_validacoes(self):
        casos = [
            {"coingecko_id": "bitcoin", "simbolo": "BTC", "quantidade": 0},
            {"coingecko_id": "bitcoin", "simbolo": "BTC", "quantidade": "abc"},
            {"coingecko_id": "x'; drop table carteira;--", "simbolo": "BTC", "quantidade": 1},
            {"coingecko_id": "bitcoin", "simbolo": "<b>", "quantidade": 1},
            {"coingecko_id": "bitcoin", "simbolo": "BTC", "quantidade": 1, "preco_medio": -1},
            {"coingecko_id": "bitcoin", "simbolo": "BTC", "quantidade": "nan"},
        ]
        for c in casos:
            r = self.client.post("/api/carteira", json=c)
            self.assertEqual(r.status_code, 400, c)
            self.assertIn("erro", r.get_json())
        self.assertEqual(self.client.get("/api/cripto/ativo?id=bitcoin&simbolo=%3Cx%3E").status_code, 400)

    def test_senha_opcional(self):
        with mock.patch.dict(os.environ, {"APP_PASSWORD": "segredo"}):
            self.assertEqual(self.client.get("/api/carteira?analise=0").status_code, 401)
            self.assertEqual(self.client.get("/healthz").status_code, 200)
            ok = self.client.get("/healthz", auth=("qualquer", "segredo"))
            self.assertEqual(ok.status_code, 200)
            errada = self.client.get("/api/products", auth=("qualquer", "errada"))
            self.assertEqual(errada.status_code, 401)
            certa = self.client.get("/api/products", auth=("qualquer", "segredo"))
            self.assertEqual(certa.status_code, 200)

    def test_json_sem_nan(self):
        r = self.app_module._json({"a": float("nan"), "b": [float("inf"), 1.5], "c": np.float64(2.0)})
        self.assertEqual(r.get_json(), {"a": None, "b": [None, 1.5], "c": 2.0})


class TestCoinMarketCap(unittest.TestCase):
    """Formato das respostas conforme a documentação pública da API da CMC."""

    def setUp(self):
        ce.clear_cache()

    def tearDown(self):
        ce.clear_cache()

    def test_cotacoes_cmc_escolhe_moeda_de_melhor_rank(self):
        resposta = {"data": {"BTC": [
            {"symbol": "BTC", "cmc_rank": 1, "quote": {"USD": {"price": 41000.5, "percent_change_24h": -19.2,
             "percent_change_7d": -26.9, "percent_change_30d": -46.0, "market_cap": 8.1e11, "volume_24h": 9e10}}},
            {"symbol": "BTC", "cmc_rank": 3500, "quote": {"USD": {"price": 0.01}}},  # token homônimo
        ]}}
        with mock.patch.dict(os.environ, {"CMC_API_KEY": "teste"}), \
                mock.patch.object(ce, "_cmc_get", return_value=resposta) as cmc, \
                mock.patch.object(ce, "_quotes_coingecko") as cg:
            q = ce.get_quotes([{"id": "bitcoin", "simbolo": "BTC"}])
        cmc.assert_called_once()
        cg.assert_not_called()
        self.assertEqual(q["bitcoin"]["preco"], 41000.5)
        self.assertEqual(q["bitcoin"]["fonte"], "CoinMarketCap")
        self.assertEqual(q["bitcoin"]["var_24h"], -19.2)

    def test_cmc_falha_e_usa_coingecko(self):
        with mock.patch.dict(os.environ, {"CMC_API_KEY": "teste"}), \
                mock.patch.object(ce, "_cmc_get", side_effect=RuntimeError("401")), \
                mock.patch.object(ce, "_quotes_coingecko", return_value={"bitcoin": {"preco": 1.0, "fonte": "CoinGecko"}}):
            q = ce.get_quotes([{"id": "bitcoin", "simbolo": "BTC"}])
        self.assertEqual(q["bitcoin"]["fonte"], "CoinGecko")

    def test_global_cmc(self):
        resposta = {"data": {"btc_dominance": 52.7, "eth_dominance": 10.0, "quote": {"USD": {
            "total_market_cap": 1.6e12, "total_volume_24h": 2.2e11,
            "total_market_cap_yesterday_percentage_change": -15.5, "stablecoin_market_cap": 2.4e11}}}}
        with mock.patch.object(ce, "_cmc_get", return_value=resposta):
            g = ce._global_cmc()
        self.assertEqual(g["dominancia_btc"], 52.7)
        self.assertAlmostEqual(g["dominancia_stablecoins"], 15.0)
        self.assertEqual(g["var_market_cap_24h"], -15.5)

    def test_sem_chave_nao_chama_cmc(self):
        with mock.patch.dict(os.environ, {"CMC_API_KEY": ""}), \
                mock.patch.object(ce, "_cmc_get") as cmc, \
                mock.patch.object(ce, "_quotes_coingecko", return_value={}):
            ce.get_quotes([{"id": "bitcoin", "simbolo": "BTC"}])
        cmc.assert_not_called()


class TestConselhoDaPosicao(unittest.TestCase):
    def test_concentracao_e_stablecoin(self):
        an = {"preco": 100.0, "sinal": {"sinal": "NEUTRO"}, "operacional": {"stop": 90.0, "alvo_1": 110.0},
              "indicadores": {"rsi": 50}}
        txt = ce.position_advice(an, 1, 80, 75)
        self.assertIn("Manter", txt)
        self.assertIn("75% da carteira", txt)
        self.assertIn("Stablecoin", ce.position_advice({"estavel": True}, 1, 1, 10))


if __name__ == "__main__":
    unittest.main()
