import hmac
import threading
from typing import Annotated
from contextlib import asynccontextmanager

from fastapi import FastAPI,HTTPException,Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel,Field,StrictBool
from starlette.concurrency import run_in_threadpool

from . import VERSION,PROTOCOL,SERVICE_ID
from .paths import profile


class NativeMatch(BaseModel):
    source_id:str=Field(min_length=1,max_length=80)
    terms:list[Annotated[str,Field(min_length=1,max_length=80)]]=Field(default_factory=list,max_length=16)
    excerpt:str=Field(default='',max_length=350)
    phrase_hit:bool=False


class TaskInput(BaseModel):
    question:str=Field(min_length=1,max_length=30000)
    model:str|None=Field(default=None,max_length=180)
    model_choice:str|None=Field(default=None,max_length=180)
    model_connection:str|None=Field(default=None,max_length=80)
    reasoning_choice:str|None=Field(default=None,max_length=64)
    request_id:str=Field(min_length=8,max_length=96)
    quote:dict|None=None
    native_status:str="not_requested"
    native_source_ids:list[str]=Field(default_factory=list,max_length=150)
    native_matches:list[NativeMatch]=Field(default_factory=list,max_length=150)
    scope:dict=Field(default_factory=lambda:{'mode':'all'})
    online_search:StrictBool=False
    browser_session:str|None=Field(default=None,max_length=64)
    browser_tab:int|None=Field(default=None,ge=0)


def create_app(token,runtime_factory=None):
    from .browser_bridge import BrowserBridge
    browsers=BrowserBridge()
    runtimes={};lock=threading.RLock()
    @asynccontextmanager
    async def lifespan(app):
        yield
        for runtime in runtimes.values():runtime.worker.close()
    app=FastAPI(title=SERVICE_ID,version=VERSION,docs_url=None,redoc_url=None,openapi_url=None,lifespan=lifespan)

    @app.middleware('http')
    async def authenticate(request:Request,call_next):
        host=request.headers.get('host','').split(':')[0]
        origin=request.headers.get('origin')
        if host not in {'127.0.0.1','localhost','testserver'} or (origin and origin not in {'null','chrome://zotero','chrome://zra'}):
            return JSONResponse({'detail':'不接受此来源'},status_code=403)
        if not hmac.compare_digest(request.headers.get('authorization',''),'Bearer '+token):
            return JSONResponse({'detail':'请在 Zotero 中配对本地运行组件'},status_code=401)
        response=await call_next(request)
        response.headers['Cache-Control']='no-store'
        response.headers['X-Content-Type-Options']='nosniff'
        return response

    @app.exception_handler(ValueError)
    async def invalid(request,exc):return JSONResponse({'detail':str(exc)},status_code=422)

    def runtime(namespace):
        with lock:
            if namespace not in runtimes:
                from .runtime import ProfileRuntime
                runtimes[namespace]=(runtime_factory or ProfileRuntime)(profile(namespace),namespace)
                runtimes[namespace].browsers=browsers
            return runtimes[namespace]

    @app.get('/v1/health')
    def health():return {'service':SERVICE_ID,'version':VERSION,'protocol':PROTOCOL,'capabilities':['model_connections_v1','model_discovery_v1','direct_reading_notes_v1','request_usage_v2']}

    @app.get('/v1/browser')
    def browser_status():return browsers.public()

    @app.post('/v1/browser/install')
    def browser_install():
        from .browser_install import install
        return install()

    @app.post('/v1/browser/hello')
    def browser_hello(payload:dict):return browsers.register(payload)

    @app.post('/v1/browser/{sid}/{operation}')
    async def browser_message(sid:str,operation:str,request:Request):
        body=await request.body()
        if len(body)>4*1024*1024:raise HTTPException(413,'网页内容过大')
        payload=await request.json()
        if not isinstance(payload,dict):raise ValueError('浏览器消息无效')
        if operation=='poll':return browsers.poll(sid)
        if operation=='state':return browsers.update(sid,payload)
        if operation=='result':return browsers.result(sid,payload)
        if operation=='disconnect':return browsers.disconnect(sid)
        raise HTTPException(404,'未知浏览器操作')

    @app.get('/v1/{ns}/settings')
    def settings(ns:str):return runtime(ns).settings.public()

    @app.put('/v1/{ns}/settings')
    def save_settings(ns:str,payload:dict):
        result=runtime(ns).settings.save(payload);runtime(ns).registry.retry(stage='vector');return result

    @app.put('/v1/{ns}/settings/tinyfish')
    async def save_tinyfish(ns:str,request:Request):
        try:
            body = await request.body()
            if len(body) > 8192:
                raise ValueError()
            payload = await request.json()
            if not isinstance(payload, dict):
                raise ValueError()
        except (ValueError, UnicodeError):
            raise ValueError('TinyFish Key 配置格式无效') from None
        return await run_in_threadpool(runtime(ns).settings.save_tinyfish, payload)

    @app.put('/v1/{ns}/settings/review-skill')
    def save_review_skill(ns:str,payload:dict):
        return runtime(ns).settings.save_review_skill(payload)

    @app.post('/v1/{ns}/settings/test/tinyfish')
    def test_tinyfish(ns:str):return runtime(ns).settings.test_tinyfish()

    @app.post('/v1/{ns}/settings/test/{role}')
    def test_role(ns:str,role:str):return runtime(ns).settings.test_role(role)

    @app.post('/v1/{ns}/settings/models')
    async def models(ns:str,request:Request):
        # Parse manually so validation errors cannot echo a draft API key.
        try:
            body=await request.body()
            if len(body)>65536:raise ValueError()
            payload=await request.json()
            if not isinstance(payload,dict):raise ValueError()
        except Exception:
            raise ValueError('模型列表请求格式无效') from None
        return await run_in_threadpool(runtime(ns).settings.discover_models,payload.get('connection'),payload.get('kind','chat'))

    @app.post('/v1/{ns}/lifecycle')
    def lifecycle(ns:str,payload:dict):
        return runtime(ns).registry.lifecycle(payload.get('client_id'),payload.get('state'))

    @app.get('/v1/{ns}/authorization')
    def authorization(ns:str):return runtime(ns).registry.authorization()

    @app.put('/v1/{ns}/authorization')
    def authorize(ns:str,payload:dict):return runtime(ns).registry.authorize(payload.get('rules'),payload.get('cloud_consent'))

    @app.post('/v1/{ns}/sources/reconcile')
    def reconcile(ns:str,payload:dict):
        if payload.get('complete_snapshot') is not True:raise ValueError('只接受完成的授权范围快照，避免意外排除部分附件')
        records=payload.get('records')
        if not isinstance(records,list) or len(records)>20000:raise ValueError('invalid_source_snapshot')
        return {'sources':runtime(ns).registry.reconcile(records)}

    @app.get('/v1/{ns}/sources')
    def sources(ns:str):
        rt=runtime(ns)
        return {'sources':rt.registry.status(),'queues':rt.registry.controls(),'lifecycle':rt.registry.lifecycle_status()}

    @app.get('/v1/{ns}/index')
    def index_status(ns:str):
        from .pdf_pages import resources,VERSION
        from .paths import home
        rt=runtime(ns)
        with rt.registry.connect() as db:
            progress=[dict(r) for r in db.execute("""SELECT a.source_id,count(p.page) pages,
                sum(CASE WHEN p.ocr IS NOT NULL THEN 1 ELSE 0 END) ocr_completed,
                sum(CASE WHEN p.kind IN ('regions','damaged') THEN 1 ELSE 0 END) ocr_candidates
                FROM attachments a JOIN pdf_pages p ON p.digest=a.sha256 AND config=? WHERE a.active=1 GROUP BY a.source_id""",(VERSION,))]
        directory=rt.directory
        size=0
        for p in directory.rglob('*'):
            try:
                if p.is_file():size+=p.stat().st_size
            except FileNotFoundError:continue
        return {'queues':rt.registry.controls(),'lifecycle':rt.registry.lifecycle_status(),'pdf_runtime':rt.worker.pdf_runtime(),'pdf_model_wait':rt.registry.model_wait(),
                'ocr_ready':bool(resources()),'pages':progress,
                'directory':str(home()),'profile_bytes':size,'sources':rt.registry.status()}

    @app.post('/v1/{ns}/index/prepare-ocr')
    def prepare_ocr(ns:str):
        from .pdf_pages import prepare_resources
        rt=runtime(ns)
        try:prepare_resources()
        except ValueError:raise
        except Exception as exc:raise ValueError('OCR 资源准备失败：'+type(exc).__name__) from None
        rt.registry.retry(stage='pdf')
        return {'ocr_ready':True}

    @app.post('/v1/{ns}/index/control')
    def control(ns:str,payload:dict):
        return runtime(ns).worker.control(payload.get('stage'),payload.get('paused'))

    @app.post('/v1/{ns}/index/native-scope')
    def native_scope(ns:str,payload:dict):
        snap=runtime(ns).registry.snapshot(payload)
        return [{'library_id':r['library_id'],'attachment_key':r['attachment_key'],'source_id':r['source_id']}
                for r in snap['attachments'] if not r['lexical_ready'] and r['active']]

    @app.post('/v1/{ns}/sources/prioritize')
    def prioritize(ns:str,payload:dict):
        rt=runtime(ns);scope=rt.registry.snapshot(payload)
        rt.registry.prioritize([r['source_id'] for r in scope['attachments']]);return {'ok':True}

    @app.post('/v1/{ns}/sources/retry')
    def retry(ns:str,payload:dict):runtime(ns).registry.retry(payload.get('source_id'));return {'ok':True}

    @app.get('/v1/{ns}/conversations')
    def conversations(ns:str):
        rt=runtime(ns);main=rt.settings.snapshot()['main']
        return {'conversations':[{'id':r['conversation_id'],'title':r['title'],'updated_at':r['updated_at']} for r in rt.store.list_conversations(500)],
                'model':main['model']}

    @app.post('/v1/{ns}/conversations')
    def create(ns:str):return {'id':runtime(ns).store.create_conversation()}

    @app.get('/v1/{ns}/conversations/{cid}')
    def conversation(ns:str,cid:str):return runtime(ns).chat.conversation(cid)

    @app.patch('/v1/{ns}/conversations/{cid}')
    def rename(ns:str,cid:str,payload:dict):
        title=payload.get('title','').strip()
        if not title or len(title)>150:raise ValueError('标题须为 1—150 字')
        runtime(ns).store.manage_conversation(cid,title=title);return {'ok':True}

    @app.delete('/v1/{ns}/conversations/{cid}')
    def archive(ns:str,cid:str):
        store=runtime(ns).store
        if not store.get_conversation(cid):raise HTTPException(404,'会话不存在。')
        try:
            # Reuse the transactional running-task guard and retain raw records.
            store.manage_conversation(cid,archive=True)
        except ValueError as exc:
            raise HTTPException(409,str(exc)) from None
        return {'ok':True}

    @app.post('/v1/{ns}/conversations/{cid}/tasks')
    def start(ns:str,cid:str,payload:TaskInput):return runtime(ns).chat.start(cid,payload)

    @app.get('/v1/{ns}/conversations/{cid}/tasks/{tid}/events')
    def events(ns:str,cid:str,tid:str):return runtime(ns).chat.events(cid,tid)

    @app.get('/v1/{ns}/conversations/{cid}/tasks/{tid}')
    def detail(ns:str,cid:str,tid:str):return runtime(ns).chat.detail(cid,tid)

    @app.post('/v1/{ns}/conversations/{cid}/tasks/{tid}/stop')
    def stop(ns:str,cid:str,tid:str):return runtime(ns).chat.stop(cid,tid)

    @app.get('/v1/{ns}/conversations/{cid}/tasks/{tid}/source/{chunk_id}')
    def source(ns:str,cid:str,tid:str,chunk_id:str):
        rt=runtime(ns);rt.chat._task(cid,tid)
        refs=rt.facade.get_task(tid)['references']
        if not any(r['chunk_id']==chunk_id for r in refs):raise HTTPException(404,'不是此回答的核查来源')
        return rt.source(tid,chunk_id)

    return app
