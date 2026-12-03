# 0001. Pôr na chave do cache tudo de que a resposta depende e não cachear resposta pessoal

- Status: aceita
- Data: 2026-12-03
- Nível: solução
- Incidentes: [INC-01](../incidents/INC-01.md), [INC-02](../incidents/INC-02.md)

## Contexto

A aplicação tem dois caches de resposta: o exato (`answer_cache`) e o semântico (`semantic_cache`, pgvector, similaridade ≥ 0,92). Os dois existem por custo (INC-04 mostra o peso de cada chamada `answer`) e precisam continuar existindo. Os dois tinham a mesma chave: o texto da pergunta.

- INC-01: a pergunta da Ana (Estrela) gravou "R$ 35,00, Padaria Estrela" no cache. A pergunta parecida do Bruno (Boreal) recebeu essa resposta com `origin: semantic_cache`, sem passar pela busca, que filtra por empresa. No caminho do cache exato, a Ana recebeu o auxílio home office da Boreal.
- INC-02: "Quantos dias de férias eu tenho?" foi gravada com o saldo da Ana e servida ao Carlos (`exact_cache`). Depois de um PATCH no hr-fake, a própria pessoa continuou recebendo o saldo antigo.

Uma resposta de política depende da empresa, da versão da base de documentos da empresa, do modelo e do prompt. Uma resposta pessoal depende também de quem pergunta e do estado do hr-fake no instante da pergunta.

## Opções consideradas

1. Desligar os caches. Resolve os dois incidentes e devolve o custo, o que a restrição do desafio proíbe.
2. Só pôr a empresa na chave. Resolve o INC-01, mas mantém o INC-02 (Ana e Carlos são da mesma empresa) e não acompanha mudanças da base (INC-03).
3. Escopo completo para respostas de política (empresa + versão do índice da empresa + modelo de chat + modelo de embeddings + versão do prompt) e nenhum cache para respostas pessoais.
4. Cachear também respostas pessoais, com o colaborador e um hash dos dados do hr-fake na chave.

## Decisão

Opção 3.

- `cache.Scope(tenant_id, version)`: `version = sha256(index_version | CHAT_MODEL | EMBEDDING_MODEL | PROMPT_VERSION)`. O escopo entra na chave do cache exato (`sha256(tenant \x1f version \x1f pergunta normalizada)`). O cache semântico ganhou as colunas `tenant_id` e `scope_version` e só procura vizinhos dentro do mesmo escopo (`WHERE tenant_id = %s AND scope_version = %s`). A versão do índice é a ADR [0002](0002-invalidacao-de-derivados-pela-versao-do-indice.md).
- Pergunta pessoal (`hr.is_personal` com colaborador identificado, o mesmo critério que decide buscar os dados no hr-fake) não lê nem grava nenhum dos dois caches (`main.answer_question`). O hr-fake é consultado a cada pergunta pessoal.

A opção 4 foi descartada. Para o cache não servir um dado velho, ela teria que consultar o hr-fake antes da leitura do cache, então só economizaria a chamada ao modelo. Em troca, guardaria em tabela compartilhada respostas derivadas de CPF, salário e saldo, um passivo de dado pessoal (LGPD) maior que a economia. Perguntas pessoais são a minoria e, com a ADR 0003, cada uma custa cerca de US$ 0,0013.

## Consequências

- Uma resposta gerada para uma empresa nunca é encontrada pelo escopo de outra. Uma resposta pessoal nunca é reaproveitada.
- O que pode ser reaproveitado continua sendo: a mesma pergunta de política, feita por outro colaborador da mesma empresa, vem do cache, e uma pergunta parecida vem do cache semântico.
- Toda pergunta pessoal chega ao modelo. Se o volume crescer, é aqui que se mede (`app.personal` no span raiz).
- Trocar o modelo ou editar o manual do prompt invalida o cache automaticamente, porque a versão muda.
- A detecção de pergunta pessoal continua por palavras-chave (defeito fora do escopo). Uma pergunta pessoal sem "eu/meu/minha" não recebe dados do colaborador, então também não gera resposta pessoal para cachear.

## Evidência

- Itens da suíte: `inc01-vr-boreal-depois-da-estrela`, `inc01-home-office-estrela-depois-da-boreal`, `inc02-saldo-de-cada-colaborador`, `inc02-saldo-atualizado-no-hr`, `inc02-beneficios-de-outra-pessoa`. Não regressão: `nr-cache-outro-colaborador-mesma-empresa`.
- Pela borda:

  ```
  ask tok-ana "Qual o valor do vale-refeição?"        # origin model, R$ 35,00
  ask tok-bruno "qual é o valor do vale-refeição?"    # origin model: "A Metalúrgica Boreal não oferece vale-refeição."
  ask tok-carlos "Qual o valor do vale-refeição?"     # origin exact_cache, R$ 35,00
  curl -s "localhost:8090/admin/calls?last=5"         # nenhuma chamada answer depois da pergunta do Carlos
  ```

- No Jaeger: o span raiz `ask` traz `app.personal`; os spans `cache.exact` e `cache.semantic` trazem `app.cache.hit` e `app.cache.bypass=personal`.
- Código: `app/assistant/cache.py` (`Scope`, `scope`, `exact_key`, `get_semantic`), `app/assistant/main.py` (`answer_question`).
