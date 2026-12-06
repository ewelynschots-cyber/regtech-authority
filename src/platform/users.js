// Perfil da sessão, equipe da organização (administrador) e troca de senha. O servidor aplica as permissões;
// a interface só informa o perfil e esconde o que ele não pode usar.
const TEAM_ROLES={admin:'Administrador',analyst:'Analista',viewer:'Leitura'};
let currentUser=null;
function resetTeam(){currentUser=null;$('team').hidden=true;$('teamAdmin').hidden=true;$('teamList').replaceChildren();$('roleBadge').textContent='';$('roleBadge').hidden=true;$('viewerNotice').hidden=true;document.body.classList.remove('role-viewer');}
async function openTeam(){currentUser=await api('/auth/me');$('roleBadge').textContent=currentUser.email+' · '+currentUser.role_label;$('roleBadge').hidden=false;$('team').hidden=false;
const viewer=currentUser.role==='viewer';$('viewerNotice').hidden=!viewer;document.body.classList.toggle('role-viewer',viewer);
$('teamAdmin').hidden=currentUser.role!=='admin';if(currentUser.role==='admin')await loadTeam();}
async function loadTeam(){const rows=await api('/users');const list=$('teamList');list.replaceChildren();
const t=document.createElement('table'),h=t.createTHead().insertRow();for(const x of ['E-mail','Perfil','Situação',''])h.append(node('th',x));const body=t.createTBody();
for(const u of rows){const tr=body.insertRow();tr.append(node('td',u.email));const roleCell=tr.insertCell(),select=document.createElement('select');select.setAttribute('aria-label','Perfil de '+u.email);
for(const [value,label] of Object.entries(TEAM_ROLES)){const o=node('option',label);o.value=value;o.selected=value===u.role;select.append(o);}
select.onchange=()=>run(select,async()=>{try{await api('/users/'+u.id,'PATCH',{role:select.value});}finally{await refreshTeam(u);}});roleCell.append(select);
tr.append(node('td',u.active?'Ativa':'Desativada'));const actions=tr.insertCell(),b=node('button',u.active?'Desativar':'Reativar','secondary');
b.onclick=()=>run(b,async()=>{await api('/users/'+u.id,'PATCH',{active:!u.active});await refreshTeam(u);});actions.append(b);}
list.append(t);}
async function refreshTeam(changed){if(changed.id===currentUser.id){reset();message('Seu perfil foi alterado. Entre novamente.');return;}await loadTeam();}
$('teamForm').onsubmit=e=>{e.preventDefault();const b=e.submitter;run(b,async()=>{await api('/users','POST',{email:$('teamEmail').value,password:$('teamPassword').value,role:$('teamRole').value});$('teamEmail').value='';$('teamPassword').value='';message('Conta criada. Entregue a senha inicial à pessoa por um canal seguro e peça que a troque no primeiro acesso.');await loadTeam();});};
$('passwordForm').onsubmit=e=>{e.preventDefault();const b=e.submitter;run(b,async()=>{await api('/auth/password','POST',{current_password:$('currentPassword').value,new_password:$('newPassword').value});$('currentPassword').value='';$('newPassword').value='';message('Senha alterada. As outras sessões desta conta foram encerradas.');});};
