import httpx
from src.platform.domain import normalize_cnpj

SOURCE = "BrasilAPI / Minha Receita"
BASE_URL = "https://brasilapi.com.br/api/cnpj/v1/"


class ProviderError(Exception):
    def __init__(self, message: str, status: int = 502):
        self.status = status
        super().__init__(message)


async def query_company(cnpj: str) -> dict:
    """Consulta explícita, com limite de tempo e sem retorno simulado."""
    try:
        async with httpx.AsyncClient(timeout=20, follow_redirects=False) as client:
            response = await client.get(BASE_URL + cnpj)
        if response.status_code == 404:
            raise ProviderError("CNPJ não encontrado na fonte. Nenhum relatório foi gerado.", 404)
        if response.status_code == 429:
            raise ProviderError("Limite da fonte atingido. Tente novamente mais tarde.", 503)
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict) or normalize_cnpj(str(payload.get("cnpj", ""))) != cnpj:
            raise ValueError("CNPJ divergente")
        if not payload.get("razao_social"):
            raise ValueError("Resposta incompleta")
        return payload
    except ProviderError:
        raise
    except (httpx.HTTPError, ValueError) as exc:
        raise ProviderError("A consulta falhou ou retornou dados inválidos. Nenhum relatório foi gerado.") from exc
