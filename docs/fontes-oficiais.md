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

**Ainda não verificado:** nenhum ZIP real foi importado. O separador e a codificação foram
deduzidos do dicionário de campos publicado pela PGFN. O importador aceita `;` ou `,` e UTF-8 ou
Latin-1, mas a primeira importação real precisa ser conferida.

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
