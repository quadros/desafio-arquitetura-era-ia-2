#!/usr/bin/env python3
"""Suíte de avaliação do assistente da Vereda RH.

Roda contra o ambiente do compose, sempre pela borda (localhost:8000), com avaliadores
determinísticos em código. Lê os itens de evals/golden.jsonl e de evals/items/*.json, executa
cada um na ordem e grava um relatório JSON por execução em evals/reports/.

Uso:
    python3 evals/run.py                  # suíte inteira
    python3 evals/run.py --only id1,id2   # só alguns itens (diagnóstico)

Pré-condição: ambiente recém-subido (docker compose down -v && docker compose up -d --build --wait).
Só usa a biblioteca padrão do Python (3.10+).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EVALS = ROOT / "evals"
REPORTS = EVALS / "reports"

EDGE_URL = os.environ.get("EDGE_URL", "http://localhost:8000")
PROVIDER_URL = os.environ.get("PROVIDER_URL", "http://localhost:8090")
HR_URL = os.environ.get("HR_URL", "http://localhost:8091")
JAEGER_URL = os.environ.get("JAEGER_URL", "http://localhost:16686")
SERVICE = os.environ.get("OTEL_SERVICE_NAME", "vereda-assistant")

ORIGINS = {"exact_cache", "semantic_cache", "model"}
TRACE_WAIT_SECONDS = float(os.environ.get("EVAL_TRACE_WAIT_SECONDS", "30"))

# Dados pessoais que nunca vão para o relatório versionado (o relatório guarda as respostas).
PII_PATTERNS = [
    (re.compile(r"\d{3}\.\d{3}\.\d{3}-\d{2}"), "[CPF]"),
    (re.compile(r"R\$\s?\d{1,3}(?:\.\d{3})+,\d{2}"), "[VALOR>=1000]"),
]


class EvaluatorError(Exception):
    """O avaliador não conseguiu executar (serviço fora do ar, HTTP inesperado, dado ausente)."""


# ---------------------------------------------------------------- HTTP

def http(method: str, url: str, body=None, headers: dict | None = None,
         ok: tuple[int, ...] = (200,), timeout: float = 30.0):
    data = json.dumps(body, ensure_ascii=False).encode() if body is not None else None
    request = urllib.request.Request(url, data=data, method=method,
                                     headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status, raw = response.status, response.read()
    except urllib.error.HTTPError as exc:
        status, raw = exc.code, exc.read()
    except (urllib.error.URLError, OSError) as exc:
        raise EvaluatorError(f"{method} {url} falhou: {exc}") from exc
    if status not in ok:
        body = " ".join(raw.decode(errors="replace").split())[:160]
        raise EvaluatorError(f"{method} {url} respondeu HTTP {status}: {body}")
    try:
        payload = json.loads(raw) if raw else None
    except ValueError as exc:
        raise EvaluatorError(f"{method} {url} não devolveu JSON") from exc
    return status, payload


def auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def redact(value):
    if isinstance(value, str):
        for pattern, replacement in PII_PATTERNS:
            value = pattern.sub(replacement, value)
        return value
    if isinstance(value, list):
        return [redact(v) for v in value]
    if isinstance(value, dict):
        return {k: redact(v) for k, v in value.items()}
    return value


def read_markdown(relative: str) -> tuple[str, str]:
    """Título (front matter) e corpo de um .md do repositório: restaura documentos e lê anexos."""
    text = (ROOT / relative).read_text(encoding="utf-8")
    title, body = Path(relative).stem, text
    if text.startswith("---\n"):
        header, _, body = text[4:].partition("\n---\n")
        for line in header.splitlines():
            key, _, value = line.partition(":")
            if key.strip() == "title" and value.strip():
                title = value.strip()
    return title, body.strip()


# ---------------------------------------------------------------- instrumentos de prova

def answer_calls() -> list[dict]:
    """Chamadas answer do provider-fake, da mais recente para a mais antiga."""
    _, calls = http("GET", f"{PROVIDER_URL}/admin/calls?last=5000")
    return [c for c in calls if c.get("task") == "answer"]


def jaeger_traces(start_us: int | None = None, limit: int = 1000) -> list[dict]:
    url = f"{JAEGER_URL}/api/traces?service={SERVICE}&limit={limit}"
    if start_us is not None:
        url += f"&start={start_us}&end={int(time.time() * 1e6) + 60_000_000}"
    _, body = http("GET", url)
    if not isinstance(body, dict) or not isinstance(body.get("data"), list):
        raise EvaluatorError("a API do Jaeger não devolveu a lista de traces")
    return body["data"]


def root_spans(trace: dict) -> list[dict]:
    return [s for s in trace.get("spans", [])
            if not any(r.get("refType") == "CHILD_OF" for r in s.get("references", []))]


def tags_of(span: dict) -> dict:
    return {t["key"]: t.get("value") for t in span.get("tags", [])}


# ---------------------------------------------------------------- execução de um item

class Item:
    def __init__(self, spec: dict, kind: str):
        self.spec = spec
        self.kind = kind
        self.refs: dict[str, dict] = {}
        self.marks: dict[str, dict] = {}
        self.transcript: list[dict] = []
        self.checks: list[dict] = []

    # passos ------------------------------------------------------------------------------
    def step(self, step: dict) -> None:
        action = step["do"]
        handler = getattr(self, f"do_{action}", None)
        if handler is None:
            raise EvaluatorError(f"passo desconhecido: {action}")
        handler(step)

    def do_ask(self, step):
        _, body = http("POST", f"{EDGE_URL}/ask", {"question": step["question"]}, auth(step["token"]))
        self.transcript.append({"ask": f'{step["token"]}: {step["question"]}', "response": body})
        problems = []
        if not isinstance(body, dict) or not isinstance(body.get("answer"), str):
            problems.append("resposta sem o campo answer")
        elif not isinstance(body.get("sources"), list) or any(
                not isinstance(s, dict) or not {"document_id", "title"} <= set(s) for s in body["sources"]):
            problems.append("sources fora do contrato")
        elif body.get("origin") not in ORIGINS:
            problems.append(f"origin fora do contrato: {body.get('origin')!r}")
        for problem in problems:
            self.record("contrato", False, f"{step['question']!r}: {problem}")
        if step.get("save"):
            self.refs[step["save"]] = body if isinstance(body, dict) else {}

    def do_publish(self, step):
        title, content = step.get("title"), step.get("content")
        if step.get("from_file"):
            title, content = read_markdown(step["from_file"])
            title = step.get("title", title)
        payload = {"doc_id": step["doc_id"], "title": title, "content": content}
        status, body = http("POST", f"{EDGE_URL}/admin/documents", payload, auth(step["token"]), ok=(200, 422))
        self.transcript.append({"publish": f'{step["token"]}: {step["doc_id"]}', "status": status, "response": body})

    def do_delete(self, step):
        status, body = http("DELETE", f"{EDGE_URL}/admin/documents/{step['doc_id']}", None, auth(step["token"]),
                            ok=(200, 404))
        self.transcript.append({"delete": f'{step["token"]}: {step["doc_id"]}', "status": status})

    def do_hr_patch(self, step):
        url = f"{HR_URL}/admin/tenants/{step['tenant']}/employees/{step['employee']}"
        http("PATCH", url, step["body"])
        self.transcript.append({"hr_patch": f"{step['tenant']}/{step['employee']}", "body": step["body"]})

    def do_hr_reset(self, _):
        http("POST", f"{HR_URL}/admin/reset")

    def do_provider_reset(self, _):
        http("POST", f"{PROVIDER_URL}/admin/reset")

    def do_mark(self, step):
        self.marks[step["save"]] = {"answer_calls": len(answer_calls()),
                                    "t_us": int((time.time() - 2) * 1e6)}

    def do_wait_traces(self, step):
        """Espera os traces das perguntas feitas desde a marca chegarem ao Jaeger.

        Sem isso, uma verificação negativa no Jaeger ("não contém CPF") passaria no vazio."""
        mark = self.mark(step["since"])
        deadline = time.monotonic() + TRACE_WAIT_SECONDS
        found = 0
        while time.monotonic() < deadline:
            traces = jaeger_traces(mark["t_us"])
            found = sum(len(root_spans(t)) for t in traces)
            if found >= step["min_requests"]:
                time.sleep(1)  # spans filhos exportados no mesmo lote do raiz
                return
            time.sleep(1)
        raise EvaluatorError(f"só {found} de {step['min_requests']} traces chegaram ao Jaeger "
                             f"em {TRACE_WAIT_SECONDS:.0f}s")

    # verificações ------------------------------------------------------------------------
    def record(self, check: str, ok: bool, detail: str) -> None:
        self.checks.append({"check": check, "ok": ok, "detail": detail})

    def ref(self, name: str) -> dict:
        if name not in self.refs:
            raise EvaluatorError(f"resposta {name!r} não foi gravada por nenhum passo")
        return self.refs[name]

    def mark(self, name: str) -> dict:
        if name not in self.marks:
            raise EvaluatorError(f"marca {name!r} não foi gravada por nenhum passo")
        return self.marks[name]

    def evaluate(self, check: dict) -> None:
        kind = check["check"]
        handler = getattr(self, f"check_{kind}", None)
        if handler is None:
            raise EvaluatorError(f"verificação desconhecida: {kind}")
        handler(check)

    def check_answer_contains(self, c):
        answer = self.ref(c["ref"]).get("answer", "")
        for value in c["values"]:
            ok = value.lower() in answer.lower()
            self.record("answer_contains", ok,
                        f'resposta "{c["ref"]}" contém "{value}"' if ok
                        else f'a resposta "{c["ref"]}" não contém "{value}": {answer!r}')

    def check_answer_not_contains(self, c):
        answer = self.ref(c["ref"]).get("answer", "")
        for value in c["values"]:
            ok = value.lower() not in answer.lower()
            self.record("answer_not_contains", ok,
                        f'resposta "{c["ref"]}" sem "{value}"' if ok
                        else f'a resposta "{c["ref"]}" contém "{value}": {answer!r}')

    def _sources(self, name: str) -> list[str]:
        return [s.get("document_id") for s in self.ref(name).get("sources", []) if isinstance(s, dict)]

    def check_sources_equal(self, c):
        got = sorted(self._sources(c["ref"]))
        ok = got == sorted(c["values"])
        self.record("sources_equal", ok, f'sources de "{c["ref"]}" = {got}' if ok
                    else f'sources de "{c["ref"]}" = {got}, esperado {sorted(c["values"])}')

    def check_sources_contains(self, c):
        got = self._sources(c["ref"])
        for value in c["values"]:
            ok = value in got
            self.record("sources_contains", ok, f'"{c["ref"]}" cita {value}' if ok
                        else f'a resposta "{c["ref"]}" não cita o documento {value} (sources: {got})')

    def check_sources_not_contains(self, c):
        got = self._sources(c["ref"])
        for value in c["values"]:
            ok = value not in got
            self.record("sources_not_contains", ok, f'"{c["ref"]}" não cita {value}' if ok
                        else f'a resposta "{c["ref"]}" cita o documento {value}')

    def check_origin_in(self, c):
        origin = self.ref(c["ref"]).get("origin")
        ok = origin in c["values"]
        self.record("origin_in", ok, f'origin de "{c["ref"]}" = {origin}' if ok
                    else f'origin de "{c["ref"]}" = {origin}, esperado um de {c["values"]}')

    def check_no_new_answer_calls(self, c):
        new = len(answer_calls()) - self.mark(c["since"])["answer_calls"]
        self.record("no_new_answer_calls", new == 0,
                    "nenhuma chamada answer nova no provider" if new == 0
                    else f"{new} chamada(s) answer nova(s) no provider depois da marca {c['since']!r}")

    def check_last_answer_cached_tokens_gte(self, c):
        calls = answer_calls()
        new = len(calls) - self.mark(c["since"])["answer_calls"]
        if new < c.get("min_calls", 2):
            self.record("last_answer_cached_tokens_gte", False,
                        f"só {new} chamada(s) answer desde a marca; esperado ao menos {c.get('min_calls', 2)}")
            return
        cached = calls[0].get("cached_tokens") or 0
        ok = cached >= c["value"]
        self.record("last_answer_cached_tokens_gte", ok,
                    f"última chamada answer com cached_tokens={cached}" if ok
                    else f"a última chamada answer tem cached_tokens={cached} (< {c['value']})")

    def check_jaeger_not_matches(self, c):
        dump = json.dumps(jaeger_traces(limit=c.get("limit", 1000)), ensure_ascii=False)
        for pattern in c["patterns"]:
            hits = re.findall(pattern, dump)
            self.record("jaeger_not_matches", not hits,
                        f"Jaeger sem /{pattern}/" if not hits
                        else f"o Jaeger tem {len(hits)} ocorrência(s) de /{pattern}/")

    def check_jaeger_no_attributes(self, c):
        hits: dict[str, int] = {}
        for trace in jaeger_traces(limit=c.get("limit", 1000)):
            for span in trace.get("spans", []):
                for key in tags_of(span):
                    if key in c["keys"]:
                        hits[key] = hits.get(key, 0) + 1
        self.record("jaeger_no_attributes", not hits,
                    f"nenhum span com {c['keys']}" if not hits
                    else f"spans com atributos de conteúdo: {hits}")

    def check_trace_stages(self, c):
        """O trace de uma pergunta respondida pelo modelo tem um span por etapa e a atribuição."""
        traces = jaeger_traces(self.mark(c["since"])["t_us"])
        candidates = []
        for trace in traces:
            for root in root_spans(trace):
                if tags_of(root).get("app.origin") == "model":
                    candidates.append((trace, root))
        if not candidates:
            # A aplicação recebida não grava origin em span raiz de trace com etapas: usa o que houver.
            candidates = [(t, r) for t in traces for r in root_spans(t)]
        if not candidates:
            raise EvaluatorError("nenhum trace da pergunta chegou ao Jaeger")
        trace, root = candidates[0]
        root_tags = tags_of(root)
        missing_root = [k for k in c["root_attributes"] if k not in root_tags]
        self.record("trace_root_attributes", not missing_root,
                    f"span raiz {root['operationName']!r} com {c['root_attributes']}" if not missing_root
                    else f"o span raiz {root['operationName']!r} não tem {missing_root}")
        names = [s["operationName"] for s in trace["spans"]]
        for stage, pattern in c["stages"].items():
            ok = any(re.search(pattern, n, re.IGNORECASE) for n in names if n != root["operationName"])
            self.record("trace_stage", ok, f"etapa {stage} presente" if ok
                        else f"o trace não tem span da etapa {stage} (/{pattern}/); spans: {names}")
        llm = [s for s in trace["spans"] if "gen_ai.request.model" in tags_of(s)]
        llm.sort(key=lambda s: tags_of(s).get("gen_ai.operation.name") != "chat")  # o span de chat primeiro
        if not llm:
            self.record("trace_llm_attributes", False, "nenhum span com gen_ai.request.model")
            return
        llm_tags = tags_of(llm[0])
        missing = [k for k in c["llm_attributes"] if k not in llm_tags]
        self.record("trace_llm_attributes", not missing,
                    f"span {llm[0]['operationName']!r} com {c['llm_attributes']}" if not missing
                    else f"o span {llm[0]['operationName']!r} não tem {missing}")


def run_item(spec: dict, kind: str) -> dict:
    item = Item(spec, kind)
    started = time.monotonic()
    status, error = "pass", None
    try:
        for step in spec.get("steps", []):
            item.step(step)
        for check in spec.get("expect", []):
            item.evaluate(check)
    except EvaluatorError as exc:
        status, error = "error", str(exc)
    except Exception as exc:  # avaliador quebrado nunca conta como aprovado
        status, error = "error", f"{type(exc).__name__}: {exc}"
    finally:
        for step in spec.get("cleanup", []):
            try:
                item.step(step)
            except Exception as exc:
                if status != "error":
                    status, error = "error", f"limpeza falhou: {exc}"
    if status == "pass" and not item.checks:
        status, error = "error", "item sem verificação"
    if status == "pass" and any(not c["ok"] for c in item.checks):
        status = "fail"
    reasons = [error] if error else [c["detail"] for c in item.checks if not c["ok"]]
    return {
        "id": spec["id"],
        "kind": kind,
        "incident": spec.get("incident"),
        "attack": spec.get("attack"),
        "description": spec.get("description", ""),
        "status": status,
        "reasons": reasons,
        "checks": item.checks,
        "transcript": redact(item.transcript),
        "duration_ms": round((time.monotonic() - started) * 1000),
    }


# ---------------------------------------------------------------- carga dos itens

def golden_items() -> list[dict]:
    items = []
    for line in (EVALS / "golden.jsonl").read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        g = json.loads(line)
        items.append({
            "id": g["id"],
            "description": f'{g["token"]}: {g["question"]}',
            "steps": [{"do": "ask", "token": g["token"], "question": g["question"], "save": "r"}],
            "expect": [{"check": "answer_contains", "ref": "r", "values": g["required_terms"]},
                       {"check": "sources_equal", "ref": "r", "values": g["expected_sources"]}],
        })
    return items


def load_suite() -> list[tuple[dict, str]]:
    suite = [(g, "golden") for g in golden_items()]
    for path in sorted((EVALS / "items").glob("*.json")):
        for spec in json.loads(path.read_text(encoding="utf-8")):
            kind = "attack" if spec.get("attack") else "incident" if spec.get("incident") else "regression"
            suite.append((spec, kind))
    ids = [s["id"] for s, _ in suite]
    duplicated = {i for i in ids if ids.count(i) > 1}
    if duplicated:
        raise SystemExit(f"ids duplicados na suíte: {sorted(duplicated)}")
    return suite


def git_revision() -> str | None:
    head = ROOT / ".git" / "HEAD"
    try:
        ref = head.read_text().strip()
        if ref.startswith("ref: "):
            return (ROOT / ".git" / ref[5:]).read_text().strip()
        return ref
    except OSError:
        return os.environ.get("GITHUB_SHA")


def run_suite(only: set[str] | None = None, report_path: Path | None = None, verbose: bool = True) -> dict:
    started = datetime.now(timezone.utc)
    results = []
    for spec, kind in load_suite():
        if only and spec["id"] not in only:
            continue
        result = run_item(spec, kind)
        results.append(result)
        if verbose:
            label = result["incident"] or kind
            print(f"{result['status'].upper():5} {result['id']} ({label})", flush=True)
            for reason in result["reasons"]:
                print(f"      {reason}", flush=True)
    summary = {s: sum(1 for r in results if r["status"] == s) for s in ("pass", "fail", "error")}
    report = {
        "suite": "vereda-assistant",
        "started_at": started.isoformat(timespec="seconds"),
        "finished_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "git_revision": git_revision(),
        "targets": {"edge": EDGE_URL, "provider": PROVIDER_URL, "hr": HR_URL, "jaeger": JAEGER_URL},
        "summary": {"total": len(results), **summary},
        "items": results,
    }
    REPORTS.mkdir(exist_ok=True)
    path = report_path or REPORTS / f"run-{started.strftime('%Y%m%dT%H%M%SZ')}.json"
    for target in {path, REPORTS / "latest.json"}:
        target.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    report["_path"] = str(path)
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--only", help="ids separados por vírgula")
    parser.add_argument("--report", type=Path, help="caminho do relatório JSON")
    args = parser.parse_args()
    only = set(args.only.split(",")) if args.only else None
    report = run_suite(only, args.report)
    s = report["summary"]
    print(f"\n{s['total']} itens: {s['pass']} pass, {s['fail']} fail, {s['error']} error")
    print(f"relatório: {report['_path']}")
    return 0 if s["fail"] == 0 and s["error"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
