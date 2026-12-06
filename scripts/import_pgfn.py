"""Importa um arquivo de dados abertos da PGFN (dívida ativa da União) para a plataforma integrada.

Baixe o ZIP do trimestre em https://dadosabertos.pgfn.gov.br/ (um por sistema) e rode, com o mesmo
banco da aplicação:

    PLATFORM_DATABASE_URL=... python scripts/import_pgfn.py \
        --quarter 2026-T3 --system SIDA \
        --source-url https://dadosabertos.pgfn.gov.br/2026_trimestre_03/Dados_abertos_Sistema_SIDA.zip \
        Dados_abertos_Sistema_SIDA.zip

Repita para FGTS e PREVIDENCIARIO. A importação nova substitui a anterior do mesmo sistema só ao final;
se falhar, a base anterior continua valendo.
"""
import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.platform import storage as db  # noqa: E402
from src.platform.migrations import migrate  # noqa: E402
from src.platform.pgfn import SYSTEMS, import_file  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('file', type=Path, help='ZIP ou CSV baixado de dadosabertos.pgfn.gov.br')
    parser.add_argument('--quarter', required=True, help='Trimestre da base, por exemplo 2026-T3')
    parser.add_argument('--system', required=True, choices=sorted(SYSTEMS))
    parser.add_argument('--source-url', required=True, help='URL oficial de onde o arquivo foi baixado')
    args = parser.parse_args()
    url = os.getenv('PLATFORM_DATABASE_URL')
    if not url:
        parser.exit(2, 'Defina PLATFORM_DATABASE_URL com o banco da aplicação.\n')
    engine = db.make_engine(url)
    migrate(engine)
    try:
        result = import_file(engine, args.file, quarter=args.quarter, system=args.system, source_url=args.source_url)
    except (OSError, ValueError) as error:
        parser.exit(1, f'Importação não concluída: {error}\n')
    print(f"{result['system']} {result['quarter']}: {result['rows_company']} inscrições de pessoas jurídicas "
          f"de {result['rows_total']} linhas; SHA-256 do arquivo {result['sha256']}")


if __name__ == '__main__':
    main()
