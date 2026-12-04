# PLD/FT — monitoramento e comunicação ao COAF

Módulo da organização (independente da empresa selecionada no dossiê) para pessoas obrigadas de qualquer setor: instituições autorizadas pelo BCB, ESC, factoring/securitizadoras, parceiros de crédito, imobiliárias, comércio de bens de luxo, serviços profissionais, prestadoras de ativos virtuais e outras.

A plataforma não define o enquadramento regulatório. O perfil da organização registra segmento, órgão supervisor e a norma de referência **informada pela própria organização**.

## Entrada de dados

| Canal | Como usar |
| --- | --- |
| CSV na tela | Modelos `clientes` e `operações` (UTF-8, `;`). Valores sem separador de milhares (`1500,00`); datas `AAAA-MM-DD` ou `DD/MM/AAAA`. Erros indicam a linha. |
| API | `POST /api/integration/v1/clients` e `POST /api/integration/v1/operations`, com o cabeçalho `X-API-Key`. As chaves são geradas e revogadas na tela; só o hash fica armazenado e a chave aparece uma única vez. Contrato em `/docs`, seção *Integração*. |

- **Clientes** são versionados por `external_id`. Um reenvio idêntico é ignorado; um reenvio com dados diferentes cria nova versão.
- **Operações** são imutáveis. Um reenvio idêntico é ignorado; o mesmo `external_id` com conteúdo diferente é recusado (409). Correções entram como nova operação.
- A operação precisa referenciar um cliente já recebido. Contratação, liberação, pagamento de parcela e liquidação antecipada exigem `contract_id`.
- Limites por lote: 5 mil clientes, 20 mil operações e 5 MiB por CSV.

Qualquer sistema capaz de enviar HTTP com JSON pode integrar: sistema de gestão de crédito, ERP ou rotina de exportação. **Nenhuma integração com fornecedor específico foi implementada ou testada.**

## Monitoramento automático

As regras rodam a cada recebimento de clientes ou operações e a cada importação de lista. Também podem ser executadas sob demanda pelo botão **Reavaliar toda a carteira**. Os parâmetros são operacionais e editáveis, **não são limiares legais**.

| Regra (`aml-rules-v1`) | Dispara quando | Parâmetros iniciais |
| --- | --- | --- |
| Pagamento/liberação envolvendo terceiro | Documento da contraparte difere do documento do cliente | — |
| Fracionamento | N operações no mesmo sentido, cada uma abaixo do valor de referência, somam o valor de referência dentro da janela | R$ 10.000 · 10 dias · 3 operações |
| Capacidade declarada | Entradas na janela superam o múltiplo da renda ou faturamento mensal declarado, proporcional à janela | 3× · 30 dias |
| Liquidação antecipada | Pagamentos do contrato atingem o percentual do valor contratado dentro do prazo após a contratação ou liberação | 80% · 90 dias |
| Espécie | Operação em espécie igual ou superior ao valor de referência | R$ 50.000 |
| Mudança cadastral/de risco | Nova versão eleva o risco, passa a declarar PEP, troca o nome ou varia a capacidade declarada | variação de 50% |
| Lista restritiva | Cliente ou contraparte coincide com lista importada, por documento idêntico ou somente por nome (possível homônimo) | — |
| PEP | Pessoa física coincide com a base PEP importada em KYC/KYB, por CPF, por nome com CPF mascarado compatível ou somente por nome | base mais recente ou a escolhida |
| Reavaliação de risco | Dois ou mais tipos de alerta na janela para cliente sem risco alto; não repete enquanto houver sugestão vigente | 180 dias |

- Os alertas são deduplicados: reexecutar não repete alertas.
- Alertas que compartilham operações com alertas anteriores indicam `related_alert_ids`.
- A evidência congela o cadastro, as operações, os parâmetros e a versão da regra, com SHA-256.
- Operações sem documento da contraparte aparecem como **lacuna de dados**: nesses casos, o pagamento por terceiro não pode ser verificado.

## Listas restritivas e PEP

- **Listas restritivas:** importação por CSV (`nome;documento;motivo;referencia`) com nome, tipo, fonte e data dos dados. Cabem listas de sanções, impedimentos ou restrições internas exportadas das fontes que a organização utiliza.
- **PEP:** a base usada é a importada no módulo KYC/KYB.
- **Sem atualização automática:** a plataforma não consulta nem atualiza bases externas por conta própria. A cobertura depende das listas importadas.

## Casos e comunicação

1. **Abrir o caso.** Selecione alertas abertos de um mesmo cliente e abra um caso. Alertas fora de caso podem ser encerrados com justificativa de no mínimo 20 caracteres.
2. **Registrar o andamento.** O histórico do caso é append-only, com hash por evento. Aceita anotações, arquivamento justificado e a decisão de comunicar, que exige enquadramento e descrição dos fatos.
3. **Controlar o prazo.** A decisão de comunicar fixa um **prazo interno de controle**, configurado no perfil (24 horas por padrão).
4. **Gerar o rascunho de comunicação.** Disponível em JSON e em texto. Reúne pessoa obrigada, envolvidos, operações (entradas e saídas separadas), sinais, análise, prazo e checklist, e lista as pendências (perfil ausente, operações sem documento etc.).
5. **Registrar o envio.** Depois do envio manual pelo responsável no Siscoaf, registre o protocolo e a data/hora. A plataforma indica se o envio ficou dentro do prazo interno.

O rascunho **não é arquivo de importação do Siscoaf** e não envia nada ao COAF. Ele traz o aviso de sigilo do art. 11, II, da Lei 9.613/1998.

## Limites desta versão

- Não envia nada ao Siscoaf e não gera comunicação de não ocorrência.
- Não oferece listas de sanções nativas nem atualização automática de PEP.
- Não usa modelo estatístico e não pontua risco automaticamente: a classificação de risco do cliente é informada pela organização.
- Execução limitada a 20 mil clientes e 300 mil operações. A execução é síncrona, sem fila nem agendamento.
- Não aceita moeda estrangeira; os valores são considerados em BRL.
