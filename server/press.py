"""印前作业隔离：只回传本次请求生成的文件，上传稿不进入示例目录。"""
import csv, io, json, os, re, tempfile
from urllib.request import Request, urlopen
from pathlib import Path
from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from PIL import Image
from openpyxl import load_workbook
from engine.prepress import MaterialSpec, generate_print_pdf, verify_print_pdf

router=APIRouter(prefix='/api/press')
root=Path(__file__).resolve().parents[1]
fixtures=root/'fixtures'

@router.get('/template')
def template():
    return FileResponse(fixtures/'materials_spec.csv',filename='materials.csv')

@router.post('/table')
def table(file:UploadFile=File(...)):
    data=file.file.read(2000001)
    if len(data)>2000000: raise HTTPException(400,'尺寸表请控制在 2 MB 内')
    try:
        if (file.filename or '').lower().endswith('.xlsx'):
            wb=load_workbook(io.BytesIO(data),read_only=True,data_only=True)
            try: rows=list(wb.active.iter_rows(max_row=102,max_col=20,values_only=True))
            finally: wb.close()
        else: rows=list(csv.reader(io.StringIO(data.decode('utf-8-sig'))))
        aliases={'物料编号':'material_id','编号':'material_id','物料名称':'name','名称':'name','宽':'width_mm','高':'height_mm','出血':'bleed_mm','材质':'material','工艺':'craft','数量':'qty','文件名':'design_file','设计稿':'design_file'}
        keys=[aliases.get(str(k).strip(),str(k).strip()) for k in rows[0]]
        result=[]; seen=set()
        for row in rows[1:]:
            if not any(row):continue
            item={k:str(v).strip() for k,v in zip(keys,row) if v is not None and k in aliases.values()}
            check(item)
            if item['material_id'] in seen: raise ValueError('物料编号重复')
            seen.add(item['material_id']);result.append(item)
        if not result or len(result)>100:raise ValueError('请提供 1 至 100 个物料')
        return result
    except Exception as exc:raise HTTPException(400,'尺寸表格式或数值有误，请对照模板检查编号、宽高、出血、材质和数量') from exc

def check(item):
    if not re.fullmatch(r'[A-Za-z0-9一-龥_-]{1,24}', item['material_id']):raise ValueError('物料编号格式有误')
    w,h,b=map(float,(item['width_mm'],item['height_mm'],item['bleed_mm']))
    qty=int(item.get('qty') or 1)
    if not (20<=w<=12000 and 20<=h<=12000 and 1<=b<=min(50,min(w,h)/4) and 1<=qty<=100000):raise ValueError('尺寸、出血或数量超限')
    for k in ('name','material'):
        if not 1<=len(item[k].strip())<=40:raise ValueError('请检查名称和材质')
    return MaterialSpec(item['material_id'],item['name'],w,h,b,item['material'],item.get('craft') or '常规裁切',qty,'RGB')

@router.post('/advice')
def advice(width:int=Form(...),height:int=Form(...),bleed:float=Form(...),dpi:float=Form(...)):
    # Only numeric preflight measurements, never send artwork, metadata or filenames.
    if not (0<width<=12000 and 0<height<=12000 and 0<bleed<=50 and 0<dpi<100000):raise HTTPException(400,'尺寸不合法')
    key=os.getenv('OPENDESIGN_API_KEY')
    base=os.getenv('OPENDESIGN_BASE_URL','').strip().rstrip('/')
    if os.getenv('OFFLINE_MODE')=='1' or not key or not base:raise HTTPException(503,'模型建议未启用，可继续本地出图')
    from urllib.parse import urlsplit
    endpoint=urlsplit(base)
    if endpoint.scheme!='https' or endpoint.hostname!='amr-link.open-design.ai':raise HTTPException(400,'请使用 OpenDesign 接口')
    model='deepseek-v4.1-flash-eco'
    body={'model':model,'thinking':{'type':'disabled'},'messages':[{'role':'user','content':f'作为印前工程师，对成品 {width}×{height} 毫米、四边出血 {bleed} 毫米、原图有效分辨率 {dpi:.1f} DPI 提出一条明确的印制或改稿建议。不要假装看过原稿，不要推测画面内容。只输出不超过65个中文字符的纯文本。'}],'max_tokens':500}
    req=Request(base.removesuffix('/v1')+'/v1/chat/completions',data=json.dumps(body).encode(),headers={'Authorization':'Bearer '+key,'Content-Type':'application/json'})
    try:
        with urlopen(req,timeout=30) as res: answer=json.load(res)['choices'][0]['message']['content'].strip()
        if not answer:raise ValueError()
        return {'model':model,'text':answer[:240]}
    except Exception as exc:raise HTTPException(502,'暂未生成建议，可重试或继续本地出图') from exc

@router.post('/render')
def render(spec:str=Form(...),file:UploadFile=File(...)):
    try:
        item=check(json.loads(spec))
        with tempfile.TemporaryDirectory(prefix='print-job-') as tmp:
            source=Path(tmp)/'source'
            with source.open('wb') as dest:
                while block:=file.file.read(1024*1024):
                    if dest.tell()+len(block)>60000000:raise ValueError('设计稿超过 60 MB')
                    dest.write(block)
            with Image.open(source) as im:
                if im.format not in {'PNG','JPEG','WEBP','TIFF'} or im.width*im.height>90000000:raise ValueError('请使用 9000 万像素内的图片')
            g=generate_print_pdf(source,item,tmp); v=verify_print_pdf(g['output_path'],item)
            from urllib.parse import quote
            return Response(Path(g['output_path']).read_bytes(),media_type='application/pdf',headers={'Cache-Control':'no-store','X-Name':quote(g['output_filename']),'X-Check':quote(json.dumps(v,ensure_ascii=False))})
    except Exception as exc:raise HTTPException(400,'出图失败，请核对设计稿、物料编号、宽高和出血设置') from exc
