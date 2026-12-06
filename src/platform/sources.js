// Fontes oficiais: PGFN (base aberta importada) e consulta assistida das fontes sem integração automática.
const SRC_STATUS={encontrado:'Consta registro',nada_consta:'Nada consta na consulta',parcial:'Consulta parcial',indisponivel:'Fonte indisponível ou acesso negado'};
let sourcesCompany=null,sourcesCatalog=null;
function resetSources(){sourcesCompany=null;$('sources').hidden=true;for(const id of ['pgfnBases','pgfnResult','pgfnHistory','scHistory'])$(id).replaceChildren();$('scForm').reset();}
function srcDate(v){return v?new Date(v).toLocaleString('pt-BR'):'—';}
function srcMoney(v){const n=Number(v);return Number.isFinite(n)?n.toLocaleString('pt-BR',{style:'currency',currency:'BRL'}):v;}
async function openSourcesCompany(id){sourcesCompany=id;$('sources').hidden=false;const readOnly=currentUser?.role==='viewer';$('pgfnLookup').hidden=readOnly;$('scForm').hidden=readOnly;
  if(!sourcesCatalog)sourcesCatalog=await api('/source-checks/sources');
  const select=$('scSource');if(!select.options.length)for(const s of sourcesCatalog.sources)select.append(new Option(s.name,s.key));showSourceAccess();
  await Promise.all([loadPgfnBases(),loadPgfnHistory(),loadSourceChecks(),loadScDocuments()]);}
function showSourceAccess(){const s=sourcesCatalog?.sources.find(x=>x.key===$('scSource').value),box=$('scAccess');box.replaceChildren();if(!s)return;const a=node('a','Abrir '+s.name+' (site oficial, nova aba)');a.href=s.url;a.target='_blank';a.rel='noopener noreferrer';box.append(node('p',s.access,'muted'),a);}
async function loadPgfnBases(){const data=await api('/pgfn/bases'),box=$('pgfnBases');box.replaceChildren();
  box.append(dossierTable(['Sistema','Trimestre','Importado em','Empresas na base'],data.systems.map(s=>[s.label,s.base?.quarter,s.base?srcDate(s.base.imported_at):'Não carregado',s.base?String(s.base.rows_company):null])));
  if(!data.systems.some(s=>s.base))box.append(node('p','Nenhuma base da PGFN foi carregada nesta instalação. O administrador do servidor importa os arquivos trimestrais com scripts/import_pgfn.py.','notice'));}
async function loadPgfnHistory(){const id=sourcesCompany,rows=await api('/companies/'+id+'/pgfn?limit=20');if(sourcesCompany!==id)return;const box=$('pgfnHistory');box.replaceChildren();
  if(!rows.length){box.append(node('p','Nenhuma consulta PGFN registrada.','muted'));return;}
  for(const r of rows){const b=node('button',srcDate(r.created_at)+' · '+(SRC_STATUS[r.status]||r.status),'secondary');b.onclick=()=>run(b,async()=>showPgfn(await api('/pgfn/'+r.id)));box.append(b);}}
function showPgfn(data){const r=data.result,box=$('pgfnResult');box.replaceChildren();
  box.append(node('p',(SRC_STATUS[data.status]||data.status)+' · consulta de '+srcDate(data.created_at)+' · CNPJ '+r.cnpj,data.status==='encontrado'?'notice':'badge'));
  if(r.records.length){box.append(node('h3','Inscrições ('+r.records.length+(r.truncated?'+':'')+')'));
    box.append(dossierTable(['Sistema','Inscrição','CNPJ','Situação','Receita','Valor consolidado','Ajuizada'],r.records.map(x=>[x.system,x.inscription,x.cnpj+(x.match==='raiz_cnpj'?' (filial/raiz)':''),x.situation,x.revenue,srcMoney(x.amount),x.judicial])));
    box.append(node('h3','Totais por tipo de situação'),dossierTable(['Tipo','Total'],Object.entries(r.totals_by_situation_type).map(([k,v])=>[k,srcMoney(v)])));}
  box.append(node('h3','Bases usadas'),dossierTable(['Sistema','Trimestre','SHA-256 do arquivo'],r.bases.map(b=>[b.label,b.quarter,b.file_sha256])));
  const limits=node('ul','','muted');for(const l of r.limitations)limits.append(node('li',l));box.append(node('h3','Limitações'),limits,node('small','SHA-256 do registro: '+data.evidence_sha256));}
async function loadScDocuments(){const id=sourcesCompany,docs=await api('/companies/'+id+'/documents?limit=100');if(sourcesCompany!==id)return;const select=$('scDocument');select.replaceChildren(new Option('Sem comprovante',''));for(const d of docs)select.append(new Option(d.filename+' · '+srcDate(d.created_at),d.id));}
async function loadSourceChecks(){const id=sourcesCompany,rows=await api('/companies/'+id+'/source-checks?limit=50');if(sourcesCompany!==id)return;const box=$('scHistory');box.replaceChildren();
  if(!rows.length){box.append(node('p','Nenhuma consulta assistida registrada.','muted'));return;}
  box.append(dossierTable(['Fonte','Resultado','Consultada em','Pesquisa','Resumo','Comprovante','Registrado por'],rows.map(r=>[r.source_name,r.result_label,srcDate(r.consulted_at),r.query,r.summary,r.document?r.document.filename:null,(r.created_by_email||r.created_by)+' · '+srcDate(r.created_at)])));}
$('scSource').onchange=showSourceAccess;
$('pgfnLookup').onclick=()=>run($('pgfnLookup'),async()=>{const id=sourcesCompany,data=await api('/companies/'+id+'/pgfn','POST');if(sourcesCompany!==id)return;showPgfn(data);await loadPgfnHistory();});
$('scForm').onsubmit=e=>{e.preventDefault();const b=$('scForm').querySelector('button');run(b,async()=>{const id=sourcesCompany,local=$('scConsultedAt').value;if(!local)throw Error('Informe data e hora da consulta.');
  const document_id=$('scDocument').value||null;await api('/companies/'+id+'/source-checks','POST',{source:$('scSource').value,result:$('scOutcome').value,consulted_at:new Date(local).toISOString(),query:$('scQuery').value,summary:$('scSummary').value,reference:$('scReference').value,document_id});
  if(sourcesCompany!==id)return;$('scForm').reset();showSourceAccess();message(document_id?'Consulta registrada com o SHA-256 do comprovante.':'Consulta registrada sem comprovante anexado.');await loadSourceChecks();});};
