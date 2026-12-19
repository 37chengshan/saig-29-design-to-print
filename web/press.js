'use strict';
const $=s=>document.querySelector(s),job=$('#job'),proof=$('#proof'),rows=$('#rows'),stage=$('#stage'),progress=$('progress');
let files=[],specs=[],file=null,sample=null,objectURL='',output='',revision=0,dpi=0;
function theme(dark){document.body.classList.toggle('dark',dark);$('#theme').textContent=dark?'浅色':'深色';localStorage.setItem('saig.theme',dark?'dark':'light')}
theme(localStorage.getItem('saig.theme')==='dark');$('#theme').onclick=()=>theme(!document.body.classList.contains('dark'));
function status(msg='',bad=false){$('#status').textContent=msg;$('#status').classList.toggle('bad',bad)}
function phase(n){progress.hidden=n===0;progress.value=n;document.querySelectorAll('nav span').forEach((el,i)=>el.classList.toggle('on',i<Math.max(1,n)))}
function fields(){return Object.fromEntries(new FormData(job))}
function link(url,name){const a=$('#save');a.hidden=false;a.download=name;a.href=url}
function invalidate(){revision++;$('#save').hidden=true;$('#advice').textContent='';$('iframe').hidden=true;$('iframe').removeAttribute('src');if(output)URL.revokeObjectURL(output);output='';status();phase(0)}
function stats(){const s=fields(),w=+s.width_mm,h=+s.height_mm,b=+s.bleed_mm;const verify=sample?.verified;
 dpi=verify?.embedded_dpi||(file&&proof.naturalWidth&&w&&h?Math.min(proof.naturalWidth*25.4/w,proof.naturalHeight*25.4/h):0);
 const req=sample?.required_dpi||(Math.max(w,h)<=600?300:Math.max(w,h)<=2000?150:72);
 $('#facts').replaceChildren();for(const [label,v] of [['含出血尺寸',+(w+2*b).toFixed(2)+' × '+ +(h+2*b).toFixed(2)+' mm'],['有效分辨率',dpi?dpi.toFixed(1)+' DPI':'—'],['要求',req+' DPI']]){const row=document.createElement('div');row.className='meta';row.textContent=label;const val=document.createElement('b');val.textContent=v;row.append(val);$('#facts').append(row)}
 if(dpi&&dpi<req)status('分辨率不足，建议更换更高清的原稿。',true);
 $('#expert').disabled=!dpi;$('#save').textContent='下载 PDF';$('#go').disabled=!file||!proof.complete||!proof.naturalWidth;$('#go').textContent=sample?'导入新稿后出图':'生成印刷 PDF →';
}
function fill(s){for(const k of Object.keys(fields()))job.elements.namedItem(k).value=s[k]??(k==='qty'?1:'')}
function view(url,name,meta){proof.hidden=!url;$('.start').hidden=!!url;$('#title').textContent=name;$('#format').textContent=meta||'';if(url)proof.src=url;else proof.removeAttribute('src')}
async function fetchOK(url,body){const r=await fetch(url,body?{method:'POST',body}:{});if(!r.ok)throw Error((await r.json().catch(()=>({}))).detail||'操作失败，请稍后重试');return r}
async function samples(){const {materials}=await (await fetchOK('/api/prepress/materials')).json();$('#count').textContent=materials.filter(m=>m.ready&&m.verified?.all_passed).length+' / '+materials.length+' 通过质检';
 for(const m of materials){const b=document.createElement('button'),img=document.createElement('img'),t=document.createElement('b'),sub=document.createElement('small');img.src='/thumbs/'+m.material_id+'.jpg';img.alt='';t.textContent=m.name;sub.textContent=m.material_id+' · '+m.width_mm+' × '+m.height_mm;t.append(sub);b.append(img,t);$('#list').append(b);
 b.onclick=()=>{invalidate();sample=m;file=null;rows.hidden=true;fill(m);document.querySelectorAll('#list button').forEach(x=>x.setAttribute('aria-current',x===b));view('/api/prepress/preview/'+encodeURIComponent(m.output_filename),m.name,'成品校样 · '+m.material_id);stats();phase(4);if(m.ready){link('/api/prepress/pdf/'+encodeURIComponent(m.output_filename),m.output_filename);status(m.verified?.all_passed?'尺寸、出血、标注与分辨率通过检查':'请核对成品',!m.verified?.all_passed)}else status('样品未生成',true)}
 }}
samples().catch(e=>status(e.message,true));stats();
const key=f=>f.name.replace(/\.[^.]+$/,'').split(/[_ -]/)[0].toLowerCase();
function match(s){return files.find(f=>f.name===s.design_file)||files.find(f=>key(f)===s.material_id.toLowerCase())}
async function select(){invalidate();$('#go').disabled=$('#expert').disabled=true;const id=revision;sample=null;document.querySelectorAll('#list button').forEach(b=>b.removeAttribute('aria-current'));const s=specs[+rows.value||0];if(s)fill(s);file=s?match(s):files[+rows.value||0];if(objectURL)URL.revokeObjectURL(objectURL);
 if(!file){view('','等待设计稿','');stats();status('未匹配 '+(s?.design_file||s?.material_id||'设计稿'),true);return}
 if(!s){job.elements.namedItem('material_id').value=key(file).toUpperCase().slice(0,24)||'M11';job.elements.namedItem('name').value=file.name.replace(/\.[^.]+$/,'').slice(0,40)}
 objectURL=URL.createObjectURL(file);view(objectURL,file.name,'正在读取');phase(1);try{await proof.decode();if(id!==revision)return;$('#format').textContent=proof.naturalWidth+' × '+proof.naturalHeight+' px';phase(2);stats()}catch{if(id!==revision)return;status('当前图片无法预览，请换用 PNG、JPG 或 WebP',true);file=null;stats()}}
async function ingest(batch){if(!batch.length)return;const table=batch.find(f=>/\.(xlsx|csv)$/i.test(f.name)),pics=batch.filter(f=>/\.(png|jpg|jpeg|webp|tiff?)$/i.test(f.name));if(!pics.length&&!table)return status('请导入图片或 CSV、XLSX 尺寸表',true);
 if(table){$('#go').disabled=true;const fd=new FormData();fd.append('file',table);specs=await (await fetchOK('/api/press/table',fd)).json()}
 if(pics.length)files=pics;
 rows.replaceChildren();const list=specs.length?specs.map(s=>s.material_id+' · '+s.name+(match(s)?'':'（缺稿）')):files.map(f=>f.name);list.forEach((s,i)=>rows.add(new Option(s,String(i))));rows.hidden=list.length<2;rows.selectedIndex=Math.max(0,specs.findIndex(match));await select()}
for(const [button,id] of [['choose','files'],['table','specs']]){const input=$('#'+id);$('#'+button).onclick=()=>input.click();input.onchange=()=>{ingest([...input.files]).catch(e=>status(e.message,true));input.value=''}}
rows.onchange=select;stage.ondragover=e=>{e.preventDefault();stage.classList.add('over')};stage.ondragleave=()=>stage.classList.remove('over');stage.ondrop=e=>{e.preventDefault();stage.classList.remove('over');ingest([...e.dataTransfer.files]).catch(e=>status(e.message,true))};$('#clear').onclick=()=>location.reload();
job.oninput=()=>{invalidate();if(sample){sample=null;view('','新建印刷件','请导入对应设计稿')}if(file){proof.hidden=false;phase(2)}stats()};
$('#expert').onclick=async()=>{const id=revision,s=fields(),body=new FormData();for(const [k,v] of Object.entries({width:Math.round(s.width_mm),height:Math.round(s.height_mm),bleed:s.bleed_mm,dpi:dpi.toFixed(1)}))body.append(k,v);$('#expert').disabled=true;$('#advice').textContent='正在分析规格…';try{const result=await (await fetchOK('/api/press/advice',body)).json();if(id===revision)$('#advice').textContent=result.text}catch(e){if(id===revision)$('#advice').textContent=e.message}finally{if(id===revision)$('#expert').disabled=false}};
job.onsubmit=async e=>{e.preventDefault();if(!file)return;invalidate();const id=revision,fd=new FormData();fd.append('spec',JSON.stringify(fields()));fd.append('file',file);phase(3);status('正在延展出血、添加裁切线和材质标注…');$('#go').disabled=true;
 try{const resp=await fetchOK('/api/press/render',fd);const blob=await resp.blob();if(id!==revision)return;const v=JSON.parse(decodeURIComponent(resp.headers.get('X-Check')));output=URL.createObjectURL(blob);link(output,decodeURIComponent(resp.headers.get('X-Name')));stats();$('#facts').children[1].lastChild.textContent=v.embedded_dpi+' DPI';phase(4);proof.hidden=false;$('#format').textContent='原稿预览 · 质检基于实际 PDF';status(v.all_passed?'质检通过 · '+v.embedded_dpi+' DPI':'仅供校样 · '+[['trim_ok','尺寸'],['bleed_ok','出血'],['dpi_ok','分辨率'],['annotation_ok','标注'],['filename_ok','命名']].filter(([k])=>!v[k]).map(([,n])=>n).join('、')+'未通过',!v.all_passed);$('#save').textContent=v.all_passed?'下载印刷 PDF':'下载校样 PDF'}catch(e){if(id===revision){phase(2);status(e.message,true)}}finally{if(id===revision)$('#go').disabled=false}};
