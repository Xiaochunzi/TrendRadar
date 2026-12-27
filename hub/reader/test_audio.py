import importlib.util
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import threading
import time
import unittest
from unittest.mock import patch

spec=importlib.util.spec_from_file_location('audio_test_module',Path(__file__).with_name('audio.py'))
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)


class Store:
    def __init__(self):self.files={};self.fail=False;self.writes=0
    def ready(self):return True
    def ensure(self,path,directory):
        if self.fail:raise ValueError('百度网盘需要重新授权')
        dest=directory+'/'+path.name
        if dest not in self.files:self.writes+=1;self.files[dest]=path.read_bytes()
        return {'path':dest,'bytes':path.stat().st_size,'verified':True}


class AudioTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.prepares=0;self.speaks=0;self.store=Store()
        def prepare(kind,key):
            self.prepares+=1
            return {'title':'界面测试','text':'仅用于自动化验收的口播文本。'*10,'sources':[{'title':'测试','url':'https://example.org/'}]}
        def speak(text,path,voice):self.speaks+=1;path.write_bytes(b'fake-audio-for-unit-test'*100);return 20
        self.a=m.Audio(self.root,prepare,lambda start:[7,8],synth=speak,store=self.store)
        self.config={'enabled':True,'auto_batch':False,'start_batch_id':7,'output_format':'text'}
        self.save()
    def save(self):(self.root/'config.json').write_text(json.dumps(self.config))
    def tearDown(self):self.a.pool.shutdown(wait=True);self.tmp.cleanup()
    def wait(self,key):
        for _ in range(200):
            if key not in self.a.pending:return self.a.item(key)
            time.sleep(.01)
        self.fail('worker timeout')
    def test_idempotent_queue_and_cloud_receipt(self):
        key=self.a.enqueue('article','1');job=self.wait(key)
        self.assertEqual(job['state'],'done');self.assertEqual(self.store.writes,1)
        self.assertEqual(self.a.enqueue('article','1',retry=True),key)
        self.assertEqual(self.prepares,1);self.assertEqual(self.speaks,0)
        transcript=next((self.root/'files'/key).glob('*.txt')).read_text()
        self.assertIn('https://example.org/',transcript)
        self.assertFalse(list((self.root/'files'/key).glob('*.mp3')))
        self.assertEqual(self.speaks,0)
        self.assertEqual(set(json.loads(job['remote'])),{'transcript'})
    def test_failed_upload_retries_document_without_recreating(self):
        self.store.fail=True;key=self.a.enqueue('article','2');job=self.wait(key)
        self.assertEqual(job['state'],'waiting_upload');self.assertTrue(job['sha256'])
        self.store.fail=False;self.a.enqueue('article','2',retry=True);self.assertEqual(self.wait(key)['state'],'done')
        self.assertEqual(self.prepares,1);self.assertEqual(self.speaks,0)
    def test_uncertain_upload_reconciles_without_duplicate(self):
        ensure=self.store.ensure
        def uncertain(path,directory):
            ensure(path,directory)
            raise ValueError('上传结果不确定')
        self.store.ensure=uncertain;key=self.a.enqueue('article','3');self.wait(key)
        self.assertEqual(self.store.writes,1)
        self.store.ensure=ensure;self.a.enqueue('article','3',retry=True)
        self.assertEqual(self.wait(key)['state'],'done');self.assertEqual(self.store.writes,1)
        self.assertEqual(self.speaks,0)
    def test_disabled_does_not_queue(self):
        self.config['enabled']=False;self.save()
        with self.assertRaises(ValueError):self.a.enqueue('article','1')
        self.assertEqual(self.prepares,0)
    def test_bad_kind_or_id_rejected(self):
        for kind,key in [('command','1'),('article','../x'),('article','a/b')]:
            with self.assertRaises(ValueError):self.a.enqueue(kind,key)
    def test_auto_batches_use_activation_watermark(self):
        seen=[];self.a.batches=lambda start:seen.append(start) or [7,8]
        self.config['auto_batch']=True;self.save();self.a.tick()
        with self.a.connect() as db:keys=[r[0] for r in db.execute('SELECT id FROM jobs')]
        for key in keys:self.wait(key)
        self.assertEqual(seen,[7]);self.assertEqual(self.prepares,2)
        self.a.tick();self.assertEqual(self.prepares,2)
    def test_corrupted_local_document_is_not_uploaded(self):
        self.store.fail=True;key=self.a.enqueue('article','4');job=self.wait(key)
        (self.root/'files'/key/job['filename']).write_bytes(b'corrupted')
        self.store.fail=False;self.a.enqueue('article','4',retry=True);job=self.wait(key)
        self.assertEqual(job['state'],'waiting_upload');self.assertEqual(self.store.writes,0)
    def test_failed_source_does_not_write_or_upload(self):
        def fail(kind,key):raise ValueError('原文不可访问')
        self.a.prepare=fail;key=self.a.enqueue('article','5')
        self.assertEqual(self.wait(key)['state'],'error');self.assertEqual(self.speaks,0)
    def test_plain_removes_markup_and_urls(self):
        self.assertEqual(m.plain('## 标题\n**文字** [来源](https://example.org/)'),'标题\n文字 来源')
    def test_restart_retains_document_for_reconciliation(self):
        self.store.fail=True;key=self.a.enqueue('article','6');self.wait(key)
        self.a.pool.shutdown(wait=True)
        with self.a.connect() as db:db.execute("UPDATE jobs SET state='uploading' WHERE id=?",(key,))
        self.store.fail=False
        self.a=m.Audio(self.root,self.a.prepare,self.a.batches,synth=self.a.synth,store=self.store)
        self.assertEqual(self.a.item(key)['state'],'waiting_upload')
        self.a.enqueue('article','6',retry=True);self.assertEqual(self.wait(key)['state'],'done')
        self.assertEqual(self.speaks,0)
    def test_authorization_activation_is_one_time(self):
        self.config['enable_auto_after_auth']=True;self.save();self.a.batches=lambda start:[]
        self.store.authorize=lambda token:True
        async def payload():return {'access_token':'not-a-real-token'}
        request=SimpleNamespace(method='POST',path_params={'path':'authorize'},json=payload)
        m.asyncio.run(self.a.api(request))
        c=self.a.config();self.assertTrue(c['auto_batch']);self.assertFalse(c['enable_auto_after_auth'])
        c['auto_batch']=False;(self.root/'config.json').write_text(json.dumps(c))
        m.asyncio.run(self.a.api(request));self.assertFalse(self.a.config()['auto_batch'])
    def test_failed_authorization_never_enables_schedule(self):
        self.config['enable_auto_after_auth']=True;self.save()
        def reject(token):raise ValueError('拒绝')
        self.store.authorize=reject
        async def payload():return {'access_token':'not-a-real-token'}
        request=SimpleNamespace(method='POST',path_params={'path':'authorize'},json=payload)
        with self.assertRaises(ValueError):m.asyncio.run(self.a.api(request))
        self.assertFalse(self.a.config()['auto_batch'])
    def test_old_unfinished_mp3_only_uploads_text(self):
        self.store.fail=True;key=self.a.enqueue('article','7');job=self.wait(key)
        old=Path(job['filename']).with_suffix('.mp3').name
        old_path=self.root/'files'/key/old;old_path.write_bytes(b'legacy-mp3-kept')
        self.a.update(key,filename=old,sha256='legacy-hash',seconds=20)
        self.store.fail=False;self.a.enqueue('article','7',retry=True);job=self.wait(key)
        self.assertEqual(job['state'],'done');self.assertTrue(job['filename'].endswith('.txt'))
        self.assertTrue(old_path.exists());self.assertIsNone(job['seconds'])
        self.assertTrue(all(name.endswith('.txt') for name in self.store.files))
        self.assertEqual(self.speaks,0)
    def test_job_poll_exposes_status_without_private_content(self):
        key=self.a.enqueue('article','8');self.wait(key)
        request=SimpleNamespace(method='GET',path_params={'path':'job/'+key})
        payload=json.loads(m.asyncio.run(self.a.api(request)).body)
        self.assertEqual(payload['state'],'done');self.assertEqual(payload['source_key'],'8')
        for private in ['script','remote','sha256','voice']:self.assertNotIn(private,payload)
    def test_audio_and_text_are_both_verified(self):
        self.config['output_format']='audio_text';self.save()
        key=self.a.enqueue('article','9');job=self.wait(key)
        self.assertEqual(job['state'],'done');self.assertEqual(self.speaks,1)
        self.assertEqual(set(json.loads(job['remote'])),{'audio','transcript'})
        self.assertEqual(self.store.writes,2)
    def test_existing_text_upgrades_without_regenerating_text(self):
        key=self.a.enqueue('article','10');old=self.wait(key)
        self.config['output_format']='audio_text';self.save()
        self.assertEqual(self.a.enqueue('article','10'),key);job=self.wait(key)
        self.assertEqual(job['sha256'],old['sha256']);self.assertEqual(self.prepares,1)
        self.assertEqual(self.speaks,1);self.assertEqual(self.store.writes,2)
        self.assertEqual(job['state'],'done')
    def test_audio_uncertainty_does_not_resynthesize(self):
        self.config['output_format']='audio_text';self.save();ensure=self.store.ensure
        def uncertain(path,directory):
            result=ensure(path,directory)
            if path.suffix=='.mp3':raise ValueError('结果不确定')
            return result
        self.store.ensure=uncertain;key=self.a.enqueue('article','11');self.wait(key)
        self.store.ensure=ensure;self.a.enqueue('article','11',retry=True);job=self.wait(key)
        self.assertEqual(job['state'],'done');self.assertEqual(self.speaks,1);self.assertEqual(self.store.writes,2)
    def test_speech_failure_keeps_uploaded_text(self):
        self.config['output_format']='audio_text';self.save();original=self.a.synth
        def fail(*args):raise ValueError('语音网络不可用')
        self.a.synth=fail;key=self.a.enqueue('article','12');job=self.wait(key)
        self.assertEqual(job['state'],'waiting_upload');self.assertEqual(self.store.writes,1)
        self.a.synth=original;self.a.enqueue('article','12',retry=True)
        self.assertEqual(self.wait(key)['state'],'done');self.assertEqual(self.prepares,1)
    def test_speech_chunks_preserve_sentences(self):
        text='第一段。第二句！\n第三段很长，'+'内容'*400+'。'
        pieces=m.speech.chunks(text)
        self.assertTrue(all(len(x)<=380 for x in pieces))
        self.assertEqual(''.join(pieces),text.replace('\n',''))


class BaiduTests(unittest.TestCase):
    def test_same_name_different_size_never_overwrites(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'a.mp3';path.write_bytes(b'123')
            store=m.store_module.BaiduStore();store.listing=lambda p:[{'path':'/test/a.mp3','size':9}]
            with patch.object(m.store_module.subprocess,'run') as run:
                with self.assertRaises(ValueError):store.ensure(path,'/test')
                run.assert_not_called()
    def test_verified_remote_file_does_not_upload_again(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'a.mp3';path.write_bytes(b'123')
            store=m.store_module.BaiduStore();store.listing=lambda p:[{'path':'/test/a.mp3','size':3}]
            with patch.object(m.store_module.subprocess,'run') as run:
                self.assertTrue(store.ensure(path,'/test')['verified']);run.assert_not_called()
    def test_auth_error_is_explicit_and_does_not_leak_token(self):
        with tempfile.TemporaryDirectory() as d:
            store=m.store_module.BaiduStore();store.home=Path(d)
            (store.home/'credentials.json').write_text('{"access_token":"secret-fixture"}')
            store.ready=lambda:True
            with patch.object(m.store_module.requests,'Session') as session:
                session.return_value.get.return_value.json.return_value={'errno':-6}
                with self.assertRaises(ValueError) as ctx:store.listing('/test')
                self.assertIn('重新授权',str(ctx.exception));self.assertNotIn('secret-fixture',str(ctx.exception))
    def test_rejected_new_authorization_preserves_old(self):
        with tempfile.TemporaryDirectory() as d:
            store=m.store_module.BaiduStore();store.home=Path(d)
            (store.home/'bridge.py').touch();path=store.home/'credentials.json'
            path.write_text('{"access_token":"old"}')
            with patch.object(m.store_module.requests,'Session') as session:
                session.return_value.get.return_value.json.return_value={'errno':20016}
                with self.assertRaises(ValueError):store.authorize('new-valid-length-but-rejected')
            self.assertEqual(json.loads(path.read_text())['access_token'],'old')


if __name__=='__main__':unittest.main()
