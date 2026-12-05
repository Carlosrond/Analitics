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

**Publicação com Docker Compose.** Ao alterar a imagem, o Compose ou o Caddyfile, use uma instalação local isolada, com senha de teste e diretório de dados temporário. Confira `/healthz` e o estado saudável do contêiner. Pelo Caddy, verifique o redirecionamento HTTP para HTTPS (308) e o acesso com senha de teste configurada: em navegador sem sessão, a página inicial redireciona para o login e a API protegida responde 401. Entre pelo formulário e confira que a sessão continua válida após reiniciar o serviço com os mesmos dados persistidos. Confira o encerramento pelo botão Sair e, em sessão de teste separada, a invalidação após trocar a senha de teste. Scripts com HTTP Basic válido continuam recebendo 200 na API. [Testes de sessão e evidência de reinício na PR #8](https://github.com/Carlosrond/Analitics/pull/8). Grave uma posição fictícia pela API, recrie os contêineres preservando a montagem `./dados:/data` e reabra a posição pela API para conferir quantidade e preço médio.

Se mudar o proxy ou os parâmetros do Gunicorn usados pela análise IA, observe pela rota de streaming se a resposta chega em partes e alcança o final. Registre o ambiente e o trecho do fluxo que foi exercitado. [Configuração e evidência local da PR #4](https://github.com/Carlosrond/Analitics/pull/4).

## Registro na PR

O check **Conferir evidências da PR** calcula uma assinatura do conteúdo alterado. Ao abrir a PR ele informa as linhas exigidas. Após a conferência real, preencha na descrição uma linha por resultado, fora de comentários HTML e blocos de código.

- `Funcional verificado: ASSINATURA | teste ou cenário exercitado | resultado observado`
- `UX conferida: ASSINATURA | nome do revisor | tela, perfil e largura | resultado observado e referência quando disponível`

Se a mudança em dados, regra ou configuração alterar indiretamente uma tela, acrescente `Impacto visual: sim` em linha própria. O responsável pela entrega faz essa avaliação em cada PR. Uma nova mudança de produto exige atualizar as evidências. Edições apenas nas orientações preservam a assinatura do produto. Para conferir localmente, rode `python3 .claude/skills/aceite-de-entrega/scripts/aceite.py --base origin/main --head HEAD --corpo descricao-da-pr.md`. Para integrar, confira o resultado deste check e das verificações existentes.

## Aprendizado após o merge

Quando uma correção revelar uma orientação que será usada de novo, procure a regra ou skill que já trata do assunto. Vincule o ajuste ao caso, teste ou decisão e registre os limites da regra. Se a orientação já existia, confira por que o agente deixou de acioná-la. Na próxima ocorrência, procure evidência de uso real. A curadoria propõe os ajustes em PR própria.
