// The street behind the page. It shows what the agent is really doing: the page calls these functions with each
// event from the server. Everything shown here is also written on the page, so the scene can fail or be hidden.
import * as THREE from "three";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";

const STORES = ["NovaKart", "MegaBasket", "TechTown", "DailyDen"];
const ROAD_Z = 2.55, ease = (t) => 1 - Math.pow(1 - t, 3);

export async function createStreet(canvas, tagLayer) {
  const still = matchMedia("(prefers-reduced-motion: reduce)"), night = matchMedia("(prefers-color-scheme: dark)");
  const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true });
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFShadowMap;
  renderer.toneMapping = THREE.NeutralToneMapping;
  const scene = new THREE.Scene(), camera = new THREE.PerspectiveCamera(30, 2, 0.1, 100);
  const sky = new THREE.HemisphereLight(), sun = new THREE.DirectionalLight();
  sun.castShadow = true;
  sun.shadow.mapSize.set(2048, 2048);
  Object.assign(sun.shadow.camera, { left: -9, right: 9, top: 7, bottom: -7, far: 40 });
  sun.shadow.bias = -0.0005;
  sun.shadow.normalBias = 0.03;
  scene.add(sky, sun);

  const model = (await new GLTFLoader().loadAsync("/static/street.glb")).scene;
  model.traverse((node) => { if (node.isMesh) { node.castShadow = true; node.receiveShadow = true; } });
  scene.add(model);
  const find = (name) => model.getObjectByName(name);
  const courier = find("Courier"), head = find("Head"), wheels = [find("Wheel_-1"), find("Wheel_1")], eyes = [find("Eye_-1"), find("Eye_1")];
  const shops = Object.fromEntries(STORES.map((name) => {
    const node = find("Store_" + name), window = find("Lamp_" + name);
    window.material = window.material.clone();
    const light = new THREE.PointLight("#ffd27a", 0, 4.5, 1.8);
    light.position.set(-0.4, 0.95, 1.5);
    node.add(light);
    const tag = document.createElement("div");
    tag.className = "tag";
    tag.hidden = true;
    tagLayer.append(tag);
    return [name, { node, window, light, tag, x: node.position.x, glow: 0, want: 0, lift: 0, wantLift: 0, height: 3.9 }];
  }));

  let base = 0.3;
  function setTime() {
    const dark = night.matches;
    base = dark ? 1.1 : 0.25;
    sky.color.set(dark ? "#5c7bb0" : "#e4f1ff");
    sky.groundColor.set(dark ? "#1b2538" : "#b9c7a8");
    sky.intensity = dark ? 1.1 : 2.1;
    sun.color.set(dark ? "#a9c1ff" : "#fff1d6");
    sun.intensity = dark ? 0.9 : 2.5;
    sun.position.set(dark ? 7 : -7, 12, 9);
    renderer.toneMappingExposure = 1;
    model.traverse((node) => { if (node.name.startsWith("Bulb_")) { node.material.emissiveIntensity = dark ? 5 : 0.3; } });
    for (const eye of eyes) eye.material.emissiveIntensity = dark ? 4 : 2;
  }
  setTime();

  // Fit the scene between the menu at the top and the question box at the bottom, at any size: move the camera back
  // until everything is small enough, then slide the picture so the highest price tag sits just under the menu.
  let width = 0, height = 0;
  const point = new THREE.Vector3();
  const pixelY = (y, z) => (1 - point.set(0, y, z).project(camera).y) / 2 * height;
  function resize() {
    width = canvas.clientWidth;
    height = canvas.clientHeight;
    if (!width || !height) return;
    renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
    renderer.setSize(width, height, false);
    camera.clearViewOffset();
    camera.aspect = width / height;
    camera.updateProjectionMatrix();
    const top = document.querySelector(".top").offsetHeight + (width < 760 ? 28 : 36), bottom = height - 40;
    const wide = 13.6 / 2 / Math.tan(THREE.MathUtils.degToRad(camera.fov / 2)) / camera.aspect;
    let distance = Math.max(wide, 11.5) + 2, high = 0;
    for (; distance < 60; distance += 0.5) {
      camera.position.set(0, 4.6, distance);
      camera.lookAt(0, 2, 0);
      camera.updateMatrixWorld();
      high = pixelY(4.25, 0.2);
      if (pixelY(0, ROAD_Z + 0.5) - high <= bottom - top) break;
    }
    camera.setViewOffset(width, height, 0, high - top, width, height);
  }

  const pointer = { x: 0, y: 0 };
  addEventListener("pointermove", (event) => {
    pointer.x = event.clientX / innerWidth * 2 - 1;
    pointer.y = event.clientY / innerHeight * 2 - 1;
  }, { passive: true });

  let trip = null, mood = "idle", hop = 0, lookAt = 0;
  const stops = [];
  function drive(x, done) { stops.push({ x, done }); }
  function next() {
    const stop = stops.shift();
    if (!stop) return;
    const from = courier.position.x, far = Math.abs(stop.x - from);
    trip = { from, to: stop.x, t: 0, time: still.matches ? 0.001 : 0.18 + far * 0.07, done: stop.done };
  }

  const spot = new THREE.Vector3();
  function placeTag(shop) {
    if (shop.tag.hidden) return;
    spot.set(shop.x, shop.height + shop.lift, 0.2).project(camera);
    const half = shop.tag.offsetWidth / 2, x = (spot.x + 1) / 2 * width;
    shop.tag.style.transform = `translate(${Math.min(Math.max(x, half + 4), width - half - 4)}px, ${(1 - spot.y) / 2 * height}px) translate(-50%, -100%)`;
  }

  function step(dt, time) {
    if (!trip) next();
    if (trip) {
      trip.t = Math.min(trip.t + dt / trip.time, 1);
      const x = THREE.MathUtils.lerp(trip.from, trip.to, ease(trip.t)), moved = x - courier.position.x;
      courier.position.x = x;
      for (const wheel of wheels) wheel.rotation.x += moved / 0.17;
      const heading = trip.t < 0.85 ? THREE.MathUtils.clamp((trip.to - trip.from) * 2, -1.1, 1.1) : 0;
      courier.rotation.y = THREE.MathUtils.damp(courier.rotation.y, heading, 12, dt);
      if (trip.t === 1) { const { done } = trip; trip = null; done?.(); }
    } else {
      courier.rotation.y = THREE.MathUtils.damp(courier.rotation.y, mood === "win" ? 0 : pointer.x * 0.35, 6, dt);
    }
    const calm = still.matches ? 0 : 1;
    lookAt = mood === "think" ? Math.sin(time * 2.6) * 0.55 : pointer.x * 0.3;
    head.rotation.y = THREE.MathUtils.damp(head.rotation.y, lookAt * calm, 8, dt);
    head.position.y = 0.7 + Math.sin(time * 2.2) * 0.012 * calm;
    hop = Math.max(hop - dt, 0);
    courier.position.y = 0.06 + Math.abs(Math.sin(hop * 7)) * 0.32 * (hop > 0 ? 1 : 0) * calm;
    const blink = calm && time % 4.2 < 0.12 ? 0.1 : 1;
    for (const eye of eyes) eye.scale.y = blink;
    for (const shop of Object.values(shops)) {
      shop.glow = THREE.MathUtils.damp(shop.glow, shop.want, 7, dt);
      shop.lift = THREE.MathUtils.damp(shop.lift, shop.wantLift, 7, dt);
      shop.window.material.emissiveIntensity = Math.max(base + shop.glow * 2.6, 0);
      shop.light.intensity = Math.max(shop.glow, 0) * 9;
      placeTag(shop);
    }
    camera.position.x = THREE.MathUtils.damp(camera.position.x, pointer.x * 0.7 * calm, 3, dt);
    camera.lookAt(camera.position.x * 0.35, 2, 0);
  }

  let last = performance.now(), shown = true, frame = 0;
  function draw(now) {
    frame = requestAnimationFrame(draw);
    step(Math.min((now - last) / 1000, 0.2), now / 1000);
    last = now;
    renderer.render(scene, camera);
  }
  const start = () => { if (!frame && shown && !document.hidden) { last = performance.now(); frame = requestAnimationFrame(draw); } };
  const stop = () => { cancelAnimationFrame(frame); frame = 0; };
  new ResizeObserver(resize).observe(canvas);
  new IntersectionObserver(([entry]) => { shown = entry.isIntersecting; shown ? start() : stop(); }).observe(canvas);
  document.addEventListener("visibilitychange", () => document.hidden ? stop() : start());
  night.addEventListener("change", setTime);
  resize();
  start();

  function showTag(name, text, kind) {
    const { tag } = shops[name];
    tag.textContent = text;
    tag.className = "tag " + kind;
    tag.hidden = false;
  }
  return {
    reset() {
      stops.length = 0;
      trip = null;
      mood = "idle";
      for (const shop of Object.values(shops)) Object.assign(shop, { want: 0, wantLift: 0 }), shop.tag.hidden = true;
    },
    think() { mood = "think"; },
    // Lights go on in every store that is being asked, because the agent asks them all at once.
    checking(names) { for (const name of names) if (shops[name]) shops[name].want = 0.6; },
    found(name, text) { if (shops[name]) { shops[name].want = 0.6; showTag(name, text, ""); } },
    down(name) { if (shops[name]) { shops[name].want = -1; showTag(name, "No answer", "down"); } },
    win(name, text) {
      if (!shops[name]) return;
      drive(shops[name].x, () => {
        mood = "win";
        hop = still.matches ? 0 : 1.35;
        for (const [other, shop] of Object.entries(shops)) Object.assign(shop, { want: other === name ? 1.4 : Math.min(shop.want, 0), wantLift: other === name ? 0.35 : 0 });
        showTag(name, text, "best");
      });
    },
    rest() { mood = "idle"; for (const shop of Object.values(shops)) shop.want = Math.min(shop.want, 0); },
  };
}
