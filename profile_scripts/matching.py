"""Deterministic, bounded-window one-to-one PLC event matching."""


def match_events(rows):
    from collections import defaultdict, deque
    summary = defaultdict(lambda:dict(primary=0,backup=0,matched=0,only_primary=0,only_backup=0,offsets=[]))
    current = None
    queues = {False:deque(),True:deque()}

    def flush():
        for side in [False,True]:
            while queues[side]:
                ts,system = queues[side].popleft()
                summary[(ts.strftime('%Y-%m'),system)]['only_backup' if side else 'only_primary'] += 1

    for tag,msg,direction,side,ts,system in rows:
        key=(tag,msg,direction)
        if key != current:
            flush();current=key
        s=summary[(ts.strftime('%Y-%m'),system)]
        s['backup' if side else 'primary']+=1
        other=queues[not side]
        while other and (ts-other[0][0]).total_seconds()>60:
            old,oldsystem=other.popleft()
            summary[(old.strftime('%Y-%m'),oldsystem)]['only_primary' if side else 'only_backup']+=1
        if other:
            old,_=other.popleft()
            offset=(ts-old).total_seconds()*(1 if side else -1)
            s['matched']+=1;s['offsets'].append(offset)
        else:
            queues[side].append((ts,system))
    flush()
    import statistics
    result=[]
    for (month,system),s in summary.items():
        offsets=s.pop('offsets')
        result.append(dict(month=month,system_code=system,**s,tolerance_seconds=60,
                           exact_matches=sum(x==0 for x in offsets),
                           offset_min=min(offsets) if offsets else None,
                           offset_median=statistics.median(offsets) if offsets else None,
                           offset_max=max(offsets) if offsets else None))
    return result
