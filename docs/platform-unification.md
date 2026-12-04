# Plataforma integrada

## Aplicação principal

O serviço desta pasta inicia `asgi:app`, definido em `asgi.py`, que carrega `src/platform/app.py`. Essa aplicação reúne no mesmo dossiê e organização:

- cadastro e consulta pública de CNPJ;
- perfil KYB, pessoas vinculadas para KYC, comparação de endereços e triagem PEP por base CSV importada;
- preservação e conferência de documentos, leitura assistida de DRE em PDF DFP e sugestões de capital;
- análises de DRE e histórico de capital;
- triagem documental antifraude na contratação;
- análise de lastro de recebíveis/FIDC e risco do emissor/CDB, com consultas financeiras públicas disponíveis no fluxo;
- análise de direitos creditórios (precatórios, créditos judiciais e contratuais), consulta a metadados públicos do DataJud e reconsulta agendada de processos — ver [Direitos creditórios e processos](credits-and-processes.md);
- revisões humanas, evidências, hashes e trilha de eventos.

Após abrir uma empresa, a navegação fixa permite saltar para as áreas do mesmo dossiê. A autenticação e a autorização são compartilhadas pela aplicação integrada.

## Provisionamento de acesso

Cadastro público fica desligado por padrão. Para uma prévia local descartável, iniciar com `PLATFORM_ALLOW_PUBLIC_REGISTRATION=1`. Em ambiente compartilhado, gerar o salt/hash localmente com `python scripts/generate_platform_admin.py` e configurar em segredo as variáveis `PLATFORM_INITIAL_ADMIN_EMAIL`, `PLATFORM_INITIAL_ADMIN_NAME`, `PLATFORM_INITIAL_ORGANIZATION`, `PLATFORM_INITIAL_ADMIN_SALT` e `PLATFORM_INITIAL_ADMIN_PASSWORD_HASH`. O bootstrap cria somente o primeiro usuário e recusa inserir uma nova conta inicial se já houver outros usuários. Conta existente não tem sua senha alterada.

## Versões legadas e dados

O antigo portal Flask foi mantido em `src/app.py`, mas deixou de ser o entrypoint da implantação deste pacote. Ele não é executado em paralelo. Seus bancos e contas não são migrados automaticamente para a aplicação integrada. A aplicação integrada usa tabelas `pilot_*`; com `DATABASE_URL`, elas coexistem no banco configurado, mas a autenticação continua separada. Antes de substituir um ambiente com usuários ou dados reais, é necessária uma migração planejada e verificada.

## Cobertura e limites

Unificar as telas não transforma recursos declarativos ou parciais em automações completas. A triagem PEP compara candidatos contra uma base fornecida/importada; não atualiza bases por conta própria. A análise de endereços compara perfis registrados na mesma organização. O módulo de créditos consulta metadados públicos do DataJud e compara reconsultas, sem obter automaticamente saldo, titularidade ou cessões. Esse módulo foi trazido do portal legado para a plataforma integrada em 04/12/2026; antes disso só existia no portal Flask, que não é iniciado. As análises de FIDC/CDB dependem de documentos, dados declarados e fontes compatíveis disponíveis no fluxo.

A publicação prevista é em VPS Hostinger com Docker, conforme [guia de implantação](hostinger.md). A publicação não começou. O piloto integrado ainda provisiona somente o primeiro administrador e não oferece gestão de usuários para a equipe; esse ponto precisa ser resolvido antes da abertura aos demais usuários.

Assinatura digital de dossiês, validação universal de precisão, sanções/listas restritivas com cobertura ampla, risco geográfico externo e perícia web ampliada não são declarados como plenamente implementados por esta consolidação. A página institucional deve continuar distinguindo capacidades disponíveis, módulos em validação e itens futuros.

## Correspondência com a lista institucional

| Item do site | Estado no piloto integrado | Escopo real |
| --- | --- | --- |
| KYC — identidade | Parcial | Cadastro de pessoas relacionadas, validação de formato do CPF e conferência manual com documento. Não autentica identidade em base oficial. |
| KYB e DRE | Parcial | Consulta pontual de CNPJ, perfil e estrutura informados, DRE manual/CSV e leitura DFP em formato restrito. |
| Análise contábil e fraude | Disponível como triagem | Regras explícitas combinam análises selecionadas e contexto documental. Não é modelo estatístico nem detector validado de fraude. |
| Screening e monitoramento | Parcial | Triagem PEP contra CSV fornecido, listas restritivas importadas e monitoramento por regras de clientes e operações recebidos por CSV ou API (terceiros, fracionamento, capacidade, liquidação antecipada, espécie, mudança cadastral). Não há listas de sanções nativas nem atualização automática de bases. Ver [PLD/FT](aml-monitoring.md). |
| Comunicação ao COAF | Parcial | Casos com histórico, decisão justificada, prazo interno, rascunho estruturado e registro do protocolo. O envio pelo Siscoaf é manual; não há arquivo de importação. |
| Due diligence consolidada | Parcial | Relatório antifraude congela análises e documentos selecionados; não representa parecer jurídico ou certificação. |
| Fontes governamentais | Parcial | BrasilAPI para CNPJ, DataJud para metadados processuais e fontes BCB/CVM em fluxos financeiros específicos; cobertura depende do módulo e da fonte. |
| Risco geográfico | Parcial | Compara endereços registrados dentro da mesma organização. Não geolocaliza nem identifica padrões nacionais. |
| Rastreabilidade e assinatura | Parcial | Evidências, hashes e revisões ficam registradas. Hash não é assinatura digital; assinatura digital de dossiê não está integrada. |
| Verificação de precisão | Parcial | Valida campos, consistência e integridade e permite revisão humana. Não garante a acurácia dos dados de origem. |
| Segurança e auditoria | Parcial | Login, isolamento por organização, sessões e eventos de auditoria estão no piloto. MFA, recuperação autônoma e hardening de produção seguem pendentes. |
| Perícia digital ampliada | Não integrada | O módulo complementar de perícia web não faz parte da aplicação integrada servida pelo entrypoint atual. |
| FIDC — lastro e recebíveis | Em validação | Importação de carteira, regras de duplicidade/divergência, evidências e revisão humana; não certifica existência ou exigibilidade do crédito. |
| CDB — emissor e captação | Em validação | Comparação de ofertas declaradas, fontes financeiras disponíveis e exposição/FGC condicionados às entradas conferidas. Não prevê insolvência. |
| Precatórios e direitos creditórios | Em validação | Pendências documentais, cadeia nominal de cessões e cenários informados pelo analista; consulta DataJud vinculável. Não certifica titularidade, saldo ou exigibilidade. |
| Monitoramento processual | Em validação | Reconsulta agendada no servidor, histórico preservado e comparação com a consulta conclusiva anterior. Depende de chave DataJud e do agendador; não envia avisos externos. |

O site institucional deve apresentar esses estados explicitamente e evitar descrições que sugiram cobertura geral, validação automática ou assinatura digital quando o piloto não oferece esses recursos.

## Inventário e validação desta etapa

Os arquivos SQLite locais examinados (`instance/kyc_dev.db` e `src/instance/kyc_dev.db`) não contêm registros de clientes; o primeiro tem tabelas `customers`, `kyc_processes` e `users`, todas vazias, e o segundo está vazio. Isso não informa o conteúdo de bancos hospedados, que não foram acessados nem migrados.

Em 02/11/2026, a prévia `src/platform` foi iniciada com SQLite temporário, cadastro habilitado apenas no processo local e uma empresa fictícia. A página carregou o dossiê integrado e os módulos de KYC/KYB, DRE, capital, documentos, antifraude, FIDC e CDB; nenhuma fonte externa foi consultada. A suíte existente do projeto principal executou 87 testes com sucesso. O ambiente isolado usa Python 3.12 e as dependências consolidadas deste pacote.

O código local do site foi ajustado para refletir o escopo e os limites da tabela acima. Essa alteração permanece local e não foi publicada.

## Validação do fluxo KYC/KYB integrado — 02/11/2026

Na aplicação consolidada, foi percorrido o fluxo em ambiente de demonstração isolado: criação de organização e empresa fictícias, duas versões do perfil, importação de uma base PEP CSV marcada como fictícia, identificação de candidato por nome, análise, e revisão humana pendente com justificativa. O relatório manteve explícito que a coincidência por nome pode ser homônimo. O servidor de demonstração bloqueou consulta externa; nenhuma fonte pública foi acessada.

A prévia apresentou o botão de exportação, mas o navegador embutido não confirmou a conclusão do download. A exportação pela interface continua pendente de conferência em navegador com suporte a download. Os registros desse cenário ficam somente no banco temporário da demonstração local.
