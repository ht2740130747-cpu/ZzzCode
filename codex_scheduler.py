#!/usr/bin/env python3
import datetime as dt, json, os, pathlib, plistlib, shutil, sqlite3, subprocess, sys, tempfile, time, uuid

ROOT = pathlib.Path(__file__).resolve().parent
DATA = pathlib.Path.home() / 'Library/Application Support/Codex Scheduler'
DB = DATA / 'tasks.sqlite3'
LABEL = 'local.codex.thread-scheduler'
PLIST = pathlib.Path.home() / 'Library/LaunchAgents' / (LABEL + '.plist')
DEFAULT_CODEX = '/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex'
CODEX = os.environ.get('CODEX_SCHEDULER_CLI') or (DEFAULT_CODEX if pathlib.Path(DEFAULT_CODEX).exists() else shutil.which('codex'))

def db():
    DATA.mkdir(parents=True, exist_ok=True, mode=0o700)
    con = sqlite3.connect(DB, timeout=10)
    con.execute('PRAGMA busy_timeout=10000')
    con.execute('CREATE TABLE IF NOT EXISTS tasks (id TEXT PRIMARY KEY, thread_id TEXT, title TEXT, cwd TEXT, run_at REAL, prompt TEXT, status TEXT, details TEXT, created_at REAL)')
    con.commit()
    os.chmod(DB, 0o600)
    return con

def threads():
    if not CODEX: raise RuntimeError('找不到 Codex CLI，请确认已安装 ChatGPT 桌面应用。')
    p = subprocess.Popen([CODEX, 'app-server'], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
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
    DATA.mkdir(parents=True,exist_ok=True,mode=0o700); PLIST.parent.mkdir(parents=True,exist_ok=True)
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
                os.chmod(log,0o600)
                proc=subprocess.run([CODEX,'-a','never','exec','-s','workspace-write','resume','--skip-git-repo-check','--json',thread,'-'],input=prompt,text=True,cwd=cwd,stdout=f,stderr=subprocess.STDOUT,timeout=7200)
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
    root=tk.Tk(); root.title('Codex 定时续接'); root.geometry('900x720')
    main=ttk.Frame(root,padding=16); main.pack(fill='both',expand=True)
    ttk.Label(main,text='Codex 定时续接',font=('',20,'bold')).pack(anchor='w')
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
            if path.exists(): subprocess.run(['open','-t',str(path)])
            else: messagebox.showinfo('日志','该任务尚无日志。')
    bar=ttk.Frame(main); bar.pack(fill='x'); ttk.Button(bar,text='创建定时任务',command=create).pack(side='left'); ttk.Button(bar,text='取消所选任务',command=cancel).pack(side='left',padx=8); ttk.Button(bar,text='查看日志',command=openlog).pack(side='left'); ttk.Button(bar,text='载入原指令',command=reload_task).pack(side='left',padx=8); ttk.Button(bar,text='刷新状态',command=refresh_tasks).pack(side='right')
    refresh_tasks(); root.after(100,refresh_threads); root.mainloop()

if __name__=='__main__':
    if '--worker' in sys.argv: worker()
    else: gui()
