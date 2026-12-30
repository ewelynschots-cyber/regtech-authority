# RC2 | Acesso à aplicação ASGI

## Preparação

1. Execute a homologação em infraestrutura exclusiva da RegTech com uma cópia isolada do banco. Use TLS, restrinja os proxies confiáveis e mantenha o cadastro público desligado. A aplicação Flask legada não tem o segundo fator desta versão e deve ficar fora da publicação.
2. Instale requirements.txt. Gere uma chave Fernet aleatória de 32 bytes com cryptography.fernet.Fernet.generate_key() e grave a saída diretamente no cofre de segredos como PLATFORM_MFA_KEY. Use o mesmo valor nas réplicas do ambiente. Guarde cópia recuperável separada do banco e nunca registre a chave nos logs ou no Git. Não reutilize credenciais de testes. A perda da chave impede a leitura dos fatores já cadastrados.
3. Faça backup consistente e valide a restauração antes da migração. Defina PLATFORM_DATABASE_URL, pare as instâncias antigas e inicie asgi:app. A revisão 6 cria pilot_mfa e encerra as sessões anteriores. Não mantenha versões antigas atendendo em paralelo. Para retorno, restaure o snapshot em ambiente isolado e invalide as sessões anteriores antes da reabertura.
4. Conclua o primeiro cadastro do autenticador em sessão supervisionada após validar a identidade de cada titular. A primeira vinculação depende da senha. Proteja as contas ainda sem fator. O segredo manual é sensível e a confirmação expira em cinco minutos. Sincronize o relógio do servidor.
5. Guarde o código de recuperação separado da senha e do celular. Para trocar um aparelho perdido, entre com senha e código de recuperação, configure o novo autenticador e guarde o novo código. As sessões são revogadas no início do processo. A confirmação substitui o código anterior. Sem senha ou ambos os fatores, encaminhe para verificação humana de identidade. Não existe redefinição automática por e-mail.
6. Verifique em navegador real o acesso de administrador, analista e leitor, a expiração, a recuperação, o isolamento entre organizações e o download dos relatórios. Valide chaves de integração separadamente. Elas são credenciais de serviço e não usam TOTP.

## Verificação

Execute python -m pytest -q e npm ci seguido de npm run test:ui. A suíte tests/platform/test_rc_mfa.py executa o fator real com dados efêmeros. Os testes antigos da plataforma simulam o fator para exercitar os demais módulos. O fluxo de integração usa a API ASGI. O servidor de testes financeiro legado não representa a autenticação ASGI.

Aprovação comercial depende do ambiente final, verificação do cofre e restauração, homologação com dispositivo físico e revisão dos registros da execução remota. Nenhuma permissão de implantação é concedida por este documento.
