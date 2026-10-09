import * as THREE from 'https://esm.sh/three@0.170.0';

const scene = new THREE.Scene();
scene.background = new THREE.Color(0xf7f7f5);

const camera = new THREE.PerspectiveCamera(45, 2, 0.1, 100);
camera.position.set(2.4, 1.8, 3.2);
camera.lookAt(0, 0, 0);

const renderer = new THREE.WebGLRenderer({ antialias: true });
renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
document.body.appendChild(renderer.domElement);

const light = new THREE.DirectionalLight(0xffffff, 1.15);
light.position.set(3, 4, 2);
scene.add(light);
scene.add(new THREE.AmbientLight(0xffffff, 0.45));

const geometry = new THREE.BoxGeometry(1.2, 1.2, 1.2);
const material = new THREE.MeshStandardMaterial({
  color: 0x3d7ea6,
  roughness: 0.35,
  metalness: 0.15,
});
const cube = new THREE.Mesh(geometry, material);
scene.add(cube);

const edges = new THREE.EdgesGeometry(geometry);
const line = new THREE.LineSegments(
  edges,
  new THREE.LineBasicMaterial({ color: 0xe8a838 })
);
cube.add(line);

function resize() {
  const w = window.innerWidth;
  const h = window.innerHeight;
  camera.aspect = w / Math.max(h, 1);
  camera.updateProjectionMatrix();
  renderer.setSize(w, h, false);
}

window.addEventListener('resize', resize);
resize();

function tick(t) {
  const s = t * 0.001;
  cube.rotation.x = s * 0.7;
  cube.rotation.y = s * 0.95;
  renderer.render(scene, camera);
  requestAnimationFrame(tick);
}

requestAnimationFrame(tick);
