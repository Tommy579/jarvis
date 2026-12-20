export const brainShellVertexShader = /* glsl */ `
  attribute float aGyri;
  attribute vec3 aNormal;
  attribute float aSeed;

  uniform float uTime;
  uniform float uPointScale;
  uniform float uPixelRatio;
  uniform float uReducedMotion;

  varying float vGyri;
  varying float vFresnel;
  varying float vNearFade;
  varying float vDepthFade;
  varying float vPulse;

  void main() {
    vec4 mvPos = modelViewMatrix * vec4(position, 1.0);
    float viewDist = max(-mvPos.z, 0.05);

    vec3 nView = normalize(normalMatrix * aNormal);
    vec3 vDir = normalize(-mvPos.xyz);
    float ndv = clamp(abs(dot(nView, vDir)), 0.0, 1.0);
    vFresnel = pow(1.0 - ndv, 1.75);

    vNearFade = smoothstep(0.42, 1.35, viewDist);
    vDepthFade = clamp(1.25 - viewDist * 0.16, 0.25, 1.0);
    vGyri = aGyri;
    float shimmer = 0.86 + 0.14 * sin(uTime * 1.4 + aSeed * 6.28318);
    vPulse = mix(shimmer, 1.0, step(0.5, uReducedMotion));

    gl_Position = projectionMatrix * mvPos;
    float size = uPointScale * uPixelRatio * (0.7 + 0.55 * aGyri) * (1.0 + 0.35 * vFresnel);
    gl_PointSize = clamp(size / viewDist, 0.9, 12.0);
  }
`;

export const brainShellFragmentShader = /* glsl */ `
  uniform vec3 uColorSulcus;
  uniform vec3 uColorGyrus;
  uniform float uOpacity;

  varying float vGyri;
  varying float vFresnel;
  varying float vNearFade;
  varying float vDepthFade;
  varying float vPulse;

  void main() {
    vec2 c = 2.0 * gl_PointCoord - 1.0;
    float r2 = dot(c, c);
    if (r2 > 1.0) discard;

    float dotAlpha = exp(-r2 * 8.5);
    float rimMask = mix(0.28, 1.0, vFresnel * 1.35);
    float alpha = dotAlpha * uOpacity * vNearFade * vDepthFade * rimMask * vPulse;
    vec3 col = mix(uColorSulcus, uColorGyrus, vGyri * 0.75 + vFresnel * 0.35);
    gl_FragColor = vec4(col, alpha);
  }
`;

export const brainOrbVertexShader = /* glsl */ `
  varying vec3 vNormalView;
  varying vec3 vViewPos;

  void main() {
    vec4 mvPos = modelViewMatrix * vec4(position, 1.0);
    vViewPos = -mvPos.xyz;
    vNormalView = normalize(normalMatrix * normal);
    gl_Position = projectionMatrix * mvPos;
  }
`;

export const brainOrbFragmentShader = /* glsl */ `
  uniform vec3 uColor;
  uniform float uIntensity;
  uniform float uOpacity;
  uniform float uTime;
  uniform float uPulseAmp;
  uniform float uReducedMotion;

  varying vec3 vNormalView;
  varying vec3 vViewPos;

  void main() {
    vec3 n = normalize(vNormalView);
    vec3 v = normalize(vViewPos);
    float ndv = max(dot(n, v), 0.0);
    float fresnel = pow(1.0 - ndv, 2.2);

    vec3 lDir = normalize(vec3(0.45, 0.7, 0.85));
    float spec = pow(max(dot(reflect(-lDir, n), v), 0.0), 32.0);
    float pulse = 1.0 + uPulseAmp * sin(uTime * 2.8) * (1.0 - step(0.5, uReducedMotion));

    vec3 core = uColor * (0.48 + 0.45 * ndv) * uIntensity;
    vec3 rim = mix(uColor, vec3(1.0), 0.42) * fresnel * (1.15 * uIntensity);
    vec3 col = (core + rim + vec3(spec * 0.45)) * pulse;
    gl_FragColor = vec4(col, uOpacity);
  }
`;

export const brainGlowVertexShader = /* glsl */ `
  uniform float uScale;
  varying vec2 vUv;

  void main() {
    vUv = position.xy;
    vec4 mvPos = modelViewMatrix * vec4(0.0, 0.0, 0.0, 1.0);
    mvPos.xy += position.xy * uScale;
    gl_Position = projectionMatrix * mvPos;
  }
`;

export const brainGlowFragmentShader = /* glsl */ `
  uniform vec3 uColor;
  uniform float uOpacity;
  varying vec2 vUv;

  void main() {
    float r2 = dot(vUv, vUv);
    if (r2 > 1.0) discard;
    float a = exp(-r2 * 4.4) * uOpacity;
    gl_FragColor = vec4(uColor, a);
  }
`;

export const brainEdgeVertexShader = /* glsl */ `
  attribute float aProgress;
  attribute float aActive;
  attribute vec3 aColor;

  varying float vProgress;
  varying float vActive;
  varying vec3 vColor;

  void main() {
    vProgress = aProgress;
    vActive = aActive;
    vColor = aColor;
    gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
  }
`;

export const brainEdgeFragmentShader = /* glsl */ `
  uniform float uTime;
  uniform float uBaseOpacity;
  uniform float uActiveOpacity;
  uniform float uPulseSpeed;
  uniform float uPulseStrength;
  uniform float uReducedMotion;

  varying float vProgress;
  varying float vActive;
  varying vec3 vColor;

  void main() {
    float baseAlpha = mix(uBaseOpacity, uActiveOpacity, vActive);
    float wave = fract(vProgress - uTime * uPulseSpeed);
    float pulse = exp(-pow(min(wave, 1.0 - wave) * 6.5, 2.0)) * (1.0 - step(0.5, uReducedMotion));
    float pulseAlpha = pulse * uPulseStrength * mix(0.18, 1.0, vActive);
    vec3 col = mix(vColor, vec3(1.0), pulse * 0.45 * vActive);
    gl_FragColor = vec4(col, clamp(baseAlpha + pulseAlpha, 0.0, 1.0));
  }
`;
