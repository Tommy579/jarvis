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

/** Place les composants selon le modele de langage, puis ecarte ceux qui se chevauchent. */
export function layoutElements(elements: VisualElementPayload[]): Map<string, PlacedElement> {
  const placed: PlacedElement[] = elements
    .filter((el) => !isConnection(el))
    .map((el) => ({
      el,
      ...sizeOf(el),
      x: (finite(el.x, 50) - 50) * 0.13,
      y: Math.max(0, finite(el.z, 0)) * 0.08,
      z: (finite(el.y, 50) - 50) * 0.095,
    }));
  for (let pass = 0; pass < 200; pass += 1) {
    let moved = false;
    for (let i = 0; i < placed.length; i += 1) {
      for (let j = i + 1; j < placed.length; j += 1) {
        const a = placed[i];
        const b = placed[j];
        const dx = b.x - a.x;
        const dz = b.z - a.z;
        const ox = (a.w + b.w) / 2 + GAP_X - Math.abs(dx);
        const oz = (a.d + b.d) / 2 + GAP_Z - Math.abs(dz);
        if (ox <= 0.001 || oz <= 0.001) continue;
        moved = true;
        if (ox < oz) {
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

export function connectionText(conn: VisualElementPayload): string {
  const text =
    conn.from_pin && conn.to_pin ? `${conn.from_pin} → ${conn.to_pin}` : (conn.label ?? "");
  return text.length > 44 ? `${text.slice(0, 43)}…` : text;
}
