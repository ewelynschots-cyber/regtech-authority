# Conferência integrada da contratação

Na aplicação ASGI, abra a empresa e selecione Antifraude. Os anexos e a consulta externa são opcionais. Use arquivos da mesma operação. O cadastro do beneficiário não substitui a conferência de titularidade bancária.

## 1. Diário

Baixe o modelo CSV em UTF-8. Use vírgula como separador, ponto decimal, datas AAAA-MM-DD e até 5.000 linhas em 500.000 bytes. Para uma operação de teste, use o identificador 7.

```csv
entry_id,date,account,debit,credit,counterparty,document_id
E1,2026-12-10,Estoque,120000,0,Orbe,7
E1,2026-12-10,Fornecedor,0,120000,Orbe,7
```

Cada lançamento tem uma data e um documento. O equilíbrio é testado por lançamento. A comparação agrega separadamente débitos e créditos do document_id escolhido e confronta cada lado com vNF ou, na ausência do XML, com a fatura informada. Use somente o reconhecimento inicial da operação. Baixas, compensações e estornos podem gerar diferenças justificadas. Não é leitura integral de ECD.

## 2. PDF

Preserve o documento na empresa, atualize as listas e selecione uma página. Confira no original os valores próximos a contrato, fatura, cotação e adiantamento antes de aplicar cada sugestão. CNPJs e datas são exibidos para revisão. Sem OCR. A extração vinculada identifica a página, os candidatos e o hash do PDF. Para trocar de fonte, revise os valores e a referência manualmente antes de gerar a triagem.

## 3. XML fiscal

Selecione uma NF-e ou nfeProc em UTF-8 de até 1.000.000 de bytes, com namespace nacional. São comparados emitente e contratada, período de emissão, vNF e valores declarados. A soma de produtos considera indTot igual a 1. A comparação de ICMS, IBS e CBS usa os campos disponíveis de itens e totais. Campos não informados em ambos os níveis não são avaliados. Confira manualmente devoluções, desonerações, regimes especiais e arredondamentos. Não há verificação de assinatura, autorização da SEFAZ, apuração de crédito ou validação integral do leiaute.

Preserve os originais. Para CSV e XML, o sistema guarda os resultados e o SHA-256 do texto UTF-8 processado, sem BOM e sem espaços externos. O hash pode diferir do arquivo original.

## 4. Consulta externa

Ao marcar a opção, a aplicação transmite os CNPJs à [API pública do CNPJá](https://cnpja.com/docs/api/migration/cnpja-open). A consulta usa o endpoint v2 de estabelecimentos. Não envia o diário ou o XML. Compara apenas sócias pessoas jurídicas com CNPJ completo. A ausência de correspondência não exclui vínculos. Em demonstração, a chamada é bloqueada. Consultas indisponíveis ficam como pendência. Confira a data de atualização e a fonte oficial antes de decidir.

## 5. Parecer

O TXT resume a recomendação, os fundamentos, as providências e as referências. O JSON contém os detalhes. A avaliação original fica preservada. Os vínculos e alertas do parecer são recalculados ao abrir o relatório. Reabra antes de baixar o TXT para incorporar revisões posteriores. O JSON é atualizado no momento da exportação. Os sinais e a minuta exigem revisão humana. Não há decisão automática sobre crédito, pagamento ou comunicação ao COAF.
