"""Generate one-time secret values for the integrated platform administrator."""
import getpass
import secrets
from src.platform.domain import password_hash


def main():
    first = getpass.getpass("Senha do administrador (mínimo 12 caracteres): ")
    second = getpass.getpass("Confirme a senha: ")
    if first != second or len(first) < 12 or len(first) > 128:
        raise SystemExit("As senhas devem coincidir e ter entre 12 e 128 caracteres.")
    salt = secrets.token_hex(16)
    print("PLATFORM_INITIAL_ADMIN_SALT=" + salt)
    print("PLATFORM_INITIAL_ADMIN_PASSWORD_HASH=" + password_hash(first, salt))


if __name__ == "__main__":
    main()
