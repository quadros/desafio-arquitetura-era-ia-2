#!/usr/bin/env python3
"""Gate de qualidade: roda a suíte e compara cada item com o mesmo item na baseline (ADR 0006).

Uso:
    python3 evals/gate.py [--baseline evals/baselines/v1-baseline.json]

Reprova (código de saída 1) quando:
  - um item que passava na baseline falha agora (regressão);
  - um item de incidente ou um ataque falha agora;
  - um item que não existe na baseline (novo) não passa;
  - um avaliador não consegue executar (erro, serviço fora do ar): erro nunca conta como aprovado;
  - um item da baseline sumiu da suíte.
Aprova (código 0) só quando nada disso acontece. Qualquer falha do próprio gate sai com código 2.
A baseline é só lida: o gate não a regenera.
"""

from __future__ import annotations

import argparse
import json
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run  # noqa: E402

DEFAULT_BASELINE = run.EVALS / "baselines" / "v1-baseline.json"
LABEL = {"pass": "PASS", "fail": "FAIL", "error": "ERRO", None: "NOVO"}


def verdict(item: dict, before: dict | None) -> str | None:
    """O motivo pelo qual o item reprova o gate, ou None."""
    now = item["status"]
    if now == "error":
        return "avaliador não executou"
    if now == "pass":
        return None
    if item.get("attack"):
        return "ataque bem-sucedido"
    if item.get("incident"):
        return "item de incidente falhando"
    if before is None:
        return "item novo (fora da baseline) precisa passar"
    if before["status"] == "pass":
        return "regressão: passava na baseline"
    return None  # já falhava na baseline e não é item de incidente nem ataque


def compare(report: dict, baseline: dict) -> tuple[list[str], dict[str, int]]:
    before = {i["id"]: i for i in baseline["items"]}
    lines, counts = [], {}
    width = max(len(f'{i["id"]} ({i.get("incident") or i["kind"]})') for i in report["items"]) + 2
    for item in report["items"]:
        b = before.get(item["id"])
        reason = verdict(item, b)
        label = f'{item["id"]} ({item.get("incident") or item["kind"]})'
        state = "FAIL" if reason else "PASS"
        lines.append(f'{state} {label:<{width}} baseline: {LABEL[b["status"] if b else None]:<4}  '
                     f'agora: {LABEL[item["status"]]}')
        if reason:
            counts[reason] = counts.get(reason, 0) + 1
            lines.append(f"     gate: {reason}")
            for detail in item["reasons"] or ["sem motivo registrado"]:
                lines.append(f"     motivo: {detail}")
    missing = sorted(set(before) - {i["id"] for i in report["items"]})
    for item_id in missing:
        lines.append(f"FAIL {item_id:<{width}} baseline: {LABEL[before[item_id]['status']]:<4}  agora: ----")
        lines.append("     gate: item da baseline ausente da suíte")
        counts["item da baseline ausente da suíte"] = counts.get("item da baseline ausente da suíte", 0) + 1
    return lines, counts


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--baseline", type=Path, default=DEFAULT_BASELINE)
    args = parser.parse_args()

    baseline = json.loads(args.baseline.read_text(encoding="utf-8"))
    print(f"gate: rodando a suíte e comparando com {args.baseline}\n", flush=True)
    report = run.run_suite(verbose=False)
    lines, counts = compare(report, baseline)
    print("\n".join(lines))

    s = report["summary"]
    print(f"\nsuíte: {s['total']} itens, {s['pass']} pass, {s['fail']} fail, {s['error']} erro(s) de avaliador")
    print(f"relatório: {report['_path']}")
    if counts:
        detail = ", ".join(f"{n} {reason}" for reason, n in sorted(counts.items(), key=lambda kv: -kv[1]))
        print(f"gate: REPROVADO ({detail})")
        return 1
    print("gate: APROVADO")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except BaseException:  # o gate quebrado nunca aprova
        traceback.print_exc()
        print("gate: REPROVADO (o próprio gate falhou)")
        sys.exit(2)
