import asyncio
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock,patch

spec=importlib.util.spec_from_file_location('reports_test',Path(__file__).with_name('reports.py'))
reports=importlib.util.module_from_spec(spec);spec.loader.exec_module(reports)


class ReportTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.ai=Mock();self.memo=Mock(return_value={'id':'memo-1'})
        self.m=reports.Reports(self.root/'data',self.ai,self.memo)
        self.mid='pdf-test';self.entry={'media_id':self.mid,'title':'机构-智能驾驶城市NOA报告-261225.pdf','media_type':3}
        self.m.upsert(self.entry,'2026-12-25')
        self.config(enabled=False,daily_fetch_limit=2,summary_engine='legacy')
    def tearDown(self):
        self.m.close();self.m.pool.shutdown(wait=True);self.temp.cleanup()
    def config(self,**fields):
        p=self.m.data/'config.json';d=json.loads(p.read_text()) if p.exists() else {};d.update(fields);p.write_text(json.dumps(d))
    def test_categories_include_models_and_agents(self):
        self.assertEqual(reports.source.category('大模型Agent应用商业化报告'),'AI')
        self.assertEqual(reports.source.category('汽车电驱年度策略'),'汽车')
        self.assertEqual(reports.source.category('半导体材料年度策略'),'芯片')
        self.assertEqual(reports.source.category('城市NOA系统报告'),'智能驾驶')

    def test_daily_budget_can_exceed_old_fifteen_cap(self):
        self.config(daily_fetch_limit=30)
        self.assertEqual(self.m.config()['daily_fetch_limit'],30)
        self.config(daily_fetch_limit=1000)
        self.assertEqual(self.m.config()['daily_fetch_limit'],100)

    def test_ima_rate_limit_cools_down_without_marking_daily_quota(self):
        src=reports.source;api=src.IMASource('kb','root')
        api.credentials=Mock(return_value=('client','private'))
        response=Mock(status_code=429,headers={'Retry-After':'120'})
        api.session.post=Mock(return_value=response)
        with patch.object(src,'PACING',src.SimpleNamespace(lock=src.threading.Lock(),next_at=0.0,cooldown_until=0.0)):
            with self.assertRaises(src.IMAError) as error:api.call('get_media_info',{})
            self.assertFalse(error.exception.quota)
            with self.assertRaisesRegex(src.IMAError,'冷却'):api.call('get_media_info',{})
            self.assertEqual(api.session.post.call_count,1)
            self.assertGreater(src.PACING.cooldown_until-src.time.monotonic(),110)

    def test_ima_requests_are_spaced_and_successful(self):
        src=reports.source;api=src.IMASource('kb','root')
        api.credentials=Mock(return_value=('client','private'))
        response=Mock(status_code=200);response.json.return_value={'code':0,'data':{'ok':True}}
        api.session.post=Mock(return_value=response)
        with patch.object(src,'PACING',src.SimpleNamespace(lock=src.threading.Lock(),next_at=0.0,cooldown_until=0.0)),patch.object(src.time,'sleep') as sleep:
            self.assertEqual(api.call('get_media_info',{}),{'ok':True})
            api.call('get_media_info',{})
            self.assertEqual(sleep.call_count,1)
            self.assertGreater(sleep.call_args.args[0],1.8)

    def test_shared_budget_preserves_magazine_reservation_without_increasing_total(self):
        self.config(daily_fetch_limit=2,magazine_reserved_reads=1)
        with self.m.connect() as db:
            db.execute('INSERT INTO fetches VALUES(?,?,?)',(reports.today(),'other-report','cached'))
        api=Mock()
        with self.assertRaisesRegex(ValueError,'预留'):self.m.acquire(self.mid,api)
        api.fetch.assert_not_called()
        with self.m.connect() as db:
            db.execute('INSERT INTO fetches VALUES(?,?,?)',(reports.today(),'magazine:issue','cached'))
        with self.assertRaisesRegex(ValueError,'预算'):self.m.acquire(self.mid,api)
        api.fetch.assert_not_called()
    def test_cache_and_ai_do_not_mark_person_read(self):
        quote='公司本年度出货数量增长，但报告未提供可比测试条件。'
        other='研究报告同时提示客户集中度和生产交付仍存在不确定性。'
        self.m.cache(self.mid,(quote+other)*12)
        self.ai.side_effect=[json.dumps({'notes':'存在增长和测试口径限制','evidence':[{'quote':quote,'page':None},{'quote':other,'page':None}]},ensure_ascii=False),'基于正文的分析']
        self.m.analyse(self.mid)
        a=self.m.item(self.mid)
        self.assertIsNotNone(a['ai_reviewed_at']);self.assertIsNone(a['read_at'])
        self.m.analyse(self.mid);self.assertEqual(self.ai.call_count,2)
    def test_cache_change_invalidates_analysis_but_preserves_read(self):
        self.m.cache(self.mid,'initial text')
        with self.m.connect() as db:db.execute("UPDATE reports SET analysis='old',read_at='yesterday',ai_reviewed_at='now' WHERE id=?",(self.mid,))
        self.m.cache(self.mid,'changed text')
        self.assertIsNone(self.m.item(self.mid)['analysis'])
        self.assertEqual(self.m.item(self.mid)['read_at'],'yesterday')
    def test_quote_and_page_must_match_original(self):
        self.m.cache(self.mid,'[PDF页序 1]\n这是实际的原始正文，提供了技术测试的条件与风险。'*20)
        self.ai.return_value=json.dumps({'notes':'note','evidence':[{'quote':'这是编造出来的引用，不存在于报告','page':1},{'quote':'这是实际的原始正文，提供了技术测试的条件与风险。','page':2}]},ensure_ascii=False)
        with self.assertRaisesRegex(ValueError,'证据不足'):self.m.analyse(self.mid)
        self.assertIsNone(self.m.item(self.mid)['ai_reviewed_at'])

    def test_summarize_only_runs_after_evidence_gate_and_preserves_sources(self):
        self.config(summary_engine='summarize')
        quote='公司本年度出货数量增长，但报告未提供可比测试条件。'
        other='研究报告同时提示客户集中度和生产交付仍存在不确定性。'
        self.m.cache(self.mid,(quote+other)*12)
        self.ai.return_value=json.dumps({'notes':'增长和口径限制','evidence':[{'quote':quote,'page':None},{'quote':other,'page':None}]})
        with patch.object(reports.summary_engine,'summarize',return_value=('新深读',{'engine':'steipete/summarize'})) as summary:
            self.m.analyse(self.mid)
            self.assertIn(quote,summary.call_args.args[0]);self.assertIn('不得推荐买卖股票',summary.call_args.kwargs['instructions'])
        result=self.m.item(self.mid)
        self.assertEqual(len(result['evidence']),2);self.assertIsNone(result['read_at'])
        self.assertEqual(json.loads(result['summary_metadata'])['engine'],'steipete/summarize')
        self.m.cache(self.mid,'changed source')
        self.assertIsNone(self.m.item(self.mid)['summary_metadata'])
        with patch.object(reports.summary_engine,'summarize') as summary:
            with self.assertRaisesRegex(ValueError,'证据不足'):self.m.analyse(self.mid)
            summary.assert_not_called()
    def test_fetch_reservations_include_failures_and_cached_is_free(self):
        api=Mock();api.fetch.side_effect=reports.source.IMAError('读取失败')
        with self.assertRaises(ValueError):self.m.acquire(self.mid,api)
        with self.assertRaisesRegex(ValueError,'今天已经尝试'):self.m.acquire(self.mid,api)
        self.assertEqual(api.fetch.call_count,1)
        self.m.cache(self.mid,'cached text')
        self.assertEqual(self.m.acquire(self.mid,api),'cached text')
    def test_quota_refusal_stops_other_fetches(self):
        api=Mock();api.fetch.side_effect=reports.source.IMAError('额度已满',quota=True)
        with self.assertRaises(ValueError):self.m.acquire(self.mid,api)
        self.m.upsert({'media_id':'second','title':'AI report'},'2026-12-25')
        with self.assertRaisesRegex(ValueError,'额度已用完'):self.m.acquire('second',api)
        self.assertEqual(api.fetch.call_count,1)
    def test_budget_shared_by_different_documents(self):
        self.config(daily_fetch_limit=1)
        api=Mock();api.fetch.return_value='text'*40
        self.m.acquire(self.mid,api)
        self.m.upsert({'media_id':'second','title':'AI report'},'2026-12-25')
        with self.assertRaisesRegex(ValueError,'今日读取预算'):self.m.acquire('second',api)
        self.assertEqual(api.fetch.call_count,1)
    def test_legacy_import_is_idempotent_and_preserves_read(self):
        runs=self.root/'legacy/runs';day=runs/'2026-12-25';(day/'txt').mkdir(parents=True)
        (day/'inventory.json').write_text(json.dumps({'complete':True,'date_entries':[self.entry]}))
        (day/'txt/report.txt').write_text('cached legacy body')
        (day/'candidates.json').write_text(json.dumps({'candidates':[dict(self.entry,status='extracted',txt='txt/report.txt')]}))
        (day/'brief-2026-12-26.md').write_text('# 历史日报\n真实正文')
        self.config(legacy_runs=str(runs))
        self.m.import_legacy()
        with self.m.connect() as db:db.execute("UPDATE reports SET read_at='read' WHERE id=?",(self.mid,))
        self.m.import_legacy()
        self.assertEqual(self.m.item(self.mid,True)['text'],'cached legacy body')
        self.assertEqual(self.m.item(self.mid)['read_at'],'read')
        with self.m.connect() as db:self.assertEqual(db.execute('SELECT count(*) FROM editions').fetchone()[0],1)
        api=Mock();api.inventory.return_value=('2026-12-25',[self.entry])
        with patch.object(reports.source,'IMASource',return_value=api):self.m.scan()
        self.ai.assert_not_called();api.fetch.assert_not_called()
    def test_disabled_scheduler_does_not_scan(self):
        with patch.object(self.m,'enqueue') as enqueue:self.m.tick();enqueue.assert_not_called()
    def test_completed_daily_scan_not_repeated(self):
        self.config(enabled=True,hour=0)
        with self.m.connect() as db:db.execute('INSERT INTO scans VALUES(?,?,?,?)',(reports.today(),reports.now(),'done','no new'))
        with patch.object(self.m,'enqueue') as enqueue:self.m.tick();enqueue.assert_not_called()
    def test_flomo_deduplicates_and_keeps_report_link(self):
        self.config(reader_url='https://reader.example')
        with patch.object(self.m,'analyse',return_value='有出处的总结'):
            self.m.save(self.mid);self.m.save(self.mid)
        self.assertEqual(self.memo.call_count,1)
        key,content=self.memo.call_args.args
        self.assertEqual(key,'ima:'+self.mid)
        self.assertIn('https://reader.example/#reports/'+self.mid,content)
        self.assertIn('#Resources/trendradar',content)
    def test_flomo_uncertain_retry_reuses_same_key(self):
        self.memo.side_effect=[ValueError('timeout'),{'id':'same'}]
        with patch.object(self.m,'analyse',return_value='总结'):
            with self.assertRaises(ValueError):self.m.save(self.mid)
            self.assertEqual(self.m.item(self.mid)['flomo_state'],'uncertain')
            self.m.save(self.mid)
        self.assertEqual(self.memo.call_args_list[0].args[0],self.memo.call_args_list[1].args[0])
    def test_read_filter_and_latest_directory(self):
        from starlette.applications import Starlette
        from starlette.routing import Route
        from starlette.testclient import TestClient
        client=TestClient(Starlette(routes=[Route('/{path:path}',self.m.api,methods=['GET','POST'])]))
        self.m.upsert({'media_id':'old','title':'Old report'},'2026-12-24')
        self.assertEqual(client.get('/list?date=latest').json()['total'],1)
        client.post('/read',json={'id':self.mid,'read':True})
        self.assertEqual(client.get('/list?date=latest').json()['total'],0)
        self.assertEqual(client.get('/list?state=read').json()['total'],1)
        self.m.upsert(self.entry,'2026-12-25')
        self.assertIsNotNone(self.m.item(self.mid)['read_at'])


class SourceTests(unittest.TestCase):
    def test_incomplete_pagination_is_error(self):
        api=reports.source.IMASource('kb','root');api.call=Mock(return_value={'knowledge_list':[],'is_end':False})
        with self.assertRaisesRegex(ValueError,'分页未完成'):api.listing('root')
    def test_latest_directory_does_not_choose_future(self):
        api=reports.source.IMASource('kb','root')
        def listing(folder):
            if folder=='root':return [{'title':'12.25','media_type':99,'media_id':'day'},{'title':'12.29','media_type':99,'media_id':'future'}]
            return [{'title':'AI report.pdf','media_id':'r','media_type':3}]
        api.listing=listing
        import datetime
        date,items=api.inventory(datetime.date(2026,12,27))
        self.assertEqual(date,'2026-12-25');self.assertEqual(len(items),1)
    def test_download_rejects_untrusted_host_before_headers_sent(self):
        api=reports.source.IMASource('kb','root');api.call=Mock(return_value={'url_info':{'url':'https://bad.example/report.pdf','headers':{'Secret':'private'}}})
        api.session.get=Mock()
        with self.assertRaises(ValueError):api.fetch('r','unused')
        api.session.get.assert_not_called()


if __name__=='__main__':unittest.main()
