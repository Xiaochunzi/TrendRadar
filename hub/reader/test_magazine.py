import asyncio,importlib.util,json,tempfile,unittest
from pathlib import Path
from unittest.mock import Mock,patch
from starlette.requests import Request

def module(name):
    spec=importlib.util.spec_from_file_location('test_'+name,Path(__file__).with_name(name+'.py'))
    m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m
magazine=module('magazine');reports=module('reports')

class MagazineTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.ai=Mock();self.ima=Mock();self.quota=reports.Reports(self.root/'reports',Mock(),Mock())
        self.m=magazine.Magazine(self.root/'magazine',self.ai,self.quota,self.ima)
        (self.m.data/'config.json').write_text(json.dumps({'enabled':True,'folder_id':'root','hour':6}))
        self.entry={'media_id':'pdf','title':'三联生活周刊2025年第52期.pdf','media_type':1}
        self.ima.listing.side_effect=lambda folder: {'root':[{'media_id':'year','media_type':99,'title':'2025'}],'year':[self.entry]}[folder]
        self.ima.fetch.return_value='文章题目'+chr(10)*2+('这是原始文字，包含文章的论证与局限。'*200)
    def tearDown(self):
        for m in (self.m,self.quota):m.close();m.pool.shutdown(wait=True)
        self.tmp.cleanup()
    def issue(self):
        self.m.catalog()
        with self.m.connect() as db:return dict(db.execute('SELECT * FROM issues LIMIT 1').fetchone())
    def answers(self):
        self.entry['media_type']=13;self.entry['title']='三联生活周刊2025年第52期.txt'
        self.ima.fetch.return_value='# 文章题目\n\n'+('这是原始文字，包含文章的论证与局限。'*200)
        self.m.download_text=Mock(side_effect=lambda key:self.ima.fetch())
        def answer(prompt,text,**kw):
            if '逐段完整审阅' in prompt:return {'reviewed':[p['pid'] for p in json.loads(text)['paragraphs']],'replace':[],'flags':[]}
            if '从候选中挑' in prompt:return {'title':'文章题目'}
            return {'author':'作者','topic':'社会','lede':'一句导读','what':'文章讨论的问题'*20,'analysis':'观察和推理','takeaways':['问题一'],'limits':'这是历史资料'}
        self.ai.side_effect=answer
    def request(self,path,method='GET',body=None):
        async def receive():return {'type':'http.request','body':json.dumps(body or {}).encode(),'more_body':False}
        scope={'type':'http','method':method,'path':'/api/magazine/'+path,'query_string':b'','headers':[],'path_params':{'path':path}}
        return json.loads(asyncio.run(self.m.api(Request(scope,receive))).body)
    def test_catalog_nested_and_ignores_other_media(self):
        self.assertEqual(self.m.catalog(),1);self.assertEqual(self.issue()['issue_number'],52)
        self.assertEqual(magazine.Magazine.issue_number('2024年第1-2期.txt'),(2024,2))
    def test_chunks_preserve_all_characters_without_truncation(self):
        text='字'*40000;parts=self.m.chunks(text)
        self.assertEqual(''.join(parts),text);self.assertTrue(all(len(x)<=6500 for x in parts))
    def test_text_article_finder_keeps_only_full_features(self):
        text='# 文章甲'+chr(10)+('完整正文。'*300)+chr(10)+'# 数字'+chr(10)+('短讯。'*30)+chr(10)+'# 文章乙'+chr(10)+('另一篇完整文章。'*250)
        rows=self.m.text_articles(text)
        self.assertEqual([r['title'] for r in rows],['文章甲','文章乙'])
    def test_json_fence_and_non_object_rejected(self):
        fence=chr(96)*3
        self.assertEqual(self.m.parse_json(fence+'json'+chr(10)+'{"stories":[]}'+chr(10)+fence),{'stories':[]})
        with self.assertRaises(ValueError):self.m.parse_json('[]')
    def test_pdf_normalization_restores_reversed_lines_and_page_markers(self):
        raw='[PDF页序 1]'+chr(10)+'网活生联三-动运众小:式方活生度年5202'+chr(10)+'abc'+chr(0)
        normalized=self.m.normalize_pdf_text(raw)
        self.assertEqual(normalized,'[PDF页序 1]'+chr(10)+'2025年度生活方式:小众运动-三联生活网'+chr(10)+'cba')
    def test_cache_free_and_shared_budget_enforced(self):
        issue=self.issue();text=self.m.fetch_issue(issue)
        self.assertEqual(self.m.fetch_issue(issue),text);self.assertEqual(self.ima.fetch.call_count,1)
        with self.quota.connect() as db:self.assertEqual(db.execute('SELECT count(*) FROM fetches').fetchone()[0],1)
        with patch.object(self.quota,'config',return_value={'daily_fetch_limit':1}):
            with self.assertRaisesRegex(ValueError,'预算'):self.m.reserve_read('other')
    def test_account_quota_stops_following_reads(self):
        issue=self.issue();self.ima.fetch.side_effect=magazine.source.IMAError('额度已用完',quota=True)
        with self.assertRaises(ValueError):self.m.fetch_issue(issue)
        with self.assertRaisesRegex(ValueError,'额度'):self.m.reserve_read('other')
    def test_daily_run_rereads_source_and_is_idempotent(self):
        self.answers();day=self.m.run_daily();calls=self.ai.call_count;self.assertEqual(self.m.run_daily(),day)
        a=self.m.item(day);self.assertEqual(a['article_title'],'文章题目');self.assertIsNone(a['read_at'])
        self.assertEqual(self.ai.call_count,calls);self.assertIn('这是原始文字',self.ai.call_args.args[1])
        self.assertEqual(a['original'],self.ima.fetch.return_value);self.assertEqual(a['content_state'],'ready')
        self.assertNotIn('text_path',self.request('item/'+day));self.assertNotIn('这是原始文字',a['body'])
        status=self.request('status');self.assertEqual(status['unread'],1)
        self.request('read','POST',{'day':day,'read':True});self.assertEqual(self.request('status')['unread'],0)
    def test_non_source_title_rejected(self):
        self.answers();self.ai.side_effect=None;self.ai.return_value={'title':'编造的文章名'}
        with self.assertRaisesRegex(ValueError,'候选'):self.m.explain(self.issue(),self.ima.fetch.return_value,[])
    def test_incomplete_selected_article_not_published(self):
        self.answers();answer=self.ai.side_effect
        self.ai.side_effect=lambda prompt,text,**kw: {'error':'不完整'} if '指定文章写' in prompt else answer(prompt,text,**kw)
        with self.assertRaisesRegex(ValueError,'完整性'):self.m.explain(self.issue(),self.ima.fetch.return_value,[])

    def test_legacy_upgrade_preserves_read_and_identity(self):
        self.answers();day=self.m.run_daily()
        with self.m.connect() as db:db.execute("UPDATE editions SET content_state='legacy',original='',read_at='saved' WHERE day=?",(day,))
        self.m.run_daily();a=self.m.item(day)
        self.assertEqual(a['read_at'],'saved');self.assertEqual(a['article_title'],'文章题目');self.assertEqual(a['content_state'],'ready')

    def test_automatic_kindle_dedup_and_uncertain_no_retry(self):
        self.answers();day=magazine.today()
        d=magazine.kindle.Kindle(self.root/'outbox',self.m.kindle_article,lambda a:a['original'],lambda key,action:self.m.item(day)['body'],sender=Mock(),book_builder=magazine.books.epub,config_provider=lambda:{'recipient':'reader@kindle.com','sender':'sender@example.org','host':'smtp.example.org','port':465})
        self.m.delivery=d
        self.m.run_daily();d.pool.shutdown(wait=True)
        self.assertEqual(d.sender.call_count,1);self.assertEqual(self.m.item(day)['kindle']['state'],'accepted')
        self.m.deliver(day);self.assertEqual(d.sender.call_count,1)
        with d.connect() as db:db.execute("UPDATE jobs SET state='uncertain'")
        self.m.deliver(day,retry=True);self.assertEqual(d.sender.call_count,1)
    def test_same_issue_other_format_not_reused(self):
        self.answers();self.m.run_daily();calls=self.ai.call_count
        self.ima.listing.side_effect=lambda folder:[{'media_id':'txt','title':'三联生活周刊2025年第52期.txt','media_type':13}]
        with patch.object(magazine,'today',return_value='2099-01-01'):
            with self.assertRaisesRegex(ValueError,'尚未讲解'):self.m.run_daily()
        self.assertEqual(self.ai.call_count,calls)
    def test_disabled_schedule_does_not_run(self):
        with patch.object(self.m,'config',return_value={'enabled':False,'hour':6}),patch.object(self.m,'enqueue') as queued:
            self.m.tick();queued.assert_not_called()

    def test_flomo_summary_and_original_independent_deduplicated(self):
        self.answers();day=self.m.run_daily();a=self.m.item(day)
        with self.m.connect() as db:db.execute('UPDATE editions SET original=? WHERE day=?',(a['original']*3,day))
        self.quota.save_memo=Mock(return_value={'id':'memo-id'})
        for kind in ('summary','original'):
            self.m.enqueue_flomo(day,kind)
            # Drain worker without replacing the application's executor.
            self.m.pool.submit(lambda:None).result(timeout=5)
            self.assertEqual(self.m.item(day)['flomo'][kind]['state'],'saved')
        calls=self.quota.save_memo.call_count
        self.assertGreaterEqual(calls,3)
        self.m.enqueue_flomo(day,'summary');self.m.enqueue_flomo(day,'original')
        self.assertEqual(self.quota.save_memo.call_count,calls)
        with self.m.connect() as db:
            original=db.execute("SELECT content FROM flomo_parts WHERE kind='original' ORDER BY part").fetchall()
            summary=db.execute("SELECT content FROM flomo_parts WHERE kind='summary'").fetchall()
        self.assertIn('文章讲了什么',summary[0]['content'])
        self.assertIn('这是原始文字',original[0]['content'])
        self.assertTrue(all(len(r['content'])<=4900 for r in original))
        self.assertIsNone(self.m.item(day)['read_at'])

    def test_flomo_uncertain_partial_resume_and_frozen_content(self):
        self.answers();day=self.m.run_daily()
        a=self.m.item(day)
        with self.m.connect() as db:db.execute('UPDATE editions SET original=? WHERE day=?',(a['original']*3,day))
        self.quota.save_memo=Mock(side_effect=[{'id':'first'},ValueError('网络中断')])
        self.m.enqueue_flomo(day,'original');self.m.pool.submit(lambda:None).result(timeout=5)
        state=self.m.item(day)['flomo']['original']
        self.assertEqual(state['state'],'uncertain');self.assertEqual(state['saved'],1)
        with self.m.connect() as db:before=[dict(r) for r in db.execute('SELECT * FROM flomo_parts ORDER BY part')]
        with self.m.connect() as db:db.execute("UPDATE editions SET original='后来改过的内容' WHERE day=?",(day,))
        self.quota.save_memo=Mock(return_value={'id':'verified'})
        self.m.enqueue_flomo(day,'original');self.m.pool.submit(lambda:None).result(timeout=5)
        self.assertEqual(self.quota.save_memo.call_count,len(before)-1)
        self.assertNotIn(':1',self.quota.save_memo.call_args_list[0].args[0])
        self.assertEqual(self.quota.save_memo.call_args_list[0].args[1],before[1]['content'])
        self.assertEqual(self.m.item(day)['flomo']['original']['state'],'saved')

    def test_flomo_invalid_kind_or_unproofread_rejected(self):
        self.answers();day=self.m.run_daily()
        with self.assertRaises(ValueError):self.m.enqueue_flomo(day,'other')
        with self.m.connect() as db:db.execute("UPDATE editions SET content_state='legacy' WHERE day=?",(day,))
        with self.assertRaisesRegex(ValueError,'精校'):self.m.enqueue_flomo(day,'original')

if __name__=='__main__':unittest.main()
