"""Rotas PLD/FT: perfil da pessoa obrigada, ingestão (CSV e API), listas, monitoramento, alertas e casos."""
import csv
import hashlib
import json
import secrets
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from fastapi import Depends, HTTPException, Query, Security
from fastapi.responses import FileResponse, PlainTextResponse, Response
from fastapi.security import APIKeyHeader
from sqlalchemy import func, select, update

from src.platform import aml
from src.platform import storage as db

CHUNK = 500
MAX_RUN_CLIENTS = 20000
MAX_RUN_OPERATIONS = 300000


def canonical(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def chunks(values, size=CHUNK):
    values = list(values)
    for i in range(0, len(values), size):
        yield values[i:i + size]


def register_aml_routes(app, engine, current_user, owned, event, uid, now, demo):
    api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)

    @app.get("/aml.js", include_in_schema=False)
    def script():
        return FileResponse(Path(__file__).with_name("aml.js"), media_type="application/javascript")

    def integration_client(key: str | None = Security(api_key_header)):
        if not key:
            raise HTTPException(401, "Informe a chave de integração no cabeçalho X-API-Key.")
        with engine.connect() as c:
            row = c.execute(select(db.aml_api_keys).where(db.aml_api_keys.c.key_hash == digest(key),
                                                          db.aml_api_keys.c.revoked_at.is_(None))).mappings().first()
        if not row:
            raise HTTPException(401, "Chave de integração inválida ou revogada.")
        return {"id": "api-key:" + row["id"], "tenant_id": row["tenant_id"]}

    # ------------------------------------------------------------ perfil e parâmetros

    def latest(c, table, tenant_id):
        return c.execute(select(table).where(table.c.tenant_id == tenant_id)
                         .order_by(table.c.created_at.desc(), table.c.id.desc()).limit(1)).mappings().first()

    def profile_of(c, tenant_id):
        row = latest(c, db.aml_org_profiles, tenant_id)
        if not row:
            return None
        if digest(row["input_json"]) != row["evidence_sha256"]:
            raise HTTPException(409, "Falha de integridade do perfil da organização.")
        return {"id": row["id"], "created_at": row["created_at"], "created_by": row["created_by"],
                **json.loads(row["input_json"])}

    def settings_of(c, tenant_id):
        row = latest(c, db.aml_settings, tenant_id)
        data = json.loads(row["input_json"]) if row else {}
        return aml.MonitoringSettings.model_validate(data).model_dump(mode="json") | {
            "id": row["id"] if row else None, "created_at": row["created_at"] if row else None}

    @app.get("/api/aml/options")
    def options(user=Depends(current_user)):
        return {"segments": aml.SEGMENTS, "supervisors": aml.SUPERVISORS, "rules": aml.RULE_LABELS,
                "list_types": list(aml.LIST_TYPES), "rules_version": aml.RULES_VERSION}

    @app.get("/api/aml/profile")
    def get_profile(user=Depends(current_user)):
        with engine.connect() as c:
            return {"profile": profile_of(c, user["tenant_id"])}

    @app.post("/api/aml/profile", status_code=201)
    def save_profile(data: aml.OrgProfile, user=Depends(current_user)):
        text = canonical(data.model_dump(mode="json"))
        row = {"id": uid(), "tenant_id": user["tenant_id"], "created_by": user["id"], "created_at": now(),
               "input_json": text, "evidence_sha256": digest(text)}
        with engine.begin() as c:
            c.execute(db.aml_org_profiles.insert().values(**row))
            event(c, user, "aml_profile_saved", row["id"])
            return {"profile": profile_of(c, user["tenant_id"])}

    @app.get("/api/aml/settings")
    def get_settings(user=Depends(current_user)):
        with engine.connect() as c:
            return settings_of(c, user["tenant_id"])

    @app.post("/api/aml/settings", status_code=201)
    def save_settings(data: aml.MonitoringSettings, user=Depends(current_user)):
        with engine.begin() as c:
            if data.pep_source_id:
                owned(c, db.pep_sources, data.pep_source_id, user)
            row = {"id": uid(), "tenant_id": user["tenant_id"], "created_by": user["id"], "created_at": now(),
                   "input_json": canonical(data.model_dump(mode="json"))}
            c.execute(db.aml_settings.insert().values(**row))
            event(c, user, "aml_settings_saved", row["id"])
            return settings_of(c, user["tenant_id"])

    # ------------------------------------------------------------ chaves de integração

    @app.post("/api/aml/api-keys", status_code=201)
    def create_key(data: aml.APIKeyInput, user=Depends(current_user)):
        if demo:
            raise HTTPException(403, "Chaves de integração ficam desativadas na demonstração.")
        secret = "rta_" + secrets.token_urlsafe(32)
        row = {"id": uid(), "tenant_id": user["tenant_id"], "name": data.name, "key_hash": digest(secret),
               "prefix": secret[:10], "created_by": user["id"], "created_at": now(), "revoked_at": None}
        with engine.begin() as c:
            c.execute(db.aml_api_keys.insert().values(**row))
            event(c, user, "aml_api_key_created", row["id"])
        return {k: row[k] for k in ("id", "name", "prefix", "created_at")} | {
            "api_key": secret, "notice": "Guarde a chave agora: ela não será exibida novamente."}

    @app.get("/api/aml/api-keys")
    def list_keys(user=Depends(current_user)):
        with engine.connect() as c:
            rows = c.execute(select(db.aml_api_keys).where(db.aml_api_keys.c.tenant_id == user["tenant_id"])
                             .order_by(db.aml_api_keys.c.created_at.desc())).mappings()
            return [{k: r[k] for k in ("id", "name", "prefix", "created_at", "revoked_at")} for r in rows]

    @app.post("/api/aml/api-keys/{key_id}/revoke")
    def revoke_key(key_id: str, user=Depends(current_user)):
        with engine.begin() as c:
            row = owned(c, db.aml_api_keys, key_id, user)
            if not row["revoked_at"]:
                c.execute(update(db.aml_api_keys).where(db.aml_api_keys.c.id == key_id).values(revoked_at=now()))
                event(c, user, "aml_api_key_revoked", key_id)
        return {"id": key_id, "revoked": True}

    # ------------------------------------------------------------ ingestão

    def current_versions(c, tenant_id, external_ids):
        result = {}
        for part in chunks(external_ids):
            rows = c.execute(select(db.aml_client_versions).where(
                db.aml_client_versions.c.tenant_id == tenant_id,
                db.aml_client_versions.c.external_id.in_(part)).order_by(
                db.aml_client_versions.c.external_id, db.aml_client_versions.c.version)).mappings()
            for r in rows:
                result.setdefault(r["external_id"], []).append(dict(r))
        return result

    def new_batch(c, actor, kind, channel, payload, summary):
        row = {"id": uid(), "tenant_id": actor["tenant_id"], "created_by": actor["id"], "created_at": now(),
               "kind": kind, "channel": channel, "sha256": digest(payload), "summary_json": canonical(summary)}
        c.execute(db.aml_batches.insert().values(**row))
        return row

    def ingest_clients(actor, records, channel, payload):
        ids = [r.external_id for r in records]
        if len(ids) != len(set(ids)):
            raise HTTPException(422, "Identificador de cliente repetido no mesmo lote.")
        with engine.begin() as c:
            existing = current_versions(c, actor["tenant_id"], ids)
            created = updated = unchanged = 0
            batch = new_batch(c, actor, "clients", channel, payload, {})
            for record in records:
                text = canonical(record.model_dump(mode="json"))
                history = existing.get(record.external_id, [])
                if history and history[-1]["input_json"] == text:
                    unchanged += 1
                    continue
                created += not history
                updated += bool(history)
                c.execute(db.aml_client_versions.insert().values(
                    id=uid(), tenant_id=actor["tenant_id"], external_id=record.external_id,
                    version=len(history) + 1, batch_id=batch["id"], created_at=now(), input_json=text,
                    evidence_sha256=digest(text)))
            summary = {"received": len(records), "created": created, "updated": updated, "unchanged": unchanged}
            c.execute(update(db.aml_batches).where(db.aml_batches.c.id == batch["id"]).values(summary_json=canonical(summary)))
            event(c, actor, "aml_clients_ingested", batch["id"])
            run = run_monitoring(c, actor, ids)
        return {"batch_id": batch["id"], "channel": channel, **summary, "monitoring": run}

    def ingest_operations(actor, records, channel, payload):
        ids = [r.external_id for r in records]
        if len(ids) != len(set(ids)):
            raise HTTPException(422, "Identificador de operação repetido no mesmo lote.")
        with engine.begin() as c:
            clients = {r.client_external_id for r in records}
            known = current_versions(c, actor["tenant_id"], clients)
            missing = sorted(clients - set(known))
            if missing:
                raise HTTPException(422, "Clientes não cadastrados: " + ", ".join(missing[:20]) +
                                    ". Envie a carteira de clientes antes das operações.")
            stored = {}
            for part in chunks(ids):
                for r in c.execute(select(db.aml_operations.c.external_id, db.aml_operations.c.input_json).where(
                        db.aml_operations.c.tenant_id == actor["tenant_id"],
                        db.aml_operations.c.external_id.in_(part))).mappings():
                    stored[r["external_id"]] = r["input_json"]
            batch = new_batch(c, actor, "operations", channel, payload, {})
            inserted = duplicates = 0
            conflicts = []
            for record in records:
                text = canonical(record.model_dump(mode="json"))
                if record.external_id in stored:
                    if stored[record.external_id] == text:
                        duplicates += 1
                    else:
                        conflicts.append(record.external_id)
                    continue
                c.execute(db.aml_operations.insert().values(
                    id=uid(), tenant_id=actor["tenant_id"], external_id=record.external_id,
                    client_external_id=record.client_external_id, batch_id=batch["id"], created_at=now(),
                    occurred_on=record.occurred_on.isoformat(), input_json=text, evidence_sha256=digest(text)))
                inserted += 1
            if conflicts:
                # Operações são imutáveis: correções devem entrar como nova operação de estorno/ajuste.
                raise HTTPException(409, "Operações já recebidas com conteúdo diferente: " + ", ".join(conflicts[:20]) +
                                    ". Operações não são sobrescritas; envie um ajuste com novo identificador.")
            summary = {"received": len(records), "inserted": inserted, "duplicates_ignored": duplicates}
            c.execute(update(db.aml_batches).where(db.aml_batches.c.id == batch["id"]).values(summary_json=canonical(summary)))
            event(c, actor, "aml_operations_ingested", batch["id"])
            run = run_monitoring(c, actor, clients)
        return {"batch_id": batch["id"], "channel": channel, **summary, "monitoring": run}

    def parse_or_422(parser, content):
        try:
            return parser(content)
        except (ValueError, csv.Error) as exc:
            raise HTTPException(422, str(exc)[:500]) from exc

    @app.get("/api/aml/templates/{kind}")
    def template(kind: str, user=Depends(current_user)):
        content = {"clients": aml.CLIENT_TEMPLATE, "operations": aml.OPERATION_TEMPLATE, "list": aml.LIST_TEMPLATE}.get(kind)
        if not content:
            raise HTTPException(404, "Modelo inexistente.")
        return Response(content, media_type="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="modelo-{kind}.csv"'})

    @app.post("/api/aml/import/clients", status_code=201)
    def import_clients(data: aml.CSVUpload, user=Depends(current_user)):
        return ingest_clients(user, parse_or_422(aml.parse_clients_csv, data.csv), "csv", data.csv)

    @app.post("/api/aml/import/operations", status_code=201)
    def import_operations(data: aml.CSVUpload, user=Depends(current_user)):
        return ingest_operations(user, parse_or_422(aml.parse_operations_csv, data.csv), "csv", data.csv)

    @app.post("/api/integration/v1/clients", status_code=201, tags=["Integração"])
    def api_clients(data: aml.ClientBatch, actor=Depends(integration_client)):
        """Recebe clientes de sistemas externos (ERP, core de crédito ou gestão de carteira)."""
        return ingest_clients(actor, data.clients, "api", canonical(data.model_dump(mode="json")))

    @app.post("/api/integration/v1/operations", status_code=201, tags=["Integração"])
    def api_operations(data: aml.OperationBatch, actor=Depends(integration_client)):
        """Recebe operações (contratação, liberação, pagamentos, depósitos). Cada operação é imutável."""
        return ingest_operations(actor, data.operations, "api", canonical(data.model_dump(mode="json")))

    @app.get("/api/aml/batches")
    def batches(offset: int = Query(0, ge=0), limit: int = Query(20, ge=1, le=100), user=Depends(current_user)):
        with engine.connect() as c:
            rows = c.execute(select(db.aml_batches).where(db.aml_batches.c.tenant_id == user["tenant_id"])
                             .order_by(db.aml_batches.c.created_at.desc(), db.aml_batches.c.id.desc())
                             .offset(offset).limit(limit)).mappings()
            return [{k: r[k] for k in ("id", "created_at", "created_by", "kind", "channel", "sha256")} |
                    {"summary": json.loads(r["summary_json"])} for r in rows]

    # ------------------------------------------------------------ listas restritivas

    def list_meta(row):
        return {k: row[k] for k in ("id", "created_by", "created_at", "sha256")} | json.loads(row["metadata_json"])

    @app.post("/api/aml/lists", status_code=201)
    def import_list(data: aml.ListImport, user=Depends(current_user)):
        rows = parse_or_422(aml.parse_list_csv, data.content)
        meta = data.model_dump(mode="json", exclude={"content"}) | {"row_count": len(rows), "format_version": "list-csv-v1"}
        row = {"id": uid(), "tenant_id": user["tenant_id"], "created_by": user["id"], "created_at": now(),
               "metadata_json": canonical(meta), "original_csv": data.content, "rows_json": canonical(rows),
               "sha256": digest(data.content)}
        with engine.begin() as c:
            c.execute(db.aml_lists.insert().values(**row))
            event(c, user, "aml_list_imported", row["id"])
            run = run_monitoring(c, user, None)
        return list_meta(row) | {"monitoring": run}

    @app.get("/api/aml/lists")
    def lists(user=Depends(current_user)):
        with engine.connect() as c:
            return [list_meta(r) for r in c.execute(select(db.aml_lists).where(
                db.aml_lists.c.tenant_id == user["tenant_id"]).order_by(db.aml_lists.c.created_at.desc())).mappings()]

    # ------------------------------------------------------------ monitoramento

    def load_lists(c, tenant_id):
        result = []
        for r in c.execute(select(db.aml_lists).where(db.aml_lists.c.tenant_id == tenant_id)).mappings():
            if digest(r["original_csv"]) != r["sha256"]:
                raise HTTPException(409, "Falha de integridade de lista restritiva.")
            result.append(list_meta(r) | {"rows": json.loads(r["rows_json"])})
        return result

    def load_pep(c, tenant_id, settings):
        query = select(db.pep_sources).where(db.pep_sources.c.tenant_id == tenant_id)
        if settings.get("pep_source_id"):
            query = query.where(db.pep_sources.c.id == settings["pep_source_id"])
        for r in c.execute(query.order_by(db.pep_sources.c.created_at.desc())).mappings():
            meta = json.loads(r["metadata_json"])
            if (meta.get("kind") == "demo") != demo:
                continue
            if digest(r["original_csv"]) != r["sha256"]:
                raise HTTPException(409, "Falha de integridade da base PEP.")
            source = {"id": r["id"], "label": meta.get("label"), "reference": meta.get("reference"),
                      "data_date": meta.get("data_date"), "sha256": r["sha256"]}
            return source, json.loads(r["rows_json"])
        return None, []

    def run_monitoring(c, actor, client_ids):
        tenant = actor["tenant_id"]
        if client_ids is None:
            client_ids = [r[0] for r in c.execute(select(db.aml_client_versions.c.external_id).where(
                db.aml_client_versions.c.tenant_id == tenant).distinct().limit(MAX_RUN_CLIENTS + 1))]
            if len(client_ids) > MAX_RUN_CLIENTS:
                raise HTTPException(422, "Carteira excede 20 mil clientes por execução nesta versão.")
        settings = settings_of(c, tenant)
        versions = current_versions(c, tenant, client_ids)
        operations = {}
        count = 0
        for part in chunks(versions):
            for r in c.execute(select(db.aml_operations).where(db.aml_operations.c.tenant_id == tenant,
                                                               db.aml_operations.c.client_external_id.in_(part))).mappings():
                if digest(r["input_json"]) != r["evidence_sha256"]:
                    raise HTTPException(409, "Falha de integridade de operação armazenada.")
                operations.setdefault(r["client_external_id"], []).append(json.loads(r["input_json"]))
                count += 1
                if count > MAX_RUN_OPERATIONS:
                    raise HTTPException(422, "Execução excede 300 mil operações nesta versão.")
        restricted = load_lists(c, tenant)
        list_index = aml.build_list_index(restricted)
        pep_source, pep_rows = load_pep(c, tenant, settings)
        pep_index = aml.build_pep_index(pep_rows) if pep_rows else None
        window = (datetime.now(timezone.utc) - timedelta(days=settings["reassessment_window_days"])).isoformat()
        existing = {}
        for part in chunks(versions):
            for r in c.execute(select(db.aml_alerts.c.id, db.aml_alerts.c.client_external_id, db.aml_alerts.c.rule,
                                      db.aml_alerts.c.created_at, db.aml_alerts.c.dedupe_key,
                                      db.aml_alerts.c.status, db.aml_alerts.c.evidence_json).where(
                    db.aml_alerts.c.tenant_id == tenant, db.aml_alerts.c.client_external_id.in_(part))).mappings():
                existing.setdefault(r["client_external_id"], []).append(dict(r))
        created, gaps = [], {}
        for external_id, history in versions.items():
            for v in history:
                if digest(v["input_json"]) != v["evidence_sha256"]:
                    raise HTTPException(409, "Falha de integridade de cadastro de cliente.")
            records = [{"id": v["id"], "version": v["version"], "record": json.loads(v["input_json"])} for v in history]
            previous = existing.get(external_id, [])
            recent_rules = {a["rule"] for a in previous if a["created_at"] >= window and a["status"] != "dismissed"}
            alerts, client_gaps = aml.monitor_client(records, operations.get(external_id, []), settings, list_index,
                                                     pep_index, pep_source, recent_rules, date.today())
            if client_gaps:
                gaps[external_id] = client_gaps
            keys = {a["dedupe_key"] for a in previous}
            for alert in alerts:
                if alert["dedupe_key"] in keys:
                    continue
                keys.add(alert["dedupe_key"])
                related = [a["id"] for a in previous if a["rule"] == alert["rule"] and
                           set(json.loads(a["evidence_json"])["operation_ids"]) & set(alert["operation_ids"])]
                evidence = alert | {"related_alert_ids": related, "parameters": settings,
                                    "detected_at": now(), "pep_source": pep_source}
                text = canonical(evidence)
                row = {"id": uid(), "tenant_id": tenant, "client_external_id": external_id, "rule": alert["rule"],
                       "created_at": now(), "dedupe_key": alert["dedupe_key"], "status": "open", "case_id": None,
                       "evidence_json": text, "evidence_sha256": digest(text)}
                c.execute(db.aml_alerts.insert().values(**row))
                previous.append(row)
                created.append({"id": row["id"], "rule": alert["rule"], "client_external_id": external_id,
                                "summary": alert["summary"]})
        event(c, actor, "aml_monitoring_run", f"{len(versions)} clientes / {len(created)} alertas")
        return {"clients_evaluated": len(versions), "operations_evaluated": count, "alerts_created": len(created),
                "alerts": created[:100], "data_gaps": dict(list(gaps.items())[:100]),
                "pep_source": pep_source, "restricted_lists": [{k: r[k] for k in ("id", "label", "data_date", "row_count")} for r in restricted],
                "rules_version": aml.RULES_VERSION}

    @app.post("/api/aml/monitoring/run")
    def run_all(user=Depends(current_user)):
        with engine.begin() as c:
            return run_monitoring(c, user, None)

    # ------------------------------------------------------------ carteira

    @app.get("/api/aml/clients")
    def clients(q: str = Query("", max_length=100), offset: int = Query(0, ge=0),
                limit: int = Query(20, ge=1, le=100), user=Depends(current_user)):
        t = db.aml_client_versions
        ranked = select(t.c.id, func.row_number().over(partition_by=t.c.external_id,
                                                       order_by=t.c.version.desc()).label("rank")).where(
            t.c.tenant_id == user["tenant_id"]).subquery()
        query = select(t).join(ranked, t.c.id == ranked.c.id).where(ranked.c.rank == 1)
        if q.strip():
            query = query.where(t.c.input_json.ilike("%" + q.strip().replace("%", "") + "%"))
        with engine.connect() as c:
            rows = c.execute(query.order_by(t.c.external_id).offset(offset).limit(limit)).mappings().all()
            counts = dict(c.execute(select(db.aml_alerts.c.client_external_id, func.count()).where(
                db.aml_alerts.c.tenant_id == user["tenant_id"], db.aml_alerts.c.status == "open",
                db.aml_alerts.c.client_external_id.in_([r["external_id"] for r in rows])).group_by(
                db.aml_alerts.c.client_external_id)).all())
        return [{"external_id": r["external_id"], "version": r["version"], "updated_at": r["created_at"],
                 "open_alerts": counts.get(r["external_id"], 0), **json.loads(r["input_json"])} for r in rows]

    @app.get("/api/aml/clients/{external_id}")
    def client_detail(external_id: str, user=Depends(current_user)):
        with engine.connect() as c:
            history = current_versions(c, user["tenant_id"], [external_id]).get(external_id)
            if not history:
                raise HTTPException(404, "Cliente não encontrado.")
            ops = c.execute(select(db.aml_operations).where(
                db.aml_operations.c.tenant_id == user["tenant_id"],
                db.aml_operations.c.client_external_id == external_id).order_by(
                db.aml_operations.c.occurred_on.desc()).limit(500)).mappings()
            return {"versions": [{"version": v["version"], "created_at": v["created_at"], "batch_id": v["batch_id"],
                                  "evidence_sha256": v["evidence_sha256"], **json.loads(v["input_json"])} for v in history],
                    "operations": [json.loads(o["input_json"]) | {"received_at": o["created_at"]} for o in ops]}

    # ------------------------------------------------------------ alertas

    def alert_view(row, full=False):
        evidence = json.loads(row["evidence_json"])
        view = {"id": row["id"], "rule": row["rule"], "rule_label": aml.RULE_LABELS[row["rule"]],
                "client_external_id": row["client_external_id"], "client_name": evidence["client"]["name"],
                "created_at": row["created_at"], "status": row["status"], "case_id": row["case_id"],
                "summary": evidence["summary"], "evidence_sha256": row["evidence_sha256"]}
        return view | ({"evidence": evidence} if full else {})

    @app.get("/api/aml/alerts")
    def alerts(status: str = Query("open", pattern="^(open|in_case|dismissed|all)$"),
               client: str = Query("", max_length=100), offset: int = Query(0, ge=0),
               limit: int = Query(50, ge=1, le=200), user=Depends(current_user)):
        query = select(db.aml_alerts).where(db.aml_alerts.c.tenant_id == user["tenant_id"])
        if status != "all":
            query = query.where(db.aml_alerts.c.status == status)
        if client:
            query = query.where(db.aml_alerts.c.client_external_id == client)
        with engine.connect() as c:
            rows = c.execute(query.order_by(db.aml_alerts.c.created_at.desc(), db.aml_alerts.c.id)
                             .offset(offset).limit(limit)).mappings()
            return [alert_view(r) for r in rows]

    @app.get("/api/aml/alerts/{alert_id}")
    def alert_detail(alert_id: str, user=Depends(current_user)):
        with engine.connect() as c:
            row = owned(c, db.aml_alerts, alert_id, user)
            if digest(row["evidence_json"]) != row["evidence_sha256"]:
                raise HTTPException(409, "Falha de integridade do alerta.")
            events = c.execute(select(db.aml_alert_events).where(db.aml_alert_events.c.alert_id == alert_id)
                               .order_by(db.aml_alert_events.c.created_at)).mappings()
            return alert_view(row, True) | {"events": [dict(e) | {"input": json.loads(e["input_json"])} for e in events]}

    @app.post("/api/aml/alerts/{alert_id}/dismiss")
    def dismiss(alert_id: str, data: aml.AlertDismissal, user=Depends(current_user)):
        with engine.begin() as c:
            row = owned(c, db.aml_alerts, alert_id, user)
            if row["status"] != "open":
                raise HTTPException(409, "Somente alertas abertos e fora de caso podem ser encerrados diretamente.")
            c.execute(update(db.aml_alerts).where(db.aml_alerts.c.id == alert_id).values(status="dismissed"))
            c.execute(db.aml_alert_events.insert().values(
                id=uid(), tenant_id=user["tenant_id"], alert_id=alert_id, user_id=user["id"], created_at=now(),
                input_json=canonical({"action": "dismiss", "rationale": data.rationale})))
            event(c, user, "aml_alert_dismissed", alert_id)
        return {"id": alert_id, "status": "dismissed"}

    # ------------------------------------------------------------ casos e comunicação

    def case_view(c, case, user):
        events = [dict(e) | {"input": json.loads(e["input_json"])} for e in c.execute(
            select(db.aml_case_events).where(db.aml_case_events.c.case_id == case["id"],
                                             db.aml_case_events.c.tenant_id == user["tenant_id"])
            .order_by(db.aml_case_events.c.created_at, db.aml_case_events.c.id)).mappings()]
        for e in events:
            if digest(e["input_json"]) != e["evidence_sha256"]:
                raise HTTPException(409, "Falha de integridade do histórico do caso.")
            e.pop("input_json")
        alerts = [alert_view(a, True) for a in c.execute(select(db.aml_alerts).where(
            db.aml_alerts.c.case_id == case["id"], db.aml_alerts.c.tenant_id == user["tenant_id"])
            .order_by(db.aml_alerts.c.created_at)).mappings()]
        return dict(case) | {"events": events, "alerts": alerts}

    @app.post("/api/aml/cases", status_code=201)
    def open_case(data: aml.CaseInput, user=Depends(current_user)):
        if len(set(data.alert_ids)) != len(data.alert_ids):
            raise HTTPException(422, "Alerta repetido.")
        with engine.begin() as c:
            rows = [owned(c, db.aml_alerts, i, user) for i in data.alert_ids]
            clients = {r["client_external_id"] for r in rows}
            if len(clients) != 1:
                raise HTTPException(422, "Um caso reúne alertas de um único cliente.")
            if any(r["status"] != "open" for r in rows):
                raise HTTPException(409, "Todos os alertas devem estar abertos e fora de outro caso.")
            client = clients.pop()
            case = {"id": uid(), "tenant_id": user["tenant_id"], "client_external_id": client,
                    "title": data.title or f"Caso PLD/FT — cliente {client}", "created_by": user["id"],
                    "created_at": now(), "status": "open"}
            c.execute(db.aml_cases.insert().values(**case))
            c.execute(update(db.aml_alerts).where(db.aml_alerts.c.id.in_(data.alert_ids))
                      .values(status="in_case", case_id=case["id"]))
            text = canonical({"action": "open", "alert_ids": sorted(data.alert_ids)})
            c.execute(db.aml_case_events.insert().values(
                id=uid(), tenant_id=user["tenant_id"], case_id=case["id"], user_id=user["id"], created_at=now(),
                action="open", input_json=text, evidence_sha256=digest(text)))
            event(c, user, "aml_case_opened", case["id"])
            return case_view(c, case, user)

    @app.get("/api/aml/cases")
    def cases(status: str = Query("all", pattern="^(open|to_report|archived|reported|all)$"),
              offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=200), user=Depends(current_user)):
        query = select(db.aml_cases).where(db.aml_cases.c.tenant_id == user["tenant_id"])
        if status != "all":
            query = query.where(db.aml_cases.c.status == status)
        with engine.connect() as c:
            return [dict(r) for r in c.execute(query.order_by(db.aml_cases.c.created_at.desc())
                                               .offset(offset).limit(limit)).mappings()]

    @app.get("/api/aml/cases/{case_id}")
    def case_detail(case_id: str, user=Depends(current_user)):
        with engine.connect() as c:
            return case_view(c, owned(c, db.aml_cases, case_id, user), user)

    @app.post("/api/aml/cases/{case_id}/events", status_code=201)
    def case_event(case_id: str, data: aml.CaseEvent, user=Depends(current_user)):
        with engine.begin() as c:
            case = owned(c, db.aml_cases, case_id, user)
            if data.action not in aml.CASE_TRANSITIONS[case["status"]]:
                raise HTTPException(409, f"Ação {data.action} não é permitida para caso na situação {case['status']}.")
            payload = data.model_dump(mode="json", exclude_defaults=True) | {"action": data.action}
            if data.action == "decide_report":
                profile = profile_of(c, user["tenant_id"])
                hours = profile["report_deadline_hours"] if profile else 24
                payload["control_deadline"] = (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat()
                payload["deadline_hours"] = hours
            if data.action == "record_submission":
                decision = c.execute(select(db.aml_case_events).where(
                    db.aml_case_events.c.case_id == case_id, db.aml_case_events.c.action == "decide_report")
                    .order_by(db.aml_case_events.c.created_at.desc())).mappings().first()
                deadline = json.loads(decision["input_json"])["control_deadline"]
                submitted = data.submitted_at if data.submitted_at.tzinfo else data.submitted_at.replace(tzinfo=timezone.utc)
                if submitted > datetime.now(timezone.utc) + timedelta(minutes=5):
                    raise HTTPException(422, "Data do envio não pode estar no futuro.")
                payload["within_control_deadline"] = submitted <= datetime.fromisoformat(deadline)
            text = canonical(payload)
            row = {"id": uid(), "tenant_id": user["tenant_id"], "case_id": case_id, "user_id": user["id"],
                   "created_at": now(), "action": data.action, "input_json": text, "evidence_sha256": digest(text)}
            c.execute(db.aml_case_events.insert().values(**row))
            if data.action in aml.CASE_RESULT:
                c.execute(update(db.aml_cases).where(db.aml_cases.c.id == case_id)
                          .values(status=aml.CASE_RESULT[data.action]))
            event(c, user, "aml_case_" + data.action, case_id)
            return case_view(c, owned(c, db.aml_cases, case_id, user), user)

    def communication(c, case_id, user):
        case = case_view(c, owned(c, db.aml_cases, case_id, user), user)
        profile = profile_of(c, user["tenant_id"])
        history = current_versions(c, user["tenant_id"], [case["client_external_id"]]).get(case["client_external_id"], [])
        client = json.loads(history[-1]["input_json"]) if history else {}
        operations = {}
        parties = {client.get("document"): {"role": "Cliente", "name": client.get("name"), "document": client.get("document")}}
        for alert in case["alerts"]:
            for op in alert["evidence"]["operations"]:
                operations[op["external_id"]] = op
                if op.get("counterparty_document") and op["counterparty_document"] not in parties:
                    parties[op["counterparty_document"]] = {"role": "Contraparte", "name": op.get("counterparty_name"),
                                                            "document": op["counterparty_document"]}
        ops = sorted(operations.values(), key=lambda o: (o["occurred_on"], o["external_id"]))
        decision = next((e for e in reversed(case["events"]) if e["action"] == "decide_report"), None)
        submission = next((e for e in reversed(case["events"]) if e["action"] == "record_submission"), None)
        warnings = []
        if not profile:
            warnings.append("Perfil da pessoa obrigada não cadastrado: preencha razão social, CNPJ e órgão supervisor.")
        elif not profile.get("siscoaf_registered"):
            warnings.append("Perfil indica que a organização ainda não está habilitada no Siscoaf.")
        if not decision:
            warnings.append("Caso sem decisão de comunicar: este documento é apenas um rascunho de análise.")
        if not ops:
            warnings.append("Nenhuma operação vinculada aos alertas do caso: inclua alertas de operação ou descreva-as na análise.")
        if any(not o.get("counterparty_document") for o in ops if o["kind"] != "contracting"):
            warnings.append("Há operações sem documento da contraparte: complemente antes do envio.")
        draft = {
            "document": "Rascunho de comunicação de operação suspeita (preenchimento manual no Siscoaf)",
            "format_notice": ("Este rascunho organiza as informações do caso. Não é arquivo de importação do Siscoaf; "
                              "o envio é feito pelo responsável no sistema do COAF, que registra o protocolo aqui."),
            "confidentiality_notice": ("Não dê ciência da comunicação ao cliente ou a terceiros "
                                       "(art. 11, II, da Lei 9.613/1998)."),
            "obligated_entity": profile and {
                "legal_name": profile["legal_name"], "cnpj": profile["cnpj"],
                "segment": aml.SEGMENTS[profile["segment"]], "supervisor": aml.SUPERVISORS[profile["supervisor"]],
                "regulation_reference": profile["regulation_reference"],
                "compliance_officer": profile["compliance_officer"]},
            "case": {"id": case["id"], "title": case["title"], "status": case["status"], "opened_at": case["created_at"]},
            "involved_parties": [p for p in parties.values() if p["document"]],
            "client_profile": client,
            "operations": ops,
            "totals": {"count": len(ops),
                       "amount_in": str(sum((aml.Decimal(o["amount"]) for o in ops if o.get("direction") == "in"),
                                            aml.Decimal(0))),
                       "amount_out": str(sum((aml.Decimal(o["amount"]) for o in ops if o.get("direction") == "out"),
                                             aml.Decimal(0))),
                       "period_start": ops[0]["occurred_on"] if ops else None,
                       "period_end": ops[-1]["occurred_on"] if ops else None},
            "signals": [{"alert_id": a["id"], "rule": a["rule_label"], "summary": a["summary"],
                         "detected_at": a["created_at"]} for a in case["alerts"]],
            "analysis": decision and {"decided_at": decision["created_at"], "decided_by": decision["user_id"],
                                      "legal_basis": decision["input"].get("legal_basis"),
                                      "facts_description": decision["input"].get("facts_description"),
                                      "rationale": decision["input"].get("rationale"),
                                      "control_deadline": decision["input"].get("control_deadline")},
            "submission": submission and {"protocol": submission["input"].get("protocol"),
                                          "submitted_at": submission["input"].get("submitted_at"),
                                          "within_control_deadline": submission["input"].get("within_control_deadline"),
                                          "recorded_by": submission["user_id"]},
            "checklist": ["Confirme o enquadramento na norma do seu setor e no órgão supervisor.",
                          "Confira identificação completa de todos os envolvidos antes do envio.",
                          "Envie pelo Siscoaf e registre aqui o número de protocolo e a data/hora.",
                          "Conserve cadastro, registros e esta análise pelo prazo legal (mínimo de cinco anos, "
                          "art. 10 da Lei 9.613/1998) ou maior, se a norma setorial exigir."],
            "warnings": warnings,
            "generated_at": datetime.now(timezone.utc).isoformat(),
        }
        draft["sha256"] = digest(canonical(draft))
        return draft

    @app.get("/api/aml/cases/{case_id}/communication")
    def communication_json(case_id: str, user=Depends(current_user)):
        with engine.connect() as c:
            return communication(c, case_id, user)

    @app.get("/api/aml/cases/{case_id}/communication.txt")
    def communication_text(case_id: str, user=Depends(current_user)):
        with engine.connect() as c:
            d = communication(c, case_id, user)
        lines = [d["document"].upper(), "", d["format_notice"], d["confidentiality_notice"], ""]
        if d["warnings"]:
            lines += ["PENDÊNCIAS:"] + [f"- {w}" for w in d["warnings"]] + [""]
        entity = d["obligated_entity"] or {}
        lines += ["1. PESSOA OBRIGADA", f"Razão social: {entity.get('legal_name', '—')}", f"CNPJ: {entity.get('cnpj', '—')}",
                  f"Segmento: {entity.get('segment', '—')}", f"Órgão supervisor: {entity.get('supervisor', '—')}",
                  f"Norma de referência: {entity.get('regulation_reference') or '—'}",
                  f"Responsável: {entity.get('compliance_officer') or '—'}", "", "2. ENVOLVIDOS"]
        lines += [f"- {p['role']}: {p['name'] or '—'} — {p['document']}" for p in d["involved_parties"]]
        lines += ["", "3. OPERAÇÕES"]
        lines += [f"- {o['occurred_on']} | {o['kind']} | {o.get('direction') or '-'} | R$ {o['amount']} | {o['channel']} | "
                  f"contrato {o.get('contract_id') or '-'} | contraparte {o.get('counterparty_name') or '-'} "
                  f"{o.get('counterparty_document') or ''}".rstrip() for o in d["operations"]]
        t = d["totals"]
        lines += [f"Entradas: R$ {t['amount_in']} | Saídas: R$ {t['amount_out']} | {t['count']} registros | {t['period_start']} a {t['period_end']}",
                  "", "4. SINAIS DE ALERTA"] + [f"- {s['rule']}: {s['summary']}" for s in d["signals"]]
        a = d["analysis"] or {}
        lines += ["", "5. ANÁLISE E ENQUADRAMENTO", f"Enquadramento: {a.get('legal_basis') or '—'}",
                  f"Descrição dos fatos: {a.get('facts_description') or '—'}",
                  f"Decisão em: {a.get('decided_at') or '—'} | Prazo de controle: {a.get('control_deadline') or '—'}"]
        s = d["submission"] or {}
        lines += ["", "6. ENVIO", f"Protocolo Siscoaf: {s.get('protocol') or '—'}", f"Enviado em: {s.get('submitted_at') or '—'}",
                  "", "CHECKLIST"] + [f"- {item}" for item in d["checklist"]] + ["", f"SHA-256 do rascunho: {d['sha256']}"]
        return PlainTextResponse("\n".join(lines), headers={
            "Content-Disposition": f'attachment; filename="comunicacao-{case_id}.txt"'})
