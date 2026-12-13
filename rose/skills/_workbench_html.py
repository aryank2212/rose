"""The holo workbench page: a three.js scene with a cyan hologram look.

The page polls its state for commands (spin, zoom, explode, reset, wireframe)
and, when ``rev`` changes, loads the model: either the built-in sample or the
base64 text served by the companion page ``workbench_model``."""

from __future__ import annotations

from ..core.pages import POLL_SCRIPT

_HTML = r"""<!doctype html>
<html><head><meta charset="utf-8"><title>Rose workbench</title>
<style>
html,body{margin:0;height:100%;background:#03070c;overflow:hidden;font-family:system-ui,sans-serif;color:#7fe9ff}
#hud{position:fixed;left:18px;top:14px;font-size:12px;letter-spacing:.18em;text-transform:uppercase;opacity:.85;
 text-shadow:0 0 8px #35e0ff}
#hud b{font-size:15px;letter-spacing:.12em}
#msg{position:fixed;left:18px;bottom:14px;font-size:13px;opacity:.8}
canvas{display:block}
</style>
<script type="importmap">{"imports":{
 "three":"https://cdn.jsdelivr.net/npm/three@0.160.0/build/three.module.js",
 "three/addons/":"https://cdn.jsdelivr.net/npm/three@0.160.0/examples/jsm/"}}</script>
</head><body>
<div id="hud"><b>WORKBENCH</b><div id="info">waiting</div></div><div id="msg"></div>
__POLL__
<script>
setTimeout(function(){ if(!window.__wbReady){ document.getElementById('msg').textContent =
 "Couldn't load three.js from cdn.jsdelivr.net. Check the internet connection."; } }, 9000);
</script>
<script type="module">
import * as THREE from 'three';
import {OrbitControls} from 'three/addons/controls/OrbitControls.js';
import {STLLoader} from 'three/addons/loaders/STLLoader.js';
import {OBJLoader} from 'three/addons/loaders/OBJLoader.js';
import {GLTFLoader} from 'three/addons/loaders/GLTFLoader.js';
window.__wbReady = true;

const CYAN = 0x35e0ff;
const info = document.getElementById('info'), msg = document.getElementById('msg');
const renderer = new THREE.WebGLRenderer({antialias:true});
renderer.setPixelRatio(window.devicePixelRatio); renderer.setSize(innerWidth, innerHeight);
document.body.appendChild(renderer.domElement);
const scene = new THREE.Scene(); scene.background = new THREE.Color(0x03070c);
const camera = new THREE.PerspectiveCamera(45, innerWidth/innerHeight, 0.001, 10000);
const controls = new OrbitControls(camera, renderer.domElement); controls.enableDamping = true;
scene.add(new THREE.AmbientLight(0x88ccff, 0.7));
const sun = new THREE.DirectionalLight(0xffffff, 0.9); sun.position.set(3,5,4); scene.add(sun);
let grid = null;
const holder = new THREE.Group(); scene.add(holder);

let model = null, parts = [], size = 1, baseDist = 3;
let explodeNow = 0, explodeTarget = 0, spin = 0, zoomSeen = null, zoomGoal = null;
let lastRev = null, lastReset = null, wire = false, loading = false;

function holoMaterial(){
  return new THREE.MeshPhongMaterial({color:0x0b3a48, emissive:0x05202a, specular:0x66ffff, shininess:60,
    transparent:true, opacity:0.5, side:THREE.DoubleSide, depthWrite:false});
}
function skin(root){
  const meshes = [];
  root.traverse(o => { if (o.isMesh) meshes.push(o); });
  for (const m of meshes){
    if (!m.geometry.attributes.normal) m.geometry.computeVertexNormals();
    m.material = holoMaterial();
    const e = new THREE.LineSegments(new THREE.EdgesGeometry(m.geometry, 25),
      new THREE.LineBasicMaterial({color:CYAN, transparent:true, opacity:0.9}));
    e.userData.edges = true; m.add(e);
  }
  return meshes;
}
function applyWire(){
  for (const m of parts){
    m.material.wireframe = wire;
    m.material.opacity = wire ? 0.35 : 0.5;
    m.material.color.setHex(wire ? CYAN : 0x0b3a48);
    for (const c of m.children) if (c.userData.edges) c.visible = !wire;
  }
}

function sample(){
  const g = new THREE.Group();
  const add = (geo, x, y, z, rx, ry, rz) => { const m = new THREE.Mesh(geo); m.position.set(x||0,y||0,z||0);
    m.rotation.set(rx||0, ry||0, rz||0); g.add(m); return m; };
  add(new THREE.TorusGeometry(1.0, 0.08, 16, 96));
  add(new THREE.TorusGeometry(0.62, 0.045, 12, 64), 0, 0, 0.05);
  add(new THREE.CylinderGeometry(0.26, 0.26, 0.16, 40), 0, 0, 0.08, Math.PI/2);
  add(new THREE.CylinderGeometry(1.12, 1.12, 0.05, 72), 0, 0, -0.12, Math.PI/2);
  for (let i = 0; i < 10; i++){
    const a = i / 10 * Math.PI * 2;
    add(new THREE.BoxGeometry(0.13, 0.24, 0.16), Math.cos(a)*0.81, Math.sin(a)*0.81, 0.04, 0, 0, a);
  }
  add(new THREE.CylinderGeometry(0.75, 0.75, 0.1, 48), 0, 0, -0.32, Math.PI/2);
  for (let i = 0; i < 16; i++){
    const a = i / 16 * Math.PI * 2;
    add(new THREE.BoxGeometry(0.12, 0.16, 0.1), Math.cos(a)*0.82, Math.sin(a)*0.82, -0.32, 0, 0, a + Math.PI/2);
  }
  add(new THREE.CylinderGeometry(0.08, 0.08, 0.7, 16), 0, 0, -0.2, Math.PI/2);
  return g;
}

function prepare(root){
  if (model){ holder.remove(model); }
  holder.rotation.set(0,0,0); holder.updateMatrixWorld(true);
  model = root; holder.add(model);
  parts = skin(model);
  model.updateMatrixWorld(true);
  const box = new THREE.Box3().setFromObject(model);
  const center = box.getCenter(new THREE.Vector3());
  model.position.sub(center); model.updateMatrixWorld(true);
  const dims = box.getSize(new THREE.Vector3());
  size = Math.max(dims.length(), 1e-6);
  baseDist = size * 1.1;
  if (grid) scene.remove(grid);
  grid = new THREE.GridHelper(size * 3, 30, 0x0d5f73, 0x08262f); grid.position.y = -dims.y/2 - size*0.05; scene.add(grid);
  parts.forEach((m, i) => {
    const wc = new THREE.Box3().setFromObject(m).getCenter(new THREE.Vector3());
    let dir = wc.clone();
    const len = dir.length();
    if (len < size * 0.02){ dir.set(0, 0, (i % 2 ? -1 : 1)); } else { dir.normalize(); }
    const offset = dir.multiplyScalar(len * 0.9 + size * 0.18);
    const p0 = m.parent.worldToLocal(wc.clone());
    const p1 = m.parent.worldToLocal(wc.clone().add(offset));
    m.userData.base = m.position.clone();
    m.userData.out = p1.sub(p0);
  });
  applyWire();
  resetView();
  msg.textContent = parts.length > 1 ? parts.length + ' parts' : 'One solid piece';
}
function resetView(){
  controls.target.set(0,0,0);
  camera.position.set(baseDist*0.55, baseDist*0.4, baseDist);
  camera.near = size/1000; camera.far = size*100; camera.updateProjectionMatrix();
  holder.rotation.set(0,0,0); zoomGoal = (zoomSeen && zoomSeen !== 1) ? baseDist / zoomSeen : null; controls.update();
}

async function loadFile(s){
  const b64 = await (await fetch('/p/workbench_model' + location.search, {cache:'no-store'})).text();
  const buf = await (await fetch('data:application/octet-stream;base64,' + b64.trim())).arrayBuffer();
  if (s.format === 'stl'){
    const geo = new STLLoader().parse(buf);
    const g = new THREE.Group(); g.add(new THREE.Mesh(geo)); g.rotation.x = -Math.PI/2; return g;
  }
  if (s.format === 'obj') return new OBJLoader().parse(new TextDecoder().decode(buf));
  return await new Promise((ok, bad) => new GLTFLoader().parse(buf, '', g => ok(g.scene), bad));
}
async function load(s){
  loading = true; msg.textContent = 'Loading ' + (s.name || 'model') + '...';
  try { prepare(s.model === 'file' ? await loadFile(s) : sample()); }
  catch(e){ msg.textContent = "Couldn't read that model: " + (e && e.message ? e.message : e); }
  loading = false;
}

function apply(s){
  if (s.rev !== lastRev){ lastRev = s.rev; load(s); }
  spin = +s.spin || 0;
  explodeTarget = Math.max(0, Math.min(1, +s.explode || 0));
  const z = Math.max(0.2, Math.min(8, +s.zoom || 1));
  if (z !== zoomSeen){ zoomGoal = baseDist / z; zoomSeen = z; }
  if (!!s.wireframe !== wire){ wire = !!s.wireframe; applyWire(); }
  if (s.reset !== lastReset){ if (lastReset !== null) resetView(); lastReset = s.reset; }
  info.textContent = (s.name || '') + '  spin ' + Math.round(spin) + ' deg/s  zoom ' + z.toFixed(1) +
    'x  explode ' + Math.round(explodeTarget*100) + '%' + (wire ? '  wireframe' : '');
}
rosePoll('workbench', apply, 400);

const clock = new THREE.Clock();
function frame(){
  const dt = Math.min(clock.getDelta(), 0.1);
  holder.rotation.y += spin * Math.PI / 180 * dt;
  explodeNow += (explodeTarget - explodeNow) * Math.min(1, dt * 4);
  if (parts.length > 1) for (const m of parts){ m.position.copy(m.userData.base).addScaledVector(m.userData.out, explodeNow); }
  if (zoomGoal !== null){
    const v = camera.position.clone().sub(controls.target); const d = v.length();
    const nd = d + (zoomGoal - d) * Math.min(1, dt * 5);
    camera.position.copy(controls.target).add(v.setLength(nd));
    if (Math.abs(nd - zoomGoal) < baseDist * 0.002) zoomGoal = null;
  }
  controls.update(); renderer.render(scene, camera); requestAnimationFrame(frame);
}
frame();
addEventListener('resize', () => { camera.aspect = innerWidth/innerHeight; camera.updateProjectionMatrix();
  renderer.setSize(innerWidth, innerHeight); });
</script></body></html>
"""

WORKBENCH_HTML = _HTML.replace("__POLL__", POLL_SCRIPT)
