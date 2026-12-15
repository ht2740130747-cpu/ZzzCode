#!/usr/bin/env python3
import datetime as dt, json, os, pathlib, plistlib, shutil, sqlite3, subprocess, sys, tempfile, time, uuid, xml.etree.ElementTree as ET

ROOT = pathlib.Path(__file__).resolve().parent
IS_WINDOWS = sys.platform == 'win32'
DATA = (pathlib.Path(os.environ.get('LOCALAPPDATA') or pathlib.Path.home() / 'AppData/Local') / 'CWT') if IS_WINDOWS else (pathlib.Path.home() / 'Library/Application Support/Codex Scheduler')
DB = DATA / 'tasks.sqlite3'
LABEL = 'local.codex.thread-scheduler'
WINDOWS_TASK = 'CWT-Scheduler'
PLIST = pathlib.Path.home() / 'Library/LaunchAgents' / (LABEL + '.plist')
DEFAULT_CODEX = '/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex'

def find_codex():
    override = os.environ.get('CODEX_SCHEDULER_CLI')
    if override:
        return override
    if IS_WINDOWS:
        base = pathlib.Path(os.environ.get('LOCALAPPDATA') or pathlib.Path.home() / 'AppData/Local') / 'OpenAI/Codex/bin'
        candidates = list(base.glob('*/codex.exe')) + [base / 'codex.exe']
        candidates = [p for p in candidates if p.is_file()]
        candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        if candidates: return str(candidates[0])
        return shutil.which('codex.exe') or shutil.which('codex.cmd') or shutil.which('codex')
    return DEFAULT_CODEX if pathlib.Path(DEFAULT_CODEX).exists() else shutil.which('codex')

CODEX = find_codex()

def codex_command(*args):
    if not CODEX: raise RuntimeError('找不到 Codex CLI。请安装并登录 Codex；Windows 可设置 CODEX_SCHEDULER_CLI 指向 codex.exe。')
    # Node's npm launcher is a batch file. Explicitly quote the complete command for cmd.exe.
    if IS_WINDOWS and CODEX.lower().endswith(('.cmd', '.bat')):
        return [os.environ.get('COMSPEC', 'cmd.exe'), '/d', '/s', '/c', subprocess.list2cmdline([CODEX, *args])]
    return [CODEX, *args]

def windows_task_xml(python_path, script_path, account, start_time):
    ns = 'http://schemas.microsoft.com/windows/2004/02/mit/task'
    ET.register_namespace('', ns)
    def tag(name): return '{%s}%s' % (ns, name)
    def add(parent, name, value=None):
        node = ET.SubElement(parent, tag(name))
        if value is not None: node.text = value
        return node
    task = ET.Element(tag('Task'), {'version': '1.2'})
    triggers = add(task, 'Triggers'); trig = add(triggers, 'CalendarTrigger')
    rep = add(trig, 'Repetition'); add(rep, 'Interval', 'PT1M'); add(rep, 'StopAtDurationEnd', 'false')
    add(trig, 'StartBoundary', start_time); add(trig, 'Enabled', 'true')
    day = add(trig, 'ScheduleByDay'); add(day, 'DaysInterval', '1')
    principals = add(task, 'Principals'); principal = ET.SubElement(principals, tag('Principal'), {'id': 'Author'})
    add(principal, 'UserId', account); add(principal, 'LogonType', 'InteractiveToken'); add(principal, 'RunLevel', 'LeastPrivilege')
    settings = add(task, 'Settings'); add(settings, 'MultipleInstancesPolicy', 'IgnoreNew')
    add(settings, 'DisallowStartIfOnBatteries', 'false'); add(settings, 'StopIfGoingOnBatteries', 'false')
    add(settings, 'AllowHardTerminate', 'false'); add(settings, 'StartWhenAvailable', 'true')
    add(settings, 'Enabled', 'true'); add(settings, 'Hidden', 'true'); add(settings, 'ExecutionTimeLimit', 'PT3H')
    actions = ET.SubElement(task, tag('Actions'), {'Context': 'Author'}); action = add(actions, 'Exec')
    add(action, 'Command', python_path); add(action, 'Arguments', subprocess.list2cmdline([script_path, '--worker']))
    return ET.tostring(task, encoding='utf-16', xml_declaration=True)

def db():
    DATA.mkdir(parents=True, exist_ok=True, mode=0o700)
    con = sqlite3.connect(DB, timeout=10)
    con.execute('PRAGMA busy_timeout=10000')
    con.execute('CREATE TABLE IF NOT EXISTS tasks (id TEXT PRIMARY KEY, thread_id TEXT, title TEXT, cwd TEXT, run_at REAL, prompt TEXT, status TEXT, details TEXT, created_at REAL)')
    con.commit()
    if not IS_WINDOWS: os.chmod(DB, 0o600)
    return con

def threads():
    if not CODEX: raise RuntimeError('找不到 Codex CLI，请确认已安装并登录 Codex。')
    p = subprocess.Popen(codex_command('app-server'), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding='utf-8', errors='replace')
    def request(i, method, params):
        p.stdin.write(json.dumps({'id':i,'method':method,'params':params})+'\n'); p.stdin.flush()
        while True:
            line = p.stdout.readline()
            if not line: raise RuntimeError('Codex 列表服务未响应。')
            msg=json.loads(line)
            if msg.get('id')==i:
                if 'error' in msg: raise RuntimeError(str(msg['error']))
                return msg['result']
    try:
        request(1,'initialize',{'clientInfo':{'name':'codex_scheduler','version':'1.0.0'}})
        p.stdin.write(json.dumps({'method':'initialized','params':{}})+'\n'); p.stdin.flush()
        result=[]; cursor=None
        for n in range(10):
            page=request(n+2,'thread/list',{'limit':100,'cursor':cursor,'sortKey':'updated_at','currentAccountOnly':True})
            result.extend(page.get('data',[])); cursor=page.get('nextCursor')
            if not cursor: break
        return [x for x in result if x.get('id') and x.get('cwd')]
    finally:
        p.terminate()
        try: p.wait(timeout=3)
        except subprocess.TimeoutExpired: p.kill()

def install():
    DATA.mkdir(parents=True,exist_ok=True,mode=0o700)
    if IS_WINDOWS:
        user = os.environ.get('USERNAME')
        if not user: raise RuntimeError('无法确定当前 Windows 用户。')
        domain = os.environ.get('USERDOMAIN')
        account = domain + '\\' + user if domain else user
        python = pathlib.Path(sys.executable)
        pythonw = python.with_name('pythonw.exe')
        if pythonw.exists(): python = pythonw
        xml = windows_task_xml(str(python), str(pathlib.Path(__file__).resolve()), account, dt.datetime.now().strftime('%Y-%m-%dT%H:%M:%S'))
        with tempfile.NamedTemporaryFile(suffix='.xml', delete=False) as f:
            f.write(xml); xml_path = f.name
        try:
            result = subprocess.run(['schtasks.exe', '/Create', '/TN', WINDOWS_TASK, '/XML', xml_path, '/F'], capture_output=True, text=True, errors='replace')
            if result.returncode: raise RuntimeError('Windows 计划任务安装失败：' + (result.stderr or result.stdout))
            check = subprocess.run(['schtasks.exe', '/Query', '/TN', WINDOWS_TASK], capture_output=True, text=True, errors='replace')
            if check.returncode: raise RuntimeError('计划任务创建后无法验证：' + (check.stderr or check.stdout))
        finally:
            pathlib.Path(xml_path).unlink(missing_ok=True)
        return
    PLIST.parent.mkdir(parents=True,exist_ok=True)
    config={'Label':LABEL,'ProgramArguments':[sys.executable, str(pathlib.Path(__file__).resolve()), '--worker'], 'RunAtLoad':True,'StartInterval':60,'StandardOutPath':str(DATA/'worker.log'),'StandardErrorPath':str(DATA/'worker.log')}
    with PLIST.open('wb') as f: plistlib.dump(config,f)
    domain='gui/'+str(os.getuid())
    subprocess.run(['launchctl','bootout',domain,str(PLIST)],capture_output=True)
    r=subprocess.run(['launchctl','bootstrap',domain,str(PLIST)],capture_output=True,text=True)
    if r.returncode: raise RuntimeError('后台调度器安装失败：'+r.stderr)

def worker():
    con=db()
    while True:
        con.execute('BEGIN IMMEDIATE')
        row=con.execute("SELECT id,thread_id,cwd,prompt FROM tasks WHERE status='等待中' AND run_at<=? ORDER BY run_at LIMIT 1",(time.time(),)).fetchone()
        if not row: con.commit(); break
        task, thread, cwd, prompt=row
        con.execute("UPDATE tasks SET status='执行中',details='已交给 Codex；如果进程中断，请先查看原对话后再决定是否重试。' WHERE id=?",(task,)); con.commit()
        log=DATA/(task+'.log')
        try:
            if not CODEX: raise RuntimeError('找不到 Codex CLI')
            with log.open('w',encoding='utf-8') as f:
                if not IS_WINDOWS: os.chmod(log,0o600)
                proc=subprocess.run(codex_command('-a','never','exec','-s','workspace-write','resume','--skip-git-repo-check','--json',thread,'-'),input=prompt,text=True,encoding='utf-8',errors='replace',cwd=cwd,stdout=f,stderr=subprocess.STDOUT,timeout=7200)
            state='已完成' if proc.returncode==0 else '失败或未完成'
            detail='Codex 返回码：%s。请查看原对话及日志。'%proc.returncode
            if proc.returncode != 0:
                output=log.read_text(encoding='utf-8',errors='replace')
                if 'already has an active writer' in output:
                    detail='对话正被 Codex 或其他程序占用。请先完全退出占用程序，再重新安排。'
        except subprocess.TimeoutExpired:
            state='结果不确定'; detail='运行超时。请先查看原对话，再决定是否重新安排。'
        except Exception as e:
            state='失败或未完成'; detail=str(e)
        con.execute('UPDATE tasks SET status=?,details=? WHERE id=?',(state,detail,task)); con.commit()
    con.close()

def gui():
    import tkinter as tk
    from tkinter import ttk, messagebox
    root=tk.Tk(); root.title('ZzzCode 定时续接'); root.geometry('900x720')
    main=ttk.Frame(root,padding=16); main.pack(fill='both',expand=True)
    ttk.Label(main,text='ZzzCode 定时续接',font=('',20,'bold')).pack(anchor='w')
    ttk.Label(main,text='无需消耗额度即可保存任务。请选择本机对话；电脑需保持开机、登录并联网。').pack(anchor='w',pady=(3,12))
    row=ttk.Frame(main); row.pack(fill='x'); ttk.Label(row,text='项目 / 对话').pack(side='left')
    sel=ttk.Combobox(row,state='readonly'); sel.pack(side='left',fill='x',expand=True,padx=8)
    items=[]
    def refresh_threads():
        nonlocal items
        try:
            items=threads(); sel['values']=[(x.get('cwd','')+'  /  '+(x.get('name') or x.get('preview') or x['id'])[:80]) for x in items]
            if items: sel.current(0)
            else: messagebox.showinfo('没有找到对话','没有找到可恢复的本机 Codex 对话。')
        except Exception as e: messagebox.showerror('读取对话失败',str(e))
    ttk.Button(row,text='刷新对话',command=refresh_threads).pack(side='left')
    row2=ttk.Frame(main); row2.pack(fill='x',pady=10); ttk.Label(row2,text='执行时间（本机时间）').pack(side='left')
    when=ttk.Entry(row2,width=24); when.pack(side='left',padx=8); when.insert(0,(dt.datetime.now()+dt.timedelta(hours=1)).strftime('%Y-%m-%d %H:%M'))
    ttk.Label(main,text='要发送的指令').pack(anchor='w'); prompt=tk.Text(main,height=6,wrap='word'); prompt.pack(fill='x',pady=(4,8))
    ttk.Label(main,text='后台默认可修改项目文件、不询问命令审批；系统权限、网络限制及其他限制仍可能阻止执行。').pack(anchor='w')
    columns=('when','thread','status','details'); table=ttk.Treeview(main,columns=columns,show='headings',height=10)
    for col,label,width in [('when','时间',145),('thread','对话',190),('status','状态',100),('details','详情',370)]: table.heading(col,text=label); table.column(col,width=width)
    table.pack(fill='both',expand=True,pady=10)
    def refresh_tasks():
        table.delete(*table.get_children())
        with db() as con:
            for id,title,t,status,details in con.execute('SELECT id,title,run_at,status,details FROM tasks ORDER BY created_at DESC'):
                table.insert('','end',iid=id,values=(dt.datetime.fromtimestamp(t).strftime('%Y-%m-%d %H:%M'),title,status,details or ''))
    def create():
        try:
            i=sel.current()
            if i<0: raise ValueError('请选择对话')
            t=dt.datetime.strptime(when.get().strip(),'%Y-%m-%d %H:%M').timestamp()
            if t<=time.time(): raise ValueError('执行时间必须在未来')
            content=prompt.get('1.0','end-1c').strip()
            if not content: raise ValueError('请输入指令')
            x=items[i]; title=x.get('name') or x.get('preview') or x['id']
            install()
            with db() as con: con.execute('INSERT INTO tasks VALUES (?,?,?,?,?,?,?,?,?)',(str(uuid.uuid4()),x['id'],title[:200],x['cwd'],t,content,'等待中','',time.time()))
            prompt.delete('1.0','end'); refresh_tasks(); messagebox.showinfo('已安排','任务已保存，后台调度器已启动。请保持电脑开机、登录并联网。')
        except Exception as e: messagebox.showerror('无法创建任务',str(e))
    def cancel():
        selected=table.selection()
        if not selected: return
        with db() as con:
            cur=con.execute("UPDATE tasks SET status='已取消' WHERE id=? AND status='等待中'",(selected[0],))
            if not cur.rowcount: messagebox.showinfo('无法取消','只能取消等待中的任务；执行中的任务需到 Codex 中处理。')
        refresh_tasks()
    def reload_task():
        selected=table.selection()
        if not selected: return
        with db() as con:
            row=con.execute('SELECT thread_id,prompt FROM tasks WHERE id=?',(selected[0],)).fetchone()
        if not row: return
        for i,item in enumerate(items):
            if item['id']==row[0]: sel.current(i); break
        else:
            messagebox.showerror('找不到对话','请先刷新对话列表，再重试。'); return
        prompt.delete('1.0','end'); prompt.insert('1.0',row[1])
        when.delete(0,'end'); when.insert(0,(dt.datetime.now()+dt.timedelta(minutes=5)).strftime('%Y-%m-%d %H:%M'))
        messagebox.showinfo('已载入','已载入原指令，请检查时间后点击创建定时任务。')
    def openlog():
        selected=table.selection()
        if selected:
            path=DATA/(selected[0]+'.log')
            if path.exists():
                if IS_WINDOWS: os.startfile(str(path))
                else: subprocess.run(['open','-t',str(path)])
            else: messagebox.showinfo('日志','该任务尚无日志。')
    bar=ttk.Frame(main); bar.pack(side='bottom',fill='x',pady=(0, 8),before=tasks); ttk.Button(bar,text='创建定时任务',command=create).pack(side='left'); ttk.Button(bar,text='取消所选任务',command=cancel).pack(side='left',padx=8); ttk.Button(bar,text='查看日志',command=openlog).pack(side='left'); ttk.Button(bar,text='载入原指令',command=reload_task).pack(side='left',padx=8); ttk.Button(bar,text='刷新状态',command=refresh_tasks).pack(side='right')
    refresh_tasks(); root.after(100,refresh_threads); root.mainloop()

def mac_gui():
    import tkinter as tk
    from tkinter import ttk, messagebox
    root=tk.Tk()
    root.title('ZzzCode · 定时续接')
    root.geometry('940x760')
    root.minsize(760, 640)
    root.attributes('-alpha', 0.97)

    palettes = {
        # background, card, text, secondary, action, tint, border, selection, hover, signature
        '浅粉': ('#faf1f4','#fffbfc','#45343e','#795c69','#a74969','#f6e4eb','#e9d3dc','#efcfdd','#903b59','#a9637a'),
        '浅蓝': ('#eef5fb','#fafcff','#283e53','#526b81','#386a99','#dfedf9','#cbdfee','#c6dff5','#285780','#587b9c'),
        '浅灰': ('#f1f2f4','#fcfcfd','#30343c','#606674','#555f70','#e6e9ee','#d7dbe1','#d3dae5','#404958','#737b87'),
    }
    preference = DATA / 'theme.txt'
    try:
        initial = preference.read_text(encoding='utf-8').strip()
    except (OSError, UnicodeError):
        initial = ''
    theme = tk.StringVar(root, initial if initial in palettes else '浅粉')
    style=ttk.Style(root)
    style.theme_use('clam')

    def apply_theme(event=None):
        bg, card, ink, muted, accent, soft, edge, selected, deep, signature = palettes[theme.get()]
        root.configure(background=bg)
        style.configure('.', font=('PingFang SC', 12), foreground=ink, background=bg)
        style.configure('TFrame', background=bg)
        style.configure('TLabel', background=bg, foreground=ink)
        style.configure('Card.TFrame', background=card)
        style.configure('Card.TLabel', background=card, foreground=ink)
        style.configure('CardMuted.TLabel', background=card, foreground=muted, font=('PingFang SC', 11))
        style.configure('Section.TLabel', background=card, foreground=ink, font=('PingFang SC', 13, 'bold'))
        style.configure('Title.TLabel', foreground=ink, font=('PingFang SC', 24, 'bold'))
        style.configure('Muted.TLabel', foreground=muted, font=('PingFang SC', 11))
        style.configure('TButton', background=soft, foreground=muted, borderwidth=0, padding=(12, 8), font=('PingFang SC', 11))
        style.map('TButton', background=[('active', selected), ('pressed', selected)])
        style.configure('Primary.TButton', background=accent, foreground='#ffffff', borderwidth=0, padding=(17, 9), font=('PingFang SC', 12, 'bold'))
        style.map('Primary.TButton', background=[('active', deep), ('pressed', deep)], foreground=[('disabled', soft)])
        style.configure('TEntry', fieldbackground='#ffffff', foreground=ink, bordercolor=edge, lightcolor=edge, darkcolor=edge, padding=6)
        style.configure('TCombobox', fieldbackground='#ffffff', foreground=ink, bordercolor=edge, lightcolor=edge, darkcolor=edge, arrowcolor=accent, padding=6)
        style.map('TCombobox', fieldbackground=[('readonly', '#ffffff')], foreground=[('readonly', ink)], selectbackground=[('readonly', '#ffffff')], selectforeground=[('readonly', ink)])
        style.configure('Treeview', background=card, fieldbackground=card, foreground=ink, rowheight=32, borderwidth=0, font=('PingFang SC', 11))
        style.configure('Treeview.Heading', background=soft, foreground=muted, borderwidth=0, relief='flat', padding=(8, 8), font=('PingFang SC', 11, 'bold'))
        style.map('Treeview', background=[('selected', selected)], foreground=[('selected', ink)])
        style.map('Treeview.Heading', background=[('active', selected)])

        style.configure('Signature.TLabel', foreground=signature, font=('Helvetica Neue', 10))
        style.configure('Subtitle.TLabel', foreground=muted, font=('PingFang SC', 16))
        prompt.configure(foreground=ink, insertbackground=ink, highlightbackground=edge,
                         highlightcolor=accent, selectbackground=selected, selectforeground=ink)
        if event is not None:
            try:
                DATA.mkdir(parents=True, exist_ok=True, mode=0o700)
                preference.write_text(theme.get(), encoding='utf-8')
            except OSError as exc:
                messagebox.showwarning('主题仅本次生效', str(exc))

    main=ttk.Frame(root,padding=(28, 22, 28, 22)); main.pack(fill='both',expand=True)
    header=ttk.Frame(main); header.pack(fill='x',pady=(0, 17))
    ttk.Label(header,text='ZzzCode',style='Title.TLabel').pack(side='left')
    ttk.Label(header,text='  定时续接',style='Subtitle.TLabel').pack(side='left',anchor='s',pady=(0, 3))
    picker=ttk.Combobox(header, state='readonly', width=6, values=tuple(palettes), textvariable=theme)
    picker.pack(side='right')
    picker.bind('<<ComboboxSelected>>', apply_theme)
    ttk.Label(header,text='主题',style='Muted.TLabel').pack(side='right',padx=10)
    ttk.Label(main,text='我先睡了，剩下的交给你。',style='Muted.TLabel').pack(anchor='w',pady=(0, 14))
    form=ttk.Frame(main,style='Card.TFrame',padding=(20, 17, 20, 16)); form.pack(fill='x')
    ttk.Label(form,text='新建任务',style='Section.TLabel').pack(anchor='w',pady=(0, 12))
    row=ttk.Frame(form,style='Card.TFrame'); row.pack(fill='x')
    ttk.Label(row,text='项目 / 对话',style='Card.TLabel',width=10).pack(side='left')
    sel=ttk.Combobox(row,state='readonly'); sel.pack(side='left',fill='x',expand=True,padx=(4, 10))
    items=[]
    def refresh_threads():
        nonlocal items
        try:
            items=threads(); sel['values']=[(x.get('cwd','')+'  /  '+(x.get('name') or x.get('preview') or x['id'])[:80]) for x in items]
            if items: sel.current(0)
            else: messagebox.showinfo('没有找到对话','没有找到可恢复的本机 Codex 对话。')
        except Exception as e: messagebox.showerror('读取对话失败',str(e))
    ttk.Button(row,text='刷新对话',command=refresh_threads).pack(side='left')
    row2=ttk.Frame(form,style='Card.TFrame'); row2.pack(fill='x',pady=(12, 12))
    ttk.Label(row2,text='执行时间',style='Card.TLabel',width=10).pack(side='left')
    when=ttk.Entry(row2,width=24); when.pack(side='left',padx=(4, 10)); when.insert(0,(dt.datetime.now()+dt.timedelta(hours=1)).strftime('%Y-%m-%d %H:%M'))
    ttk.Label(row2,text='本机时间 · 年-月-日 时:分',style='CardMuted.TLabel').pack(side='left')
    ttk.Label(form,text='要发送的指令',style='Card.TLabel').pack(anchor='w',pady=(0, 6))
    prompt=tk.Text(form,height=4,wrap='word',font=('PingFang SC', 12),background='#ffffff',relief='flat',highlightthickness=1,padx=10,pady=8)
    prompt.pack(fill='x',pady=(0, 10))
    ttk.Label(form,text='后台可修改项目文件，命令无需逐次审批。',style='CardMuted.TLabel').pack(anchor='w')
    tasks=ttk.Frame(main,style='Card.TFrame',padding=(20, 16, 20, 12)); tasks.pack(fill='both',expand=True,pady=(16, 12))
    task_heading=ttk.Frame(tasks,style='Card.TFrame'); task_heading.pack(fill='x',pady=(0, 10))
    ttk.Label(task_heading,text='任务记录',style='Section.TLabel').pack(side='left')
    ttk.Label(task_heading,text='查看状态与执行结果',style='CardMuted.TLabel').pack(side='right')
    columns=('when','thread','status','details'); table=ttk.Treeview(tasks,columns=columns,show='headings',height=7)
    for col,label,width in [('when','时间',145),('thread','对话',190),('status','状态',100),('details','详情',370)]: table.heading(col,text=label); table.column(col,width=width)
    table.pack(fill='both',expand=True)
    def refresh_tasks():
        table.delete(*table.get_children())
        with db() as con:
            for id,title,t,status,details in con.execute('SELECT id,title,run_at,status,details FROM tasks ORDER BY created_at DESC'):
                table.insert('','end',iid=id,values=(dt.datetime.fromtimestamp(t).strftime('%Y-%m-%d %H:%M'),title,{'等待中':'等待中 · 先去休息','执行中':'执行中 · 正在忙','已完成':'已完成 · 早安','失败或未完成':'未完成 · 出了点状况'}.get(status,status),details or ''))
    def create():
        try:
            i=sel.current()
            if i<0: raise ValueError('请选择对话')
            t=dt.datetime.strptime(when.get().strip(),'%Y-%m-%d %H:%M').timestamp()
            if t<=time.time(): raise ValueError('执行时间必须在未来')
            content=prompt.get('1.0','end-1c').strip()
            if not content: raise ValueError('请输入指令')
            x=items[i]; title=x.get('name') or x.get('preview') or x['id']
            install()
            with db() as con: con.execute('INSERT INTO tasks VALUES (?,?,?,?,?,?,?,?,?)',(str(uuid.uuid4()),x['id'],title[:200],x['cwd'],t,content,'等待中','',time.time()))
            prompt.delete('1.0','end'); refresh_tasks(); messagebox.showinfo('已安排','任务已保存，后台调度器已启动。请保持电脑开机、登录并联网。')
        except Exception as e: messagebox.showerror('无法创建任务',str(e))
    def cancel():
        selected=table.selection()
        if not selected: return
        with db() as con:
            cur=con.execute("UPDATE tasks SET status='已取消' WHERE id=? AND status='等待中'",(selected[0],))
            if not cur.rowcount: messagebox.showinfo('无法取消','只能取消等待中的任务；执行中的任务需到 Codex 中处理。')
        refresh_tasks()
    def reload_task():
        selected=table.selection()
        if not selected: return
        with db() as con:
            row=con.execute('SELECT thread_id,prompt FROM tasks WHERE id=?',(selected[0],)).fetchone()
        if not row: return
        for i,item in enumerate(items):
            if item['id']==row[0]: sel.current(i); break
        else:
            messagebox.showerror('找不到对话','请先刷新对话列表，再重试。'); return
        prompt.delete('1.0','end'); prompt.insert('1.0',row[1])
        when.delete(0,'end'); when.insert(0,(dt.datetime.now()+dt.timedelta(minutes=5)).strftime('%Y-%m-%d %H:%M'))
        messagebox.showinfo('已载入','已载入原指令，请检查时间后点击创建定时任务。')
    def openlog():
        selected=table.selection()
        if selected:
            path=DATA/(selected[0]+'.log')
            if path.exists(): subprocess.run(['open','-t',str(path)])
            else: messagebox.showinfo('日志','该任务尚无日志。')
    bar=ttk.Frame(main); bar.pack(side='bottom',fill='x',pady=(0, 8),before=tasks); ttk.Button(bar,text='安排好，睡觉去',command=create,style='Primary.TButton').pack(side='left'); ttk.Button(bar,text='取消所选任务',command=cancel).pack(side='left',padx=8); ttk.Button(bar,text='查看日志',command=openlog).pack(side='left'); ttk.Button(bar,text='载入原指令',command=reload_task).pack(side='left',padx=8); ttk.Button(bar,text='刷新状态',command=refresh_tasks).pack(side='right')
    footer=ttk.Frame(main)
    footer.pack(side='bottom',fill='x',pady=(0, 2),before=bar)
    ttk.Label(footer,text='开源  ·  github.com/ht2740130747-cpu/ZzzCode  ·  Zoeyt1ng',style='Signature.TLabel').pack(side='right')
    ttk.Label(footer,text='请保持电脑开机、登录、联网并避免休眠。',style='Muted.TLabel').pack(side='left')
    apply_theme()
    refresh_tasks(); root.after(100,refresh_threads); root.mainloop()


if __name__=='__main__':
    if '--worker' in sys.argv: worker()
    else: gui() if IS_WINDOWS else mac_gui()
