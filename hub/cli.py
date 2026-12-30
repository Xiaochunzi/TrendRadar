"""Bootstrap, diagnose and run the hub without machine-specific paths."""
import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import platform
import secrets
import shutil
import signal
import sqlite3
import ssl
import subprocess
import sys
import tarfile
import time
import urllib.request
import zipfile

from hub.runtime import ROOT, environment, python_in, state_dir

CRAWLER_REV = '0079456059b07600fe943a29a2479449befb08ec'


def run(args, **kwargs):
    subprocess.run([str(a) for a in args], check=True, **kwargs)


def save(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        f.write(content)


def init():
    state = state_dir()
    state.mkdir(parents=True, exist_ok=True)
    state.chmod(0o700)
    settings = state / 'settings.json'
    if not settings.exists():
        save(settings, json.dumps({'collection_times':['07:00','13:00','19:00'],'collection_interval_seconds':21600,
            'reader_port':8080, 'engine_port':8789, 'remote_port':8090,
            'creators_enabled':False}, indent=2))
    for source in (ROOT/'hub/config').rglob('*'):
        if source.is_file():
            target=state/'config'/source.relative_to(ROOT/'hub/config')
            if not target.exists():
                target.parent.mkdir(parents=True,exist_ok=True)
                shutil.copy2(source,target)
    if not (ROOT/'.env.hub').exists():
        save(ROOT/'.env.hub', (ROOT/'hub/env.example').read_text(encoding='utf-8'))
    print('配置已准备；重复 init 不覆盖已有配置。敏感配置位于 .env.hub。')


def uv():
    command = shutil.which('uv')
    if not command:
        candidate = Path.home()/'.local/bin/uv'
        command = str(candidate) if candidate.is_file() else None
    if not command:
        raise SystemExit('缺少 uv。请按 https://docs.astral.sh/uv/getting-started/installation/ 安装后重试。')
    return command


def setup(args):
    init()
    env, cfg = environment()
    state = state_dir()
    runner = uv()
    name = 'media' if args.media else 'creators' if args.creators or args.asr else 'core'
    version = '3.12' if name == 'core' else '3.11'
    venv = state/'venvs'/name
    executable = python_in(venv)
    if not executable.exists():
        run([runner,'venv','--python',version,venv],env=env)
    install = [runner,'pip','install','--python',executable]
    if name == 'core':
        run(install+['-e',ROOT,'-r',ROOT/'hub/requirements-core.lock'],env=env)
        if getattr(args,'audio',False):run(install+['-r',ROOT/'hub/requirements-audio.txt'],env=env)
    elif name == 'media':
        run(install+['-r',ROOT/'hub/requirements-media.lock'],env=env)
        bindir = state/'media-bin'
        bindir.mkdir(exist_ok=True)
        ffmpeg = subprocess.check_output([str(executable),'-c','import imageio_ffmpeg; print(imageio_ffmpeg.get_ffmpeg_exe())'],env=env,text=True).strip()
        target = bindir/('ffmpeg.exe' if os.name=='nt' else 'ffmpeg')
        if not target.exists():
            if os.name=='nt': shutil.copy2(ffmpeg,target)
            else: target.symlink_to(ffmpeg)
        fetch_crawler(env)
    else:
        run(install+['-e',ROOT/'hub/creators','-r',ROOT/'hub/requirements-creators.lock'],env=env)
        if args.asr:
            intel = sys.platform=='darwin' and platform.machine()=='x86_64'
            req = 'requirements-asr-intel.lock' if intel else 'requirements-asr.txt'
            if sys.platform.startswith('linux'):
                run(install+['torch==2.9.1','torchaudio==2.9.1','--index-url','https://download.pytorch.org/whl/cpu'],env=env)
            run(install+['-r',ROOT/'hub'/req],env=env)
            run([executable,ROOT/'hub/creators/deployment/apply_low_memory_patch.py'],env=env)
        cfg['creators_enabled'] = True
        save(state/'settings.json',json.dumps(cfg,ensure_ascii=False,indent=2))
    print('已安装 '+name+'。运行 python3 -m hub doctor 查看尚缺的组件。')


def fetch_crawler(env):
    target = Path(env['DLS_CREATOR_CRAWL_PATH'])
    if (target/'.hub-revision').is_file():
        if (target/'.hub-revision').read_text().strip()!=CRAWLER_REV:
            raise SystemExit('现有下载器版本不同，未覆盖。请使用一个空目录或手动核实版本。')
        return
    if target.exists() and any(target.iterdir()):
        raise SystemExit('现有下载器目录未经本安装器管理，未覆盖。请检查设置中的 douyin_crawl。')
    archive=state_dir()/'crawler-source.zip'
    ca = env.get('SSL_CERT_FILE') or subprocess.check_output(
        [env['DLS_MEDIA_PYTHON'],'-c','import certifi; print(certifi.where())'],env=env,text=True).strip()
    context=ssl.create_default_context(cafile=ca)
    with urllib.request.urlopen('https://codeload.github.com/Xiaochunzi/douyin_crawl/zip/'+CRAWLER_REV,timeout=120,context=context) as src, archive.open('wb') as dst:
        shutil.copyfileobj(src,dst)
    target.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(archive) as z:
        for item in z.infolist():
            parts=Path(item.filename).parts[1:]
            if not parts:continue
            out=target.joinpath(*parts).resolve()
            if not out.is_relative_to(target.resolve()):raise ValueError('Unsafe source archive')
            if item.is_dir():out.mkdir(parents=True,exist_ok=True)
            else:
                out.parent.mkdir(parents=True,exist_ok=True)
                with z.open(item) as src,out.open('wb') as dst:shutil.copyfileobj(src,dst)
    save(target/'.hub-revision',CRAWLER_REV)
    archive.unlink()


def check_packages(python, packages, env):
    if not Path(python).is_file():return False
    code='import importlib.util,sys; sys.exit(not all(importlib.util.find_spec(x) is not None for x in '+repr(packages)+'))'
    return subprocess.run([str(python),'-c',code],env=env,capture_output=True).returncode==0


def doctor(args):
    env,cfg=environment();state=state_dir()
    core=python_in(state/'venvs/core');engine=Path(env['HUB_CREATOR_PYTHON'])
    nutrition_enabled=env.get('NUTRITION_ENABLED')=='1'
    nutrition_config=Path(env['READER_DATA'])/'nutrition/config.json'
    if nutrition_config.is_file():
        try:nutrition_enabled=bool(json.loads(nutrition_config.read_text()).get('enabled',nutrition_enabled))
        except (OSError,ValueError):nutrition_enabled=False
    def item(name,ready,fix,required=False):
        return {'feature':name,'ready':bool(ready),'required':required,'next_action':'' if ready else fix}
    flomo_ready=bool(env.get('FLOMO_MCP_URL'))
    summarize_bin=Path(env.get('SUMMARIZE_BIN') or env.get('MAGAZINE_SUMMARIZE_BIN') or str(Path.home()/'Applications/yuejian-tools/summarize/node_modules/.bin/summarize'))
    summarize_ready=False
    if summarize_bin.is_file():
        try:
            check=subprocess.run([str(summarize_bin),'--version'],env=env,capture_output=True,text=True,timeout=10)
            summarize_ready=check.returncode==0 and check.stdout.strip()=='0.31.2'
        except (OSError,subprocess.TimeoutExpired):pass
    if not flomo_ready and engine.exists():
        check=subprocess.run([str(engine),'-c','from douyin_live_sense.capture_clients import hermes_config; c,e=hermes_config(); s=c.get("mcp_servers",{}).get("flomo",{}); print(bool(s.get("url") and s.get("enabled",True)))'],env=env,capture_output=True,text=True)
        flomo_ready=check.returncode==0 and check.stdout.strip()=='True'
    report=[
        item('配置',(state/'settings.json').is_file(),'python3 -m hub init',True),
        item('新闻网页及采集环境',check_packages(core,['starlette','trafilatura','uvicorn','trendradar'],env),'python3 -m hub setup',True),
        item('DeepSeek / kakouai',bool(env.get('AI_API_KEY') and env.get('AI_API_BASE') and env.get('AI_MODEL')),'在 .env.hub 填入 AI_API_KEY、核实 AI_API_BASE / AI_MODEL'),
        item('Summarize 文章总结',summarize_ready,'按 hub/SUMMARIES.md 安装 Node.js 24+ 与 @steipete/summarize@0.31.2；非默认路径设置 SUMMARIZE_BIN'),
        item('博主与归档环境',check_packages(engine,['fastapi','streamget','httpx'],env),'python3 -m hub setup --creators'),
        item('视频下载环境',check_packages(env['DLS_MEDIA_PYTHON'],['yt_dlp','requests','gmssl'],env),'python3 -m hub setup --media'),
        item('FFmpeg',shutil.which('ffmpeg',path=env['PATH']),'python3 -m hub setup --media 或安装系统 ffmpeg'),
        item('抖音下载器',(Path(env['DLS_CREATOR_CRAWL_PATH'])/'core/douyin_crawler.py').is_file(),'python3 -m hub setup --media'),
        item('抖音登录',bool(env.get('DOUYIN_COOKIE')) or (Path(env['DLS_DATA_DIR'])/'creator-cookie.txt').is_file(),'在网页的博主订阅 → 抖音登录配置填写本人 Cookie'),
        item('Flomo MCP 配置（尚未验证授权）',flomo_ready,'在 .env.hub 配置 FLOMO_MCP_URL / FLOMO_MCP_HEADERS_JSON；详见 hub/DEPLOYMENT.md'),
        item('IMA 研报授权（可选）',bool((env.get('IMA_CLIENT_ID') and env.get('IMA_API_KEY')) or ((Path.home()/'.config/ima/client_id').is_file() and (Path.home()/'.config/ima/api_key').is_file())),
             '在 .env.hub 配置 IMA_CLIENT_ID / IMA_API_KEY；授权后设置 IMA_ENABLED=1，详见 hub/RESEARCH.md'),
        item('IMA PDF 文字提取（可选）',bool(shutil.which('pdftotext') or (sys.platform=='darwin' and shutil.which('swift'))),
             'macOS 安装 Xcode Command Line Tools；Linux 安装 poppler-utils；详见 hub/RESEARCH.md'),
        item('营养阅读自动出刊（可选，尚未验证文献网络）',nutrition_enabled,
             '阅读 hub/NUTRITION.md，设置启用日期后开启 NUTRITION_ENABLED；旧主题只导入排重清单，不迁移旧笔记'),
        item('百度网盘上传程序（可选，尚未验证授权）',
             all((Path(env.get('BAIDU_NETDISK_HOME',str(Path.home()/'.hermes/integrations/baidu-netdisk')))/p).is_file()
                 for p in ['bridge.py','credentials.json','.venv/bin/python']),
             '安装兼容的百度网盘本地上传程序并授权；在本机校验授权，见 hub/AUDIO.md'),
    ]
    ready=False
    if engine.exists():
        code='import json; from douyin_live_sense.models import model_status; from douyin_live_sense.config import Settings; print(json.dumps(model_status(Settings.from_env())))'
        result=subprocess.run([str(engine),'-c',code],env=env,capture_output=True,text=True)
        if result.returncode==0:
            try:ready=json.loads(result.stdout)['ready']
            except (ValueError,KeyError):pass
    report.append(item('本机普通话转写',ready,'python3 -m hub setup --asr && python3 -m hub prepare-models'))
    print(json.dumps({'platform':platform.system(),'architecture':platform.machine(),'checks':report},ensure_ascii=False,indent=2))
    if args.strict and any(not r['ready'] for r in report if r['required']):raise SystemExit(1)


def exclusive_lock(path):
    path.parent.mkdir(parents=True,exist_ok=True)
    lock=path.open('a+b')
    try:
        if os.name=='nt':
            import msvcrt
            lock.seek(0);lock.write(b'0');lock.flush();lock.seek(0)
            msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        else:
            import fcntl
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except OSError:
        lock.close();raise SystemExit('同一数据目录已有运行实例，拒绝启动第二套队列。')
    return lock


def serve(args):
    init();env,cfg=environment();state=state_dir()
    lock=exclusive_lock(state/'hub.lock')
    def stop(signum, frame):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, stop)
    core=python_in(state/'venvs/core');engine=Path(env['HUB_CREATOR_PYTHON'])
    if not core.exists():raise SystemExit('请先执行 python3 -m hub setup')
    children=[];logs=[];collect=None
    state.joinpath('logs').mkdir(exist_ok=True)
    def start(name,python,script):
        log=(state/'logs'/f'{name}.log').open('ab');logs.append(log)
        proc=subprocess.Popen([str(python),str(script)],cwd=ROOT,env=env,stdout=log,stderr=log)
        children.append(proc)
    # Existing installations can use their old data/runtime explicitly via settings.json.
    try:
        if cfg.get('creators_enabled'):
            if not engine.exists():raise SystemExit('博主组件已启用但环境缺失，请运行 setup --creators')
            start('creators',engine,ROOT/'hub/creators/engine_start.py')
        start('reader',core,ROOT/'hub/reader/server.py')
        print('阅见：http://127.0.0.1:'+env['READER_PORT'],flush=True)
        duefile=state/'next-collection.json'
        from hub.schedule import next_slot
        times=[x.strip() for x in env['HUB_COLLECTION_TIMES'].split(',') if x.strip()]
        interval=max(300,int(env['HUB_INTERVAL_SECONDS']))
        due=next_slot(time.time(),times) if times else time.time()
        try:
            prior=json.loads(duefile.read_text())
            if prior.get('times')==times:due=float(prior['next_at'])
        except (OSError,ValueError,KeyError):pass
        while True:
            for proc in children:
                if proc.poll() is not None:raise RuntimeError('组件退出，请查看 local/hub/logs。')
            if not args.no_collect and collect is None and time.time()>=due:
                log=(state/'logs/collection.log').open('ab');logs.append(log)
                collect=subprocess.Popen([str(core),'-m','hub.collect'],cwd=ROOT,env=env,stdout=log,stderr=log)
            if collect is not None and collect.poll() is not None:
                due=next_slot(time.time(),times) if times else time.time()+interval
                save(duefile,json.dumps({'next_at':due,'times':times}))
                collect=None
            time.sleep(1)
    except KeyboardInterrupt:pass
    finally:
        for child in children+([collect] if collect else []):
            if child.poll() is None:child.terminate()
        for child in children+([collect] if collect else []):
            try:child.wait(timeout=15)
            except subprocess.TimeoutExpired:child.kill();child.wait()
        for f in logs:f.close()
        lock.close()


def prepare_models():
    env,_=environment();python=Path(env['HUB_CREATOR_PYTHON'])
    run([python,'-m','douyin_live_sense.cli','prepare-models','--asr-only'],env=env)
    run([python,ROOT/'hub/creators/deployment/convert_weights.py'],env=env)


def remote(args):
    init();env,_=environment();base=state_dir()/'remote-access'
    base.mkdir(parents=True,exist_ok=True);base.chmod(0o700)
    access=Path(env['HUB_ACCESS_FILE'])
    if not access.exists():
        password=secrets.token_urlsafe(18);salt=secrets.token_hex(16)
        save(access,json.dumps({'public_host':args.host,'salt':salt,
            'session_key':secrets.token_hex(32),'password_hash':hashlib.pbkdf2_hmac('sha256',password.encode(),bytes.fromhex(salt),300000).hex()}))
        save(base/'access-password.txt',password+'\n')
    else:
        c=json.loads(access.read_text());c['public_host']=args.host;save(access,json.dumps(c))
    print('仅将 Funnel / 反向代理指向 127.0.0.1:'+env['HUB_REMOTE_PORT']+'；密码在本机 '+str(base/'access-password.txt'),flush=True)
    run([python_in(state_dir()/'venvs/core'),ROOT/'hub/reader/remote_gateway.py'],cwd=ROOT,env=env)


def install_service(args):
    init();env,_=environment();python=python_in(state_dir()/'venvs/core')
    if sys.platform=='darwin':
        import plistlib
        p=Path.home()/'Library/LaunchAgents/cc.yuejian.hub.plist'
        if p.exists():raise SystemExit('服务配置已存在；请按 DEPLOYMENT.md 更新，未覆盖。')
        p.parent.mkdir(parents=True,exist_ok=True)
        data={'Label':'cc.yuejian.hub','ProgramArguments':[str(python),'-m','hub','run'],
          'WorkingDirectory':str(ROOT),'RunAtLoad':True,'KeepAlive':True,'ThrottleInterval':15,
          'LimitLoadToSessionType':['Background','Aqua'],'ProcessType':'Background',
          'EnvironmentVariables':{'PATH':env['PATH'],'HUB_STATE_DIR':str(state_dir())},
          'StandardOutPath':str(state_dir()/'service.log'),'StandardErrorPath':str(state_dir()/'service.error.log')}
        p.write_bytes(plistlib.dumps(data));p.chmod(0o600)
        run(['launchctl','bootstrap','user/'+str(os.getuid()),p])
    elif sys.platform.startswith('linux'):
        from shlex import quote
        # systemd uses its own quoting, not shell parsing; JSON quoting works for arguments.
        d=Path.home()/'.config/systemd/user';d.mkdir(parents=True,exist_ok=True)
        p=d/'yuejian-hub.service'
        if p.exists():raise SystemExit('服务配置已存在，未覆盖。')
        save(p,'[Unit]\nDescription=Yuejian information hub\nAfter=network-online.target\n[Service]\nType=simple\nWorkingDirectory='+str(ROOT)+'\nExecStart='+json.dumps(str(python))+' -m hub run\nEnvironment="HUB_STATE_DIR='+str(state_dir())+'"\nRestart=on-failure\nRestartSec=15\n[Install]\nWantedBy=default.target\n')
        run(['systemctl','--user','daemon-reload']);run(['systemctl','--user','enable','--now','yuejian-hub'])
    else:raise SystemExit('Windows 请按 DEPLOYMENT.md 使用任务计划程序，或运行 python -m hub run。')


def backup(args):
    env,_=environment();state=state_dir();out=Path(args.output).expanduser().resolve()
    if out.is_relative_to(ROOT):raise SystemExit('备份含私人阅读和转写数据，请保存到仓库目录之外。')
    # Live SQLite uses its backup API; raw copying WAL databases can lose writes.
    import tempfile
    with tempfile.TemporaryDirectory() as temp:
        tmp=Path(temp)
        for name,folder in [('reader',Path(env['READER_DATA'])),('creators',Path(env['DLS_DATA_DIR']))]:
            for src in folder.rglob('*.sqlite3'):
                if any(p in ('models','capture-media','backups') for p in src.relative_to(folder).parts):continue
                dst=tmp/name/src.relative_to(folder);dst.parent.mkdir(parents=True,exist_ok=True)
                with sqlite3.connect(src) as a,sqlite3.connect(dst) as b:a.backup(b)
        with tarfile.open(out,'w:gz') as tar:
            tar.add(tmp,arcname='state')
            for name,folder in [('reader',Path(env['READER_DATA'])),('creators',Path(env['DLS_DATA_DIR']))]:
                for child in folder.iterdir() if folder.exists() else []:
                    if child.is_dir() and child.name not in ('models','capture-media'):
                        tar.add(child,arcname='state/'+name+'/'+child.name,
                            filter=lambda member: None if member.name.endswith(('.sqlite3','.sqlite3-wal','.sqlite3-shm')) else member)
            if (state/'config').exists():tar.add(state/'config',arcname='config')
    out.chmod(0o600)
    print('私人数据库备份已生成；不含密钥、Cookie、模型或待转写音频。恢复步骤见 MIGRATION.md。')


def main():
    p=argparse.ArgumentParser(description='阅见：可迁移的 TrendRadar 信息收集站')
    sub=p.add_subparsers(dest='command',required=True)
    sub.add_parser('init')
    setup_p=sub.add_parser('setup');group=setup_p.add_mutually_exclusive_group()
    for flag in ('creators','media','asr','audio'):group.add_argument('--'+flag,action='store_true')
    d=sub.add_parser('doctor');d.add_argument('--strict',action='store_true')
    s=sub.add_parser('run');s.add_argument('--no-collect',action='store_true')
    sub.add_parser('collect');sub.add_parser('prepare-models');sub.add_parser('install-service')
    r=sub.add_parser('remote');r.add_argument('--host',required=True)
    b=sub.add_parser('backup');b.add_argument('--output',required=True)
    args=p.parse_args()
    if args.command=='init':init()
    elif args.command=='setup':setup(args)
    elif args.command=='doctor':doctor(args)
    elif args.command=='run':serve(args)
    elif args.command=='collect':
        env,_=environment();run([python_in(state_dir()/'venvs/core'),'-m','hub.collect'],cwd=ROOT,env=env)
    elif args.command=='prepare-models':prepare_models()
    elif args.command=='install-service':install_service(args)
    elif args.command=='backup':backup(args)
    elif args.command=='remote':
        from urllib.parse import urlsplit
        host=urlsplit('https://'+args.host)
        if not host.hostname or host.netloc!=args.host or host.path or host.username or host.port or args.host.endswith('.'):
            p.error('--host 仅接受域名，不含协议、端口或路径')
        remote(args)
