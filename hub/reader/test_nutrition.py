import datetime as dt
import importlib.util
import json
import tempfile
from pathlib import Path
import unittest
from unittest.mock import Mock,patch

spec=importlib.util.spec_from_file_location('nutrition_test',Path(__file__).with_name('nutrition.py'))
n=importlib.util.module_from_spec(spec);spec.loader.exec_module(n)


class NutritionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.ai=Mock();self.memo=Mock(return_value={'id':'1','url':'https://v.flomoapp.com/mine/?memo_id=1'})
        self.m=n.Nutrition(self.root,self.ai,self.memo)
        self.paper={'doi':'10.1234/new','title':'A randomized nutrition trial','published':'2025-02-01','journal':'Journal',
            'category':'日常饮食','url':'https://doi.org/10.1234/new','fulltext_url':'https://pmc.ncbi.nlm.nih.gov/articles/PMC1/',
            'pmid':'1','pmcid':'PMC1','types':['Randomized Controlled Trial']}
        self.a={'eligible':True,'pharmacological':False,'study_design':'rct','quality':'中','quality_basis':'编辑综合判断',
            'quality_reason':'偏倚较少但人群间接','population_match':False,'population_note':'未纳入40岁以上成人','buy_type':False,
            'decision_evidence_aligned':True,'decision_outcome':'diet quality',
            'recommendation':'action','limitations':'随访短','has_paid_practice':False}
        self.ev={'assessment':self.a,'notes':['note'],'quotes':[]}
        self.full={'verification':{'identity_sources':['test'],'chars':10000}}
        self.sel={'intervention':'new food','decision':'choose food'}
        self.config(enabled=False,start_date='2000-01-01',auto_flomo=True)
    def tearDown(self):self.m.close();self.m.pool.shutdown(wait=True);self.tmp.cleanup()
    def config(self,**changes):
        p=self.root/'config.json';d=json.loads(p.read_text()) if p.exists() else {};d.update(changes);p.write_text(json.dumps(d))
    def publish(self):
        return self.m.publish(self.paper,self.full,self.ev,self.sel,'一个可阅读的问题？','**结论与量级**\n有依据的正文',{'approved':True})
    def test_fresh_start_does_not_import_historical_editions(self):
        (self.root/'topic-history.json').write_text(json.dumps({'topics':[{'title':'历史主题','doi':'10.1/old'}]}))
        self.assertEqual(len(self.m.history()['legacy_topics']),1)
        with self.m.connect() as db:self.assertEqual(db.execute('SELECT count(*) FROM editions').fetchone()[0],0)
    def test_disabled_scheduler_and_future_start(self):
        with patch.object(self.m,'enqueue') as enqueue:self.m.tick();enqueue.assert_not_called()
        self.config(enabled=True,start_date='2999-01-01')
        with patch.object(self.m,'enqueue') as enqueue:self.m.tick();enqueue.assert_not_called()
        with self.assertRaisesRegex(ValueError,'启用日期'):self.m.enqueue()
    def test_low_evidence_cannot_prescribe_actions(self):
        a=dict(self.a,quality='低')
        with self.assertRaisesRegex(ValueError,'低证据'):self.m.gate(a,[])
    def test_original_grade_requires_matching_quality_quote(self):
        with self.assertRaisesRegex(ValueError,'GRADE'):self.m.gate(dict(self.a,quality_basis='原文GRADE',quality_quote='The evidence was of moderate certainty.'),[])
        self.m.gate(dict(self.a,quality_basis='原文GRADE',quality_quote='moderate certainty'),[{'kind':'quality','quote':'The evidence was of moderate certainty.'}])
    def test_unsuitable_study_and_medication_rejected(self):
        for change in [{'pharmacological':True},{'study_design':'observational'},{'eligible':False}]:
            with self.assertRaises(ValueError):self.m.gate(dict(self.a,**change),[])
    def test_safety_grade_cannot_substitute_for_efficacy_decision(self):
        with self.assertRaisesRegex(ValueError,'决策结局'):self.m.gate(dict(self.a,decision_evidence_aligned=False),[])
    def test_dont_buy_weekly_and_consecutive_limits(self):
        a=dict(self.a,quality='低',buy_type=True,has_paid_practice=True,recommendation='avoid_spending')
        self.m.gate(a,[])
        (self.root/'topic-history.json').write_text(json.dumps({'avoid_spending_block_until':'2999-01-01'}))
        with self.assertRaisesRegex(ValueError,'别买'):self.m.gate(a,[])
    def test_avoid_spending_cannot_bypass_weekly_limit_by_false_label(self):
        (self.root/'topic-history.json').write_text(json.dumps({'avoid_spending_block_until':'2999-01-01'}))
        with self.assertRaisesRegex(ValueError,'别买'):self.m.gate(dict(self.a,recommendation='avoid_spending',buy_type=False),[])
    def test_publish_durable_before_archive_and_person_unread(self):
        day=self.publish();a=self.m.item(day)
        self.assertIsNone(a['read_at']);self.assertEqual(a['flomo_state'],'pending');self.memo.assert_not_called()
        self.assertTrue((self.root/'papers'/(n.digest(self.paper['doi'])+'.record.json')).is_file())
    def test_doi_and_daily_publication_are_unique(self):
        self.publish()
        with self.assertRaises(Exception):self.publish()
        self.assertEqual(self.m.run_daily(),n.today());self.ai.assert_not_called()
    def test_archive_saved_once_and_correct_tag_and_date(self):
        day=self.publish();self.m.archive(day);self.m.archive(day)
        self.assertEqual(self.memo.call_count,1)
        key,content=self.memo.call_args.args
        self.assertEqual(key,'nutrition:'+self.paper['doi']);self.assertIn('https://doi.org/',content)
        self.assertTrue(content.endswith('#Area/健身健康/营养/论文推送'));self.assertFalse(content.startswith('#'))
        self.assertIn(n.today(),content)
    def test_archive_failure_retains_readable_article(self):
        day=self.publish();self.memo.side_effect=[ValueError('timeout'),{'id':'1'}]
        self.m.archive(day);self.assertEqual(self.m.item(day)['flomo_state'],'uncertain')
        self.m.archive(day);self.assertEqual(self.m.item(day)['flomo_state'],'saved')
        self.assertEqual(self.memo.call_args_list[0].args[0],self.memo.call_args_list[1].args[0])
    def test_untrusted_flomo_link_not_returned(self):
        day=self.publish();self.memo.return_value={'id':'1','url':'javascript:alert(1)'};self.m.archive(day)
        self.assertEqual(self.m.item(day)['flomo_url'],'')
    def test_unsupported_and_fabricated_quotes_cannot_pass(self):
        self.ai.return_value=json.dumps({'notes':'有笔记','quotes':[{'quote':'Fabricated evidence not in the source text.','claim':'fake','kind':'effect'}]})
        with self.assertRaisesRegex(ValueError,'引用不足'):self.m.evidence(self.paper,{'text':'Real source text '*300},self.sel)
    def test_selection_requires_specific_metadata_and_no_duplicates(self):
        self.ai.return_value=json.dumps({'eligible':True,'duplicate':True,'overlap_recent':False,'doi':self.paper['doi']})
        with self.assertRaises(ValueError):self.m.selection([self.paper],{})
        self.ai.return_value=json.dumps({'eligible':True,'duplicate':False,'overlap_recent':False,'doi':'10.1/fake'})
        with self.assertRaises(ValueError):self.m.selection([self.paper],{})
    def test_three_failed_directions_block_without_publication_or_archive(self):
        literature=Mock();literature.search.return_value=[]
        with patch.object(n.source,'Literature',return_value=literature):
            with self.assertRaisesRegex(ValueError,'暂无符合'):self.m.run_daily()
        self.assertEqual(literature.search.call_count,3)
        self.memo.assert_not_called()
        with self.m.connect() as db:
            self.assertEqual(db.execute('SELECT state FROM runs').fetchone()[0],'blocked')
            self.assertEqual(db.execute('SELECT count(*) FROM editions').fetchone()[0],0)
        with self.assertRaisesRegex(ValueError,'三个'):self.m.run_daily()
    def test_completed_day_is_not_rescheduled(self):
        self.config(enabled=True,hour=0);self.publish()
        with patch.object(self.m,'enqueue') as enqueue:
            self.config(auto_flomo=False);self.m.tick();enqueue.assert_not_called()
    def test_full_success_pipeline_publishes_before_autoarchive(self):
        api=Mock();api.search.return_value=[self.paper];api.fulltext.return_value=dict(self.full,xml='<article/>')
        self.memo.side_effect=lambda key,content: {'id':'verified'} if self.m.item(n.today()) else None
        with patch.object(n.source,'Literature',return_value=api),patch.object(self.m,'selection',return_value=(self.paper,self.sel)),patch.object(self.m,'evidence',return_value=self.ev),patch.object(self.m,'write',return_value=('新问题？','正文',{'approved':True})):
            self.assertEqual(self.m.run_daily(),n.today())
        self.assertEqual(self.m.item(n.today())['flomo_state'],'saved')
        self.assertIsNone(self.m.item(n.today())['read_at'])
    def test_preview_never_publishes_or_archives(self):
        api=Mock();api.search.return_value=[self.paper];api.fulltext.return_value=dict(self.full,xml='<article/>')
        with patch.object(n.source,'Literature',return_value=api),patch.object(self.m,'selection',return_value=(self.paper,self.sel)),patch.object(self.m,'evidence',return_value=self.ev),patch.object(self.m,'write',return_value=('验收问题？','正文',{'approved':True})):
            self.m.run_daily(preview=True)
        self.memo.assert_not_called()
        with self.m.connect() as db:self.assertEqual(db.execute('SELECT count(*) FROM editions').fetchone()[0],0)
        self.assertTrue((self.root/'preview.json').exists())
    def test_personal_read_persists_restart(self):
        from starlette.applications import Starlette
        from starlette.routing import Route
        from starlette.testclient import TestClient
        day=self.publish();client=TestClient(Starlette(routes=[Route('/{path:path}',self.m.api,methods=['GET','POST'])]))
        self.assertEqual(client.get('/list').json()['total'],1)
        self.assertEqual(client.post('/read',json={'day':day,'read':True}).status_code,200)
        self.assertEqual(client.get('/list').json()['total'],0)
        other=n.Nutrition(self.root,self.ai,self.memo)
        try:self.assertIsNotNone(other.item(day)['read_at'])
        finally:other.close()

    def draft(self,reliability=None):
        return {'title':'饮食干预对训练有什么帮助？','sections':{
            '结论与量级':'仅依据这篇研究讨论饮食干预结果，不将群体均值当作个人保证。'*7,
            '可靠性与适用范围':reliability or '证据为中等，依据编辑综合判断。年龄范围可以涵盖四十岁以上，但没有单独报告训练男性的结果，因此应用存在人群外推。'*4,
            '对你怎么用':'把研究发现与个人情况区分开来，不把尚不明确的效果当作已证明的获益，保留风险与适用范围。'*5}}

    def approved(self,**change):
        return dict({'approved':True,'duplicate':False,'unsupported_claims':[],'numeric_errors':[],
            'population_disclosed':True,'risk_disclosed':True,'four_part_ready':True,'reason':'原文支持'},**change)

    def test_population_not_matched_is_not_age_exclusion(self):
        a=dict(self.a,age_coverage='included')
        self.m.validate_draft(self.draft(),a)
        bad=self.draft(('中等证据，编辑综合判断。原文未纳入40岁以上年龄段，结论属外推。')*7)
        with self.assertRaisesRegex(ValueError,'不能将未分层'):self.m.validate_draft(bad,a)
        self.m.validate_draft(bad,dict(a,age_coverage='excluded'))

    def test_grade_very_low_chinese_synonyms_are_same_level(self):
        a=dict(self.a,quality='很低',quality_basis='原文GRADE')
        draft=self.draft('原文GRADE证据为极低，不能将群体平均值作为个人保证。纳入成人的年龄范围可以涵盖四十岁以上，但未单独报告训练男性的结果，需要说明人群外推。'*4)
        self.m.validate_draft(draft,a)
        with self.assertRaisesRegex(ValueError,'证据等级'):self.m.validate_draft(draft,dict(a,quality='高'))

    def test_rejected_draft_repaired_and_independently_reviewed(self):
        bad=self.draft(('中等证据，编辑综合判断。原文未纳入该年龄段，结论属外推。')*7)
        self.ai.side_effect=[json.dumps(bad),json.dumps(self.draft()),json.dumps(self.approved())]
        title,body,review=self.m.write(self.paper,self.ev,self.sel)
        self.assertTrue(review['approved']);self.assertIn('没有单独报告',body)
        record=json.loads((self.root/'papers'/(n.digest(self.paper['doi'])+'.drafts.json')).read_text())
        self.assertEqual(len(record['revisions']),2)
        self.assertIn('未分层',record['revisions'][0]['validation_error'])
        self.assertIsNone(record['revisions'][1]['validation_error'])
        self.memo.assert_not_called()

    def test_numeric_review_repair_is_bounded_and_never_self_approved(self):
        rejected=self.approved(approved=False,numeric_errors=['不支持的量级'],reason='数字错误')
        self.ai.side_effect=[json.dumps(self.draft()),json.dumps(rejected),json.dumps(self.draft()),json.dumps(rejected),json.dumps(self.draft()),json.dumps(rejected)]
        with self.assertRaisesRegex(ValueError,'两次修订仍未通过'):self.m.write(self.paper,self.ev,self.sel)
        self.assertEqual(self.ai.call_count,6);self.memo.assert_not_called()
        with self.m.connect() as db:self.assertEqual(db.execute('SELECT count(*) FROM editions').fetchone()[0],0)

    def test_cached_recovery_keeps_attempt_budget_and_daily_idempotence(self):
        self.config(enabled=True,auto_flomo=False)
        stem=self.root/'papers'/n.digest(self.paper['doi'])
        stem.with_suffix('.xml').write_text('<article/>')
        stem.with_suffix('.metadata.json').write_text(json.dumps({'paper':self.paper,'selection':self.sel,'verification':self.full['verification']}))
        with self.m.connect() as db:
            for _ in range(3):db.execute('INSERT INTO attempts(day,doi,topic,state,created_at) VALUES(?,?,?,?,?)',(n.today(),self.paper['doi'],'日常饮食','rejected',n.now()))
        with patch.object(n.source,'cached_fulltext',return_value=dict(self.full,xml='<article/>')),patch.object(n.source,'Literature',side_effect=AssertionError('不得重新检索')),patch.object(self.m,'evidence',return_value=self.ev),patch.object(self.m,'write',return_value=('修订后的论文问题？','正文',self.approved())):
            self.assertEqual(self.m.run_daily(),n.today());self.assertEqual(self.m.run_daily(),n.today())
        with self.m.connect() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM attempts').fetchone()[0],3)
            self.assertEqual(db.execute('SELECT count(*) FROM editions').fetchone()[0],1)
            self.assertEqual(db.execute('SELECT count FROM recoveries').fetchone()[0],1)
        self.memo.assert_not_called()

    def test_recovery_archive_error_does_not_hide_published_edition(self):
        self.config(enabled=True,auto_flomo=True)
        stem=self.root/'papers'/n.digest(self.paper['doi']);stem.with_suffix('.xml').write_text('<article/>')
        stem.with_suffix('.metadata.json').write_text(json.dumps({'paper':self.paper,'selection':self.sel,'verification':self.full['verification']}))
        with self.m.connect() as db:
            for _ in range(3):db.execute('INSERT INTO attempts(day,doi,topic,state,created_at) VALUES(?,?,?,?,?)',(n.today(),self.paper['doi'],'日常饮食','rejected',n.now()))
        with patch.object(n.source,'cached_fulltext',return_value=dict(self.full,xml='<article/>')),patch.object(self.m,'evidence',return_value=self.ev),patch.object(self.m,'write',return_value=('论文恢复后的问题？','正文',self.approved())),patch.object(self.m,'archive',side_effect=ValueError('归档暂不可用')):
            self.assertEqual(self.m.run_daily(),n.today())
        self.assertEqual(self.m.item(n.today())['archive_error'],'归档暂不可用')
        with self.m.connect() as db:self.assertEqual(db.execute('SELECT state FROM runs').fetchone()[0],'published')

    def test_failed_cached_recovery_stops_after_two_tries(self):
        stem=self.root/'papers'/n.digest(self.paper['doi']);stem.with_suffix('.xml').write_text('<article/>')
        stem.with_suffix('.metadata.json').write_text(json.dumps({'paper':self.paper,'selection':self.sel,'verification':self.full['verification']}))
        with self.m.connect() as db:
            for _ in range(3):db.execute('INSERT INTO attempts(day,doi,topic,state,created_at) VALUES(?,?,?,?,?)',(n.today(),self.paper['doi'],'日常饮食','rejected',n.now()))
        with patch.object(n.source,'cached_fulltext',side_effect=ValueError('校验值不匹配')):
            for _ in range(2):
                with self.assertRaisesRegex(ValueError,'校验值'):self.m.run_daily()
            with self.assertRaisesRegex(ValueError,'恢复两次'):self.m.run_daily()
        self.memo.assert_not_called()

    def test_evidence_checkpoint_requires_complete_notes_and_matched_quotes(self):
        text='Methods population findings quality and risk. '*150
        ev={'text_chars':len(text),'notes':['本段完整笔记'],'quotes':[{'chunk':1,'quote':'Methods population findings','kind':k} for k in ('population','effect','quality','risk')]}
        self.m.validate_checkpoint(ev,{'text':text})
        with self.assertRaisesRegex(ValueError,'覆盖'):self.m.validate_checkpoint(dict(ev,notes=[]),{'text':text})
        bad=dict(ev,quotes=[dict(q,quote='Fabricated source text which is absent') for q in ev['quotes']])
        with self.assertRaisesRegex(ValueError,'原文分段'):self.m.validate_checkpoint(bad,{'text':text})


class LiteratureTests(unittest.TestCase):
    def setUp(self):self.s=n.source.Literature();self.paper={'doi':'10.1/test','pmid':'123','pmcid':'PMC1','title':'Nutrition trial'}
    def test_html_disguised_as_xml_rejected(self):
        self.s.get=Mock(return_value=b'<html><body>not fulltext</body></html>')
        with self.assertRaisesRegex(ValueError,'JATS'):self.s.fulltext(self.paper)
    def test_wrong_article_identity_rejected(self):
        self.s.get=Mock(return_value=b'<article><front><article-meta><article-id pub-id-type="doi">10.1/wrong</article-id><article-id pub-id-type="pmid">123</article-id><title-group><article-title>Nutrition trial</article-title></title-group></article-meta></front><body>Methods Results Discussion</body></article>')
        with self.assertRaisesRegex(ValueError,'不匹配'):self.s.fulltext(self.paper)
    def test_abstract_only_is_not_fulltext(self):
        self.s.get=Mock(return_value=b'<article><front><article-meta><article-id pub-id-type="doi">10.1/test</article-id><article-id pub-id-type="pmid">123</article-id><title-group><article-title>Nutrition trial</article-title></title-group></article-meta></front></article>')
        with self.assertRaisesRegex(ValueError,'没有论文正文'):self.s.fulltext(self.paper)
    def test_search_filters_future_withdrawn_nonopen_and_ineligible_types(self):
        row={'doi':'10.1234/a','pmcid':'PMC1','id':'123','source':'MED','title':'A nutrition trial','isOpenAccess':'Y',
             'firstPublicationDate':'2025-01-01','pubTypeList':{'pubType':['Randomized Controlled Trial']}}
        rows=[row,dict(row,doi='10.1234/b',firstPublicationDate='2999-01-01'),dict(row,doi='10.1234/c',title='Retraction of a trial'),dict(row,doi='10.1234/d',isOpenAccess='N'),dict(row,doi='10.1234/e',pubTypeList={'pubType':['Observational Study']})]
        self.s.get=Mock(return_value={'resultList':{'result':rows}})
        self.assertEqual(len(self.s.search('日常饮食',dt.date(2026,12,27))),1)

    def test_cached_fulltext_rejects_tampered_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'paper.xml';p.write_text('<article/>')
            with self.assertRaisesRegex(ValueError,'校验值'):n.source.cached_fulltext(self.paper,p,{'sha256':'wrong'})


if __name__=='__main__':unittest.main()
