import importlib.util,json,tempfile,unittest,zipfile
from pathlib import Path
from unittest.mock import Mock

def module(name):
    s=importlib.util.spec_from_file_location('proof_test_'+name,Path(__file__).with_name(name+'.py'))
    m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m
p=module('proofread');book=module('magazine_book')

class ProofreadTests(unittest.TestCase):
    def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
    def tearDown(self):self.tmp.cleanup()
    def ai(self,prompt,text,**kw):
        return {'reviewed':[x['pid'] for x in json.loads(text)['paragraphs']],'replace':[],'flags':[]}
    def test_batches_preserve_all_source_and_resume_without_ai(self):
        text='# 原文标题\n\n'+('\n'.join('第 '+str(i)+' 段 '+('英文 words 和中文。'*50) for i in range(20)))
        ai=Mock(side_effect=self.ai);actual,report=p.proofread(text,'标题',self.root,ai)
        self.assertEqual(actual,text);self.assertGreater(ai.call_count,1)
        actual2,report2=p.proofread(text,'标题',self.root,Mock(side_effect=AssertionError('重复审校')))
        self.assertEqual(actual2,text);self.assertEqual(report,report2)
    def test_missing_or_duplicate_coverage_rejected(self):
        batch=[{'pid':1,'text':'文本'}]
        for ids in ([],[1,1],[2]):
            with self.assertRaises(ValueError):p.validate(batch,{'reviewed':ids,'replace':[],'flags':[]})
    def test_replacement_uniqueness_context_overlap_and_flags(self):
        batch=[{'pid':1,'text':'错子及错子。文本'}]
        base={'reviewed':[1],'replace':[],'flags':[]}
        for edit in ({'pid':1,'old':'错子','new':'错字','ctx':'错子','note':'错字'}, {'pid':1,'old':'文本','new':'正文','ctx':'错误上下文','note':'理由'}):
            with self.assertRaises(ValueError):p.validate(batch,{**base,'replace':[edit]})
        with self.assertRaises(ValueError):p.validate(batch,{**base,'flags':[{'pid':1,'quote':'不存在','note':'疑点'}]})
        valid={'pid':1,'old':'文本','new':'文木','ctx':'。文本','note':'测试替换'}
        self.assertEqual(p.validate(batch,{**base,'replace':[valid]})[1],'错子及错子。文木')
        with self.assertRaises(ValueError):p.validate(batch,{**base,'replace':[valid,valid]})
    def test_source_changes_do_not_reuse_checkpoint(self):
        ai=Mock(side_effect=self.ai)
        p.proofread('原段甲','标题',self.root,ai);p.proofread('原段乙','标题',self.root,ai)
        self.assertEqual(ai.call_count,2)
    def test_epub_xml_readback_and_real_heading_navigation(self):
        path=self.root/'article.epub'
        book.epub(path,{'title':'文章 & 标题','source':'第41期'},'AI 总结'*20,'# 原文标题\n\nEnglish words & symbols < >\n## 真正小标题\n原始段落。')
        with zipfile.ZipFile(path) as z:
            nav=z.read('OEBPS/nav.xhtml').decode()
            self.assertIn('真正小标题',nav);self.assertNotIn('batch',nav);self.assertIsNone(z.testzip())

if __name__=='__main__':unittest.main()
