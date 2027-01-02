/*
 * Copyright 2025-2027 Scott Gigawatt
 *
 * SPDX-License-Identifier: Apache-2.0
 *
 * landing.js: Draw WebGL trails with an animated SVG fallback on the homepage.
 */

/* global document$ */

(() => {
  "use strict";

  //
  // Sample the authored curves once. Each vertex carries its distance along the
  // stroke, drawing order, color and a phase shared by the entire stroke.
  //
  function sampleArtwork(art) {
    const points = [];
    const paths = art.querySelectorAll(".traces path");
    paths.forEach((path, index) => {
      const style = getComputedStyle(path);
      const length = path.getTotalLength();
      const count = Math.ceil(length * 1.65);
      const delay = parseFloat(style.getPropertyValue("--delay")) || 0;
      const type = path.closest(".trail") ? 2 : path.closest(".fine") ? 1 : 0;
      const color = Number(style.getPropertyValue("--tone")) || 0;

      for (let i = 0; i <= count; i++) {
        const fraction = i / count;
        const { x, y } = path.getPointAtLength(length * fraction);
        points.push(x, y, fraction, delay, type, index, color);
      }
    });
    return new Float32Array(points);
  }

  //
  // Keep the vector fallback and the GPU in sync when a reader changes themes.
  // Color tokens are six-digit hex values defined in the landing stylesheet.
  //
  function colors(art) {
    const style = getComputedStyle(art);
    const values = [];
    for (const key of ["ink", "metal", "accent"]) {
      const hex = style.getPropertyValue("--" + key).trim();
      for (const offset of [1, 3, 5]) {
        values.push(parseInt(hex.slice(offset, offset + 2), 16) / 255);
      }
    }
    return new Float32Array(values);
  }

  //
  // A bright point leads each trail. Draw its soft halo separately to preserve
  // fine lines without allocating a full-screen blur texture.
  //
  const vertex = `
    attribute vec2 position;
    attribute vec4 stroke;
    attribute float tone;
    uniform vec3 palette[3];
    uniform float time, scale, halo;
    uniform vec2 tilt;
    varying vec4 light;

    void main() {
      float u = stroke.x, kind = stroke.z, seed = stroke.w;
      float progress = smoothstep(0., 1.75, time - stroke.y);
      float head = fract(time * (0.12 + 0.024 * sin(seed)) + seed * 0.17);
      float distanceToHead = fract(head - u);
      vec2 p = position - vec2(400., 330.);
      float depth = 9. * sin(u * 3.14159);
      float power = 0.58;
      float size = 3.25;

      if (kind == 2.) {
        float angle = u * 6.283;
        depth = 65. * sin(angle);
        distanceToHead = fract(time * 0.085 - u - seed * 0.008);
        power = 0.09;
        size = 2.45;
        float wave = 3. * angle + time * 0.68 + seed * 0.14;
        p += vec2(15. * cos(wave), 12. * sin(wave));
      } else if (kind == 1.) {
        power = 0.32;
        size = 2.25;
      }

      p += depth * tilt;
      float spark = exp(-115. * distanceToHead);
      power += 0.62 * exp(-11. * distanceToHead) + 1.6 * spark;
      power *= smoothstep(u - 0.01, u + 0.001, progress) * step(stroke.y, time);
      power += 1.5 * exp(-abs(progress - u) * 72.) * (1. - step(1., progress)) * step(stroke.y, time);
      float alpha = min(1., power * mix(0.63, 0.032, halo));
      light = vec4(palette[int(tone)] * alpha, alpha);
      gl_Position = vec4(p / vec2(400., -330.), 0., 1.);
      gl_PointSize = max(1.5, (size + spark * 3.) * scale * mix(1., 5., halo));
    }`;

  const fragment = `
    precision mediump float;
    varying vec4 light;
    void main() {
      vec2 uv = gl_PointCoord - 0.5;
      gl_FragColor = light * exp(-16. * dot(uv, uv));
    }`;

  function renderer(art, canvas) {
    const gl = canvas.getContext("webgl", { depth: false, antialias: false });
    if (!gl || gl.isContextLost()) return null;

    const program = gl.createProgram();
    const buffer = gl.createBuffer();

    function dispose() {
      gl.deleteBuffer(buffer);
      gl.deleteProgram(program);
    }

    try {
      for (const [type, source] of [
        [gl.VERTEX_SHADER, vertex],
        [gl.FRAGMENT_SHADER, fragment]
      ]) {
        const shader = gl.createShader(type);
        gl.shaderSource(shader, source);
        gl.compileShader(shader);
        gl.attachShader(program, shader);
        gl.deleteShader(shader);
        if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
          throw new Error(gl.getShaderInfoLog(shader));
        }
      }

      gl.linkProgram(program);
      if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
        throw new Error(gl.getProgramInfoLog(program));
      }
    } catch (error) {
      dispose();
      throw error;
    }

    const points = sampleArtwork(art);
    gl.useProgram(program);
    gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
    gl.bufferData(gl.ARRAY_BUFFER, points, gl.STATIC_DRAW);

    for (const [name, size, offset] of [
      ["position", 2, 0],
      ["stroke", 4, 8],
      ["tone", 1, 24]
    ]) {
      const attribute = gl.getAttribLocation(program, name);
      gl.enableVertexAttribArray(attribute);
      gl.vertexAttribPointer(attribute, size, gl.FLOAT, false, 28, offset);
    }

    gl.enable(gl.BLEND);
    const [time, scale, halo, tint, tilt] = ["time", "scale", "halo", "palette[0]", "tilt"].map(
      (name) => gl.getUniformLocation(program, name)
    );
    let scheme;

    function draw(seconds, x, y) {
      const width = Math.round(art.clientWidth * Math.min(devicePixelRatio, 2));
      if (canvas.width !== width) {
        canvas.width = width;
        canvas.height = Math.round((width * 660) / 800);
        gl.viewport(0, 0, canvas.width, canvas.height);
      }

      const dark = document.body.dataset.mdColorScheme === "slate";
      gl.blendFunc(gl.ONE, dark ? gl.ONE : gl.ONE_MINUS_SRC_ALPHA);
      gl.clear(gl.COLOR_BUFFER_BIT);
      gl.uniform1f(time, seconds);
      gl.uniform1f(scale, width / 800);
      if (scheme !== dark) {
        gl.uniform3fv(tint, colors(art));
        scheme = dark;
      }
      gl.uniform2f(tilt, x, y);

      for (const pass of [1, 0]) {
        gl.uniform1f(halo, pass);
        gl.drawArrays(gl.POINTS, 0, points.length / 7);
      }
    }

    return { draw, dispose };
  }

  function mountArtwork(art) {
    const controls = document.querySelector(".landing-controls");
    const pause = controls.querySelector(".landing-pause");
    const canvas = art.querySelector("canvas");
    const motion = matchMedia("(prefers-reduced-motion: reduce)");
    const abort = new AbortController();
    const options = { signal: abort.signal };
    let gpu, frame, last, elapsed, paused, mode;
    let x = 0,
      y = 0;

    for (const path of art.querySelectorAll(".traces path")) {
      path.setAttribute("pathLength", "1");
    }

    function tick(now) {
      elapsed += Math.min(0.08, (now - last) / 1000);
      last = now;
      gpu.draw(elapsed, x, y);
      frame = requestAnimationFrame(tick);
    }

    function playback(stop) {
      paused = stop;
      cancelAnimationFrame(frame);
      pause.setAttribute("aria-label", paused ? "Play animation" : "Pause animation");
      pause
        .querySelector("path")
        .setAttribute("d", paused ? "M6 3v18l15-9Z" : "M6 4h4v16H6zM14 4h4v16h-4z");

      if (mode === "webgl") {
        gpu.draw(elapsed, x, y);
        if (!paused && !document.hidden) {
          last = performance.now();
          frame = requestAnimationFrame(tick);
        }
      } else {
        art.classList.toggle("paused", paused);
      }
    }

    function start(still = false) {
      cancelAnimationFrame(frame);
      elapsed = still ? 5 : 0;
      art.classList.remove("drawing");

      if (mode === "webgl") {
        try {
          gpu ??= renderer(art, canvas);
        } catch (error) {
          console.warn(error);
        }

        if (!gpu) mode = "svg";
      }

      canvas.hidden = mode !== "webgl";
      if (mode === "svg" && !still) {
        // Flush the old animation before replaying the same set of paths.
        void art.offsetWidth;
        art.classList.add("drawing");
      }
      playback(still);
    }

    controls.querySelector(".landing-replay").addEventListener("click", () => start(), options);
    pause.addEventListener(
      "click",
      () => {
        if (mode === "svg" && paused && !art.classList.contains("drawing")) start();
        else playback(!paused);
      },
      options
    );

    art.addEventListener(
      "animationend",
      (event) => {
        if (event.target.closest(".finish") && mode === "svg") {
          art.classList.remove("drawing");
          playback(true);
        }
      },
      options
    );

    canvas.addEventListener(
      "webglcontextlost",
      (event) => {
        event.preventDefault();
        gpu = null;

        // Keep the finished artwork visible until replay. A stale canvas must
        // never interrupt an SVG animation that is already running.
        if (mode !== "webgl") return;
        mode = "svg";
        start(true);
      },
      options
    );

    document.addEventListener(
      "pointermove",
      (event) => {
        if (mode !== "webgl" || paused) return;
        x = (event.clientX / innerWidth - 0.5) * 0.55;
        y = (event.clientY / innerHeight - 0.5) * 0.4;
      },
      options
    );
    document.addEventListener("visibilitychange", () => playback(paused), options);
    motion.addEventListener("change", () => start(motion.matches), options);

    const refresh = () => {
      if (paused && mode === "webgl") gpu.draw(elapsed, x, y);
    };
    const size = new ResizeObserver(refresh);
    size.observe(art);
    const palette = new MutationObserver(refresh);
    palette.observe(document.body, { attributes: true, attributeFilter: ["data-md-color-scheme"] });

    controls.hidden = false;
    mode = new URLSearchParams(location.search).get("art") === "svg" ? "svg" : "webgl";
    start(motion.matches);

    return () => {
      cancelAnimationFrame(frame);
      size.disconnect();
      palette.disconnect();
      abort.abort();
      gpu?.dispose();
    };
  }

  // Keep bookmarks to the guide sections that previously appeared below the artwork.
  const guideAnchors = ["#get-a-working-stack", "#run-and-maintain", "#build-or-contribute"];

  //
  // Zensical replaces the article during instant navigation. Release the old
  // canvas and observers even when navigating away without a full page load.
  //
  let active, teardown;
  document$.subscribe(() => {
    const art = document.querySelector(".landing-art");
    if (art && guideAnchors.includes(location.hash)) {
      location.replace(new URL(`start-here/${location.hash}`, location.href));
      return;
    }

    if (art === active) return;
    teardown?.();
    active = art;
    teardown = art ? mountArtwork(art) : undefined;
  });
})();
