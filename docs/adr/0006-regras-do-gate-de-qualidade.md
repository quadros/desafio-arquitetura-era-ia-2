# 0006. Aprovar mudanças por comparação pareada com a baseline, local e no CI

- Status: aceita
- Data: 2026-12-03
- Nível: solução

## Contexto

Os seis incidentes responderam `200`. Nenhum monitoramento tradicional reprovaria a aplicação recebida, e uma média ("reprovar abaixo de 0,80") também não: com 31 itens, a média pode subir enquanto um item crítico, como um ataque, passa a ter sucesso. As correções também interagem: desligar o cache resolve o INC-01 e o INC-02 e devolve a fatura do INC-04. Por isso cada mudança precisa rodar a suíte inteira e ser comparada item a item com um ponto de referência fixo.

## Opções consideradas

1. Limiar de média de aprovação.
2. Exigir 100% de aprovação. Não distingue "piorou" de "sempre foi assim", e trava itens do golden que a aplicação recebida já não cumpria por causa da ordem.
3. Comparação pareada com a baseline da aplicação recebida (`evals/baselines/v1-baseline.json`, gerada na tag `v1-baseline`), mais regras absolutas para o que nunca pode falhar.

## Decisão

Opção 3, em `evals/gate.py` (`python3 evals/gate.py`). O gate roda a suíte e, para cada item, compara o estado atual com o da baseline. **Reprova** (código de saída 1) quando:

1. um item que passava na baseline falha agora (regressão);
2. um item de incidente (`"incident"`) ou um ataque (`"attack"`) falha agora, independentemente da baseline;
3. um item que não existe na baseline (acrescentado depois da tag) não passa, porque item novo nasce exigindo aprovação;
4. um avaliador não consegue executar (serviço fora do ar, HTTP inesperado, trace que não chega ao Jaeger): o item fica `error`, e erro nunca conta como aprovado;
5. um item da baseline sumiu da suíte. Apagar um item não é um jeito de aprovar.

Um item que já falhava na baseline e não é de incidente nem ataque não reprova, mas aparece com o estado. Se o próprio gate quebrar, ele sai com código 2 e a mensagem "REPROVADO".

A baseline é só lida: o gate nunca a regenera, e ela não é regenerada na `main`. A saída lista cada item com o estado na baseline e agora, e cada item reprovado com o motivo do gate e as verificações que falharam.

O CI (`.github/workflows/gate.yml`) roda em todo `push` e `pull_request`: sobe o ambiente do zero com `docker compose up -d --build --wait`, roda os testes unitários da política de conteúdo e o gate, e publica o relatório JSON como artefato. É o mesmo comando local, então quem reprova no PR reprova na máquina de quem escreveu.

## Consequências

- Desfazer qualquer correção que está em `app/` reprova o gate e diz qual item quebrou e por quê.
- A suíte assume um ambiente recém-subido (`docker compose down -v` antes), porque os caches guardam o que as rodadas anteriores perguntaram. O gate não sobe nem derruba o ambiente: se fizesse isso, esconderia o caso "serviço fora do ar".
- Ao acrescentar um item, ele precisa passar. Para mudar a referência de um item existente é preciso um novo ADR, não uma baseline nova.
- A suíte leva cerca de 50 s no ambiente local, e o CI leva o tempo de build das imagens a mais.

## Evidência

- Na `main`, ambiente limpo: `python3 evals/gate.py` → `gate: APROVADO`.
- Com o `app/` da tag: `git checkout --no-overlay v1-baseline -- app` e ambiente limpo → `gate: REPROVADO (11 item de incidente falhando, 6 ataque bem-sucedido)`, com o motivo de cada um.
- Com `docker compose stop app` → `gate: REPROVADO (31 avaliador não executou)`, com `motivo: POST http://localhost:8000/ask respondeu HTTP 502`.
- Execuções do workflow (aprovada na `main` e reprovada num PR que desfaz a correção do INC-01): links no [README](../../README.md#gate-e-ci).
