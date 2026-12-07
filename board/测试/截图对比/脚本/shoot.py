import os,tempfile
import subprocess,json,re,html,sys,os,concurrent.futures as cf
sys.path.insert(0,os.path.dirname(__file__)); import pngio
S=os.environ.get('SHOT_DIR') or os.path.join(tempfile.gettempdir(),'soloco-shots')  # 截图和中间文件目录，可用 SHOT_DIR 指定
CH='/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
SCS=sys.argv[1].split(',') if len(sys.argv)>1 else ['normal','empty','done','crowded']
WS=[int(x) for x in sys.argv[2].split(',')] if len(sys.argv)>2 else [1920,1440,1280,1024,768]
VS=['mixed','project']
MEAS='<script>setTimeout(function(){document.documentElement.setAttribute("data-h",Math.ceil(document.body.getBoundingClientRect().height));document.documentElement.setAttribute("data-sw",document.documentElement.scrollWidth)},3000)</script>'
os.makedirs(S+'/genv',exist_ok=True); os.makedirs(S+'/demov',exist_ok=True)
for sc in SCS:
  g=open(f'{S}/gen/{sc}.html',encoding='utf-8').read()
  for v in VS:
    open(f'{S}/genv/{sc}-{v}.html','w',encoding='utf-8').write(g.replace('<body data-view="mixed"',f'<body data-view="{v}"',1).replace('</body>',MEAS+'</body>'))
    for w in WS:
      d=open(f'{S}/demo/{sc}-{w}-{v}.html',encoding='utf-8').read()
      open(f'{S}/demov/{sc}-{w}-{v}.html','w',encoding='utf-8').write(d.replace('</head>',MEAS.replace('setTimeout','addEventListener("load",function(){setTimeout').replace('},3000)','},4000)})')+'</head>'))
def chrome(args,tag):
  ud=f'{S}/ud/{tag}'; os.makedirs(ud,exist_ok=True)
  return subprocess.run([CH,'--headless','--disable-gpu','--hide-scrollbars','--force-device-scale-factor=1','--no-first-run',f'--user-data-dir={ud}']+args,capture_output=True,text=True,timeout=120)
def measure(url,w,tag):
  r=chrome(['--virtual-time-budget=20000',f'--window-size={w},1000','--dump-dom',url],tag)
  m=re.search(r'data-h="(\d+)"',r.stdout); s=re.search(r'data-sw="(\d+)"',r.stdout)
  return int(m.group(1)) if m else None, int(s.group(1)) if s else None
def job(sc,w,v):
  tag=f'{sc}-{w}-{v}'
  dh,dsw=measure(f'http://localhost:8790/demov/{tag}.html',w+16,tag+'d')
  gh,gsw=measure(f'http://localhost:8790/genv/{sc}-{v}.html',w,tag+'g')
  H=max(dh,gh)
  chrome(['--virtual-time-budget=20000',f'--window-size={w+16},{H+16}',f'--screenshot={S}/shots/{tag}-demo.png',f'http://localhost:8790/demov/{tag}.html'],tag+'d')
  chrome(['--virtual-time-budget=5000',f'--window-size={w},{H}',f'--screenshot={S}/shots/{tag}-gen.png',f'http://localhost:8790/genv/{sc}-{v}.html'],tag+'g')
  return tag,dict(demo_h=dh,gen_h=gh,demo_sw=dsw-16 if dsw else None,gen_sw=gsw,H=H)
res={}
with cf.ThreadPoolExecutor(6) as ex:
  for tag,info in ex.map(lambda a:job(*a),[(sc,w,v) for sc in SCS for w in WS for v in VS]):
    res[tag]=info; print(tag,info,flush=True)
old=json.load(open(S+'/shots/meta.json')) if os.path.exists(S+'/shots/meta.json') else {}
old.update(res); json.dump(old,open(S+'/shots/meta.json','w'),indent=1)
