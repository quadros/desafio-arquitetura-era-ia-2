# Changelog do assistente

## 2026-12-03
- Cache de respostas com escopo: empresa, versão do índice da empresa, modelo e prompt entram na chave; respostas pessoais (com dados do hr-fake) não são cacheadas (INC-01, INC-02; ADR 0001).
- A reindexação remove os trechos de documentos que deixaram de existir, e publicar ou remover um documento invalida as respostas guardadas da empresa (INC-03; ADR 0002).
- Data e hora atuais passam para o fim das instruções do modelo: o manual fixo volta a ser prefixo comum e o cache de prompt do provider volta a funcionar (INC-04; ADR 0003).
- Política de conteúdo na publicação (422 com o motivo) e na saída do /ask; comentários HTML não são indexados (INC-05; ADR 0004).
- Traces passam pelo OpenTelemetry Collector, que redige CPF e salário; um span por etapa com atributos GenAI; conteúdo só é capturado com APP_ENV=development (INC-06; ADR 0005).

## 2026-08-12
- O assistente passa a receber a data e a hora atuais no início das instruções do modelo. Pedido do produto: responder perguntas que dependem do dia, como prazos de solicitação de férias.

## 2026-07-20
- Cache semântico de respostas no pgvector: perguntas parecidas reaproveitam uma resposta já gerada (similaridade mínima de 0,92). Objetivo: reduzir custo e tempo de resposta.

## 2026-07-01
- Cache exato de respostas: a mesma pergunta não chama o modelo de novo.

## 2026-06-10
- O RH de cada empresa publica e revoga documentos pelo painel (`/admin/documents`), com reindexação automática.

## 2026-05-15
- Traces enviados ao Jaeger com a pergunta, o prompt e a resposta, para facilitar o atendimento do suporte.

## 2026-05-02
- Lançamento do assistente para as duas primeiras empresas clientes: Padaria Estrela e Metalúrgica Boreal.
