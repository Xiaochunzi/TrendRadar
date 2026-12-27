"""Chinese narration with sentence-aware chunks and explicit provider selection."""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import wave


def chunks(text,limit=380):
    result=[]
    for paragraph in text.splitlines():
        paragraph=paragraph.strip()
        if not paragraph:continue
        current=''
        for sentence in re.findall(r'[^。！？；]+[。！？；]?|[。！？；]',paragraph):
            for start in range(0,len(sentence),limit):
                part=sentence[start:start+limit]
                if current and len(current)+len(part)>limit:result.append(current);current=''
                current+=part
        if current:result.append(current)
    return result


def binary(name):
    if name=='ffmpeg':
        if os.environ.get('TTS_FFMPEG'):return os.environ['TTS_FFMPEG']
        try:
            import imageio_ffmpeg
            return imageio_ffmpeg.get_ffmpeg_exe()
        except ImportError:pass
    path=shutil.which(name)
    if not path and Path('/usr/local/bin',name).is_file():path='/usr/local/bin/'+name
    if not path:raise ValueError('语音生成需要 '+name+'；请安装 FFmpeg')
    return path


def command(args,timeout=120):
    result=subprocess.run(args,capture_output=True,timeout=timeout)
    if result.returncode:raise ValueError('语音文件处理失败；已保留文稿和分段，下次继续')
    return result


def duration(path):
    result=command([binary('ffprobe'),'-v','error','-show_entries','format=duration','-of','json',str(path)])
    seconds=float(json.loads(result.stdout)['format']['duration'])
    if seconds<=0 or Path(path).stat().st_size<1000:raise ValueError('未得到完整音频，未上传')
    return seconds


def synthesize(text,path,options):
    path=Path(path);pieces=chunks(text)
    if not pieces:raise ValueError('没有可朗读的文字')
    cache=path.parent/'speech-parts';cache.mkdir(exist_ok=True)
    wavs=[]
    provider=options['provider']
    for piece in pieces:
        digest=hashlib.sha256((piece+json.dumps(options,sort_keys=True)).encode()).hexdigest()[:24]
        wav=cache/(digest+'.wav')
        if not wav.exists():
            if provider=='edge':
                import edge_tts
                mp3=cache/(digest+'.mp3')
                async def speak():
                    await edge_tts.Communicate(piece,options['voice'],rate=options['rate'],pitch=options['pitch'],
                                               connect_timeout=15,receive_timeout=60).save(str(mp3))
                asyncio.run(speak())
                command([binary('ffmpeg'),'-v','error','-y','-i',str(mp3),'-ar','24000','-ac','1','-c:a','pcm_s16le',str(wav)])
            elif provider=='kokoro':
                home=Path(os.environ.get('TTS_KOKORO_HOME',str(Path.home()/'Applications/TrendRadar/local/tts-kokoro')))
                python=home/'.venv/bin/python'
                request=cache/(digest+'.json');request.write_text(json.dumps({'text':piece,'output':str(wav),
                    'home':str(home),'voice':options['voice'],'speed':options['speed']},ensure_ascii=False));request.chmod(0o600)
                command([str(python),'-E','-s',str(Path(__file__).with_name('kokoro_tts.py')),str(request)],timeout=600)
            else:raise ValueError('未配置受支持的语音引擎')
            wav.chmod(0o600)
        wavs.append(wav)
    merged=cache/'merged.wav'
    with wave.open(str(merged),'wb') as out:
        out.setnchannels(1);out.setsampwidth(2);out.setframerate(24000)
        for i,wav in enumerate(wavs):
            with wave.open(str(wav),'rb') as part:
                if part.getnchannels()!=1 or part.getsampwidth()!=2 or part.getframerate()!=24000:
                    raise ValueError('语音分段格式不同，已暂停拼接')
                out.writeframes(part.readframes(part.getnframes()))
            if i+1<len(wavs):out.writeframes(b'\0'*(int(24000*options['pause_ms']/1000)*2))
    merged.chmod(0o600)
    command([binary('ffmpeg'),'-v','error','-y','-i',str(merged),'-af','loudnorm=I=-16:TP=-1.5:LRA=7',
             '-ar','24000','-ac','1','-codec:a','libmp3lame','-b:a','96k','-f','mp3',str(path)],timeout=240)
    path.chmod(0o600)
    return duration(path)
