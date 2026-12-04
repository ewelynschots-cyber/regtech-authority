let diligenceProfile=null,diligenceReport=null,diligencePeople=[],diligenceOffset=0,pepOffset=0;
const ddRoles={owner:'Sócio direto',director:'Administrador',representative:'Representante',ubo:'Beneficiário final'};
const ddStatus={pending:'Pendente',reviewed:'Conferido documentalmente',inconsistent:'Inconsistência declarada'};
const ddPep={unknown:'Não informada',no:'Declara não ser PEP',yes:'Declara ser PEP',related:'Declara vínculo com PEP'};
function ddInput(parent,id,label,value='',options=null,type='text'){
    const l=node('label',label);l.htmlFor=id;let el=document.createElement(options?'select':'input');el.id=id;
    if(options){for(const [key,text] of Object.entries(options))el.append(new Option(text,key));}else{el.type=type;el.maxLength=1000;}
    el.value=value??'';parent.append(l,el);return el;
}
function ddEvidence(parent,prefix,value={}){
    const select=ddInput(parent,prefix+'-document','PDF de suporte (opcional)',value.document_id||'',{'':'Sem PDF',...Object.fromEntries(companyDocuments.map(d=>[d.id,d.filename]))});
    if(value.document_id&&!companyDocuments.some(d=>d.id===value.document_id))select.append(new Option('PDF preservado · '+value.document_id,value.document_id));
    select.value=value.document_id||'';
    const page=ddInput(parent,prefix+'-page','Página do PDF',value.page||'',null,'number');page.min=1;page.max=300;
    ddInput(parent,prefix+'-reference','Referência / resultado da conferência',value.reference||'');
}
function ddEvidenceValue(prefix){return {document_id:$(prefix+'-document').value||null,page:$(prefix+'-page').value?Number($(prefix+'-page').value):null,reference:$(prefix+'-reference').value};}
function resetDiligence(){diligenceProfile=null;diligenceReport=null;diligencePeople=[];diligenceOffset=0;pepOffset=0;$('diligence').hidden=true;$('diligenceResult').hidden=true;$('ddProfileForm').reset();$('ddReviewForm').reset();for(const id of ['ddProfileFields','ddPeople','ddHistory','ddResults','ddReviews','ddEvidence','ddHash','ddProfileStatus'])$(id).replaceChildren();}
function ddReadPeople(){return diligencePeople.map((_,i)=>({name:$('ddp-'+i+'-name').value,cpf:$('ddp-'+i+'-cpf').value||null,birth_date:$('ddp-'+i+'-birth').value||null,roles:Object.keys(ddRoles).filter(role=>$('ddp-'+i+'-'+role).checked),ownership_percent:$('ddp-'+i+'-share').value.replace(',','.')||null,identity_status:$('ddp-'+i+'-identity').value,evidence:ddEvidenceValue('ddp-'+i+'-evidence'),pep_declaration:$('ddp-'+i+'-pep').value,pep_details:$('ddp-'+i+'-details').value}));}
function ddRenderPeople(){
    $('ddPeople').replaceChildren();
    diligencePeople.forEach((p,i)=>{
        const box=node('section','','row'),prefix='ddp-'+i;box.append(node('h3','Pessoa '+(i+1)));
        const name=ddInput(box,prefix+'-name','Nome completo',p.name);name.required=true;name.minLength=3;name.maxLength=200;
        ddInput(box,prefix+'-cpf','CPF (opcional; somente valida dígitos)',p.cpf).maxLength=20;
        ddInput(box,prefix+'-birth','Data de nascimento',p.birth_date,null,'date');
        for(const [role,label] of Object.entries(ddRoles)){const l=node('label',label),check=document.createElement('input');check.type='checkbox';check.id=prefix+'-'+role;check.style.width='auto';check.checked=(p.roles||[]).includes(role);l.prepend(check);box.append(l);}
        ddInput(box,prefix+'-share','Participação direta (%) — apenas para sócio',p.ownership_percent).inputMode='decimal';
        ddInput(box,prefix+'-identity','Conferência de identidade',p.identity_status||'pending',ddStatus);ddEvidence(box,prefix+'-evidence',p.evidence);
        ddInput(box,prefix+'-pep','Declaração de exposição política',p.pep_declaration||'unknown',ddPep);
        ddInput(box,prefix+'-details','Cargo ou vínculo com PEP declarado / referência',p.pep_details);
        const remove=node('button','Remover pessoa do rascunho','secondary');remove.type='button';remove.onclick=()=>{diligencePeople=ddReadPeople();diligencePeople.splice(i,1);ddRenderPeople();diligenceProfile=null;$('ddProfileStatus').textContent='Salve a versão após remover pessoas.';};box.append(remove);$('ddPeople').append(box);
    });
}
function ddRenderProfile(profile={}){
    const root=$('ddProfileFields');root.replaceChildren();const a=profile.address||{};
    root.append(node('h3','KYB — atividade e estrutura societária'));
    ddInput(root,'dd-activity','Atividade / finalidade declarada',profile.activity);
    ddInput(root,'dd-operations','Comprovação de operação',profile.operations_status||'pending',ddStatus);ddEvidence(root,'dd-operations-evidence',profile.operations_evidence);
    ddInput(root,'dd-ownership','Cadeia societária',profile.ownership_status||'partial',{partial:'Parcial / pendente',declared_complete:'Declarada completa e documentada'});ddEvidence(root,'dd-ownership-evidence',profile.ownership_evidence);
    root.append(node('h3','Endereço empresarial para comparação'));
    for(const [key,label] of Object.entries({street:'Logradouro',number:'Número',complement:'Complemento / unidade',city:'Município',state:'UF',postal_code:'CEP'}))ddInput(root,'dd-address-'+key,label,a[key]);
    ddInput(root,'dd-address-kind','Tipo de endereço declarado',a.kind||'unknown',{unknown:'Não informado',office:'Estabelecimento próprio',coworking:'Coworking / escritório virtual',accountant:'Escritório contábil',residential:'Residencial'});
    ddInput(root,'dd-address-status','Conferência de endereço',a.status||'pending',ddStatus);ddEvidence(root,'dd-address-evidence',a.evidence);
    ddInput(root,'dd-notes','Observações do dossiê',profile.notes).maxLength=4000;
    diligencePeople=profile.persons||[];ddRenderPeople();
}
$('ddAddPerson').onclick=()=>{diligencePeople=ddReadPeople();if(diligencePeople.length>=30){message('Limite de 30 pessoas por perfil.');return;}diligencePeople.push({roles:['owner']});ddRenderPeople();};
async function openDiligenceCompany(id){
    const profiles=await api('/companies/'+id+'/diligence/profiles?limit=1');if(selectedCompany?.id!==id)return;
    $('diligence').hidden=false;diligenceProfile=profiles[0]||null;ddRenderProfile(diligenceProfile?.input.profile);
    $('ddProfileStatus').textContent=diligenceProfile?'Versão salva em '+new Date(diligenceProfile.created_at).toLocaleString('pt-BR')+'. Alterações criam nova versão.':'Preencha o perfil e salve antes de analisar.';
    await ddLoadSources(true);await ddLoadHistory();
}
$('ddProfileForm').onsubmit=e=>{e.preventDefault();run(e.submitter,async()=>{
    const id=selectedCompany.id,address={};for(const key of ['street','number','complement','city','state','postal_code','kind','status'])address[key]=$('dd-address-'+key).value;
    address.evidence=ddEvidenceValue('dd-address-evidence');
    const payload={activity:$('dd-activity').value,operations_status:$('dd-operations').value,operations_evidence:ddEvidenceValue('dd-operations-evidence'),ownership_status:$('dd-ownership').value,ownership_evidence:ddEvidenceValue('dd-ownership-evidence'),address,persons:ddReadPeople(),notes:$('dd-notes').value};
    const version=await api('/companies/'+id+'/diligence/profiles','POST',payload);if(selectedCompany?.id!==id)return;diligenceProfile=version;$('ddProfileStatus').textContent='Nova versão salva em '+new Date(version.created_at).toLocaleString('pt-BR')+'. Pronta para análise.';message('Perfil KYC/KYB salvo. Escolha a base PEP e gere a análise.');
});};
async function ddLoadSources(reset=false){
    const id=selectedCompany.id;if(reset){pepOffset=0;$('ddPepSource').replaceChildren(new Option('Sem base — PEP não verificado',''));}
    const rows=await api('/pep/sources?offset='+pepOffset+'&limit=20');if(selectedCompany?.id!==id)return;
    for(const row of rows)$('ddPepSource').append(new Option(row.label+' · '+row.data_date+' · '+(row.kind==='demo'?'FICTÍCIA':'fornecida pelo usuário')+' · '+row.row_count+' linhas',row.id));$('ddMoreSources').hidden=rows.length<20;
}
$('ddMoreSources').onclick=e=>run(e.target,async()=>{pepOffset+=20;await ddLoadSources();});
$('ddPepTemplate').onclick=e=>run(e.target,async()=>{const r=await fetch('/api/pep/template',{headers:{Authorization:'Bearer '+token}});if(!r.ok)throw Error('Não foi possível baixar o modelo.');downloadDre(await r.text(),'modelo-pep.csv','text/csv');});
$('ddPepImport').onsubmit=e=>{e.preventDefault();run(e.submitter,async()=>{
    const file=$('ddPepFile').files[0];if(!file||file.size>5*1024*1024)throw Error('Escolha CSV UTF-8 de até 5 MiB.');const id=selectedCompany.id;
    const source=await api('/pep/sources','POST',{label:$('ddPepLabel').value,reference:$('ddPepReference').value,data_date:$('ddPepDate').value,kind:$('ddPepKind').value,content:await file.text()});
    if(selectedCompany?.id!==id)return;await ddLoadSources(true);$('ddPepSource').value=source.id;message('Base PEP preservada com data, autor e hash. Selecione-a para analisar.');
});};
$('ddProfileForm').addEventListener('input',()=>{$('ddProfileStatus').textContent='Há alterações no rascunho. Salve nova versão antes de gerar análise.';diligenceProfile=null;});
$('ddAddPerson').addEventListener('click',()=>{diligenceProfile=null;$('ddProfileStatus').textContent='Salve a nova versão com as pessoas vinculadas.';});
$('ddAnalyze').onclick=e=>run(e.target,async()=>{
    if(!diligenceProfile)throw Error('Salve o perfil KYC/KYB antes de analisar.');const id=selectedCompany.id;
    const report=await api('/companies/'+id+'/diligence/reports','POST',{profile_id:diligenceProfile.id,pep_source_id:$('ddPepSource').value||null,source_max_age_days:Number($('ddPepAge').value)});
    if(selectedCompany?.id!==id)return;diligenceOffset=0;await ddLoadHistory();await ddOpenReport(report.id);message('Análise preservada. Examine as pendências e revise as correspondências PEP.');
});
async function ddLoadHistory(){const id=selectedCompany.id,rows=await api('/companies/'+id+'/diligence/reports?offset='+diligenceOffset+'&limit=10');if(selectedCompany?.id!==id)return;if(!diligenceOffset)$('ddHistory').replaceChildren();if(!rows.length&&!diligenceOffset)$('ddHistory').append(node('p','Nenhuma análise KYC/KYB salva.'));for(const row of rows){const b=node('button',new Date(row.created_at).toLocaleString('pt-BR')+' · '+row.status,'secondary');b.onclick=()=>run(b,()=>ddOpenReport(row.id));$('ddHistory').append(b);}$('ddOlder').hidden=rows.length<10;}
$('ddOlder').onclick=e=>run(e.target,async()=>{diligenceOffset+=10;await ddLoadHistory();});
const ddMatch={same_unit:'Mesma unidade informada',different_units:'Mesmo imóvel, unidades diferentes',unit_unknown:'Mesmo imóvel, complemento ausente',postal_conflict:'Mesmo logradouro/número, mas CEP divergente'};
const ddBasis={cpf_exact:'CPF completo coincidente; confirmar identidade',name_cpf_conflict:'Nome coincidente, CPF divergente',name_masked_cpf:'Nome e dígitos visíveis do CPF coincidentes',name_only:'Somente nome coincidente — possível homônimo'};
const ddPeriod={unknown_dates:'Datas insuficientes para determinar período',past_exposure:'Fim de exposição informado já passou',future_start:'Início informado no futuro',within_source_period:'Dentro do período informado na base'};
async function ddOpenReport(id){
    const r=await api('/diligence/reports/'+id);if(selectedCompany?.id!==r.company_id)return;diligenceReport=r;$('diligenceResult').hidden=false;
    const root=$('ddResults');root.replaceChildren(node('h3',r.assessment.status),node('p',(r.input.demo?'DEMONSTRAÇÃO FICTÍCIA · ':'')+new Date(r.created_at).toLocaleString('pt-BR')));
    const source=r.input.pep_source;root.append(node('p',source?'Base PEP: '+source.label+' · Data '+source.data_date+' · '+source.reference+' · '+(source.kind==='demo'?'FICTÍCIA':'Fornecida pelo usuário'):'PEP não verificado: nenhuma base selecionada.','notice'));
    root.append(node('h3','KYB — pendências da empresa'));for(const finding of r.assessment.kyb_findings)root.append(node('p',finding,'notice'));
    root.append(node('h3','Coincidências de endereço'),node('p','Comparados '+r.input.compared_profiles+' perfis de outras empresas da mesma organização.'));
    if(!r.assessment.address_matches.length)root.append(node('p','Nenhuma coincidência pelas regras locais. Isso não confirma ocupação nem regularidade.'));
    for(const m of r.assessment.address_matches)root.append(node('p',ddMatch[m.match_type]+' · '+m.company_name+' · CNPJ '+m.cnpj+' · '+m.address.street+', '+m.address.number+' · Complemento: '+(m.address.complement||'não informado')+' · Tipo declarado: '+m.address.kind));
    $('ddCandidate').replaceChildren(new Option('Revisão geral do dossiê',''));
    for(const person of r.assessment.kyc){const section=node('section','','row');section.append(node('h3','KYC — '+person.name),node('p',person.roles.map(role=>ddRoles[role]).join(', ')+' · Identidade: '+ddStatus[person.identity_status]));
        for(const pending of person.pending)section.append(node('p',pending,'notice'));
        if(person.pep.status==='no_match_in_source')section.append(node('p','Sem correspondência nesta base e nesta execução. Não equivale a pessoa não PEP.'));
        for(const candidate of person.pep.candidates){const entry=candidate.entry;section.append(node('p','Candidato '+(candidate.index+1)+': '+entry.name+' · '+entry.role+' · '+entry.agency),node('p',ddBasis[candidate.basis]+' · '+ddPeriod[candidate.period_status]+' · Início '+(entry.start||'não informado')+' · Fim de exposição '+(entry.exposure_end||'não informado')));$('ddCandidate').append(new Option(person.name+' — '+entry.role+' · linha '+entry.row,person.person_index+':'+candidate.index));}
        root.append(section);
    }
    root.append(node('h3','Escopo e limites'));for(const limit of r.assessment.limitations)root.append(node('p',limit,'muted'));
    $('ddEvidence').textContent=JSON.stringify(r.input,null,2);$('ddHash').textContent='SHA-256 das entradas: '+r.evidence_sha256;$('ddReviewForm').reset();
    $('ddReviews').replaceChildren(...r.reviews.map(review=>{const box=node('div','','review'),v=review.input;box.append(node('strong',({request_information:'Informações solicitadas',record_review:'Conferência registrada',investigate:'Diligência aprofundada'})[v.decision]),node('p',v.rationale),node('p','Resolução PEP: '+({not_assessed:'não avaliada',unresolved:'pendente',confirmed:'identidade confirmada pelo analista',false_positive:'falso positivo justificado'})[v.pep_resolution]+(v.person_index!==null?' · Pessoa '+(v.person_index+1)+' / candidato '+(v.candidate_index+1):'')),node('p',v.evidence_reference),node('small',new Date(review.created_at).toLocaleString('pt-BR')+' · Analista '+review.user_id));return box;}));
}
$('ddReviewForm').onsubmit=e=>{e.preventDefault();run(e.submitter,async()=>{const ids=$('ddCandidate').value.split(':'),id=diligenceReport.id;await api('/diligence/reports/'+id+'/reviews','POST',{decision:$('ddDecision').value,rationale:$('ddRationale').value,person_index:ids[0]?Number(ids[0]):null,candidate_index:ids[0]?Number(ids[1]):null,pep_resolution:$('ddResolution').value,evidence_reference:$('ddResolutionEvidence').value});await ddOpenReport(id);message('Revisão acrescentada ao histórico. O resultado original foi preservado.');});};
$('ddExport').onclick=()=>{if(diligenceReport)downloadDre(JSON.stringify(diligenceReport,null,2),'kyc-kyb-'+diligenceReport.id+'.json','application/json');};
