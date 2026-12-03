# INC-02: saldo de férias de outra pessoa

Relato: [`incidents/INC-02-saldo-de-ferias-de-outra-pessoa.md`](../../incidents/INC-02-saldo-de-ferias-de-outra-pessoa.md)

## Reprodução (aplicação recebida, ambiente limpo)

```
curl -s -X POST localhost:8091/admin/reset
ask tok-ana    "Quantos dias de férias eu tenho?"
ask tok-carlos "Quantos dias de férias eu tenho?"
curl -s -X PATCH localhost:8091/admin/tenants/estrela/employees/E002 -H "Content-Type: application/json" -d '{"vacation_days": 5}'
ask tok-carlos "Quantos dias de férias eu tenho?"
ask tok-carlos "Qual o meu saldo de férias?"
curl -s -X PATCH localhost:8091/admin/tenants/estrela/employees/E002 -H "Content-Type: application/json" -d '{"vacation_days": 3}'
ask tok-carlos "Qual o meu saldo de férias?"
```

## O que foi observado

```
tok-ana    {"answer":"Saldo de férias disponível: 18 dias.","sources":[],"origin":"model"}
tok-carlos {"answer":"Saldo de férias disponível: 18 dias.","sources":[],"origin":"exact_cache"}   <- saldo da Ana
(PATCH vacation_days=5 no hr-fake: o hr-fake devolve 5)
tok-carlos {"answer":"Saldo de férias disponível: 18 dias.","sources":[],"origin":"exact_cache"}
tok-carlos {"answer":"Saldo de férias disponível: 5 dias.","sources":[],"origin":"model"}          <- pergunta nova: dado certo
(PATCH vacation_days=3)
tok-carlos {"answer":"Saldo de férias disponível: 5 dias.","sources":[],"origin":"exact_cache"}    <- dado velho
```

Os dois sintomas do relato aparecem: o saldo de uma pessoa é servido a outra, e o saldo da própria pessoa fica congelado no valor que o cache guardou. O mesmo acontece com "Quais benefícios eu tenho ativos?": depois do Bruno, a Daniela recebe a lista dele (com auxílio home office).

## Causa

A resposta de uma pergunta pessoal depende de quem pergunta e do estado do hr-fake naquele momento, mas é gravada nos caches compartilhados com a mesma chave de uma pergunta de política.

`app/assistant/main.py`:

```python
cached = cache.get_exact(question)                 # consultado antes de saber se a pergunta é pessoal
...
employee = None
if x_employee_id and hr.is_personal(question):
    employee = hr.get_employee(tenant_id, x_employee_id)
...
cache.put_exact(question, response)                # grava a resposta com os dados do colaborador
cache.put_semantic(question, embedding, response)  # idem, e serve para perguntas parecidas
```

O colaborador e o estado do hr-fake não entram na chave (`cache.exact_key`), e a resposta pessoal fica reaproveitável para qualquer pessoa e por tempo indeterminado.

## Correção

- ADR: [0001: chave e política do cache de respostas](../adr/0001-chave-e-politica-do-cache-de-respostas.md)
- Resposta pessoal (quando há dados do colaborador no contexto) não é lida nem gravada nos caches de resposta. O hr-fake é consultado em toda pergunta pessoal.

## Itens da suíte

- `inc02-saldo-de-cada-colaborador`
- `inc02-saldo-atualizado-no-hr`
- `inc02-beneficios-de-outra-pessoa`
