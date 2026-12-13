"""HTML of the orbit simulator page (three.js from cdn.jsdelivr.net)."""

from __future__ import annotations

_HTML = r"""<!doctype html>
<html><head><meta charset="utf-8"><title>Orbit simulator</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
 html,body{margin:0;height:100%;background:#000;color:#dde;font:14px system-ui,sans-serif;overflow:hidden}
 #hud{position:fixed;left:12px;top:10px;z-index:2;background:rgba(10,12,30,.6);padding:8px 12px;border-radius:8px}
 #hud b{color:#fff} button{background:#223;color:#dde;border:1px solid #446;border-radius:6px;padding:3px 8px;cursor:pointer}
 .lbl{position:fixed;z-index:1;color:#cfe;font-size:12px;pointer-events:none;transform:translate(6px,-14px);
      text-shadow:0 0 3px #000}
 .lbl.focus{color:#ffd76a;font-weight:bold}
</style></head><body>
<div id="hud"><div><b id="date">...</b></div><div id="speed"></div>
<div style="margin-top:4px"><button id="scale">Scale: log</button></div></div>
<div id="labels"></div>
__POLL__
<script type="importmap">
{"imports":{"three":"https://cdn.jsdelivr.net/npm/three@0.160.0/build/three.module.js",
"three/addons/":"https://cdn.jsdelivr.net/npm/three@0.160.0/examples/jsm/"}}
</script>
<script type="module">
import * as THREE from 'three';
import {OrbitControls} from 'three/addons/controls/OrbitControls.js';
const EL = __ELEMENTS__;
const COLORS = {Mercury:0xb5b5b5,Venus:0xe8cda2,Earth:0x4f8ff7,Mars:0xd5643a,Jupiter:0xd9b38c,
                Saturn:0xe3d29b,Uranus:0x9fe3e8,Neptune:0x4a6cf7};
const SIZES = {Mercury:.35,Venus:.6,Earth:.62,Mars:.45,Jupiter:1.5,Saturn:1.3,Uranus:.9,Neptune:.9};
const D2R = Math.PI/180;
let logScale = true;
// Same JPL approximation as rose/skills/orbits.py planet_position.
function kepler(M,e){let E=M+e*Math.sin(M);for(let i=0;i<30;i++){const d=(E-e*Math.sin(E)-M)/(1-e*Math.cos(E));E-=d;if(Math.abs(d)<1e-12)break;}return E;}
function elements(name,jd){const [b,r]=EL[name];const T=(jd-2451545)/36525;return b.map((v,i)=>v+r[i]*T);}
function posFromE(el,E){const [a,e,I,L,w,N]=el;const o=(w-N)*D2R,n=N*D2R,inc=I*D2R;
 const xp=a*(Math.cos(E)-e),yp=a*Math.sqrt(1-e*e)*Math.sin(E);
 const co=Math.cos(o),so=Math.sin(o),cn=Math.cos(n),sn=Math.sin(n),ci=Math.cos(inc),si=Math.sin(inc);
 return [(co*cn-so*sn*ci)*xp+(-so*cn-co*sn*ci)*yp,(co*sn+so*cn*ci)*xp+(-so*sn+co*cn*ci)*yp,so*si*xp+co*si*yp];}
function position(name,jd){const el=elements(name,jd);let M=((el[3]-el[4]+180)%360+360)%360-180;
 return posFromE(el,kepler(M*D2R,el[1]));}
function scaleR(r){return logScale?12*Math.log(1+r/0.3):2*r;}
function toScene(p){const r=Math.hypot(p[0],p[1],p[2]);if(r===0)return new THREE.Vector3();const k=scaleR(r)/r;
 return new THREE.Vector3(p[0]*k,p[2]*k,-p[1]*k);} // ecliptic north is up (y)

const renderer=new THREE.WebGLRenderer({antialias:true});renderer.setSize(innerWidth,innerHeight);
renderer.setPixelRatio(devicePixelRatio);document.body.appendChild(renderer.domElement);
const scene=new THREE.Scene();const camera=new THREE.PerspectiveCamera(55,innerWidth/innerHeight,.05,5000);
camera.position.set(0,45,70);const controls=new OrbitControls(camera,renderer.domElement);controls.enableDamping=true;
addEventListener('resize',()=>{camera.aspect=innerWidth/innerHeight;camera.updateProjectionMatrix();renderer.setSize(innerWidth,innerHeight);});
// starfield
{const g=new THREE.BufferGeometry();const n=4000,a=new Float32Array(n*3);
 for(let i=0;i<n;i++){const u=Math.random()*2-1,t=Math.random()*Math.PI*2,s=Math.sqrt(1-u*u),R=1200+Math.random()*800;
  a[i*3]=R*s*Math.cos(t);a[i*3+1]=R*u;a[i*3+2]=R*s*Math.sin(t);}
 g.setAttribute('position',new THREE.BufferAttribute(a,3));
 scene.add(new THREE.Points(g,new THREE.PointsMaterial({color:0xffffff,size:1.6,sizeAttenuation:false})));}
scene.add(new THREE.AmbientLight(0xffffff,.25));scene.add(new THREE.PointLight(0xffffff,3,0,0));
const sun=new THREE.Mesh(new THREE.SphereGeometry(1.6,32,16),new THREE.MeshBasicMaterial({color:0xffcc33}));scene.add(sun);
const bodies={},lines={},labels={};
function label(name){const d=document.createElement('div');d.className='lbl';d.textContent=name;document.getElementById('labels').appendChild(d);return d;}
labels.Sun=label('Sun');
for(const name of Object.keys(EL)){const m=new THREE.Mesh(new THREE.SphereGeometry(SIZES[name],24,12),
 new THREE.MeshStandardMaterial({color:COLORS[name],roughness:.8}));scene.add(m);bodies[name]=m;
 if(name==='Saturn'){const ring=new THREE.Mesh(new THREE.RingGeometry(1.7,2.6,48),new THREE.MeshBasicMaterial({color:0xcbb98a,side:THREE.DoubleSide,transparent:true,opacity:.6}));ring.rotation.x=Math.PI/2.4;m.add(ring);}
 labels[name]=label(name);}
function buildOrbits(jd){for(const name of Object.keys(EL)){if(lines[name])scene.remove(lines[name]);
 const el=elements(name,jd);const pts=[];for(let i=0;i<=256;i++){pts.push(toScene(posFromE(el,i/256*2*Math.PI)));}
 lines[name]=new THREE.Line(new THREE.BufferGeometry().setFromPoints(pts),new THREE.LineBasicMaterial({color:COLORS[name],transparent:true,opacity:.35}));
 scene.add(lines[name]);}}
let state={jd:2451545,set_at:Date.now()/1000,speed_days_per_sec:1,focus:'Sun'},orbitsJd=null;
document.getElementById('scale').onclick=()=>{logScale=!logScale;document.getElementById('scale').textContent='Scale: '+(logScale?'log':'linear');orbitsJd=null;};
rosePoll('orbits',s=>{state=s;},1000);
function simJd(){return state.jd+(Date.now()/1000-state.set_at)*state.speed_days_per_sec;}
const target=new THREE.Vector3();
function frame(){requestAnimationFrame(frame);const jd=simJd();
 if(orbitsJd===null||Math.abs(jd-orbitsJd)>3650){buildOrbits(jd);orbitsJd=jd;}
 for(const name of Object.keys(EL)){bodies[name].position.copy(toScene(position(name,jd)));}
 const f=state.focus&&bodies[state.focus]?bodies[state.focus].position:new THREE.Vector3();
 const before=target.clone();target.lerp(f,0.08);camera.position.add(target.clone().sub(before));controls.target.copy(target);
 controls.update();renderer.render(scene,camera);
 const all=Object.assign({Sun:sun},bodies);
 for(const [name,obj] of Object.entries(all)){const v=obj.position.clone().project(camera);const d=labels[name];
  if(v.z>1){d.style.display='none';continue;}d.style.display='block';
  d.style.left=((v.x+1)/2*innerWidth)+'px';d.style.top=((1-v.y)/2*innerHeight)+'px';
  d.className='lbl'+(name===state.focus?' focus':'');}
 const dt=new Date((jd-2440587.5)*86400000);
 document.getElementById('date').textContent=isNaN(dt)?'':dt.toUTCString().replace('GMT','UTC');
 const sp=state.speed_days_per_sec;document.getElementById('speed').textContent=
  sp===0?'Paused':(Math.abs(sp)>=365?(sp/365.25).toFixed(1)+' years / second':sp+' days / second');}
frame();
</script></body></html>"""


def page_html(elements_json: str, poll_script: str) -> str:
    return _HTML.replace("__ELEMENTS__", elements_json).replace("__POLL__", poll_script)
