# Implantação prevista na Hostinger

## Opção compatível

A plataforma é uma aplicação Python/ASGI empacotada em Docker. A Hostinger informa que aplicações Python exigem VPS e oferece o Docker Manager para serviços com Docker Compose. Hospedagem Web/Cloud compartilhada não atende a este runtime. A VPS é autogerenciada: sistema, atualizações, configuração do serviço e recuperação ficam sob responsabilidade operacional.

O arquivo [`docker-compose.hostinger.yml`](../docker-compose.hostinger.yml) prepara uma instância com uma aplicação, registro de saúde, cadastro público desligado e SQLite em volume Docker persistente. A configuração usa o proxy Traefik do Docker Manager para HTTPS. Não usar `render.yaml` para essa implantação.

## Antes de ativar

1. Confirmar que a conta já possui uma VPS Hostinger com Docker Manager e proxy Traefik ativos. O projeto pressupõe a rede Docker externa `traefik-proxy`, entrada `websecure` e resolvedor TLS `letsencrypt`; conferir esses nomes na configuração real do VPS antes de publicar.
2. Escolher um subdomínio para a aplicação, por exemplo `plataforma.regtechauthority.com.br`, e apontar seu registro DNS A para o IP da VPS. Manter o site institucional no domínio atual.
3. Definir o primeiro administrador. Gere salt e hash localmente, sem colocar a senha em arquivos ou mensagens:

   ```sh
   .venv-integrated/bin/python scripts/generate_platform_admin.py
   ```

   Copie os valores mostrados diretamente para as variáveis privadas do projeto no Docker Manager. Defina também `PLATFORM_DOMAIN`, `PLATFORM_INITIAL_ADMIN_EMAIL`, `PLATFORM_INITIAL_ADMIN_NAME` e `PLATFORM_INITIAL_ORGANIZATION`. Não grave valores reais neste repositório.
4. Configurar backup externo, retenção, monitoramento de espaço e um procedimento testado de restauração para o volume `platform_data`. O volume persiste a recriação do container, mas não protege contra perda do VPS, remoção do volume, falha do disco ou comprometimento do servidor.
5. Confirmar se há banco, contas e cadastros no serviço atualmente publicado. Os bancos locais examinados não permitem inferir o conteúdo de produção. O app Flask legado e o piloto integrado têm contas e esquemas distintos; não há migração automática. Não conectar ao banco existente nem substituir o portal atual antes de inventariar e validar dados com backup recuperável.
6. O login integrado atualmente provisiona um administrador inicial, mas ainda não inclui uma tela para o administrador criar e gerenciar vários usuários. Definir como os demais analistas terão acesso antes de abrir a plataforma para a equipe.

## Publicação controlada

O compose define `PLATFORM_DATABASE_URL=sqlite:////data/platform.db` e monta `/data` no volume persistente. A aplicação recusa iniciar em um serviço com `PORT` definido se nenhuma URL de banco explícita estiver configurada, evitando cair silenciosamente num SQLite relativo e descartável.

Para as reconsultas processuais, configure `DATAJUD_API_KEY` nas variáveis privadas do projeto e agende no VPS, por exemplo a cada 15 minutos via cron, a execução dentro do container:

```sh
docker compose -f docker-compose.hostinger.yml exec -T regtech python scripts/run_process_rechecks.py --limit 20
```

O script usa o mesmo banco e a mesma chave da aplicação. Ver [Direitos creditórios e processos](credits-and-processes.md).

A cada trimestre, importe a base de dívida ativa da PGFN (dados abertos) copiando os ZIPs para o volume `/data` e executando, para SIDA, FGTS e PREVIDENCIARIO:

```sh
docker compose -f docker-compose.hostinger.yml exec -T regtech python scripts/import_pgfn.py /data/Dados_abertos_Sistema_SIDA.zip --quarter 2026-T3 --system SIDA --source-url https://dadosabertos.pgfn.gov.br/2026_trimestre_03/Dados_abertos_Sistema_SIDA.zip
```

Ver [Fontes oficiais](fontes-oficiais.md).

Depois de validar domínio, TLS, acesso administrativo, backup/restauração e comportamento do banco, publique primeiro com dados fictícios. Confirme `/health`, login, criação de dossiê, carregamento dos módulos, anexação/download de PDF e recuperação após reinício. Faça a transferência de dados reais apenas por um procedimento separado e verificado.

Este guia e o compose são preparação local. Nenhuma conta, DNS, VPS, configuração Hostinger ou serviço externo foi alterado.

## Referências da Hostinger

- [Suporte a Python e Flask (VPS)](https://support.hostinger.com/en/articles/3648030-is-python-supported-at-hostinger)
- [Docker Manager para VPS](https://www.hostinger.com/support/12040789-hostinger-docker-manager-for-vps-simplify-your-container-deployments/)
- [Implantar container pelo Docker Manager](https://www.hostinger.com/support/12040815-how-to-deploy-your-first-container-with-hostinger-docker-manager/)
- [Conectar projetos Compose ao Traefik](https://www.hostinger.com/support/connecting-multiple-docker-compose-projects-using-traefik-in-hostinger-docker-manager/)
