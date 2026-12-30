import importlib.util,json,os,subprocess,tempfile,unittest
from pathlib import Path
from unittest.mock import Mock,patch
spec=importlib.util.spec_from_file_location('adapter',Path(__file__).with_name('summary_engine.py'));m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)

class SummaryTests(unittest.TestCase):
    def test_long_source_is_fully_covered_and_every_stage_is_reviewed(self):
        with tempfile.TemporaryDirectory() as folder,patch.dict(os.environ,{'AI_API_KEY':'test-key','AI_API_BASE':'https://example.invalid/v1'}):
            binary=Path(folder)/'summarize';binary.touch();review=Mock(return_value={'approved':True,'issues':[]})
            with patch.object(m.subprocess,'run',return_value=subprocess.CompletedProcess([],0,'有依据的总结。'*100,'')) as run:
                text='甲'*20000+'乙'*20000+'丙'*5000
                body,metadata=m.summarize(text,'长文','来源',review,binary=str(binary))
                self.assertEqual([(x['start'],x['end']) for x in metadata['coverage']],[(0,20000),(20000,40000),(40000,45000)])
                self.assertEqual(review.call_count,4);self.assertEqual(run.call_count,4)
                self.assertTrue(run.call_args_list[0].kwargs['input'].endswith('甲'*20000))
                self.assertTrue(run.call_args_list[2].kwargs['input'].endswith('丙'*5000))

    def test_provider_is_explicit_full_input_preserved_and_cache_rechecked(self):
        with tempfile.TemporaryDirectory() as folder,patch.dict(os.environ,{'AI_API_KEY':'test-key','AI_API_BASE':'https://example.invalid/v1','AI_MODEL':'openai/deepseek-test','ANTHROPIC_API_KEY':'must-not-pass'}):
            binary=Path(folder)/'summarize';binary.touch();review=Mock(return_value={'approved':True,'issues':[]})
            with patch.object(m.subprocess,'run',return_value=subprocess.CompletedProcess([],0,'详细总结。'*200,'')) as run:
                body,meta=m.summarize('正文。'*500,'标题','期号',review,binary=str(binary),cache_dir=Path(folder)/'cache')
                args=run.call_args.kwargs
                self.assertIn('正文。'*500,args['input']);self.assertEqual(args['env']['OPENAI_BASE_URL'],'https://example.invalid/v1')
                self.assertNotIn('ANTHROPIC_API_KEY',args['env']);self.assertEqual(meta['engine'],'steipete/summarize')
                m.summarize('正文。'*500,'标题','期号',review,binary=str(binary),cache_dir=Path(folder)/'cache')
                self.assertEqual(run.call_count,1);self.assertEqual(review.call_count,2)
    def test_rejected_review_and_private_stderr_never_published(self):
        with tempfile.TemporaryDirectory() as folder,patch.dict(os.environ,{'AI_API_KEY':'test-key','AI_API_BASE':'https://example.invalid/v1'}):
            binary=Path(folder)/'summarize';binary.touch()
            with patch.object(m.subprocess,'run',return_value=subprocess.CompletedProcess([],1,'','private-secret')):
                with self.assertRaises(ValueError) as error:m.summarize('正文。'*500,'题','刊',Mock(),binary=str(binary))
                self.assertNotIn('private-secret',str(error.exception))
            with patch.object(m.subprocess,'run',return_value=subprocess.CompletedProcess([],0,'详细总结。'*200,'')):
                with self.assertRaises(ValueError):m.summarize('正文。'*500,'题','刊',Mock(return_value={'approved':False,'issues':['事实错误']}),binary=str(binary))
