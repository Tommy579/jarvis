import type { JarvisTheme } from "../store/useJarvisStore";
import type { SphereState } from "../types/generated";

export interface StateVisualConfig {
  stateIndex: number;
  colorA: string;
  colorB: string;
  colorAccent: string;
  noiseScale: number;
  noiseSpeed: number;
  ringSpeed: number;
  coreSpeed: number;
  label: string;
}

export function getStateVisualConfig(state: SphereState, theme: JarvisTheme): StateVisualConfig {
  const isBlue = theme === "jarvis-blue";
  const quietCore = isBlue ? "#14212c" : "#291c0d";
  const accentSoft = isBlue ? "#5aa3cf" : "#c98a3a";
  const accentBright = isBlue ? "#9cc9e4" : "#e3b86b";

  switch (state) {
    case "listening":
      return {
        stateIndex: 1,
        colorA: quietCore,
        colorB: accentBright,
        colorAccent: isBlue ? "#c9e2f0" : "#efd9a8",
        noiseScale: 1.85,
        noiseSpeed: 0.75,
        ringSpeed: 0.45,
        coreSpeed: 0.28,
        label: "Écoute",
      };
    case "thinking":
      return {
        stateIndex: 2,
        colorA: isBlue ? "#17293a" : "#33220f",
        colorB: isBlue ? "#5aa3cf" : "#d29a45",
        colorAccent: isBlue ? "#9cc9e4" : "#e3b86b",
        noiseScale: 2.65,
        noiseSpeed: 1.35,
        ringSpeed: 1.25,
        coreSpeed: 0.65,
        label: "Réflexion",
      };
    case "speaking":
      return {
        stateIndex: 3,
        colorA: quietCore,
        colorB: isBlue ? "#4b9ccb" : "#d29a45",
        colorAccent: accentBright,
        noiseScale: 2.15,
        noiseSpeed: 1.1,
        ringSpeed: 0.7,
        coreSpeed: 0.38,
        label: "Parole",
      };
    case "alert":
      return {
        stateIndex: 4,
        colorA: "#331414",
        colorB: "#c24545",
        colorAccent: "#e08a85",
        noiseScale: 2.35,
        noiseSpeed: 1.25,
        ringSpeed: 0.95,
        coreSpeed: 0.5,
        label: "Alerte",
      };
    case "offline":
      return {
        stateIndex: 5,
        colorA: "#2b3442",
        colorB: "#64748b",
        colorAccent: "#cbd5e1",
        noiseScale: 0.9,
        noiseSpeed: 0.0,
        ringSpeed: 0.0,
        coreSpeed: 0.0,
        label: "Hors ligne",
      };
    case "idle":
    default:
      return {
        stateIndex: 0,
        colorA: quietCore,
        colorB: accentSoft,
        colorAccent: accentBright,
        noiseScale: 1.4,
        noiseSpeed: 0.45,
        ringSpeed: 0.22,
        coreSpeed: 0.16,
        label: "Veille",
      };
  }
}
