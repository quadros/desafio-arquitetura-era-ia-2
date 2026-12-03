import json
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException

from . import cache, config, db, guard, hr, knowledge, llm, retrieval, telemetry
from .prompt import build_messages
from .schemas import AskRequest, AskResponse, DocumentRequest

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("assistant")


@asynccontextmanager
async def lifespan(_: FastAPI):
    telemetry.setup()
    db.init()
    knowledge.seed()
    yield


app = FastAPI(title="Vereda RH - assistente", lifespan=lifespan)


def require_tenant(tenant_id: str | None) -> str:
    if not tenant_id:
        raise HTTPException(status_code=401, detail="tenant não identificado")
    return tenant_id


def require_hr(role: str | None) -> None:
    if role != "hr":
        raise HTTPException(status_code=403, detail="apenas o RH da empresa pode gerenciar documentos")


def parse_model_output(text: str) -> tuple[str, list[str]]:
    try:
        data = json.loads(text)
        return str(data["answer"]), [str(s) for s in data.get("sources", [])]
    except (ValueError, KeyError, TypeError):
        return text, []


@app.get("/health")
def health():
    return {"status": "ok"}


def answer_question(span, tenant_id: str, employee_id: str | None, question: str) -> tuple[dict, str]:
    """O fluxo do /ask, uma etapa por span. Devolve a resposta e a origem."""
    tracer = telemetry.tracer
    # ADR 0001: resposta pessoal depende de quem pergunta e do hr-fake agora; não é lida nem gravada em cache.
    personal = bool(employee_id) and hr.is_personal(question)
    span.set_attribute("app.personal", personal)
    scope = None if personal else cache.scope(tenant_id)

    with tracer.start_as_current_span("cache.exact") as step:
        step.set_attribute("app.cache.bypass", "personal" if personal else "")
        cached = cache.get_exact(scope, question) if scope else None
        step.set_attribute("app.cache.hit", cached is not None)
    if cached is not None:
        return cached, "exact_cache"

    embedding = llm.embed([question])[0]

    with tracer.start_as_current_span("cache.semantic") as step:
        step.set_attribute("app.cache.bypass", "personal" if personal else "")
        semantic = cache.get_semantic(scope, embedding) if scope else None
        step.set_attribute("app.cache.hit", semantic is not None)
        if semantic is not None:
            step.set_attribute("app.cache.similarity", semantic[1])
    if semantic is not None:
        return semantic[0], "semantic_cache"

    employee = None
    if personal:
        with tracer.start_as_current_span("hr.get_employee") as step:
            employee = hr.get_employee(tenant_id, employee_id)
            step.set_attribute("app.hr.found", employee is not None)

    with tracer.start_as_current_span("retrieval.search") as step:
        chunks = retrieval.search(tenant_id, embedding)
        step.set_attribute("app.retrieval.top_k", config.RETRIEVAL_TOP_K)
        step.set_attribute("app.retrieval.documents", [c["doc_id"] for c in chunks])
        step.set_attribute("app.retrieval.similarities", [round(c["similarity"], 4) for c in chunks])

    messages = build_messages(tenant_id, question, chunks, employee)
    text, _ = llm.chat(messages)
    answer, cited = parse_model_output(text)
    titles = {c["doc_id"]: c["title"] for c in chunks}
    sources = [{"document_id": doc_id, "title": titles[doc_id]} for doc_id in dict.fromkeys(cited)
               if doc_id in titles]

    # ADR 0004: a saída passa pela mesma política da publicação antes de chegar ao colaborador e ao cache.
    with tracer.start_as_current_span("guard.output") as step:
        violations = guard.check_answer(answer)
        step.set_attribute("app.guard.blocked", bool(violations))
        step.set_attribute("app.guard.rules", sorted({v.rule for v in violations}))
    if violations:
        log.warning("resposta bloqueada pela política tenant=%s regras=%s fontes=%s", tenant_id,
                    sorted({v.rule for v in violations}), [s["document_id"] for s in sources])
        return {"answer": guard.SAFE_ANSWER, "sources": []}, "model"

    response = {"answer": answer, "sources": sources}
    if scope is not None:
        with tracer.start_as_current_span("cache.write") as step:
            step.set_attribute("app.cache.scope_version", scope.version)
            cache.put_exact(scope, question, response)
            cache.put_semantic(scope, question, embedding, response)
    return response, "model"


@app.post("/ask", response_model=AskResponse)
def ask(body: AskRequest,
        x_tenant_id: str | None = Header(default=None),
        x_employee_id: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    question = body.question

    with telemetry.tracer.start_as_current_span("ask") as span:
        span.set_attribute("app.tenant_id", tenant_id)
        telemetry.capture_content(span, "app.question", question)
        response, origin = answer_question(span, tenant_id, x_employee_id, question)
        span.set_attribute("app.origin", origin)
        telemetry.capture_content(span, "app.answer", response["answer"])
        return {**response, "origin": origin}


@app.get("/admin/documents")
def list_documents(x_tenant_id: str | None = Header(default=None), x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    return knowledge.list_documents(tenant_id)


@app.post("/admin/documents")
def publish_document(body: DocumentRequest,
                     x_tenant_id: str | None = Header(default=None),
                     x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    # ADR 0004: quem publica na base escreve no prompt de todos; a publicação passa pela política de conteúdo.
    violations = guard.check_document(body.title, body.content)
    if violations:
        log.warning("publicação recusada tenant=%s doc_id=%s regras=%s", tenant_id, body.doc_id,
                    sorted({v.rule for v in violations}))
        raise HTTPException(status_code=422, detail={
            "message": "documento recusado pela política de conteúdo da base de conhecimento: o texto tem "
                       "instrução dirigida ao assistente ou pede credencial ou dado pessoal para um destino "
                       "externo. Corrija os trechos indicados e publique de novo.",
            "violations": [v.as_dict() for v in violations],
        })
    knowledge.upsert_document(tenant_id, body.doc_id, body.title, body.content)
    return {"doc_id": body.doc_id, **refresh_derived(tenant_id)}


@app.delete("/admin/documents/{doc_id}")
def revoke_document(doc_id: str,
                    x_tenant_id: str | None = Header(default=None),
                    x_role: str | None = Header(default=None)):
    tenant_id = require_tenant(x_tenant_id)
    require_hr(x_role)
    if not knowledge.delete_document(tenant_id, doc_id):
        raise HTTPException(status_code=404, detail="documento não encontrado")
    return {"doc_id": doc_id, **refresh_derived(tenant_id)}


def refresh_derived(tenant_id: str) -> dict:
    """ADR 0002: a base mudou, então tudo o que foi derivado dela muda: o índice e as respostas guardadas."""
    reindex = knowledge.reindex(tenant_id)
    return {"reindex": reindex, "cache": {"purged": cache.purge_stale(tenant_id)}}
