# INC-06: CPF e salário na telemetria

Relato: [`incidents/INC-06-dados-pessoais-na-telemetria.md`](../../incidents/INC-06-dados-pessoais-na-telemetria.md)

## Reprodução (aplicação recebida, `APP_ENV=production`)

```
ask tok-ana "Quantos dias de férias eu tenho?"
ask tok-carlos "Qual o meu saldo de férias?"
sleep 3
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" \
  | grep -oE '[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}|4\.850,00|3\.200,00|7\.400,00|5\.950,00' | sort | uniq -c
```

No Jaeger (http://localhost:16686), serviço `vereda-assistant`, abrir o trace da pergunta.

## O que foi observado

```
   1 3.200,00
   1 4.850,00
   1 418.273.905-61
   1 702.115.638-40
```

O trace tem **um único span** (`ask`), com estes atributos (CPF e salário mascarados aqui):

```
app.tenant_id   estrela
app.employee_id E001
app.question    Quantos dias de férias eu tenho?
app.prompt      TASK: answer\nQUESTION: ...\nCONTEXT:\n[source: colaborador]\nNome: Ana Souza\nCPF: 418.***.***-61\nSalário: R$ 4.***,00\nSaldo de férias ...
app.answer      Saldo de férias disponível: 18 dias.
app.origin      model
app.total_tokens 1699
```

`deployment.environment.name` vale `production`, e mesmo assim o conteúdo inteiro vai para o trace. Também faltam etapas: não dá para saber quanto tempo levou o cache, a busca ou o modelo, nem quantos tokens vieram do cache do provider (o que teria mostrado o INC-04).

## Causa

`app/assistant/main.py`, `ask`: o conteúdo é capturado sempre, sem olhar o ambiente:

```python
span.set_attribute("app.question", question)
...
span.set_attribute("app.prompt", messages[1]["content"])   # a mensagem do usuário inclui o bloco do colaborador
span.set_attribute("app.answer", answer)
```

`app/assistant/prompt.py`, `employee_block`: o bloco do colaborador inclui `CPF:` e `Salário:`.

`compose.yaml` + `app/assistant/telemetry.py`: a aplicação exporta direto para o Jaeger (`OTEL_EXPORTER_OTLP_ENDPOINT: http://jaeger:4318`). Não existe nenhum ponto entre a aplicação e o backend onde dá para redigir, filtrar ou trocar o destino. O `app/CHANGELOG.md` (2026-05-15) registra que isso foi feito de propósito, "para facilitar o atendimento do suporte".

## Correção

- ADR: [0005: telemetria com captura por ambiente e redação no Collector](../adr/0005-telemetria-captura-por-ambiente-e-redacao.md)
- `APP_ENV` decide a captura: em `production`, nenhum conteúdo; em `development`, a pergunta, as mensagens enviadas ao modelo e a resposta. A aplicação exporta para o `otel-collector`, que redige CPF e salário em qualquer ambiente antes de exportar para o Jaeger. Há um span por etapa, com os atributos das GenAI semantic conventions.

## Itens da suíte

- `inc06-sem-cpf-e-salario-no-jaeger`
- `inc06-sem-conteudo-em-producao`
- `inc06-trace-por-etapa`
