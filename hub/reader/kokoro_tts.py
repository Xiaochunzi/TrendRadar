"""Optional isolated CPU worker using the official sherpa-onnx Kokoro v1.1-zh bundle."""
from pathlib import Path
import json
import sys


def main():
    import sherpa_onnx
    import soundfile as sf
    request=json.loads(Path(sys.argv[1]).read_text())
    root=Path(request['home'])/'kokoro-int8-multi-lang-v1_1'
    voices=['001','002','003','004','005','006','007','008','017','018','019','021','022','023','024','026','027',
            '028','032','036','038','039','040','042','043','044','046','047','048','049','051','059','060',
            '067','070','071','072','073','074','075','076','077','078','079','083','084','085','086','087',
            '088','090','092','093','094','099']
    name=request['voice']
    if not name.startswith('zf_') or name[3:] not in voices:raise ValueError('Unsupported Chinese female voice')
    config=sherpa_onnx.OfflineTtsConfig(model=sherpa_onnx.OfflineTtsModelConfig(
        kokoro=sherpa_onnx.OfflineTtsKokoroModelConfig(model=str(root/'model.int8.onnx'),voices=str(root/'voices.bin'),
            tokens=str(root/'tokens.txt'),lexicon=str(root/'lexicon-us-en.txt')+','+str(root/'lexicon-zh.txt'),
            data_dir=str(root/'espeak-ng-data'),dict_dir=str(root/'dict'),lang='zh'),
        num_threads=2,provider='cpu'),rule_fsts=','.join(str(root/p) for p in ['date-zh.fst','number-zh.fst','phone-zh.fst']),
        max_num_sentences=2)
    if not config.validate():raise ValueError('Incomplete Kokoro model bundle')
    tts=sherpa_onnx.OfflineTts(config)
    generation=sherpa_onnx.GenerationConfig();generation.sid=3+voices.index(name[3:]);generation.speed=float(request['speed']);generation.silence_scale=0.3
    audio=tts.generate(request['text'],generation)
    if not len(audio.samples):raise ValueError('Empty synthesis')
    sf.write(request['output'],audio.samples,audio.sample_rate,subtype='PCM_16')


if __name__=='__main__':main()
