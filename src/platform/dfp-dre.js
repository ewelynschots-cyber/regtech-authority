// A DFP mantém suas contas e sinais; não preenche o formulário gerencial.
let dfpExtraction=null,dfpGeneration=0;
function resetDfp(){dfpGeneration++;dfpExtraction=null;$('dfpForm').hidden=true;$('dfpForm').reset();for(const id of ['dfpStatus','dfpMeta','dfpPeriods','dfpPreview'])$(id).replaceChildren();}
$('extractPage').addEventListener('input',resetDfp);
function renderDfpChecks(container,checks){
    container.append(node('h3','Conciliação aritmética'));
    for(const c of checks){
        const text='Conta '+c.account+' = '+c.formula+' · '+(c.status==='unavailable'?'Não calculada: falta '+c.missing.join(', '):
            'Informado: '+brl(c.reported)+' · Calculado: '+brl(c.calculated)+' · Diferença: '+brl(c.difference)+(c.status==='match'?' · Confere':' · Divergência'));
        container.append(node('p',text,c.status==='match'?'muted':'notice'));
    }
}
$('extractDreButton').onclick=e=>run(e.target,async()=>{
    const documentSource=selectedDocument,page=Number($('extractPage').value);
    if(!documentSource||!Number.isInteger(page)||page<1||page>documentSource.pages)throw Error('Informe uma página existente no PDF.');
    resetDfp();const generation=dfpGeneration;
    $('dfpStatus').textContent='Lendo somente a página '+page+'…';
    let extraction;
    try{extraction=await api('/documents/'+documentSource.id+'/extract-dre?page='+page,'POST');}
    catch(error){if(generation===dfpGeneration)$('dfpStatus').textContent=error.message;throw error;}
    if(generation!==dfpGeneration||selectedDocument?.id!==documentSource.id||selectedCompany?.id!==documentSource.company_id)return;
    const result=extraction.result;$('dfpStatus').textContent=result.message;
    if(result.status!=='ready')return;
    dfpExtraction=extraction;
    $('dfpMeta').textContent=documentSource.filename+' · Página '+result.page+' · DFs '+result.scope+' · Origem: '+result.source_unit+' · Conversão × '+result.multiplier;
    $('dfpReference').value=('DRE DFs '+result.scope+' · '+documentSource.filename+' · p. '+result.page).slice(0,200);
    result.periods.forEach((period,index)=>{
        const section=node('section');section.append(node('h3',period.column),node('p',period.start+' a '+period.end));
        for(const row of result.rows){
            const field=document.createElement('input');field.id='dfp-'+index+'-'+row.account;field.type='text';field.inputMode='decimal';field.required=true;
            field.pattern='-?[0-9]+([,.][0-9]{1,2})?';field.value=row.values[index].replace('.',',');
            field.title='Reais, com sinal e sem separador de milhares.';
            const label=node('label',row.account+' · '+row.label+' (R$)');label.htmlFor=field.id;
            section.append(label,field,node('small','Original: '+row.source_values[index]+' ('+result.source_unit+')'));
        }
        $('dfpPeriods').append(section);
    });
    for(const period of result.preview.periods){const section=node('section');section.append(node('h3',period.start+' a '+period.end));renderDfpChecks(section,period.reconciliation);$('dfpPreview').append(section);}
    $('dfpForm').hidden=false;
});
// Qualquer ajuste exige nova confirmação explícita.
$('dfpForm').addEventListener('input',e=>{if(e.target.id!=='dfpConfirmed')$('dfpConfirmed').checked=false;});
$('dfpForm').onsubmit=e=>{e.preventDefault();run(e.submitter,async()=>{
    if(!dfpExtraction||!$('dfpConfirmed').checked)throw Error('Confira os dados e marque a confirmação antes de salvar.');
    const id=selectedCompany.id,extraction=dfpExtraction,generation=dfpGeneration;
    const values=extraction.result.periods.map((_,i)=>Object.fromEntries(extraction.result.rows.map(row=>[row.account,$('dfp-'+i+'-'+row.account).value.trim().replace(',','.')]))) ;
    const report=await api('/companies/'+id+'/dre/dfp','POST',{extraction_id:extraction.id,reference:$('dfpReference').value,notes:$('dfpNotes').value,confirmed:true,values});
    if(selectedCompany?.id!==id||generation!==dfpGeneration)return;
    resetDfp();$('dfpStatus').textContent='DRE preservada. Consulte o relatório e registre sua revisão.';
    dreOffset=0;await loadDreHistory();await openDre(report.id);await loadCapitalDres(true);
    $('dreReport').scrollIntoView({behavior:'smooth',block:'start'});
    message('DRE do PDF salva com evidência original, ajustes e conciliações. Registre sua revisão.');
});};
