"""HTML of the polar sky map page. Points arrive in state already placed by
satellites.azel_to_xy (centre 0,0, rim at radius 1, north up, east left)."""

SKYMAP_HTML = r"""<!doctype html>
<html><head><meta charset="utf-8"><title>Sky map</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
 html,body{margin:0;background:#05070f;color:#cde;font:14px system-ui,sans-serif}
 #wrap{max-width:720px;margin:0 auto;padding:10px}
 svg{width:100%;height:auto;display:block}
 .ring{fill:none;stroke:#2a3655;stroke-width:.004}
 .rim{fill:#0b1226;stroke:#4a5b88;stroke-width:.006}
 .card{fill:#9ab;font-size:.06px;text-anchor:middle;dominant-baseline:middle}
 .el{fill:#567;font-size:.035px}
 .sat{fill:#7fa8ff}.sat.vis{fill:#fff}.sat.notable{fill:#ffd76a}
 .name{fill:#dde;font-size:.04px}
 #info{opacity:.8;margin-top:6px}
</style></head><body><div id="wrap">
<svg id="sky" viewBox="-1.15 -1.15 2.3 2.3" xmlns="http://www.w3.org/2000/svg"></svg>
<div id="info"></div></div>
__POLL__
<script>
const NS='http://www.w3.org/2000/svg';
function el(tag,attrs,text){const e=document.createElementNS(NS,tag);for(const k in attrs)e.setAttribute(k,attrs[k]);if(text)e.textContent=text;return e;}
function draw(s){const svg=document.getElementById('sky');svg.innerHTML='';
 svg.appendChild(el('circle',{cx:0,cy:0,r:1,class:'rim'}));
 for(const a of [30,60]){svg.appendChild(el('circle',{cx:0,cy:0,r:(90-a)/90,class:'ring'}));
  svg.appendChild(el('text',{x:0.01,y:-(90-a)/90-0.01,class:'el'},a+'°'));}
 svg.appendChild(el('line',{x1:-1,y1:0,x2:1,y2:0,class:'ring'}));svg.appendChild(el('line',{x1:0,y1:-1,x2:0,y2:1,class:'ring'}));
 for(const [t,x,y] of [['N',0,-1.08],['S',0,1.08],['E',-1.08,0],['W',1.08,0]])svg.appendChild(el('text',{x:x,y:y,class:'card'},t));
 for(const p of (s.points||[])){const c=el('circle',{cx:p.x,cy:p.y,r:p.notable?0.028:0.017,
   class:'sat'+(p.visible?' vis':'')+(p.notable?' notable':'')});
  c.appendChild(el('title',{},p.name+' — az '+p.az+'°, el '+p.el+'°'));svg.appendChild(c);
  if(p.notable||p.visible)svg.appendChild(el('text',{x:p.x+0.035,y:p.y+0.012,class:'name'},p.name));}
 const n=(s.points||[]).length;
 document.getElementById('info').textContent=(s.place?'Sky over '+s.place+'. ':'')+n+' satellite'+(n===1?'':'s')+
  ' up. '+(s.updated?'Updated '+new Date(s.updated).toLocaleTimeString()+'. ':'')+(s.note||'')+
  ' White dots you can see by eye; gold ones are notable.';}
rosePoll('skymap',draw,5000);
</script></body></html>"""
