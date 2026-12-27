"""One collection; only genuine successful source fetches commit a new edition."""
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from hub.runtime import environment


def main():
    env, _ = environment()
    os.environ.update(env)
    from hub.cli import exclusive_lock
    lock = exclusive_lock(Path(env['HUB_STATE_DIR']) / 'collection.lock')
    os.chdir(ROOT)
    from hub.reader.collection_receipt import snapshot, commit
    from trendradar.__main__ import NewsAnalyzer, main as collect
    NewsAnalyzer._should_open_browser = lambda self: False
    index = ROOT / 'index.html'
    original = index.read_bytes() if index.exists() else None
    before = snapshot(ROOT)
    try:
        collect()
    finally:
        if original is not None and index.read_bytes() != original:
            index.write_bytes(original)
    try:
        commit(ROOT, before)
    finally:
        lock.close()


if __name__ == '__main__':
    main()
