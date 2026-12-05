# Analitics

Analitics de café, cripto etc.

O app tem seis abas:

| Aba | O que faz |
|---|---|
| **Carteira** | Você cadastra seus ativos (quantidade e preço médio) e vê o valor em US$ e R$, o resultado, a tendência, o RSI, o **sinal** (compra / neutro / venda) e uma **sugestão de ação** com zona de compra, stop e alvo. |
| **Análise do ativo** | Gráfico diário com Bandas de Bollinger, médias de 50/200 dias, suportes e resistências, Fibonacci e projeção com cenários simulados. Mostra qual nível (suporte ou resistência) deve ser tocado primeiro e, no BTC, o ciclo do halving. Inclui RSI, os fatores que formam o sinal, indicadores, plano operacional e notícias da moeda. |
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

## Publicar na sua VPS (acesso pelo celular, de qualquer lugar)

O app roda em Docker, com **HTTPS automático** (Caddy + Let's Encrypt) e **senha**. A carteira fica na pasta `dados/` da VPS e sobrevive a atualizações.

**Você precisa de:** uma VPS Linux (Ubuntu ou Debian) com as portas **80** e **443** liberadas, e acesso por SSH.

1. **Instale o Docker na VPS** (uma vez só):
   ```
   curl -fsSL https://get.docker.com | sh
   ```
2. **Baixe o projeto:**
   ```
   git clone https://github.com/Carlosrond/Analitics.git
   cd Analitics
   ```
   O repositório é privado: o Git vai pedir seu usuário do GitHub e um **token** (crie em GitHub → Settings → Developer settings → Personal access tokens) no lugar da senha.
3. **Crie o arquivo de configuração:**
   ```
   cp .env.example .env
   nano .env
   ```
   Preencha pelo menos:
   - `APP_PASSWORD=` uma senha forte (o celular vai pedir).
   - `DOMINIO=` o endereço do app. **Sem domínio próprio**, use o IP da VPS com sslip.io. Exemplo: se o IP é `203.0.113.10`, coloque `DOMINIO=analitics.203.0.113.10.sslip.io`. É grátis e o HTTPS é gerado sozinho.
   - `ANTHROPIC_API_KEY=` e `CMC_API_KEY=`, se for usar.

   Salve com Ctrl+O, Enter e Ctrl+X.
4. **Suba o app:**
   ```
   docker compose up -d --build
   ```
5. **Abra no celular:** `https://analitics.203.0.113.10.sslip.io`, com o seu IP. Digite a senha do `.env` **uma vez**: o aparelho fica conectado (veja "Login salvo" abaixo).
6. **Vire um "app" na tela do celular:**
   - Android (Chrome): menu ⋮ → **Adicionar à tela inicial**.
   - iPhone (Safari): botão compartilhar → **Adicionar à Tela de Início**.

**Para atualizar depois:**
```
cd Analitics && git pull && docker compose up -d --build
```

**Comandos úteis:**

| Para… | Rode |
|---|---|
| ver se está no ar | `docker compose ps` (o app deve aparecer como `healthy`) |
| ver o que está acontecendo | `docker compose logs -f app` |
| fazer backup da carteira | copie a pasta `dados/` |

**Se a VPS já usa as portas 80/443** (por exemplo, com nginx):
1. No `.env`, coloque `DOMINIO=localhost`.
2. Suba só o app com `docker compose up -d --build app`. Ele fica em `127.0.0.1:8000`.
3. Aponte o seu nginx para esse endereço.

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

## Login salvo

Com `APP_PASSWORD` definida, o app mostra uma tela de senha. Você entra **uma vez** em cada aparelho e ele fica conectado:

- O login vale por **365 dias** e o prazo **renova a cada uso** (mude com `SESSAO_DIAS`).
- Continua valendo depois de reiniciar ou atualizar o app: a chave que assina o login fica no arquivo `dados/.secret_key` da VPS.
- O gerenciador de senhas do celular (Google, iCloud) também oferece salvar a senha.
- Para **desconectar um aparelho**, toque no botão **Sair** (ícone de porta, no topo).
- Para **desconectar todos** (ex.: perdeu o celular), troque a `APP_PASSWORD` no `.env` e rode `docker compose up -d`.

## Como a projeção é feita

| Parte | O que é | Teste no histórico |
|---|---|---|
| **Tendência média** (tracejado) | Impulso de 6 meses (peso 1/4) + sinal de hoje | Faixa de 80% acertou 79% (1 mês) e 91% (3 meses) |
| **Freio da elasticidade** | Com o preço mais de ~30% longe da média de 200 dias, o rumo é freado | Ajustado até 2021; de 2022 em diante não piorou em nenhum caso |
| **Cenários** (linhas cheias) | 1.000 caminhos montados com trechos reais de 10 dias da própria moeda; mostra o central, o otimista e o pessimista | O vaivém tem a mesma volatilidade da moeda |
| **Próximo nível** | Em quantos cenários o preço toca primeiro o S1 ou o R1 | Quando indicou 55%, aconteceu ~57% das vezes; o nível indicado veio primeiro em 58% |
| **Ciclo do halving** (só BTC) | O que o BTC fez nos ciclos anteriores no mesmo ponto | Somar à projeção melhorou só 1,7% e acertou em 2 de 5 anos: fica só como informação |

## Segurança

- Defina `APP_PASSWORD` se publicar o app na internet. O login fica num cookie protegido (só HTTPS, inacessível a scripts).
- O `.env` está no `.gitignore`: nunca envie suas chaves para o GitHub.
- No plano grátis do Render, o disco é apagado a cada novo deploy, então a carteira (SQLite) se perde. Para manter os dados, use um **Disk** do Render apontado por `DB_PATH`, ou rode o app no seu computador.

## Testes

```
python -m unittest discover -s tests -v
```

Os testes conferem os indicadores com entradas conhecidas (RSI calculado à mão e comparado com a biblioteca `ta`, Bollinger, Fibonacci, suportes), as regras do sinal, a classificação de notícias e a carteira (gravar, editar, excluir, validações e senha), sem acessar a internet.
