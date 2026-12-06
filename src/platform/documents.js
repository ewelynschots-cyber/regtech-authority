let selectedDocument=null,documentOffset=0;
const documentDecisions={examined:'Examinado pelo analista',request_information:'Esclarecimentos solicitados'};
function resetDocuments(){resetDfp();selectedDocument=null;documentOffset=0;companyDocuments=[];$('extractResults').replaceChildren();$('documents').hidden=true;$('documentDetail').hidden=true;$('documentForm').reset();$('documentReviewForm').reset();for(const id of ['documentList','documentMeta','documentHash','documentReviews'])$(id).replaceChildren();}
async function openDocumentsCompany(id){if(selectedCompany?.id!==id)return;$('documents').hidden=false;await loadDocuments();}
async function loadDocuments(){const id=selectedCompany.id;const rows=await api('/companies/'+id+'/documents?offset='+documentOffset+'&limit=100');if(selectedCompany?.id!==id)return;if(documentOffset===0){companyDocuments=[];$('documentList').replaceChildren();}companyDocuments.push(...rows);if(!companyDocuments.length)$('documentList').append(node('p','Nenhum PDF preservado.','muted'));for(const d of rows){const b=node('button',d.filename+' · '+d.pages+' páginas','secondary');b.onclick=()=>run(b,()=>openDocument(d.id));$('documentList').append(b);}$('documentMore').hidden=rows.length<100;renderCapitalRecords();}
$('documentMore').onclick=e=>run(e.target,async()=>{documentOffset+=100;await loadDocuments();});
$('documentForm').onsubmit=e=>{e.preventDefault();run(e.submitter,async()=>{const file=$('documentFile').files[0];if(!file||!file.name.toLowerCase().endsWith('.pdf'))throw Error('Escolha um PDF.');if(file.size>20*1024*1024)throw Error('O PDF deve ter até 20 MiB.');const companyId=selectedCompany.id;const response=await fetch('/api/companies/'+companyId+'/documents?filename='+encodeURIComponent(file.name),{method:'POST',headers:{Authorization:'Bearer '+token,'Content-Type':'application/pdf'},body:file});if(!response.ok){if(response.status===401)reset();let error={};try{error=await response.json();}catch{}throw Error(typeof error.detail==='string'?error.detail:'Não foi possível preservar o PDF.');}const d=await response.json();if(selectedCompany?.id!==companyId)return;$('documentForm').reset();documentOffset=0;await loadDocuments();await openDocument(d.id);message('PDF original preservado. Examine o documento e registre a conferência.');});};
async function downloadDocument(id){const response=await fetch('/api/documents/'+id+'/download',{headers:{Authorization:'Bearer '+token}});if(!response.ok){if(response.status===401)reset();let error={};try{error=await response.json();}catch{}throw Error(error.detail||'Não foi possível baixar o arquivo.');}const blob=await response.blob(),url=URL.createObjectURL(blob),a=document.createElement('a');a.href=url;a.download=companyDocuments.find(d=>d.id===id)?.filename||'documento-'+id+'.pdf';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);}
async function openDocument(id){const d=await api('/documents/'+id);if(selectedCompany?.id!==d.company_id)return;selectedDocument=d;resetDfp();$('extractResults').replaceChildren();$('extractPage').value='1';$('extractPage').max=d.pages;$('documentDetail').hidden=false;$('documentMeta').textContent=d.filename+' · '+d.pages+' páginas · '+d.size+' bytes · '+new Date(d.created_at).toLocaleString('pt-BR');$('documentHash').textContent='SHA-256 do original: '+d.sha256;$('documentPage').max=d.pages;$('documentReviewForm').reset();$('documentReviews').replaceChildren(...d.reviews.map(r=>{const el=node('div','','review');el.append(node('strong',documentDecisions[r.decision]),node('p',r.rationale),node('small',(r.page?'Página '+r.page+' · ':'')+new Date(r.created_at).toLocaleString('pt-BR')+' · Analista '+r.user_id));return el;}));if(!d.reviews.length)$('documentReviews').append(node('p','Conferência manual pendente.','notice'));}
$('documentDownload').onclick=e=>run(e.target,()=>downloadDocument(selectedDocument.id));
$('documentReviewForm').onsubmit=e=>{e.preventDefault();run(e.submitter,async()=>{const id=selectedDocument.id;await api('/documents/'+id+'/reviews','POST',{decision:$('documentDecision').value,rationale:$('documentRationale').value,page:$('documentPage').value?Number($('documentPage').value):null});await openDocument(id);message('Conferência registrada. Análises de capital já salvas preservam o estado documental da data de criação.');});};

$('extractButton').onclick=e=>run(e.target,async()=>{
    const d=selectedDocument,page=Number($('extractPage').value);
    if(!Number.isInteger(page)||page<1||page>d.pages)throw Error('Informe uma página existente no PDF.');
    const extraction=await api('/documents/'+d.id+'/extract?page='+page,'POST');
    if(selectedDocument?.id!==d.id)return;
    const result=extraction.result;
    $('extractResults').replaceChildren(node('p',result.message,'notice'),node('p',result.limitations,'muted'));
    for(const balance of result.accounting_balances||[]){
        const section=node('section','','row');
        section.append(node('h3','Saldo contábil: '+brl(balance.capital)),
            node('p','Data do balanço: '+balance.reporting_date+' · DFs '+balance.scope+' · Página '+page),
            node('p','Conta '+balance.account+' · Valor original: '+balance.source_value+' ('+balance.source_unit+') · Conversão para reais: × '+balance.multiplier),
            node('p',balance.excerpt),
            node('p','Confira o saldo e a coluna no PDF original. Este saldo não preenche o histórico de atos: a data do balanço não comprova a vigência de uma alteração societária.','notice'));
        $('extractResults').append(section);
    }
    for(const suggestion of result.suggestions){
        const section=node('section','','row');
        section.append(node('h3','Valor candidato: '+brl(suggestion.capital)+' · Página '+page),node('p',suggestion.excerpt),node('p',suggestion.warning,'notice'));
        if(suggestion.date_candidates.length)section.append(node('p','Datas próximas no texto (não confirmadas como vigência): '+suggestion.date_candidates.join(', ')));
        const prefix='suggestion-'+suggestion.index;
        const value=document.createElement('input');value.id=prefix+'-value';value.value=suggestion.capital.replace('.',',');value.inputMode='decimal';
        const valueLabel=node('label','Capital social total conferido (R$)');valueLabel.htmlFor=value.id;
        const day=document.createElement('input');day.id=prefix+'-date';day.type='date';
        const dayLabel=node('label','Data de vigência conferida no documento');dayLabel.htmlFor=day.id;
        const check=document.createElement('input');check.type='checkbox';check.id=prefix+'-confirmed';check.style.width='auto';
        const checkLabel=node('label','Conferi o valor, a vigência e a página no original.');checkLabel.htmlFor=check.id;
        const button=node('button','Confirmar e preencher rascunho de capital','secondary');button.type='button';
        button.onclick=()=>run(button,async()=>{
            if(selectedDocument?.id!==d.id||selectedCompany?.id!==d.company_id)throw Error('Abra novamente o documento da empresa selecionada.');
            if(!check.checked||!day.value||!/^[0-9]+([,.][0-9]{1,2})?$/.test(value.value))throw Error('Confira o valor e a data e marque a confirmação.');
            let index=-1;
            for(let i=0;i<capitalCount;i++)if(['effective_date','capital','reference','excerpt','origin_reference','document_id','page'].every(k=>!$('capital-'+i+'-'+k).value)&&$('capital-'+i+'-origin').value==='unknown'){index=i;break;}
            if(index<0){if(capitalCount>=20)throw Error('O formulário já tem 20 registros.');index=capitalCount++;renderCapitalRecords();}
            if(!companyDocuments.some(x=>x.id===d.id)){companyDocuments.push(d);renderCapitalRecords();}
            const values={capital:value.value.replace(',','.'),effective_date:day.value,reference:d.filename+' · Página '+page,excerpt:suggestion.excerpt,document_id:d.id,page:String(page)};
            for(const [key,v] of Object.entries(values))$('capital-'+index+'-'+key).value=v;
            capitalExtractionSources[index]={extraction_id:extraction.id,suggestion_index:suggestion.index};
            message('Sugestão conferida inserida no registro '+(index+1)+'. Revise o formulário e use Salvar análise de capital para preservar.');
            button.hidden=true;
        });
        section.append(valueLabel,value,dayLabel,day,checkLabel,check,button);$('extractResults').append(section);
    }
});
