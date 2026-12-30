"""Regression tests: durable read state, ingestion dedup, full-body gating, flomo idempotency."""
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch,Mock

class ReaderTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)
        self.env=patch.dict(os.environ,{'TRENDRADAR_ROOT':str(self.root),'READER_DATA':str(self.root/'reader')})
        self.env.start()
        spec=importlib.util.spec_from_file_location('reader_test_module',Path(__file__).with_name('server.py'))
        self.m=importlib.util.module_from_spec(spec);spec.loader.exec_module(self.m);self.m.init()
        with self.m.connect() as db:
            db.execute('INSERT INTO articles(url,title,source,category,collected,last_seen,source_kind) VALUES(?,?,?,?,?,?,?)',
                       ('https://example.com/story','Sample','BBC',self.m.CATEGORIES[0],self.m.now(),self.m.now(),'rss'))
        self.id=1
    def tearDown(self):
        self.m.POOL.shutdown(wait=True);self.env.stop();self.temp.cleanup()
    def test_structured_body_cached_without_changing_read_or_old_results(self):
        with self.m.connect() as db:
            db.execute("UPDATE articles SET read_at='already-read',summary='existing summary' WHERE id=1")
        document={'text':'Original body', 'markdown':'# Original body', 'metadata':{'extractor':'trafilatura'}}
        with patch.object(self.m._WEB_EXTRACT,'read_article',return_value=document) as fetch:
            self.assertEqual(self.m.fetch_body(self.m.item(1)),'Original body')
            self.assertEqual(self.m.fetch_body(self.m.item(1)),'Original body')
            fetch.assert_called_once()
        article=self.m.item(1)
        self.assertEqual(article['body_markdown'],'# Original body')
        self.assertEqual(json.loads(article['body_metadata']),document['metadata'])
        self.assertEqual(article['read_at'],'already-read')
        self.assertEqual(article['summary'],'existing summary')
        self.m.init()
        self.assertEqual(self.m.item(1)['body'],'Original body')

    def test_nutrition_memo_bridge_has_live_engine_helpers_and_stable_key(self):
        import hashlib
        self.assertTrue(callable(self.m.engine_enabled));self.assertTrue(callable(self.m.engine_url))
        response=Mock(status_code=200);response.json.return_value={'id':'verified-memo'}
        session=Mock();session.post.return_value=response
        with patch.object(self.m,'engine_enabled',return_value=True),patch.object(self.m.requests,'Session',return_value=session):
            self.assertEqual(self.m.report_memo('nutrition:10.1234/test','核验正文'),{'id':'verified-memo'})
        args,kwargs=session.post.call_args
        self.assertTrue(args[0].startswith('http://127.0.0.1:'))
        self.assertTrue(args[0].endswith('/api/integration/news-memo'))
        self.assertEqual(kwargs['json'],{'key':hashlib.sha256(b'nutrition:10.1234/test').hexdigest(),'content':'核验正文'})
    def test_legacy_cache_needs_no_network(self):
        with self.m.connect() as db:
            db.execute("UPDATE articles SET body='Legacy cached text' WHERE id=1")
        with patch.object(self.m._WEB_EXTRACT,'read_article') as fetch:
            self.assertEqual(self.m.fetch_body(self.m.item(1)),'Legacy cached text')
            fetch.assert_not_called()
    def test_ai_uses_structure_when_available(self):
        with self.m.connect() as db:
            db.execute("UPDATE articles SET body='Plain original',body_markdown='# Research section\nStructured facts' WHERE id=1")
        with patch.object(self.m._SUMMARY_ENGINE,'summarize',return_value=('Summary',{'engine':'steipete/summarize'})) as ai:
            self.assertEqual(self.m.generate(1,'summary'),'Summary')
        self.assertIn('# Research section',ai.call_args.args[0])
        self.assertEqual(json.loads(self.m.item(1)['summary_metadata'])['engine'],'steipete/summarize')
        with patch.object(self.m._SUMMARY_ENGINE,'summarize') as again:
            self.assertEqual(self.m.generate(1,'summary'),'Summary');again.assert_not_called()

    def test_failed_summary_review_never_saves_or_marks_read(self):
        with self.m.connect() as db:db.execute("UPDATE articles SET body='Full cached original' WHERE id=1")
        with patch.object(self.m._SUMMARY_ENGINE,'summarize',side_effect=ValueError('核验未通过')):
            with self.assertRaisesRegex(ValueError,'核验未通过'):self.m.generate(1,'summary')
        self.assertIsNone(self.m.item(1)['summary']);self.assertIsNone(self.m.item(1)['read_at'])

    def test_simultaneous_outlets_reuse_one_summary(self):
        import concurrent.futures,threading
        ready=threading.Event();release=threading.Event()
        with self.m.connect() as db:db.execute("UPDATE articles SET body='Full cached original' WHERE id=1")
        def summary(*a,**kw):
            ready.set();release.wait(3);return ('Shared summary',{'engine':'steipete/summarize'})
        with patch.object(self.m._SUMMARY_ENGINE,'summarize',side_effect=summary) as engine,concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            first=pool.submit(self.m.generate,1,'summary');self.assertTrue(ready.wait(2))
            second=pool.submit(self.m.generate,1,'summary');release.set()
            self.assertEqual(first.result(3),second.result(3));self.assertEqual(engine.call_count,1)
    def test_extraction_failure_does_not_cache_or_call_ai(self):
        with patch.object(self.m._WEB_EXTRACT,'read_article',side_effect=ValueError('HTTP 403')), patch.object(self.m,'ai') as ai:
            with self.assertRaisesRegex(ValueError,'HTTP 403'):self.m.generate(1,'summary')
            ai.assert_not_called()
        self.assertIsNone(self.m.item(1)['body'])
        self.assertIsNone(self.m.item(1)['body_markdown'])
    def test_tracking_removed_but_meaningful_query_kept(self):
        self.assertEqual(self.m.canonical('https://example.com/a?story=1&utm_source=rss#top'),'https://example.com/a?story=1')
        self.assertNotEqual(self.m.canonical('https://example.com/?id=1'),self.m.canonical('https://example.com/?id=2'))
    def test_categories_put_international_last_without_changing_classification(self):
        self.assertEqual(self.m.CATEGORIES,['汽车、自动驾驶与 AI','科技','科学','国际头条'])
        self.assertEqual(self.m.classify('A diplomacy report','nyt-world'),self.m.CATEGORIES[3])
        self.assertEqual(self.m.classify('A new AI model','other'),self.m.CATEGORIES[0])
        self.assertEqual(self.m.classify('A new telescope discovery','phys-org'),self.m.CATEGORIES[2])
        self.assertEqual(self.m.classify('A technology report','other'),self.m.CATEGORIES[1])
        self.assertEqual(self.m.classify('A report','other','地缘外交'),self.m.CATEGORIES[3])
    def test_title_translation_is_cached_and_original_survives_restart(self):
        with self.m.connect() as db:
            db.execute("UPDATE articles SET title='AI researchers publish a new report' WHERE id=1")
        with patch.dict(os.environ, {'AI_API_KEY':'test-only'}), patch.object(self.m,'recent_batch',return_value=[{'id':1}]), patch.object(self.m,'ai',return_value='[{"id":1,"title_zh":"AI 研究人员发布新报告"}]') as ai:
            self.assertEqual(self.m.translate_titles_once(),1)
            self.assertEqual(self.m.translate_titles_once(),0)
            self.assertEqual(ai.call_count,1)
        self.m.init()
        a=self.m.item(1)
        self.assertEqual(a['title'],'AI researchers publish a new report')
        self.assertEqual(a['title_zh'],'AI 研究人员发布新报告')
    def test_chinese_headlines_with_english_brands_stay_unchanged(self):
        self.assertFalse(self.m.foreign_title('OpenAI 发布 AI 行业报告'))
        self.assertTrue(self.m.foreign_title('OpenAI publishes its latest AI report'))
        with patch.dict(os.environ, {'AI_API_KEY':'test-only'}), patch.object(self.m,'recent_batch',return_value=[{'id':1}]), patch.object(self.m,'ai') as ai:
            with self.m.connect() as db: db.execute("UPDATE articles SET title='OpenAI 发布新报告' WHERE id=1")
            self.assertEqual(self.m.translate_titles_once(),0)
            ai.assert_not_called()
    def test_invalid_title_results_preserve_original_and_back_off(self):
        with self.m.connect() as db: db.execute("UPDATE articles SET title='Scientists announce a discovery' WHERE id=1")
        for bad in ['not json','[{"id":2,"title_zh":"错误匹配"}]','[{"id":1,"title_zh":"Still English"}]']:
            with self.m.connect() as db: db.execute('UPDATE articles SET title_translation_attempt=NULL WHERE id=1')
            with patch.dict(os.environ, {'AI_API_KEY':'test-only'}), patch.object(self.m,'recent_batch',return_value=[{'id':1}]), patch.object(self.m,'ai',return_value=bad) as ai:
                self.assertEqual(self.m.translate_titles_once(),0)
                self.assertEqual(self.m.translate_titles_once(),0)
                self.assertEqual(ai.call_count,1)
                self.assertIsNone(self.m.item(1)['title_zh'])
    def test_title_translation_only_processes_current_or_visible_items(self):
        with self.m.connect() as db: db.execute("UPDATE articles SET title='Scientists announce a discovery' WHERE id=1")
        with patch.dict(os.environ, {'AI_API_KEY':'test-only'}), patch.object(self.m,'recent_batch',return_value=[]), patch.object(self.m,'ai',return_value='[{"id":1,"title_zh":"科学家宣布新发现"}]') as ai:
            self.assertEqual(self.m.translate_titles_once(),0)
            ai.assert_not_called()
            self.m.TITLE_REQUESTS.add(1)
            self.assertEqual(self.m.translate_titles_once(),1)
    def test_api_search_matches_chinese_and_original_titles(self):
        from starlette.testclient import TestClient
        with self.m.connect() as db:
            db.execute("UPDATE articles SET title='Scientists announce a discovery',title_zh='科学家宣布新发现' WHERE id=1")
        client=TestClient(self.m.app,base_url='http://localhost')
        for query in ['科学家','Scientists']:
            result=client.get('/api/articles',params={'state':'all','search':query})
            self.assertEqual(result.status_code,200)
            self.assertEqual(result.json()['items'][0]['title_zh'],'科学家宣布新发现')
    def test_read_survives_reimport_and_restart(self):
        path=self.root/'output/rss/2026-12-26.db';path.parent.mkdir(parents=True)
        src=sqlite3.connect(path)
        src.executescript('CREATE TABLE rss_items(title,url,feed_id,published_at,first_crawl_time);CREATE TABLE rss_feeds(id,name);')
        src.execute('INSERT INTO rss_feeds VALUES(?,?)',('bbc-world','BBC'))
        src.execute('INSERT INTO rss_items VALUES(?,?,?,?,?)',('New title','https://example.com/story?utm_source=feed','bbc-world','2026-12-26','12:00'))
        src.commit()
        with self.m.connect() as db: db.execute('UPDATE articles SET read_at=? WHERE id=1',('read yesterday',))
        self.m.import_data();self.assertIsNone(self.m.LAST_IMPORT['error'])
        src.execute('INSERT INTO rss_items VALUES(?,?,?,?,?)',('New story','https://example.com/other','bbc-world','2026-12-26','18:00'))
        src.commit();src.close();self.m.import_data();self.m.init()
        with self.m.connect() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM articles').fetchone()[0],2)
            self.assertEqual(db.execute('SELECT read_at FROM articles WHERE id=1').fetchone()[0],'read yesterday')
    def test_flomo_single_post_and_format(self):
        self.m.SETTINGS.write_text(json.dumps({'flomo_webhook':'https://flomoapp.com/iwh/test/secret/'}))
        response=Mock(status_code=200);response.json.return_value={'code':0,'data':{'id':42}}
        session=Mock();session.post.return_value=response
        with patch.object(self.m,'generate',return_value='这是一条基于正文的总结。'),patch.object(self.m.requests,'Session',return_value=session):
            self.m.save_flomo(1);self.m.save_flomo(1)
        self.assertEqual(session.post.call_count,1)
        content=session.post.call_args.kwargs['json']['content']
        self.assertIn('https://example.com/story',content);self.assertIn('#Resources/trendradar',content)
        self.assertEqual(self.m.item(1)['flomo_state'],'saved')
    def test_uncertain_post_never_retried_automatically(self):
        self.m.SETTINGS.write_text(json.dumps({'flomo_webhook':'https://flomoapp.com/iwh/test/secret/'}))
        session=Mock();session.post.side_effect=self.m.requests.Timeout()
        with patch.object(self.m,'generate',return_value='summary'),patch.object(self.m.requests,'Session',return_value=session):
            with self.assertRaises(ValueError): self.m.save_flomo(1)
            with self.assertRaises(ValueError): self.m.save_flomo(1)
        self.assertEqual(session.post.call_count,1);self.assertEqual(self.m.item(1)['flomo_state'],'uncertain')
    def test_missing_body_never_calls_ai_or_flomo(self):
        with patch.object(self.m,'fetch_body',side_effect=ValueError('正文不可用')),patch.object(self.m,'ai') as ai:
            with self.assertRaises(ValueError): self.m.generate(1,'summary')
            ai.assert_not_called()
    def test_summary_cached(self):
        with self.m.connect() as db: db.execute('UPDATE articles SET summary=? WHERE id=1',('cached',))
        with patch.object(self.m,'fetch_body') as fetch:
            self.assertEqual(self.m.generate(1,'summary'),'cached');fetch.assert_not_called()
    def test_batch_preserves_overflow_and_read_state(self):
        with self.m.connect() as db:
            for category in self.m.CATEGORIES:
                for i in range(20):
                    db.execute('INSERT INTO articles(url,title,source,category,collected,last_seen,published,source_kind,discovered_at) VALUES(?,?,?,?,?,?,?,?,?)',
                        (f'https://example.com/{category}/{i}','Recent','RSS',category,self.m.now(),self.m.now(),self.m.now(),'rss',self.m.now()))
        self.m.refresh_news_batch('first')
        with self.m.connect() as db:
            first=self.m.recent_batch(db)
            self.assertEqual(len(first),80)
            db.execute('UPDATE articles SET read_at=? WHERE id=?',(self.m.now(),first[0]['id']))
            after=self.m.recent_batch(db)
            self.assertEqual(len(after),79)
            self.assertEqual({r['id'] for r in after},{r['id'] for r in first[1:]})
    def test_discovery_cursor_keeps_delayed_articles_after_sleep(self):
        self.m.refresh_news_batch('initial')
        yesterday=(self.m.datetime.now(self.m.timezone.utc)-self.m.timedelta(hours=30)).isoformat()
        delayed=(self.m.datetime.now(self.m.timezone.utc)-self.m.timedelta(hours=12)).isoformat()
        with self.m.connect() as db:
            db.execute('UPDATE news_batches SET cursor=?',(yesterday,))
            db.execute('INSERT INTO articles(url,title,source,category,collected,last_seen,published,source_kind,discovered_at) VALUES(?,?,?,?,?,?,?,?,?)',
                ('https://example.com/delayed','Delayed','RSS',self.m.CATEGORIES[0],self.m.now(),self.m.now(),yesterday,'rss',delayed))
        self.m.refresh_news_batch('success-after-sleep')
        with self.m.connect() as db:
            ids={r['id'] for r in self.m.recent_batch(db)}
            delayed_id=db.execute("SELECT id FROM articles WHERE url='https://example.com/delayed'").fetchone()[0]
            self.assertIn(delayed_id,ids)
            count=db.execute('SELECT count(*) FROM news_batches').fetchone()[0]
        self.m.refresh_news_batch('success-after-sleep')
        with self.m.connect() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM news_batches').fetchone()[0],count)
        self.m.refresh_news_batch('next-success')
        with self.m.connect() as db: self.assertEqual(len(self.m.recent_batch(db)),0)
    def test_legacy_hotlist_hour_dash_minute_migration(self):
        with self.m.connect() as db:
            db.execute("INSERT INTO articles(url,title,source,category,collected,last_seen,published,source_kind) VALUES('https://example.com/hot','Hot','baidu',?,'2026-12-26T16-14','2026-12-26','16-14','news')",(self.m.CATEGORIES[0],))
        self.m.init()
        with self.m.connect() as db:
            row=db.execute("SELECT collected,published,julianday(collected,'-8 hours') FROM articles WHERE url='https://example.com/hot'").fetchone()
            self.assertEqual(row['collected'],'2026-12-26T16:14')
            self.assertEqual(row['published'],'2026-12-26T16:14+08:00')
            self.assertIsNotNone(row[2])
    def test_kindle_route_requires_csrf_and_preserves_read_state(self):
        from starlette.testclient import TestClient
        from starlette.responses import JSONResponse
        from unittest.mock import AsyncMock
        service=Mock();service.api=AsyncMock(return_value=JSONResponse({'job_id':'mock-only'}))
        client=TestClient(self.m.app,base_url='http://localhost')
        before=self.m.item(1)['read_at']
        with patch.object(self.m,'kindle_service',return_value=service):
            self.assertEqual(client.post('/api/kindle/queue',json={'id':1}).status_code,403)
            service.api.assert_not_called()
            self.assertEqual(client.post('/api/kindle/queue',json={'id':1},headers={'X-Reader-Token':self.m.TOKEN,'Origin':'https://other.example'}).status_code,403)
            response=client.post('/api/kindle/queue',json={'id':1},headers={'X-Reader-Token':self.m.TOKEN})
            self.assertEqual(response.status_code,200);self.assertEqual(response.json()['job_id'],'mock-only')
            self.assertEqual(self.m.item(1)['read_at'],before)

    def test_live_library_is_read_only_and_uses_session_read_state(self):
        from starlette.testclient import TestClient
        client=TestClient(self.m.app,base_url='http://localhost')
        with self.m.connect() as db:db.execute('INSERT INTO media_reads VALUES(?,?)',('session:live-1','already-read'))
        response=Mock(ok=True);response.json.return_value={'items':[{'id':'live-1','transcript_available':True}],'total':1}
        session=Mock();session.request.return_value=response
        with patch.object(self.m.requests,'Session',return_value=session):
            result=client.get('/api/media/library?limit=12&offset=0')
            self.assertEqual(result.status_code,200)
            entry=result.json()['items'][0]
            self.assertEqual(entry['reader_key'],'session:live-1');self.assertEqual(entry['read_at'],'already-read')
            self.assertEqual(session.request.call_args.args[0],'GET')
            self.assertEqual(session.request.call_args.args[1],'http://127.0.0.1:8789/api/library')
            rejected=client.post('/api/media/library',json={},headers={'X-Reader-Token':self.m.TOKEN})
            self.assertEqual(rejected.status_code,405);self.assertEqual(session.request.call_count,1)

    def test_private_addresses_and_fake_webhooks_rejected(self):
        with self.assertRaises(ValueError): self.m.public_url('http://127.0.0.1/secret')
        for url in ['http://flomoapp.com/iwh/a','https://evil.test/iwh/a','https://flomoapp.com.evil.test/iwh/a']:
            with self.assertRaises(ValueError): self.m.validate_flomo(url)

if __name__=='__main__': unittest.main(verbosity=2)
