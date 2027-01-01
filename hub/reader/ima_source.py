"""Authorized IMA API + PDF text extraction. No signed URLs/headers are persisted."""
import datetime as dt
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import sys
import threading
import time
from types import SimpleNamespace
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

import requests

SHANGHAI = dt.timezone(dt.timedelta(hours=8))
TRACKS = ('智能驾驶', '汽车', '芯片', 'AI')
# Both readers load this file under different module names. Share one process-wide gate.
PACING=sys.modules.setdefault('_yuejian_ima_pacing',SimpleNamespace(lock=threading.Lock(),next_at=0.0,cooldown_until=0.0))


def retry_delay(value):
    try:return max(60,float(value))
    except (ValueError,TypeError):
        try:return max(60,(parsedate_to_datetime(value)-dt.datetime.now(dt.timezone.utc)).total_seconds())
        except (ValueError,TypeError,OverflowError):return 60


class IMAError(ValueError):
    def __init__(self, message, quota=False):
        super().__init__(message)
        self.quota = quota


def category(title):
    for name, pattern in [
        ('智能驾驶', r'智驾|自动驾驶|辅助驾驶|无人驾驶|NOA|ADAS|Robotaxi|激光雷达|智能座舱|域控'),
        ('AI', r'人工智能|大模型|多模态|智能体|Agent|LLM|GPT|推理|具身|物理AI|AI应用|AI软件'),
        ('芯片', r'半导体|芯片|晶圆|封测|硅光|光模块|DRAM|NAND|存储|算力|AIDC|前驱体'),
        ('汽车', r'汽车|整车|乘用车|商用车|电驱|车载|新能源车|充电|动力电池|轮胎'),
    ]:
        if re.search(pattern, title, re.I):
            return name
    return '其他行业'


def report_date(title):
    m = re.search(r'[-_](\d{6})(?:\.pdf)?$', title, re.I)
    try:
        return dt.datetime.strptime(m[1], '%y%m%d').date().isoformat() if m else ''
    except ValueError:
        return ''


def dated(title, year):
    m = re.fullmatch(r'\s*(\d{1,2})\.(\d{1,2})\s*', title)
    try:
        return dt.date(year, int(m[1]), int(m[2])) if m else None
    except ValueError:
        return None


class IMASource:
    def __init__(self, kb, folder, helper=None):
        self.kb, self.folder, self.helper = kb, folder, helper
        self.session = requests.Session()
        self.session.trust_env = False

    @staticmethod
    def credentials():
        def get(envs, filename):
            value = next((os.environ[k] for k in envs if os.environ.get(k)), '')
            path = Path.home()/'.config/ima'/filename
            return value or (path.read_text().strip() if path.is_file() else '')
        return get(['IMA_CLIENT_ID','IMA_OPENAPI_CLIENTID'],'client_id'), get(['IMA_API_KEY','IMA_OPENAPI_APIKEY'],'api_key')

    def call(self, method, body):
        cid, key = self.credentials()
        if not cid or not key:
            raise IMAError('请在本机配置 IMA_CLIENT_ID 和 IMA_API_KEY')
        try:
            with PACING.lock:
                clock=time.monotonic()
                if clock<PACING.cooldown_until:raise IMAError('IMA 请求被限流，正在冷却，请稍后重试')
                wait=max(0,PACING.next_at-clock)
                if wait:time.sleep(wait)
                PACING.next_at=time.monotonic()+2
                r = self.session.post('https://ima.qq.com/openapi/wiki/v1/'+method,
                    headers={'ima-openapi-clientid':cid,'ima-openapi-apikey':key,
                             'ima-openapi-ctx':'skill_version=unknown'},json=body,timeout=(15,90))
                if r.status_code==429:
                    PACING.cooldown_until=time.monotonic()+retry_delay(r.headers.get('Retry-After'))
                    raise IMAError('IMA 返回限流，已按 Retry-After 暂停请求，请稍后重试')
            r.raise_for_status()
            result = r.json()
        except IMAError:raise
        except (requests.RequestException, ValueError):
            raise IMAError('IMA 接口暂时不可用，请稍后检查') from None
        if result.get('code') != 0:
            msg = str(result.get('msg',''))
            if any(word in msg.lower() for word in ('频率','频繁','限流','rate limit','too many requests')):
                with PACING.lock:PACING.cooldown_until=time.monotonic()+60
                raise IMAError('IMA 返回请求频率限制，已暂停请求至少 60 秒')
            if '上限' in msg or 'quota' in msg.lower():
                raise IMAError('IMA 今日资料读取额度已用完，明天继续', quota=True)
            raise IMAError('IMA 无法读取这份资料（错误码 '+str(result.get('code'))+'），请在 IMA 内核实权限')
        return result.get('data') or {}

    def listing(self, folder):
        result, seen, cursor = [], set(), ''
        for _ in range(500):
            data = self.call('get_knowledge_list', {'knowledge_base_id':self.kb,'folder_id':folder,'cursor':cursor,'limit':50})
            result.extend(data.get('knowledge_list') or [])
            if data.get('is_end') is True:
                return result
            nxt = data.get('next_cursor')
            if not nxt or nxt in seen:
                raise IMAError('IMA 目录分页未完成，本轮不生成日报')
            seen.add(nxt); cursor = nxt
        raise IMAError('IMA 目录超过分页上限')

    def inventory(self, today=None):
        today = today or dt.datetime.now(SHANGHAI).date()
        roots = self.listing(self.folder)
        found = [(dated(x.get('title',''),today.year),x) for x in roots if x.get('media_type')==99]
        found = [x for x in found if x[0] and x[0]<=today]
        if not found:
            archives=[]
            for x in roots:
                m=re.fullmatch(r'\s*(\d{2}|\d{4})年(\d{1,2})(?:\s*[~～\-—]\s*(\d{1,2}))?\s*月\s*',x.get('title',''))
                if m and x.get('media_type')==99:
                    y=int(m[1]); y=y+2000 if y<100 else y
                    archives.append((y,max(int(m[2]),int(m[3] or m[2])),x))
            for year,month,archive in sorted(archives,key=lambda x:x[:2],reverse=True):
                if (year,month)>(today.year,today.month): continue
                entries=self.listing(archive['media_id'])
                for x in entries:
                    d=dated(x.get('title',''),year)
                    if x.get('media_type')==99 and d and d<=today: found.append((d,x))
                if found: break
        if not found:
            raise IMAError('没有找到不晚于今天的报告目录')
        date, entry=max(found,key=lambda x:x[0])
        files=[]; stack=[(entry['media_id'],'',0)]; seen=set()
        while stack:
            folder,path,depth=stack.pop()
            if folder in seen: continue
            if depth>6: raise IMAError('报告目录层级过深')
            seen.add(folder)
            for x in self.listing(folder):
                if x.get('media_type')==99:
                    stack.append((x['media_id'],path+'/'+x.get('title',''),depth+1))
                else:
                    files.append({**x,'folder_path':path})
        return date.isoformat(),files

    def fetch(self, media_id, destination):
        info = self.call('get_media_info', {'media_id':media_id})
        signed = info.get('url_info') or {}
        url = signed.get('url',''); p=urlsplit(url)
        if p.scheme!='https' or not (p.hostname or '').endswith('.myqcloud.com') or p.username or p.password or p.port not in (None,443):
            raise IMAError('IMA 没有返回支持的授权 PDF 地址')
        headers=signed.get('headers') or {}
        with tempfile.TemporaryDirectory() as temp:
            pdf=Path(temp)/'report.pdf'; total=0
            try:
                with self.session.get(url,headers=headers,stream=True,timeout=(15,120),allow_redirects=False) as r:
                    r.raise_for_status()
                    with pdf.open('wb') as f:
                        for chunk in r.iter_content(262144):
                            total+=len(chunk)
                            if total>120*1024*1024: raise IMAError('PDF 超过 120 MB，本轮跳过')
                            f.write(chunk)
            except requests.RequestException:
                raise IMAError('授权 PDF 下载失败，原文读取未完成') from None
            if not pdf.read_bytes()[:5]==b'%PDF-': raise IMAError('原文不是受支持的 PDF')
            return self.extract(pdf,Path(destination))

    def extract(self, pdf, destination):
        if self.helper and Path(self.helper).is_file():
            command=[str(self.helper),str(pdf),str(destination)]
        elif shutil.which('pdftotext'):
            command=['pdftotext','-layout',str(pdf),str(destination)]
        elif shutil.which('swift') and os.uname().sysname=='Darwin':
            command=['swift',str(Path(__file__).with_name('ima_pdftext.swift')),str(pdf),str(destination)]
        else:
            raise IMAError('缺少 PDF 提取工具：Mac 需要 Swift/PDFKit，Linux 可安装 poppler-utils')
        try:
            r=subprocess.run(command,capture_output=True,timeout=180)
        except (OSError,subprocess.TimeoutExpired):
            raise IMAError('PDF 文字提取失败或超时') from None
        if r.returncode or not destination.is_file(): raise IMAError('PDF 文字提取失败')
        text=destination.read_text(encoding='utf-8',errors='replace')
        if len(text.strip())<100:
            destination.unlink(missing_ok=True)
            raise IMAError('PDF 缺少可用文字层，需要在 IMA 中阅读')
        destination.chmod(0o600)
        return text
