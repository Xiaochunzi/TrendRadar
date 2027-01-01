import contextlib
import datetime as dt
import importlib.util
import json
from pathlib import Path
import sqlite3
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock
import zipfile
import xml.etree.ElementTree as ET

spec=importlib.util.spec_from_file_location('daily_kindle_test',Path(__file__).with_name('daily_kindle.py'))
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)


class DailyTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.mag=self.root/'mag.sqlite3';self.nut=self.root/'nut.sqlite3';self.cre=self.root/'cre.sqlite3'
        with sqlite3.connect(self.mag) as db:
            db.execute('CREATE TABLE runs(day TEXT,state TEXT,detail TEXT)')
            db.execute("CREATE TABLE editions(day TEXT,article_title TEXT,issue_title TEXT,body TEXT,original TEXT,proof_report TEXT,content_state TEXT,created_at TEXT DEFAULT '2026-12-30T18:00:00+08:00')")
            db.execute('INSERT INTO editions(day,article_title,issue_title,body,original,proof_report,content_state) VALUES(?,?,?,?,?,?,?)',('2026-12-30','三联文章','第50期','## 总结\n忠实总结。'*30,'原文 <script> & 内容\n'*100,json.dumps({'complete':True,'reviewed':4,'paragraphs':4}),'ready'))
        with sqlite3.connect(self.nut) as db:
            db.execute('CREATE TABLE runs(day TEXT,state TEXT,detail TEXT)')
            db.execute("CREATE TABLE editions(day TEXT,doi TEXT,title TEXT,body TEXT,paper TEXT,quality TEXT,created_at TEXT DEFAULT '2026-12-30T18:00:00+08:00')")
            db.execute('INSERT INTO editions(day,doi,title,body,paper,quality) VALUES(?,?,?,?,?,?)',('2026-12-30','10.example/a','营养文章','核验后的营养解读。'*60,json.dumps({'url':'https://example.com/paper'}),'中等'))
        with sqlite3.connect(self.cre) as db:
            db.executescript('CREATE TABLE sessions(id TEXT,ended_at TEXT,room_id TEXT); CREATE TABLE creator_posts(session_id TEXT); CREATE TABLE subscriptions(room_id TEXT); CREATE TABLE capture_jobs(id TEXT,session_id TEXT,platform TEXT,raw_text TEXT,updated_at TEXT,author TEXT,title TEXT,kind TEXT,source_url TEXT);')
        self.add_creator('video',subscribed=True)
        self.add_creator('manual',subscribed=False)
        self.add_creator('active',subscribed=True,end=None)
        self.add_creator('live',subscribed=True,live=True)
        self.add_creator('late',subscribed=True,updated='2026-12-31T08:00:00+08:00')
        self.add_creator('old',subscribed=True,end='2026-12-29T12:00:00+08:00')
        self.summary=Mock(return_value=('## 核心观点\n仅据文字稿整理的总结。'*25,{'review':{'approved':True}}))
        self.sent=[]
        self.old_status={'state':'pending'}
        mag=SimpleNamespace(connect=lambda:self.read(self.mag),delivery_status=lambda day:self.old_status)
        nut=SimpleNamespace(connect=lambda:self.read(self.nut))
        self.service=m.DailyKindle(self.root/'daily',mag,nut,lambda:{'recipient':'test@kindle.com','sender':'test@example.com','host':'smtp.example.com','port':465},self.cre,self.summary,lambda key,msg,c:self.sent.append(msg))
        (self.service.data/'config.json').write_text(json.dumps({'enabled':True,'start_date':'2026-12-31','hour':7}))
        self.cutoff=dt.datetime(2026,12,31,7,tzinfo=m.TZ)

    @contextlib.contextmanager
    def read(self,path):
        db=sqlite3.connect(path);db.row_factory=sqlite3.Row
        try:yield db
        finally:db.close()

    def add_creator(self,key,subscribed=False,live=False,end='2026-12-30T18:00:00+08:00',updated='2026-12-30T19:00:00+08:00'):
        room='room-'+key if live else 'post:douyin'
        with sqlite3.connect(self.cre) as db:
            db.execute('INSERT INTO sessions VALUES(?,?,?)',(key,end,room))
            if subscribed:db.execute('INSERT INTO '+('subscriptions' if live else 'creator_posts')+' VALUES(?)',(room if live else key,))
            db.execute('INSERT INTO capture_jobs VALUES(?,?,?,?,?,?,?,?,?)',(key,key,'douyin','完整文字稿 <script> & 观点。\n'*100,updated,'博主','内容-'+key,'live' if live else 'video','https://example.com/'+key))

    def tearDown(self):self.service.close();self.tmp.cleanup()

    def test_cutoff_subscription_filter_and_chapter_content_roundtrip(self):
        result=self.service.prepare('2026-12-31',self.cutoff)
        self.assertEqual({x['key'] for x in result['items']},{'magazine:2026-12-30','nutrition:10.example/a','session:video','session:live'})
        with zipfile.ZipFile(self.service.data/'preview.epub') as z:
            nav=ET.fromstring(z.read('OEBPS/nav.xhtml'))
            text=''.join(nav.itertext())
            for label in m.GROUPS:self.assertIn(label,text)
            self.assertEqual(len([n for n in z.namelist() if '/article-' in n]),4)
            book=z.read('OEBPS/article-3.xhtml').decode();self.assertNotIn('<script>',book)
            self.assertLess(book.index('AI 总结'),book.index('完整转写文字稿'))
            self.assertEqual(z.getinfo('mimetype').compress_type,0)

    def test_source_dedup_late_ready_carry_and_old_receipts(self):
        self.old_status={'state':'accepted'}
        first=self.service.prepare('2026-12-31',self.cutoff)
        self.assertNotIn('magazine:2026-12-30',{x['key'] for x in first['items']})
        later=self.service.prepare('2027-01-01',self.cutoff+dt.timedelta(days=1))
        self.assertEqual([x['key'] for x in later['items']],['session:late'])
        self.assertEqual(self.service.prepare('2026-12-31',self.cutoff),first)

    def test_failed_summary_is_deferred_and_not_reserved(self):
        self.summary.side_effect=ValueError('核验失败')
        result=self.service.prepare('2026-12-31',self.cutoff)
        self.assertEqual(len(result['deferred']),2)
        with self.service.connect() as db:self.assertEqual(db.execute("SELECT count(*) FROM included WHERE source_key LIKE 'session:%'").fetchone()[0],0)
        self.summary.side_effect=None
        result=self.service.prepare('2027-01-01',self.cutoff+dt.timedelta(days=1))
        self.assertEqual({x['key'] for x in result['items']},{'session:video','session:live','session:late'})

    def test_one_attachment_one_send_and_scheduled_day(self):
        self.service.tick(self.cutoff-dt.timedelta(seconds=1));self.assertFalse(self.service.busy)
        key=self.service.run('2026-12-31',self.cutoff)
        deadline=time.time()+5
        while key in self.service.delivery.pending and time.time()<deadline:time.sleep(.01)
        self.assertEqual(self.service.delivery.job(key)['state'],'accepted')
        self.assertEqual(len(list(self.sent[0].iter_attachments())),1)
        self.service.run('2026-12-31',self.cutoff)
        self.assertEqual(len(self.sent),1)
        self.service.tick(self.cutoff+dt.timedelta(minutes=35));self.assertFalse(self.service.busy)
        self.assertEqual(self.service.source_status('session:live')['state'],'accepted')

    def test_uncertain_is_not_automatically_retried(self):
        self.service.prepare('2026-12-31',self.cutoff)
        with self.service.delivery.connect() as db:db.execute("INSERT INTO jobs(id,article_id,recipient,state) VALUES('uncertain',20261231,'test@kindle.com','uncertain')")
        self.service.tick(self.cutoff)
        self.assertFalse(self.service.busy);self.assertFalse(self.sent)

    def test_missing_sections_explain_generation_blockers_and_preserve_day(self):
        with sqlite3.connect(self.mag) as db:
            db.execute('DELETE FROM editions')
            db.execute('INSERT INTO runs VALUES(?,?,?)',('2026-12-30','blocked','IMA 预算已用完'))
        with sqlite3.connect(self.nut) as db:
            db.execute('DELETE FROM editions')
            db.execute('INSERT INTO runs VALUES(?,?,?)',('2026-12-30','blocked','全文核验未达到营养选文门槛'))
            db.execute('INSERT INTO runs VALUES(?,?,?)',('2026-12-31','running','今天的新任务'))
        snapshot=self.service.prepare('2026-12-31',self.cutoff)
        self.assertIn('IMA 预算',snapshot['source_notes'][m.GROUPS[0]])
        self.assertIn('全文核验',snapshot['source_notes'][m.GROUPS[1]])
        self.assertNotIn('今天的新任务',snapshot['source_notes'][m.GROUPS[1]])
        with zipfile.ZipFile(self.service.data/'preview.epub') as z:
            self.assertIn('IMA 预算',z.read('OEBPS/index.xhtml').decode())

    def test_missing_creator_source_does_not_freeze_incomplete_book(self):
        self.service.creator_db=self.root/'missing'
        with self.assertRaisesRegex(ValueError,'数据库不可用'):self.service.prepare('2026-12-31',self.cutoff)
        with self.service.connect() as db:self.assertEqual(db.execute('SELECT count(*) FROM included').fetchone()[0],0)


if __name__=='__main__':unittest.main()
