/* PLD/FT: perfil da pessoa obrigada, ingestão, listas, parâmetros, alertas e casos. */
let amlOptions=null,amlCase=null,amlAlertFilter='open';
const amlRiskLabels={unrated:'Não classificado',low:'Baixo',medium:'Médio',high:'Alto'};
const amlCaseStatus={open:'Em análise',to_report:'Decidido comunicar — aguardando envio',archived:'Arquivado',reported:'Comunicado (protocolo registrado)'};
const amlSettingsFields=[
 ['structuring_threshold','Fracionamento: valor de referência (R$)'],['structuring_window_days','Fracionamento: janela (dias)'],['structuring_min_count','Fracionamento: mínimo de operações'],
 ['income_multiple','Capacidade: múltiplo da renda/faturamento mensal declarado'],['income_window_days','Capacidade: janela (dias)'],
 ['early_settlement_percent','Liquidação antecipada: % do valor contratado'],['early_settlement_days','Liquidação antecipada: prazo após a contratação (dias)'],
 ['cash_threshold','Espécie: valor de referência (R$)'],['income_change_percent','Mudança cadastral: variação da capacidade declarada (%)'],
 ['reassessment_window_days','Reavaliação de risco: janela (dias)']];

function resetAml(){amlCase=null;for(const id of ['amlSummary','amlKeys','amlBatches','amlLists','amlAlerts','amlAlertDetail','amlCases','amlCaseDetail','amlProfileStatus','amlSettingsFields'])$(id).replaceChildren();$('amlKeySecret').hidden=true;$('amlKeySecret').textContent='';}
function amlDate(v){return v?new Date(v).toLocaleString('pt-BR'):'—';}
function amlButton(text,handler,secondary=true){const b=node('button',text,secondary?'secondary':'');b.type='button';b.onclick=()=>run(b,handler);return b;}
async function amlDownload(path,filename){const r=await fetch('/api'+path,{headers:{Authorization:'Bearer '+token}});if(!r.ok)throw Error('Não foi possível baixar o arquivo.');const url=URL.createObjectURL(await r.blob()),a=document.createElement('a');a.href=url;a.download=filename;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);}
async function amlReadFile(input){if(!input.files.length)throw Error('Selecione um arquivo CSV.');const f=input.files[0];if(f.size>5*1024*1024)throw Error('O arquivo deve ter até 5 MiB.');return new TextDecoder('utf-8',{fatal:true,ignoreBOM:true}).decode(await f.arrayBuffer());}

async function openAml(){
 amlOptions=amlOptions||await api('/aml/options');
 for(const [id,key] of [['amlSegment','segments'],['amlSupervisor','supervisors']]){$(id).replaceChildren(...Object.entries(amlOptions[key]).map(([k,v])=>new Option(v,k)));}
 await Promise.all([amlLoadProfile(),amlLoadSettings(),amlLoadKeys(),amlLoadBatches(),amlLoadLists(),amlLoadAlerts(),amlLoadCases()]);
}
async function amlRefreshSummary(){const [alerts,cases]=await Promise.all([api('/aml/alerts?status=open&limit=200'),api('/aml/cases?status=to_report')]);$('amlSummary').textContent=alerts.length+(alerts.length===200?'+':'')+' alerta(s) aberto(s) · '+cases.length+' caso(s) com decisão de comunicar aguardando envio.';}

async function amlLoadProfile(){const {profile}=await api('/aml/profile');if(!profile){$('amlProfileStatus').textContent='Perfil ainda não cadastrado.';$('amlProfileBox').open=true;return;}
 $('amlLegalName').value=profile.legal_name;$('amlCnpj').value=profile.cnpj;$('amlSegment').value=profile.segment;$('amlSupervisor').value=profile.supervisor;$('amlRegulation').value=profile.regulation_reference;$('amlOfficer').value=profile.compliance_officer;$('amlSiscoaf').checked=profile.siscoaf_registered;$('amlDeadline').value=profile.report_deadline_hours;
 $('amlProfileStatus').textContent='Versão salva em '+amlDate(profile.created_at)+'.';}
$('amlProfileForm').onsubmit=e=>{e.preventDefault();run(e.submitter,async()=>{await api('/aml/profile','POST',{legal_name:$('amlLegalName').value,cnpj:$('amlCnpj').value,segment:$('amlSegment').value,supervisor:$('amlSupervisor').value,regulation_reference:$('amlRegulation').value,compliance_officer:$('amlOfficer').value,siscoaf_registered:$('amlSiscoaf').checked,report_deadline_hours:Number($('amlDeadline').value)});await amlLoadProfile();message('Perfil da pessoa obrigada salvo.');});};

async function amlLoadSettings(){const [s,peps]=await Promise.all([api('/aml/settings'),api('/pep/sources?limit=100')]);const box=$('amlSettingsFields');box.replaceChildren();
 for(const [key,label] of amlSettingsFields){const el=ddInput(box,'aml-set-'+key,label,s[key],null,'text');el.inputMode='decimal';el.required=true;}
 const pep=ddInput(box,'aml-set-pep','Base PEP usada no monitoramento',s.pep_source_id||'',{'':'Mais recente importada',...Object.fromEntries(peps.map(p=>[p.id,p.label+' · '+p.data_date]))});
 box.append(node('p',s.created_at?'Parâmetros salvos em '+amlDate(s.created_at)+'.':'Usando parâmetros iniciais.','muted'));}
$('amlSettingsForm').onsubmit=e=>{e.preventDefault();run(e.submitter,async()=>{const data={pep_source_id:$('aml-set-pep').value||null};for(const [key] of amlSettingsFields){const v=$('aml-set-'+key).value.trim().replace(',','.');data[key]=/days|count/.test(key)?Number(v):v;}await api('/aml/settings','POST',data);await amlLoadSettings();message('Parâmetros salvos. Use “Reavaliar toda a carteira” para aplicá-los às operações já recebidas.');});};

document.querySelectorAll('[data-aml-template]').forEach(b=>b.onclick=()=>run(b,()=>amlDownload('/aml/templates/'+b.dataset.amlTemplate,'modelo-'+b.dataset.amlTemplate+'.csv')));
function amlRunMessage(prefix,r){const m=r.monitoring;message(prefix+' Monitoramento: '+m.clients_evaluated+' cliente(s), '+m.alerts_created+' novo(s) alerta(s).'+(Object.keys(m.data_gaps).length?' Há lacunas de dados em '+Object.keys(m.data_gaps).length+' cliente(s).':''));}
for(const [id,path,label] of [['amlClientsFile','/aml/import/clients','clientes'],['amlOpsFile','/aml/import/operations','operações']]){
 $(id).onchange=()=>run($(id),async()=>{const text=await amlReadFile($(id));const r=await api(path,'POST',{csv:text});$(id).value='';amlRunMessage('Lote de '+label+' recebido ('+r.received+' linha(s)).',r);await Promise.all([amlLoadBatches(),amlLoadAlerts()]);});}

async function amlLoadKeys(){const rows=await api('/aml/api-keys');$('amlKeys').replaceChildren(...rows.map(k=>{const row=node('div','','row');row.append(node('strong',k.name),node('p',k.prefix+'… · criada em '+amlDate(k.created_at)+(k.revoked_at?' · revogada em '+amlDate(k.revoked_at):''),'muted'));if(!k.revoked_at)row.append(amlButton('Revogar chave',async()=>{if(!confirm('Revogar a chave '+k.name+'? Sistemas que a usam deixarão de enviar dados.'))return;await api('/aml/api-keys/'+k.id+'/revoke','POST');await amlLoadKeys();}));return row;}));}
$('amlKeyForm').onsubmit=e=>{e.preventDefault();run(e.submitter,async()=>{const k=await api('/aml/api-keys','POST',{name:$('amlKeyName').value});$('amlKeyName').value='';$('amlKeySecret').hidden=false;$('amlKeySecret').textContent=k.notice+'\n\n'+k.api_key+'\n\nExemplo:\ncurl -X POST '+location.origin+'/api/integration/v1/operations \\\n  -H "X-API-Key: '+k.api_key+'" -H "Content-Type: application/json" \\\n  -d \'{"operations":[{"external_id":"OP-1","client_external_id":"CLI-1","contract_id":"CT-1","kind":"repayment","amount":"1500.00","occurred_on":"2026-11-30","channel":"pix","counterparty_document":"00000000000","counterparty_name":"Pagador"}]}\'';await amlLoadKeys();});};

async function amlLoadBatches(){const rows=await api('/aml/batches?limit=10');$('amlBatches').replaceChildren(...(rows.length?rows.map(b=>node('p',amlDate(b.created_at)+' · '+(b.kind==='clients'?'Clientes':'Operações')+' · '+(b.channel==='api'?'API':'CSV')+' · '+Object.entries(b.summary).map(([k,v])=>k+': '+v).join(', '),'muted')):[node('p','Nenhum lote recebido.','muted')]));}

async function amlLoadLists(){const rows=await api('/aml/lists');$('amlLists').replaceChildren(...(rows.length?rows.map(l=>node('p',l.label+' · '+l.row_count+' registro(s) · dados de '+l.data_date+' · '+l.reference,'muted')):[node('p','Nenhuma lista importada.','muted')]));}
$('amlListForm').onsubmit=e=>{e.preventDefault();run(e.submitter,async()=>{const content=await amlReadFile($('amlListFile'));const r=await api('/aml/lists','POST',{label:$('amlListLabel').value,list_type:$('amlListType').value,reference:$('amlListRef').value,data_date:$('amlListDate').value,content});e.target.reset();amlRunMessage('Lista importada ('+r.row_count+' registro(s)).',r);await Promise.all([amlLoadLists(),amlLoadAlerts()]);});};

$('amlAlertStatus').onchange=()=>run($('amlAlertStatus'),async()=>{amlAlertFilter=$('amlAlertStatus').value;await amlLoadAlerts();});
$('amlRun').onclick=e=>run(e.target,async()=>{const r=await api('/aml/monitoring/run','POST');amlRunMessage('Carteira reavaliada.',{monitoring:r});await amlLoadAlerts();});
async function amlLoadAlerts(){const rows=await api('/aml/alerts?status='+amlAlertFilter+'&limit=200');const box=$('amlAlerts');box.replaceChildren();
 if(!rows.length)box.append(node('p','Nenhum alerta nesta situação.','muted'));
 for(const a of rows){const row=node('div','','row');if(a.status==='open'){const l=node('label',' Selecionar para caso'),c=document.createElement('input');c.type='checkbox';c.style.width='auto';c.dataset.alert=a.id;c.dataset.client=a.client_external_id;l.prepend(c);row.append(l);}
  row.append(node('strong',a.rule_label+' · '+a.client_name+' ('+a.client_external_id+')'),node('p',a.summary),node('small',amlDate(a.created_at)+' · '+({open:'Aberto',in_case:'Em caso',dismissed:'Encerrado'}[a.status])),amlButton('Ver evidências',()=>amlOpenAlert(a.id)));box.append(row);}
 await amlRefreshSummary();}
async function amlOpenAlert(id){const a=await api('/aml/alerts/'+id);const box=$('amlAlertDetail');box.replaceChildren(node('h3','Alerta: '+a.rule_label),node('p',a.summary));
 const pre=node('pre',JSON.stringify(a.evidence,null,2));box.append(pre,node('small','SHA-256 da evidência: '+a.evidence_sha256));
 for(const ev of a.events)box.append(node('p','Encerrado em '+amlDate(ev.created_at)+': '+ev.input.rationale,'muted'));
 if(a.status==='open'){const f=document.createElement('form');const t=ddInput(f,'amlDismissReason','Justificativa para encerrar sem caso (mínimo de 20 caracteres)');t.required=true;t.minLength=20;const b=node('button','Encerrar alerta','secondary');f.append(b);f.onsubmit=e=>{e.preventDefault();run(b,async()=>{await api('/aml/alerts/'+id+'/dismiss','POST',{rationale:t.value});box.replaceChildren();await amlLoadAlerts();message('Alerta encerrado com justificativa registrada.');});};box.append(f);}
 box.querySelector('h3').tabIndex=-1;box.querySelector('h3').focus();}
$('amlOpenCase').onclick=e=>run(e.target,async()=>{const checked=[...document.querySelectorAll('#amlAlerts input[data-alert]:checked')];if(!checked.length)throw Error('Selecione ao menos um alerta aberto.');if(new Set(checked.map(c=>c.dataset.client)).size>1)throw Error('Um caso reúne alertas de um único cliente.');const c=await api('/aml/cases','POST',{alert_ids:checked.map(c=>c.dataset.alert)});await amlLoadAlerts();await amlLoadCases();$('amlCasesBox').open=true;await amlOpenCaseDetail(c.id);message('Caso aberto.');});

async function amlLoadCases(){const rows=await api('/aml/cases');$('amlCases').replaceChildren(...(rows.length?rows.map(c=>{const row=node('div','','row');row.append(node('strong',c.title),node('p',amlCaseStatus[c.status]+' · aberto em '+amlDate(c.created_at),'muted'),amlButton('Abrir caso',()=>amlOpenCaseDetail(c.id)));return row;}):[node('p','Nenhum caso aberto.','muted')]));}
async function amlOpenCaseDetail(id){amlCase=await api('/aml/cases/'+id);const c=amlCase,box=$('amlCaseDetail');box.replaceChildren(node('h3',c.title),node('p','Situação: '+amlCaseStatus[c.status],'badge'));
 box.append(node('h3','Sinais reunidos'),...c.alerts.map(a=>node('p',a.rule_label+': '+a.summary)));
 box.append(node('h3','Histórico'),...c.events.map(ev=>{const n=node('div','','review');n.append(node('strong',{open:'Abertura',note:'Anotação',archive:'Arquivamento',decide_report:'Decisão de comunicar',record_submission:'Envio registrado'}[ev.action]),node('p',ev.input.rationale||ev.input.protocol||''),node('small',amlDate(ev.created_at)+(ev.input.control_deadline?' · prazo interno até '+amlDate(ev.input.control_deadline):'')+(ev.input.within_control_deadline!==undefined?(ev.input.within_control_deadline?' · dentro do prazo interno':' · após o prazo interno'):'')));return n;}));
 const actions={open:{note:'Registrar anotação',archive:'Arquivar caso (sem comunicação)',decide_report:'Decidir comunicar ao COAF'},to_report:{note:'Registrar anotação',record_submission:'Registrar envio no Siscoaf'},archived:{note:'Registrar anotação'},reported:{note:'Registrar anotação'}}[c.status];
 const f=document.createElement('form');const action=ddInput(f,'amlCaseAction','Ação',Object.keys(actions)[0],actions);
 const rationale=document.createElement('textarea');rationale.id='amlCaseRationale';rationale.maxLength=8000;const rl=node('label','Justificativa / análise (mínimo de 20 caracteres)');rl.htmlFor=rationale.id;f.append(rl,rationale);
 const basis=ddInput(f,'amlCaseBasis','Enquadramento (norma e hipótese aplicáveis)');const facts=document.createElement('textarea');facts.id='amlCaseFacts';facts.maxLength=16000;const fl=node('label','Descrição dos fatos para a comunicação (mínimo de 50 caracteres)');fl.htmlFor=facts.id;f.append(fl,facts);
 const protocol=ddInput(f,'amlCaseProtocol','Número do protocolo no Siscoaf');const sent=ddInput(f,'amlCaseSent','Data e hora do envio','',null,'datetime-local');
 const sync=()=>{const a=action.value;for(const [el,show] of [[basis,a==='decide_report'],[facts,a==='decide_report'],[protocol,a==='record_submission'],[sent,a==='record_submission'],[rationale,a!=='record_submission']]){el.hidden=!show;el.previousElementSibling.hidden=!show;}};action.onchange=sync;sync();
 const b=node('button','Registrar');f.append(b);f.onsubmit=e=>{e.preventDefault();run(b,async()=>{const a=action.value;const data={action:a};if(a!=='record_submission')data.rationale=rationale.value;if(a==='decide_report'){data.legal_basis=basis.value;data.facts_description=facts.value;}if(a==='record_submission'){data.protocol=protocol.value;data.submitted_at=sent.value?new Date(sent.value).toISOString():null;}await api('/aml/cases/'+c.id+'/events','POST',data);await amlOpenCaseDetail(c.id);await amlLoadCases();await amlRefreshSummary();message('Registro acrescentado ao histórico do caso.');});};
 box.append(node('h3','Registrar andamento'),f);
 box.append(node('h3','Rascunho de comunicação'),node('p','Organiza pessoa obrigada, envolvidos, operações, sinais e análise para preenchimento manual no Siscoaf. Não é arquivo de importação do Siscoaf. Não dê ciência da comunicação ao cliente ou a terceiros.','muted'),
  amlButton('Baixar rascunho (texto)',()=>amlDownload('/aml/cases/'+c.id+'/communication.txt','comunicacao-'+c.id+'.txt')),amlButton('Baixar rascunho (JSON)',()=>amlDownload('/aml/cases/'+c.id+'/communication','comunicacao-'+c.id+'.json')));
 box.querySelector('h3').tabIndex=-1;box.querySelector('h3').focus();}
