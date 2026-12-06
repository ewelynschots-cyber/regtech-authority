# Perfis e equipe da organização

A plataforma integrada (`asgi:app`) tem três perfis. A regra vale no servidor, pela rota resolvida; a interface só informa o perfil e esconde a gestão de equipe para quem não é administrador.

| Perfil | Pode |
| --- | --- |
| Administrador | Tudo o que o analista faz; criar contas, mudar perfil, desativar e reativar pessoas da própria organização; gerar e revogar chaves de integração PLD/FT |
| Analista | Cadastrar empresas, consultar fontes externas, importar dados, criar análises, registrar revisões e monitoramentos |
| Leitura | Ver históricos, relatórios e exportações; gerar e conferir o dossiê consolidado; trocar a própria senha |

- Quem cria a organização (cadastro público, quando habilitado) ou é provisionado como administrador inicial é **administrador**.
- Bancos criados antes dos perfis são atualizados na inicialização: as colunas `role` e `active` são acrescentadas a `pilot_users` e as contas existentes viram administradoras (eram as únicas da organização). Nenhum dado é apagado.
- Mudar perfil ou situação encerra todas as sessões da pessoa. Conta desativada não entra.
- A organização mantém ao menos um administrador ativo.
- O administrador define uma senha inicial, que deve ser entregue por canal seguro; a pessoa troca a senha em "Equipe e conta". A troca encerra as demais sessões.
- A API de integração PLD/FT (`/api/integration/v1/*`) usa chave própria e não depende de perfil de usuário.

## Endpoints
- `GET /api/auth/me`, `POST /api/auth/password`
- `GET /api/users`, `POST /api/users`, `PATCH /api/users/{id}` (somente administrador)

## Limite de tentativas de login
- Até 5 falhas por conta e 50 por endereço de origem em 15 minutos; depois, resposta 429 com `Retry-After`.
- Falhas de confirmação da senha atual (troca de senha) contam no mesmo limite da conta.
- Contam só as falhas; um login correto zera as falhas da conta. E-mail e endereço são guardados apenas como SHA-256 (`pilot_login_failures`).
- O bloqueio é verificado antes de conferir a senha.
- Ajustes: `PLATFORM_LOGIN_MAX_FAILURES_PER_ACCOUNT`, `PLATFORM_LOGIN_MAX_FAILURES_PER_ADDRESS`, `PLATFORM_LOGIN_WINDOW_SECONDS`.
- Atrás de proxy, o uvicorn precisa confiar no proxy para ver o IP real (`FORWARDED_ALLOW_IPS`, já definido em `docker-compose.hostinger.yml`). Sem isso, todos os clientes parecem vir do endereço do proxy e 50 falhas de qualquer origem bloqueiam o login de todos por 15 minutos. Não use `*` se a porta do app estiver exposta diretamente na internet.
- O bloqueio por conta permite que alguém trave, temporariamente, o login de uma conta conhecida errando a senha dela; é o custo usual dessa proteção.

## Pendente
MFA, convite por e-mail e recuperação de senha sem intervenção do administrador.
