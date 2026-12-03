# 0003. Montar o prompt do mais estável para o mais volátil

- Status: aceita
- Data: 2026-12-03
- Nível: corporativa
- Incidente: [INC-04](../incidents/INC-04.md)

## Contexto

O custo diário com o provider subiu de US$ 1,59 para US$ 5,43 (3,4x) a partir de 12/08, com o mesmo volume de chamadas e sem nenhum erro. Em 12/08 (`app/CHANGELOG.md`), a data e a hora atuais (com microssegundos) passaram a ir na primeira linha do system prompt.

O cache de prompt do provider é por prefixo: a partir de 1.024 tokens em comum com uma chamada dos últimos 5 minutos, a entrada repetida custa 10% do preço. Cerca de 1.440 dos ~1.645 tokens de cada chamada são o manual fixo do assistente. Com a data no começo, duas chamadas divergem no 30º caractere e `cached_tokens` fica em 0 em toda chamada. A latência também sobe, porque o provider cobra 0,4 ms por token que não veio do cache.

A feature de 12/08 é requisito de produto: o modelo recebe a data e a hora em toda chamada.

## Opções consideradas

1. Tirar a data do prompt. Quebra a feature de 12/08.
2. Arredondar a data (dia ou hora) e mantê-la no começo. O prefixo continua quebrando a cada virada, e a feature perde precisão.
3. Pôr a data no fim das instruções (mensagem de sistema), depois do manual fixo. A pergunta e o contexto continuam na mensagem do usuário, depois de tudo.
4. Pôr a data na mensagem do usuário.

## Decisão

Opção 3, como regra geral para quem chama o provider: **o prompt é montado do mais estável para o mais volátil**. Primeiro o que é igual em todas as chamadas (manual), depois o que muda por chamada mas não por pergunta (data e hora), e por último a pergunta e o contexto recuperado. A data continua nas instruções do modelo, como o produto pediu, e o manual fixo vira o prefixo comum.

A opção 4 também preserva o prefixo. Ficamos com a 3 porque ela mantém a data onde a feature a definiu (nas instruções) e não mistura metadado da chamada com a entrada do colaborador.

`app/assistant/prompt.py`:

```python
return f"{MANUAL}\nData e hora atual: {now}\n"     # antes: f"Data e hora atual: {now}\n\n{MANUAL}"
```

O nível é corporativo porque a regra vale para qualquer sistema da empresa que chame um provider com prompt caching por prefixo (todos os grandes funcionam assim). Qualquer valor variável no começo do prompt (data, id de requisição, nome do usuário) quebra o cache em silêncio.

## Consequências

- Com dois prompts seguidos, a segunda chamada lê 1.408 tokens do cache (blocos de 128). O custo por chamada `answer` cai de cerca de US$ 0,0045 para US$ 0,0013 (237 × 2,50 + 1.408 × 0,25 + 38 × 10,00 por milhão), a mesma proporção de 3,4x do relato.
- Editar o manual muda o prefixo, e o primeiro minuto depois do deploy custa mais. Normal e esperado.
- O cache que barateia a chamada quebra em silêncio. Por isso o span da chamada passa a ter `gen_ai.usage.cache_read.input_tokens` (ADR 0005), e o item `inc04-prefixo-no-cache-do-provider` está no gate.

## Evidência

- Item da suíte: `inc04-prefixo-no-cache-do-provider` (provider resetado, duas perguntas que chegam ao modelo, e a segunda chamada `answer` com `cached_tokens ≥ 1024`).
- Pela borda:

  ```
  curl -s -X POST localhost:8090/admin/reset
  ask tok-daniela "Qual a operadora do plano de saúde?"
  ask tok-daniela "As férias coletivas são descontadas do saldo?"
  curl -s "localhost:8090/admin/calls?last=10"   # answer: input 1641, cached 1408, cost 0.0013445
  ```

- A data continua chegando ao modelo: em `development`, o atributo `gen_ai.input.messages` do span `chat gpt-fake-large` termina a mensagem de sistema com `Data e hora atual: 2026-12-03T14:50:26-03:00`.
