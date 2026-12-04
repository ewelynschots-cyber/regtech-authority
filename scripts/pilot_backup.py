"""Copia SQLite com a API de backup; restaura somente para arquivo novo."""
import argparse
import os
from pathlib import Path
import sqlite3


def copy_database(source, destination):
    source, destination = Path(source).resolve(), Path(destination).resolve()
    if not source.is_file():
        raise ValueError('Banco de origem inexistente.')
    if source == destination:
        raise ValueError('Origem e destino devem ser diferentes.')
    # O_EXCL impede sobrescrita inclusive por execuções concorrentes.
    descriptor = os.open(destination, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(descriptor)
    try:
        with sqlite3.connect(source.as_uri() + '?mode=ro', uri=True) as original:
            with sqlite3.connect(destination) as snapshot:
                original.backup(snapshot)
                if snapshot.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
                    raise ValueError('Falha na integridade da cópia.')
                tables = {row[0] for row in snapshot.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'")}
                if not {'pilot_users', 'pilot_documents'}.issubset(tables):
                    raise ValueError('Arquivo não contém o banco do piloto.')
    except BaseException:
        destination.unlink(missing_ok=True)
        raise
    return destination


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation', choices=['backup', 'restore'])
    parser.add_argument('source', type=Path)
    parser.add_argument('destination', type=Path)
    args = parser.parse_args()
    try:
        result = copy_database(args.source, args.destination)
    except (OSError, ValueError, sqlite3.Error) as error:
        parser.exit(1, f'Operação não concluída: {error}\n')
    print(f'{args.operation}: cópia verificada em {result}')


if __name__ == '__main__':
    main()
