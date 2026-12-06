# Fontes oficiais do critério 4 — PGFN, MEDIADOR, CJPG, JUS.BR, CENSEC

Levantamento feito em 06/12/2026 nos sites de cada fonte. Regra seguida: a plataforma só integra o que
a fonte oferece de forma aberta. Ela não guarda senhas de terceiros, não contorna login nem captcha e
não raspa páginas.

| Fonte | API aberta? | O que existe | Como a plataforma usa |
|---|---|---|---|
| PGFN (dívida ativa da União) | Não. A API do Serpro exige contrato. | Base completa publicada por trimestre em dados abertos: `https://dadosabertos.pgfn.gov.br/AAAA_trimestre_TT/`, com um ZIP por sistema (SIDA, FGTS, previdenciário). | **Integração por importação.** O administrador do servidor importa os ZIPs; a consulta por CNPJ fica local e é gravada com SHA-256. |
| MEDIADOR (MTE) | Não. | Conjunto em dados.gov.br (licença PDDL) cujo link leva a uma pasta OneDrive pessoal de servidor do MTE, com um ZIP de 15,1 GB e sem layout publicado. A consulta pública fica em `mediador.trabalho.gov.br`. | Consulta assistida. |
| CJPG (TJSP) | Não. | Formulário de julgados de 1º grau sem campo de CNPJ ou nome de parte. Não há dados abertos. | Consulta assistida. |
| JUS.BR (CNJ) | Não. | O portal exige login gov.br, CPF/senha ou certificado digital da própria pessoa. | Consulta assistida. Alternativa em estudo (pendente de aprovação): a API pública do DJEN (`comunicaapi.pje.jus.br`), que busca comunicações processuais por nome da parte sem autenticação. |
| CENSEC (CNB) | Restrita. | A API de busca de atos exige um AppToken emitido para sistemas de cartório. A busca pública do CESDI aceita CPF/CNPJ no site. | Consulta assistida. |

## PGFN: importação trimestral

1. Baixe de `https://dadosabertos.pgfn.gov.br/` os três ZIPs do trimestre mais recente (por exemplo,
   `2026_trimestre_03/Dados_abertos_Sistema_SIDA.zip`, `Dados_abertos_FGTS.zip` e `Dados_abertos_Previdenciario.zip`).
2. No servidor, com `PLATFORM_DATABASE_URL` apontando para o banco de produção, importe cada um:

   ```bash
   python scripts/import_pgfn.py Dados_abertos_Sistema_SIDA.zip --quarter 2026-T3 --system SIDA \
     --source-url https://dadosabertos.pgfn.gov.br/2026_trimestre_03/Dados_abertos_Sistema_SIDA.zip
   ```

   Repita com `--system FGTS` e `--system PREVIDENCIARIO`.

O importador guarda o SHA-256 do arquivo e só as linhas de pessoa jurídica (os CPFs vêm mascarados).
Ele exige uma URL sob `https://dadosabertos.pgfn.gov.br/`. A base anterior do mesmo sistema só é
substituída se a importação terminar sem erro; se falhar, a anterior continua ativa.

Status de uma consulta:

- **Consta registro**: há inscrições para o CNPJ ou para a raiz (matriz e filiais).
- **Consulta parcial**: nada foi encontrado, mas falta a base de algum sistema.
- **Nada consta na consulta**: nada foi encontrado nos três sistemas carregados.
- **Indisponível**: nenhuma base carregada. A consulta é recusada e nada é gravado.

Limites: a base é trimestral e não substitui a certidão de regularidade fiscal (CND/CPEN). Ela inclui
débitos parcelados, garantidos e suspensos, por isso confira a situação de cada inscrição.

### Validação com arquivo real (06/12/2026)

Arquivo: `Dados_abertos_FGTS.zip` do trimestre 2026-T3 (18,5 MB, publicado em 21/10/2026, SHA-256
`a011daf66131376f5d68271181e3179a25189633a1a4d79f31850740811b7356`). Ele contém 7 CSVs, somando 105 MB.

- **Layout:** separador `;`, Latin-1 e 15 colunas. O valor consolidado usa ponto decimal (`52689.29`).
  A UF vem na coluna `UF_DEVEDOR`, e não em `UF_UNIDADE_RESPONSAVEL`, como dizia o dicionário. O
  importador foi corrigido para ler as duas, e um teste reproduz o layout real.
- **Importação:** 552.079 linhas, das quais 549.458 de pessoa jurídica. Levou 11 s com 175 MB de
  memória e deixou o banco SQLite com 226 MB. As inscrições passaram a ser guardadas em lista
  compacta; no formato anterior o banco ficava com 396 MB.
- **Consulta:** de 1 a 4 ms por CNPJ ou raiz, inclusive com 143 inscrições na mesma raiz. Isso exigiu
  um índice composto (migração 5); sem ele, a consulta varria a base inteira e levava cerca de 125 ms.
  As inscrições do CNPJ exato aparecem antes das de filiais.

**Estimativa para as demais bases (não medida):**

| Base | ZIP | Banco estimado | Importação estimada |
|---|---|---|---|
| Previdenciária | 78,6 MB | cerca de 1 GB | cerca de 1 min |
| SIDA | 1,44 GB, 78 vezes o FGTS | 9 a 18 GB, conforme a proporção de pessoas jurídicas | 7 a 15 min |

- **Disco:** a base SIDA exige reservar espaço no servidor.
- **SQLite:** a importação roda numa única transação. No SQLite, isso bloqueia gravações da
  aplicação enquanto dura, por isso importe a SIDA fora do horário de uso ou com PostgreSQL.

## Consulta assistida (MEDIADOR, CJPG, JUS.BR, CENSEC)

Na tela **Fontes oficiais** de cada empresa:

1. Abra o site oficial pelo link indicado e faça a consulta com o seu próprio acesso.
2. Salve o comprovante em PDF e envie-o em **Documentos** da empresa.
3. Registre a fonte, o resultado, a data e a hora da consulta, o que foi pesquisado, um resumo, uma
   referência e o comprovante.

**Consta registro** e **Nada consta** exigem comprovante da mesma empresa. **Parcial** e
**Indisponível** podem ser registrados sem ele. Cada registro guarda o autor, os dados informados e o
SHA-256 do comprovante, e é conferido por SHA-256 a cada leitura. Um registro adulterado responde 409
e aparece como falha de integridade no dossiê.

O perfil de leitura vê o histórico, mas não registra consultas.

## No dossiê consolidado

- **PGFN**: mostra a consulta mais recente que confere. Sem consulta, aparece "não consultada" se há
  base carregada, ou "indisponível" se não há.
- **Demais fontes**: mostram a consulta assistida mais recente que confere. Sem consulta, aparecem
  como "sem integração automática permitida: consulta assistida pendente", com o link oficial.

Código: `src/platform/pgfn.py`, `src/platform/source_checks.py`, `src/platform/sources.js` e
`scripts/import_pgfn.py`. Testes: `tests/platform/test_official_sources.py`.
