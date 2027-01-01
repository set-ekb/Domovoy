import timers
import ctypes as c, espeakng_loader as e, subprocess as sp, os, sys, json, threading, tkinter as tk, datetime, queue
from pathlib import Path
os.chdir(Path(__file__).resolve().parent)
model=None
def speech(t):
    lib=e.load_library()
    rate=lib.espeak_Initialize(2,0,os.fsencode(Path(e.get_data_path()).parent),0)
    if rate<=0 or lib.espeak_SetVoiceByName(b'ru'): raise RuntimeError('Синтез недоступен')
    chunks=[]
    @c.CFUNCTYPE(c.c_int,c.c_void_p,c.c_int,c.c_void_p)
    def callback(ptr,n,events):
        if ptr and n: chunks.append(c.string_at(ptr,n*2))
        return 0
    lib.espeak_SetSynthCallback(callback)
    b=t.encode()
    lib.espeak_Synth(b,len(b)+1,0,1,0,1,None,None)
    sys.stdout.buffer.write(b''.join(chunks))
if '--speech' in sys.argv:
    speech(sys.stdin.read());sys.exit()
def listen():
    global model
    import vosk
    vosk.SetLogLevel(-1)
    if not model: model=vosk.Model('vosk-model-small-ru-0.22')
    rec=vosk.KaldiRecognizer(model,16000)
    with sp.Popen(['pw-record','--raw','--rate=16000','--channels=1','--format=s16','-'],stdout=sp.PIPE) as p:
        timer=threading.Timer(12,p.terminate);timer.start()
        try:
            emit('Слушаю…')
            for _ in range(90):
                b=p.stdout.read(3200)
                if not b:break
                if rec.AcceptWaveform(b):
                    text=json.loads(rec.Result())['text']
                    if text:return text
            return json.loads(rec.FinalResult())['text']
        finally:
            timer.cancel();p.terminate()
def reply(t):
    local=timers.handle(t)
    if local is not None:return local
    if t.lower().startswith('запомни '):
        return sp.check_output(['./domovoy','add',t[8:]],text=True).strip()
    if t.lower().startswith('вспомни '):
        return sp.check_output(['./domovoy','find',t[8:]],text=True).strip()[:600]
    if t.lower() in ['время','который час','сколько времени']:
        return datetime.datetime.now().strftime('%H:%M')
    return sp.check_output(['./cloud'],input='Ты Домовой на мини-ПК. Ответь по-русски для произнесения, до 3 коротких предложений. Только разговор, без инструментов и действий. Вопрос: '+t,text=True,timeout=90,stderr=sp.DEVNULL).strip()
events=queue.Queue()
def emit(msg): events.put(msg)
def run(t):
    try:
        if not t:t=listen()
        if not t:emit('Не расслышал. Попробуйте ещё раз.');return
        emit(t+'\nДумаю…')
        a=reply(t)
        emit(t+'\n\n'+a)
        pcm=sp.check_output([sys.executable,__file__,'--speech'],input=a[:500].encode(),timeout=15)
        sp.run(['pw-play','--raw','--rate=22050','--channels=1','--format=s16','--volume=0.45','-'],input=pcm,timeout=65,check=True)
    except Exception as ex:emit('Ошибка — '+str(ex)[:150])
    finally:events.put(None)
def start(t):
    if btn['state']=='disabled':return
    for w in btn,send:w.config(state='disabled')
    label.config(text='Готовлюсь…')
    threading.Thread(target=run,args=(t,),daemon=True).start()
def tick():
    while not events.empty():
        msg=events.get()
        if msg is None:
            for w in btn,send:w.config(state='normal')
        else:label.config(text=msg)
    root.after(100,tick)
if __name__=='__main__':
    root=tk.Tk();root.title('Домовой · Станция');root.geometry('820x600');root.configure(bg='#102534')
    def line(t,size,color):
        w=tk.Label(root,text=t,font=('sans',size),bg='#102534',fg=color,wraplength=750);w.pack(pady=12);return w
    line('Домовой',30,'#74e4cf')
    line('«Запомни …» и «Вспомни …» — локально. Остальные вопросы — в ChatGPT.',14,'white')
    btn=tk.Button(root,text='Говорить  ·  до 9 секунд',command=lambda:start(''),font=('sans',19),bg='#74e4cf',fg='#102534');btn.pack(pady=8)
    entry=tk.Entry(root,font=('sans',17));entry.pack(fill='x',padx=35,pady=10)
    send=tk.Button(root,text='Отправить текст',font=('sans',14),command=lambda:start(entry.get().strip()) if entry.get().strip() else None);send.pack()
    entry.bind('<Return>',lambda ev:send.invoke())
    label=line('Нажмите «Говорить» и дождитесь «Слушаю…»',18,'white')
    clock=line("",17,"#74e4cf")
    def update_clock():
        clock.config(text=timers.summary() or "Попробуйте «Таймер чай на пять минут»")
        root.after(1000,update_clock)
    update_clock()
    tick();root.mainloop()
