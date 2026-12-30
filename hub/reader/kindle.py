"""Explicit per-article Kindle delivery with a durable, conservative SMTP outbox."""
import concurrent.futures
import contextlib
from datetime import datetime, timezone
from email.message import EmailMessage
from email.policy import SMTP
from email.utils import formatdate, make_msgid
from html import escape
import json
import os
from pathlib import Path
import re
import smtplib
import sqlite3
import ssl
import threading
import uuid
import zipfile

import certifi
from starlette.responses import JSONResponse


def epub(path, article, summary, body):
    """Only escaped extracted text goes into the book; preserve the original language."""
    title=article.get('title_zh') or article['title']
    def paragraphs(text):
        return ''.join('<p>'+escape(p)+'</p>' for p in text.splitlines() if p.strip())
    uid='urn:uuid:'+str(uuid.uuid4())
    modified=datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    def summary_html(text):
        rows=[]
        for line in text.splitlines():
            if not line.strip():continue
            safe=re.sub(r'\*\*(.+?)\*\*',r'<strong>\1</strong>',escape(line))
            heading=re.match(r'^#{1,6}\s+(.+)$',safe)
            rows.append('<h3>'+heading[1]+'</h3>' if heading else '<p>'+safe+'</p>')
        return ''.join(rows)
    front='<h1>'+escape(title)+'</h1><h2>AI 整理总结</h2><p>以下为 AI 根据提取正文生成的中文总结，请对照原文核验。</p>'+summary_html(summary)
    original='<h2>原文正文</h2><p>原标题：'+escape(article['title'])+'</p><p>来源：'+escape(article.get('source',''))+'</p><p><a href="'+escape(article['url'],quote=True)+'">访问原文</a></p><p>以下保留网页提取正文的原语言。提取器可能遗漏图片、表格或其他网页元素。</p>'+paragraphs(body)
    xhtml='<?xml version="1.0" encoding="utf-8"?><html xmlns="http://www.w3.org/1999/xhtml"><head><title>'+escape(title)+'</title><meta charset="utf-8"/></head><body>'+front+original+'</body></html>'
    opf='<?xml version="1.0" encoding="utf-8"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="id"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:identifier id="id">'+uid+'</dc:identifier><dc:title>'+escape(title)+'</dc:title><dc:language>mul</dc:language><meta property="dcterms:modified">'+modified+'</meta></metadata><manifest><item id="book" href="book.xhtml" media-type="application/xhtml+xml"/><item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/></manifest><spine><itemref idref="book"/></spine></package>'
    nav='<?xml version="1.0" encoding="utf-8"?><html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops"><head><title>目录</title></head><body><nav epub:type="toc"><ol><li><a href="book.xhtml">'+escape(title)+'</a></li></ol></nav></body></html>'
    tmp=path.with_suffix('.tmp')
    with zipfile.ZipFile(tmp,'w',zipfile.ZIP_DEFLATED) as z:
        z.writestr('mimetype','application/epub+zip',compress_type=zipfile.ZIP_STORED)
        z.writestr('META-INF/container.xml','<?xml version="1.0"?><container xmlns="urn:oasis:names:tc:opendocument:xmlns:container" version="1.0"><rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>')
        for name,value in [('content.opf',opf),('nav.xhtml',nav),('book.xhtml',xhtml)]:z.writestr('OEBPS/'+name,value)
    tmp.chmod(0o600);tmp.replace(path)


class Kindle:
    def __init__(self,data,item,fetch_body,generate,sender=None,book_builder=None,config_provider=None):
        self.data=Path(data);self.data.mkdir(parents=True,exist_ok=True);self.data.chmod(0o700)
        self.db=self.data/'kindle.sqlite3';self.article=item;self.fetch_body=fetch_body;self.generate=generate
        self.sender=sender or self.send;self.lock=threading.Lock();self.pending=set()
        self.book_builder=book_builder or epub;self.config_provider=config_provider
        self.pool=concurrent.futures.ThreadPoolExecutor(max_workers=1)
        with self.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, article_id INTEGER, recipient TEXT, state TEXT, error TEXT, filename TEXT, message_id TEXT, created_at TEXT, UNIQUE(article_id,recipient))')
            db.execute("UPDATE jobs SET state='uncertain',error='服务在发送期间重启，请先核对 Kindle 或退信，未自动重发' WHERE state='sending'")
            db.execute("UPDATE jobs SET state='error',error='服务重启，文档已保留，可点击继续' WHERE state IN ('queued','preparing')")
        self.db.chmod(0o600)

    @contextlib.contextmanager
    def connect(self):
        db=sqlite3.connect(self.db,timeout=20);db.row_factory=sqlite3.Row
        try:yield db;db.commit()
        finally:db.close()

    def config(self):
        if self.config_provider:return self.config_provider()
        p=self.data/'config.json';c=json.loads(p.read_text()) if p.is_file() else {}
        recipient=c.get('recipient') or os.environ.get('KINDLE_TO','')
        sender=os.environ.get('EMAIL_FROM','')
        if not re.fullmatch(r'[A-Za-z0-9_.+\-]+@kindle\.com',recipient):raise ValueError('请在本机配置 Kindle 收件邮箱；见 hub/KINDLE.md')
        if not re.fullmatch(r'[^\s<>@]+@[^\s<>@]+',sender) or not os.environ.get('EMAIL_PASSWORD'):raise ValueError('发信邮箱或 SMTP 授权尚未配置；见 hub/KINDLE.md')
        host=os.environ.get('EMAIL_SMTP_SERVER') or ('smtp.qq.com' if sender.endswith('@qq.com') else '')
        port=int(os.environ.get('EMAIL_SMTP_PORT') or '465')
        if not host or port not in (465,587):raise ValueError('请配置支持 TLS 的 SMTP 服务器与 465/587 端口')
        return {'recipient':recipient,'sender':sender,'host':host,'port':port}

    def job(self,key):
        with self.connect() as db:r=db.execute('SELECT * FROM jobs WHERE id=?',(key,)).fetchone()
        if not r:raise ValueError('Kindle 任务不存在')
        return dict(r)

    def update(self,key,**values):
        with self.connect() as db:db.execute('UPDATE jobs SET '+','.join(k+'=?' for k in values)+' WHERE id=?',list(values.values())+[key])

    def enqueue(self,article_id):
        if isinstance(article_id,bool) or not str(article_id).isdigit():raise ValueError('无效文章编号')
        article_id=int(article_id);self.article(article_id);c=self.config()
        with self.lock:
            with self.connect() as db:
                r=db.execute('SELECT * FROM jobs WHERE article_id=? AND recipient=?',(article_id,c['recipient'])).fetchone()
                if r:
                    key=r['id']
                    if r['state'] in ('accepted','uncertain') or key in self.pending:return key
                    db.execute("UPDATE jobs SET state='queued',error=NULL WHERE id=?",(key,))
                else:
                    key=uuid.uuid4().hex
                    db.execute('INSERT INTO jobs(id,article_id,recipient,state,message_id,created_at) VALUES(?,?,?,?,?,?)',
                        (key,article_id,c['recipient'],'queued',make_msgid(),datetime.now(timezone.utc).isoformat()))
            self.pending.add(key);self.pool.submit(self.work,key)
        return key

    def work(self,key):
        try:
            j=self.job(key);c=self.config()
            if c['recipient']!=j['recipient']:raise ValueError('收件地址已改变，请重新点击文章按钮')
            a=self.article(j['article_id'])
            path=self.data/(key+'.epub')
            if not j['filename']:
                self.update(key,state='preparing')
                body=self.fetch_body(a)
                if not body or len(body.strip())<600:raise ValueError('未读到足够原文正文，未发送 Kindle')
                summary=self.generate(a['id'],'summary')
                if not summary or len(summary.strip())<40:raise ValueError('AI 总结为空，未发送 Kindle')
                self.book_builder(path,a,summary,body);self.update(key,filename=path.name)
            if not path.is_file():raise ValueError('本地 EPUB 丢失，已暂停发送')
            if path.stat().st_size>15_000_000:raise ValueError('文档超过本站邮件附件上限，已保留本机文件')
            msg=EmailMessage();msg['From']=c['sender'];msg['To']=j['recipient'];msg['Date']=formatdate(localtime=False)
            msg['Message-ID']=j['message_id'];msg['Subject']='阅见 · '+re.sub(r'[\r\n]+',' ',a.get('title_zh') or a['title'])[:140]
            msg.set_content('附件依次包含 AI 整理总结和原语言正文。来源：'+a['url'])
            msg.add_attachment(path.read_bytes(),maintype='application',subtype='epub+zip',filename='阅见-'+str(a['id'])+'.epub')
            self.sender(key,msg,c)
            self.update(key,state='accepted',error=None)
        except Exception as e:
            j=self.job(key)
            uncertain=j['state']=='sending'
            error=('邮件发送结果不确定，请先核对 Kindle 和退信；未自动重发' if uncertain else
                   str(e) if isinstance(e,ValueError) else '处理未完成（'+type(e).__name__+'），可稍后点击重试')
            self.update(key,state='uncertain' if uncertain else 'error',error=error)
        finally:
            with self.lock:self.pending.discard(key)

    def send(self,key,msg,c):
        context=ssl.create_default_context(cafile=os.environ.get('SSL_CERT_FILE') or certifi.where());smtp=None
        try:
            if c['port']==465:smtp=smtplib.SMTP_SSL(c['host'],465,timeout=45,context=context)
            else:
                smtp=smtplib.SMTP(c['host'],587,timeout=45);smtp.ehlo();smtp.starttls(context=context);smtp.ehlo()
            smtp.login(c['sender'],os.environ['EMAIL_PASSWORD'])
            code,_=smtp.mail(c['sender'])
            if code!=250:raise ValueError('邮件服务器拒绝发件人，未发送')
            code,_=smtp.rcpt(c['recipient'])
            if code not in (250,251):raise ValueError('邮件服务器拒绝 Kindle 收件地址，未发送')
            # Persist before DATA: any disconnect here can mean the message was accepted.
            self.update(key,state='sending')
            code,_=smtp.data(msg.as_bytes(policy=SMTP))
            if code!=250:
                self.update(key,state='error');raise ValueError('邮件服务器明确拒绝文档，可检查配置后重试')
        except smtplib.SMTPDataError:
            self.update(key,state='error');raise ValueError('邮件服务器明确拒绝文档，可检查配置后重试') from None
        finally:
            if smtp:
                try:smtp.close()
                except Exception:pass

    async def api(self,request):
        path=request.path_params['path']
        if request.method=='POST' and path=='queue':
            p=await request.json();return JSONResponse({'job_id':self.enqueue(p['id'])})
        if request.method=='GET' and path.startswith('job/'):
            j=self.job(path.split('/')[1]);return JSONResponse({k:j[k] for k in ('id','article_id','state','error')})
        if request.method=='GET' and path=='status':
            try:c=self.config();configured=True
            except (ValueError,OSError):c={};configured=False
            with self.connect() as db:rows=db.execute('SELECT article_id,state FROM jobs WHERE recipient=? ORDER BY created_at DESC LIMIT 1000',(c.get('recipient',''),)).fetchall()
            return JSONResponse({'configured':configured,'jobs':[dict(r) for r in rows]})
        raise ValueError('Kindle 接口不存在')

    def close(self):self.pool.shutdown(wait=True)
