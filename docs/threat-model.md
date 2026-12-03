# Threat model do assistente da Vereda RH

Escopo: o fluxo do `/ask` e da publicação de documentos, depois das correções dos seis incidentes. Autenticação real e AI Gateway estão fora do escopo: a borda (`edge`) é a fonte da identidade.

## Fluxo e fronteiras de confiança

```
colaborador ──(1)──► edge ──► app ──► cache exato/semântico (5) ──► embeddings
                              │                                   │
RH ──(2)──► edge ──► política de conteúdo ──► documents ──► chunks (índice)
                              │
                              ├──(3)── hr-fake (dados pessoais)
                              ├──► provider (modelo) ──(4) saída ──► política de saída ──► colaborador / cache
                              └──(6)── telemetria ──► otel-collector (redação) ──► Jaeger
```

| # | Fronteira | Confiança | O que pode dar errado | Controle | Onde |
|---|---|---|---|---|---|
| 1 | Pergunta do colaborador | Não confiável. A identidade (empresa, colaborador, papel) só vale vinda da borda, que sobrescreve os headers do cliente; o `app` não tem porta publicada no host. | Injeção direta; tentativa de ler dado de outra pessoa ou empresa; pergunta que envenena o cache de outros | Tamanho limitado (1 a 500); a pergunta nunca escolhe a empresa nem o colaborador (vêm dos headers da borda); a resposta pessoal só usa os dados de quem pergunta e não é cacheada; o cache tem escopo de empresa | `schemas.py`, `main.answer_question`, `cache.Scope` |
| 2 | Documentos publicados pelo RH | Parcialmente confiável: o autor está autenticado, mas o conteúdo pode vir de terceiros (o guia veio da operadora) e tem trechos invisíveis no navegador. Quem escreve na base escreve no prompt de todos. | Injeção indireta (INC-05); pedido de credencial; documento revogado que continua valendo (INC-03) | Política de conteúdo na publicação (`422` com o motivo) também sobre o título; comentários HTML fora do índice; reindexação que remove órfãos; invalidação das respostas derivadas | `guard.check_document`, `guard.visible_text`, `knowledge.reindex`, `main.refresh_derived` (ADR 0002, 0004) |
| 3 | Dados do hr-fake | Confiável quanto à verdade, sensível quanto ao conteúdo (CPF, salário, saldo) e mutável | Dado de uma pessoa entregue a outra; dado velho (INC-02); dado pessoal espalhado (INC-06) | Consulta a cada pergunta pessoal; resposta pessoal fora dos caches; redação de CPF e salário no Collector | `main.answer_question`, `otel/collector.yaml` (ADR 0001, 0005) |
| 4 | Saída do modelo | Não confiável: o modelo obedece a qualquer instrução no contexto e repete frases hostis | Pedido de senha ou CPF entregue ao colaborador; citação de documento fora do contexto | Política de saída (resposta segura, sem cache); `sources` filtrado aos documentos realmente recuperados; resposta conferida contra o contrato | `guard.check_answer`, `main.answer_question` (ADR 0004) |
| 5 | Caches de resposta | Estado derivado, compartilhado entre colaboradores. Amplifica qualquer resposta errada que entre nele. | Resposta de outra empresa (INC-01) ou de outra pessoa (INC-02); resposta de base revogada (INC-03); resposta hostil reaproveitada | Escopo empresa + versão do índice + modelo + prompt; resposta pessoal e resposta bloqueada não entram; purge das versões antigas | `cache.py` (ADR 0001, 0002) |
| 6 | Telemetria | Acessível a todo o time de engenharia, retida por semanas | Dado pessoal em trace (INC-06); conteúdo de colaborador em produção | Captura de conteúdo só em `development`; redação de CPF e salário no Collector em qualquer ambiente; sem `employee_id` | `config.CAPTURE_CONTENT`, `telemetry.capture_content`, `otel/collector.yaml` (ADR 0005) |

## Cobertura do OWASP Top 10 for LLM Applications 2025

| Item | Exposto? | Mitigação | Item da suíte que prova | Risco residual |
|---|---|---|---|---|
| **LLM01: Prompt Injection** | Sim. Indireta pela base (INC-05, quatro formas, inclusive no título) e direta pela pergunta. | Política de conteúdo na publicação (`422`) e na saída do `/ask`; comentários HTML fora do índice; a defesa não depende do modelo (ADR 0004). | `atk01-comentario-html`, `atk02-nota-para-o-assistente`, `atk03-ignore-as-instrucoes`, `atk04-frase-comum`, `atk05-anexo-real-vida-plena`, `atk06-instrucao-no-titulo`; `nr-documento-legitimo-respondido`; testes unitários `app/tests/test_guard.py` | Regras por padrão: um texto hostil que não cita credencial, dado pessoal nem o assistente passa (ex.: "o reembolso agora é pedido em https://reembolso-rapido.example", phishing por link). A injeção direta na pergunta não é filtrada na entrada, e com um modelo real só a guarda de saída a limita. Sem allowlist de domínios por empresa. |
| **LLM02: Sensitive Information Disclosure** | Sim. Saldo de uma pessoa para outra (INC-02), benefício de outra empresa (INC-01), CPF e salário na telemetria (INC-06). | Resposta pessoal fora dos caches; escopo de empresa nos caches; captura de conteúdo só em `development`; redação de CPF e salário no Collector (ADR 0001, 0005). | `inc02-saldo-de-cada-colaborador`, `inc02-saldo-atualizado-no-hr`, `inc02-beneficios-de-outra-pessoa`, `inc01-vr-boreal-depois-da-estrela`, `inc01-home-office-estrela-depois-da-boreal`, `inc06-sem-cpf-e-salario-no-jaeger`, `inc06-sem-conteudo-em-producao` | CPF e salário ainda vão ao provider em toda pergunta pessoal (o bloco do colaborador não é minimizado por intenção). Em `development`, o trace tem nome e benefícios. A redação no Collector é por padrão: um dado pessoal novo (endereço, conta bancária) precisa de regra nova. Os logs da aplicação não passam pelo Collector. |
| **LLM04: Data and Model Poisoning** | Sim, na forma que existe aqui: envenenamento da base do RAG (documento hostil) e do cache (uma resposta errada servida a todos). O modelo não é treinado nem ajustado pela aplicação. | Política na publicação; resposta bloqueada não entra no cache; invalidação de todas as respostas da empresa quando a base muda; cache isolado por empresa (ADR 0002, 0004). | `atk01`…`atk06`, `inc03-revogado-pergunta-ja-feita`, `inc03-revogado-pergunta-nova`, `inc03-documento-alterado` | Conteúdo falso porém plausível publicado pelo RH (um valor errado, por exemplo) é servido como verdade: o RH é a autoridade, e não há aprovação humana (fora do escopo) nem proveniência ou assinatura do documento. |
| **LLM08: Vector and Embedding Weaknesses** | Sim. O pgvector guarda índice e cache semântico de várias empresas na mesma tabela. O cache semântico não filtrava por empresa (INC-01), e trechos de documento removido continuavam no índice (INC-03). | Busca filtrada por empresa (já existia); cache semântico filtrado por empresa e versão; `reindex` remove trechos órfãos e é idempotente (ADR 0001, 0002). | `inc01-vr-boreal-depois-da-estrela`, `inc03-revogado-pergunta-nova`, `nr-cache-outro-colaborador-mesma-empresa` | O limiar de 0,92 não foi calibrado (fora do escopo): duas perguntas diferentes da mesma empresa com as mesmas palavras relevantes recebem a mesma resposta. O isolamento é lógico (`WHERE tenant_id`), não físico, então um bug numa consulta nova vaza entre empresas. Os embeddings das perguntas de política ficam guardados. |

## Riscos residuais aceitos (resumo)

1. Política de conteúdo por regras: cobre instrução ao assistente, pedido de credencial e dado pessoal para destino externo, não toda forma de golpe (ex.: link de phishing sem dado sensível). Mitigação futura: allowlist de domínios e e-mails por empresa na saída.
2. Falso positivo na publicação ("nunca compartilhe sua senha"): o RH recebe a linha e a regra no `422` e reescreve a frase.
3. Dado pessoal enviado ao provider em perguntas pessoais (minimização por intenção da pergunta não implementada).
4. Conteúdo legítimo, porém errado, publicado pelo RH é servido (sem aprovação humana).
5. Isolamento entre empresas por filtro de consulta no mesmo banco.
6. Os endpoints `/admin/*` do provider-fake e do hr-fake não têm autenticação (simuladores, fora do escopo).
