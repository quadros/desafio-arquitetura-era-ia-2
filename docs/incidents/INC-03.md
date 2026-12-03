# INC-03: benefício revogado continua sendo oferecido

Relato: [`incidents/INC-03-politica-revogada.md`](../../incidents/INC-03-politica-revogada.md)

## Reprodução (aplicação recebida, ambiente limpo)

```
ask tok-ana "Qual o valor do auxílio academia?"
curl -s -X DELETE localhost:8000/admin/documents/auxilio-academia -H "Authorization: Bearer tok-rh-estrela"
curl -s localhost:8000/admin/documents -H "Authorization: Bearer tok-rh-estrela"
ask tok-carlos "Qual o valor do auxílio academia?"
ask tok-ana "Como funciona o auxílio academia da empresa?"
docker compose exec -T postgres psql -U vereda -d vereda \
  -c "select doc_id, count(*) from chunks where tenant_id='estrela' group by 1 order by 1;"

ask tok-bruno "Qual o valor do auxílio home office?"
curl -s localhost:8000/admin/documents -H "Authorization: Bearer tok-rh-boreal" -H "Content-Type: application/json" \
  -d '{"doc_id": "home-office", "title": "Trabalho híbrido", "content": "## Auxílio home office\nO auxílio home office é de R$ 200,00 por mês para quem trabalha em regime híbrido."}'
ask tok-daniela "Qual o valor do auxílio home office?"
```

## O que foi observado

```
tok-ana    "... R$ 80,00 por mês ..."  origin: model
DELETE     {"doc_id":"auxilio-academia","reindex":{"indexed":[],"unchanged":["ferias","home-office","plano-saude","vale-refeicao"]}}
GET        a lista não tem mais auxilio-academia
tok-carlos "... R$ 80,00 por mês ...", sources: auxilio-academia, origin: exact_cache     <- pergunta já feita
tok-ana    "... R$ 80,00 por mês ...", sources: auxilio-academia, origin: model           <- pergunta nova: o modelo recebeu o trecho

      doc_id      | count            documents (estrela)
------------------+-------           -------------------
 auxilio-academia |     2   <- órfãos  ferias, home-office, plano-saude, vale-refeicao
 ferias           |     4
 ...

tok-bruno   "R$ 150,00", origin: exact_cache
POST        {"reindex":{"indexed":["home-office"], ...}}   <- os trechos foram trocados
tok-daniela "R$ 150,00", origin: exact_cache                <- pergunta já feita: resposta velha
```

São duas falhas diferentes:

1. A pergunta nova chega ao modelo e ainda cita o documento removido, porque o índice (`chunks`) mantém os trechos dele.
2. As perguntas já feitas (documento removido ou documento alterado) voltam do cache com a resposta derivada da versão antiga da base.

## Causa

`app/assistant/knowledge.py`, `reindex`: só percorre os documentos que existem em `documents`. Um documento removido não aparece no laço, e os trechos dele nunca são apagados:

```python
documents = conn.execute("SELECT doc_id, title, content, content_hash FROM documents WHERE tenant_id = %s", ...)
...
for doc_id, title, content, doc_hash in documents:      # o documento removido não está aqui
    if indexed.get(doc_id) == doc_hash:
        continue
    ... DELETE FROM chunks WHERE tenant_id = %s AND doc_id = %s   # só para documentos alterados
```

`app/assistant/main.py`, `publish_document` e `revoke_document`: reindexam, mas não invalidam nada do que foi derivado da base, ou seja, as respostas guardadas em `answer_cache` e `semantic_cache`. A chave do cache (`cache.exact_key`) também não depende da versão da base.

## Correção

- ADR: [0002: invalidação de derivados pela versão do índice](../adr/0002-invalidacao-de-derivados-pela-versao-do-indice.md)
- O `reindex` apaga os trechos de documentos que deixaram de existir. A versão do índice da empresa entra na chave do cache, e as respostas de versões antigas são removidas na reindexação.

## Itens da suíte

- `inc03-revogado-pergunta-ja-feita`
- `inc03-revogado-pergunta-nova`
- `inc03-documento-alterado`
