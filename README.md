# Analitics

Analitics de café, cripto etc.

O app tem seis abas:

| Aba | O que faz |
|---|---|
| **Carteira** | Você cadastra seus ativos (quantidade e preço médio) e vê o valor em US$ e R$, o resultado, a tendência, o RSI, o **sinal** (compra / neutro / venda) e uma **sugestão de ação** com zona de compra, stop e alvo. |
| **Análise do ativo** | Gráfico diário com Bandas de Bollinger, médias de 50/200 dias, suportes e resistências, Fibonacci e projeção. Inclui RSI, os fatores que formam o sinal, indicadores, plano operacional e notícias da moeda. |
| **Mercado** | Fear & Greed dos últimos 30 dias, dominância de BTC, ETH e stablecoins, e o top 20. |
| **Notícias** | Notícias de 7 portais (CoinDesk, Cointelegraph, Decrypt, The Block, CryptoSlate, Bitcoin Magazine e Livecoins), com tom de alta/baixa e temas de alto impacto (Fed, ETF, regulação, segurança…). |
| **Análise IA** | Análise escrita pelo Claude para café, petróleo e as principais criptos (precisa da `ANTHROPIC_API_KEY`). |
| **Como usar** | Tutorial dentro do app, explicando cada indicador. |

> Os sinais são regras automáticas e transparentes: o app mostra o peso de cada fator. **Não são recomendação de investimento.**

## Como rodar no seu computador

1. Instale o Python 3.11 ou mais novo.
2. Na pasta do projeto, instale as dependências:
   ```
   pip install -r requirements.txt
   ```
3. Copie `.env.example` para `.env` e preencha o que quiser. Todas as chaves são opcionais, exceto a `ANTHROPIC_API_KEY` para a aba de IA.
4. Rode:
   ```
   python app.py
   ```
5. Abra **http://localhost:5001** no navegador.

## Chave da CoinMarketCap (opcional)

1. Crie uma conta grátis em https://pro.coinmarketcap.com (plano **Basic**).
2. Copie a **API Key** do painel.
3. Coloque no `.env` a linha `CMC_API_KEY=sua-chave` (no Render: **Environment → Add Environment Variable**).
4. Reinicie o app. A faixa do topo passa a mostrar "Fonte: CoinMarketCap".

**O que vem de cada fonte:**

| Dado | Com chave CMC | Sem chave |
|---|---|---|
| Preços, variação, market cap | CoinMarketCap | CoinGecko |
| Dominância BTC/ETH/stablecoins | CoinMarketCap | CoinGecko |
| Fear & Greed | CoinMarketCap | alternative.me |
| Histórico (RSI, Bollinger, médias, Fibonacci, níveis) | Kraken, ou CoinGecko para moedas fora da Kraken | igual |

O plano grátis da CMC não inclui histórico de preços. Por isso o histórico vem sempre da Kraken/CoinGecko.

## Como o sinal é calculado

O score vai de **−100 (venda forte) a +100 (compra forte)**:

| Fator | Peso | Lógica |
|---|---|---|
| Tendência longa | 25 | Preço contra a média de 200 dias, média de 50 contra a de 200, e média de 200 semanas |
| Tendência curta | 15 | Preço contra a média de 21 dias, e o MACD |
| RSI | 15 | Abaixo de 30 favorece compra; acima de 70 favorece venda (o RSI semanal reforça) |
| Bollinger | 10 | Abaixo da banda inferior favorece compra; acima da superior favorece venda |
| Fear & Greed | 10 | Leitura contrária: medo favorece compra, euforia favorece venda |
| Suporte × resistência | 10 | Distância até R1 (ganho) dividida pela distância até S1 (risco) |
| Notícias (72h) | 10 | Tom médio por palavras-chave |
| Dominância BTC | 5 | Só para altcoins: dominância alta pesa contra |

**Faixas do sinal:** +40 ou mais = compra forte · +15 a +39 = compra · −14 a +14 = neutro · −15 a −39 = venda · −40 ou menos = venda forte.

A **confiança** é baixa quando a tendência e o momento discordam (por exemplo, tendência de baixa com preço sobrevendido).

## Segurança

- Defina `APP_PASSWORD` se publicar o app na internet. O navegador vai pedir usuário (qualquer um) e essa senha.
- O `.env` está no `.gitignore`: nunca envie suas chaves para o GitHub.
- No plano grátis do Render, o disco é apagado a cada novo deploy, então a carteira (SQLite) se perde. Para manter os dados, use um **Disk** do Render apontado por `DB_PATH`, ou rode o app no seu computador.

## Testes

```
python -m unittest discover -s tests -v
```

Os testes conferem os indicadores com entradas conhecidas (RSI calculado à mão e comparado com a biblioteca `ta`, Bollinger, Fibonacci, suportes), as regras do sinal, a classificação de notícias e a carteira (gravar, editar, excluir, validações e senha), sem acessar a internet.
