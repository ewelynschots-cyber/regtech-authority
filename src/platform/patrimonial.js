// Inteligência patrimonial: rede e cronologia declaradas, cada item com fonte, e revisão dos alertas.
let patCompany=null,patCatalog=null,patCurrent=null;
function resetPatrimonial(){patCompany=null;patCurrent=null;$('patrimonial').hidden=true;for(const id of ['patResult','patHistory','patDocuments'])$(id).replaceChildren();$('patForm').reset();}
async function openPatrimonialCompany(id){patCompany=id;$('patrimonial').hidden=false;$('patForm').hidden=currentUser?.role==='viewer';
  if(!patCatalog){patCatalog=await api('/patrimonial/catalog');const select=$('patPurpose');for(const [k,v] of Object.entries(patCatalog.purposes))select.append(new Option(v,k));}
  await Promise.all([loadPatHistory(),loadPatDocuments()]);}
async function loadPatDocuments(){const id=patCompany,docs=await api('/companies/'+id+'/documents?limit=100');if(patCompany!==id)return;const box=$('patDocuments');box.replaceChildren();
  if(!docs.length){box.append(node('p','Nenhum PDF nesta empresa. Envie comprovantes em Documentos para vinculá-los às fontes.','muted'));return;}
  box.append(dossierTable(['Documento','document_id para usar na fonte'],docs.map(d=>[d.filename,d.id])));}
async function loadPatHistory(){const id=patCompany,rows=await api('/companies/'+id+'/patrimonial?limit=20');if(patCompany!==id)return;const box=$('patHistory');box.replaceChildren();
  if(!rows.length){box.append(node('p','Nenhuma investigação registrada.','muted'));return;}
  for(const r of rows){const b=node('button',r.name+' · '+new Date(r.created_at).toLocaleString('pt-BR'),'secondary');b.onclick=()=>run(b,async()=>showPat(await api('/patrimonial/'+r.id)));box.append(b);}}
function patNetwork(){const raw=$('patNetwork').value.trim();if(!raw)throw Error('Informe fontes, entidades, vínculos e eventos em JSON.');let data;try{data=JSON.parse(raw);}catch{throw Error('O JSON da rede não é válido.');}
  if(!data||typeof data!=='object'||Array.isArray(data))throw Error('O JSON da rede deve ser um objeto com sources, nodes, edges e events.');return data;}
function showPat(data){patCurrent=data;const a=data.assessment,input=data.input,box=$('patResult'),c=patCatalog,labels=Object.fromEntries(input.nodes.map(n=>[n.id,n.label]));box.replaceChildren();
  box.append(node('p',a.status+' · '+a.summary.alert_count+' alerta(s)',a.alerts.length?'notice':'badge'));
  box.append(node('p',input.name+' · '+a.purpose_label+' · Fundamento: '+input.legal_basis+(input.case_reference?' · Caso '+input.case_reference:''),'muted'));
  box.append(node('h3','Fontes ('+a.summary.documented_sources+' de '+a.summary.source_count+' com documento anexado)'),dossierTable(['ID','Referência','Consultada em','Situação','SHA-256 do comprovante'],a.sources.map(s=>[s.id,s.reference,new Date(s.accessed_at).toLocaleString('pt-BR'),s.status==='document'?'Documento anexado: '+s.document.filename:'Declarada',s.document?.sha256])));
  box.append(node('h3','Entidades'),dossierTable(['ID','Tipo','Identificação','Fontes'],input.nodes.map(n=>[n.id,c.kinds[n.kind],(n.cnpj?n.label+' · '+n.cnpj:n.label),n.source_ids.join(', ')])));
  if(input.edges.length)box.append(node('h3','Vínculos'),dossierTable(['De','Relação','Para','Fontes'],input.edges.map(e=>[labels[e.from],c.relations[e.relation],labels[e.to],e.source_ids.join(', ')])));
  if(a.events.length)box.append(node('h3','Cronologia'),dossierTable(['Data','Evento','Entidade','Descrição','Fontes'],a.events.map(e=>[e.date.split('-').reverse().join('/'),c.event_kinds[e.kind],labels[e.entity_id],e.description,e.source_ids.join(', ')])));
  a.alerts.forEach((alert,i)=>box.append(patAlert(alert,data.alert_states[i],labels)));
  const limits=node('ul','','muted');for(const l of a.limitations)limits.append(node('li',l));box.append(node('h3','Limitações'),limits,node('small','SHA-256 da investigação: '+data.evidence_sha256));box.focus?.();}
function patAlert(alert,state,labels){const s=node('section','','row');s.append(node('h3','Alerta '+(state.alert_index+1)+' — '+labels[alert.entity_id]),node('p',alert.message),node('p','Autuação em '+alert.evidence.assessment.date.split('-').reverse().join('/')+' (fonte '+alert.evidence.assessment.source_ids.join(', ')+') · transferência em '+alert.evidence.transfer.date.split('-').reverse().join('/')+' (fonte '+alert.evidence.transfer.source_ids.join(', ')+')','muted'),node('p','Situação: '+patCatalog.review_status[state.status]+' · revisão '+state.revision,'badge'));
  for(const h of state.history)s.append(node('p',new Date(h.created_at).toLocaleString('pt-BR')+' · '+h.created_by+' · '+patCatalog.review_status[h.status]+': '+h.reason+(h.evidence_ref?' (evidência: '+h.evidence_ref+')':''),'muted'));
  if(currentUser?.role==='viewer')return s;
  const f=document.createElement('form'),prefix='pat-review-'+state.alert_index,status=document.createElement('select'),reason=document.createElement('textarea'),ref=document.createElement('input');
  status.id=prefix+'-status';for(const k of ['in_review','explained','confirmed'])status.append(new Option(patCatalog.review_status[k],k));reason.id=prefix+'-reason';reason.required=true;reason.minLength=10;reason.maxLength=2000;ref.id=prefix+'-ref';ref.maxLength=500;
  const l1=node('label','Encaminhamento'),l2=node('label','Justificativa (mínimo 10 caracteres)'),l3=node('label','Evidência consultada (fonte, documento, página)');l1.htmlFor=status.id;l2.htmlFor=reason.id;l3.htmlFor=ref.id;
  f.append(l1,status,l2,reason,l3,ref,node('button','Registrar revisão do alerta'));
  f.onsubmit=e=>{e.preventDefault();const b=f.querySelector('button');run(b,async()=>{const id=patCurrent.id;const data=await api('/patrimonial/'+id+'/alerts/'+state.alert_index+'/reviews','POST',{status:status.value,reason:reason.value,evidence_ref:ref.value,expected_revision:state.revision});if(patCurrent?.id===id)showPat(data);});};
  s.append(f);return s;}
$('patExample').onclick=()=>{const ex=patCatalog.example;$('patName').value=ex.name;$('patPurpose').value=ex.purpose;$('patBasis').value=ex.legal_basis;$('patCase').value=ex.case_reference;$('patNetwork').value=JSON.stringify({sources:ex.sources,nodes:ex.nodes,edges:ex.edges,events:ex.events},null,2);};
$('patForm').onsubmit=e=>{e.preventDefault();const b=$('patForm').querySelector('button[type=submit]');run(b,async()=>{const id=patCompany,net=patNetwork();
  const data=await api('/companies/'+id+'/patrimonial','POST',{name:$('patName').value,purpose:$('patPurpose').value,legal_basis:$('patBasis').value,case_reference:$('patCase').value,sources:net.sources,nodes:net.nodes,edges:net.edges||[],events:net.events||[]});
  if(patCompany!==id)return;showPat(data);await loadPatHistory();});};


$('patNetwork').before(node('p','Para cruzar a contratada e a beneficiária na triagem, informe o campo "cnpj" em cada entidade do tipo "company" na mesma rede. Use "partner" do sócio para a empresa e "owns" da empresa para o bem. Identifique cada bem uma única vez e cite as fontes.','muted'));
