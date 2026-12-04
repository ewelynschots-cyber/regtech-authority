/* Smoke test de formulários e estado, sem dependências ou chamadas externas. */
const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const ids=new Map();
class Element {
 constructor(tag){this.tagName=tag;this.children=[];this.dataset={};this.style={};this.value='';this.hidden=false;this.files=[];}
 set id(v){this._id=v;ids.set(v,this);}get id(){return this._id;}
 append(...nodes){for(const n of nodes){n.parent=this;this.children.push(n);}}
 prepend(n){n.parent=this;this.children.unshift(n);}
 replaceChildren(...nodes){this.children=[];this.append(...nodes);}
 remove(){this.parent.children=this.parent.children.filter(n=>n!==this);}
 click(){return this.onclick?.({target:this});}
 querySelectorAll(){return all(this).filter(n=>n.dataset.financialDocument);}
}
function all(e){return [e,...e.children.flatMap(all)];}
const context={console,TextDecoder,Blob,setTimeout,URL,Date,Number,Option:function(t,v){const e=new Element('option');e.textContent=t;e.value=v;return e;},document:{createElement:t=>new Element(t),getElementById:id=>ids.get(id)},
 node:(t,text,cls)=>{const e=new Element(t);e.textContent=text;e.className=cls;return e;},$:id=>ids.get(id),message:()=>{},companyDocuments:[],selectedCompany:{id:'company',cnpj:'00000000000191'},documentOffset:0,loadDocuments:async()=>{},
 run:async(button,work)=>{await work();}};
for(const kind of ['backing','issuer']){const root=new Element('section');root.id='financial-'+kind;}
const requests=[];
let followup={finding_index:0,status:'pending',revision:0,history:[]};
const report=(kind,id)=>({id,company_id:'company',kind,created_at:'2026-10-15T00:00:00Z',evidence_sha256:'test',reviews:[],finding_states:[structuredClone(followup)],follow_up:{pending:followup.status==='pending'?1:0,explained:0,investigate:followup.status==='investigate'?1:0},assessment:{status:'Revisão humana necessária',rule_version:kind+'-v1',findings:[{code:'backing_missing',item:0,message:'Documento ausente'}],limitations:[],total_brl:'1',documentary_checks_complete_brl:'0',incomplete_brl:'1',fgc:{status:'Não calculado'}}});
context.api=async(path,method,data)=>{requests.push({path,method,data});if(method==='POST'&&path.endsWith('/backing/import'))return {receivables:[requests.find(r=>r.method==='POST'&&r.path.endsWith('/financial/backing')).data.receivables[0]],original_csv:data.csv};if(method==='POST'&&path.includes('/findings/0/reviews')){followup={...followup,status:data.status,revision:followup.revision+1};return {id:'finding-event'};}if(method==='POST'&&path.includes('/public/issuer'))return {id:'source',input:{source:'BCB teste',queried_at:'2026-10-15T00:00:00Z',notices:[],suggestions:{financial_scope:'Individual teste',periods:[{as_of:'2026-06-30',reference:'Referência pública de teste',equity:'1000'}]}}};if(method==='POST')return report(path.endsWith('backing')?'backing':'issuer','report');if(path.startsWith('/financial/'))return report('backing',path.split('/').pop());return [];};
vm.createContext(context);
const diligence=fs.readFileSync('src/platform/diligence.js','utf8');vm.runInContext(diligence.slice(0,diligence.indexOf('function resetDiligence')),context);
vm.runInContext(fs.readFileSync('src/platform/financial.js','utf8'),context);
function setLabel(root,text,value){const label=all(root).find(n=>n.tagName==='label'&&n.textContent===text);assert.ok(label,'Campo ausente: '+text);ids.get(label.htmlFor).value=value;}
(async()=>{
 context.resetFinancial();await context.openFinancialCompany('company');
 const root=ids.get('financial-backing'),form=root.children.find(n=>n.tagName==='form');
 for(const [label,value] of Object.entries({'Nome do FIDC':'Fundo teste','CNPJ do FIDC':'27977293000118','Classe vinculada':'Classe teste','Referência da carteira':'Carteira teste','Data-base da carteira':'2026-10-15','Número do título / documento':'NF1','CNPJ do devedor':'27977293000118','Valor do título (R$)':'1000,50','Emissão':'2026-10-01','Vencimento':'2026-11-01'}))setLabel(root,label,value);
 await form.onsubmit({preventDefault(){},submitter:{}});const payload=requests.find(r=>r.method==='POST').data;
 assert.equal(payload.receivables[0].amount,'1000.50');assert.equal(payload.receivables[0].existence.status,'pending');assert.equal(payload.original_csv,null);
 await new Promise(r=>setImmediate(r));
 const findingForm=all(root).find(n=>n.tagName==='form'&&all(n).some(child=>child.textContent==='Encaminhamento deste alerta'));
 assert.ok(findingForm,'Formulário de tratamento ausente');
 setLabel(findingForm,'Encaminhamento deste alerta','investigate');setLabel(findingForm,'Justificativa deste alerta (mínimo 10 caracteres)','Investigar divergência com fonte independente');
 findingForm.onsubmit({preventDefault(){},submitter:{}});await new Promise(r=>setImmediate(r));
 const findingRequest=requests.find(r=>r.path.includes('/findings/0/reviews'));
 assert.equal(findingRequest.data.expected_revision,0);assert.equal(findingRequest.data.status,'investigate');
 assert.ok(all(root).some(n=>n.textContent==='Revisão atual: 1 · Aprofundar investigação'));
 assert.ok(all(root).some(n=>n.textContent==='Pendentes: 0 · Esclarecidos pelo analista: 0 · Para investigar: 1'));
 const originalCsv='\ufeffidentifier;installment;debtor_cnpj;amount;issued_on;due_on;document_amount;assignment_reference;settlement\r\n';
 const fileInput=all(root).find(n=>n.tagName==='input'&&n.type==='file');
 const csvBlob=new Blob([originalCsv],{type:'text/csv'});fileInput.files=[csvBlob];await fileInput.onchange();
 assert.equal(requests.find(r=>r.path.endsWith('/backing/import')).data.csv,originalCsv);
 form.onsubmit({preventDefault(){},submitter:{}});await new Promise(r=>setImmediate(r));
 assert.equal(requests.filter(r=>r.method==='POST'&&r.path.endsWith('/financial/backing')).at(-1).data.original_csv,originalCsv);
 const issuer=ids.get('financial-issuer'),publicButton=all(issuer).find(n=>n.tagName==='button'&&n.textContent.startsWith('Buscar IFData'));await publicButton.click();
 const scope=all(issuer).find(n=>n.tagName==='label'&&n.textContent==='Escopo e critério contábil comuns às duas datas-base');assert.equal(ids.get(scope.htmlFor).value,'Individual teste');
 const financialDate=all(issuer).find(n=>n.tagName==='label'&&n.textContent==='Data-base');assert.equal(ids.get(financialDate.htmlFor).value,'2026-06-30');
 let resolve;context.api=()=>new Promise(r=>resolve=r);const pending=context.frOpen('backing','old-report');context.resetFinancial();resolve(report('backing','old-report'));await pending;assert.equal(ids.get('financial-backing').children.length,0);
 console.log('OK: formulários, valores decimais, preenchimento público, tratamento de alerta, CSV com BOM/CRLF e descarte de resposta após troca de contexto.');
})().catch(e=>{console.error(e);process.exitCode=1;});
