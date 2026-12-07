import os,tempfile
import sys,os,json
sys.path.insert(0,os.path.dirname(__file__)); import pngio
S=os.environ.get('SHOT_DIR') or os.path.join(tempfile.gettempdir(),'soloco-shots')  # 截图和中间文件目录，可用 SHOT_DIR 指定
meta=json.load(open(S+'/shots/meta.json'))
tags=sys.argv[1:] or sorted(meta)
os.makedirs(S+'/cmp',exist_ok=True)
summary={}
for tag in tags:
  w=int(tag.split('-')[1]); H=meta[tag]['H']
  d=pngio.read(f'{S}/shots/{tag}-demo.png'); g=pngio.read(f'{S}/shots/{tag}-gen.png')
  dc=pngio.crop(d,8,8,w,H); gc=pngio.crop(g,0,0,w,H)
  a=dc[2]; b=gc[2]; n=0; diff=bytearray(len(a)); rows=set()
  for i in range(0,len(a),3):
    if abs(a[i]-b[i])>24 or abs(a[i+1]-b[i+1])>24 or abs(a[i+2]-b[i+2])>24:
      n+=1; diff[i]=255; rows.add((i//3)//w)
    else:
      v=(a[i]+a[i+1]+a[i+2])//3; v=200+v*55//255; diff[i]=diff[i+1]=diff[i+2]=v
  # bands of differing rows
  rs=sorted(rows); bands=[]
  for r in rs:
    if bands and r<=bands[-1][1]+3: bands[-1][1]=r
    else: bands.append([r,r])
  summary[tag]={'diff_px':n,'pct':round(100*n/(w*H),4),'bands':bands[:12]}
  print(tag,summary[tag],flush=True)
  if '--img' in os.environ.get('CMPIMG','--img'):
    gap=b'\xff'*(3*8)
    rowsout=b''.join(a[y*w*3:(y+1)*w*3]+gap+b[y*w*3:(y+1)*w*3]+gap+bytes(diff[y*w*3:(y+1)*w*3]) for y in range(H))
    pngio.write(f'{S}/cmp/{tag}.png',w*3+16,H,rowsout)
old=json.load(open(S+'/cmp/summary.json')) if os.path.exists(S+'/cmp/summary.json') else {}
old.update(summary); json.dump(old,open(S+'/cmp/summary.json','w'),indent=1)
