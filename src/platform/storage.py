from sqlalchemy import LargeBinary, Column, Integer, MetaData, String, Table, Text, UniqueConstraint, create_engine
from sqlalchemy.pool import StaticPool

metadata = MetaData()
users = Table("pilot_users", metadata,
    Column("id", String, primary_key=True), Column("tenant_id", String, nullable=False),
    Column("organization", String, nullable=False), Column("email", String, unique=True, nullable=False),
    Column("salt", String, nullable=False), Column("password_hash", String, nullable=False),
    # Contas anteriores aos perfis eram as únicas da organização: passam a administradoras.
    Column("role", String, nullable=False, server_default="admin"),
    Column("active", Integer, nullable=False, server_default="1"))
sessions = Table("pilot_sessions", metadata,
    Column("token_hash", String, primary_key=True), Column("user_id", String, nullable=False),
    Column("expires_at", Integer, nullable=False))
companies = Table("pilot_companies", metadata,
    Column("id", String, primary_key=True), Column("tenant_id", String, nullable=False, index=True),
    Column("cnpj", String, nullable=False), Column("name", String, nullable=False),
    Column("created_at", String, nullable=False), UniqueConstraint("tenant_id", "cnpj"))
reports = Table("pilot_reports", metadata,
    Column("id", String, primary_key=True), Column("tenant_id", String, nullable=False, index=True),
    Column("company_id", String, nullable=False), Column("created_by", String, nullable=False),
    Column("created_at", String, nullable=False), Column("source", String, nullable=False),
    Column("source_url", String, nullable=False), Column("evidence_json", Text, nullable=False),
    Column("evidence_sha256", String, nullable=False), Column("assessment_json", Text, nullable=False))
reviews = Table("pilot_reviews", metadata,
    Column("id", String, primary_key=True), Column("report_id", String, nullable=False, index=True),
    Column("tenant_id", String, nullable=False), Column("user_id", String, nullable=False),
    Column("created_at", String, nullable=False), Column("decision", String, nullable=False),
    Column("rationale", Text, nullable=False))
events = Table("pilot_events", metadata,
    Column("id", String, primary_key=True), Column("tenant_id", String, nullable=False, index=True),
    Column("user_id", String, nullable=False), Column("created_at", String, nullable=False),
    Column("action", String, nullable=False), Column("subject_id", String, nullable=False))


dre_reports = Table("pilot_dre_reports", metadata,
    Column("id", String, primary_key=True), Column("tenant_id", String, nullable=False, index=True),
    Column("company_id", String, nullable=False, index=True), Column("created_by", String, nullable=False),
    Column("created_at", String, nullable=False), Column("input_json", Text, nullable=False),
    Column("evidence_sha256", String, nullable=False), Column("assessment_json", Text, nullable=False))
dre_reviews = Table("pilot_dre_reviews", metadata,
    Column("id", String, primary_key=True), Column("report_id", String, nullable=False, index=True),
    Column("tenant_id", String, nullable=False), Column("user_id", String, nullable=False),
    Column("created_at", String, nullable=False), Column("decision", String, nullable=False),
    Column("rationale", Text, nullable=False))


capital_reports = Table("pilot_capital_reports", metadata,
    Column("id", String, primary_key=True), Column("tenant_id", String, nullable=False, index=True),
    Column("company_id", String, nullable=False, index=True), Column("created_by", String, nullable=False),
    Column("created_at", String, nullable=False), Column("input_json", Text, nullable=False),
    Column("evidence_sha256", String, nullable=False), Column("assessment_json", Text, nullable=False))
capital_reviews = Table("pilot_capital_reviews", metadata,
    Column("id", String, primary_key=True), Column("report_id", String, nullable=False, index=True),
    Column("tenant_id", String, nullable=False), Column("user_id", String, nullable=False),
    Column("created_at", String, nullable=False), Column("decision", String, nullable=False),
    Column("rationale", Text, nullable=False))


documents = Table("pilot_documents", metadata,
    Column("id", String, primary_key=True), Column("tenant_id", String, nullable=False, index=True),
    Column("company_id", String, nullable=False, index=True), Column("created_by", String, nullable=False),
    Column("created_at", String, nullable=False), Column("filename", String, nullable=False),
    Column("size", Integer, nullable=False), Column("pages", Integer, nullable=False),
    Column("sha256", String, nullable=False), Column("content", LargeBinary, nullable=False))
document_reviews = Table("pilot_document_reviews", metadata,
    Column("id", String, primary_key=True), Column("document_id", String, nullable=False, index=True),
    Column("tenant_id", String, nullable=False), Column("user_id", String, nullable=False),
    Column("created_at", String, nullable=False), Column("decision", String, nullable=False),
    Column("rationale", Text, nullable=False), Column("page", Integer))


document_extractions = Table("pilot_document_extractions", metadata,
    Column("id", String, primary_key=True), Column("tenant_id", String, nullable=False, index=True),
    Column("document_id", String, nullable=False, index=True), Column("created_by", String, nullable=False),
    Column("created_at", String, nullable=False), Column("document_sha256", String, nullable=False),
    Column("result_json", Text, nullable=False))


def make_engine(url):
    options = {}
    if url.startswith("postgres://"):  # formato usado por alguns provedores; o SQLAlchemy exige postgresql://
        url = "postgresql://" + url[len("postgres://"):]
    if url.startswith("postgresql"):
        options["pool_pre_ping"] = True
    if url.startswith("sqlite"):
        options["connect_args"] = {"check_same_thread": False}
        if url in ("sqlite://", "sqlite:///:memory:"):
            options["poolclass"] = StaticPool
    return create_engine(url, **options)

# Versões acrescentadas; relatórios congelam entradas e evidências da análise.
diligence_profiles = Table('pilot_diligence_profiles', metadata,
    Column('id', String, primary_key=True), Column('tenant_id', String, nullable=False, index=True),
    Column('company_id', String, nullable=False, index=True), Column('created_by', String, nullable=False),
    Column('created_at', String, nullable=False), Column('input_json', Text, nullable=False),
    Column('evidence_sha256', String, nullable=False))
pep_sources = Table('pilot_pep_sources', metadata,
    Column('id', String, primary_key=True), Column('tenant_id', String, nullable=False, index=True),
    Column('created_by', String, nullable=False), Column('created_at', String, nullable=False),
    Column('metadata_json', Text, nullable=False), Column('original_csv', Text, nullable=False),
    Column('rows_json', Text, nullable=False), Column('sha256', String, nullable=False))
diligence_reports = Table('pilot_diligence_reports', metadata,
    Column('id', String, primary_key=True), Column('tenant_id', String, nullable=False, index=True),
    Column('company_id', String, nullable=False, index=True), Column('created_by', String, nullable=False),
    Column('created_at', String, nullable=False), Column('input_json', Text, nullable=False),
    Column('evidence_sha256', String, nullable=False), Column('assessment_json', Text, nullable=False))
diligence_reviews = Table('pilot_diligence_reviews', metadata,
    Column('id', String, primary_key=True), Column('tenant_id', String, nullable=False, index=True),
    Column('report_id', String, nullable=False, index=True), Column('user_id', String, nullable=False),
    Column('created_at', String, nullable=False), Column('input_json', Text, nullable=False))

antifraud_reports = Table('pilot_antifraud_reports', metadata,
    Column('id', String, primary_key=True), Column('tenant_id', String, nullable=False, index=True),
    Column('company_id', String, nullable=False, index=True), Column('created_by', String, nullable=False),
    Column('created_at', String, nullable=False), Column('input_json', Text, nullable=False),
    Column('assessment_json', Text, nullable=False), Column('evidence_sha256', String, nullable=False))
antifraud_reviews = Table('pilot_antifraud_reviews', metadata,
    Column('id', String, primary_key=True), Column('tenant_id', String, nullable=False, index=True),
    Column('report_id', String, nullable=False, index=True), Column('user_id', String, nullable=False),
    Column('created_at', String, nullable=False), Column('input_json', Text, nullable=False))

# Histórico acrescentado por sinal. A revisão ordena eventos mesmo com timestamps iguais.
antifraud_finding_events = Table('pilot_antifraud_finding_events', metadata,
    Column('id', String, primary_key=True), Column('tenant_id', String, nullable=False, index=True),
    Column('report_id', String, nullable=False, index=True), Column('finding_index', Integer, nullable=False),
    Column('revision', Integer, nullable=False), Column('user_id', String, nullable=False),
    Column('created_at', String, nullable=False), Column('input_json', Text, nullable=False),
    Column('evidence_sha256', String, nullable=False),
    UniqueConstraint('report_id', 'finding_index', 'revision'))

financial_reports = Table('pilot_financial_reports', metadata,
    Column('id', String, primary_key=True), Column('tenant_id', String, nullable=False, index=True),
    Column('company_id', String, nullable=False, index=True), Column('kind', String, nullable=False),
    Column('created_by', String, nullable=False), Column('created_at', String, nullable=False),
    Column('input_json', Text, nullable=False), Column('assessment_json', Text, nullable=False),
    Column('evidence_sha256', String, nullable=False))
financial_reviews = Table('pilot_financial_reviews', metadata,
    Column('id', String, primary_key=True), Column('tenant_id', String, nullable=False, index=True),
    Column('report_id', String, nullable=False, index=True), Column('user_id', String, nullable=False),
    Column('created_at', String, nullable=False), Column('input_json', Text, nullable=False),
    Column('evidence_sha256', String, nullable=False))

financial_public_sources = Table('pilot_financial_public_sources', metadata,
    Column('id', String, primary_key=True), Column('tenant_id', String, nullable=False, index=True),
    Column('company_id', String, nullable=False, index=True), Column('kind', String, nullable=False),
    Column('created_by', String, nullable=False), Column('created_at', String, nullable=False),
    Column('input_json', Text, nullable=False), Column('evidence_sha256', String, nullable=False))

financial_finding_events = Table('pilot_financial_finding_events', metadata,
    Column('id', String, primary_key=True), Column('tenant_id', String, nullable=False, index=True),
    Column('report_id', String, nullable=False, index=True), Column('finding_index', Integer, nullable=False),
    Column('revision', Integer, nullable=False), Column('user_id', String, nullable=False),
    Column('created_at', String, nullable=False), Column('input_json', Text, nullable=False),
    Column('evidence_sha256', String, nullable=False),
    UniqueConstraint('report_id', 'finding_index', 'revision'))

# PLD/FT: perfil da pessoa obrigada, carteira, operações, listas, alertas e casos.
# Versões e eventos são acrescentados; `status` em alertas/casos guarda apenas a situação atual.
aml_org_profiles = Table('pilot_aml_org_profiles', metadata,
    Column('id', String, primary_key=True), Column('tenant_id', String, nullable=False, index=True),
    Column('created_by', String, nullable=False), Column('created_at', String, nullable=False),
    Column('input_json', Text, nullable=False), Column('evidence_sha256', String, nullable=False))
aml_settings = Table('pilot_aml_settings', metadata,
    Column('id', String, primary_key=True), Column('tenant_id', String, nullable=False, index=True),
    Column('created_by', String, nullable=False), Column('created_at', String, nullable=False),
    Column('input_json', Text, nullable=False))
aml_api_keys = Table('pilot_aml_api_keys', metadata,
    Column('id', String, primary_key=True), Column('tenant_id', String, nullable=False, index=True),
    Column('name', String, nullable=False), Column('key_hash', String, nullable=False, unique=True),
    Column('prefix', String, nullable=False), Column('created_by', String, nullable=False),
    Column('created_at', String, nullable=False), Column('revoked_at', String))
aml_batches = Table('pilot_aml_batches', metadata,
    Column('id', String, primary_key=True), Column('tenant_id', String, nullable=False, index=True),
    Column('created_by', String, nullable=False), Column('created_at', String, nullable=False),
    Column('kind', String, nullable=False), Column('channel', String, nullable=False),
    Column('sha256', String, nullable=False), Column('summary_json', Text, nullable=False))
aml_client_versions = Table('pilot_aml_client_versions', metadata,
    Column('id', String, primary_key=True), Column('tenant_id', String, nullable=False, index=True),
    Column('external_id', String, nullable=False, index=True), Column('version', Integer, nullable=False),
    Column('batch_id', String, nullable=False), Column('created_at', String, nullable=False),
    Column('input_json', Text, nullable=False), Column('evidence_sha256', String, nullable=False),
    UniqueConstraint('tenant_id', 'external_id', 'version'))
aml_operations = Table('pilot_aml_operations', metadata,
    Column('id', String, primary_key=True), Column('tenant_id', String, nullable=False, index=True),
    Column('external_id', String, nullable=False), Column('client_external_id', String, nullable=False, index=True),
    Column('batch_id', String, nullable=False), Column('created_at', String, nullable=False),
    Column('occurred_on', String, nullable=False), Column('input_json', Text, nullable=False),
    Column('evidence_sha256', String, nullable=False), UniqueConstraint('tenant_id', 'external_id'))
aml_lists = Table('pilot_aml_lists', metadata,
    Column('id', String, primary_key=True), Column('tenant_id', String, nullable=False, index=True),
    Column('created_by', String, nullable=False), Column('created_at', String, nullable=False),
    Column('metadata_json', Text, nullable=False), Column('original_csv', Text, nullable=False),
    Column('rows_json', Text, nullable=False), Column('sha256', String, nullable=False))
aml_alerts = Table('pilot_aml_alerts', metadata,
    Column('id', String, primary_key=True), Column('tenant_id', String, nullable=False, index=True),
    Column('client_external_id', String, nullable=False, index=True), Column('rule', String, nullable=False),
    Column('created_at', String, nullable=False), Column('dedupe_key', String, nullable=False),
    Column('status', String, nullable=False), Column('case_id', String),
    Column('evidence_json', Text, nullable=False), Column('evidence_sha256', String, nullable=False),
    UniqueConstraint('tenant_id', 'dedupe_key'))
aml_alert_events = Table('pilot_aml_alert_events', metadata,
    Column('id', String, primary_key=True), Column('tenant_id', String, nullable=False, index=True),
    Column('alert_id', String, nullable=False, index=True), Column('user_id', String, nullable=False),
    Column('created_at', String, nullable=False), Column('input_json', Text, nullable=False))
aml_cases = Table('pilot_aml_cases', metadata,
    Column('id', String, primary_key=True), Column('tenant_id', String, nullable=False, index=True),
    Column('client_external_id', String, nullable=False, index=True), Column('title', String, nullable=False),
    Column('created_by', String, nullable=False), Column('created_at', String, nullable=False),
    Column('status', String, nullable=False))
aml_case_events = Table('pilot_aml_case_events', metadata,
    Column('id', String, primary_key=True), Column('tenant_id', String, nullable=False, index=True),
    Column('case_id', String, nullable=False, index=True), Column('user_id', String, nullable=False),
    Column('created_at', String, nullable=False), Column('action', String, nullable=False),
    Column('input_json', Text, nullable=False), Column('evidence_sha256', String, nullable=False))

# Direitos creditórios e processos públicos. Relatórios congelam entradas, consultas
# vinculadas e resultado; revisões de alertas formam uma cadeia de hashes.
credit_reports = Table('pilot_credit_reports', metadata,
    Column('id', String, primary_key=True), Column('tenant_id', String, nullable=False, index=True),
    Column('company_id', String, nullable=False, index=True), Column('created_by', String, nullable=False),
    Column('created_at', String, nullable=False), Column('name', String, nullable=False),
    Column('input_json', Text, nullable=False), Column('assessment_json', Text, nullable=False),
    Column('evidence_sha256', String, nullable=False))
credit_alert_events = Table('pilot_credit_alert_events', metadata,
    Column('id', String, primary_key=True), Column('tenant_id', String, nullable=False, index=True),
    Column('report_id', String, nullable=False, index=True), Column('revision', Integer, nullable=False),
    Column('user_id', String, nullable=False), Column('created_at', String, nullable=False),
    Column('input_json', Text, nullable=False), Column('evidence_sha256', String, nullable=False),
    UniqueConstraint('report_id', 'revision'))
process_lookups = Table('pilot_process_lookups', metadata,
    Column('id', String, primary_key=True), Column('tenant_id', String, nullable=False, index=True),
    Column('company_id', String, nullable=False, index=True), Column('process_number', String, nullable=False, index=True),
    Column('origin', String, nullable=False), Column('created_by', String, nullable=False),
    Column('created_at', String, nullable=False), Column('status', String, nullable=False),
    Column('input_json', Text, nullable=False), Column('evidence_sha256', String, nullable=False))
process_monitors = Table('pilot_process_monitors', metadata,
    Column('id', String, primary_key=True), Column('tenant_id', String, nullable=False, index=True),
    Column('company_id', String, nullable=False, index=True), Column('process_number', String, nullable=False),
    Column('enabled', Integer, nullable=False), Column('next_check', String, nullable=False, index=True),
    Column('last_lookup_id', String), Column('created_by', String, nullable=False),
    Column('created_at', String, nullable=False),
    UniqueConstraint('tenant_id', 'company_id', 'process_number'))


ROLES = ("admin", "analyst", "viewer")


factors = Table("pilot_mfa", metadata,
    Column("user_id", String, primary_key=True),
    Column("secret", Text, nullable=False),
    Column("ticket", String, nullable=False),
    Column("expires", Integer, nullable=False),
    Column("last_step", Integer, nullable=False),
    Column("recovery", String))
