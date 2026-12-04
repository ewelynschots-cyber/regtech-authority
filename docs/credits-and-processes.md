# Direitos creditórios e processos públicos na plataforma integrada

Seção **Direitos creditórios** do dossiê da empresa (`src/platform`). Reúne a análise de precatórios, créditos judiciais e contratuais, a consulta aos metadados públicos do DataJud e a reconsulta agendada de processos. Até 04/12/2026 esses recursos existiam apenas no portal Flask legado (`src/app.py`), que não é iniciado pelo serviço principal.

## O que foi trazido do portal legado

- **Regras da análise** (`src/platform/credit_rights.py`): cópia da versão 1.0.0 de `src/services/credit_analysis.py`, sem mudança de comportamento. Pendências documentais, cadeia nominal de cessões, deduções, repetições na carteira e cenários econômicos com premissas do analista. Ver [Precatórios e Direitos Creditórios](credit-rights.md) para as regras.
- **Cliente DataJud** (`src/platform/datajud.py`): cópia de `src/integrations/datajud.py`. Consulta somente leitura, apenas campos públicos, registros com `nivelSigilo` 0, limite de resposta e de tempo. TJs estaduais, TRFs e TRTs.
- **Testes**: as regras e o cliente DataJud usam os mesmos casos do portal legado (`tests/platform/test_credit_rules.py` e `tests/platform/test_datajud.py`).

## O que mudou em relação ao portal legado

| Tema | Portal legado | Plataforma integrada |
| --- | --- | --- |
| Escopo | Organização | Empresa do dossiê, dentro da organização |
| Vínculo com FIDC | ID de análise FIDC | Relatório de lastro/FIDC (`backing`) da mesma empresa |
| Importação JSON | Envio de arquivo (multipart) | Conteúdo do arquivo em JSON, com nome e SHA-256 preservados |
| Integridade | Indicadores no relatório | Divergência de hash bloqueia leitura, vínculo e revisão (HTTP 409) |
| Reconsulta | Endpoint chamado pelo GitHub Actions (OIDC ligado ao endereço do Render) | Script no servidor: `scripts/run_process_rechecks.py` |
| Mudanças no processo | Não comparava consultas | Cada consulta conclusiva é comparada com a anterior |

A leitura de PDF do portal legado não foi trazida: a plataforma já preserva PDFs em **Documentos** e extrai texto por página.

## Consulta e reconsulta

`POST /api/companies/{id}/processes/lookups` com `{"process_number": "..."}` valida o número CNJ e o dígito verificador, infere o tribunal e consulta o DataJud. Cada consulta é preservada com fonte, data, status, hash da resposta e SHA-256 do registro. Uma consulta manual repetida em até 15 minutos (60 segundos após falha) reaproveita a anterior.

A comparação usa a última consulta **conclusiva** (`found` ou `not_found`, resposta completa) do mesmo processo na mesma empresa:

| Resultado | Significado |
| --- | --- |
| `first` | Primeira consulta conclusiva |
| `unchanged` | Registros públicos idênticos aos da anterior |
| `changed` | Registros mudaram; lista até 20 movimentações novas e conta as removidas |
| `not_compared` | Consulta sem resultado conclusivo (falha, resposta parcial, sem chave); não conta como "sem mudança" |

A comparação informa mudança nos metadados públicos. Não interpreta o efeito jurídico da movimentação e não substitui o acompanhamento do processo.

`POST /api/companies/{id}/processes/monitors` com `{"process_number": "...", "enabled": true|false}` liga ou desliga a reconsulta. O agendamento fica no servidor:

```bash
PLATFORM_DATABASE_URL=sqlite:////data/platform.db DATAJUD_API_KEY=... python scripts/run_process_rechecks.py --limit 20
```

Cada execução reserva o monitor antes de consultar, evitando consulta duplicada em execuções concorrentes. A próxima reconsulta é marcada para 24 horas após resultado conclusivo e para 1 hora após falha. Sem `DATAJUD_API_KEY`, a fonte não é chamada e a consulta fica registrada como `not_configured`.

No modo de demonstração, consultas e reconsultas ficam desativadas.

## Análise e revisão

| Método | Rota | Resultado |
| --- | --- | --- |
| POST | `/api/companies/{id}/credits` | Analisa o JSON (até 2 MB) e preserva entrada, consultas vinculadas e resultado |
| POST | `/api/companies/{id}/credits/import` | `{"filename", "content"}`; preserva nome e SHA-256 do arquivo |
| GET | `/api/companies/{id}/credits` | Histórico paginado |
| GET | `/api/credits/{id}` | Análise, situação atual dos alertas, pendências e revisões |
| POST | `/api/credits/{id}/reviews` | `alert_id`, `status` (`open`, `in_review`, `resolved`, `dismissed`), `reason`, `evidence_ref`, `expected_revision` |
| GET | `/api/credits/{id}/export` | Dossiê JSON |
| GET | `/api/credits/{id}/checklist.csv` | Pendências abertas ou em análise; células não iniciam fórmulas |

`process_lookup_ids` (até 5) vincula consultas da mesma empresa cujo número corresponda a um crédito da carteira. Uma consulta inconclusiva gera `PUBLIC_PROCESS_CHECK_PENDING`. Um tribunal declarado diferente do inferido pela numeração gera `PROCESS_COURT_MISMATCH`.

Cada revisão de alerta guarda a situação anterior e o hash do evento anterior. A primeira revisão aponta para o hash da análise. `expected_revision` impede que duas sessões revisem a partir do mesmo estado.

## Limites

- Os dados de crédito, cessões e cenários são declarados pelo analista. Referências documentais não autenticam documentos.
- O DataJud não informa titularidade, saldo, cessões, posição na fila de pagamento nem pagamento. "Não localizado" não é certidão negativa.
- PGFN, MEDIADOR, CJPG, JUS.BR e CENSEC não estão integrados.
- A comparação de consultas não envia avisos por e-mail ou mensagem; o resultado aparece no dossiê.

## Verificação — 04/12/2026

- 66 testes novos em `tests/platform`: 47 de regras e DataJud trazidos do legado e 19 de API. Os de API cobrem ida e volta, cadeia de revisões, conflito de revisão, importação, cache, vínculo de consulta, consulta de outra empresa, fonte indisponível, isolamento entre organizações, adulteração, monitoramento com mudança e falha, modo de demonstração e CSV. A suíte completa passou com 356 testes.
- No navegador, com banco temporário e sem chave DataJud: consulta registrada como não configurada, exemplo fictício, análise preenchida à mão, revisão de alerta, ativação da reconsulta e exportação CSV. O script de reconsulta processou o monitor uma vez e não repetiu a consulta na segunda execução.
- Não houve consulta real ao DataJud nem uso de dados reais.
