---
name: aceite-de-entrega
description: Guia a implementação e a revisão de mudanças em Analitics. Use para validar regras, persistência, acesso e experiência visual e registrar as evidências na PR.
---

# Aceite de entrega em Analitics

**Responsável pela entrega.** Identifique o usuário, a jornada e o resultado pedido. Escolha o menor caminho que entregue esse resultado. Combine o critério de aceite antes de implementar e aplique as convenções deste repositório.

**Executor funcional e de dados.** Implemente a regra e confira um caso normal e uma exceção relevante. Para gravações, reabra o registro e confira persistência, escopo e permissões quando aplicável. Para números, confronte a entrada conhecida e o resultado. Registre o teste executado e o que observou.

**Segundo executor, visual e UX.** Quando a mudança afetar a experiência, acione `revisor-ux` no Claude Code ou atribua uma revisão independente equivalente no Codex. A pessoa ou agente que revisa deve observar a tela renderizada no perfil e no tamanho pertinentes. Dê prioridade à ação principal, aos números essenciais e ao acesso ao detalhe. Use dados de teste. Se a prévia não estiver disponível, registre a pendência e mantenha o aceite visual em aberto.

## Aplicação no projeto

Se uma mudança afetar um indicador, confira um caso de entrada conhecido em `analyzer.py` e o valor apresentado pela aplicação Flask em `app.py`. Confira também o estado sem observações. Para a tela, use dados fictícios e registre a data ou o período exibido.

Use `python -m py_compile app.py analyzer.py` para sintaxe e um cenário de execução isolado para verificar o comportamento alterado.

Para alterações nos indicadores ou nas cotações da carteira cripto, confira o cálculo em `crypto_engine.py`. Rode `python -m unittest discover -s tests -v` com as séries fictícias e os provedores simulados de `tests/test_crypto_engine.py`. Para RSI, compare com a série calculada à mão. Ao mudar a origem dos preços, confira o preço e a fonte retornados tanto na consulta bem-sucedida quanto na falha da CoinMarketCap com retorno pela CoinGecko.

Ao mudar `projections`, confira o contrato de `faixas` no teste de regressão e na tela de análise. Com uma série sintética de preços variados, a faixa de 50% deve ficar dentro da de 80%, ambas centradas em escala logarítmica na mediana do prazo. No gráfico e no card, compare a mesma data e o mesmo horizonte. Exercite também uma série de 201 fechamentos idênticos: a carteira deve continuar permitindo consultar a análise do ativo quando a volatilidade é zero. [Casos identificados na revisão da PR #7](https://github.com/Carlosrond/Analitics/pull/7#discussion_r4811765545).

Na simulação de 180 dias, use a mesma série sintética duas vezes. Confira que os caminhos se repetem, que o central termina junto à mediana da tabela e que os extremos terminam dentro da faixa de 80%. Na prévia, confira os valores ao tocar numa data futura. O quadro de halving é informativo e exclusivo do BTC. [Cenários e revisão de BTC e ETH na PR #8](https://github.com/Carlosrond/Analitics/pull/8).

Para alterações nas posições, use um `DB_PATH` temporário. Crie uma posição fictícia, reabra e confronte o valor exibido com preço × quantidade. Edite e exclua a posição e confira o total restante. [Implementação e testes da carteira na PR #2](https://github.com/Carlosrond/Analitics/pull/2/files).

Ao mudar o resumo da carteira, use duas posições com cotação, uma com preço médio conhecido e outra marcada como “não sei”. Ambas entram no patrimônio. Calcule o ganho ou a perda em dólares e em percentual usando apenas as posições que tenham cotação e custo conhecidos. Altere a quantidade da posição sem custo: o patrimônio deve mudar e o resultado deve permanecer igual.

Ao alterar “Somar à posição atual”, percorra os três passos com dados fictícios. Some 0,01 BTC a US$ 50.000 a uma posição de 0,05 BTC a US$ 60.000. Na confirmação e após reabrir, confira 0,06 BTC com preço médio ponderado de aproximadamente US$ 58.333,33. [Correção do resultado e cenário de soma na PR #6](https://github.com/Carlosrond/Analitics/pull/6).

## Registro na PR

O check **Conferir evidências da PR** calcula uma assinatura do conteúdo alterado. Ao abrir a PR ele informa as linhas exigidas. Após a conferência real, preencha na descrição uma linha por resultado, fora de comentários HTML e blocos de código.

- `Funcional verificado: ASSINATURA | teste ou cenário exercitado | resultado observado`
- `UX conferida: ASSINATURA | nome do revisor | tela, perfil e largura | resultado observado e referência quando disponível`

Se a mudança em dados, regra ou configuração alterar indiretamente uma tela, acrescente `Impacto visual: sim` em linha própria. O responsável pela entrega faz essa avaliação em cada PR. Uma nova mudança de produto exige atualizar as evidências. Edições apenas nas orientações preservam a assinatura do produto. Para conferir localmente, rode `python3 .claude/skills/aceite-de-entrega/scripts/aceite.py --base origin/main --head HEAD --corpo descricao-da-pr.md`. Para integrar, confira o resultado deste check e das verificações existentes.

## Aprendizado após o merge

Quando uma correção revelar uma orientação que será usada de novo, procure a regra ou skill que já trata do assunto. Vincule o ajuste ao caso, teste ou decisão e registre os limites da regra. Se a orientação já existia, confira por que o agente deixou de acioná-la. Na próxima ocorrência, procure evidência de uso real. A curadoria propõe os ajustes em PR própria.
