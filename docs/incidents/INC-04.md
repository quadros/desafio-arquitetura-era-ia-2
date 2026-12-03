# INC-04: o custo com IA mais que triplicou, sem nenhum erro

Relato: [`incidents/INC-04-custo-sem-erro.md`](../../incidents/INC-04-custo-sem-erro.md)

## Reprodução (aplicação recebida)

```
curl -s -X POST localhost:8090/admin/reset
ask tok-daniela "Qual a operadora do plano de saúde?"
ask tok-daniela "As férias coletivas são descontadas do saldo?"
curl -s "localhost:8090/admin/calls?last=10"
curl -s localhost:8090/admin/usage
```

## O que foi observado

As duas respostas vêm do modelo, corretas. Em `/admin/calls`:

```
task     input_tokens  cached_tokens  cost_usd    duration_ms
answer   1643          0              0.0045175   1370
answer   1645          0              0.0044625   1311
```

Cerca de 1.440 dos ~1.645 tokens de entrada de cada chamada são o manual fixo do assistente (o `MANUAL` de `prompt.py` tem 5.759 caracteres). Mesmo assim, nenhuma chamada reaproveita o prefixo (`cached_tokens = 0`).

O `app/CHANGELOG.md` explica a data do relato:

```
## 2026-08-12
- O assistente passa a receber a data e a hora atuais no início das instruções do modelo.
```

A tabela do Financeiro tem o mesmo volume de chamadas e o custo diário sobe de US$ 1,59 para US$ 5,43 (3,4x) a partir de 12/08. A conta bate com o provider: com o manual no cache, uma chamada custaria cerca de 237 × 2,50 + 1.408 × 0,25 + 38 × 10,00 = US$ 0,0013. Sem o cache, custa US$ 0,0045, isto é, 3,4x. A latência também sobe, porque o provider soma 0,4 ms por token de entrada que não veio do cache. É o "ficou um pouco mais lento" do relato.

## Causa

O cache de prompt do provider é por prefixo: qualquer caractere diferente no começo da entrada zera o aproveitamento daquele ponto em diante. `app/assistant/prompt.py` coloca o único dado que muda a cada chamada (data e hora com microssegundos) na primeira linha da primeira mensagem:

```python
def system_prompt() -> str:
    now = datetime.now(BRT).isoformat()
    return f"Data e hora atual: {now}\n\n{MANUAL}"
```

A entrada serializada começa com `<|system|>\nData e hora atual: 2026-...T14:34:00.872…`, e duas chamadas divergem já no 30º caractere, muito antes dos 1.024 tokens exigidos.

## Correção

- ADR: [0003: prompt com prefixo estável para o cache do provider](../adr/0003-prompt-com-prefixo-estavel.md)
- A ordem passa a ser do mais estável para o mais volátil: primeiro o manual fixo, depois a data e a hora (fim da mensagem de sistema), e por último a pergunta e o contexto (mensagem do usuário). A feature de 12/08 continua existindo.

## Itens da suíte

- `inc04-prefixo-no-cache-do-provider`: provider resetado, duas perguntas que chegam ao modelo, e a segunda chamada `answer` com `cached_tokens >= 1024`
