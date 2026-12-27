"""Portable private creator worker; configured by python -m hub."""
import logging
import os
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / 'src'))
from douyin_live_sense.security import RedactingFormatter

if __name__ == '__main__':
    import uvicorn
    from starlette.routing import Mount
    from douyin_live_sense.app import create_app
    from douyin_live_sense.config import Settings
    from engine_bridge import attach
    data = Path(os.environ['DLS_DATA_DIR'])
    data.mkdir(parents=True, exist_ok=True)
    cookie = data / 'creator-cookie.txt'
    if cookie.is_file():
        os.environ['DOUYIN_COOKIE'] = cookie.read_text().replace('\r','').replace('\n','')
    handler = logging.StreamHandler()
    handler.setFormatter(RedactingFormatter(os.environ.get('DOUYIN_COOKIE','')))
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)
    logging.getLogger('httpx').setLevel(logging.WARNING)
    app = create_app(Settings.from_env())
    attach(app)
    app.router.routes[:] = [r for r in app.router.routes if not isinstance(r, Mount)] + [r for r in app.router.routes if isinstance(r, Mount)]
    uvicorn.run(app, host='127.0.0.1', port=int(os.environ.get('READER_ENGINE_PORT','8789')),
                access_log=False, log_config=None)
