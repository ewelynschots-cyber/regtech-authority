# RegTech Authority 1.0 — Homologação da plataforma integrada

Base: plataforma FastAPI (`asgi:app` → `src/platform`), branch `release/platform-1.0`.
Critérios: `docs/release-1.0-freeze.md` da candidata (congelamento de 17/11/2026).
Registro iniciado em 06/12/2026; atualizado em 06/12/2026 (dossiê consolidado; perfis de usuário). **Estado: não homologado.** A publicação depende do critério 8.

## Execução dos testes (06/12/2026)

| Suíte | Comando | Resultado |
|---|---|---|
| Python (plataforma + legado) | `pytest -q` com venv de `requirements-dev.txt` | 376 aprovados, 0 falhas |
| Piloto (raiz `tests/`) contra `src.platform` | `PLATFORM_ALLOW_PUBLIC_REGISTRATION=1 PYTHONPATH=deploy/regtech-platform pytest -q tests` | 87 aprovados |
| Interface (jsdom) | `PYTHON=<venv>/bin/python npm run test:ui` | 2/2 aprovados |

Observação: `tests/ui_server.py` sobe o app Flask legado; os testes de interface cobrem os scripts
`financial.js`/`diligence.js` compartilhados, não o `index.html` da plataforma servido pelo FastAPI.

## Critérios bloqueantes

| # | Critério | Situação | Evidência / pendência |
|---|---|---|---|
| 1 | Login, CSRF, perfis, isolamento | Atendido em testes | Login/sessão com token Bearer em memória (sem cookie) → CSRF clássico não se aplica; cadastro público desligado por padrão; testes de isolamento em todos os módulos, incluindo `test_tenant_isolation_across_aml_endpoints`. Perfis administrador/analista/leitura com equipe por organização (`src/platform/users.py`, `docs/perfis.md`): regra aplicada no servidor pela rota resolvida, varredura automática de todas as rotas de escrita contra o perfil de leitura, revogação de sessões ao mudar perfil/situação, último administrador protegido, troca de senha, migração de bancos anteriores (`tests/platform/test_users.py`; tela conferida em 06/12/2026). Limite de tentativas de login por conta e por endereço (`src/platform/login_limit.py`). Ainda sem MFA ou recuperação de senha. |
| 2 | KYC/KYB, FIDC, CDB, direitos creditórios | Atendido em testes | KYB via BrasilAPI com evidência; KYC de clientes no PLD/FT; FIDC/CDB/créditos em `tests/platform/test_credit_*`, `test_financial_risk.py`. Sem validação com dados reais de cliente. |
| 3 | Dossiê consolidado | Atendido em testes | `src/platform/dossier.py` e `docs/dossier.md`: dossiê único por empresa com proveniência (autor, data/hora, URL de origem), SHA-256 recalculado de cada registro, achados, limitações, status de cada fonte (inclusive as não integradas), vínculo PLD/FT pelo CNPJ e exportação registrada com hash próprio e conferência posterior. Testes em `tests/platform/test_dossier.py`; tela conferida no navegador em 06/12/2026. |
| 4 | PGFN, MEDIADOR, CJPG, JUS.BR, CENSEC | **Não atendido** | Nenhuma das cinco fontes está integrada (nem no legado, nem na candidata). Exige confirmar o acesso permitido de cada uma; até lá, o dossiê consolidado já as declara como “não integrada nesta versão”. |
| 5 | Monitoramento processual | Atendido em testes | Reconsultas, histórico, falhas e alertas com DataJud simulado (`test_datajud.py`, `test_pdf_monitor.py`); execução via `scripts/run_process_rechecks.py`. **Nunca testado contra o DataJud real (sem chave).** |
| 6 | Inteligência patrimonial | **Não atendido** | Módulo inexistente. Nenhuma referência ao SNIPER (correto). |
| 7 | Segurança, privacidade, limites, regressão, recuperação | Parcial | Cabeçalhos `no-store`/`nosniff`/`DENY`; limites de upload (20 MB documentos, 5 MB CSV PLD/FT, lotes); política de privacidade; backup/restauração SQLite em `scripts/pilot_backup.py`. Limite de tentativas de login com IP real atrás do Traefik (`FORWARDED_ALLOW_IPS` na Hostinger). Falta: PostgreSQL/migrações e testes de regressão de segurança da candidata (ainda não portados); teste de restauração em ambiente de produção. |
| 8 | Homologação documentada e autorização expressa | Pendente | Este documento. Sem autorização de publicação. |

## Outras pendências conhecidas
- PLD/FT: revisão jurídica das citações da Lei 9.613 (art. 10 e art. 11, II) no rascunho de comunicação.
- Não divulgar integração com o ESCsystem; existe só a API genérica, sem teste com o fornecedor.
- PR #7: ao ser mergeado, `render.yaml`/`Dockerfile` passam a usar `asgi:app` — relevante se o Render publica `main` automaticamente.
- A candidata Flask (`tmp/candidata-comercial-1.0`, branch `candidate/regtech-1.0-commercial`) tem 2 commits locais não enviados.
