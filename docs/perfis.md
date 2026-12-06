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

## Pendente
Limite de tentativas de login, MFA, convite por e-mail e recuperação de senha sem intervenção do administrador.
