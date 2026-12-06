# Dossiê consolidado por empresa

Reúne, em um só arquivo, o que cada módulo já gravou sobre a empresa. Não faz consultas novas.

## Endpoints
- `POST /api/companies/{id}/dossier`: gera, grava e devolve `{sha256, dossier}`.
- `GET /api/companies/{id}/dossiers`: histórico de dossiês gerados (autor, data, SHA-256).
- `GET /api/dossiers/{id}`: reabre o dossiê gravado; `?download=1` devolve o arquivo exato (cabeçalho `X-Content-SHA256`).
- `POST /api/dossiers/verify`: recebe o JSON exportado e informa se é idêntico ao registrado.

Todos exigem sessão e respeitam o isolamento por organização (404 para registros alheios).

## Conteúdo
- **Proveniência:** organização, usuário e data/hora da geração; autor, data/hora e URL de origem de cada registro.
- **Integridade:** o SHA-256 de cada registro é recalculado a partir do conteúdo gravado. Divergências aparecem em `integrity.failures` e não impedem a geração. O dossiê gravado que não confere com o próprio hash é recusado (409).
- **Seções:** consulta cadastral, KYC/KYB e PEP, antifraude, FIDC/CDB, direitos creditórios, DRE/DFP, capital, consultas processuais e documentos (metadados e hash; o PDF não é incluído). Até 200 registros por seção, com marcação quando há mais.
- **PLD/FT:** clientes da organização cujo documento é o CNPJ da empresa, com alertas e casos.
- **Fontes:** BrasilAPI (consultada, não consultada ou indisponível na última tentativa), DataJud (consultada, parcial ou não consultada), BCB/CVM quando usados, PGFN pela consulta mais recente à base de dados abertos importada, e MEDIADOR, CJPG, JUS.BR e CENSEC pela consulta assistida mais recente (ou “consulta assistida pendente”, com o link oficial). Ver [Fontes oficiais](fontes-oficiais.md). A seção de inteligência patrimonial traz as investigações da empresa, com os alertas como achados ([Inteligência patrimonial](inteligencia-patrimonial.md)).
- **Limitações** gerais do dossiê, além das limitações de cada análise.

O formato é JSON canônico (chaves ordenadas, sem espaços), para que o hash possa ser recalculado por terceiros.
