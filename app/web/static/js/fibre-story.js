(() => {
  "use strict";

  const track = document.getElementById("ambrel-track");
  const stage = document.getElementById("ambrel-stage");
  const canvas = document.getElementById("fibre-canvas");
  if (!track || !stage || !canvas) return;

  const panels = [...stage.querySelectorAll("[data-story-panel]")];
  const progressBar = document.getElementById("ambrel-progress-bar");
  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
  const clamp = (v, lo = 0, hi = 1) => Math.min(hi, Math.max(lo, v));
  const smooth = (a, b, x) => {
    const t = clamp((x - a) / (b - a));
    return t * t * (3 - 2 * t);
  };
  const mix = (a, b, t) => a + (b - a) * t;
  const random = (seed) => {
    const n = Math.sin(seed * 127.1 + 311.7) * 43758.5453;
    return n - Math.floor(n);
  };

  let width = 1;
  let height = 1;
  let dpr = 1;
  let targetScroll = 0;
  let smoothScroll = 0;
  let previousTime = 0;
  let mobileLayout = false;
  let startTime = performance.now();
  let raf = 0;
  let lastPanelState = "";
  const strandCount = 300;
  const segments = 42;
  const verticesPerSegment = 6;
  const floatsPerVertex = 7;
  const totalVertices = strandCount * segments * verticesPerSegment;
  const vertexData = new Float32Array(totalVertices * floatsPerVertex);
  const seeds = Array.from({ length: strandCount }, (_, i) => ({
    side: random(i + 1) * 2 - 1,
    phase: random(i + 11) * Math.PI * 2,
    angle: random(i + 31) * Math.PI * 2,
    width: 0.55 + random(i + 51) * 1.15,
    bright: 0.52 + random(i + 71) * 0.9,
    deep: random(i + 91)
  }));

  let gl = null;
  let program = null;
  let buffer = null;
  let positionLocation = -1;
  let edgeLocation = -1;
  let colourLocation = -1;
  let contextReady = false;

  const vertexShader = `#version 300 es
    in vec2 aPosition;
    in float aEdge;
    in vec4 aColour;
    out float vEdge;
    out vec4 vColour;
    void main() {
      gl_Position = vec4(aPosition, 0.0, 1.0);
      vEdge = aEdge;
      vColour = aColour;
    }`;

  const fragmentShader = `#version 300 es
    precision highp float;
    in float vEdge;
    in vec4 vColour;
    out vec4 outColor;
    void main() {
      float body = exp(-vEdge * vEdge * 2.4);
      float core = exp(-vEdge * vEdge * 14.0);
      float intensity = (body * 0.34 + core * 0.78) * vColour.a;
      vec3 mapped = vec3(1.0) - exp(-vColour.rgb * intensity * 0.95);
      mapped = pow(max(mapped, vec3(0.0)), vec3(0.4545));
      outColor = vec4(mapped, intensity);
    }`;

  function compile(type, source) {
    const shader = gl.createShader(type);
    gl.shaderSource(shader, source);
    gl.compileShader(shader);
    if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
      const reason = gl.getShaderInfoLog(shader);
      gl.deleteShader(shader);
      throw new Error(reason || "Shader compilation failed");
    }
    return shader;
  }

  function initWebGL() {
    try {
      gl = canvas.getContext("webgl2", {
        alpha: false,
        antialias: true,
        powerPreference: "low-power",
        premultipliedAlpha: false
      });
      if (!gl) throw new Error("WebGL2 is unavailable");

      const vs = compile(gl.VERTEX_SHADER, vertexShader);
      const fs = compile(gl.FRAGMENT_SHADER, fragmentShader);
      program = gl.createProgram();
      gl.attachShader(program, vs);
      gl.attachShader(program, fs);
      gl.linkProgram(program);
      gl.deleteShader(vs);
      gl.deleteShader(fs);
      if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
        throw new Error(gl.getProgramInfoLog(program) || "Program link failed");
      }

      buffer = gl.createBuffer();
      gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
      gl.bufferData(gl.ARRAY_BUFFER, vertexData.byteLength, gl.DYNAMIC_DRAW);
      positionLocation = gl.getAttribLocation(program, "aPosition");
      edgeLocation = gl.getAttribLocation(program, "aEdge");
      colourLocation = gl.getAttribLocation(program, "aColour");
      gl.useProgram(program);
      gl.enableVertexAttribArray(positionLocation);
      gl.enableVertexAttribArray(edgeLocation);
      gl.enableVertexAttribArray(colourLocation);
      gl.vertexAttribPointer(positionLocation, 2, gl.FLOAT, false, floatsPerVertex * 4, 0);
      gl.vertexAttribPointer(edgeLocation, 1, gl.FLOAT, false, floatsPerVertex * 4, 8);
      gl.vertexAttribPointer(colourLocation, 4, gl.FLOAT, false, floatsPerVertex * 4, 12);
      gl.enable(gl.BLEND);
      gl.blendFunc(gl.ONE, gl.ONE);
      gl.clearColor(14 / 255, 9 / 255, 4 / 255, 1);
      contextReady = true;
      stage.classList.add("fibre-webgl-ready");
    } catch (error) {
      stage.classList.add("fibre-webgl-fallback");
      canvas.hidden = true;
      contextReady = false;
    }
  }

  function resize() {
    width = Math.max(1, window.innerWidth);
    height = Math.max(1, window.innerHeight);
    dpr = Math.min(window.devicePixelRatio || 1, 1.6);
    mobileLayout = window.matchMedia("(max-width: 820px), (max-aspect-ratio: 1/1)").matches;
    canvas.width = Math.round(width * dpr);
    canvas.height = Math.round(height * dpr);
    canvas.style.width = width + "px";
    canvas.style.height = height + "px";
    if (gl && contextReady) {
      gl.viewport(0, 0, canvas.width, canvas.height);
    }
  }

  function storyTime(s) {
    const stops = [
      [0, 3.2], [2.5, 5.7], [3, 7], [10.5, 14.5], [11.1, 15.7], [18, 22.6]
    ];
    for (let i = 1; i < stops.length; i += 1) {
      if (s <= stops[i][0]) {
        const [s0, t0] = stops[i - 1];
        const [s1, t1] = stops[i];
        return mix(t0, t1, clamp((s - s0) / (s1 - s0)));
      }
    }
    return 22.6;
  }

  function fanPoint(seed, t, tau, flow) {
    const spread = mix(0.52, 1.0, smooth(7.0, 9.2, tau));
    const nodeX = mix(1.02, 0.98, smooth(7.0, 9.2, tau));
    const originY = mobileLayout ? 0.36 : 0.52;
    const wave = Math.sin(t * (3.2 + seed.deep * 1.8) + seed.phase - flow * 1.4);
    return {
      x: nodeX - t * (0.56 + seed.deep * 0.08) + Math.sin(t * 5 + seed.phase) * 0.012 * t,
      y: originY + seed.side * spread * t * 0.86 +
        wave * (0.012 + 0.075 * smooth(3.4, 4.5, tau)) * t +
        0.11 * t * t + seed.deep * 0.05 * t
    };
  }

  function brushPoint(seed, t, tau, flow) {
    const open = smooth(6.8, 9.8, tau);
    const nodeX = mix(0.60, 1.06, open);
    const nodeY = mix(0.51, 0.18, open);
    const spread = mix(0.66, 1.75, open);
    const droop = mix(1.7, 0.10, smooth(6.9, 9.2, tau));
    const wave = Math.sin(t * 4.4 + seed.phase - flow * 1.5) * 0.045 * t;
    return {
      x: nodeX - t * (1.25 + 0.1 * seed.deep),
      y: nodeY + seed.side * spread * t * 0.42 + droop * t * t * 0.08 + wave
    };
  }

  function beamPoint(seed, t, tau, flow) {
    const roll = mix(0, -0.55, smooth(9.0, 12.0, tau));
    const radius = 0.045 + 0.30 * Math.sin(Math.PI * t) * (0.7 + 0.3 * seed.deep);
    const local = seed.side * radius;
    const wave = Math.sin(t * 5.2 + seed.phase - flow) * 0.018;
    const anchorX = 0.52 + 0.14 * smooth(9.0, 10.5, tau) - 0.16 * smooth(10.5, 12.0, tau);
    return {
      x: anchorX - t * 1.30 + Math.sin(roll) * local,
      y: 0.50 + Math.cos(roll) * local + wave
    };
  }

  function hourglassPoint(seed, t, tau, flow) {
    const twist = mix(0.6, 3.1, smooth(12.3, 14.5, tau));
    const angle = seed.angle + t * twist;
    const radius = 0.08 + Math.pow(Math.abs(t * 2 - 1), 0.78) * 0.92;
    const pulse = 1 + Math.sin(flow * 0.65 + seed.phase) * 0.008;
    return {
      x: 0.51 + Math.cos(angle) * radius * pulse,
      y: 0.50 + Math.sin(angle) * radius * 0.59 * pulse
    };
  }

  function tubePoint(seed, t, tau, flow) {
    const u = t * Math.PI * 2;
    const x = 0.48 + 0.34 * Math.sin(u) + 0.18 * Math.sin(2 * u + 0.6);
    const y = 0.50 + 0.24 * Math.cos(u) - 0.16 * Math.cos(2 * u + 0.4);
    const radius = mix(0.052, 0.035, smooth(17.4, 18.6, tau));
    const angle = seed.angle + Math.sin(flow + seed.phase) * 0.025;
    const satin = 0.85 + 0.15 * Math.cos(angle) ** 2;
    return {
      x: x + Math.cos(angle) * radius * satin,
      y: y + Math.sin(angle) * radius * 0.76 * satin
    };
  }

  function irisPoint(seed, t, tau) {
    const r = mix(0.035, 0.93, smooth(18.6, 20.2, tau)) * t;
    return {
      x: 0.50 + Math.cos(seed.angle) * r,
      y: 0.43 + Math.sin(seed.angle) * r * 0.83
    };
  }

  function sample(seed, t, tau, flow) {
    let point = fanPoint(seed, t, tau, flow);
    point = {
      x: mix(point.x, brushPoint(seed, t, tau, flow).x, smooth(4.45, 4.95, tau)),
      y: mix(point.y, brushPoint(seed, t, tau, flow).y, smooth(4.45, 4.95, tau))
    };
    const beam = beamPoint(seed, t, tau, flow);
    point.x = mix(point.x, beam.x, smooth(9.0, 10.4, tau));
    point.y = mix(point.y, beam.y, smooth(9.0, 10.4, tau));
    const hourglass = hourglassPoint(seed, t, tau, flow);
    point.x = mix(point.x, hourglass.x, smooth(12.4, 14.2, tau));
    point.y = mix(point.y, hourglass.y, smooth(12.4, 14.2, tau));
    const tube = tubePoint(seed, t, tau, flow);
    point.x = mix(point.x, tube.x, smooth(15.8, 16.8, tau));
    point.y = mix(point.y, tube.y, smooth(15.8, 16.8, tau));
    const iris = irisPoint(seed, t, tau);
    point.x = mix(point.x, iris.x, smooth(18.45, 19.65, tau));
    point.y = mix(point.y, iris.y, smooth(18.45, 19.65, tau));
    return point;
  }

  function writeVertex(offset, x, y, edge, rgb, alpha) {
    vertexData[offset] = x;
    vertexData[offset + 1] = y;
    vertexData[offset + 2] = edge;
    vertexData[offset + 3] = rgb[0];
    vertexData[offset + 4] = rgb[1];
    vertexData[offset + 5] = rgb[2];
    vertexData[offset + 6] = alpha;
  }

  function renderFibres(tau, now) {
    if (!contextReady || !gl) return;
    const flow = reducedMotion.matches ? 0 : now * 0.001;
    let cursor = 0;
    const aspect = width / height;
    const toClip = (p) => [p.x * 2 - 1, 1 - p.y * 2];
    const gold = [0.82 * 0.82, 0.66 * 0.66, 0.39 * 0.39];
    const light = [0.97 * 0.97, 0.90 * 0.90, 0.77 * 0.77];
    const deep = [0.65 * 0.65, 0.43 * 0.43, 0.21 * 0.21];
    const nearFade = 1 - smooth(18.15, 18.65, tau) * (1 - smooth(18.7, 19.5, tau));

    for (let i = 0; i < strandCount; i += 1) {
      const seed = seeds[i];
      const alpha = (0.23 + seed.bright * 0.27) * nearFade;
      const colour = seed.deep > 0.76 ? deep : (seed.deep > 0.5 ? gold : light);
      const rgb = colour.map((v, k) => mix(v, gold[k], seed.deep * 0.26));
      const firstWall = 1 - smooth(4.35, 4.95, tau);
      const secondWall = smooth(8.5, 9.05, tau) * (1 - smooth(10.4, 11.2, tau));
      const raggedEnd = mix(0.72 + 0.28 * seed.deep, 0.40 + 0.12 * seed.deep, secondWall);
      const endT = mix(1, raggedEnd, firstWall);
      let previous = sample(seed, 0, tau, flow);

      for (let j = 0; j < segments; j += 1) {
        const t0 = (j / segments) * endT;
        const t1 = ((j + 1) / segments) * endT;
        const next = sample(seed, t1, tau, flow);
        const a = toClip(previous);
        const b = toClip(next);
        const dx = (b[0] - a[0]) * aspect;
        const dy = b[1] - a[1];
        const length = Math.max(0.00001, Math.hypot(dx, dy));
        const nx = -dy / length / aspect;
        const ny = dx / length;
        const half = (0.0009 + seed.width * 0.00072) * dpr;
        const ax = nx * half;
        const ay = ny * half;
        const tip = 0.62 + 0.38 * smooth(endT - 0.085, endT, t1);
        const fadeIn = smooth(0, 0.055, t0);
        const segmentAlpha = alpha * tip * fadeIn;
        const vertices = [
          [a[0] + ax, a[1] + ay, -1], [a[0] - ax, a[1] - ay, 1], [b[0] + ax, b[1] + ay, -1],
          [b[0] + ax, b[1] + ay, -1], [a[0] - ax, a[1] - ay, 1], [b[0] - ax, b[1] - ay, 1]
        ];
        for (const vertex of vertices) {
          writeVertex(cursor, vertex[0], vertex[1], vertex[2], rgb, segmentAlpha);
          cursor += floatsPerVertex;
        }
        previous = next;
      }
    }

    gl.clear(gl.COLOR_BUFFER_BIT);
    gl.useProgram(program);
    gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
    gl.bufferSubData(gl.ARRAY_BUFFER, 0, vertexData.subarray(0, cursor));
    gl.drawArrays(gl.TRIANGLES, 0, cursor / floatsPerVertex);
  }

  function resolveScrambles(now) {
    const elapsed = (now - startTime) / 1000;
    const alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ0123456789";
    stage.querySelectorAll("[data-scramble]").forEach((element) => {
      if (element.dataset.scrambleReady) return;
      const source = element.dataset.originalText || element.textContent;
      if (!element.dataset.originalText) {
        element.dataset.originalText = source;
        element.setAttribute("aria-label", source.replace(/\s+/g, " ").trim());
      }
      const chars = [...source];
      const progress = reducedMotion.matches ? 1 : clamp((elapsed - 0.15) / 1.35);
      let output = "";
      let glyphIndex = 0;
      for (const char of chars) {
        if (/\s/.test(char)) {
          output += char;
          continue;
        }
        const resolved = glyphIndex / Math.max(1, chars.filter((c) => !/\s/.test(c)).length - 1) <= progress;
        output += resolved || progress >= 1
          ? char
          : alphabet[Math.floor(random(glyphIndex + Math.floor(now / 48)) * alphabet.length)];
        glyphIndex += 1;
      }
      element.textContent = output;
      if (progress >= 1) element.dataset.scrambleReady = "true";
    });
  }

  function setPanel(name, opacity, transform) {
    const panel = panels.find((item) => item.dataset.storyPanel === name);
    if (!panel) return;
    const visible = opacity > 0.015;
    const state = visible ? "visible" : "hidden";
    const key = name + ":" + state;
    if (panel.dataset.visibilityState !== state) {
      panel.dataset.visibilityState = state;
      panel.setAttribute("aria-hidden", visible ? "false" : "true");
      panel.inert = !visible;
    }
    panel.style.opacity = String(clamp(opacity));
    panel.style.transform = transform;
    panel.style.pointerEvents = visible && opacity > 0.88 ? "auto" : "none";
    panel.style.visibility = visible ? "visible" : "hidden";
    panel.dataset.panelKey = key;
  }

  function animatePanels(tau) {
    const hero = 1 - smooth(3.58, 4.15, tau);
    const platform = smooth(4.55, 4.95, tau) * (1 - smooth(7.05, 7.9, tau));
    const solution = smooth(13.75, 14.18, tau) * (1 - smooth(15.7, 16.38, tau));
    const dashboard = smooth(19.25, 22.55, tau);
    const heroTransform = mobileLayout
      ? "translate3d(0," + (18 * (1 - hero)) + "px,0)"
      : "translate3d(0,calc(-50% + " + (18 * (1 - hero)) + "px),0)";
    const platformTransform = mobileLayout
      ? "translate3d(0," + (28 * (1 - platform)) + "px,0)"
      : "translate3d(0,calc(-50% + " + (28 * (1 - platform)) + "px),0)";
    const solutionTransform = mobileLayout
      ? "translate3d(0," + (24 * (1 - solution)) + "px,0)"
      : "translate3d(-50%,calc(-50% + " + (24 * (1 - solution)) + "px),0)";
    setPanel("hero", hero, heroTransform);
    setPanel("platform", platform, platformTransform);
    setPanel("solution", solution, solutionTransform);
    const dashY = (1 - dashboard) * 66;
    const dashRotate = (1 - dashboard) * 48;
    const dashScale = 0.94 + dashboard * 0.06;
    setPanel("dashboard", dashboard,
      "translate3d(-50%," + dashY + "vh,0) perspective(1400px) rotateX(" +
      dashRotate + "deg) scale(" + dashScale + ")");
    stage.classList.toggle("dashboard-arrived", dashboard > 0.98);
  }

  function onScroll() {
    const step = Math.max(1, window.innerHeight * 0.22);
    targetScroll = clamp(window.scrollY / step, 0, 18);
  }

  function frame(now) {
    const dt = Math.min(64, now - (previousTime || now));
    previousTime = now;
    if (reducedMotion.matches) {
      smoothScroll = 18;
    } else {
      smoothScroll = targetScroll + (smoothScroll - targetScroll) * Math.exp(-dt / 150);
    }
    const tau = storyTime(smoothScroll);
    const progress = clamp(smoothScroll / 18);
    if (progressBar) progressBar.style.transform = "scaleX(" + progress + ")";
    resolveScrambles(now);
    animatePanels(tau);
    renderFibres(tau, now);
    raf = window.requestAnimationFrame(frame);
  }

  function scrollToStory(value) {
    const step = Math.max(1, window.innerHeight * 0.22);
    window.scrollTo({ top: value * step, behavior: reducedMotion.matches ? "auto" : "smooth" });
  }

  stage.querySelectorAll("[data-story-target]").forEach((link) => {
    link.addEventListener("click", (event) => {
      event.preventDefault();
      const target = Number(link.dataset.storyTarget);
      scrollToStory(Number.isFinite(target) ? target : 18);
    });
  });

  window.addEventListener("scroll", onScroll, { passive: true });
  window.addEventListener("resize", () => {
    resize();
    onScroll();
  }, { passive: true });
  reducedMotion.addEventListener?.("change", () => {
    onScroll();
  });

  initWebGL();
  resize();
  onScroll();
  raf = window.requestAnimationFrame(frame);

  window.addEventListener("pagehide", () => {
    if (raf) window.cancelAnimationFrame(raf);
    if (gl && contextReady) {
      gl.deleteBuffer(buffer);
      gl.deleteProgram(program);
    }
  }, { once: true });
})();
