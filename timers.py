import time, uuid, re, os, math
from pathlib import Path
folder=Path(os.getenv('XDG_STATE_HOME') or Path.home()/'.local/state')/'domovoy-timers'
folder.mkdir(mode=0o700, parents=True,exist_ok=True)
numbers=dict(zip('ноль один два три четыре пять шесть семь восемь девять десять одиннадцать двенадцать тринадцать четырнадцать пятнадцать шестнадцать семнадцать восемнадцать девятнадцать двадцать'.split(),range(21)))
numbers.update(одну=1,одна=1,две=2,тридцать=30,сорок=40,пятьдесят=50,шестьдесят=60)
def items():
    out=[]
    for p in folder.iterdir():
        if p.suffix not in ('.active','.paused','.done'):continue
        try:
            n=int(p.stem.split('-')[0])
            name=p.read_text()
        except (ValueError,OSError):continue
        left=max(0,n-time.time_ns()//1000000) if p.suffix=='.active' else n
        out.append((p,name,left))
    return sorted(out,key=lambda row:row[0].name)
def summary():
    rows=[]
    for p,name,left in items():
        left=math.ceil(left/1000)
        state={'.paused':'Пауза ','.active':'','.done':'Готово'}[p.suffix]
        rows.append(name+'  '+state+('' if p.suffix=='.done' else f'{left//60:02}:{left%60:02}'))
    return '   •   '.join(rows)
def handle(t):
    s=' '.join(t.lower().strip(' .!?').split())
    s=re.sub(r'^домовой[, ]+','',s)
    if not re.search(r'\bтаймер[а-я]*\b',s):return None
    if s in ('таймеры','покажи таймеры','список таймеров','какие таймеры'):return summary() or 'Таймеров нет'
    m=re.fullmatch(r'(пауза|останови|продолжи|возобнови|отмени|удали|убери) таймер(?: (.+))?',s)
    if m:
        op,key=m.groups()
        matches=[row for row in items() if not key or row[1]==key]
        if len(matches)!=1:return 'Уточните имя таймера'
        p,name,left=matches[0]
        try:
            if op in ('пауза','останови') and p.suffix=='.active':
                p.rename(folder/f'{left}-{uuid.uuid4().hex}.paused');return 'Пауза. '+name
            if op in ('продолжи','возобнови') and p.suffix=='.paused':
                p.rename(folder/f'{time.time_ns()//1000000+left}-{uuid.uuid4().hex}.active');return 'Продолжаю. '+name
            if op in ('отмени','удали','убери'):
                p.unlink();return 'Убрано. '+name
        except FileNotFoundError:pass
        return 'Проверьте состояние таймера'
    m=re.fullmatch(r'(?:(?:поставь|запусти|установи) )?таймер (?:([а-яёa-z0-9 -]{1,35}?) на |(?:на )?)(?:(\w+) )?(секунду|секунды|секунд|минуту|минуты|минут|час|часа|часов)',s)
    if not m:return 'Например, таймер чай на пять минут'
    name,n,u=m.groups()
    n=n or '1'
    count=int(n) if re.fullmatch('[0-9]{1,5}',n) else numbers.get(n,0)
    duration=count*({'сек':1,'мин':60,'час':3600}[u[:3]])
    if not 1<=duration<=86400:return 'Укажите время от секунды до суток'
    rows=items()
    names={row[1] for row in rows}
    if len(rows)>=8:return 'Уберите один из восьми таймеров'
    if not name:name=next('таймер '+str(i) for i in range(1,10) if 'таймер '+str(i) not in names)
    if name in names:return 'Такое имя уже есть'
    p=folder/f'{time.time_ns()//1000000+duration*1000}-{uuid.uuid4().hex}.tmp'
    p.write_text(name)
    p.rename(p.with_suffix('.active'))
    return f'{name}, запускаю на {n} {u}'
