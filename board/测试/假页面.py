"""用 node 跑看板页面脚本的工具（B50）：最小的假 DOM，够页面脚本画三栏、点击、按 Esc、局部刷新。

只实现页面脚本用到的部分：元素树、属性、文字、复合选择器（标签 / #id / .类 / [属性] / [属性="值"] / [属性^=] / [属性$=]，
可用空格连后代）、closest / contains / matches、事件监听。没有排版：看得见的元素 getBoundingClientRect 都是左上角 10×10（位置不变，所以不会有移动动画，只有淡入），
“看得见”= 挂在 document 上且没有被 hidden 属性或按宽度隐藏的几个类名藏起来。本机没有 node 时测试跳过。
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import build  # noqa: E402

DOM_JS = r"""
var LOG={replace:[],anim:[],scrollInto:[],focus:[],fetch:[],copy:[]};
function Txt(v){this.nodeType=3;this.nodeName='#text';this.nodeValue=String(v);this.parentNode=null;}
Object.defineProperty(Txt.prototype,'textContent',{get:function(){return this.nodeValue;},set:function(v){this.nodeValue=String(v);}});
Object.defineProperty(Txt.prototype,'nextSibling',{get:function(){return sib(this,1);}});
function El(tag){this.nodeType=1;this.nodeName=this.tagName=String(tag).toUpperCase();this._a=[];this.childNodes=[];this.parentNode=null;
  this.style={};this._L={};this.scrollTop=0;this.scrollLeft=0;this.scrollWidth=0;this.clientWidth=0;this.offsetWidth=0;this.hidden=false;}
function sib(n,d){var p=n.parentNode;if(!p)return null;var i=p.childNodes.indexOf(n);return p.childNodes[i+d]||null;}
var P=El.prototype;
Object.defineProperty(P,'attributes',{get:function(){return this._a.map(function(x){return {name:x[0],value:x[1]};});}});
Object.defineProperty(P,'firstChild',{get:function(){return this.childNodes[0]||null;}});
Object.defineProperty(P,'nextSibling',{get:function(){return sib(this,1);}});
Object.defineProperty(P,'children',{get:function(){return this.childNodes.filter(function(c){return c.nodeType===1;});}});
Object.defineProperty(P,'id',{get:function(){return this.getAttribute('id')||'';}});
Object.defineProperty(P,'className',{get:function(){return this.getAttribute('class')||'';},set:function(v){this.setAttribute('class',v);}});
Object.defineProperty(P,'disabled',{get:function(){return this.hasAttribute('disabled');}});
Object.defineProperty(P,'textContent',{get:function(){return this.childNodes.map(function(c){return c.textContent;}).join('');},
  set:function(v){this.childNodes.forEach(function(c){c.parentNode=null;});this.childNodes=[];if(v!=='')this.appendChild(new Txt(v));}});
P.getAttribute=function(k){for(var i=0;i<this._a.length;i++)if(this._a[i][0]===k)return this._a[i][1];return null;};
P.hasAttribute=function(k){return this.getAttribute(k)!==null;};
P.setAttribute=function(k,v){v=String(v);for(var i=0;i<this._a.length;i++)if(this._a[i][0]===k){this._a[i][1]=v;return;}this._a.push([k,v]);};
P.removeAttribute=function(k){this._a=this._a.filter(function(x){return x[0]!==k;});};
P.appendChild=function(n){return this.insertBefore(n,null);};
P.insertBefore=function(n,ref){if(n.parentNode)n.parentNode.removeChild(n);var i=ref?this.childNodes.indexOf(ref):-1;
  if(i<0)this.childNodes.push(n);else this.childNodes.splice(i,0,n);n.parentNode=this;return n;};
P.removeChild=function(n){var i=this.childNodes.indexOf(n);if(i>=0)this.childNodes.splice(i,1);n.parentNode=null;return n;};
P.replaceChild=function(n,o){this.insertBefore(n,o);this.removeChild(o);return o;};
P.contains=function(n){for(;n;n=n.parentNode)if(n===this)return true;return false;};
var cls=function(e){return (e.getAttribute('class')||'').split(/\s+/).filter(Boolean);};
P.classList=null;
Object.defineProperty(P,'classList',{get:function(){var e=this;return {contains:function(c){return cls(e).indexOf(c)>=0;},
  add:function(c){if(cls(e).indexOf(c)<0)e.setAttribute('class',cls(e).concat([c]).join(' '));},
  remove:function(c){e.setAttribute('class',cls(e).filter(function(x){return x!==c;}).join(' '));},
  toggle:function(c,on){if(on===undefined)on=cls(e).indexOf(c)<0;if(on)this.add(c);else this.remove(c);return on;}};}});
function parse(sel){return sel.trim().split(/\s+/).map(function(part){var q={tag:null,id:null,cls:[],at:[]},m,re=/([#.]?)([\w-]+)|\[([\w-]+)(?:([\^$]?=)"([^"]*)")?\]|(:[\w-]+)/g;
  while((m=re.exec(part))){if(m[2]){if(m[1]==='#')q.id=m[2];else if(m[1]==='.')q.cls.push(m[2]);else q.tag=m[2].toUpperCase();}
    else if(m[3])q.at.push([m[3],m[4],m[5]]);}return q;});}
function one(e,q){if(e.nodeType!==1)return false;if(q.tag&&e.nodeName!==q.tag)return false;if(q.id&&e.getAttribute('id')!==q.id)return false;
  var c=cls(e);for(var i=0;i<q.cls.length;i++)if(c.indexOf(q.cls[i])<0)return false;
  for(i=0;i<q.at.length;i++){var a=q.at[i],v=e.getAttribute(a[0]);if(v===null)return false;
    if(a[1]==='='&&v!==a[2])return false;if(a[1]==='^='&&v.indexOf(a[2])!==0)return false;if(a[1]==='$='&&v.slice(-a[2].length)!==a[2])return false;}
  return true;}
function match(e,qs,root){if(!one(e,qs[qs.length-1]))return false;var k=qs.length-2;
  for(var p=e.parentNode;k>=0&&p&&p!==root;p=p.parentNode)if(one(p,qs[k]))k--;return k<0;}
P.matches=function(s){if(s===':focus-visible')return FOCUS_VISIBLE;return match(this,parse(s),null);};
P.querySelectorAll=function(s){var qs=parse(s),out=[],root=this;(function walk(n){n.childNodes.forEach(function(c){if(c.nodeType===1){if(match(c,qs,null))out.push(c);walk(c);}});})(this);return out;};
P.querySelector=function(s){return this.querySelectorAll(s)[0]||null;};
P.closest=function(s){var qs=parse(s);for(var e=this;e&&e.nodeType===1;e=e.parentNode)if(match(e,qs,null))return e;return null;};
P.addEventListener=function(t,f){(this._L[t]=this._L[t]||[]).push(f);};
P.removeEventListener=function(){};
P.getBoundingClientRect=function(){var z=this.getClientRects().length?10:0;return {left:0,top:0,right:z,bottom:z,width:z,height:z};};
// “看得见”：挂在 document 上；没有被隐藏（hidden 属性，或窄屏 / 宽屏下按样式表隐藏的几个类）
function hiddenByCss(e){var c=cls(e);if(e.hasAttribute('hidden'))return true;
  if(WIDTH<900&&c.indexOf('col')>=0&&c.indexOf('e')>=0)return true;
  if(WIDTH>=900&&c.indexOf('ntop')>=0)return true;if(WIDTH<1200&&c.indexOf('side')>=0)return true;if((WIDTH>=1200||WIDTH<900)&&c.indexOf('rail')>=0)return true;
  return false;}
P.getClientRects=function(){for(var e=this;e;e=e.parentNode){if(e===document.documentElement)return [1];if(e.nodeType===1&&hiddenByCss(e))return [];}return [];};
P.focus=function(o){document.activeElement=this;LOG.focus.push({k:this.getAttribute('data-k')||this.getAttribute('class'),ps:!!(o&&o.preventScroll)});};
P.blur=function(){if(document.activeElement===this)document.activeElement=document.body;};
P.scrollIntoView=function(o){LOG.scrollInto.push(this.getAttribute('data-k')||this.getAttribute('class'));};
P.scrollTo=function(o){if(o&&typeof o.top==='number')this.scrollTop=o.top;if(o&&typeof o.left==='number')this.scrollLeft=o.left;};
P.animate=function(kf,o){LOG.anim.push({k:this.getAttribute('data-k')||this.getAttribute('data-num')||this.getAttribute('class'),kf:kf,d:o.duration});return {};};
var html=new El('html'),body=new El('body');html.appendChild(body);
var LD={};
var document={nodeType:9,documentElement:html,body:body,activeElement:body,hidden:false,readyState:'complete',
  createElement:function(t){return new El(t);},createElementNS:function(ns,t){return new El(t);},createTextNode:function(v){return new Txt(v);},
  getElementById:function(id){return html.querySelector('#'+id);},querySelector:function(s){return html.querySelector(s);},
  querySelectorAll:function(s){return html.querySelectorAll(s);},addEventListener:function(t,f){(LD[t]=LD[t]||[]).push(f);}};
var LW={};
function mm(q){var m=q.match(/max-width:(\d+)/),r={matches:false,addEventListener:function(t,f){(r._L=r._L||[]).push(f);}};
  if(m)r.matches=WIDTH<=+m[1];if(q.indexOf('reduced-motion')>=0)r.matches=REDUCE;MQ.push([q,r]);return r;}
var MQ=[];
var window={matchMedia:mm,addEventListener:function(t,f){(LW[t]=LW[t]||[]).push(f);},scrollX:0,scrollY:0,pageYOffset:0,
  scrollTo:function(x,y){if(typeof x==='object')this.scrollY=x.top;else this.scrollY=y;}};
var location={pathname:'/',search:SEARCH,hash:''};
var history={state:null,replaceState:function(s,t,u){LOG.replace.push(u);var i=u.indexOf('?');location.search=i>=0?u.slice(i).split('#')[0]:'';}};
var STORE=STORE0||{};
// NOSTORE：模拟 localStorage 用不了（隐私模式等），读写都抛错
var localStorage={getItem:function(k){if(NOSTORE)throw new Error('denied');return k in STORE?STORE[k]:null;},setItem:function(k,v){if(NOSTORE)throw new Error('denied');STORE[k]=String(v);}};
var navigator={clipboard:{writeText:function(t){LOG.copy.push(t);return Promise.resolve();}}};
function requestAnimationFrame(f){f();return 1;}
var FETCH={};
function fetch(u){LOG.fetch.push(u);var key=Object.keys(FETCH).filter(function(k){return u.indexOf(k)===0;})[0];var v=key?FETCH[key]:undefined;
  if(typeof v==='function')v=v(u);
  if(v===undefined)return Promise.reject(new Error('offline'));
  if(v===404)return Promise.resolve({ok:false,status:404});
  return Promise.resolve({ok:true,status:200,json:function(){return Promise.resolve(JSON.parse(JSON.stringify(v)));},text:function(){return Promise.resolve(String(v));}});}
var app=new El('div');app.setAttribute('id','app');app.setAttribute('class','app');body.appendChild(app);
var data=new El('script');data.setAttribute('id','board-data');data.textContent=JSON.stringify(DATA);body.appendChild(data);
// 工具
function tick(ms){return new Promise(function(r){setTimeout(r,ms||0);});}
function $(s){return app.querySelector(s);}
function $$(s){return app.querySelectorAll(s);}
function txt(e){return e?e.textContent:null;}
function click(e,o){o=o||{};var ev={target:e,button:o.button||0,metaKey:!!o.meta,ctrlKey:!!o.ctrl,shiftKey:!!o.shift,altKey:!!o.alt,defaultPrevented:false,
  preventDefault:function(){this.defaultPrevented=true;}};(LD.click||[]).forEach(function(f){f(ev);});return ev;}
function key(k){var ev={key:k,defaultPrevented:false,preventDefault:function(){this.defaultPrevented=true;}};(LD.keydown||[]).forEach(function(f){f(ev);});return ev;}
function byText(sel,t){return $$(sel).filter(function(e){return e.textContent.indexOf(t)>=0;})[0]||null;}
// 别的标签页改了 localStorage：先改 STORE 再发 storage 事件
function storageEvent(k,v){if(v===null)delete STORE[k];else STORE[k]=String(v);(LW.storage||[]).forEach(function(f){f({key:k,newValue:v});});}
function setWidth(w){WIDTH=w;MQ.forEach(function(x){var m=x[0].match(/max-width:(\d+)/);if(m){var v=WIDTH<=+m[1];if(v!==x[1].matches){x[1].matches=v;(x[1]._L||[]).forEach(function(f){f();});}}});}
"""


def node_or_skip(test: unittest.TestCase) -> str:
    node = shutil.which("node")
    if not node:
        test.skipTest("本机没有 node，跳过页面脚本测试")
    return node


def page_script() -> str:
    html = build.page_html("{}")
    return html.split('<script type="application/json" id="board-data">{}</script><script>', 1)[1].split("</script></body>", 1)[0]


def run_page(test: unittest.TestCase, data: dict, steps: str, *, width: int = 1440, search: str = "", store: dict | None = None,
             reduce: bool = False, fetch: dict | None = None, focus_visible: bool = True, no_storage: bool = False):
    """data = build.board_model(...) 的结果；steps = 页面脚本跑完后执行的 async 代码，最后 return 一个可 JSON 的值。"""
    node = node_or_skip(test)
    code = (f"var WIDTH={width},REDUCE={json.dumps(reduce)},SEARCH={json.dumps(search)},STORE0={json.dumps(store or {})},"
            f"DATA={json.dumps(data, ensure_ascii=False)},FOCUS_VISIBLE={json.dumps(focus_visible)},NOSTORE={json.dumps(no_storage)};" + DOM_JS
            + f"FETCH={json.dumps(fetch or {}, ensure_ascii=False)};"
            + page_script()
            + "\n;(async function(){try{var R=await (async function(){" + steps + "})();"
              "process.stdout.write(JSON.stringify({r:R===undefined?null:R,log:LOG,store:STORE}),function(){process.exit(0);});}"
              "catch(e){process.stderr.write(String(e&&e.stack||e));process.exit(3);}})();")
    r = subprocess.run([node, "-e", code], capture_output=True, text=True, timeout=60)
    test.assertEqual(r.returncode, 0, r.stderr[-3000:])
    return json.loads(r.stdout)
