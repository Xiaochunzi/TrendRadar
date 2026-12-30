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
        self.ai.side_effect=[{'stories':[{'title':'目题章文','author':'作者','topic':'社会'}]},
         {'title':'目题章文'},{'author':'作者','topic':'社会','lede':'一句导读','what':'文章讨论的问题','analysis':'观察和推理','takeaways':['问题一'],'limits':'这是历史资料'}]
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
        self.answers();day=self.m.run_daily();self.assertEqual(self.m.run_daily(),day)
        a=self.m.item(day);self.assertEqual(a['article_title'],'目题章文');self.assertIsNone(a['read_at'])
        self.assertEqual(self.ai.call_count,3);self.assertIn('字文始原是这',self.ai.call_args.args[1])
        self.assertNotIn('text_path',self.request('item/'+day));self.assertNotIn('字文始原是这',a['body'])
        status=self.request('status');self.assertEqual(status['unread'],1)
        self.request('read','POST',{'day':day,'read':True});self.assertEqual(self.request('status')['unread'],0)
    def test_non_source_title_rejected(self):
        self.ai.return_value={'stories':[{'title':'编名章文的造编'}]}
        with self.assertRaisesRegex(ValueError,'完整文章'):self.m.explain(self.issue(),self.ima.fetch.return_value,[])
    def test_incomplete_selected_article_not_published(self):
        self.ai.side_effect=[{'stories':[{'title':'目题章文'}]},{'title':'目题章文'},{'error':'不完整'}]
        with self.assertRaisesRegex(ValueError,'完整性'):self.m.explain(self.issue(),self.m.normalize_pdf_text(self.ima.fetch.return_value),[])
    def test_same_issue_other_format_not_reused(self):
        self.answers();self.m.run_daily()
        self.ima.listing.side_effect=lambda folder:[{'media_id':'txt','title':'三联生活周刊2025年第52期.txt','media_type':13}]
        with patch.object(magazine,'today',return_value='2099-01-01'):
            with self.assertRaisesRegex(ValueError,'尚未讲解'):self.m.run_daily()
        self.assertEqual(self.ai.call_count,3)
    def test_disabled_schedule_does_not_run(self):
        with patch.object(self.m,'config',return_value={'enabled':False,'hour':6}),patch.object(self.m,'enqueue') as queued:
            self.m.tick();queued.assert_not_called()

if __name__=='__main__':unittest.main()
