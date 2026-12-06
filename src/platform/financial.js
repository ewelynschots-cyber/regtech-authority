/* Módulos documentais: formulários, relatórios preservados e revisão humana. */
let financialGeneration=0;
const financialTitles={backing:'Integridade de lastro e recebíveis',issuer:'Risco do emissor e captação — CDB'};
const financialState={};
function resetFinancial(){financialGeneration++;for(const k of Object.keys(financialTitles)){financialState[k]={offset:0,report:null};$('financial-'+k).replaceChildren();$('financial-'+k).hidden=true;}}
function frField(parent,key,label,value='',type='text',options=null,required=false){const e=ddInput(parent,'fr-'+(++frSerial)+'-'+key,label,value,options,type);e.required=required;const read=()=>e.value;read.set=v=>{e.value=v??'';};return read;}
let frSerial=0;
function frMoney(parent,key,label,value='',required=false){const read=frField(parent,key,label,value,'text',null,required);const parsed=()=>read().trim().replace(',','.')||null;parsed.set=read.set;return parsed;}
function frEvidence(parent){const prefix='fr-evidence-'+(++frSerial);ddEvidence(parent,prefix);$(prefix+'-document').dataset.financialDocument='true';return ()=>ddEvidenceValue(prefix);}
function frCheck(parent,title){const box=document.createElement('details');box.append(node('summary',title));parent.append(box);
 const status=frField(box,'status','Situação','pending','text',ddStatus),date=frField(box,'date','Data da conferência','','date'),ind=frField(box,'independent','Fonte independente declarada','no','text',{no:'Não confirmada',yes:'Confirmada com suporte documental'}),ev=frEvidence(box);
 return ()=>({status:status(),checked_on:date()||null,independent:ind()==='yes',evidence:ev()});}
function frRows(parent,label,max,builder){const rows=[],list=node('div','');parent.append(list);const add=node('button',label,'secondary');add.type='button';parent.append(add);
 const append=()=>{if(rows.length>=max){message('Limite de '+max+' registros neste relatório.');return;}const box=node('section','','row');list.append(box);const read=builder(box);const item={box,read};rows.push(item);const remove=node('button','Remover do rascunho','secondary');remove.type='button';remove.onclick=()=>{rows.splice(rows.indexOf(item),1);box.remove();};box.append(remove);return read;};add.onclick=append;return {read:()=>rows.map(r=>r.read()),add:append,clear:()=>{rows.length=0;list.replaceChildren();}};}
function frOffer(parent,peer=false){
 const ref=frField(parent,'reference','Fonte e referência da oferta','','text',null,true),when=frField(parent,'observed','Data da oferta','','date',null,true),rate=frMoney(parent,'rate','Remuneração (% do CDI; ex.: 140)', '',true),term=frField(parent,'term','Prazo em dias','','number',null,true),liq=frField(parent,'liquidity','Liquidez','maturity','text',{maturity:'No vencimento',daily:'Diária'}),promo=frField(parent,'promotion','Oferta promocional','no','text',{no:'Não',yes:'Sim'}),min=frMoney(parent,'min','Aplicação mínima (R$)','0',true),max=frMoney(parent,'max','Aplicação máxima (R$; opcional)'),cnpj=peer?frField(parent,'cnpj','CNPJ do emissor comparável','','text',null,true):null,ev=frEvidence(parent);
 return ()=>({reference:ref(),observed_on:when(),cdi_percent:rate(),term_days:Number(term()),liquidity:liq(),promotional:promo()==='yes',minimum_investment:min(),maximum_investment:max(),evidence:ev(),...(peer?{issuer_cnpj:cnpj()}: {})});
}
function frBacking(form){
 form.append(node('p','A empresa aberta é o cedente. Informe a carteira de recebíveis comerciais e vincule os PDFs em Documentos da empresa. Limite: 200 títulos por relatório.'));
 const fund=frField(form,'fund','Nome do FIDC','','text',null,true),cnpj=frField(form,'fundcnpj','CNPJ do FIDC','','text',null,true),cl=frField(form,'class','Classe vinculada','','text',null,true),portfolio=frField(form,'portfolio','Referência da carteira','','text',null,true),when=frField(form,'asof','Data-base da carteira','','date',null,true),age=frField(form,'age','Idade máxima das conferências (dias; parâmetro interno)','180','number',null,true);
 const rows=frRows(form,'Adicionar recebível',200,box=>{
  box.append(node('h3','Recebível comercial'));
  const id=frField(box,'title','Número do título / documento','','text',null,true),installment=frField(box,'installment','Parcela','1','text',null,true),debtor=frField(box,'debtor','CNPJ do devedor','','text',null,true),amount=frMoney(box,'amount','Valor do título (R$)','',true),docamount=frMoney(box,'docamount','Valor conferido no documento (R$; opcional)'),issued=frField(box,'issued','Emissão','','date',null,true),due=frField(box,'due','Vencimento','','date',null,true),assignment=frField(box,'assignment','Cadeia de cessão — referência documental'),settlement=frField(box,'settlement','Situação na data-base','open','text',{open:'Em aberto',paid:'Liquidado',disputed:'Contestado'}),ev=frEvidence(box),existence=frCheck(box,'Conferência de existência'),ownership=frCheck(box,'Conferência de titularidade');
  const read=()=>({identifier:id(),installment:installment(),debtor_cnpj:debtor(),amount:amount(),document_amount:docamount(),issued_on:issued(),due_on:due(),assignment_reference:assignment(),settlement:settlement(),evidence:ev(),existence:existence(),ownership:ownership()});read.set=r=>{for(const [key,field] of Object.entries({identifier:id,installment,debtor_cnpj:debtor,amount,document_amount:docamount,issued_on:issued,due_on:due,assignment_reference:assignment,settlement}))field.set(r[key]??'');};return read;
 });rows.add();
 let originalCsv=null;
 const template=node('button','Baixar modelo CSV de recebíveis','secondary');template.type='button';form.append(template);template.onclick=()=>{const csv='identifier;installment;debtor_cnpj;amount;issued_on;due_on;document_amount;assignment_reference;settlement\n';const url=URL.createObjectURL(new Blob([csv],{type:'text/csv;charset=utf-8'})),a=document.createElement('a');a.href=url;a.download='recebiveis.csv';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);};
 const file=document.createElement('input');file.type='file';file.accept='.csv,text/csv';file.id='fr-import-'+(++frSerial);const label=node('label','Importar carteira CSV (UTF-8, BRL, até 200 títulos / 100 KB; substitui os recebíveis do rascunho)');label.htmlFor=file.id;form.append(label,file);
 file.onchange=()=>run(file,async()=>{if(!file.files.length)return;const source=file.files[0];if(source.size>100000)throw Error('CSV deve ter até 100 KB.');const id=selectedCompany.id,generation=financialGeneration;const text=new TextDecoder('utf-8',{fatal:true,ignoreBOM:true}).decode(await source.arrayBuffer());const data=await api('/companies/'+id+'/financial/backing/import','POST',{csv:text});if(selectedCompany?.id!==id||generation!==financialGeneration)return;rows.clear();for(const r of data.receivables)rows.add().set(r);originalCsv=data.original_csv;message('CSV importado. Confira os valores e vincule os documentos antes de salvar.');});
 let publicSource=null;
 frPublicButton(form,'fund',()=>({cnpj:cnpj()}),r=>{
  publicSource=r.id;fund.set(r.input.suggestions.fund_name);cnpj.set(r.input.suggestions.fund_cnpj);
  const select=ddInput(form,'fr-class-'+(++frSerial),'Selecionar classe do cadastro CVM','',{'':'Selecione a classe',...Object.fromEntries(r.input.classes.map(c=>[c.CNPJ_Classe||c.ID_Registro_Classe,c.Denominacao_Social||c.CNPJ_Classe]))});
  select.onchange=()=>{const row=r.input.classes.find(c=>(c.CNPJ_Classe||c.ID_Registro_Classe)===select.value);if(row)cl.set((row.Denominacao_Social||'Classe')+' · '+(row.CNPJ_Classe||row.ID_Registro_Classe));};
 });
 const notes=frField(form,'notes','Observações');return ()=>({public_source_id:publicSource,original_csv:originalCsv,fund_name:fund(),fund_cnpj:cnpj(),share_class:cl(),portfolio_reference:portfolio(),as_of:when(),max_evidence_age_days:Number(age()),receivables:rows.read(),notes:notes()});
}
function frIssuer(form){
 form.append(node('p','A empresa aberta deve ser o banco emissor. As taxas são informadas pelo analista. Comparação exige três outros emissores com prazo e liquidez equivalentes. Estimativa de FGC exige conferência adicional; não prevê quebra.'));
 const cong=frField(form,'conglomerate','Conglomerado declarado','','text',null,true),investment=frMoney(form,'investment','Valor da aplicação analisada (R$)','',true),exposure=frMoney(form,'exposure','Exposição total após aplicação ao conglomerado (R$)','',true),ref=frField(form,'exposureref','Fonte e data da posição consolidada','','text',null,true),limit=frMoney(form,'limit','Limite interno de exposição (R$)','',true),scope=frField(form,'scope','Escopo e critério contábil comuns às duas datas-base','','text',null,true);
 form.append(node('h3','Oferta analisada'));const offer=frOffer(form);
 const peers=frRows(form,'Adicionar oferta comparável',100,box=>{box.append(node('h3','Oferta de outro emissor'));return frOffer(box,true);});
 const periods=frRows(form,'Adicionar data-base financeira (até duas)',2,box=>{
  box.append(node('h3','Dados financeiros na mesma base contábil'));
  const when=frField(box,'asof','Data-base','','date',null,true),ref=frField(box,'reference','Fonte e referência contábil','','text',null,true),deposits=frMoney(box,'deposits','Depósitos (R$; ausente deixa indisponível)'),equity=frMoney(box,'equity','Patrimônio líquido (R$; admite negativo)'),income=frMoney(box,'income','Resultado líquido (R$; admite negativo)'),capital=frMoney(box,'capital','Índice de capital (%)'),assets=frMoney(box,'assets','Ativos problemáticos (%)'),ev=frEvidence(box);
  const read=()=>({as_of:when(),reference:ref(),deposits:deposits(),equity:equity(),net_income:income(),capital_ratio_percent:capital(),problem_assets_percent:assets(),evidence:ev()});read.set=p=>{for(const [key,field] of Object.entries({as_of:when,reference:ref,deposits,equity,net_income:income,capital_ratio_percent:capital,problem_assets_percent:assets}))field.set(p[key]??'');};return read;
 });
 let publicSource=null;
 frPublicButton(form,'issuer',()=>null,r=>{publicSource=r.id;scope.set(r.input.suggestions.financial_scope);periods.clear();for(const p of r.input.suggestions.periods){const row=periods.add();row.set(p);}});
 const fgcBox=document.createElement('details');fgcBox.append(node('summary','Estimativa condicionada de FGC — opcional'));form.append(fgcBox);
 const fgcConfirmed=frField(fgcBox,'fgc-confirm','Conferi elegibilidade, conglomerado, saldo com juros e histórico de quatro anos','no','text',{no:'Não — deixar estimativa indisponível',yes:'Sim — condições e evidências conferidas'}),investor=frField(fgcBox,'fgc-type','Titular elegível declarado','individual','text',{individual:'Pessoa física',nonfinancial_company:'Empresa não financeira elegível'}),fgcBalance=frMoney(fgcBox,'fgc-balance','Saldo agregado elegível por titular/conglomerado, incluindo juros (R$)'),fgcHistory=frMoney(fgcBox,'fgc-history','Garantias recebidas no período aplicável de quatro anos (R$; informar zero se conferido)'),fgcRef=frField(fgcBox,'fgc-reference','Referências da conferência de elegibilidade e histórico');
 const settings=document.createElement('details');settings.append(node('summary','Parâmetros operacionais'));form.append(settings);
 const gap=frMoney(settings,'gap','Diferença mínima frente à mediana (pontos percentuais de CDI)','10',true),window=frField(settings,'window','Janela de comparação das ofertas (dias)','7','number',null,true),age=frField(settings,'age','Idade máxima dos dados financeiros (dias)','180','number',null,true),notes=frField(form,'notes','Observações');
 return ()=>({public_source_id:publicSource,fgc:fgcConfirmed()==='yes'?{investor_type:investor(),eligible_aggregate_balance_brl:fgcBalance(),guarantees_received_last_four_years_brl:fgcHistory(),reference:fgcRef(),conditions_confirmed:true}:null,conglomerate:cong(),investment_brl:investment(),exposure_brl:exposure(),exposure_reference:ref(),exposure_limit_brl:limit(),financial_scope:scope(),offer:offer(),peers:peers.read(),periods:periods.read(),rate_gap_pp:gap(),peer_window_days:Number(window()),max_financial_age_days:Number(age()),notes:notes()});
}
async function openFinancialCompany(id){
 for(const [kind,title] of Object.entries(financialTitles)){
  const root=$('financial-'+kind);root.hidden=false;root.append(node('h2',title));const form=document.createElement('form');root.append(form);const read=(kind==='backing'?frBacking:frIssuer)(form);
  const refresh=node('button','Atualizar lista de PDFs','secondary');refresh.type='button';form.append(refresh);refresh.onclick=()=>run(refresh,async()=>{const generation=financialGeneration;documentOffset=0;await loadDocuments();if(selectedCompany?.id!==id||generation!==financialGeneration)return;for(const s of root.querySelectorAll('[data-financial-document]')){const old=s.value;s.replaceChildren(new Option('Sem PDF',''),...companyDocuments.map(d=>new Option(d.filename,d.id)));if(old&&!companyDocuments.some(d=>d.id===old))s.append(new Option('PDF preservado · '+old,old));s.value=old;}});
  const submit=node('button','Gerar análise para conferência');form.append(submit);const history=node('div',''),older=node('button','Carregar anteriores','secondary'),result=node('section','','card');root.append(node('h3','Histórico'),history,older,result);result.hidden=true;
  Object.assign(financialState[kind],{history,older,result});older.onclick=()=>run(older,async()=>{financialState[kind].offset+=10;await frHistory(kind);});
  form.onsubmit=e=>{e.preventDefault();run(e.submitter,async()=>{const generation=financialGeneration,r=await api('/companies/'+id+'/financial/'+kind,'POST',read());if(selectedCompany?.id!==id||generation!==financialGeneration)return;financialState[kind].offset=0;await frHistory(kind);await frOpen(kind,r.id);message('Análise preservada. Confira evidências e registre a revisão humana.');});};
  await frHistory(kind);
  if(selectedCompany?.id!==id)return;
 }
}
async function frHistory(kind){const id=selectedCompany.id,generation=financialGeneration,state=financialState[kind],rows=await api('/companies/'+id+'/financial/'+kind+'?offset='+state.offset+'&limit=10');if(selectedCompany?.id!==id||generation!==financialGeneration)return;
 if(!state.offset)state.history.replaceChildren();for(const row of rows){const b=node('button',new Date(row.created_at).toLocaleString('pt-BR'),'secondary');b.onclick=()=>run(b,()=>frOpen(kind,row.id));state.history.append(b);}state.older.hidden=rows.length<10;
}
async function frOpen(kind,id){const generation=financialGeneration,state=financialState[kind],view=(state.view||0)+1;state.view=view;const r=await api('/financial/'+id);if(selectedCompany?.id!==r.company_id||generation!==financialGeneration||state.view!==view)return;const root=state.result;state.report=r;root.replaceChildren();root.hidden=false;root.append(node('h3','Relatório — '+financialTitles[kind]),node('p',r.assessment.status),node('small','Regra '+r.assessment.rule_version+' · '+new Date(r.created_at).toLocaleString('pt-BR')));
 if(kind==='backing')for(const [key,label] of Object.entries({total_brl:'Total declarado',documentary_checks_complete_brl:'Conferências documentais completas (não autentica lastro)',incomplete_brl:'Conferências incompletas'}))root.append(node('p',label+': '+Number(r.assessment[key]).toLocaleString('pt-BR',{style:'currency',currency:'BRL'})));
 else root.append(node('p','Emissores comparáveis: '+r.assessment.comparable_issuers+' · Mediana: '+(r.assessment.benchmark_cdi_percent??'indisponível')+' % do CDI'),node('p',r.assessment.fgc.status));
 const counts=r.follow_up||{pending:r.assessment.findings.length,explained:0,investigate:0};
 root.append(node('h3','Acompanhamento dos alertas'),node('p','Pendentes: '+counts.pending+' · Esclarecidos pelo analista: '+counts.explained+' · Para investigar: '+counts.investigate));
 root.append(node('p','O acompanhamento registra providências e evidências. Não altera os sinais, cálculos ou valores do relatório original nem aprova a operação.','muted'));
 const reopen=node('button','Reabrir relatório e atualizar revisões','secondary');reopen.onclick=()=>run(reopen,()=>frOpen(kind,id));root.append(reopen);
 r.assessment.findings.forEach((finding,index)=>frFinding(root,r,kind,index,generation,view));
 for(const text of r.assessment.limitations)root.append(node('p',text,'muted'));
 const details=document.createElement('details'),pre=node('pre',JSON.stringify(r,null,2));details.append(node('summary','Entradas, evidências e relatório completo'),pre);root.append(details,node('small','SHA-256: '+r.evidence_sha256));
 const download=node('button','Exportar relatório JSON','secondary');root.append(download);download.onclick=()=>{const url=URL.createObjectURL(new Blob([JSON.stringify(r,null,2)],{type:'application/json'})),a=document.createElement('a');a.href=url;a.download=kind+'-'+id+'.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);};
 const form=document.createElement('form');root.append(node('h3','Revisão humana'),form);const decision=frField(form,'decision','Encaminhamento','request_information','text',{request_information:'Solicitar informações',investigate:'Aprofundar diligência',record_review:'Registrar conferência'}),why=frField(form,'why','Justificativa (mínimo 10 caracteres)','','text',null,true),ref=frField(form,'ref','Referências examinadas (mínimo 10 caracteres)','','text',null,true);const b=node('button','Registrar revisão');form.append(b);
 form.onsubmit=e=>{e.preventDefault();run(e.submitter,async()=>{await api('/financial/'+id+'/reviews','POST',{decision:decision(),rationale:why(),evidence_reference:ref()});if(financialGeneration===generation&&selectedCompany?.id===r.company_id&&state.report?.id===id)await frOpen(kind,id);});};
 for(const review of r.reviews)root.append(node('p',review.input.review.decision+' · '+review.input.review.rationale+' · '+review.input.review.evidence_reference+' · '+review.created_at));
}

function frPublicButton(form,kind,payload,fill){
 const b=node('button',kind==='issuer'?'Buscar IFData e preencher datas-base públicas (substitui os dados financeiros do rascunho)':'Buscar cadastro CVM e preencher fundo','secondary');b.type='button';form.append(b);
 const info=node('div','');form.append(info);
 b.onclick=()=>run(b,async()=>{const id=selectedCompany.id,generation=financialGeneration;const r=await api('/companies/'+id+'/financial/public/'+kind,'POST',payload());if(selectedCompany?.id!==id||generation!==financialGeneration)return;fill(r);info.replaceChildren(node('p',r.input.source+' · Consulta: '+new Date(r.input.queried_at).toLocaleString('pt-BR')));for(const n of r.input.notices)info.append(node('p',n,'muted'));const details=document.createElement('details');details.append(node('summary','Dados públicos originais e fontes'),node('pre',JSON.stringify(r.input,null,2)));info.append(details);message('Dados públicos disponíveis preenchidos. Confira a origem, as unidades e os campos ainda pendentes antes de salvar.');});
}

function frFinding(root,report,kind,index,generation,view){
 const finding=report.assessment.findings[index];
 const state=report.finding_states?.[index]||{status:'pending',revision:0,history:[]};
 const labels={pending:'Pendente',explained:'Esclarecido pelo analista',investigate:'Aprofundar investigação'};
 const box=document.createElement('details');
 box.append(node('summary',(finding.item!==undefined?'Recebível '+(finding.item+1)+' · ':'')+finding.message+' — '+labels[state.status]));
 root.append(box);
 box.append(node('p','Revisão atual: '+state.revision+' · '+labels[state.status]));
 const form=document.createElement('form');box.append(form);
 const status=frField(form,'finding-status','Encaminhamento deste alerta',state.status,'text',labels);
 const why=frField(form,'finding-rationale','Justificativa deste alerta (mínimo 10 caracteres)','','text',null,true);
 form.append(node('p','Para esclarecer o alerta, vincule PDF e página da mesma empresa e uma referência com pelo menos 10 caracteres.','muted'));
 const evidence=frEvidence(form),button=node('button','Registrar tratamento do alerta');form.append(button);
 form.onsubmit=e=>{e.preventDefault();run(e.submitter,async()=>{
  await api('/financial/'+report.id+'/findings/'+index+'/reviews','POST',{
   status:status(),rationale:why(),evidence:evidence(),expected_revision:state.revision
  });
  if(financialGeneration===generation&&selectedCompany?.id===report.company_id&&financialState[kind].view===view){
   await frOpen(kind,report.id);message('Tratamento do alerta registrado. O relatório original foi preservado.');
  }
 });};
 for(const entry of state.history){
  const review=entry.input.review;
  box.append(node('p','Revisão '+entry.revision+' · '+labels[review.status]+' · '+review.rationale),
   node('small',new Date(entry.created_at).toLocaleString('pt-BR')+' · Analista '+entry.user_id),
   node('p','Referência: '+(review.evidence.reference||'Não informada')));
  if(entry.input.document)box.append(node('p','PDF: '+entry.input.document.filename+' · Página '+review.evidence.page));
 }
}
