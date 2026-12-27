"""Commit news editions from actual crawl success, not the upstream CLI exit code."""
from pathlib import Path
import sqlite3,json
from datetime import datetime,timezone

def snapshot(root):
    result={}
    for kind,table in [('news','crawl_records'),('rss','rss_crawl_records')]:
        for path in (Path(root)/'output'/kind).glob('*.db'):
            try:
                with sqlite3.connect(f'file:{path}?mode=ro',uri=True) as db:
                    result[str(path)]=db.execute('SELECT COALESCE(max(id),0) FROM '+table).fetchone()[0]
            except sqlite3.Error:continue
    return result

def commit(root,before):
    success=0;failed=0
    for kind,table,status in [('news','crawl_records','crawl_source_status'),('rss','rss_crawl_records','rss_crawl_status')]:
        for path in (Path(root)/'output'/kind).glob('*.db'):
            try:
                with sqlite3.connect(f'file:{path}?mode=ro',uri=True) as db:
                    rows=db.execute('SELECT s.status,count(*) FROM '+status+' s JOIN '+table+
                        ' r ON r.id=s.crawl_record_id WHERE r.id>? GROUP BY s.status',(before.get(str(path),0),)).fetchall()
                    for state,count in rows:
                        if state=='success':success+=count
                        else:failed+=count
            except sqlite3.Error:continue
    if not success:return False
    stamp=Path(root)/'local/collection-complete.json';tmp=stamp.with_suffix('.tmp')
    tmp.write_text(json.dumps({'completed_at':datetime.now(timezone.utc).isoformat(),
                              'successful_sources':success,'failed_sources':failed}))
    tmp.replace(stamp);return True
