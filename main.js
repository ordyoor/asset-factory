/**
 * Free 3D Asset Factory — Prototype 01 viewer.
 *
 * Loads the GLB produced by blender/create_character.py and shows it with orbit
 * controls and animation playback. three.js r187 is vendored under ./vendor, so
 * the page needs no network access, no CDN and no build step.
 *
 * This file sits next to index.html at the repository root, which is the site
 * root the host publishes: index.html, main.js, vendor/ and assets/.
 *
 * The model path is resolved, in order:
 *   1. ?model=<path> query parameter
 *   2. window.ASSET_FACTORY_MODEL, if the host page sets it
 *   3. ./assets/character.glb   (the build output, committed or published)
 */

import * as THREE from './vendor/three.module.js';
import { GLTFLoader } from './vendor/addons/loaders/GLTFLoader.js';
import { OrbitControls } from './vendor/addons/controls/OrbitControls.js';

const MODEL_CANDIDATES = [
  new URLSearchParams(location.search).get('model'),
  window.ASSET_FACTORY_MODEL,
  './assets/character.glb',
].filter(Boolean);

const ui = {
  stage: document.getElementById('stage'),
  status: document.getElementById('status'),
  error: document.getElementById('error'),
  badge: document.getElementById('api-badge'),
  anim: document.getElementById('btn-anim'),
  skeleton: document.getElementById('btn-skeleton'),
  reset: document.getElementById('btn-reset'),
  verts: document.getElementById('fact-verts'),
  tris: document.getElementById('fact-tris'),
  joints: document.getElementById('fact-joints'),
  clips: document.getElementById('fact-clips'),
  size: document.getElementById('fact-size'),
};

function setStatus(text, kind = '') {
  ui.status.textContent = text;
  ui.status.className = 'status' + (kind ? ` is-${kind}` : '');
}

function fail(message) {
  ui.error.textContent = message;
  ui.error.classList.add('visible');
  setStatus('Failed to load the model', 'error');
  console.error('[asset-factory]', message);
}

/* ---------------------------------------------------------------- renderer */

let renderer;
try {
  // Explicitly request WebGL2: this prototype targets WebGL2 only.
  const canvas = document.createElement('canvas');
  const gl = canvas.getContext('webgl2', { antialias: true, alpha: false });
  if (!gl) {
    throw new Error('WebGL2 is not available in this browser.');
  }
  renderer = new THREE.WebGLRenderer({ canvas, context: gl, antialias: true });
} catch (error) {
  fail(
    `Could not start WebGL2: ${error.message}\n` +
    'On iOS 15+ Safari, check Settings → Safari → Advanced → WebGL is not disabled.'
  );
  throw error;
}

renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
renderer.setSize(window.innerWidth, window.innerHeight);
renderer.outputColorSpace = THREE.SRGBColorSpace;
renderer.toneMapping = THREE.ACESFilmicToneMapping;
renderer.toneMappingExposure = 1.05;
renderer.shadowMap.enabled = false;
ui.stage.appendChild(renderer.domElement);
ui.badge.textContent = 'WebGL2';

/* ------------------------------------------------------------------- scene */

const scene = new THREE.Scene();
scene.background = new THREE.Color(0x0a0d14);

// A cheap studio gradient, generated as a data texture so it needs no files.
{
  const size = 64;
  const canvas = document.createElement('canvas');
  canvas.width = 4;
  canvas.height = size;
  const ctx = canvas.getContext('2d');
  const gradient = ctx.createLinearGradient(0, 0, 0, size);
  gradient.addColorStop(0, '#1b2740');
  gradient.addColorStop(0.55, '#0e1420');
  gradient.addColorStop(1, '#070a10');
  ctx.fillStyle = gradient;
  ctx.fillRect(0, 0, 4, size);
  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  scene.background = texture;
}

const camera = new THREE.PerspectiveCamera(38, window.innerWidth / window.innerHeight, 0.05, 100);

const controls = new OrbitControls(camera, renderer.domElement);
controls.enableDamping = true;
controls.dampingFactor = 0.08;
controls.minDistance = 0.8;
controls.maxDistance = 8;
controls.maxPolarAngle = Math.PI * 0.52;
controls.target.set(0, 0.95, 0);

scene.add(new THREE.HemisphereLight(0xbfd4ff, 0x28303d, 2.1));

const key = new THREE.DirectionalLight(0xffffff, 2.6);
key.position.set(2.2, 3.4, 2.8);
scene.add(key);

const rim = new THREE.DirectionalLight(0x8fb8ff, 1.5);
rim.position.set(-2.6, 1.6, -2.2);
scene.add(rim);

const fill = new THREE.DirectionalLight(0xffe2c4, 0.7);
fill.position.set(0, 1.2, -3.2);
scene.add(fill);

// Ground reference so the character does not float in a void. Drawn first with
// depthWrite off, so the soles never z-fight with the plane.
{
  const ground = new THREE.Mesh(
    new THREE.CircleGeometry(3.2, 64),
    new THREE.MeshStandardMaterial({ color: 0x121826, roughness: 0.95, metalness: 0 })
  );
  ground.rotation.x = -Math.PI / 2;
  ground.position.y = -0.002;
  ground.material.depthWrite = false;
  ground.renderOrder = -1;
  scene.add(ground);
}

/* ------------------------------------------------------------------- state */

const clock = new THREE.Clock();
let mixer = null;
let action = null;
let skeletonHelper = null;
let modelRoot = null;
let modelHeight = 1.8;
let playing = true;

const tmpBox = new THREE.Box3();
const tmpSize = new THREE.Vector3();
const tmpCenter = new THREE.Vector3();

function frameCamera() {
  tmpBox.setFromObject(modelRoot);
  tmpBox.getSize(tmpSize);
  tmpBox.getCenter(tmpCenter);
  modelHeight = Math.max(tmpSize.y, 0.001);

  controls.target.set(tmpCenter.x, tmpCenter.y, tmpCenter.z);
  const distance = modelHeight * 2.35;
  camera.position.set(
    tmpCenter.x + distance * 0.55,
    tmpCenter.y + modelHeight * 0.28,
    tmpCenter.z + distance * 0.92
  );
  camera.near = Math.max(modelHeight / 200, 0.01);
  camera.far = modelHeight * 40;
  camera.updateProjectionMatrix();
  controls.minDistance = modelHeight * 0.45;
  controls.maxDistance = modelHeight * 6;
  controls.update();
}

/* -------------------------------------------------------- model discovery */

async function loadFirstAvailable() {
  const loader = new GLTFLoader();
  const tried = [];

  for (const candidate of MODEL_CANDIDATES) {
    const url = new URL(candidate, location.href).href;
    try {
      const response = await fetch(url, { method: 'HEAD' });
      if (!response.ok) {
        tried.push(`${candidate} → HTTP ${response.status}`);
        continue;
      }
    } catch {
      // HEAD can fail on file:// or blocked origins; fall through to the loader.
    }

    try {
      const gltf = await loader.loadAsync(url);
      return { gltf, url };
    } catch (error) {
      tried.push(`${candidate} → ${error.message || error}`);
    }
  }

  throw new Error(
    'Could not load character.glb from any known location.\n' +
    tried.map((line) => `• ${line}`).join('\n') +
    '\nBuild it first with the asset-factory workflow, or pass ?model=<path>.'
  );
}

/* -------------------------------------------------------------------- boot */

loadFirstAvailable()
  .then(({ gltf, url }) => {
    modelRoot = gltf.scene;
    scene.add(modelRoot);

    let meshCount = 0;
    let verts = 0;
    let tris = 0;
    const joints = new Set();
    let skinnedMeshes = 0;

    modelRoot.traverse((node) => {
      if (node.isBone) joints.add(node.uuid);
      if (!node.isMesh) return;
      meshCount += 1;
      const geometry = node.geometry;
      const position = geometry.getAttribute('position');
      if (position) verts += position.count;
      if (geometry.index) {
        tris += geometry.index.count / 3;
      } else if (position) {
        tris += position.count / 3;
      }
      if (node.isSkinnedMesh) {
        skinnedMeshes += 1;
        for (const bone of node.skeleton.bones) joints.add(bone.uuid);
      }
    });

    const clips = gltf.animations || [];
    if (skinnedMeshes > 0 && clips.length > 0) {
      mixer = new THREE.AnimationMixer(modelRoot);
      action = mixer.clipAction(clips[0]);
      action.setLoop(THREE.LoopRepeat, Infinity);
      action.clampWhenFinished = false;
      action.play();
    }

    if (skinnedMeshes > 0) {
      skeletonHelper = new THREE.SkeletonHelper(modelRoot);
      skeletonHelper.material.linewidth = 1;
      skeletonHelper.visible = false;
      scene.add(skeletonHelper);
    }

    frameCamera();

    ui.verts.textContent = verts.toLocaleString();
    ui.tris.textContent = Math.round(tris).toLocaleString();
    ui.joints.textContent = joints.size ? joints.size.toLocaleString() : 'none';
    ui.clips.textContent = clips.length ? clips.map((clip) => clip.name).join(', ') : 'none';

    ui.anim.disabled = !action;
    ui.skeleton.disabled = !skeletonHelper;
    ui.reset.disabled = false;
    ui.anim.setAttribute('aria-pressed', action ? 'true' : 'false');
    ui.anim.textContent = action ? 'Pause animation' : 'No animation';

    fetch(url, { method: 'HEAD' })
      .then((response) => {
        const length = Number(response.headers.get('content-length') || 0);
        if (length) ui.size.textContent = `${(length / 1024).toFixed(0)} KB`;
      })
      .catch(() => { ui.size.textContent = '—'; });

    const parts = [
      `${verts.toLocaleString()} verts`,
      `${skinnedMeshes} skinned mesh${skinnedMeshes === 1 ? '' : 'es'}`,
      `${joints.size} joints`,
      `${clips.length} clip${clips.length === 1 ? '' : 's'}`,
    ];
    setStatus(`Loaded ${url.split('/').pop()} — ${parts.join(' · ')}`, 'ok');
    window.__ASSET_FACTORY_READY__ = {
      url,
      vertices: verts,
      triangles: Math.round(tris),
      joints: joints.size,
      skinnedMeshes,
      clips: clips.map((clip) => ({ name: clip.name, duration: clip.duration })),
      meshes: meshCount,
    };
  })
  .catch((error) => {
    fail(error.message || String(error));
  });

/* ---------------------------------------------------------------- controls */

ui.anim.addEventListener('click', () => {
  if (!action) return;
  playing = !playing;
  action.paused = !playing;
  ui.anim.setAttribute('aria-pressed', String(playing));
  ui.anim.textContent = playing ? 'Pause animation' : 'Play animation';
});

ui.skeleton.addEventListener('click', () => {
  if (!skeletonHelper) return;
  skeletonHelper.visible = !skeletonHelper.visible;
  ui.skeleton.setAttribute('aria-pressed', String(skeletonHelper.visible));
  ui.skeleton.textContent = skeletonHelper.visible ? 'Hide skeleton' : 'Show skeleton';
});

ui.reset.addEventListener('click', () => {
  if (!modelRoot) return;
  frameCamera();
});

function onResize() {
  camera.aspect = window.innerWidth / window.innerHeight;
  camera.updateProjectionMatrix();
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  renderer.setSize(window.innerWidth, window.innerHeight);
}

window.addEventListener('resize', onResize);
window.addEventListener('orientationchange', () => {
  // Safari reports stale dimensions immediately after a rotation.
  setTimeout(onResize, 250);
});

/* -------------------------------------------------------------------- loop */

function tick() {
  const delta = Math.min(clock.getDelta(), 0.05);
  if (mixer && playing) mixer.update(delta);
  controls.update();
  renderer.render(scene, camera);
  requestAnimationFrame(tick);
}

requestAnimationFrame(tick);

// Pause rendering when the tab is hidden to keep iOS Safari cool.
document.addEventListener('visibilitychange', () => {
  if (!document.hidden) clock.getDelta();
});
