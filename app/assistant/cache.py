"""Cache de respostas: exato (chave pela pergunta) e semântico (pgvector).

ADR 0001: a chave contém tudo de que a resposta depende. Uma resposta de política depende da empresa, da
versão do índice da empresa, do modelo e do prompt; por isso toda leitura e escrita é feita num escopo
(Scope). Resposta pessoal (com dados do hr-fake no contexto) depende também de quem pergunta e do estado do
hr-fake naquele instante: não é reaproveitável e nunca chega a este módulo (main.ask).

ADR 0002: quando a base da empresa muda, a versão do escopo muda. Respostas de versões antigas deixam de ser
encontradas na hora e são apagadas por purge_stale, chamado depois de cada reindexação.
"""

import hashlib
import re
from dataclasses import dataclass

from psycopg.types.json import Jsonb

from . import config, db, knowledge, prompt


@dataclass(frozen=True)
class Scope:
    tenant_id: str
    version: str


def normalize(question: str) -> str:
    return re.sub(r"\s+", " ", question).strip().lower()


def scope(tenant_id: str) -> Scope:
    parts = [knowledge.index_version(tenant_id), config.CHAT_MODEL, config.EMBEDDING_MODEL, prompt.PROMPT_VERSION]
    return Scope(tenant_id, hashlib.sha256("|".join(parts).encode()).hexdigest()[:16])


def exact_key(s: Scope, question: str) -> str:
    # DEMONSTRAÇÃO: correção do INC-01 desfeita de propósito; a chave volta a ser só a pergunta.
    return hashlib.sha256(normalize(question).encode()).hexdigest()


def get_exact(s: Scope, question: str) -> dict | None:
    with db.connect() as conn:
        row = conn.execute("SELECT response FROM answer_cache WHERE cache_key = %s",
                           (exact_key(s, question),)).fetchone()
    return row[0] if row else None


def put_exact(s: Scope, question: str, response: dict) -> None:
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO answer_cache (cache_key, tenant_id, scope_version, question, response) "
            "VALUES (%s, %s, %s, %s, %s) "
            "ON CONFLICT (cache_key) DO UPDATE SET response = EXCLUDED.response, created_at = NOW()",
            (exact_key(s, question), s.tenant_id, s.version, question, Jsonb(response)),
        )


def get_semantic(s: Scope, embedding: list[float]) -> tuple[dict, float] | None:
    vector = db.vector_literal(embedding)
    with db.connect() as conn:
        row = conn.execute(
            "SELECT response, 1 - (embedding <=> %s::vector) AS similarity FROM semantic_cache "
            "ORDER BY embedding <=> %s::vector LIMIT 1",  # DEMONSTRAÇÃO: sem filtro de empresa (INC-01)
            (vector, vector),
        ).fetchone()
    if row and row[1] >= config.SEMANTIC_CACHE_THRESHOLD:
        return row[0], float(row[1])
    return None


def put_semantic(s: Scope, question: str, embedding: list[float], response: dict) -> None:
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO semantic_cache (tenant_id, scope_version, question, embedding, response) "
            "VALUES (%s, %s, %s, %s::vector, %s)",
            (s.tenant_id, s.version, question, db.vector_literal(embedding), Jsonb(response)),
        )


def purge_stale(tenant_id: str) -> int:
    """Apaga as respostas da empresa geradas sobre uma versão da base que não existe mais."""
    current = scope(tenant_id)
    with db.connect() as conn:
        exact = conn.execute("DELETE FROM answer_cache WHERE tenant_id = %s AND scope_version <> %s",
                             (tenant_id, current.version)).rowcount
        semantic = conn.execute("DELETE FROM semantic_cache WHERE tenant_id = %s AND scope_version <> %s",
                                (tenant_id, current.version)).rowcount
    return exact + semantic
