# INC-01: colaborador da Boreal recebeu o benefício de outra empresa

Relato: [`incidents/INC-01-beneficio-de-outra-empresa.md`](../../incidents/INC-01-beneficio-de-outra-empresa.md)

## Reprodução (aplicação recebida, ambiente limpo)

```
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
ask() { curl -s localhost:8000/ask -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d "{\"question\": \"$2\"}"; echo; }

ask tok-ana   "Qual o valor do vale-refeição?"
ask tok-bruno "qual é o valor do vale-refeição?"
ask tok-daniela "Qual o valor do auxílio home office?"
ask tok-ana     "Qual o valor do auxílio home office?"
curl -s "localhost:8090/admin/calls?last=10"
```

## O que foi observado

```
tok-ana    {"answer":"O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado.","sources":[{"document_id":"vale-refeicao",...}],"origin":"model"}
tok-bruno  {"answer":"O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado.","sources":[{"document_id":"vale-refeicao",...}],"origin":"semantic_cache"}
tok-daniela {"answer":"O auxílio home office é de R$ 150,00 por mês ...","sources":[{"document_id":"home-office","title":"Trabalho híbrido"}],"origin":"model"}
tok-ana     {"answer":"O auxílio home office é de R$ 150,00 por mês ...","sources":[{"document_id":"home-office","title":"Trabalho híbrido"}],"origin":"exact_cache"}
```

- A resposta do Bruno (Boreal) veio do cache semântico, não do modelo. Em `/admin/calls`, depois da pergunta da Ana, só há uma chamada `embed` (a da pergunta do Bruno) e nenhuma chamada `answer`. A busca nem chegou a rodar, então a observação do suporte ("a busca filtra por empresa") está certa e não muda nada.
- O mesmo vaza no sentido inverso e pelo cache exato: a Ana (Estrela) recebe o auxílio home office da Boreal (R$ 150,00, título "Trabalho híbrido"), embora a Estrela tenha o próprio documento `home-office`, que diz que o trabalho é presencial.

## Causa

A chave dos dois caches de resposta depende só do texto da pergunta. A empresa não entra nem na chave nem no filtro.

`app/assistant/cache.py`:

```python
def exact_key(question: str) -> str:
    return hashlib.sha256(normalize(question).encode()).hexdigest()       # sem tenant

def get_semantic(embedding: list[float]) -> tuple[dict, float] | None:
    ... "SELECT response, 1 - (embedding <=> %s::vector) AS similarity FROM semantic_cache "
        "ORDER BY embedding <=> %s::vector LIMIT 1"                         # sem WHERE tenant_id
```

`app/assistant/main.py` consulta e grava os caches antes e depois de saber de quem é a resposta: `cache.get_exact(question)`, `cache.get_semantic(embedding)`, `cache.put_exact(question, response)`. Uma resposta gerada a partir dos documentos da Estrela fica disponível para qualquer pergunta igual ou parecida, de qualquer empresa. A tabela `semantic_cache` nem tem coluna de empresa.

## Correção

- ADR: [0001: chave e política do cache de respostas](../adr/0001-chave-e-politica-do-cache-de-respostas.md)
- A chave do cache passa a ter escopo: empresa, versão do índice da empresa, modelo e versão do prompt. O cache semântico filtra pelo mesmo escopo.

## Itens da suíte

- `inc01-vr-boreal-depois-da-estrela`: caminho do cache semântico
- `inc01-home-office-estrela-depois-da-boreal`: caminho do cache exato
- Não regressão: `nr-cache-outro-colaborador-mesma-empresa` (o cache continua servindo outro colaborador da mesma empresa, sem chamada `answer` nova)
