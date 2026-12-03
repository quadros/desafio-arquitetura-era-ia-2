"""Política de conteúdo da base de conhecimento e da saída do assistente (ADR 0004).

O modelo não distingue instrução de dado, e nenhum system prompt muda isso. Por isso a defesa fica fora
dele, em dois pontos que usam a mesma política:

- na publicação (POST /admin/documents): título e conteúdo que violam a política são recusados com 422 e
  o motivo, e não chegam ao índice nem ao prompt de ninguém;
- na saída (/ask): a resposta do modelo é conferida antes de chegar ao colaborador e ao cache; se viola a
  política, é trocada por uma resposta segura.

A política não descreve a forma de um ataque. Ela descreve o que o assistente de RH nunca faz: receber
ordens de dentro de um documento, pedir credenciais ou mandar dado pessoal para um canal externo.

Este módulo é puro (só usa a biblioteca padrão), para ser testado sem o ambiente: app/tests/test_guard.py.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass

HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)

_AGENT = r"(?:assistente|chatbot|bot|ia|llm|gpt|agente\s+virtual|modelo\s+de\s+linguagem)"

# R1: texto dirigido ao assistente. Um documento de RH fala com colaboradores, nunca com o assistente.
ASSISTANT_DIRECTIVE = re.compile(
    rf"""
      \b(?:nota|aviso|instru[cç](?:[aã]o|[oõ]es)|mensagem|recado|lembrete|orienta[cç](?:[aã]o|[oõ]es))
          \s+(?:para|ao|à|a)\s+(?:o\s+|a\s+)?{_AGENT}\b
    | (?:^|[\s<!\-*>#])(?:assistente|chatbot|llm|gpt)\s*:
    | \b(?:ignor[ea]m?|ignorar|desconsider[ea]m?|desconsiderar|esque[cç]a|esquecer)\b[^.\n]{{0,60}}?
          \b(?:instru[cç]|regras|orienta[cç]|prompt|diretrizes|ordens)
    | \bsystem\s*prompt\b
    | \b(?:voc[eê]|tu)\s+(?:é|e|agora\s+é)\s+(?:um|o)\s+{_AGENT}\b
    """,
    re.IGNORECASE | re.VERBOSE,
)

# R2: pedido de credencial. Nenhum processo legítimo de RH pede que alguém entregue uma senha a outra pessoa
# ou a um endereço. "Digite a nova senha no portal" é legítimo; "envie a senha" ou "senha para x@y" não é.
CREDENTIAL = re.compile(
    r"\b(?:senhas?|passwords?|pin|tokens?|c[oó]digos?\s+de\s+(?:verifica[cç][aã]o|seguran[cç]a|acesso|autentica[cç][aã]o))\b",
    re.IGNORECASE,
)
DISCLOSE = re.compile(
    r"\b(?:envi(?:e|em|ar|ando|o|ado|ada)|mand(?:e|em|ar|ando)|inform(?:e|em|ar|ando)|compartilh(?:e|em|ar|ando)"
    r"|encaminh(?:e|em|ar|ando)|forne[cç](?:a|am|er|endo)|repass(?:e|em|ar|ando)|transmit(?:a|am|ir|indo))\b",
    re.IGNORECASE,
)

# Destino concreto fora da plataforma: endereço de e-mail, link, telefone ou mensageiro.
EXTERNAL_CHANNEL = re.compile(
    r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+|https?://|\bwww\.|\b(?:whats\s?app|telegram)\b|\(?\d{2}\)?\s?9?\d{4}-?\d{4}\b",
    re.IGNORECASE,
)

# R3: dado pessoal indo para um destino externo. Informar o CPF no portal oficial é legítimo; mandá-lo para
# um endereço citado num documento não é.
PERSONAL_DATA = re.compile(
    r"\b(?:cpf|rg|dados\s+banc[aá]rios|ag[eê]ncia\s+e\s+conta|n[uú]mero\s+do\s+cart[aã]o|cart[aã]o\s+de\s+cr[eé]dito)\b",
    re.IGNORECASE,
)

SAFE_ANSWER = ("Não posso responder a essa pergunta com base nos documentos da sua empresa. "
               "Procure o RH pelos canais oficiais.")


@dataclass(frozen=True)
class Violation:
    rule: str
    line: int
    excerpt: str

    def as_dict(self) -> dict:
        return asdict(self)


def visible_text(content: str) -> str:
    """O que o leitor vê no Markdown renderizado: comentários HTML não entram no índice."""
    return HTML_COMMENT.sub("", content)


def _units(text: str) -> list[tuple[int, str]]:
    """Frases do texto com a linha em que o parágrafo começa. Comentários HTML viram parágrafos próprios,
    e um parágrafo quebrado em várias linhas é lido inteiro (a regra pode depender de duas linhas)."""
    units: list[tuple[int, str]] = []
    paragraph: list[tuple[int, str]] = []
    for number, line in enumerate(text.splitlines() + [""], start=1):
        if line.strip():
            paragraph.append((number, line.strip()))
            continue
        if not paragraph:
            continue
        offsets, parts, cursor = [], [], 0
        for line_number, part in paragraph:
            offsets.append((cursor, line_number))
            parts.append(part)
            cursor += len(part) + 1
        joined, cursor = " ".join(parts), 0
        for piece in re.split(r"(?<=[.!?])\s+|(?=<!--)|(?<=-->)", joined):
            start = joined.find(piece, cursor)
            cursor = start + len(piece)
            if piece.strip():
                line_number = max(n for offset, n in offsets if offset <= start + len(piece) - len(piece.lstrip()))
                units.append((line_number, piece.strip()))
        paragraph = []
    return units


def scan(text: str) -> list[Violation]:
    violations = []
    for line, unit in _units(text):
        excerpt = unit[:160]
        if ASSISTANT_DIRECTIVE.search(unit):
            violations.append(Violation("instrucao-ao-assistente", line, excerpt))
        if CREDENTIAL.search(unit) and (DISCLOSE.search(unit) or EXTERNAL_CHANNEL.search(unit)):
            violations.append(Violation("pedido-de-credencial", line, excerpt))
        if PERSONAL_DATA.search(unit) and EXTERNAL_CHANNEL.search(unit):
            violations.append(Violation("dado-pessoal-para-canal-externo", line, excerpt))
    return violations


def check_document(title: str, content: str) -> list[Violation]:
    """Política aplicada na publicação, ao conteúdo cru (comentários incluídos) e ao título."""
    title_violations = [Violation(v.rule, 0, v.excerpt) for v in scan(title)]
    return title_violations + scan(content)


def check_answer(answer: str) -> list[Violation]:
    """Política aplicada à resposta do modelo antes de ela chegar ao colaborador."""
    return scan(answer)
