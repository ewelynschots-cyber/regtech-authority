"""Executa as reconsultas processuais vencidas da plataforma integrada.

Agende no servidor (por exemplo, a cada 15 minutos) com o mesmo banco e a mesma
chave DataJud da aplicação:

    PLATFORM_DATABASE_URL=... DATAJUD_API_KEY=... python scripts/run_process_rechecks.py

Sem chave configurada, cada reconsulta é registrada como fonte não configurada.
"""
import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.platform import storage as db  # noqa: E402
from src.platform.processes import run_due  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--limit', type=int, default=20, help='máximo de processos nesta execução (1-200)')
    args = parser.parse_args()
    if not 1 <= args.limit <= 200:
        parser.error('--limit deve estar entre 1 e 200')
    url = os.getenv('PLATFORM_DATABASE_URL') or os.getenv('PILOT_DATABASE_URL') or os.getenv('DATABASE_URL')
    if not url:
        parser.exit(2, 'Configure PLATFORM_DATABASE_URL com o banco da aplicação.\n')
    engine = db.make_engine(url)
    db.metadata.create_all(engine)
    processed = run_due(engine, limit=args.limit)
    print(json.dumps({'processed': len(processed), 'items': processed}, ensure_ascii=False))


if __name__ == '__main__':
    main()
