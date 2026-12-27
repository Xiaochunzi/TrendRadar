"""Chinese narration and text in a durable private cloud outbox."""
import asyncio
import concurrent.futures
import contextlib
import datetime as dt
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import sqlite3
import threading
import uuid

from starlette.responses import JSONResponse

spec=importlib.util.spec_from_file_location('yuejian_audio_store',Path(__file__).with_name('audio_store.py'))
store_module=importlib.util.module_from_spec(spec);spec.loader.exec_module(store_module)
spec=importlib.util.spec_from_file_location('yuejian_speech',Path(__file__).with_name('speech.py'))
speech=importlib.util.module_from_spec(spec);spec.loader.exec_module(speech)
TZ=dt.timezone(dt.timedelta(hours=8))


def now():return dt.datetime.now(dt.timezone.utc).isoformat()
def dump(x):return json.dumps(x,ensure_ascii=False)
def plain(text):
    text=re.sub(r'\[([^\]]+)\]\(https?://[^)]+\)',r'\1',text)
    text=re.sub(r'https?://\S+','',text)
    text=re.sub(r'<[^>]+>','',text)
    text=re.sub(r'(?m)^\s*(?:#{1,6}|[-*])\s+','',text)
    return text.replace('**','').replace('`','').strip()


class Audio:
    def __init__(self,data,prepare,batches,synth=None,store=None):
        self.data=Path(data);self.data.mkdir(parents=True,exist_ok=True);self.data.chmod(0o700)
        self.db=self.data/'audio.sqlite3';self.prepare=prepare;self.batches=batches
        self.synth=synth or speech.synthesize;self.store=store or store_module.BaiduStore()
        self.lock=threading.Lock();self.stop=threading.Event();self.pool=concurrent.futures.ThreadPoolExecutor(max_workers=1)
        self.pending=set()
        with self.connect() as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.executescript('''CREATE TABLE IF NOT EXISTS jobs(
                id TEXT PRIMARY KEY,kind TEXT NOT NULL,source_key TEXT NOT NULL,created_at TEXT NOT NULL,
                state TEXT NOT NULL,error TEXT,title TEXT,script TEXT,sources TEXT,omitted TEXT,
                voice TEXT NOT NULL,filename TEXT,seconds REAL,sha256 TEXT,remote TEXT,
                attempts INTEGER NOT NULL DEFAULT 0,last_attempt TEXT,UNIQUE(kind,source_key));''')
            existing={r[1] for r in db.execute('PRAGMA table_info(jobs)')}
            for column in ['audio_filename','audio_sha256','audio_options']:
                if column not in existing:db.execute('ALTER TABLE jobs ADD COLUMN '+column+' TEXT')
            db.execute("UPDATE jobs SET state=CASE WHEN filename IS NOT NULL THEN 'waiting_upload' ELSE 'interrupted' END, error='服务重启，任务已保留' WHERE state IN ('preparing','speaking','uploading','queued')")
        self.db.chmod(0o600)

    @contextlib.contextmanager
    def connect(self):
        db=sqlite3.connect(self.db,timeout=20);db.row_factory=sqlite3.Row
        try:yield db;db.commit()
        finally:db.close()

    def config(self):
        p=self.data/'config.json';c=json.loads(p.read_text()) if p.is_file() else {}
        c.setdefault('enabled',os.environ.get('AUDIO_ENABLED','0')=='1')
        c.setdefault('auto_batch',False);c.setdefault('start_batch_id',0)
        c.setdefault('voice','zh-CN-XiaoxiaoNeural')
        c.setdefault('output_format','audio_text');c.setdefault('provider','edge')
        c.setdefault('rate','-5%');c.setdefault('pitch','+0Hz');c.setdefault('speed',1.0);c.setdefault('pause_ms',350)
        if c['output_format'] not in ['text','audio_text']:raise ValueError('无效文稿输出格式')
        if c['provider'] not in ['edge','kokoro']:raise ValueError('无效语音引擎')
        if c['provider']=='edge' and not re.fullmatch(r'zh-CN-[A-Za-z]+Neural',c['voice']):raise ValueError('请配置普通话声音')
        if c['provider']=='kokoro' and not re.fullmatch(r'zf_\d{3}',c['voice']):raise ValueError('请配置中文女声音色编号')
        if not re.fullmatch(r'[+-]\d{1,2}%',c['rate']) or not re.fullmatch(r'[+-]\d{1,2}Hz',c['pitch']):raise ValueError('无效语速或音高')
        if not 0.8<=float(c['speed'])<=1.2 or not 0<=int(c['pause_ms'])<=1000:raise ValueError('无效朗读节奏')
        c.setdefault('remote_root','/来自：mcp_server/阅见听报')
        root=c['remote_root']
        if not root.startswith('/') or '..' in root.split('/') or any(ord(x)<32 for x in root):raise ValueError('无效网盘目录')
        return c

    def item(self,key):
        with self.connect() as db:r=db.execute('SELECT * FROM jobs WHERE id=?',(key,)).fetchone()
        if not r:raise ValueError('音频任务不存在')
        return dict(r)

    def enqueue(self,kind,key,retry=False):
        if kind not in ['article','batch','nutrition','research']:raise ValueError('不支持的听报来源')
        key=str(key)
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,100}',key):raise ValueError('无效内容标识')
        c=self.config()
        if not c['enabled']:raise ValueError('听报尚未启用；见 hub/AUDIO.md')
        with self.lock:
            with self.connect() as db:
                r=db.execute('SELECT * FROM jobs WHERE kind=? AND source_key=?',(kind,key)).fetchone()
                if r:
                    job=dict(r)
                    has_audio=bool(job['audio_filename'] and json.loads(job['remote'] or '{}').get('audio',{}).get('verified'))
                    upgrade=job['state']=='done' and c['output_format']=='audio_text' and not has_audio
                    if (job['state']=='done' and not upgrade) or job['id'] in self.pending:return job['id']
                    if not retry and not upgrade:return job['id']
                    keyid=job['id']
                else:
                    keyid=uuid.uuid4().hex
                    db.execute('INSERT INTO jobs(id,kind,source_key,created_at,state,voice) VALUES(?,?,?,?,?,?)',
                               (keyid,kind,key,now(),'queued',c['voice']))
                db.execute("UPDATE jobs SET state='queued',error=NULL WHERE id=?",(keyid,))
                if c['output_format']=='audio_text':
                    options={k:c[k] for k in ['provider','voice','rate','pitch','speed','pause_ms']};options['version']=2
                    db.execute('UPDATE jobs SET audio_options=COALESCE(audio_options,?) WHERE id=?',(dump(options),keyid))
            self.pending.add(keyid);self.pool.submit(self.work,keyid)
            return keyid

    def update(self,key,**values):
        with self.connect() as db:db.execute('UPDATE jobs SET '+','.join(k+'=?' for k in values)+' WHERE id=?',list(values.values())+[key])

    def work(self,key):
        try:
            job=self.item(key)
            if not job['script']:
                self.update(key,state='preparing')
                content=self.prepare(job['kind'],job['source_key'])
                text=plain(content['text'])
                if not 40<=len(text)<=30000:raise ValueError('听报文字为空或超过单次上限，未生成文稿')
                self.update(key,title=content['title'],script=text,sources=dump(content.get('sources',[])),omitted=dump(content.get('omitted',[])))
                job=self.item(key)
            folder=self.data/'files'/key;folder.mkdir(parents=True,exist_ok=True)
            text=job['title']+'\n\n'+job['script']+'\n\n原文与来源：\n'+''.join(
                f"{s.get('title','')}\n{s.get('url','')}\n" for s in json.loads(job['sources'] or '[]'))
            omitted=json.loads(job['omitted'] or '[]')
            if omitted:text+='\n本期未纳入：\n'+'\n'.join(str(x) for x in omitted)
            if not job['filename'] or not job['filename'].endswith('.txt'):
                suffix=hashlib.sha256((job['script']+job['voice']).encode()).hexdigest()[:12]
                title=re.sub(r'[^\w\u3400-\u9fff-]+','-',job['title']).strip('-')[:55]
                name=(Path(job['filename']).with_suffix('.txt').name if job['filename'] else
                    dt.datetime.fromisoformat(job['created_at']).astimezone(TZ).strftime('%Y%m%d-%H%M')+'-'+title+'-'+suffix+'.txt')
                transcript=folder/name
                content=text.encode('utf-8');sha=hashlib.sha256(content).hexdigest()
                if transcript.exists() and transcript.read_bytes()!=content:
                    raise ValueError('本地同名文稿内容不同，已停止，未覆盖')
                tmp=transcript.with_suffix('.tmp');tmp.write_bytes(content);tmp.chmod(0o600);tmp.replace(transcript)
                self.update(key,filename=name,seconds=None,sha256=sha)
                job=self.item(key)
            transcript=folder/job['filename']
            if not transcript.is_file() or hashlib.sha256(transcript.read_bytes()).hexdigest()!=job['sha256']:
                raise ValueError('本地文稿丢失或校验不符，未上传；请保留记录并排查')
            day=dt.datetime.fromisoformat(job['created_at']).astimezone(TZ).strftime('%Y-%m-%d')
            directory=self.config()['remote_root'].rstrip('/')+'/'+day
            self.update(key,state='uploading',attempts=job['attempts']+1,last_attempt=now())
            t=self.store.ensure(transcript,directory)
            remote={'transcript':t};self.update(key,remote=dump(remote))
            if self.config()['output_format']=='audio_text':
                if not job['audio_options']:raise ValueError('缺少语音设置快照，请重新提交任务')
                options=json.loads(job['audio_options'])
                if not job['audio_filename']:
                    self.update(key,state='speaking')
                    fingerprint=hashlib.sha256(job['audio_options'].encode()).hexdigest()[:10]
                    name=transcript.stem+'-voice-'+fingerprint+'.mp3';audio=folder/name;partial=folder/(name+'.part')
                    seconds=self.synth(job['script'],partial,options)
                    if not partial.is_file() or partial.stat().st_size<1000:raise ValueError('音频文件不完整，未上传')
                    partial.chmod(0o600);partial.replace(audio)
                    self.update(key,audio_filename=name,audio_sha256=hashlib.sha256(audio.read_bytes()).hexdigest(),seconds=seconds)
                    job=self.item(key)
                audio=folder/job['audio_filename']
                if not audio.is_file() or hashlib.sha256(audio.read_bytes()).hexdigest()!=job['audio_sha256']:
                    raise ValueError('本地音频校验不符，未上传；文稿已保留')
                self.update(key,state='uploading')
                remote['audio']=self.store.ensure(audio,directory)
            self.update(key,state='done',error=None,remote=dump(remote))
            job=self.item(key)
            manifest=folder/'manifest.json';manifest.write_text(dump({'local_sha256':job['sha256'],
                'local_audio_sha256':job['audio_sha256'],'remote_size_verified':True,**remote}),encoding='utf-8');manifest.chmod(0o600)
        except Exception as e:
            job=self.item(key)
            # External exception strings can contain signed request URLs.
            message=str(e) if isinstance(e,ValueError) else '文稿处理未完成（'+type(e).__name__+'），文件与进度已保留'
            self.update(key,state='waiting_upload' if job['filename'] else 'error',error=message)
        finally:
            with self.lock:self.pending.discard(key)

    def tick(self):
        c=self.config()
        if not c['enabled']:return
        if c['auto_batch']:
            for batch in self.batches(int(c['start_batch_id'])):self.enqueue('batch',str(batch))
        cutoff=(dt.datetime.now(dt.timezone.utc)-dt.timedelta(hours=2)).isoformat()
        with self.connect() as db:
            rows=db.execute("SELECT kind,source_key FROM jobs WHERE state='waiting_upload' AND attempts<4 AND (last_attempt IS NULL OR last_attempt<?)",(cutoff,)).fetchall()
        for row in rows:self.enqueue(row['kind'],row['source_key'],retry=True)

    def start(self):
        def loop():
            while not self.stop.is_set():
                try:self.tick()
                except Exception:pass
                self.stop.wait(60)
        threading.Thread(target=loop,daemon=True).start()

    def close(self):self.stop.set();self.pool.shutdown(wait=False,cancel_futures=True)

    async def api(self,request):
        path=request.path_params['path']
        if request.method=='GET':
            if path=='status':
                c=self.config()
                with self.connect() as db:rows=db.execute('SELECT * FROM jobs ORDER BY created_at DESC LIMIT 30').fetchall()
                fields=['id','kind','source_key','title','state','error','seconds','remote','created_at','attempts']
                return JSONResponse({'enabled':c['enabled'],'auto_batch':c['auto_batch'],'output_format':c['output_format'],
                    'provider':c['provider'],'voice':c['voice'],'cloud_configured':self.store.ready(),
                    'remote_root':c['remote_root'],'jobs':[{k:r[k] for k in fields} for r in rows]})
            if path.startswith('script/'):
                r=self.item(path.split('/')[1]);return JSONResponse({k:r[k] for k in ['title','script','sources','omitted']})
            if path.startswith('job/'):
                r=self.item(path.split('/')[1])
                return JSONResponse({k:r[k] for k in ['id','kind','source_key','title','state','error']})
            raise ValueError('听报接口不存在')
        if path=='authorize':
            p=await request.json()
            await asyncio.to_thread(self.store.authorize,p.get('access_token'))
            c=self.config()
            if c.get('enable_auto_after_auth'):
                c['auto_batch']=True;c['enable_auto_after_auth']=False
                path=self.data/'config.json';tmp=path.with_suffix('.tmp')
                fd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
                with os.fdopen(fd,'w') as f:json.dump(c,f,ensure_ascii=False)
                tmp.replace(path)
            with self.connect() as db:rows=db.execute("SELECT kind,source_key FROM jobs WHERE state='waiting_upload'").fetchall()
            for row in rows:self.enqueue(row['kind'],row['source_key'],retry=True)
            await asyncio.to_thread(self.tick)
            return JSONResponse({'ok':True})
        if path!='queue':raise ValueError('听报操作不存在')
        p=await request.json()
        key=self.enqueue(p['kind'],p['key'],retry=bool(p.get('retry')))
        return JSONResponse({'job_id':key})
