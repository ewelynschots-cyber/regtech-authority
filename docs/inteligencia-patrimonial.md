# Inteligência patrimonial (critério 6)

Critério do congelamento: "revisão e integração controlada, sem atribuir acesso ao SNIPER".
O módulo foi portado do aplicativo Flask (branches `feature/inteligencia-patrimonial` e
`feature/dossie-fiscal-patrimonial`) para a plataforma integrada em 06/12/2026.

## O que faz

Para cada empresa, o analista registra uma investigação com:

- **Finalidade e fundamento jurídico** (obrigatórios). Finalidades aceitas: diligência, KYC/KYB,
  recuperação de ativos, execução judicial, análise de crédito e diligência fiscal.
- **Fontes**: identificador, referência e data/hora da consulta com fuso horário. Uma fonte pode
  citar um PDF já enviado em Documentos *da mesma empresa*. Nesse caso o nome e o SHA-256 do
  comprovante entram na evidência e a fonte aparece como "documento anexado"; sem isso, como "declarada".
- **Entidades**: pessoa, empresa, bem, processo ou crédito.
- **Vínculos**: sócio, administrador, beneficiário final, titular de, vinculado a, credor, devedor ou parte em.
- **Eventos**: autuação fiscal, transferência de bem, alteração societária ou outro.

Toda entidade, vínculo e evento precisa citar ao menos uma fonte existente. Campos não previstos são
recusados, de modo que não há como enviar dados "extras" sem fonte.

## Alerta automático

O único alerta é a **transferência de bem posterior a uma autuação fiscal da mesma entidade**.
Eventos no mesmo dia, ou transferências anteriores à autuação, não geram alerta. O alerta traz as
datas e as fontes dos dois eventos e pede a conferência da titularidade, da contraprestação e dos
documentos da transferência. Ele não comprova fraude.

## Revisão humana

Cada alerta recebe revisões (em análise, esclarecido ou confirmado para aprofundamento), cada uma com
uma justificativa e uma referência de evidência. As revisões são numeradas e encadeadas. A primeira
aponta para o SHA-256 da investigação e cada revisão seguinte para o SHA-256 da anterior. Uma revisão
feita sobre um estado desatualizado é recusada com 409. Qualquer alteração direta no banco, seja na
investigação ou no histórico de revisões, faz a leitura responder 409 e aparece no dossiê como falha
de integridade.

## O que não faz

- Não consulta o SNIPER/CNJ, bloqueios judiciais (SISBAJUD, RENAJUD), cartórios de imóveis nem bases
  sigilosas. Nada é buscado automaticamente.
- Não verifica o conteúdo das fontes declaradas. Só as fontes com documento anexado têm comprovante na plataforma.
- Não conclui sobre propriedade efetiva nem sobre a disponibilidade de bens.

## Acesso e dossiê

- Analistas e administradores registram investigações e revisões; o perfil de leitura apenas consulta.
- Investigações de outra organização respondem 404.
- O dossiê consolidado inclui a seção "Inteligência patrimonial", com o SHA-256 conferido e os alertas como achados.

Código: `src/platform/patrimonial.py`, `src/platform/patrimonial.js` e o exemplo fictício
`src/platform/patrimonial-example.json`. Migração 4 (`patrimonial_intelligence`).
Testes: `tests/platform/test_patrimonial.py`.

## Diferenças em relação ao Flask

- Os registros são vinculados a uma empresa e aparecem no dossiê consolidado.
- Uma fonte pode citar um documento com SHA-256; no Flask, todas as fontes eram só declaradas.
- O histórico de revisão é encadeado por SHA-256, por alerta.
- Os dados são validados por esquema estrito: campos desconhecidos e datas sem fuso são recusados.
