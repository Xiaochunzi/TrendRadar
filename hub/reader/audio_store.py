"""Private Baidu storage. Reuse a locally installed uploader; never expose credentials."""
import json
import os
from pathlib import Path
import subprocess

import requests


class BaiduStore:
    def __init__(self):
        self.home=Path(os.environ.get('BAIDU_NETDISK_HOME',str(Path.home()/'.hermes/integrations/baidu-netdisk')))

    def ready(self):
        return all((self.home/p).is_file() for p in ['credentials.json','bridge.py','.venv/bin/python'])

    def authorize(self,token):
        if not isinstance(token,str) or not 15<=len(token.strip())<=2048 or any(x.isspace() for x in token.strip()):
            raise ValueError('请只填写授权结果中的 access_token，不要填写整个网址')
        token=token.strip()
        if not (self.home/'bridge.py').is_file():raise ValueError('请先安装百度网盘本地上传程序，见 hub/AUDIO.md')
        try:
            session=requests.Session();session.trust_env=False
            response=session.get('https://pan.baidu.com/rest/2.0/xpan/nas',params={'method':'uinfo','access_token':token},timeout=(10,30))
            response.raise_for_status();data=response.json()
            if data.get('errno',data.get('error_code'))!=0:
                raise ValueError('百度未接受这份授权，请重新完成授权并复制 access_token')
            path=self.home/'credentials.json'
            previous=json.loads(path.read_text()) if path.is_file() else {}
            previous['access_token']=token
            tmp=path.with_suffix('.tmp')
            fd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
            with os.fdopen(fd,'w') as f:json.dump(previous,f)
            tmp.chmod(0o600);tmp.replace(path)
        except (OSError,requests.RequestException,json.JSONDecodeError):
            raise ValueError('授权校验失败，原配置未替换；请检查网络或稍后重试') from None
        return True

    def listing(self,directory):
        if not self.ready():raise ValueError('百度网盘连接未配置，音频保留在本机待上传；见 hub/AUDIO.md')
        try:
            token=json.loads((self.home/'credentials.json').read_text())['access_token']
            session=requests.Session();session.trust_env=False
            rows=[]
            for start in range(0,100000,1000):
                r=session.get('https://pan.baidu.com/rest/2.0/xpan/file',params={
                    'access_token':token,'method':'list','dir':directory,'start':start,'limit':1000},timeout=(10,30))
                r.raise_for_status();data=r.json();code=data.get('errno',data.get('error_code'))
                if code in [-6,110,111,20016]:raise ValueError('百度网盘需要重新授权；凭据更新后会继续核验待上传音频')
                if code==-9:return []
                if code!=0:raise ValueError('百度网盘目录读取失败（错误码 '+str(code)+'），未尝试上传')
                page=data.get('list')
                if not isinstance(page,list):raise ValueError('百度网盘返回无效目录，未尝试上传')
                rows.extend(page)
                if len(page)<1000:return rows
            raise ValueError('百度网盘目录过大，无法完整核对，未尝试上传')
        except (OSError,KeyError,json.JSONDecodeError,requests.RequestException):
            raise ValueError('百度网盘连接读取失败；请检查本机授权和网络，音频已保留') from None

    def ensure(self,path,directory):
        path=Path(path);target=directory.rstrip('/')+'/'+path.name;size=path.stat().st_size
        def match(rows):
            matches=[r for r in rows if r.get('path')==target]
            if not matches:return None
            row=matches[0]
            if row.get('isdir') or row.get('size')!=size:
                raise ValueError('网盘存在同名但大小不同的文件，已停止，未覆盖原文件')
            return {'path':target,'bytes':size,'fs_id':str(row.get('fs_id','')),'verified':True}
        found=match(self.listing(directory))
        if found:return found
        env=os.environ.copy()
        for k in ['PYTHONPATH','PYTHONHOME','HTTP_PROXY','HTTPS_PROXY','ALL_PROXY','http_proxy','https_proxy','all_proxy']:
            env.pop(k,None)
        try:
            result=subprocess.run([str(self.home/'.venv/bin/python'),'-E','-s',str(self.home/'bridge.py'),
                                   'upload',str(path.resolve()),directory],capture_output=True,timeout=600,env=env)
        except (OSError,subprocess.TimeoutExpired):
            raise ValueError('网盘上传结果未确认；稍后先核对云端，不直接重复上传') from None
        # Never relay uploader output: third-party errors can contain signed URLs/tokens.
        try:
            payload=json.loads(result.stdout)
            success=payload.get('status')=='success' and payload.get('remote_path')==target
        except (ValueError,TypeError):success=False
        found=match(self.listing(directory))
        if not found:raise ValueError('网盘上传尚未核对成功；文件保留，下次先查云端')
        if not success:found['reconciled']=True
        return found
