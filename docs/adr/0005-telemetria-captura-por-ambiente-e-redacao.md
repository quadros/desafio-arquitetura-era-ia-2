# 0005. Capturar conteúdo por ambiente na aplicação e redigir dado pessoal no Collector

- Status: aceita
- Data: 2026-12-03
- Nível: corporativa
- Incidente: [INC-06](../incidents/INC-06.md)

## Contexto

A auditoria do DPO achou CPF e salário nos traces do Jaeger de produção, que todo o time de engenharia acessa e que ficam guardados por semanas. A causa: a aplicação grava a pergunta, a mensagem enviada ao modelo (que inclui o bloco do colaborador com `CPF:` e `Salário:`) e a resposta em todo trace, sem olhar o ambiente, e exporta direto para o Jaeger.

Do outro lado, o suporte precisa ver o que o assistente recebeu para investigar reclamações. E o trace tinha um único span: não dava para saber se a falha estava no cache, na busca ou no modelo, nem que o cache do provider tinha parado de funcionar (INC-04).

## Opções consideradas

1. Manter a exportação direta e redigir só na aplicação. Protege do que se sabe hoje, mas não do próximo atributo capturado por engano, e cada aplicação teria que reimplementar a redação.
2. Nunca capturar conteúdo. Resolve o DPO e deixa o suporte sem ferramenta.
3. A aplicação decide a captura pelo ambiente, numa configuração só, e o Collector redige dado pessoal em qualquer ambiente antes de exportar.
4. Pseudonimizar (hash) o dado pessoal na aplicação. Mesmo problema da opção 1, e o hash de um CPF é reversível por força bruta (são só 10^9 combinações).

## Decisão

Opção 3, como política de telemetria para sistemas com IA.

**Instrumentação (aplicação).** Um span por etapa do `/ask`, com o nome do serviço `vereda-assistant`:

| Span | Atributos |
|---|---|
| `ask` (raiz) | `app.tenant_id`, `app.origin`, `app.personal` |
| `cache.exact`, `cache.semantic` | `app.cache.hit`, `app.cache.bypass`, `app.cache.similarity` |
| `embeddings text-embedding-fake` | `gen_ai.operation.name`, `gen_ai.provider.name`, `gen_ai.request.model`, `gen_ai.usage.input_tokens` |
| `hr.get_employee` (pergunta pessoal) | `app.hr.found` |
| `retrieval.search` | `app.retrieval.top_k`, `app.retrieval.documents`, `app.retrieval.similarities` |
| `chat gpt-fake-large` | `gen_ai.operation.name`, `gen_ai.provider.name`, `gen_ai.request.model`, `gen_ai.response.model`, `gen_ai.response.id`, `gen_ai.response.finish_reasons`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.usage.cache_read.input_tokens` |
| `guard.output` | `app.guard.blocked`, `app.guard.rules` |
| `cache.write` | `app.cache.scope_version` |

`app.employee_id` saiu do span raiz: identifica uma pessoa e não é necessário para atribuir custo ou falha.

**Captura de conteúdo (aplicação, uma configuração só).** `APP_ENV` (`config.CAPTURE_CONTENT`) decide:

- `production` (padrão do compose): nenhum conteúdo vai para o trace.
- `development`: `gen_ai.input.messages` (mensagens system e user enviadas ao modelo, incluindo a data e a hora), `gen_ai.output.messages`, `app.question` e `app.answer`.

Toda captura passa por `telemetry.capture_content`, então não existe outro caminho de conteúdo para o trace. Para trocar de ambiente: `APP_ENV=development docker compose up -d --wait app` e, para voltar, `docker compose up -d --wait app`.

**Exportação e redação (Collector).** A aplicação exporta só para o `otel-collector` (`OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4318`), e só ele exporta para o Jaeger. O processor `transform/redact-pii` (`otel/collector.yaml`) redige, em todo atributo de span e de evento e em qualquer ambiente:

- CPF formatado (`\d{3}\.\d{3}\.\d{3}-\d{2}`) e com 11 dígitos;
- valor em reais depois do rótulo `Salário`/`salary` (cobre o texto do prompt, o JSON do hr-fake e o escape `á`).

A aplicação decide o que capturar. O Collector é a última barreira antes do backend e protege inclusive do que alguém capturar por engano amanhã. O destino continua sendo uma escolha reversível no Collector, sem mudar a instrumentação.

O nível é corporativo: a regra "conteúdo só fora de produção, dado pessoal redigido no Collector antes de qualquer backend" vale para todos os sistemas que mandam telemetria.

## Consequências

- Em produção, nenhum trace tem pergunta, mensagens ou resposta. O suporte investiga com a atribuição (empresa, origem, documentos recuperados, similaridades, tokens, cache do provider, bloqueio da guarda) e reproduz o caso em `development` para ver o conteúdo.
- Em `development`, o trace ainda tem nome e benefícios do colaborador (o que o modelo recebeu). CPF e salário não. A redação no Collector é por padrão: um dado pessoal novo (endereço, por exemplo) precisa de uma regra nova lá.
- O Collector é mais um serviço para operar. Se cair, a aplicação continua respondendo e só os traces se perdem (exportação assíncrona). O `--wait` do compose acusa erro de configuração na subida.
- O valor de benefício sem o rótulo de salário continua legível, de propósito: redigir todo valor em reais tiraria do suporte justamente o que ele precisa ver nas respostas de política.

## Evidência

- Itens da suíte: `inc06-sem-cpf-e-salario-no-jaeger`, `inc06-sem-conteudo-em-producao`, `inc06-trace-por-etapa`.
- `docker compose config` mostra o serviço `otel-collector` e `OTEL_EXPORTER_OTLP_ENDPOINT: http://otel-collector:4318` no `app`.
- Depois do roteiro, em qualquer ambiente:

  ```
  curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" \
    | grep -oE '[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}|4\.850,00|3\.200,00|7\.400,00|5\.950,00' | wc -l   # 0
  ```

- Em `development`, o `gen_ai.input.messages` de uma pergunta pessoal mostra `Nome: Ana Souza\nCPF: [CPF REDIGIDO]\nSalário: [SALÁRIO REDIGIDO]\nSaldo de férias disponível: 18 dias.` e a linha `Data e hora atual: ...`.
