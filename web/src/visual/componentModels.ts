/** Modeles de composants : catalogue, disposition sans chevauchement et ports de branchement. */
import type { VisualElementPayload } from "../types/generated";
import catalogJson from "./componentCatalog.json";

type Vec3 = [number, number, number];
/** m : motif reconnu dans le nom de broche ; p : position (mm) ; d : direction de sortie. */
interface CatalogPort {
  m: string;
  p: number[];
  d: number[];
}
interface CatalogEntry {
  size: number[];
  ports: CatalogPort[];
}
const CATALOG = catalogJson as Record<string, CatalogEntry>;

export interface PlacedElement {
  el: VisualElementPayload;
  model: string | null;
  /** Centre au sol, en unites de scene. */
  x: number;
  y: number;
  z: number;
  /** Encombrement en unites de scene : largeur, hauteur, profondeur. */
  w: number;
  h: number;
  d: number;
  /** Unites de scene par millimetre (1 pour les formes simples). */
  scale: number;
}

export function isConnection(el: VisualElementPayload): boolean {
  return el.kind === "wire" || el.kind === "arrow";
}

/** Le nom vient du serveur : seul un identifiant du catalogue peut devenir une URL. */
export function knownModel(el: VisualElementPayload): string | null {
  const model = el.model;
  return model && Object.prototype.hasOwnProperty.call(CATALOG, model) ? model : null;
}

export const modelUrl = (model: string) => `/models/${model}.glb`;
export const modelThumbUrl = (model: string) => `/models/${model}.png`;

const finite = (v: number | null | undefined, fallback: number) =>
  typeof v === "number" && Number.isFinite(v) ? v : fallback;

function sizeOf(el: VisualElementPayload): Omit<PlacedElement, "el" | "x" | "y" | "z"> {
  const model = knownModel(el);
  if (!model) {
    const w = Math.max(0.7, finite(el.width, 14) * 0.1);
    const d = Math.max(0.5, finite(el.height, 10) * 0.08);
    return { model, w, h: 0.5, d, scale: 1 };
  }
  const [sx, sy, sz] = CATALOG[model].size;
  const longest = Math.max(sx, sy, sz);
  // Echelle amortie : une LED reste lisible a cote d'une box, l'ordre des tailles est garde.
  const target = Math.min(3.4, Math.max(0.95, 2.3 * (longest / 85) ** 0.34));
  const scale = target / longest;
  return { model, w: sx * scale, h: sy * scale, d: sz * scale, scale };
}

const GAP_X = 0.75;
/** Laisse la place de l'etiquette devant l'objet. */
const GAP_Z = 0.95;

/** Angle de prise de vue des vignettes (scripts/component_models/build.py). */
const THUMB_TILT = (48 * Math.PI) / 180;
const THUMB_TURN = (14 * Math.PI) / 180;

/** Encombrement a l'ecran d'une vignette 2D, sans les marges transparentes. */
export function thumbExtent(p: PlacedElement): { w: number; h: number } {
  if (!p.model) return { w: p.w, h: p.d };
  const flatW = p.w * Math.cos(THUMB_TURN) + p.d * Math.sin(THUMB_TURN);
  const flatD = p.d * Math.cos(THUMB_TURN) + p.w * Math.sin(THUMB_TURN);
  return { w: flatW, h: flatD * Math.cos(THUMB_TILT) + p.h * Math.sin(THUMB_TILT) };
}

/**
 * Place les composants selon le modele de langage, puis ecarte ceux qui se chevauchent.
 * `flat` : vue 2D (vignettes), sinon scene 3D ou un objet haut masque ce qui est derriere lui.
 */
export function layoutElements(
  elements: VisualElementPayload[],
  flat = false
): Map<string, PlacedElement> {
  const placed: PlacedElement[] = elements
    .filter((el) => !isConnection(el))
    .map((el) => ({
      el,
      ...sizeOf(el),
      x: (finite(el.x, 50) - 50) * 0.16,
      y: Math.max(0, finite(el.z, 0)) * 0.08,
      z: (finite(el.y, 50) - 50) * 0.095,
    }));
  const foot = placed.map((p) => (flat ? thumbExtent(p) : { w: p.w, h: p.d }));
  for (let pass = 0; pass < 300; pass += 1) {
    let moved = false;
    for (let i = 0; i < placed.length; i += 1) {
      for (let j = i + 1; j < placed.length; j += 1) {
        const a = placed[i];
        const b = placed[j];
        const dx = b.x - a.x;
        const dz = b.z - a.z;
        const ox = (foot[i].w + foot[j].w) / 2 + GAP_X - Math.abs(dx);
        const oz = (foot[i].h + foot[j].h) / 2 + (flat ? 1.4 : GAP_Z + (dz >= 0 ? b.h : a.h) * 0.8) - Math.abs(dz);
        if (ox <= 0.001 || oz <= 0.001) continue;
        moved = true;
        // Ecran plus large que haut : a chevauchement comparable, on ecarte en largeur.
        if (ox * 0.7 < oz) {
          const s = (dx === 0 ? 1 : Math.sign(dx)) * (ox / 2 + 0.002);
          a.x -= s;
          b.x += s;
        } else {
          const s = (dz === 0 ? 1 : Math.sign(dz)) * (oz / 2 + 0.002);
          a.z -= s;
          b.z += s;
        }
      }
    }
    if (!moved) break;
  }
  return new Map(placed.map((p) => [p.el.id, p]));
}

function normalize(text: string): string {
  return text
    .normalize("NFKD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .trim();
}

const compiled = new Map<string, { port: CatalogPort; re: RegExp }[]>();
function portsOf(model: string) {
  let ports = compiled.get(model);
  if (!ports) {
    ports = CATALOG[model].ports.map((port) => ({ port, re: new RegExp(port.m) }));
    // Un numero de broche explicite l'emporte sur un nom de signal.
    const numbered = (m: string) => (m.startsWith("(") ? 0 : 1);
    ports.sort((a, b) => numbered(a.port.m) - numbered(b.port.m));
    compiled.set(model, ports);
  }
  return ports;
}

export interface Anchor {
  p: Vec3;
  d: Vec3;
  /** Vrai si le cable arrive sur un port ou une broche reelle du modele. */
  exact: boolean;
}

/** Point de branchement : le port nomme s'il existe, sinon le bord qui regarde l'autre objet. */
export function resolvePort(
  from: PlacedElement,
  toward: { x: number; z: number },
  names: (string | null | undefined)[]
): Anchor {
  if (from.model) {
    for (const name of names) {
      if (!name) continue;
      const text = normalize(name);
      const hit = portsOf(from.model).find(({ re }) => re.test(text));
      if (hit) {
        const { p, d } = hit.port;
        const s = from.scale;
        return {
          p: [from.x + p[0] * s, from.y + p[1] * s, from.z + p[2] * s],
          d: [d[0], d[1], d[2]],
          exact: true,
        };
      }
    }
  }
  const dx = toward.x - from.x;
  const dz = toward.z - from.z;
  const len = Math.hypot(dx, dz) || 1;
  const ux = dx / len;
  const uz = dz / len;
  const reach = Math.min(
    Math.abs(ux) > 1e-6 ? from.w / 2 / Math.abs(ux) : Infinity,
    Math.abs(uz) > 1e-6 ? from.d / 2 / Math.abs(uz) : Infinity
  );
  return {
    p: [from.x + ux * reach, from.y + Math.min(0.35, from.h * 0.4), from.z + uz * reach],
    d: [ux, 0, uz],
    exact: false,
  };
}

const PHYSICAL = /usb|rj-?45|ethernet|cable|\blan\b|gpio|\bpin\b|broche|pcie|hdmi|gnd|masse|vcc|\d ?v\b|sata/;
const WIRELESS = /wi-?fi|sans.fil|wireless|bluetooth|https?|tunnel|vpn|\bweb\b|radio|internet|antenne|zigbee|lora|cloud|\bapi\b|websocket/;

/** Une liaison reseau logique se dessine en pointille, pas comme un cable. */
export function isWirelessLink(conn: VisualElementPayload): boolean {
  const text = normalize([conn.label, conn.from_pin, conn.to_pin].filter(Boolean).join(" "));
  return WIRELESS.test(text) && !PHYSICAL.test(text);
}

/** Rang de chaque liaison parmi celles qui joignent les deux memes composants. */
export function parallelRanks(conns: VisualElementPayload[]): Map<string, number> {
  const seen = new Map<string, number>();
  const ranks = new Map<string, number>();
  for (const conn of conns) {
    const pair = [conn.from_id ?? "", conn.to_id ?? ""].sort().join("|");
    const rank = seen.get(pair) ?? 0;
    seen.set(pair, rank + 1);
    ranks.set(conn.id, rank);
  }
  return ranks;
}

/** Position de l'etiquette le long du cable, decalee pour que deux voisines se lisent. */
export const labelPosition = (index: number) => 0.5 + [0, -0.17, 0.17][index % 3];

export function connectionText(conn: VisualElementPayload): string {
  const text =
    conn.from_pin && conn.to_pin ? `${conn.from_pin} → ${conn.to_pin}` : (conn.label ?? "");
  return text.length > 44 ? `${text.slice(0, 43)}…` : text;
}
