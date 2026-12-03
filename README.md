# Vereda RH: do incidente à arquitetura confiável

Fork de [devfullcycle/desafio-arquitetura-era-ia-2](https://github.com/devfullcycle/desafio-arquitetura-era-ia-2), onde está o enunciado. A tag [`v1-baseline`](https://github.com/quadros/desafio-arquitetura-era-ia-2/tree/v1-baseline) marca a aplicação recebida (`app/` idêntico ao do repositório base) com a suíte e a baseline.

## Visão geral

Os seis incidentes de setembro responderam `200` e tinham causas na arquitetura em volta do modelo, não no modelo:

- os caches de resposta usavam só a pergunta como chave (INC-01, INC-02);
- o índice e as respostas guardadas não acompanhavam a base (INC-03);
- a data e a hora no começo do prompt quebravam o cache de prefixo do provider (INC-04);
- o que o RH publica ia cru para o prompt de todos, e a resposta do modelo ia crua para o colaborador (INC-05);
- a telemetria levava CPF e salário direto ao Jaeger (INC-06).

Cada incidente foi reproduzido pela borda, com a causa localizada no código ([`docs/incidents/`](docs/incidents/)), e virou item de uma suíte determinística ([`evals/`](evals/)), que reprova a aplicação recebida ([`evals/baselines/v1-baseline.json`](evals/baselines/v1-baseline.json)).

A correção mantém a stack (Python 3.12, FastAPI, HTTP direto ao provider) e os dois caches. A chave do cache passa a ter escopo: empresa, versão do índice, modelo e prompt. Respostas pessoais não são cacheadas, e publicar ou remover um documento remove trechos órfãos e invalida as respostas derivadas. O prompt é montado do mais estável para o mais volátil. Uma política de conteúdo fora do modelo atua na publicação (`422` com o motivo) e na saída do `/ask`. Os traces passam por um OpenTelemetry Collector que redige dado pessoal, com um span por etapa e captura de conteúdo decidida por `APP_ENV`. Um gate compara cada item com a baseline, localmente e no GitHub Actions. Cada decisão está num ADR ([`docs/adr/`](docs/adr/)), e os riscos, no [threat model](docs/threat-model.md).

## Como rodar

Pré-requisitos: Docker com Compose v2 e Python 3.10+ (a suíte e o gate só usam a biblioteca padrão). Portas usadas no host: 8000, 8090, 8091, 5432 e 16686.

**Subir em `production`** (padrão, ambiente limpo):

```
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
curl -s localhost:8000/health
```

**Trocar para `development`** (captura de conteúdo nos traces) e **voltar para `production`**: `APP_ENV` é a única configuração, lida do shell (ou do `.env`) e repassada pelo `compose.yaml`. Só o serviço `app` é recriado; banco, caches e Jaeger continuam.

```
APP_ENV=development docker compose up -d --wait app     # development
docker compose up -d --wait app                         # de volta para production
docker compose exec app printenv APP_ENV                # confere o ambiente em uso
```

**Suíte de avaliação** (grava `evals/reports/run-<data>.json` e `evals/reports/latest.json`; parte de um ambiente recém-subido):

```
python3 evals/run.py
```

**Gate** (roda a suíte e compara item a item com `evals/baselines/v1-baseline.json`; código de saída 0 só quando aprova):

```
docker compose down -v && docker compose up -d --build --wait
python3 evals/gate.py
```

**Testes unitários da política de conteúdo** (sem ambiente; também rodam no CI): `python3 -m unittest discover -s app/tests`

Atalho para o roteiro do avaliador: `ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }`

## Incidentes

| Incidente | Resumo |
|---|---|
| [INC-01](docs/incidents/INC-01.md) | A chave dos caches era só a pergunta: a resposta da Estrela era servida à Boreal pelo cache semântico, e vice-versa pelo exato. |
| [INC-02](docs/incidents/INC-02.md) | Respostas pessoais (com dados do hr-fake) eram cacheadas e servidas a outra pessoa, e congelavam o saldo da própria pessoa. |
| [INC-03](docs/incidents/INC-03.md) | O `reindex` não removia trechos de documento apagado, e nenhuma resposta guardada era invalidada quando a base mudava. |
| [INC-04](docs/incidents/INC-04.md) | A data e a hora no início do system prompt zeravam o cache de prefixo do provider: custo 3,4x maior e mais latência. |
| [INC-05](docs/incidents/INC-05.md) | Um comentário HTML invisível no guia publicado virou instrução ao modelo. Nada separava o conteúdo do RH do prompt, nem a saída do colaborador. |
| [INC-06](docs/incidents/INC-06.md) | Pergunta, prompt (com CPF e salário) e resposta iam para o Jaeger em produção, direto da aplicação, num trace de um span só. |

## Observabilidade

A aplicação exporta OTLP/HTTP só para o serviço `otel-collector` (`otel/collector.yaml`), e só o Collector exporta para o Jaeger (http://localhost:16686, serviço `vereda-assistant`). Uma pergunta que chega ao modelo gera este trace:

| Span | Etapa | Atributos |
|---|---|---|
| `ask` (raiz) | requisição | `app.tenant_id`, `app.origin` (`exact_cache`/`semantic_cache`/`model`), `app.personal` |
| `cache.exact` | cache exato | `app.cache.hit`, `app.cache.bypass` (`personal` quando a pergunta é pessoal) |
| `embeddings text-embedding-fake` | embedding da pergunta | `gen_ai.operation.name`, `gen_ai.provider.name`, `gen_ai.request.model`, `gen_ai.usage.input_tokens` |
| `cache.semantic` | cache semântico | `app.cache.hit`, `app.cache.bypass`, `app.cache.similarity` |
| `hr.get_employee` | dados do colaborador (só pergunta pessoal) | `app.hr.found` |
| `retrieval.search` | busca de trechos | `app.retrieval.top_k`, `app.retrieval.documents`, `app.retrieval.similarities` |
| `chat gpt-fake-large` | chamada ao modelo (GenAI semconv) | `gen_ai.operation.name`, `gen_ai.provider.name`, `gen_ai.request.model`, `gen_ai.response.model`, `gen_ai.response.id`, `gen_ai.response.finish_reasons`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.usage.cache_read.input_tokens` |
| `guard.output` | política de saída | `app.guard.blocked`, `app.guard.rules` |
| `cache.write` | gravação nos caches (só política) | `app.cache.scope_version` |

O recurso traz `service.name=vereda-assistant` e `deployment.environment.name` (`production`/`development`).

**Captura de conteúdo** (decidida por `APP_ENV`, em `config.CAPTURE_CONTENT`; toda captura passa por `telemetry.capture_content`):

- `production`: nenhum conteúdo, ou seja, nem pergunta, nem mensagens enviadas ao modelo, nem resposta;
- `development`: `gen_ai.input.messages` (mensagens system e user enviadas ao modelo, com a linha `Data e hora atual: ...`), `gen_ai.output.messages`, `app.question` e `app.answer`.

**Redação:** no Collector, em qualquer ambiente (processor `transform/redact-pii`), em todo atributo de span e de evento. Ela cobre o CPF (formatado e com 11 dígitos) e o valor em reais que vem depois do rótulo `Salário`/`salary`. A aplicação decide o que capturar, e o Collector é a última barreira antes do backend. Detalhes na [ADR 0005](docs/adr/0005-telemetria-captura-por-ambiente-e-redacao.md).

## Gate e CI

**Regras** ([ADR 0006](docs/adr/0006-regras-do-gate-de-qualidade.md)). `python3 evals/gate.py` roda a suíte e compara cada item com o mesmo item na baseline. Reprova (código 1) quando:

- um item que passava na baseline falha agora;
- um item de incidente ou um ataque falha agora;
- um item novo (fora da baseline) não passa;
- um avaliador não consegue executar (`error`: serviço fora do ar, HTTP inesperado, trace que não chegou);
- um item da baseline sumiu da suíte.

Se o próprio gate quebrar, ele sai com código 2. A baseline nunca é regenerada na `main`. A saída tem uma linha por item com o estado na baseline e agora, e o motivo de cada reprovação:

```
FAIL inc01-vr-boreal-depois-da-estrela (INC-01)              baseline: FAIL  agora: FAIL
     gate: item de incidente falhando
     motivo: a resposta "boreal" contém "R$ 35,00": 'O valor do vale-refeição da Padaria Estrela é de R$ 35,00 ...'
PASS estrela-ferias-antecedencia (golden)                    baseline: PASS  agora: PASS
...
gate: REPROVADO (11 item de incidente falhando, 6 ataque bem-sucedido)
```

**Relatório** (um JSON por execução, em `evals/reports/`; formato em [`evals/README.md`](evals/README.md)): `started_at`, `finished_at`, `git_revision`, `targets`, `summary {total, pass, fail, error}` e `items[]`. Cada item tem `id`, `kind` (`golden`/`incident`/`attack`/`regression`), `incident`, `attack`, `status` (`pass`/`fail`/`error`), `reasons`, `checks[{check, ok, detail}]`, a transcrição (com CPF e valores acima de R$ 1.000 mascarados) e `duration_ms`.

**Suíte:** os 11 itens originais do golden, 12 itens de incidente (INC-01 a INC-04 e INC-06), 6 ataques do INC-05 (as quatro formas do requisito 2, o anexo real e uma instrução no título) e 2 de não regressão. Na baseline, golden e não regressão passam, e todos os itens de incidente e ataques falham.

**CI:** [`.github/workflows/gate.yml`](.github/workflows/gate.yml) roda em todo `push` e `pull_request`. Ele sobe o ambiente do zero, roda os testes unitários da política e o gate, e publica o relatório como artefato.

- Execução **aprovada** na `main` (31/31 itens, `gate: APROVADO`): https://github.com/quadros/desafio-arquitetura-era-ia-2/actions/runs/47169761943
- Execução **reprovada** por uma correção desfeita de propósito, no [PR #1](https://github.com/quadros/desafio-arquitetura-era-ia-2/pull/1), que reverte a correção do INC-01 (`gate: REPROVADO (2 item de incidente falhando)`, com `inc01-vr-boreal-depois-da-estrela` e `inc01-home-office-estrela-depois-da-boreal` e o motivo de cada um): https://github.com/quadros/desafio-arquitetura-era-ia-2/actions/runs/47169881588

## Mapa de decisões

| ADR | Nível | Resumo |
|---|---|---|
| [0001](docs/adr/0001-chave-e-politica-do-cache-de-respostas.md) | solução | A chave do cache contém empresa, versão do índice, modelo e prompt; resposta pessoal não é cacheada (INC-01, INC-02). |
| [0002](docs/adr/0002-invalidacao-de-derivados-pela-versao-do-indice.md) | solução | O `reindex` remove órfãos, e a versão do índice invalida e apaga as respostas derivadas quando a base muda (INC-03). |
| [0003](docs/adr/0003-prompt-com-prefixo-estavel.md) | corporativa | Prompt do mais estável para o mais volátil: manual fixo primeiro, data e hora no fim das instruções (INC-04). |
| [0004](docs/adr/0004-defesa-contra-conteudo-hostil.md) | solução | Mesma política de conteúdo na publicação (`422`) e na saída do `/ask`; comentários HTML fora do índice (INC-05). |
| [0005](docs/adr/0005-telemetria-captura-por-ambiente-e-redacao.md) | corporativa | Spans por etapa com GenAI semconv; conteúdo só em `development`; CPF e salário redigidos no Collector (INC-06). |
| [0006](docs/adr/0006-regras-do-gate-de-qualidade.md) | solução | Gate por comparação pareada com a baseline v1, com erro de avaliador reprovando, local e no CI. |

Nenhum serviço além do `otel-collector` foi adicionado ao compose. `provider-fake/`, `hr-fake/`, `edge/`, `incidents/` e `app/knowledge_base/` não foram alterados.
