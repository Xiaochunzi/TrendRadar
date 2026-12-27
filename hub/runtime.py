"""Configuration paths and environment shared by every entry point."""
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def state_dir():
    return Path(os.environ.get('HUB_STATE_DIR', ROOT / 'local/hub')).expanduser().resolve()


def python_in(path):
    return Path(path) / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')


def load_env(path):
    if path.is_file():
        for line in path.read_text(encoding='utf-8-sig').splitlines():
            line = line.strip()
            if line and not line.startswith('#') and '=' in line:
                key, value = line.split('=', 1)
                os.environ.setdefault(key.strip(), value.strip().strip('\"').strip("'"))


def environment():
    load_env(ROOT / '.env.hub')
    state = state_dir()
    cfg_path = state / 'settings.json'
    cfg = json.loads(cfg_path.read_text()) if cfg_path.exists() else {}
    def path(key, default):
        p = Path(cfg.get(key) or default).expanduser()
        # Resolving a venv's python symlink selects the global interpreter and loses its packages.
        return os.path.abspath(p if p.is_absolute() else ROOT / p)
    env = dict(os.environ)
    defaults = {
        'TRENDRADAR_ROOT': str(ROOT),
        'HUB_STATE_DIR': str(state),
        'CONFIG_PATH': str(state / 'config/config.yaml'),
        'READER_DATA': path('reader_data', state / 'reader'),
        'DLS_DATA_DIR': path('creator_data', state / 'creators'),
        'READER_PORT': str(cfg.get('reader_port', 8080)),
        'READER_ENGINE_PORT': str(cfg.get('engine_port', 8789)),
        'READER_ENGINE_ENABLED': '1' if cfg.get('creators_enabled') else '0',
        'HUB_INTERVAL_SECONDS': str(cfg.get('collection_interval_seconds', 21600)),
        'HUB_COLLECTION_TIMES': ','.join(cfg.get('collection_times',['07:00','13:00','19:00'])),
        'DLS_MEDIA_PYTHON': path('media_python', python_in(state / 'venvs/media')),
        'HUB_CREATOR_PYTHON': path('creator_python', python_in(state / 'venvs/creators')),
        'DLS_CREATOR_FETCHER_PYTHON': path('fetcher_python', python_in(state / 'venvs/media')),
        'DLS_CREATOR_CRAWL_PATH': path('douyin_crawl', state / 'douyin-crawl'),
        'DLS_ASR_ONLY': '1', 'DLS_NO_PUNCTUATION': '1',
        'DLS_ANALYSIS_THREADS': '2', 'OMP_NUM_THREADS': '2', 'MKL_NUM_THREADS': '2',
        'DLS_DIARIZATION_DEVICE': 'cpu', 'DLS_DELETE_TRANSCRIBED_AUDIO': '1',
        'DLS_LISTEN_HOST': '127.0.0.1', 'DLS_ALLOWED_HOSTS': '127.0.0.1,localhost',
        'READER_PROXY': '',
        'HUB_ACCESS_FILE': str(state / 'remote-access/access.json'),
        'HUB_REMOTE_PORT': str(cfg.get('remote_port', 8090)),
        'PYTHONUNBUFFERED': '1',
    }
    for k, v in defaults.items():
        env.setdefault(k, v)
    env['PYTHONPATH'] = os.pathsep.join([str(ROOT), str(ROOT / 'hub/creators/src')])
    media_bin = str(state / 'media-bin')
    env['PATH'] = media_bin + os.pathsep + env.get('PATH', '')
    return env, cfg
