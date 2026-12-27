"""Small integration surface for the existing, single-owner transcription engine."""
import asyncio
import hashlib
import sqlite3
from fastapi import HTTPException
from pydantic import BaseModel,Field
from douyin_live_sense.capture_clients import FlomoClient,UncertainWrite,CaptureError,hermes_config

class NewsMemo(BaseModel):
    key:str=Field(pattern='^[a-f0-9]{64}$')
    content:str=Field(min_length=1,max_length=5000)

def attach(app):
    lock=asyncio.Lock()
    @app.get('/api/integration/status')
    async def status():
        db=app.state.store.db
        states={r[0]:r[1] for r in db.execute('SELECT state,count(*) FROM capture_jobs GROUP BY state')}
        cfg,_=hermes_config()
        return {'engine':'trendradar-creators','creators':len(app.state.creators.list()),
                'live_subscriptions':len(app.state.subscriptions.list()),'jobs':states,
                'auto_archive':bool(app.state.capture.settings()['enabled']),
                'flomo_configured':bool(cfg.get('mcp_servers',{}).get('flomo',{}).get('url')),
                'asr':app.state.analysis.status()['models'] if hasattr(app.state.analysis,'status') else {}}

    @app.post('/api/integration/news-memo')
    async def news_memo(body:NewsMemo):
        async with lock:
            db=app.state.store.db
            db.execute('''CREATE TABLE IF NOT EXISTS reader_news_memos
                (source_key TEXT PRIMARY KEY,content TEXT,state TEXT,memo_id TEXT,memo_url TEXT)''')
            marker='TrendRadar-'+body.key[:24]
            row=db.execute('SELECT * FROM reader_news_memos WHERE source_key=?',(body.key,)).fetchone()
            if row and row['state']=='saved': return {'id':row['memo_id'],'url':row['memo_url']}
            content=(row['content'] if row else body.content+'\n\n归档编号：'+marker)
            with db:
                db.execute('INSERT OR IGNORE INTO reader_news_memos VALUES(?,?,?,NULL,NULL)',(body.key,content,'new'))
            try:
                async with FlomoClient() as client:
                    found=await client.lookup(marker)
                    if len(found)>1: raise UncertainWrite('归档编号存在多条笔记，需要核对')
                    if found:
                        receipt=await client.verify(str(found[0]['id']),marker,content)
                    else:
                        if row and row['state'] in ('sending','uncertain'):
                            raise UncertainWrite('上次发送结果不确定，未重复创建')
                        await client.call('get_format_guide',{})
                        with db: db.execute("UPDATE reader_news_memos SET state='sending' WHERE source_key=?",(body.key,))
                        memo_id=await client.create(content)
                        receipt=await client.verify(memo_id,marker,content)
                with db:
                    db.execute("UPDATE reader_news_memos SET state='saved',memo_id=?,memo_url=? WHERE source_key=?",
                               (receipt['id'],receipt.get('url',''),body.key))
                return receipt
            except Exception:
                with db: db.execute("UPDATE reader_news_memos SET state='uncertain' WHERE source_key=? AND state='sending'",(body.key,))
                raise HTTPException(503,'flomo 写入尚未确认；再次操作只核验既有记录，不盲目重发') from None
