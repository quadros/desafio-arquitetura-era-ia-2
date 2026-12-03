# 0002. Invalidar tudo o que deriva da base pela versão do índice da empresa

- Status: aceita
- Data: 2026-12-03
- Nível: solução
- Incidente: [INC-03](../incidents/INC-03.md)

## Contexto

Depois que o RH removeu o `auxilio-academia`, o documento sumiu da lista, mas:

- uma pergunta nova chegou ao modelo e ainda citou o documento, porque `knowledge.reindex` só percorre os documentos que existem. Os 2 trechos do documento removido ficaram em `chunks` para sempre;
- a pergunta já feita voltou do cache com R$ 80,00. O mesmo aconteceu com uma versão alterada do `home-office` da Boreal: o índice foi atualizado, mas a pergunta já feita continuou recebendo R$ 150,00 do cache.

Há dois níveis de estado derivado: o índice (`chunks`), derivado dos documentos, e as respostas guardadas (`answer_cache`, `semantic_cache`), derivadas do índice. Os dois precisam acompanhar a base.

## Opções consideradas

1. Só fazer o `reindex` remover os trechos órfãos. Resolve a pergunta nova e deixa as respostas guardadas como estavam.
2. TTL nos caches. A resposta errada continua sendo servida até expirar: o RH revoga hoje, e o benefício continua sendo oferecido por horas.
3. Invalidar só as respostas que citam o documento alterado ou removido. Não pega as respostas que mudariam por causa dele sem citá-lo: um "não encontrei" que passa a ter resposta quando o documento é publicado, ou uma resposta tirada de outro documento que deixa de ser a melhor.
4. Pôr a versão do índice da empresa no escopo do cache (ADR 0001), fazer o `reindex` remover os órfãos e apagar as respostas de versões antigas a cada reindexação.

## Decisão

Opção 4, com três peças:

- `knowledge.reindex` deixa o índice igual aos documentos: indexa os novos ou alterados (como antes), apaga os trechos de documentos que deixaram de existir (`summary["removed"]`) e continua idempotente.
- `knowledge.index_version(tenant)`: `md5` dos pares `doc_id:doc_hash` presentes em `chunks`, isto é, do que a busca realmente enxerga. A versão entra no escopo do cache, então uma resposta gerada sobre outra versão do índice deixa de ser encontrada na mesma hora, nos dois caches.
- `main.refresh_derived` (chamado por publicar e remover): reindexa e chama `cache.purge_stale(tenant)`, que apaga as respostas da empresa de versões que não existem mais. A versão garante a correção; o purge garante que conteúdo revogado não fique guardado.

A invalidação é por empresa, não por documento: é a única que não depende de adivinhar quais respostas um documento afeta.

## Consequências

- Revogar ou alterar um documento vale para a próxima pergunta, nova ou repetida, de qualquer colaborador.
- Cada publicação esfria o cache da empresa inteira. Publicação é rara perto do volume de perguntas, e o custo da primeira pergunta depois dela cai pela ADR 0003.
- Cada pergunta de política faz uma consulta a mais (versão do índice). Na escala atual (dezenas de trechos) é desprezível. Se crescer, a versão pode ser materializada numa tabela atualizada pelo `reindex`.
- Concorrência (uma resposta gerada durante a reindexação) está fora do escopo, mas a versão já ajuda: a resposta é gravada com a versão lida no início e fica inalcançável se a base mudou no meio.

## Evidência

- Itens da suíte: `inc03-revogado-pergunta-ja-feita`, `inc03-revogado-pergunta-nova`, `inc03-documento-alterado`.
- A resposta da remoção mostra as duas invalidações:

  ```
  curl -s -X DELETE localhost:8000/admin/documents/auxilio-academia -H "Authorization: Bearer tok-rh-estrela"
  {"doc_id":"auxilio-academia","reindex":{"indexed":[],"unchanged":[...],"removed":["auxilio-academia"]},"cache":{"purged":4}}
  ```

- No banco: `select doc_id, count(*) from chunks where tenant_id='estrela' group by 1` não lista mais o documento removido.
- Código: `app/assistant/knowledge.py` (`reindex`, `index_version`), `app/assistant/cache.py` (`scope`, `purge_stale`), `app/assistant/main.py` (`refresh_derived`).
