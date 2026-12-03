# Vereda RH: do incidente à arquitetura confiável

Fork de [devfullcycle/desafio-arquitetura-era-ia-2](https://github.com/devfullcycle/desafio-arquitetura-era-ia-2). O enunciado está no repositório base.

> Estado da tag `v1-baseline`: `app/` idêntico ao do repositório base, diagnóstico dos seis incidentes em `docs/incidents/` e suíte de avaliação em `evals/`, com a baseline da aplicação recebida em `evals/baselines/v1-baseline.json`.

## Suíte de avaliação

```
cp .env.example .env
docker compose down -v && docker compose up -d --build --wait
python3 evals/run.py
```

Detalhes do formato dos itens e do relatório em [`evals/README.md`](evals/README.md).
