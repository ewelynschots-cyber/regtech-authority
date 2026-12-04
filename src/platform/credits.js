/* Direitos creditórios e processos públicos (DataJud): consulta, reconsulta, análise e revisão de alertas. */
let creditGeneration=0,crSerial=0;
const crState={offset:0,lookup:null,view:0};
const crLookupLabels={found:'Metadados públicos localizados',not_found:'Sem correspondência na base consultada',unavailable:'Consulta pendente / fonte indisponível'};
const crErrors={not_configured:'Conexão com o DataJud ainda não configurada no servidor.',unsupported_court:'Tribunal ainda não atendido por esta integração.',access_rejected:'A fonte recusou a credencial ou o acesso.',rate_limited:'A fonte limitou temporariamente as consultas.',timeout:'A fonte não respondeu no prazo.',connection_error:'Não foi possível conectar à fonte.',invalid_response:'Resposta da fonte não pôde ser validada.',partial_response:'Resposta parcial; a conferência continua pendente.',upstream_http_error:'A fonte retornou um erro temporário.'};
const crComparison={first:'Primeira consulta conclusiva deste processo',unchanged:'Sem mudança nos metadados públicos desde a consulta anterior',changed:'Metadados públicos mudaram desde a consulta anterior',not_compared:'Não comparada: consulta sem resultado conclusivo'};
const crAlertStatus={open:'Aberto',in_review:'Em análise',resolved:'Resolvido',dismissed:'Descartado'};
const crKinds={precatorio:'Precatório',judicial:'Outro crédito judicial',contractual:'Crédito contratual'};
const crOptional=['document_ref','document_amount','process_number','court','precatorio_number','nature','final_judgment_ref','requisition_ref','payment_order_ref','holder_check_ref','paid_amount','reserved_amount','encumbrance_ref','dispute_ref'];

function crBrl(value){return value===null||value===undefined?'Pendente':Number(value).toLocaleString('pt-BR',{style:'currency',currency:'BRL'});}
function crDigits(value){return String(value||'').replace(/[.\-\s]/g,'');}
function crTable(parent,headers,rows){
 if(!rows.length)return;const t=document.createElement('table'),head=document.createElement('tr');
 for(const h of headers){const th=node('th',h);th.scope='col';head.append(th);}t.append(head);
 for(const r of rows){const tr=document.createElement('tr');for(const v of r)tr.append(node('td',v===null||v===undefined||v===''?'—':String(v)));t.append(tr);}
 const wrap=node('div','','table-wrap');wrap.append(t);parent.append(wrap);
}
function crField(parent,label,{type='text',value='',options=null,required=false,hint=''}={}){
 const id='cr-'+(++crSerial),e=ddInput(parent,id,label,value,options,type);e.required=required;
 // Sem valor inicial válido, a lista começa na primeira opção (e não vazia).
 if(options&&!Object.hasOwn(options,String(value)))e.selectedIndex=0;
 if(type==='number'){e.step='.01';e.min='0';}
 if(hint)parent.append(node('small',hint,'muted'));return e;
}
async function crDownload(path,filename){
 const r=await fetch('/api'+path,{headers:{Authorization:'Bearer '+token}});
 if(!r.ok){let b={};try{b=await r.json();}catch{}throw Error(b.detail||'Arquivo indisponível.');}
 const url=URL.createObjectURL(await r.blob()),a=document.createElement('a');a.href=url;a.download=filename;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
}
function resetCredits(){creditGeneration++;crState.offset=0;crState.lookup=null;const root=$('credits');if(root){root.replaceChildren();root.hidden=true;}}

function crRenderLookup(target,entry){
 target.replaceChildren();const p=entry.lookup;
 target.append(node('p',crLookupLabels[p.status]+' · consulta em '+new Date(p.checked_at).toLocaleString('pt-BR')+(entry.cache_used?' · resultado reaproveitado (menos de 15 minutos)':'')));
 if(p.error_code)target.append(node('p',crErrors[p.error_code]||'Conferência pendente.','notice'));
 target.append(node('p','Processo '+p.process.formatted+' · tribunal pela numeração CNJ: '+(p.process.court||'não suportado')));
 const c=entry.comparison;target.append(node('p',crComparison[c.result]+(c.result==='changed'?': '+c.new_movement_count+' movimentação(ões) nova(s).':'.')));
 crTable(target,['Tribunal','Grau','Classe','Órgão julgador','Atualização na fonte'],p.records.map(r=>[r.tribunal,r.grau,r.classe?.nome,r.orgaoJulgador?.nome,r.dataHoraUltimaAtualizacao]));
 for(const r of p.records){const moves=[...(r.movimentos||[])].sort((a,b)=>String(b.dataHora||'').localeCompare(String(a.dataHora||'')));
  if(moves.length){target.append(node('h4','Movimentações públicas · '+(r.grau||'')));crTable(target,['Data','Movimentação'],moves.slice(0,20).map(m=>[m.dataHora,m.nome]));if(moves.length>20)target.append(node('small','Mostrando as 20 mais recentes; a evidência preserva todas.','muted'));}}
 target.append(node('p','A consulta pública não confirma credor, titularidade, saldo, cessões ou pagamento.','muted'));
 target.append(node('small','Consulta '+entry.id+' · SHA-256 '+entry.evidence_sha256));
}

async function crLoadMonitors(target,companyId,generation){
 const rows=await api('/companies/'+companyId+'/processes/monitors');if(selectedCompany?.id!==companyId||generation!==creditGeneration)return;
 target.replaceChildren();if(!rows.length){target.append(node('p','Nenhum processo com reconsulta.','muted'));return;}
 crTable(target,['Processo','Reconsulta','Próxima execução','Última consulta','Resultado'],rows.map(m=>[m.process_number,m.enabled?'Ativa':'Parada',new Date(m.next_check).toLocaleString('pt-BR'),
  m.last?(m.last.integrity===false?'Falha de integridade':(crLookupLabels[m.last.status]+(m.last.error_code?' ('+(crErrors[m.last.error_code]||m.last.error_code)+')':''))):'Aguardando primeira execução',
  m.last?.comparison?crComparison[m.last.comparison.result]+(m.last.comparison.result==='changed'?' · '+m.last.comparison.new_movement_count+' nova(s)':''):'—']));
}

function crRows(parent,title,fields){
 const list=node('div',''),add=node('button','Adicionar '+title,'secondary');add.type='button';parent.append(list,add);
 const append=(values={})=>{const box=node('fieldset','','row');box.append(node('legend',title));const inputs={};
  for(const [key,label,type,required] of fields){inputs[key]=crField(box,label,{type,value:values[key]??'',required});if(key==='months_to_receipt'){inputs[key].step='1';inputs[key].min='1';inputs[key].max='600';}}
  const remove=node('button','Remover','secondary');remove.type='button';remove.onclick=()=>box.remove();box.append(remove);box.read=()=>Object.fromEntries(Object.entries(inputs).filter(([k,e])=>e.value!==''||fields.find(f=>f[0]===k)[3]).map(([k,e])=>[k,k==='months_to_receipt'?Number(e.value):e.value]));list.append(box);};
 add.onclick=()=>append();return {read:()=>[...list.children].map(b=>b.read()),set:rows=>{list.replaceChildren();rows.forEach(append);}};
}

async function openCreditsCompany(companyId){
 const generation=creditGeneration,root=$('credits');root.replaceChildren();root.hidden=false;
 root.append(node('h2','Direitos creditórios e processos'));
 root.append(node('p','Precatórios, créditos judiciais e contratuais: documentos, cadeia de cessões e cenários informados pelo analista, com consulta aos metadados públicos do DataJud. Não certifica titularidade, saldo ou exigibilidade.','muted'));

 // Consulta e reconsulta processual
 const lookupBox=node('section','','row');lookupBox.append(node('h3','Consulta processual pública (DataJud)'));root.append(lookupBox);
 const processInput=crField(lookupBox,'Número CNJ do processo',{hint:'20 dígitos, com ou sem pontuação. Ao consultar, o número é enviado à API pública do CNJ.'});
 const lookupButton=node('button','Consultar metadados públicos','secondary');lookupButton.type='button';
 const enable=node('button','Ativar reconsulta diária','secondary');enable.type='button';
 const disable=node('button','Parar reconsulta','secondary');disable.type='button';
 const lookupResult=node('div','');lookupResult.setAttribute('aria-live','polite');
 const monitorList=node('div','');lookupBox.append(lookupButton,enable,disable,lookupResult,node('h4','Processos em reconsulta'),monitorList);
 lookupBox.append(node('small','A reconsulta roda pelo agendador do servidor: 24 h após resultado conclusivo, 1 h após falha. Cada execução é preservada e comparada com a anterior.','muted'));
 lookupButton.onclick=()=>run(lookupButton,async()=>{const entry=await api('/companies/'+companyId+'/processes/lookups','POST',{process_number:processInput.value});if(generation!==creditGeneration)return;crState.lookup=entry;crRenderLookup(lookupResult,entry);if(!form.elements.process_number.value)form.elements.process_number.value=entry.process_number;if(!form.elements.court.value&&entry.lookup.process.court)form.elements.court.value=entry.lookup.process.court;message('Consulta processual preservada com fonte, data e hash.');});
 for(const [button,enabled] of [[enable,true],[disable,false]])button.onclick=()=>run(button,async()=>{await api('/companies/'+companyId+'/processes/monitors','POST',{process_number:processInput.value,enabled});await crLoadMonitors(monitorList,companyId,generation);message(enabled?'Reconsulta registrada; a execução depende do agendador do servidor.':'Reconsulta parada.');});
 processInput.oninput=()=>{crState.lookup=null;lookupResult.replaceChildren();};

 // Formulário da análise
 const form=document.createElement('form');form.append(node('h3','Nova análise de crédito'));root.append(form);
 const example=node('button','Preencher com exemplo fictício','secondary');example.type='button';form.append(example);
 const general={name:crField(form,'Nome da análise',{required:true}),as_of:crField(form,'Data-base',{type:'date',required:true}),source_ref:crField(form,'Origem das informações',{required:true,hint:'Ex.: documentos recebidos em 10/06.'})};
 const linked=crField(form,'Análise de lastro/FIDC desta empresa (opcional)',{options:{'':'Sem vínculo'}});
 const kind=crField(form,'Tipo de crédito',{options:crKinds});
 const required={credit_id:'Identificador do crédito',debtor_ref:'Ente devedor / devedor',original_holder_ref:'Credor originário',declared_holder_ref:'Titular declarado em análise'};
 const fields={};for(const [k,label] of Object.entries(required))fields[k]=crField(form,label,{required:true});
 fields.face_amount=crField(form,'Valor nominal do crédito (R$)',{type:'number',required:true});
 const checks=document.createElement('details');checks.open=true;checks.append(node('summary','Documentos, valores e situação'));form.append(checks);
 checks.append(node('p','Deixe em branco o que não foi conferido. Valores desconhecidos não são tratados como zero.','muted'));
 const optionalLabels={document_ref:'Documento de origem',document_amount:'Valor do suporte documental (R$)',process_number:'Número do processo',court:'Tribunal (ex.: TJSP, TRF1)',precatorio_number:'Número do precatório',nature:'Natureza (ex.: alimentar ou comum)',final_judgment_ref:'Referência do trânsito em julgado',requisition_ref:'Referência do requisitório',payment_order_ref:'Fonte da posição/lista de pagamento',holder_check_ref:'Evidência da conferência de titularidade',paid_amount:'Pagamentos conferidos (R$)',reserved_amount:'Reservas/deduções adicionais (R$)',encumbrance_ref:'Fonte da conferência de ônus',dispute_ref:'Fonte da conferência de disputas'};
 for(const k of crOptional){fields[k]=crField(checks,optionalLabels[k],{type:k.endsWith('_amount')?'number':'text'});fields[k].name=k;}
 const confirm={'':'Pendente',true:'Confirmada na documentação examinada',false:'Não confirmada'};
 fields.claim_confirmed=crField(checks,'Existência do crédito',{options:confirm});fields.holder_confirmed=crField(checks,'Titularidade',{options:confirm});
 const status3={unknown:'Pendente de conferência',none:'Não identificados na conferência',present:'Informados'};
 fields.encumbrance_status=crField(checks,'Ônus / penhoras / restrições',{options:status3});fields.dispute_status=crField(checks,'Disputas',{options:status3});
 const chainBox=document.createElement('details');chainBox.append(node('summary','Cadeia de cessões (em ordem de data)'));form.append(chainBox);
 const assignments=crRows(chainBox,'cessão',[['assignment_id','Identificador da cessão','text',true],['date','Data da cessão','date',true],['transferor_ref','Cedente','text',true],['transferee_ref','Cessionário','text',true],['face_amount','Valor nominal transferido (R$)','number',true],['instrument_ref','Instrumento de cessão','text',false],['court_notification_ref','Comunicação ao tribunal','text',false],['debtor_notification_ref','Comunicação ao devedor','text',false]]);
 const ecoBox=document.createElement('details');ecoBox.append(node('summary','Cenários econômicos (opcional)'));form.append(ecoBox);
 const useEco=crField(ecoBox,'Incluir simulação',{options:{no:'Não',yes:'Sim'}});
 const eco={acquired_face_amount:crField(ecoBox,'Valor nominal da parcela adquirida (R$)',{type:'number'}),purchase_price:crField(ecoBox,'Preço pago pela parcela (R$)',{type:'number'}),upfront_costs:crField(ecoBox,'Custos iniciais (R$)',{type:'number',value:'0'})};
 const scenarios=crRows(ecoBox,'cenário',[['name','Nome do cenário','text',true],['months_to_receipt','Meses até o recebimento hipotético','number',true],['expected_gross_amount','Recebimento bruto (R$)','number',true],['receipt_costs','Custos no recebimento (R$)','number',true],['taxes','Tributos estimados (R$)','number',true],['discount_rate_annual_percent','Taxa anual de desconto (%) · opcional','number',false]]);
 ecoBox.append(node('small','As premissas são do analista; o prazo não é previsão de pagamento.','muted'));
 const submit=node('button','Conferir e registrar análise');form.append(submit);

 const read=()=>{
  const credit={kind:kind.value,assignments:assignments.read()};
  for(const k of [...Object.keys(required),'face_amount','encumbrance_status','dispute_status'])credit[k]=fields[k].value;
  for(const k of crOptional)if(fields[k].value!=='')credit[k]=fields[k].value;
  for(const k of ['claim_confirmed','holder_confirmed'])credit[k]=fields[k].value===''?null:fields[k].value==='true';
  if(useEco.value==='yes')credit.economic={...Object.fromEntries(Object.entries(eco).map(([k,e])=>[k,e.value])),scenarios:scenarios.read()};
  const payload={name:general.name.value,as_of:general.as_of.value,source_ref:general.source_ref.value,credits:[credit]};
  if(linked.value)payload.linked_fidc_analysis_id=linked.value;
  if(crState.lookup&&crState.lookup.process_number===crDigits(credit.process_number))payload.process_lookup_ids=[crState.lookup.id];
  return payload;
 };
 example.onclick=()=>run(example,async()=>{
  const r=await fetch('/credits-example.json');if(!r.ok)throw Error('Exemplo indisponível.');const p=await r.json(),c=p.credits[0];
  for(const k of ['name','as_of','source_ref'])general[k].value=p[k];kind.value=c.kind;
  for(const [k,e] of Object.entries(fields))e.value=c[k]===null||c[k]===undefined?'':String(c[k]);
  assignments.set(c.assignments||[]);if(c.economic){useEco.value='yes';for(const k of Object.keys(eco))eco[k].value=c.economic[k];scenarios.set(c.economic.scenarios);}
  message('Exemplo fictício carregado. Revise e registre a análise.');
 });
 form.onsubmit=e=>{e.preventDefault();run(submit,async()=>{const r=await api('/companies/'+companyId+'/credits','POST',read());if(generation!==creditGeneration)return;crState.offset=0;await crHistory(companyId,generation);crShow(r);message('Análise de créditos preservada. Revise os alertas.');});};

 // Importação JSON
 const importBox=document.createElement('details');importBox.append(node('summary','Importar carteira de créditos (JSON)'));root.append(importBox);
 importBox.append(node('p','Um ou vários créditos, na estrutura do exemplo fictício. Até 2 MB, UTF-8. O hash do arquivo fica preservado.','muted'));
 const exampleLink=node('a','Baixar exemplo fictício JSON');exampleLink.href='/credits-example.json';exampleLink.download='creditos-exemplo.json';importBox.append(exampleLink);
 const file=document.createElement('input');file.type='file';file.accept='.json,application/json';file.id='cr-import-'+(++crSerial);const fileLabel=node('label','Arquivo JSON');fileLabel.htmlFor=file.id;importBox.append(fileLabel,file);
 file.onchange=()=>run(file,async()=>{if(!file.files.length)return;const f=file.files[0];if(f.size>2000000)throw Error('Arquivo excede 2 MB.');
  const content=new TextDecoder('utf-8',{fatal:true}).decode(await f.arrayBuffer());const r=await api('/companies/'+companyId+'/credits/import','POST',{filename:f.name,content});file.value='';
  if(generation!==creditGeneration)return;crState.offset=0;await crHistory(companyId,generation);crShow(r);message('Carteira importada e analisada.');});

 const history=node('div','');history.id='creditHistory';const older=node('button','Carregar análises anteriores','secondary');older.type='button';
 const report=node('section','','card');report.id='creditReport';report.hidden=true;root.append(node('h3','Histórico de análises de créditos'),history,older,report);
 older.onclick=()=>run(older,async()=>{crState.offset+=10;await crHistory(companyId,generation,true);});

 const backing=await api('/companies/'+companyId+'/financial/backing?limit=50');if(generation!==creditGeneration)return;
 for(const b of backing)linked.append(new Option('Lastro/FIDC · '+new Date(b.created_at).toLocaleString('pt-BR'),b.id));
 await crLoadMonitors(monitorList,companyId,generation);await crHistory(companyId,generation);
}

async function crHistory(companyId,generation,append=false){
 const rows=await api('/companies/'+companyId+'/credits?offset='+crState.offset+'&limit=10');if(selectedCompany?.id!==companyId||generation!==creditGeneration)return;
 const target=$('creditHistory');if(!append)target.replaceChildren();
 if(!rows.length&&!append)target.append(node('p','Nenhuma análise de créditos.','muted'));
 for(const r of rows){const row=node('div','','row');row.append(node('strong',r.name),node('p',new Date(r.created_at).toLocaleString('pt-BR')+' · '+r.summary.credit_count+' crédito(s) · '+r.summary.alert_count+' alerta(s)','muted'));const b=node('button','Abrir análise','secondary');b.onclick=()=>run(b,async()=>{const d=await api('/credits/'+r.id);if(generation===creditGeneration)crShow(d);});row.append(b);target.append(row);}
 $('creditHistory').nextSibling.hidden=rows.length<10;
}

function crShow(r){
 const root=$('creditReport'),a=r.assessment,view=++crState.view;root.replaceChildren();root.hidden=false;
 root.append(node('h3','Análise de créditos · '+r.name),node('p','Data-base '+a.as_of+' · '+a.summary.credit_count+' crédito(s) · total nominal declarado '+crBrl(a.summary.declared_face_total)+' · '+a.summary.alert_count+' alerta(s)'));
 root.append(node('p',a.method,'muted'));
 if(r.input.linked_backing_report)root.append(node('p','Análise de lastro/FIDC vinculada: '+r.input.linked_backing_report.id));
 for(const q of a.process_queries||[]){root.append(node('h4','Consulta DataJud vinculada · '+q.payload.process.formatted));root.append(node('p',crLookupLabels[q.payload.status]+' · '+new Date(q.payload.checked_at).toLocaleString('pt-BR')));}
 for(const c of a.credits){
  root.append(node('h4',c.credit_id+' · '+crKinds[c.kind]));
  crTable(root,['Devedor','Titular declarado','Processo / tribunal','Precatório'],[[c.debtor_ref,c.declared_holder_ref,[c.process_number,c.court].filter(Boolean).join(' / '),c.precatorio_number]]);
  crTable(root,['Valor nominal','Pagamentos','Reservas','Referência após deduções'],[[crBrl(c.face_amount),crBrl(c.paid_amount),crBrl(c.reserved_amount),c.reference_after_deductions===null?'Inconclusiva':crBrl(c.reference_after_deductions)]]);
  const chain=c.assignment_chain;root.append(node('p',chain.arithmetic_consistent?'Cadeia nominal aritmeticamente consistente com os dados informados.':'Cadeia nominal inconclusiva: participação final não inferida.'));
  crTable(root,['Cessão','Data','Cedente → cessionário','Valor nominal','Aplicada'],chain.events.map(e=>[e.assignment_id,e.date,e.transferor_ref+' → '+e.transferee_ref,crBrl(e.face_amount),e.applied_to_nominal_ledger?'Sim':'Não']));
  crTable(root,['Titular na reconstrução nominal','Participação nominal'],chain.nominal_holdings.map(h=>[h.holder_ref,crBrl(h.face_amount)]));
  if(c.economic){const e=c.economic;root.append(node('p','Parcela '+crBrl(e.acquired_face_amount)+' · preço '+crBrl(e.purchase_price)+' · deságio '+e.purchase_discount_percent+'% · investimento '+crBrl(e.total_initial_investment)));
   crTable(root,['Cenário','Meses','Recebimento líquido','Resultado','Retorno total (%)','Anualizado (%)','VPL'],e.scenarios.map(s=>[s.name,s.months_to_receipt,crBrl(s.net_receipt),crBrl(s.profit_or_loss),s.total_return_percent,s.annualized_return_percent,s.net_present_value===null?'Não calculado':crBrl(s.net_present_value)]));}
 }
 root.append(node('h4','Alertas e diligências'));
 crTable(root,['Alerta','Situação','Descrição','Linha'],a.alerts.map(x=>[x.id,crAlertStatus[x.status],x.message,x.row]));
 if(a.alerts.length){
  const form=document.createElement('form');form.append(node('h4','Revisar um alerta'));
  const alert=crField(form,'Alerta',{options:Object.fromEntries(a.alerts.map(x=>[x.id,x.id+' · '+x.message]))}),status=crField(form,'Nova situação',{options:crAlertStatus});
  const reason=crField(form,'Justificativa',{required:true}),evidence=crField(form,'Referência examinada',{required:true});reason.minLength=10;evidence.minLength=3;
  const save=node('button','Registrar revisão do alerta');form.append(save);root.append(form);
  form.onsubmit=e=>{e.preventDefault();run(save,async()=>{const updated=await api('/credits/'+r.id+'/reviews','POST',{alert_id:alert.value,status:status.value,reason:reason.value,evidence_ref:evidence.value,expected_revision:r.revision});if(view===crState.view)crShow(updated);message('Revisão registrada e encadeada às anteriores.');});};
 }
 if(r.reviews.length)crTable(root,['Revisão','Alerta','De → para','Justificativa','Referência','Data'],r.reviews.map(v=>[v.revision,v.event.alert_id,crAlertStatus[v.event.previous_status]+' → '+crAlertStatus[v.event.status],v.event.reason,v.event.evidence_ref,new Date(v.created_at).toLocaleString('pt-BR')]));
 const exportJson=node('button','Exportar análise JSON','secondary'),exportCsv=node('button','Baixar pendências CSV','secondary');exportJson.type=exportCsv.type='button';
 exportJson.onclick=()=>run(exportJson,()=>crDownload('/credits/'+r.id+'/export','creditos-'+r.id+'.json'));
 exportCsv.onclick=()=>run(exportCsv,()=>crDownload('/credits/'+r.id+'/checklist.csv','pendencias-'+r.id+'.csv'));
 root.append(exportJson,exportCsv,node('small','SHA-256 da análise '+r.evidence_sha256,'muted'));
}
