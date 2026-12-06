# RegTech Authority — plataforma integrada

Aplicação integrada para cadastro e consulta empresarial, diligência KYC/KYB, PEP e endereços, documentos, DRE e capital, triagem antifraude, recebíveis de FIDC, emissores/CDBs e créditos judiciais. As áreas compartilham o dossiê da empresa e a camada de autenticação do piloto.

## Executar

```bash
pip install -r requirements.txt
PLATFORM_ALLOW_PUBLIC_REGISTRATION=1 uvicorn asgi:app --host 127.0.0.1 --port 8000
```

O cadastro público fica desligado por padrão; a variável acima o habilita somente para a prévia local. Para ambiente compartilhado, provisionar o administrador inicial conforme [Plataforma integrada](docs/platform-unification.md). O entrypoint ASGI `asgi:app` carrega os módulos integrados em `src/platform`.

Para preparar a hospedagem prevista na Hostinger, consulte [Implantação na Hostinger](docs/hostinger.md). A implantação não foi iniciada; o guia destaca os dados e configurações que ainda precisam ser definidos.

## Verificar

```bash
python -m pytest -q
```

Os testes da plataforma integrada (`src/platform`) ficam em `tests/platform`. Eles ligam o cadastro público somente durante cada teste; a aplicação continua com ele desligado por padrão. Os demais testes em `tests/` cobrem o portal Flask legado e o módulo PLD/FT.

Backup e restauração do SQLite da plataforma, sempre para um arquivo novo e com verificação de integridade:

```bash
python scripts/pilot_backup.py backup platform.db backup.db
```

Teste opcional do comportamento da interface (Node.js e Python no PATH):

```bash
npm ci
npm run test:ui
```

Esse teste inicia um servidor local temporário, usa banco isolado e verifica o fluxo no DOM. Não substitui a conferência visual em navegador.

Veja [a documentação dos módulos financeiros](docs/financial-modules.md) para os contratos da API, exemplos, regras, fontes oficiais e limites do processamento.

O módulo de [Precatórios e Direitos Creditórios](docs/credit-rights.md) inclui cadeia de cessões, diligência documental e cenários econômicos com premissas explícitas. Na plataforma integrada, ele fica na seção Direitos creditórios do dossiê, com consulta e reconsulta DataJud: veja [Direitos creditórios e processos](docs/credits-and-processes.md).

No portal Flask legado, a [primeira camada de automação](docs/automation.md) integra metadados públicos do DataJud, preenchimento assistido do tribunal e checklist de diligência CSV. A disponibilidade da consulta depende da fonte oficial e da chave configurada.

O módulo [PLD/FT — monitoramento e comunicação ao COAF](docs/aml-monitoring.md) recebe clientes e operações por CSV ou API, aplica regras explicáveis, organiza casos e gera rascunho de comunicação para envio manual no Siscoaf.

O funcionamento como aplicação única, os módulos reunidos e os limites de cobertura estão em [Plataforma integrada](docs/platform-unification.md). A versão Flask anterior permanece no código como legado e não é iniciada pelo serviço principal.
