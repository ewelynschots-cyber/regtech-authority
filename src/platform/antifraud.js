let afReport=null,afOffset=0,afGeneration=0;
const afChecks={operations:'Capacidade operacional',ownership:'Controle societário e beneficiário final',representative:'Poderes do representante',payment:'Titularidade e instrução de pagamento'};
const afKinds={diligence:'Diligência KYC/KYB',dre:'DRE',capital:'Histórico de capital'};
let afSourceOffsets={diligence:0,dre:0,capital:0};
function resetAntifraud(){afGeneration++;afReport=null;afOffset=0;afSourceOffsets={diligence:0,dre:0,capital:0};$('antifraud').hidden=true;$('afResult').hidden=true;$('afForm').reset();$('afReviewForm').reset();for(const id of ['afFields','afSources','afHistory','afResults','afEvidence','afReviews','afExportContent'])$(id).replaceChildren();}
function afRender(){
    const root=$('afFields');root.replaceChildren();
    const panel=node('fieldset','');
    panel.append(node('legend','Conferência econômica e documental (opcional)'));
    for(const [id,label] of [['esc','A instituição que realiza a análise é uma ESC'],['denial','O emissor negou a emissão do documento']]){
        const wrap=node('label',''), check=document.createElement('input');
        check.type='checkbox';check.id='af-'+id;wrap.append(check,label);panel.append(wrap);
    }
    panel.append(node('p','Compare totais do mesmo objeto, período e quantidade. Use vírgula para centavos, sem separador de milhares.'));
    for(const [id,label] of [['invoice','Total faturado (R$)'],['benchmark','Referência de mercado (R$)']]){
        const field=ddInput(panel,'af-'+id,label,'');
        field.inputMode='decimal';field.pattern='[0-9]+([,.][0-9]{1,2})?';
    }
    ddInput(panel,'af-reference','Fontes, datas e documentos (mínimo de 10 caracteres se houver valores ou negativa)','').maxLength=500;
    root.append(panel);
    afIntegrated(root);
    const purpose=ddInput(root,'af-purpose','Objeto da contratação (mínimo de 10 caracteres)');purpose.required=true;purpose.minLength=10;purpose.maxLength=2000;
    for(const [id,label,value] of [['value','Valor total do contrato (R$)',''],['advance','Adiantamento previsto (R$)','0']]){const el=ddInput(root,'af-'+id,label,value);el.required=true;el.inputMode='decimal';el.pattern='[0-9]+([,.][0-9]{1,2})?';el.title='Sem separador de milhares; até duas casas decimais.';}
    ddInput(root,'af-start','Início previsto do contrato','',null,'date').required=true;
    ddInput(root,'af-end','Fim previsto do contrato','',null,'date').required=true;
    ddInput(root,'af-beneficiary','CNPJ do destinatário do pagamento (opcional)').maxLength=18;
    const age=ddInput(root,'af-age','Idade máxima das evidências (dias; parâmetro operacional)','365',null,'number');age.min=1;age.max=3650;age.required=true;
    for(const [key,label] of Object.entries(afChecks)){
        const section=document.createElement('details');section.append(node('summary',label+' — conferência documental'));
        ddInput(section,'af-'+key+'-status',label+' — situação','pending',{pending:'Pendente',reviewed:'Conferido documentalmente',inconsistent:'Inconsistência declarada'});
        ddEvidence(section,'af-'+key);
        ddInput(section,'af-'+key+'-date',label+' — data da conferência','',null,'date');
        const independent=document.createElement('input');independent.type='checkbox';independent.id='af-'+key+'-independent';independent.style.width='auto';
        const l=node('label',label+' — confirmei por fonte independente e preservei o suporte');l.htmlFor=independent.id;l.prepend(independent);section.append(l);root.append(section);
    }
    ddInput(root,'af-notes','Observações da triagem antifraude').maxLength=4000;
    const sources=$('afSources');sources.replaceChildren();
    for(const [kind,label] of Object.entries(afKinds)){
        ddInput(sources,'af-source-'+kind,label+' a vincular','',{'':'Não vincular — informação ausente'});
        const more=node('button','Mais relatórios de '+label,'secondary');more.type='button';more.id='af-more-'+kind;more.hidden=true;
        more.onclick=()=>run(more,async()=>{await afLoadSource(kind,false);});sources.append(more);
    }
}
function afRefreshDocuments(){
    afPdfOptions();
    for(const key of Object.keys(afChecks)){
        const select=$('af-'+key+'-document');if(!select)continue;const value=select.value;
        select.replaceChildren(new Option('Sem PDF',''),...companyDocuments.map(d=>new Option(d.filename,d.id)));
        if(value&&!companyDocuments.some(d=>d.id===value))select.append(new Option('PDF preservado · '+value,value));select.value=value;
    }
}
async function afLoadSource(kind,reset){
    const id=selectedCompany.id,generation=afGeneration,offset=reset?0:afSourceOffsets[kind];
    const rows=await api('/companies/'+id+'/antifraud/sources/'+kind+'?offset='+offset+'&limit=20');
    if(selectedCompany?.id!==id||generation!==afGeneration)return;
    const select=$('af-source-'+kind),previous=select.value;
    if(reset)select.replaceChildren(new Option('Não vincular — informação ausente',''));
    for(const row of rows)if(!Array.from(select.options).some(o=>o.value===row.id))select.append(new Option(row.label+' · '+new Date(row.created_at).toLocaleString('pt-BR'),row.id));
    if(reset&&previous&&!Array.from(select.options).some(o=>o.value===previous))select.append(new Option('Seleção anterior · '+previous,previous));
    select.value=previous;afSourceOffsets[kind]=offset+rows.length;$('af-more-'+kind).hidden=rows.length<20;
}
async function openAntifraudCompany(id){if(selectedCompany?.id!==id)return;$('antifraud').hidden=false;afRender();await Promise.all(Object.keys(afKinds).map(k=>afLoadSource(k,true)));if(selectedCompany?.id===id)await afLoadHistory();}
$('afRefresh').onclick=e=>run(e.target,async()=>{afRefreshDocuments();await Promise.all(Object.keys(afKinds).map(k=>afLoadSource(k,true)));message('Listas atualizadas. Confira as versões selecionadas antes de gerar a triagem.');});
$('afForm').onsubmit=e=>{e.preventDefault();run(e.submitter,async()=>{
    const id=selectedCompany.id,generation=afGeneration;
    const payload={contract:{purpose:$('af-purpose').value,value:$('af-value').value.replace(',','.'),advance:$('af-advance').value.replace(',','.'),start:$('af-start').value,end:$('af-end').value,beneficiary_cnpj:$('af-beneficiary').value||null},max_age_days:Number($('af-age').value),notes:$('af-notes').value};
    const money=id=>$(id).value.trim().replace(',','.')||null;
    Object.assign(payload,{esc_operator:$('af-esc').checked,issuer_denial:$('af-denial').checked,
        invoice_total:money('af-invoice'),benchmark_total:money('af-benchmark'),comparison_reference:$('af-reference').value.trim()});
    for(const key of Object.keys(afChecks))payload[key]={status:$('af-'+key+'-status').value,evidence:ddEvidenceValue('af-'+key),checked_on:$('af-'+key+'-date').value||null,independent:$('af-'+key+'-independent').checked};
    for(const key of Object.keys(afKinds))payload[key+'_id']=$('af-source-'+key).value||null;
    payload.ledger_document=$('af-docref').value.trim();
    payload.external_check=$('af-external').checked;
    payload.extraction_id=$('af-candidates').dataset.extraction||null;
    [payload.ledger_csv,payload.nfe_xml]=await Promise.all([afText('af-book',500000),afText('af-xml',1000000)]);
    if(generation!==afGeneration||selectedCompany?.id!==id)return;
    const r=await api('/companies/'+id+'/antifraud','POST',payload);if(selectedCompany?.id!==id||generation!==afGeneration)return;
    afOffset=0;await afLoadHistory();await afOpen(r.id);message('Triagem antifraude preservada. Examine sinais, fontes e pendências; não há aprovação automática.');
});};
async function afLoadHistory(){
    const id=selectedCompany.id,generation=afGeneration,rows=await api('/companies/'+id+'/antifraud?offset='+afOffset+'&limit=10');
    if(selectedCompany?.id!==id||generation!==afGeneration)return;if(!afOffset)$('afHistory').replaceChildren();
    if(!rows.length&&!afOffset)$('afHistory').append(node('p','Nenhuma triagem antifraude registrada.'));
    for(const row of rows){const b=node('button',new Date(row.created_at).toLocaleString('pt-BR')+' · '+row.status,'secondary');b.onclick=()=>run(b,()=>afOpen(row.id));$('afHistory').append(b);}$('afOlder').hidden=rows.length<10;
}
$('afOlder').onclick=e=>run(e.target,async()=>{afOffset+=10;await afLoadHistory();});
async function afOpen(id){
    const generation=afGeneration,r=await api('/antifraud/'+id);if(selectedCompany?.id!==r.company_id||generation!==afGeneration)return;
    afReport=r;$('afResult').hidden=false;const root=$('afResults'),a=r.assessment;root.replaceChildren();
    root.append(node('h3','Resultado original: '+a.status),node('p',(r.input.demo?'DEMONSTRAÇÃO FICTÍCIA · ':'')+new Date(r.created_at).toLocaleString('pt-BR')),
        node('p',r.input.request.contract.purpose),node('p','Contrato: '+brl(r.input.request.contract.value)+' · Adiantamento: '+brl(r.input.request.contract.advance)+' · '+r.input.request.contract.start+' a '+r.input.request.contract.end));
    afSummary(root,r);
    const labels={inconsistency:'Divergências',combined:'Sinais combinados',gap:'Pendências',context:'Contexto'};
    root.append(node('p',Object.entries(labels).map(([k,v])=>v+': '+a.counts[k]).join(' · '),'notice'));
    if(a.esc_guidance)root.append(node('p',a.esc_guidance));
    const follow=r.follow_up||{pending:a.findings.length,explained:0,investigate:0};
    root.append(node('h3','Acompanhamento dos sinais'),node('p','Pendentes: '+follow.pending+' · Esclarecidos com evidência: '+follow.explained+' · Em investigação: '+follow.investigate,'notice'),node('p','O esclarecimento registra a avaliação do analista. Não apaga o sinal original nem aprova a contratação.'));
    const plan=r.investigation_plan;
    if(plan){
        const panel=node('section','','row');
        panel.append(node('h3','Plano de diligência'),node('p','Atualizado ao abrir ou exportar. O hash original cobre a triagem inicial.','muted'));
        if(!plan.steps.length)panel.append(node('p','Nenhum sinal em aberto nesta triagem.'));
        for(const step of plan.steps){
            const detail=document.createElement('details');
            detail.append(node('summary',step.title),node('p',step.action));
            const list=document.createElement('ul');
            for(const i of step.finding_indexes)list.append(node('li',a.findings[i].title));
            detail.append(list);panel.append(detail);
        }
        const payee=plan.beneficiary;
        if(payee)panel.append(node('p','Beneficiário '+payee.cnpj+' • '+(payee.name?
            'Cadastro interno localizado: '+payee.name+'. Verifique o vínculo com a contratada.':
            'Sem cadastro nesta organização. Solicite documentação antes de pagar.')));
        if(payee?.relationships){
            const rel=payee.relationships;
            panel.append(node('h3','Vínculos entre contratada e beneficiária'),
                node('p','Comparação dos últimos perfis internos e das redes declaradas. Confirme a identidade e a data das fontes. Uma coincidência não comprova controle, propriedade atual ou fraude.','muted'));
            for(const item of rel.matches){
                panel.append(node('strong',item.title));
                if(item.roles)panel.append(node('p',item.name+' · Contratada: '+item.roles[0]+' · Beneficiária: '+item.roles[1]));
            }
            for(const net of rel.networks){
                const group=document.createElement('details');
                group.append(node('summary',(net.case_reference||'Rede patrimonial')+' · '+net.links.length+' vínculo(s)'),
                    node('p','Investigação '+net.id+' · '+new Date(net.created_at).toLocaleDateString('pt-BR')));
                for(const link of net.links){
                    group.append(node('strong',link.title),
                        dossierTable(['Origem','Relação','Destino','Fontes'],link.path.map(e=>[e.origin,e.relation,e.target,e.sources.join(', ')])));
                }
                panel.append(group);
            }
            if(!rel.matches.length&&!rel.networks.some(n=>n.links.length))
                panel.append(node('p','Sem coincidências no recorte disponível. Vínculos externos permanecem por verificar.'));
            for(const warning of rel.warnings)panel.append(node('p',warning,'notice'));
            for(const profile of rel.profiles)panel.append(node('p',profile.side+' · Perfil '+profile.id+' · '+new Date(profile.created_at).toLocaleString('pt-BR'),'muted'));
        }
        panel.append(node('h3','Alertas de PLD/FT pelo CNPJ da contratada'));
        if(plan.alerts.length){
            panel.append(node('p','Confira se as datas e os valores correspondem ao contrato. O CNPJ em comum não comprova essa relação.'));
            for(const alert of plan.alerts)panel.append(node('p',alert.label+' · '+new Date(alert.created_at).toLocaleDateString('pt-BR')+
                (alert.case_id?' · Caso '+alert.case_id:' · Alerta aberto '+alert.id)));
        }else panel.append(node('p','Nenhum alerta aberto ou em caso localizado neste recorte. Isso não atesta regularidade.'));
        if(plan.truncated)panel.append(node('p','Resultado parcial. Foram examinados os 100 registros candidatos mais recentes.'));
        if(plan.integrity_exclusions)panel.append(node('p','Registros excluídos por falha de integridade: '+plan.integrity_exclusions));
        root.append(panel);
    }
    root.append(node('h3','Fontes e cobertura'));
    for(const [key,label] of Object.entries(afKinds)){const source=r.input.sources[key];root.append(node('p',label+': '+(source?(source.input.reference||source.input.title||source.assessment.status)+' · '+new Date(source.created_at).toLocaleString('pt-BR'):'não vinculada')));}
    for(const check of a.coverage.filter(c=>c.checked_on!==undefined))root.append(node('p',check.area+': '+ddStatus[check.status]+' · Fonte independente declarada: '+(check.independent_declared?'sim':'não')+' · '+(check.checked_on||'sem data')+(check.stale?' · conferência antiga':'')));
    if(a.financial_context){const f=a.financial_context;root.append(node('h3','Contexto financeiro'),node('p',f.scope+' · '+f.start+' a '+f.end+' · Receita: '+brl(f.net_revenue)+' · Resultado: '+brl(f.net_profit)),node('p',f.comparison_available?'Contrato / receita de um exercício: '+f.contract_to_revenue+' vezes. Prazos podem ser diferentes.':'Razão contrato / receita indisponível para este escopo ou período.'));}
    for(const [category,label] of Object.entries(labels)){
        root.append(node('h3',label));const findings=a.findings.filter(f=>f.category===category);
        if(!findings.length)root.append(node('p','Nenhum item nas regras desta versão. Isso não comprova regularidade.','muted'));
        for(const f of findings){const box=node('section','','row');box.append(node('h3',f.title));
            if(Array.isArray(f.observed)){for(const item of f.observed)box.append(node('p',item.account?'Período '+item.period+' · Conta '+item.account+' · Diferença '+brl(item.difference):item.message||'Movimento '+(item.change_index+1)+' requer conferência no histórico de capital.'));}
            else box.append(node('p',f.observed));
            box.append(node('p','Próxima ação: '+f.action),node('small','Fonte: '+({...afChecks,...afKinds,integrated:'Conciliação integrada',contract:'Contexto do contrato','diligence.registry':'Consulta cadastral preservada'})[f.source]));afFindingControls(box,r,a.findings.indexOf(f));root.append(box);}
    }
    root.append(node('h3','Limites da triagem'));for(const text of a.limitations)root.append(node('p',text,'muted'));
    $('afEvidence').textContent=JSON.stringify(r.input,null,2);$('afHash').textContent='SHA-256 de entradas e resultado: '+r.evidence_sha256;
    $('afExportContent').textContent=JSON.stringify(r,null,2);$('afReviewForm').reset();
    $('afReviews').replaceChildren(...r.reviews.map(review=>{const box=node('div','','review');box.append(node('strong',({request_information:'Solicitar informações',investigate:'Aprofundar diligência',record_review:'Conferência registrada'})[review.input.decision]),node('p',review.input.rationale),node('p',review.input.evidence_reference),node('small',new Date(review.created_at).toLocaleString('pt-BR')+' · Analista '+review.user_id));return box;}));
}
$('afDecision').after(node('p','Ao registrar “Aprofundar diligência”, todos os sinais ainda pendentes passam para investigação. Os esclarecidos mantêm suas evidências.','muted'));
$('afReviewForm').onsubmit=e=>{e.preventDefault();run(e.submitter,async()=>{if(!afReport)throw Error('Abra um relatório.');const id=afReport.id;await api('/antifraud/'+id+'/reviews','POST',{decision:$('afDecision').value,rationale:$('afRationale').value,evidence_reference:$('afReviewEvidence').value});await afOpen(id);message('Revisão antifraude acrescentada. O relatório original permanece preservado.');});};
$('afExport').onclick=e=>run(e.target,async()=>{if(!afReport)return;const id=afReport.id,r=await api('/antifraud/'+id+'/export');downloadDre(JSON.stringify(r,null,2),'antifraude-'+id+'.json','application/json');message('Download solicitado. O conteúdo também está disponível em “JSON completo para conferência”.');});

const afFindingStatuses={pending:'Pendente',explained:'Esclarecido com evidência',investigate:'Encaminhado para investigação'};
function afFindingControls(box,report,index){
    const state=(report.finding_states||[]).find(s=>s.finding_index===index)||{status:'pending',revision:0,history:[]};
    box.append(node('p','Acompanhamento: '+afFindingStatuses[state.status],'badge'));
    const details=document.createElement('details');details.append(node('summary','Revisar este sinal'));
    const form=document.createElement('form'),prefix='af-finding-'+index;
    ddInput(form,prefix+'-status','Situação do sinal',state.status,afFindingStatuses);
    const label=node('label','Justificativa da revisão do sinal'),reason=document.createElement('textarea');reason.id=prefix+'-reason';reason.required=true;reason.minLength=10;reason.maxLength=4000;label.htmlFor=reason.id;form.append(label,reason);
    ddEvidence(form,prefix);
    form.append(node('p','Para esclarecer: vincule PDF da empresa, página e referência com pelo menos 10 caracteres. Para reabrir ou investigar: justifique o encaminhamento.','muted'));
    const save=node('button','Registrar acompanhamento do sinal');save.type='submit';form.append(save);
    form.onsubmit=e=>{e.preventDefault();run(save,async()=>{
        const generation=afGeneration;
        if(afReport?.id!==report.id||selectedCompany?.id!==report.company_id)throw Error('Reabra o relatório da empresa antes de revisar.');
        await api('/antifraud/'+report.id+'/findings/'+index+'/reviews','POST',{
            status:$(prefix+'-status').value,rationale:reason.value,evidence:ddEvidenceValue(prefix),expected_revision:state.revision});
        if(generation!==afGeneration||afReport?.id!==report.id)return;
        await afOpen(report.id);message('Acompanhamento registrado. O sinal original e as revisões anteriores foram preservados.');
    });};
    details.append(form);box.append(details);
    const history=document.createElement('details');history.append(node('summary','Histórico deste sinal ('+state.history.length+')'));
    if(!state.history.length)history.append(node('p','Nenhuma revisão registrada; acompanhamento inicial pendente.'));
    for(const entry of state.history){const section=node('div','','review'),review=entry.input.review;
        section.append(node('strong',afFindingStatuses[review.status]),node('p',review.rationale),node('small',new Date(entry.created_at).toLocaleString('pt-BR')+' · Analista '+entry.user_id));
        if(entry.input.general_review_id)section.append(node('small','Encaminhado pela revisão geral '+entry.input.general_review_id));
        if(review.evidence.reference)section.append(node('p',review.evidence.reference));
        if(entry.input.document){section.append(node('p',entry.input.document.filename+' · Página '+review.evidence.page));const b=node('button','Baixar PDF de suporte','secondary');b.type='button';b.onclick=()=>run(b,()=>downloadDocument(entry.input.document.id));section.append(b);}
        history.append(section);
    }
    box.append(history);
}

function afIntegrated(root){
    const box=node('fieldset','');root.append(box);
    box.append(node('legend','Conciliação contábil, fiscal e documental'));
    box.append(node('p','Use arquivos UTF-8 da mesma operação. O relatório guarda o resultado e o hash do texto processado. Preserve os originais.','muted'));
    const book=ddInput(box,'af-book','Diário CSV · até 5.000 linhas','',null,'file');book.accept='.csv';
    const model=node('button','Baixar modelo de diário','secondary');model.type='button';
    model.onclick=()=>downloadDre('entry_id,date,account,debit,credit,counterparty,document_id\n','diario.csv','text/csv');
    box.append(model,node('p','Use ponto decimal, data AAAA-MM-DD e apenas as partidas de reconhecimento inicial, sem baixas ou estornos.','muted'));
    ddInput(box,'af-docref','document_id do lançamento a conciliar').maxLength=100;
    ddInput(box,'af-xml','NF-e · XML de uma nota','',null,'file').accept='.xml';
    const pdf=ddInput(box,'af-pdf','PDF já preservado na empresa','',{'':'Selecione um PDF'});
    afPdfOptions();
    const page=ddInput(box,'af-page','Página a extrair','1',null,'number');page.min=1;page.max=300;
    const read=node('button','Ler página e sugerir valores','secondary');read.type='button';
    const output=node('div','');
    const reset=()=>{output.replaceChildren();delete output.dataset.extraction;};
    output.id='af-candidates';pdf.onchange=page.oninput=reset;
    read.onclick=()=>run(read,async()=>{
        if(!pdf.value||!page.value||!page.checkValidity())throw Error('Selecione o PDF e uma página válida.');
        const source=pdf.value,number=page.value;reset();
        const r=await api('/documents/'+source+'/extract?page='+number,'POST');
        if(!box.isConnected||source!==pdf.value||number!==page.value)return;
        output.dataset.extraction=r.id;
        const fields=r.result.operation||{};
        output.append(node('p',Object.keys(fields).length?'Confira cada sugestão antes de aplicar.':'Nenhum campo reconhecido nesta página. Verifique o original.','notice'));
        const map={invoice:['Fatura','invoice'],contract:['Contrato','value'],advance:['Adiantamento','advance'],benchmark:['Cotação','benchmark']};
        for(const [key,values] of Object.entries(fields)){
            if(!map[key]){output.append(node('p',(key==='dates'?'Datas':'CNPJs')+' · '+values.join(', ')));continue;}
            for(const value of values){
                const apply=node('button','Usar '+map[key][0]+' · '+brl(value),'secondary');apply.type='button';
                apply.onclick=()=>{$('af-'+map[key][1]).value=value;
                    if(!$('af-reference').value)$('af-reference').value='PDF '+pdf.selectedOptions[0].text+' · página '+number;
                    apply.textContent='Aplicado · '+map[key][0]+' · '+brl(value);};
                output.append(apply);
            }
        }
    });
    box.append(read,output);
    const external=ddInput(box,'af-external','Consultar CNPJá ao gerar a triagem. Enviar CNPJ da contratada e do beneficiário, se informado.','',null,'checkbox');
    external.style.width='auto';
}
function afPdfOptions(){
    const pdf=$('af-pdf');if(!pdf)return;
    const value=pdf.value;
    pdf.replaceChildren(new Option('Selecione um PDF',''),...companyDocuments.map(d=>new Option(d.filename,d.id)));
    pdf.value=value;if(!pdf.value&&pdf.onchange)pdf.onchange();
}
async function afText(id,limit){
    const file=$(id).files[0];if(!file)return '';
    if(file.size>limit)throw Error('Arquivo acima do limite de '+limit+' bytes.');
    const text=new TextDecoder('utf-8',{fatal:true}).decode(await file.arrayBuffer());
    if(!text.trim())throw Error('Arquivo vazio.');return text;
}
function afSummary(root,r){
    const opinion=r.executive_opinion,detail=r.assessment.integrated;
    if(!opinion)return;
    const box=node('section','','row');
    box.append(node('h3','Parecer executivo · minuta'),node('strong',opinion.recommendation),
        node('p',opinion.open_findings+' sinais em aberto · '+opinion.active_alerts+' alertas PLD/FT · '+opinion.profile_matches+' coincidências cadastrais · '+opinion.network_links+' vínculos na rede'),
        node('p',opinion.limits,'muted'));
    if(opinion.reasons.length)box.append(dossierTable(['Fundamento','Providência'],opinion.reasons.map(x=>[x.title,x.action])));
    if(detail){
        const l=detail.ledger,n=detail.nfe;
        if(l){
            box.append(node('h3','Diário · '+l.document),node('p',l.entries+' lançamentos no arquivo · '+l.matching_entries.length+' vinculados. Débitos '+brl(l.debit)+' · Créditos '+brl(l.credit)));
            if(l.findings.length)box.append(dossierTable(['Lançamento','Diferença'],l.findings.slice(0,50).map(f=>[f.entry_id,brl(f.difference)])));
        }
        if(n){
            const fmt=v=>v===null?'Sem dados':brl(v);
            box.append(node('h3','NF-e '+n.number+' · '+n.date),node('p','Emitente '+n.issuer+' · '+brl(n.total)),
                dossierTable(['Campo','Soma dos itens','Total informado','Diferença'],Object.entries(n.checks).map(([k,x])=>[k,fmt(x.items),fmt(x.declared),fmt(x.difference)])));
        }
        if(detail.pdf)box.append(node('p','Extração vinculada · página '+detail.pdf.page+' · '+detail.pdf.id));
        for(const item of detail.registry)box.append(node('p','CNPJá · '+item.cnpj+' · '+(item.available?item.name+' · '+item.status:item.message)));
        if(n||l)for(const note of detail.limits)box.append(node('p',note,'muted'));
    }
    const sources=Object.entries(r.input.sources).filter(([,v])=>v).map(([k,v])=>afKinds[k]+' · '+v.id+' · '+v.evidence_sha256);
    const plan=r.investigation_plan;
    const scope=r.input.request.contract;
    const financial=r.assessment.financial_context;
    if(financial)sources.push('DRE '+financial.start+' a '+financial.end+' · receita líquida '+brl(financial.net_revenue)+' · resultado '+brl(financial.net_profit));
    if(detail?.ledger)sources.push('Diário CSV · '+detail.ledger.sha256);
    if(detail?.nfe)sources.push('NF-e XML · '+detail.nfe.sha256);
    if(detail?.pdf)sources.push('PDF · '+detail.pdf.sha256);
    for(const x of detail?.registry||[])sources.push(x.url+' · '+x.checked_at+' · '+(x.sha256||'indisponível'));
    for(const x of plan.alerts)sources.push('PLD/FT · '+x.label+' · '+x.id+' · '+x.sha256);
    const rel=plan.beneficiary?.relationships;
    if(rel){
        for(const x of rel.matches)sources.push(x.title+' · '+(x.roles||[]).join(' / '));
        for(const x of rel.networks)sources.push('Rede '+x.id+' · '+x.links.map(v=>v.title).join(', '));
        sources.push(...rel.warnings);
    }
    const button=node('button','Baixar parecer executivo','secondary');button.type='button';
    button.onclick=()=>downloadDre([r.input.company.name,r.input.company.cnpj,'Relatório '+r.id,r.evidence_sha256,
        new Date().toISOString(),scope.purpose+' · contrato '+brl(scope.value)+' · adiantamento '+brl(scope.advance),
        box.innerText.replace('Baixar parecer executivo',''),
        ...opinion.reasons.map(o=>o.title+' ['+o.source+'] '+(typeof o.observed==='string'?o.observed:JSON.stringify(o.observed))+' — '+o.action),
        'Fontes e limitações',...sources,...r.assessment.limitations,
        ...r.reviews.map(v=>v.input.rationale+' · '+v.input.evidence_reference)].join('\n\n'),'parecer-'+r.id+'.txt','text/plain;charset=utf-8');
    box.append(button);root.append(box);
}
