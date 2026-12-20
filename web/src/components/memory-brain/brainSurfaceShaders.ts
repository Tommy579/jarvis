/**
 * Ecorce en trame de points : points nets (pas de halo flou), espacement regulier
 * (sommets du maillage de surface), taille legerement plus grande sur les gyri,
 * face arriere estompee et bord accentue.
 */
export const brainDotsVertexShader = /* glsl */ `
  attribute float aGyri;

  uniform float uPointSize;
  uniform float uPixelRatio;

  varying float vFacing;
  varying float vRim;
  varying float vNearFade;
  varying float vHeight;

  void main() {
    vec4 mvPos = modelViewMatrix * vec4(position, 1.0);
    vec3 n = normalize(normalMatrix * normal);
    vec3 v = normalize(-mvPos.xyz);
    float ndv = dot(n, v);
    vFacing = smoothstep(-0.35, 0.25, ndv);
    vRim = pow(1.0 - clamp(abs(ndv), 0.0, 1.0), 2.0);
    float dist = max(-mvPos.z, 0.05);
    vNearFade = smoothstep(0.35, 1.1, dist);
    vHeight = position.y;
    gl_Position = projectionMatrix * mvPos;
    float size = uPointSize * uPixelRatio * (0.75 + 0.5 * aGyri) / dist;
    gl_PointSize = clamp(size, 1.0, 7.0 * uPixelRatio);
  }
`;

export const brainDotsFragmentShader = /* glsl */ `
  uniform vec3 uColor;
  uniform vec3 uRimColor;
  uniform float uOpacity;
  uniform float uTime;
  uniform float uReducedMotion;

  varying float vFacing;
  varying float vRim;
  varying float vNearFade;
  varying float vHeight;

  void main() {
    vec2 c = 2.0 * gl_PointCoord - 1.0;
    float r = length(c);
    // Disque net, bord anti-crenele.
    float disk = 1.0 - smoothstep(0.62, 1.0, r);
    if (disk <= 0.0) discard;

    float scan = fract(vHeight * 0.5 - uTime * 0.05);
    float sweep = exp(-pow((scan - 0.5) * 10.0, 2.0)) * (1.0 - step(0.5, uReducedMotion));

    float face = mix(0.22, 1.0, vFacing);
    float alpha = disk * uOpacity * vNearFade * face * (0.45 + 0.55 * vRim + 0.6 * sweep);
    vec3 col = mix(uColor, uRimColor, clamp(vRim * 1.2 + sweep * 0.5, 0.0, 1.0));
    gl_FragColor = vec4(col, alpha);
  }
`;
