// The street behind the page. It shows what the agent is really doing: the page calls these functions with each
// event from the server. Everything shown here is also written on the page, so the scene can fail or be hidden.
import * as THREE from "three";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";

const STORES = ["NovaKart", "MegaBasket", "TechTown", "DailyDen"];
const ROAD_Z = 2.55, LAMPS = [-7.75, -4.65, -1.55, 1.55, 4.65, 7.75];
const ease = (t) => 1 - Math.pow(1 - t, 3), smooth = (t) => t * t * (3 - 2 * t);
const { damp, lerp, clamp, degToRad } = THREE.MathUtils;

// [day, night] for everything that changes with the time.
const COLORS = {
  high: ["#3f97dc", "#0a1433"], low: ["#d9eefb", "#4a588f"], skyLight: ["#eaf4ff", "#7f96dd"], groundLight: ["#c3cfae", "#2c3a5c"],
  sun: ["#fff0d2", "#a8bcff"], city: ["#b9cfe3", "#2b3a6b"], cloud: ["#ffffff", "#53639c"], hill: ["#a5d2ae", "#24405c"],
};
for (const pair of Object.values(COLORS)) pair.forEach((c, i) => { pair[i] = new THREE.Color(c); });

function glow(inner, size) {
  const paper = Object.assign(document.createElement("canvas"), { width: 128, height: 128 }), pen = paper.getContext("2d");
  const fade = pen.createRadialGradient(64, 64, 0, 64, 64, 64);
  fade.addColorStop(0, inner);
  fade.addColorStop(1, "rgba(255,255,255,0)");
  pen.fillStyle = fade;
  pen.fillRect(0, 0, 128, 128);
  const sprite = new THREE.Sprite(new THREE.SpriteMaterial({ map: new THREE.CanvasTexture(paper), transparent: true, depthWrite: false, fog: false }));
  sprite.scale.setScalar(size);
  return sprite;
}

export async function createStreet(canvas, tagLayer, startAtNight) {
  const still = matchMedia("(prefers-reduced-motion: reduce)");
  const renderer = new THREE.WebGLRenderer({ canvas, antialias: true });
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFShadowMap;
  renderer.toneMapping = THREE.NeutralToneMapping;
  const scene = new THREE.Scene(), camera = new THREE.PerspectiveCamera(30, 2, 0.1, 160);
  scene.fog = new THREE.Fog("#ffffff", 24, 92);
  const skyLight = new THREE.HemisphereLight(), sun = new THREE.DirectionalLight();
  sun.castShadow = true;
  sun.shadow.mapSize.set(4096, 4096);
  Object.assign(sun.shadow.camera, { left: -20, right: 20, top: 11, bottom: -9, far: 50 });
  sun.shadow.bias = -0.0004;
  sun.shadow.normalBias = 0.03;
  scene.add(skyLight, sun);

  const model = (await new GLTFLoader().loadAsync("/static/street.glb")).scene;
  const find = (name) => model.getObjectByName(name), paint = {};
  model.traverse((node) => {
    if (!node.isMesh) return;
    paint[node.material.name] = node.material;
    const far = ["City", "CityWindow", "Hill", "Cloud", "Moon", "Crater"].includes(node.material.name);
    node.castShadow = !far && !["Grass", "Path"].includes(node.material.name);
    node.receiveShadow = !far;
  });
  scene.add(model);

  // ---- Sky ----
  const sky = new THREE.Mesh(new THREE.SphereGeometry(120, 32, 16), new THREE.ShaderMaterial({
    side: THREE.BackSide, depthWrite: false, uniforms: { high: { value: new THREE.Color() }, low: { value: new THREE.Color() } },
    vertexShader: "varying float up; void main() { up = normalize(position).y; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }",
    fragmentShader: `uniform vec3 high; uniform vec3 low; varying float up;
      void main() {
        gl_FragColor = vec4(mix(low, high, smoothstep(0.0, 0.34, up)), 1.0);
        #include <colorspace_fragment>
      }`,
  }));
  scene.add(sky);
  const stars = [0, 1].map((group) => {
    const spots = [];
    for (let i = 0; i < 170; i++) {
      const around = (Math.random() - 0.5) * 2.4, up = 0.06 + Math.random() * 0.5;
      spots.push(Math.sin(around) * Math.cos(up) * 110, Math.sin(up) * 110, -Math.cos(around) * Math.cos(up) * 110);
    }
    const shape = new THREE.BufferGeometry().setAttribute("position", new THREE.Float32BufferAttribute(spots, 3));
    const points = new THREE.Points(shape, new THREE.PointsMaterial({ color: "#eef2ff", size: group ? 2.6 : 1.7, sizeAttenuation: false, transparent: true, depthWrite: false, fog: false }));
    scene.add(points);
    return points;
  });
  const moon = find("Moon"), moonGlow = glow("rgba(196,212,255,.55)", 13), sunBall = new THREE.Mesh(new THREE.SphereGeometry(1.7, 32, 16), new THREE.MeshBasicMaterial({ color: "#ffdc5e", fog: false, toneMapped: false })), sunGlow = glow("rgba(255,226,140,.9)", 17);
  moon.scale.setScalar(1.75);
  for (const part of [moon, ...moon.children]) if (part.material) part.material.fog = false;
  scene.add(moonGlow, sunBall, sunGlow);
  const clouds = [[0, 0.16, 0.72, 40, 1.35, 0.16], [1, 0.74, 0.55, 38, 1.15, 0.2], [2, -0.2, 0.5, 42, 1.1, 0.12], [1, -0.86, 0.66, 36, 1.2, 0.18], [2, 1.05, 0.74, 44, 1.3, 0.1], [0, -1.25, 0.44, 45, 1.1, 0.09]]
    .map(([shape, x, y, depth, size, speed]) => {
      const node = find("Cloud_" + shape).clone();
      node.scale.setScalar(size);
      scene.add(node);
      return { node, x, y, depth, speed };
    });
  for (let i = 0; i < 3; i++) find("Cloud_" + i).visible = false;
  paint.Cloud.fog = false;

  // ---- Lights and small life at night ----
  const lamps = LAMPS.map((x) => {
    const light = new THREE.PointLight("#ffd58a", 0, 5.2, 1.7);
    light.position.set(x, 1.5, 3.5);
    scene.add(light);
    return light;
  });
  const flies = new THREE.Points(new THREE.BufferGeometry(), new THREE.PointsMaterial({ color: "#e4ff6b", map: glow("rgba(255,255,255,1)", 1).material.map, size: 0.2, transparent: true, depthWrite: false, blending: THREE.AdditiveBlending }));
  const homes = Array.from({ length: 22 }, () => [(Math.random() - 0.5) * 22, 0.35 + Math.random() * 1.1, 0.9 + Math.random() * 3.4, Math.random() * 9]);
  flies.geometry.setAttribute("position", new THREE.Float32BufferAttribute(new Float32Array(homes.length * 3), 3));
  flies.frustumCulled = false;
  scene.add(flies);

  const courier = find("Courier"), head = find("Head"), wheels = [find("Wheel_-1"), find("Wheel_1")], eyes = [find("Eye_-1"), find("Eye_1")], arm = find("Arm_1");
  const armRest = arm.rotation.x;
  const shops = Object.fromEntries(STORES.map((name) => {
    const node = find("Store_" + name), window = find("Lamp_" + name);
    window.material = window.material.clone();
    const light = new THREE.PointLight("#ffd27a", 0, 5, 1.8);
    light.position.set(-0.4, 0.95, 1.5);
    node.add(light);
    const tag = document.createElement("div");
    tag.className = "tag";
    tag.hidden = true;
    tagLayer.append(tag);
    return [name, { node, window, light, tag, x: node.position.x, glow: 0, want: 0, lift: 0, wantLift: 0, height: 3.9 }];
  }));
  const speech = document.createElement("div");
  speech.className = "tag speech";
  speech.hidden = true;
  tagLayer.append(speech);

  // ---- Day and night: `night` slides from 0 to 1 and everything follows it ----
  let night = startAtNight ? 1 : 0, wantNight = night, drawn = -1;
  const mix = (name, into) => into.copy(COLORS[name][0]).lerp(COLORS[name][1], night);
  function setTime() {
    if (Math.abs(night - drawn) < 0.0005) return;
    drawn = night;
    mix("high", sky.material.uniforms.high.value);
    mix("low", sky.material.uniforms.low.value);
    mix("low", scene.fog.color);
    mix("skyLight", skyLight.color);
    mix("groundLight", skyLight.groundColor);
    mix("sun", sun.color);
    mix("city", paint.City.color);
    mix("hill", paint.Hill.color);
    mix("cloud", paint.Cloud.color);
    skyLight.intensity = lerp(2.35, 1.35, night);
    sun.intensity = lerp(2.5, 1.0, night);
    sun.position.set(lerp(-8, 8, night), 13, 10);
    paint.Cloud.emissive.copy(paint.Cloud.color);  // lit from inside a little, so the undersides are soft and not grey
    paint.Cloud.emissiveIntensity = lerp(0.42, 0.22, night);
    paint.CityWindow.emissiveIntensity = lerp(0, 1.5, smooth(night));
    paint.HouseGlow.emissiveIntensity = lerp(0.12, 1.6, night);
    paint.BulbGlow.emissiveIntensity = lerp(0.2, 6, night);
    for (const eye of eyes) eye.material.emissiveIntensity = lerp(2, 4, night);
    for (const lamp of lamps) lamp.intensity = 6.5 * smooth(night);
    flies.material.opacity = night;
    place();
  }

  // Fit the shops between the menu at the top and the question box at the bottom, at any size: move the camera back
  // until everything is small enough, then slide the picture so the highest price tag sits under the menu and the sky.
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
    const top = document.querySelector(".top").offsetHeight + (width < 760 ? 30 : 34 + height * 0.07), bottom = height - 46;
    const wide = 13.4 / 2 / Math.tan(degToRad(camera.fov / 2)) / camera.aspect;
    let distance = Math.max(wide, 11.5) + 2, high = 0;
    for (; distance < 60; distance += 0.5) {
      camera.position.set(0, 4.2, distance);
      camera.lookAt(0, 2, 0);
      camera.updateMatrixWorld();
      high = pixelY(4.25, 0.2);
      if (pixelY(0, ROAD_Z + 0.5) - high <= bottom - top) break;
    }
    camera.setViewOffset(width, height, 0, pixelY(0, ROAD_Z + 0.5) - bottom, width, height);
    drawn = -1;
  }
  // A place in the sky, given as a position on the screen (-1 to 1) and a distance from the camera.
  function onScreen(node, x, y, depth) {
    point.set(x, y, 0.5).unproject(camera).sub(camera.position).normalize();
    node.position.copy(camera.position).addScaledVector(point, depth);
  }
  function place() {
    const narrow = width < 760, side = narrow ? 0.5 : 0.44, rise = narrow ? 0.24 : 0.7;  // on a phone, below the menu
    onScreen(sunBall, -side, lerp(rise, -0.7, smooth(night)), 48);
    sunGlow.position.copy(sunBall.position);
    onScreen(moon, narrow ? 0.5 : -0.44, lerp(-0.7, rise, smooth(night)), 46);
    moonGlow.position.copy(moon.position);
    const size = narrow ? 0.75 : 1;
    moon.scale.setScalar(1.75 * size);
    sunBall.scale.setScalar(size);
    moonGlow.scale.setScalar(13 * size);
    sunGlow.scale.setScalar(17 * size);
    sunBall.visible = sunGlow.visible = night < 0.98;
    moon.visible = moonGlow.visible = night > 0.02;
  }

  const pointer = { x: 0, y: 0 };
  addEventListener("pointermove", (event) => {
    pointer.x = event.clientX / innerWidth * 2 - 1;
    pointer.y = event.clientY / innerHeight * 2 - 1;
  }, { passive: true });

  let trip = null, mood = "idle", hop = 0, wave = 0, stroll = 5, talk = 0;
  const stops = [];
  function drive(x, done, pace = 1) { stops.push({ x, done, pace }); }
  function next() {
    const stop = stops.shift();
    if (!stop) return;
    const from = courier.position.x, far = Math.abs(stop.x - from);
    trip = { from, to: stop.x, t: 0, time: still.matches ? 0.001 : (0.18 + far * 0.07) * stop.pace, done: stop.done };
  }

  const spot = new THREE.Vector3();
  function pin(label, x, y, z) {
    if (label.hidden) return;
    spot.set(x, y, z).project(camera);
    const half = label.offsetWidth / 2;
    const left = Math.min(Math.max((spot.x + 1) / 2 * width, half + 4), width - half - 4);
    label.style.transform = `translate(${left}px, ${(1 - spot.y) / 2 * height}px) translate(-50%, -100%)`;
  }

  const ray = new THREE.Raycaster(), click = new THREE.Vector2();
  function touchesRobot(event) {
    const area = canvas.getBoundingClientRect();
    click.set((event.clientX - area.left) / area.width * 2 - 1, 1 - (event.clientY - area.top) / area.height * 2);
    ray.setFromCamera(click, camera);
    return ray.intersectObject(courier, true).length > 0;
  }
  canvas.addEventListener("pointermove", (event) => { canvas.style.cursor = touchesRobot(event) ? "pointer" : ""; });
  canvas.addEventListener("click", (event) => {
    if (!touchesRobot(event) || mood === "think") return;
    hop = wave = 1.35;
    talk = 3.5;
    speech.textContent = "Tell me what to buy. I check all four shops.";
    speech.hidden = false;
  });

  function step(dt, time) {
    const calm = still.matches ? 0 : 1;
    night = still.matches ? wantNight : damp(night, wantNight, 3.2, dt);
    if (Math.abs(night - wantNight) < 0.002) night = wantNight;
    setTime();

    if (mood === "idle" && calm && !trip && !stops.length && (stroll -= dt) < 0) {
      stroll = 5 + Math.random() * 6;  // nothing to do, so it takes a slow walk
      drive((Math.random() - 0.5) * 8.6, () => { if (Math.random() < 0.6) wave = 1.6; }, 5);
    }
    if (!trip) next();
    if (trip) {
      trip.t = Math.min(trip.t + dt / trip.time, 1);
      const x = lerp(trip.from, trip.to, trip.time > 1.4 ? smooth(trip.t) : ease(trip.t)), moved = x - courier.position.x;
      courier.position.x = x;
      for (const wheel of wheels) wheel.rotation.x += moved / 0.17;
      const heading = trip.t < 0.85 ? clamp((trip.to - trip.from) * 2, -1.1, 1.1) : 0;
      courier.rotation.y = damp(courier.rotation.y, heading, 12, dt);
      if (trip.t === 1) { const { done } = trip; trip = null; done?.(); }
    } else courier.rotation.y = damp(courier.rotation.y, mood === "win" ? 0 : pointer.x * 0.35, 6, dt);
    head.rotation.y = damp(head.rotation.y, (mood === "think" ? Math.sin(time * 2.6) * 0.55 : pointer.x * 0.3) * calm, 8, dt);
    head.position.y = 0.7 + Math.sin(time * 2.2) * 0.012 * calm;
    hop = Math.max(hop - dt, 0);
    wave = Math.max(wave - dt, 0);
    courier.position.y = 0.06 + (hop > 0 ? Math.abs(Math.sin(hop * 7)) * 0.32 * calm : 0);
    arm.rotation.x = damp(arm.rotation.x, armRest + (wave > 0 ? 1.5 + Math.sin(time * 14) * 0.35 : 0) * calm, 12, dt);
    const blink = calm && time % 4.2 < 0.12 ? 0.1 : 1;
    for (const eye of eyes) eye.scale.y = blink;
    if (talk > 0 && (talk -= dt) <= 0) speech.hidden = true;
    pin(speech, courier.position.x, 1.75 + courier.position.y, ROAD_Z);

    for (const shop of Object.values(shops)) {
      shop.glow = damp(shop.glow, shop.want, 7, dt);
      shop.lift = damp(shop.lift, shop.wantLift, 7, dt);
      shop.window.material.emissiveIntensity = Math.max(lerp(0.25, 1.2, night) + shop.glow * 2.6, 0);
      shop.light.intensity = Math.max(shop.glow, 0) * 9 + night * 1.5;
      pin(shop.tag, shop.x, shop.height + shop.lift, 0.2);
    }
    for (const cloud of clouds) {
      cloud.x += cloud.speed * 0.022 * dt * calm;
      if (cloud.x > 1.35) cloud.x = -1.35;
      onScreen(cloud.node, cloud.x, width < 760 ? cloud.y * 0.62 : cloud.y, cloud.depth);
    }
    stars.forEach((group, i) => { group.material.opacity = smooth(night) * (0.8 + Math.sin(time * (1.1 + i * 0.7) + i * 2) * 0.2 * calm); group.visible = night > 0.02; });
    if (night > 0.02) {
      const at = flies.geometry.attributes.position;
      homes.forEach(([x, y, z, phase], i) => at.setXYZ(i, x + Math.sin(time * 0.5 + phase) * 0.5 * calm, y + Math.sin(time * 1.1 + phase * 2) * 0.22 * calm, z + Math.cos(time * 0.4 + phase) * 0.35 * calm));
      at.needsUpdate = true;
    }
    flies.visible = night > 0.02;
    camera.position.x = damp(camera.position.x, pointer.x * 0.7 * calm, 3, dt);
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
  resize();
  start();

  function showTag(name, text, kind) {
    const { tag } = shops[name];
    tag.textContent = text;
    tag.className = "tag " + kind;
    tag.hidden = false;
  }

  return {
    setNight(on) { wantNight = on ? 1 : 0; },
    reset() {
      stops.length = 0;
      trip = null;
      mood = "idle";
      speech.hidden = true;
      for (const shop of Object.values(shops)) Object.assign(shop, { want: 0, wantLift: 0 }), shop.tag.hidden = true;
    },
    think() { mood = "think"; stops.length = 0; },
    // Lights go on in every store that is being asked, because the agent asks them all at once.
    checking(names) { for (const name of names) if (shops[name]) shops[name].want = 0.6; },
    found(name, text) { if (shops[name]) { shops[name].want = 0.6; showTag(name, text, ""); } },
    down(name) { if (shops[name]) { shops[name].want = -1; showTag(name, "No answer", "down"); } },
    win(name, text) {
      if (!shops[name]) return;
      drive(shops[name].x, () => {
        mood = "win";
        hop = still.matches ? 0 : 1.35;
        wave = 2;
        for (const [other, shop] of Object.entries(shops)) Object.assign(shop, { want: other === name ? 1.4 : Math.min(shop.want, 0), wantLift: other === name ? 0.35 : 0 });
        showTag(name, text, "best");
      });
    },
    rest() { mood = "idle"; stroll = 4; for (const shop of Object.values(shops)) shop.want = Math.min(shop.want, 0); },
  };
}
