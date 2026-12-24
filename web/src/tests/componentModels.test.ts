import { describe, expect, it } from "vitest";
import type { VisualElementPayload } from "../types/generated";
import {
  isWirelessLink,
  knownModel,
  layoutElements,
  resolvePort,
} from "../visual/componentModels";

function element(over: Partial<VisualElementPayload>): VisualElementPayload {
  return {
    id: "a", kind: "node", model: null, label: "A", sublabel: null, color: "#38bdf8",
    x: 50, y: 50, z: 0, width: 14, height: 10,
    from_id: null, to_id: null, from_pin: null, to_pin: null, svg_path: null,
    ...over,
  };
}

describe("modeles de composants", () => {
  it("n'accepte que les identifiants du catalogue", () => {
    expect(knownModel(element({ model: "raspberry_pi_5" }))).toBe("raspberry_pi_5");
    expect(knownModel(element({ model: "../secret" }))).toBeNull();
    expect(knownModel(element({ model: "constructor" }))).toBeNull();
  });

  it("ecarte les composants superposes sans deplacer un schema deja lisible", () => {
    const stacked = [...layoutElements([
      element({ id: "a", model: "raspberry_pi_5" }),
      element({ id: "b", model: "router" }),
      element({ id: "c" }),
    ]).values()];
    for (let i = 0; i < stacked.length; i += 1) {
      for (let j = i + 1; j < stacked.length; j += 1) {
        const [a, b] = [stacked[i], stacked[j]];
        const apart =
          Math.abs(a.x - b.x) >= (a.w + b.w) / 2 || Math.abs(a.z - b.z) >= (a.d + b.d) / 2;
        expect(apart).toBe(true);
      }
    }
    const [left] = [...layoutElements([
      element({ id: "a", x: 10 }),
      element({ id: "b", x: 90 }),
    ]).values()];
    expect(left.x).toBeCloseTo(-6.4);
  });

  it("branche les cables sur la vraie broche du Raspberry Pi", () => {
    const rpi = layoutElements([element({ model: "raspberry_pi_5" })]).get("a")!;
    const at = (pin: string) => resolvePort(rpi, { x: 9, z: 0 }, [pin]);
    // GPIO 17 est la broche physique 11, trois rangs apres la broche 5.
    expect(at("GPIO 17").p).toEqual(at("Pin 11").p);
    expect((at("Pin 11").p[0] - at("Pin 5").p[0]) / rpi.scale).toBeCloseTo(3 * 2.54, 1);
    expect(at("GPIO 1").p).not.toEqual(at("GPIO 17").p);
    expect(at("GND (Pin 6)").p).toEqual(at("broche 6").p);
    expect(at("Ethernet").d).toEqual([1, 0, 0]);
    expect(at("Alimentation USB-C").d).toEqual([0, 0, 1]);
    expect(at("inconnu").exact).toBe(false);
  });

  it("distingue une liaison sans fil d'un cable", () => {
    expect(isWirelessLink(element({ label: "HTTPS", from_pin: "sortie WAN", to_pin: "tunnel" }))).toBe(true);
    expect(isWirelessLink(element({ label: "USB", from_pin: "Dongle Wi-Fi", to_pin: "port USB" }))).toBe(false);
    expect(isWirelessLink(element({ label: "RJ45" }))).toBe(false);
  });
});
