/**
 * Maillage continu de l'ecorce cerebrale (remplace le nuage de points).
 * Extraction d'isosurface par « surface nets » sur le champ `brainDistance` = 1,
 * puis relief des gyri pousse le long de la normale. Sans Three.js : testable.
 */
import { brainDistance, brainGyriFactor, brainNormal, type Vec3 } from "./brainLayout";

export interface BrainSurface {
  positions: Float32Array;
  normals: Float32Array;
  gyri: Float32Array;
  indices: Uint32Array;
}

const MIN: Vec3 = [-1.0, -0.95, -1.25];
const MAX: Vec3 = [1.0, 0.9, 1.25];
const RELIEF = 0.03;

export function buildBrainSurface(cellSize = 0.028): BrainSurface {
  const nx = Math.ceil((MAX[0] - MIN[0]) / cellSize);
  const ny = Math.ceil((MAX[1] - MIN[1]) / cellSize);
  const nz = Math.ceil((MAX[2] - MIN[2]) / cellSize);
  const sx = nx + 1;
  const sxy = sx * (ny + 1);

  // Champ signe : negatif a l'interieur.
  const field = new Float32Array(sxy * (nz + 1));
  for (let k = 0; k <= nz; k++) {
    const z = MIN[2] + k * cellSize;
    for (let j = 0; j <= ny; j++) {
      const y = MIN[1] + j * cellSize;
      for (let i = 0; i <= nx; i++) {
        field[i + j * sx + k * sxy] = brainDistance([MIN[0] + i * cellSize, y, z]) - 1;
      }
    }
  }
  const at = (i: number, j: number, k: number) => field[i + j * sx + k * sxy];

  // Un sommet par cellule traversee : moyenne des intersections sur ses 12 aretes.
  const cellVertex = new Int32Array(nx * ny * nz).fill(-1);
  const pos: number[] = [];
  const CORNERS: Vec3[] = [
    [0, 0, 0], [1, 0, 0], [0, 1, 0], [1, 1, 0], [0, 0, 1], [1, 0, 1], [0, 1, 1], [1, 1, 1],
  ];
  const EDGES: Array<[number, number]> = [
    [0, 1], [2, 3], [4, 5], [6, 7], [0, 2], [1, 3], [4, 6], [5, 7], [0, 4], [1, 5], [2, 6], [3, 7],
  ];
  const vals = new Float32Array(8);
  for (let k = 0; k < nz; k++) {
    for (let j = 0; j < ny; j++) {
      for (let i = 0; i < nx; i++) {
        let mask = 0;
        for (let c = 0; c < 8; c++) {
          const v = at(i + CORNERS[c][0], j + CORNERS[c][1], k + CORNERS[c][2]);
          vals[c] = v;
          if (v < 0) mask |= 1 << c;
        }
        if (mask === 0 || mask === 255) continue;
        let ax = 0, ay = 0, az = 0, n = 0;
        for (const [a, b] of EDGES) {
          if ((vals[a] < 0) === (vals[b] < 0)) continue;
          const t = vals[a] / (vals[a] - vals[b]);
          ax += CORNERS[a][0] + t * (CORNERS[b][0] - CORNERS[a][0]);
          ay += CORNERS[a][1] + t * (CORNERS[b][1] - CORNERS[a][1]);
          az += CORNERS[a][2] + t * (CORNERS[b][2] - CORNERS[a][2]);
          n++;
        }
        cellVertex[i + j * nx + k * nx * ny] = pos.length / 3;
        pos.push(
          MIN[0] + (i + ax / n) * cellSize,
          MIN[1] + (j + ay / n) * cellSize,
          MIN[2] + (k + az / n) * cellSize,
        );
      }
    }
  }

  // Un quad par arete de grille qui change de signe, entre les 4 cellules qui la partagent.
  const idx: number[] = [];
  const cell = (i: number, j: number, k: number) =>
    i < 0 || j < 0 || k < 0 || i >= nx || j >= ny || k >= nz ? -1 : cellVertex[i + j * nx + k * nx * ny];
  const quad = (a: number, b: number, c: number, d: number, flip: boolean) => {
    if (a < 0 || b < 0 || c < 0 || d < 0) return;
    if (flip) idx.push(a, c, b, a, d, c);
    else idx.push(a, b, c, a, c, d);
  };
  for (let k = 1; k < nz; k++) {
    for (let j = 1; j < ny; j++) {
      for (let i = 0; i < nx; i++) {
        const inside = at(i, j, k) < 0;
        if (inside === (at(i + 1, j, k) < 0)) continue;
        quad(cell(i, j - 1, k - 1), cell(i, j, k - 1), cell(i, j, k), cell(i, j - 1, k), !inside);
      }
    }
  }
  for (let k = 1; k < nz; k++) {
    for (let j = 0; j < ny; j++) {
      for (let i = 1; i < nx; i++) {
        const inside = at(i, j, k) < 0;
        if (inside === (at(i, j + 1, k) < 0)) continue;
        quad(cell(i - 1, j, k - 1), cell(i - 1, j, k), cell(i, j, k), cell(i, j, k - 1), !inside);
      }
    }
  }
  for (let k = 0; k < nz; k++) {
    for (let j = 1; j < ny; j++) {
      for (let i = 1; i < nx; i++) {
        const inside = at(i, j, k) < 0;
        if (inside === (at(i, j, k + 1) < 0)) continue;
        quad(cell(i - 1, j - 1, k), cell(i, j - 1, k), cell(i, j, k), cell(i - 1, j, k), !inside);
      }
    }
  }

  const count = pos.length / 3;
  const positions = new Float32Array(count * 3);
  const normals = new Float32Array(count * 3);
  const gyri = new Float32Array(count);
  for (let v = 0; v < count; v++) {
    const p: Vec3 = [pos[v * 3], pos[v * 3 + 1], pos[v * 3 + 2]];
    const nrm = brainNormal(p);
    const g = brainGyriFactor(p);
    const lift = (g - 0.5) * RELIEF;
    positions[v * 3] = p[0] + nrm[0] * lift;
    positions[v * 3 + 1] = p[1] + nrm[1] * lift;
    positions[v * 3 + 2] = p[2] + nrm[2] * lift;
    normals.set(nrm, v * 3);
    gyri[v] = g;
  }
  return { positions, normals, gyri, indices: Uint32Array.from(idx) };
}
