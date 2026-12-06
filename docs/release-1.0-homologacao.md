# RegTech Authority 1.0 — Homologação da plataforma integrada

Base: plataforma FastAPI (`asgi:app` → `src/platform`), branch `release/platform-1.0`.
Critérios: `docs/release-1.0-freeze.md` da candidata (congelamento de 17/11/2026).
Registro iniciado em 06/12/2026; atualizado em 06/12/2026 (dossiê consolidado; perfis de usuário; critério 7; fontes oficiais do critério 4; inteligência patrimonial). **Estado: não homologado.** A publicação depende do critério 8.

## Execução dos testes (06/12/2026)

| Suíte | Comando | Resultado |
|---|---|---|
| Python (plataforma + legado) | `pytest -q` com venv de `requirements-dev.txt` | 416 aprovados, 1 ignorado (restauração PostgreSQL, sem servidor configurado), 0 falhas |
| Plataforma em PostgreSQL 15 | `PLATFORM_TEST_POSTGRES_URL=... PG_BIN=... pytest -q tests/platform` | 213 aprovados, 0 falhas |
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
| 4 | PGFN, MEDIADOR, CJPG, JUS.BR, CENSEC | Atendido em testes, com ressalvas | Acesso de cada fonte verificado em 06/12/2026 (`docs/fontes-oficiais.md`). Nenhuma das cinco tem API aberta de consulta. **PGFN** integrada pela base trimestral de dados abertos: importação com SHA-256 do arquivo (`scripts/import_pgfn.py`) e consulta local por CNPJ e raiz, gravada como evidência. **MEDIADOR, CJPG, JUS.BR e CENSEC** por consulta assistida: o analista consulta o site oficial e registra o resultado com comprovante PDF e SHA-256. Status das cinco no dossiê. Testes em `tests/platform/test_official_sources.py`; tela conferida no navegador em 06/12/2026. Importação real conferida em 06/12/2026 com o FGTS 2026-T3 (549.458 inscrições de PJ, 11 s, 226 MB, consulta em 1–4 ms); o layout real tinha `UF_DEVEDOR` e ponto decimal, já corrigidos. **Não verificado:** SIDA e previdenciária (SIDA estimada em 9 a 18 GB no banco; importar fora do horário de uso ou com PostgreSQL). **Pendente de aprovação:** API pública do DJEN (CNJ) como complemento automático ao JUS.BR. |
| 5 | Monitoramento processual | Atendido em testes | Reconsultas, histórico, falhas e alertas com DataJud simulado (`test_datajud.py`, `test_pdf_monitor.py`); execução via `scripts/run_process_rechecks.py`. **Nunca testado contra o DataJud real (sem chave).** |
| 6 | Inteligência patrimonial | Atendido em testes | Portado do Flask para `src/platform/patrimonial.py` (`docs/inteligencia-patrimonial.md`): rede de entidades, vínculos e eventos por empresa, cada item com fonte identificada; finalidade e fundamento jurídico obrigatórios; fontes podem citar PDF da empresa com SHA-256; alerta de transferência de bem posterior a autuação fiscal; revisão humana dos alertas encadeada por SHA-256 com controle de concorrência; seção no dossiê; isolamento por organização. Sem acesso ao SNIPER ou a bases sigilosas, nada consultado automaticamente. Testes em `tests/platform/test_patrimonial.py`; tela conferida no navegador em 06/12/2026. Sem validação com caso real. |
| 7 | Segurança, privacidade, limites, regressão, recuperação | Atendido em testes | Cabeçalhos `no-store`/`nosniff`/`DENY`/`no-referrer`; limite global de corpo das requisições (21 MiB, `src/platform/limits.py`) além dos limites por rota; limite de tentativas de login com IP real atrás do Traefik; política de privacidade; varreduras de regressão de segurança em `tests/platform/test_security_regression.py` (credenciais exigidas em toda rota, IDs alheios/inexistentes nunca respondem 200 nem 500, ausência de agendador HTTP, cadastro público desligado); PostgreSQL suportado e migrações versionadas com trava (`src/platform/migrations.py`; suíte inteira aprovada também em PostgreSQL 15); backup/restauração de ponta a ponta em SQLite e PostgreSQL (`tests/platform/test_restore.py`, `docs/banco-e-recuperacao.md`). **Não verificado:** restauração no servidor de produção, retenção e cópia externa dos backups, teste dinâmico de intrusão independente. |
| 8 | Homologação documentada e autorização expressa | Pendente | Este documento. Sem autorização de publicação. |

## Outras pendências conhecidas
- PLD/FT: revisão jurídica das citações da Lei 9.613 (art. 10 e art. 11, II) no rascunho de comunicação.
- Não divulgar integração com o ESCsystem; existe só a API genérica, sem teste com o fornecedor.
- PR #7: ao ser mergeado, `render.yaml`/`Dockerfile` passam a usar `asgi:app` — relevante se o Render publica `main` automaticamente.
- A candidata Flask (`tmp/candidata-comercial-1.0`, branch `candidate/regtech-1.0-commercial`) tem 2 commits locais não enviados.
