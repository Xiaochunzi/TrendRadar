"""Daily collection slots in Beijing time, independent of the host timezone."""
from datetime import datetime, timedelta, timezone
import re

BEIJING=timezone(timedelta(hours=8))


def next_slot(timestamp,times):
    now=datetime.fromtimestamp(timestamp,BEIJING)
    slots=[]
    for value in times:
        if not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d',value):
            raise ValueError('采集时间需为 HH:MM，例如 07:00')
        hour,minute=map(int,value.split(':'))
        candidate=now.replace(hour=hour,minute=minute,second=0,microsecond=0)
        if candidate<=now:candidate+=timedelta(days=1)
        slots.append(candidate.timestamp())
    if not slots:raise ValueError('请至少配置一个固定采集时间')
    return min(slots)
