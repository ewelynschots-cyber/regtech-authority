"""Aplicação isolada do piloto. Nenhuma tabela legada é alterada."""
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from decimal import Decimal

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response, HTMLResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from src.platform import storage as db, mfa
from src.platform.documents import register_document_routes, document_metadata
from src.platform.diligence_routes import register_diligence_routes
from src.platform.financial_routes import register_financial_routes
from src.platform.antifraud_routes import register_antifraud_routes
from src.platform.aml_routes import register_aml_routes
from src.platform.credit_routes import register_credit_routes
from src.platform.dossier import register_dossier_routes
from src.platform.users import authorize, register_user_routes
from src.platform.login_limit import LoginLimiter
from src.platform.migrations import migrate
from src.platform.limits import RequestSizeLimit
from src.platform.patrimonial import register_patrimonial_routes
from src.platform.pgfn import register_pgfn_routes
from src.platform.source_checks import register_source_check_routes
from src.platform.capital import CapitalInput, CapitalReview, analyze_capital
from src.platform.dre import DREInput, CSVInput, analyze, parse_csv, template_csv
from src.platform.dfp_dre import DFPConfirmation, analyze_dfp, VERSION as DFP_VERSION
from pydantic import ValidationError
import csv
from src.platform.domain import CompanyInput, Credentials, Registration, ReviewInput, assess, password_hash
from src.platform.provider import BASE_URL, SOURCE, ProviderError, query_company
from src.platform.bootstrap import provision_initial_admin


def uid():
    return str(uuid.uuid4())


def now():
    return datetime.now(timezone.utc).isoformat()


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def create_app(database_url=None, provider=None, demo=False, process_source=None):
    configured_database_url = (database_url or os.getenv("PLATFORM_DATABASE_URL") or
                               os.getenv("PILOT_DATABASE_URL") or os.getenv("DATABASE_URL"))
    if not configured_database_url and os.getenv("PORT"):
        raise RuntimeError(
            "Configure PLATFORM_DATABASE_URL with persistent storage before starting the hosted application."
        )
    cipher = mfa.cipher_from_env()
    engine = db.make_engine(configured_database_url or "sqlite:///./platform.db")
    lookup = provider or query_company
    if demo:
        async def lookup(cnpj):
            raise ProviderError("Demonstração fictícia: consultas externas desativadas. Nenhum relatório cadastral foi gerado.", 403)

    @asynccontextmanager
    async def lifespan(app):
        migrate(engine)
        provision_initial_admin(engine)
        yield
        engine.dispose()

    app = FastAPI(title="RegTech Authority — Piloto cadastral", version="0.2.0", lifespan=lifespan)
    app.state.engine = engine
    limiter = app.state.login_limiter = LoginLimiter(engine)
    app.add_middleware(RequestSizeLimit)
    bearer = HTTPBearer()

    @app.middleware("http")
    async def private_responses(request, call_next):
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    def current_user(request: Request, credentials: HTTPAuthorizationCredentials = Depends(bearer)):
        session_hash = digest(credentials.credentials)
        with engine.connect() as connection:
            row = connection.execute(select(db.users).join(
                db.sessions, db.users.c.id == db.sessions.c.user_id).where(
                db.sessions.c.token_hash == session_hash, db.users.c.active == 1,
                db.sessions.c.expires_at > int(time.time()))).mappings().first()
        if not row:
            raise HTTPException(401, "Sessão inválida ou expirada. Entre novamente.")
        route = request.scope.get("route")
        authorize(row["role"], request.method, getattr(route, "path", request.url.path))
        return dict(row) | {"session_hash": session_hash}

    def event(connection, user, action, subject):
        connection.execute(db.events.insert().values(
            id=uid(), tenant_id=user["tenant_id"], user_id=user["id"],
            created_at=now(), action=action, subject_id=subject))

    def owned(connection, table, identifier, user):
        row = connection.execute(select(table).where(
            table.c.id == identifier, table.c.tenant_id == user["tenant_id"])).mappings().first()
        if not row:
            raise HTTPException(404, "Registro não encontrado.")
        return dict(row)

    def issue_session(connection, user):
        token = secrets.token_urlsafe(32)
        connection.execute(db.sessions.insert().values(
            token_hash=digest(token), user_id=user["id"], expires_at=int(time.time()) + 3600))
        return {"access_token": token, "token_type": "bearer", "expires_in": 3600}

    @app.get("/", include_in_schema=False)
    def index():
        if demo:
            html = Path(__file__).with_name("index.html").read_text()
            html = html.replace('<main id="main-content" tabindex="-1">', '<main id="main-content" tabindex="-1"><p class="notice"><strong>DEMONSTRAÇÃO — DADOS FICTÍCIOS.</strong> Empresas, identificadores, valores e documentos são simulados. Consultas externas estão desativadas.</p>')
            html = html.replace('<button id="consult">', '<button id="consult" disabled title="Consultas externas desativadas na demonstração">')
            html = html.replace('Ao consultar, o CNPJ será enviado à BrasilAPI. A resposta cadastral será preservada como evidência. A consulta não inclui sanções ou PEP.', 'Ambiente fictício: nenhuma consulta cadastral externa está disponível. Use os documentos e análises simulados abaixo.')
            html = html.replace('1. Cadastre a empresa → 2. Consulte os dados → 3. Examine as evidências → 4. Registre sua decisão', '1. Escolha uma empresa fictícia → 2. Abra os documentos e análises → 3. Confira os alertas → 4. Registre uma revisão simulada')
            return HTMLResponse(html)
        return FileResponse(Path(__file__).with_name("index.html"))

    @app.get("/privacidade", include_in_schema=False)
    @app.get("/politica-de-privacidade", include_in_schema=False)
    @app.get("/privacidade.html", include_in_schema=False)
    def privacy_policy():
        return FileResponse(Path(__file__).with_name("privacidade.html"), media_type="text/html")

    @app.get("/static/regtech-logo.jpeg", include_in_schema=False)
    def brand_logo():
        path = Path(__file__).resolve().parents[1] / "static" / "regtech-logo.jpeg"
        return FileResponse(path, media_type="image/jpeg")

    @app.get("/dre.js", include_in_schema=False)
    def dre_script():
        return FileResponse(Path(__file__).with_name("dre.js"), media_type="application/javascript")

    @app.get("/capital.js", include_in_schema=False)
    def capital_script():
        return FileResponse(Path(__file__).with_name("capital.js"), media_type="application/javascript")

    @app.get("/documents.js", include_in_schema=False)
    def documents_script():
        return FileResponse(Path(__file__).with_name("documents.js"), media_type="application/javascript")

    @app.get("/dfp-dre.js", include_in_schema=False)
    def dfp_dre_script():
        return FileResponse(Path(__file__).with_name("dfp-dre.js"), media_type="application/javascript")

    @app.get("/health")
    def health():
        return {"status": "ok", "scope": "company-due-diligence-pilot"}

    @app.post("/api/auth/register", status_code=201)
    def register(data: Registration):
        if os.getenv("PLATFORM_ALLOW_PUBLIC_REGISTRATION", "").lower() not in ("1", "true", "yes"):
            raise HTTPException(403, "O cadastro público está desativado. Solicite acesso ao administrador da organização.")
        # Cada cadastro cria sua própria organização; nunca aceita tenant_id/roles do cliente.
        salt = secrets.token_hex(16)
        user = {"id": uid(), "tenant_id": uid(), "organization": data.organization.strip(),
                "email": data.email, "salt": salt, "password_hash": password_hash(data.password, salt),
                "role": "admin", "active": 1}
        try:
            with engine.begin() as connection:
                connection.execute(db.users.insert().values(**user))
                event(connection, user, "organization_created", user["tenant_id"])
                result = mfa.verify(connection, cipher, user, mfa.Login(email=data.email, password=data.password), event)
                if result is None:
                    result = issue_session(connection, user)
        except IntegrityError:
            raise HTTPException(409, "Não foi possível cadastrar este e-mail.")
        return result

    @app.post("/api/auth/login")
    def login(data: mfa.Login, request: Request):
        address = limiter.address_of(request)
        limiter.check(data.email, address)
        with engine.connect() as connection:
            user = connection.execute(select(db.users).where(db.users.c.email == data.email)).mappings().first()
        candidate = password_hash(data.password, user["salt"] if user else "invalid-user-salt")
        if not user or not hmac.compare_digest(candidate, user["password_hash"]):
            limiter.failed(data.email, address)
            raise HTTPException(401, "E-mail ou senha inválidos.")
        with engine.begin() as connection:
            current = connection.execute(select(db.users).where(
                db.users.c.id == user["id"], db.users.c.password_hash == candidate
            ).with_for_update()).mappings().first()
            if not current:
                raise HTTPException(401, "Credenciais alteradas. Entre novamente.")
            if not current["active"]:
                raise HTTPException(403, "Conta desativada. Procure o administrador da sua organização.")
            result = mfa.verify(connection, cipher, current, data, event)
            if result is False:
                event(connection, current, "mfa_failed", current["id"])
            elif result and "mfa" in result:
                return result
            else:
                connection.execute(db.sessions.delete().where(db.sessions.c.expires_at <= int(time.time())))
                event(connection, current, "login", current["id"])
                response = issue_session(connection, current) | (result or {})
        if result is False:
            limiter.failed(data.email, address)
            raise HTTPException(401, "Código inválido, expirado ou já utilizado. Reinicie o acesso se necessário.")
        limiter.succeeded(data.email)
        return response

    @app.post("/api/auth/logout", status_code=204)
    def logout(credentials: HTTPAuthorizationCredentials = Depends(bearer), user=Depends(current_user)):
        with engine.begin() as connection:
            connection.execute(db.sessions.delete().where(db.sessions.c.token_hash == digest(credentials.credentials)))
            event(connection, user, "logout", user["id"])

    @app.post("/api/companies", status_code=201)
    def create_company(data: CompanyInput, user=Depends(current_user)):
        company = {"id": uid(), "tenant_id": user["tenant_id"], "name": data.name.strip(),
                   "cnpj": data.cnpj, "created_at": now()}
        try:
            with engine.begin() as connection:
                connection.execute(db.companies.insert().values(**company))
                event(connection, user, "company_created", company["id"])
        except IntegrityError:
            raise HTTPException(409, "Este CNPJ já está cadastrado na sua organização.")
        return company

    @app.get("/api/companies")
    def list_companies(offset: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=100), user=Depends(current_user)):
        with engine.connect() as connection:
            return [dict(row) for row in connection.execute(select(db.companies).where(
                db.companies.c.tenant_id == user["tenant_id"]).order_by(
                db.companies.c.created_at.desc(), db.companies.c.id).offset(offset).limit(limit)).mappings()]

    def serialize_report(row):
        result = dict(row)
        result["evidence"] = json.loads(result.pop("evidence_json"))
        result["assessment"] = json.loads(result.pop("assessment_json"))
        return result

    @app.post("/api/companies/{company_id}/reports", status_code=201)
    async def consult(company_id: str, user=Depends(current_user)):
        with engine.connect() as connection:
            company = owned(connection, db.companies, company_id, user)
        try:
            payload = await lookup(company["cnpj"])
        except ProviderError as exc:
            with engine.begin() as connection:
                event(connection, user, "consultation_failed", company_id)
            raise HTTPException(exc.status, str(exc))
        evidence = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        report = {"id": uid(), "tenant_id": user["tenant_id"], "company_id": company_id,
                  "created_by": user["id"], "created_at": now(), "source": SOURCE,
                  "source_url": BASE_URL + company["cnpj"], "evidence_json": evidence,
                  "evidence_sha256": digest(evidence),
                  "assessment_json": json.dumps(assess(payload), ensure_ascii=False)}
        with engine.begin() as connection:
            connection.execute(db.reports.insert().values(**report))
            event(connection, user, "report_created", report["id"])
        return serialize_report(report)

    @app.get("/api/companies/{company_id}/reports")
    def list_reports(company_id: str, offset: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=100), user=Depends(current_user)):
        with engine.connect() as connection:
            owned(connection, db.companies, company_id, user)
            rows = connection.execute(select(db.reports).where(
                db.reports.c.company_id == company_id, db.reports.c.tenant_id == user["tenant_id"]
            ).order_by(db.reports.c.created_at.desc(), db.reports.c.id).offset(offset).limit(limit)).mappings()
            return [{"id": r["id"], "created_at": r["created_at"], "source": r["source"],
                     "level": json.loads(r["assessment_json"])["level"]} for r in rows]

    @app.get("/api/reports/{report_id}")
    def get_report(report_id: str, user=Depends(current_user)):
        with engine.connect() as connection:
            result = serialize_report(owned(connection, db.reports, report_id, user))
            result["reviews"] = [dict(r) for r in connection.execute(select(db.reviews).where(
                db.reviews.c.report_id == report_id, db.reviews.c.tenant_id == user["tenant_id"]
            ).order_by(db.reviews.c.created_at, db.reviews.c.id)).mappings()]
            return result

    @app.post("/api/reports/{report_id}/reviews", status_code=201)
    def review(report_id: str, data: ReviewInput, user=Depends(current_user)):
        row = {"id": uid(), "report_id": report_id, "tenant_id": user["tenant_id"],
               "user_id": user["id"], "created_at": now(), **data.model_dump()}
        with engine.begin() as connection:
            owned(connection, db.reports, report_id, user)
            connection.execute(db.reviews.insert().values(**row))
            event(connection, user, "review_recorded", report_id)
        return row

    @app.get("/api/audit")
    def audit(offset: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=100), user=Depends(current_user)):
        with engine.connect() as connection:
            return [dict(r) for r in connection.execute(select(db.events).where(
                db.events.c.tenant_id == user["tenant_id"]).order_by(
                db.events.c.created_at.desc(), db.events.c.id).offset(offset).limit(limit)).mappings()]

    @app.get("/api/dre/template")
    def dre_template(user=Depends(current_user)):
        return Response(template_csv(), media_type="text/csv", headers={
            "Content-Disposition": 'attachment; filename="modelo-dre.csv"'})

    @app.post("/api/dre/import")
    def dre_import(data: CSVInput, user=Depends(current_user)):
        try:
            periods = parse_csv(data.content)
            validated = DREInput(reference="Importação CSV", periods=periods)
        except (ValueError, ValidationError, csv.Error) as exc:
            raise HTTPException(422, "CSV inválido. Confira datas, períodos sem sobreposição e valores positivos com até duas casas decimais; use o modelo fornecido.") from exc
        return {"periods": [p.model_dump(mode="json") for p in validated.periods]}

    def serialize_dre(row):
        result = dict(row)
        result["input"] = json.loads(result.pop("input_json"))
        result["assessment"] = json.loads(result.pop("assessment_json"))
        return result

    @app.post("/api/companies/{company_id}/dre", status_code=201)
    def create_dre(company_id: str, data: DREInput, user=Depends(current_user)):
        evidence = json.dumps(data.model_dump(mode="json"), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        report = {"id": uid(), "tenant_id": user["tenant_id"], "company_id": company_id,
                  "created_by": user["id"], "created_at": now(), "input_json": evidence,
                  "evidence_sha256": digest(evidence),
                  "assessment_json": json.dumps(analyze(data), ensure_ascii=False)}
        with engine.begin() as connection:
            owned(connection, db.companies, company_id, user)
            connection.execute(db.dre_reports.insert().values(**report))
            event(connection, user, "dre_created", report["id"])
        return serialize_dre(report)

    @app.post("/api/companies/{company_id}/dre/dfp", status_code=201)
    def create_dfp_dre(company_id: str, data: DFPConfirmation, user=Depends(current_user)):
        if not data.confirmed or len(data.reference.strip()) < 3:
            raise HTTPException(422, "Confira empresa, escopo, períodos e valores no original e confirme antes de salvar.")
        with engine.begin() as connection:
            owned(connection, db.companies, company_id, user)
            extraction = owned(connection, db.document_extractions, data.extraction_id, user)
            source = json.loads(extraction.pop('result_json'))
            if source.get('kind') != 'dfp_dre' or source.get('status') != 'ready' or source.get('rule_version') != DFP_VERSION:
                raise HTTPException(422, "Use uma extração de DRE DFP reconhecida.")
            document = owned(connection, db.documents, extraction['document_id'], user)
            if document['company_id'] != company_id:
                raise HTTPException(422, "O documento deve pertencer à mesma empresa.")
            if (hashlib.sha256(document['content']).hexdigest() != document['sha256']
                    or extraction['document_sha256'] != document['sha256']):
                raise HTTPException(409, "Falha de integridade do documento.")
            expected = {r['account'] for r in source['rows']}
            if any(set(values) != expected for values in data.values):
                raise HTTPException(422, "Confirme todas as contas extraídas, sem acrescentar ou excluir contas.")
            adjustments = []
            for index, values in enumerate(data.values):
                for row in source['rows']:
                    if values[row['account']] != Decimal(row['values'][index]):
                        adjustments.append({'column': index, 'account': row['account'],
                                            'original': row['values'][index], 'confirmed': str(values[row['account']])})
            if adjustments and len(data.notes.strip()) < 10:
                raise HTTPException(422, "Justifique os ajustes em pelo menos 10 caracteres.")
            snapshot = data.model_dump(mode='json') | {'reference': data.reference.strip(), 'mode': 'dfp',
                        'document': document_metadata(document), 'extraction': extraction | {'result': source},
                        'adjustments': adjustments}
            evidence = json.dumps(snapshot, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
            report = {'id': uid(), 'tenant_id': user['tenant_id'], 'company_id': company_id,
                      'created_by': user['id'], 'created_at': now(), 'input_json': evidence,
                      'evidence_sha256': digest(evidence),
                      'assessment_json': json.dumps(analyze_dfp(source, data.values), ensure_ascii=False)}
            connection.execute(db.dre_reports.insert().values(**report))
            event(connection, user, 'dfp_dre_created', report['id'])
        return serialize_dre(report)

    @app.get("/api/companies/{company_id}/dre")
    def list_dre(company_id: str, offset: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=100), user=Depends(current_user)):
        with engine.connect() as connection:
            owned(connection, db.companies, company_id, user)
            rows = connection.execute(select(db.dre_reports).where(
                db.dre_reports.c.company_id == company_id, db.dre_reports.c.tenant_id == user["tenant_id"]
            ).order_by(db.dre_reports.c.created_at.desc(), db.dre_reports.c.id).offset(offset).limit(limit)).mappings()
            return [{"id": r["id"], "created_at": r["created_at"], "reference": json.loads(r["input_json"])["reference"]} for r in rows]

    @app.get("/api/dre/{report_id}")
    def get_dre(report_id: str, user=Depends(current_user)):
        with engine.connect() as connection:
            result = serialize_dre(owned(connection, db.dre_reports, report_id, user))
            result["reviews"] = [dict(r) for r in connection.execute(select(db.dre_reviews).where(
                db.dre_reviews.c.report_id == report_id, db.dre_reviews.c.tenant_id == user["tenant_id"]
            ).order_by(db.dre_reviews.c.created_at, db.dre_reviews.c.id)).mappings()]
            return result

    @app.post("/api/dre/{report_id}/reviews", status_code=201)
    def review_dre(report_id: str, data: ReviewInput, user=Depends(current_user)):
        row = {"id": uid(), "report_id": report_id, "tenant_id": user["tenant_id"],
               "user_id": user["id"], "created_at": now(), **data.model_dump()}
        with engine.begin() as connection:
            owned(connection, db.dre_reports, report_id, user)
            connection.execute(db.dre_reviews.insert().values(**row))
            event(connection, user, "dre_review_recorded", report_id)
        return row

    @app.post("/api/companies/{company_id}/capital", status_code=201)
    def create_capital(company_id: str, data: CapitalInput, user=Depends(current_user)):
        with engine.connect() as connection:
            owned(connection, db.companies, company_id, user)
            linked_dre = None
            if data.dre_id:
                linked_dre = serialize_dre(owned(connection, db.dre_reports, data.dre_id, user))
                if linked_dre["company_id"] != company_id:
                    raise HTTPException(422, "A DRE deve pertencer à mesma empresa.")
        snapshot = data.model_dump(mode="json")
        snapshot["linked_dre"] = linked_dre
        snapshot["documents"] = {}
        snapshot["extractions"] = {}
        with engine.connect() as connection:
            for record in data.records:
                if not record.document_id:
                    continue
                document = owned(connection, db.documents, record.document_id, user)
                if document["company_id"] != company_id:
                    raise HTTPException(422, "O documento deve pertencer à mesma empresa.")
                if record.page > document["pages"]:
                    raise HTTPException(422, "A página indicada não existe no PDF.")
                if hashlib.sha256(document["content"]).hexdigest() != document["sha256"]:
                    raise HTTPException(409, "Falha de integridade do documento.")
                metadata = document_metadata(document)
                metadata["reviews"] = [dict(r) for r in connection.execute(select(db.document_reviews).where(
                    db.document_reviews.c.document_id == record.document_id,
                    db.document_reviews.c.tenant_id == user["tenant_id"]
                ).order_by(db.document_reviews.c.created_at, db.document_reviews.c.id)).mappings()]
                snapshot["documents"][record.document_id] = metadata
                if record.extraction_id:
                    extraction = owned(connection, db.document_extractions, record.extraction_id, user)
                    extracted = json.loads(extraction.pop("result_json"))
                    if (extraction["document_id"] != record.document_id or extracted["page"] != record.page
                            or extraction["document_sha256"] != document["sha256"]
                            or record.suggestion_index >= len(extracted["suggestions"])):
                        raise HTTPException(422, "Sugestão não corresponde ao documento e à página informados.")
                    snapshot["extractions"][record.extraction_id] = extraction | {"result": extracted}

        evidence = json.dumps(snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        report = {"id": uid(), "tenant_id": user["tenant_id"], "company_id": company_id,
                  "created_by": user["id"], "created_at": now(), "input_json": evidence,
                  "evidence_sha256": digest(evidence),
                  "assessment_json": json.dumps(analyze_capital(data, linked_dre), ensure_ascii=False)}
        with engine.begin() as connection:
            owned(connection, db.companies, company_id, user)
            connection.execute(db.capital_reports.insert().values(**report))
            event(connection, user, "capital_created", report["id"])
        return serialize_dre(report)

    @app.get("/api/companies/{company_id}/capital")
    def list_capital(company_id: str, offset: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=100), user=Depends(current_user)):
        with engine.connect() as connection:
            owned(connection, db.companies, company_id, user)
            rows = connection.execute(select(db.capital_reports).where(
                db.capital_reports.c.company_id == company_id, db.capital_reports.c.tenant_id == user["tenant_id"]
            ).order_by(db.capital_reports.c.created_at.desc(), db.capital_reports.c.id).offset(offset).limit(limit)).mappings()
            return [{"id": r["id"], "created_at": r["created_at"], "title": json.loads(r["input_json"])["title"]} for r in rows]

    @app.get("/api/capital/{report_id}")
    def get_capital(report_id: str, user=Depends(current_user)):
        with engine.connect() as connection:
            result = serialize_dre(owned(connection, db.capital_reports, report_id, user))
            result["reviews"] = [dict(r) for r in connection.execute(select(db.capital_reviews).where(
                db.capital_reviews.c.report_id == report_id, db.capital_reviews.c.tenant_id == user["tenant_id"]
            ).order_by(db.capital_reviews.c.created_at, db.capital_reviews.c.id)).mappings()]
            return result

    @app.post("/api/capital/{report_id}/reviews", status_code=201)
    def review_capital(report_id: str, data: CapitalReview, user=Depends(current_user)):
        row = {"id": uid(), "report_id": report_id, "tenant_id": user["tenant_id"],
               "user_id": user["id"], "created_at": now(), **data.model_dump()}
        with engine.begin() as connection:
            owned(connection, db.capital_reports, report_id, user)
            connection.execute(db.capital_reviews.insert().values(**row))
            event(connection, user, "capital_review_recorded", report_id)
        return row

    register_document_routes(app, engine, current_user, owned, event, uid, now)
    register_diligence_routes(app, engine, current_user, owned, event, uid, now, demo)
    register_antifraud_routes(app, engine, current_user, owned, event, uid, now, demo)
    register_financial_routes(app, engine, current_user, owned, event, uid, now, demo)
    register_aml_routes(app, engine, current_user, owned, event, uid, now, demo)
    register_credit_routes(app, engine, current_user, owned, event, uid, now, demo, process_source)
    register_pgfn_routes(app, engine, current_user, owned, event, uid, now)
    register_source_check_routes(app, engine, current_user, owned, event, uid, now)
    register_patrimonial_routes(app, engine, current_user, owned, event, uid, now)
    register_dossier_routes(app, engine, current_user, owned, event, uid, now)
    register_user_routes(app, engine, current_user, event, uid, limiter)
    return app

