"""Mac legacy deployment: minute wakeups gated by durable Beijing-time slots."""
import datetime as dt
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import signal
TZ=dt.timezone(dt.timedelta(hours=8))

def latest_slot(now):
 candidates=[]
 for day in [now.date()-dt.timedelta(days=1),now.date()]:
  for hour in [7,13,19]:candidates.append(dt.datetime.combine(day,dt.time(hour),TZ))
 return max(x for x in candidates if x<=now)

def main():
 root=Path(os.environ.get('TRENDRADAR_ROOT',Path(__file__).resolve().parents[1]));state=root/'local/schedule';state.mkdir(exist_ok=True);state.chmod(0o700)
 lock=(state/'collection.lock').open('a')
 try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
 except BlockingIOError:lock.close();return
 try:
  now=dt.datetime.now(TZ);slot=latest_slot(now);key=slot.isoformat();path=state/'state.json'
  data=json.loads(path.read_text()) if path.exists() else {}
  record=data.get(key,{})
  if record.get('state')=='done':return
  if record.get('attempts',0)>=4:return
  if time.time()-record.get('last_attempt',0)<900:return
  def save():
   tmp=path.with_suffix('.tmp');tmp.write_text(json.dumps(data,ensure_ascii=False,indent=2));tmp.chmod(0o600);tmp.replace(path)
  marker=root/'local/collection-complete.json'
  def receipt():
   try:return json.loads(marker.read_text())
   except (OSError,ValueError):return {}
  # Reconcile interruption after a successful collector commit before running again.
  prior=receipt()
  if record.get('state')=='running' and prior.get('completed_at')!=record.get('before_marker'):
   record.update(state='done',receipt=prior);data[key]=record;save();return
  record.update(state='running',attempts=record.get('attempts',0)+1,last_attempt=time.time(),before_marker=prior.get('completed_at'))
  data[key]=record;save();print('COLLECTION_SLOT_START '+key,flush=True)
  try:
   proc=subprocess.Popen([sys.executable,str(root/'local/run.py')],cwd=root,start_new_session=True)
   try:code=proc.wait(timeout=1800)
   except subprocess.TimeoutExpired:
    os.killpg(proc.pid,signal.SIGTERM);proc.wait(timeout=30);raise
   after=receipt();success=code==0 and after.get('completed_at') and after.get('completed_at')!=prior.get('completed_at')
   record.update(state='done' if success else 'failed',exit_code=code,receipt=after,finished_at=dt.datetime.now(TZ).isoformat())
  except subprocess.TimeoutExpired:record.update(state='failed',error='collection_timeout')
  except Exception as e:record.update(state='failed',error=type(e).__name__)
  save();print('COLLECTION_SLOT_END '+key+' '+record['state'],flush=True)
 finally:lock.close()
if __name__=='__main__':main()
