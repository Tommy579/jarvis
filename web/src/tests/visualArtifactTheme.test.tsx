import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import {
  getArtifactPalette,
  VisualArtifactWindow,
} from "../components/VisualArtifactWindow";
import { setSchemePreference } from "../lib/colorScheme";
import type { AudioEngine } from "../sphere/AudioEngine";
import { useJarvisStore } from "../store/useJarvisStore";
import type { VisualArtifactPayload } from "../types/generated";

const SAMPLE_ARTIFACT: VisualArtifactPayload = {
  id: "art_theme_1",
  title: "Montage Raspberry Pi",
  subtitle: "GPIO 17 vers LED",
  mode: "2d",
  category: "hardware",
  auto_play: false,
  elements: [
    {
      id: "rpi",
      kind: "board",
      model: null,
      label: "Raspberry Pi",
      sublabel: "40 pins",
      color: "#22c55e",
      x: 25,
      y: 50,
      z: 0,
      width: 18,
      height: 16,
      from_id: null,
      to_id: null,
      from_pin: null,
      to_pin: null,
      svg_path: null,
    },
    {
      id: "ctrl",
      kind: "node",
      model: null,
      label: "Module PWM",
      sublabel: "3.3V",
      color: "#38bdf8",
      x: 50,
      y: 30,
      z: 0,
      width: 14,
      height: 10,
      from_id: null,
      to_id: null,
      from_pin: null,
      to_pin: null,
      svg_path: null,
    },
    {
      id: "r1",
      kind: "resistor",
      model: null,
      label: "Résistance",
      sublabel: "330 Ω",
      color: "#f59e0b",
      x: 60,
      y: 50,
      z: 0,
      width: 12,
      height: 8,
      from_id: null,
      to_id: null,
      from_pin: null,
      to_pin: null,
      svg_path: null,
    },
    {
      id: "led1",
      kind: "led",
      model: null,
      label: "LED",
      sublabel: "Rouge",
      color: "#ef4444",
      x: 80,
      y: 50,
      z: 0,
      width: 10,
      height: 10,
      from_id: null,
      to_id: null,
      from_pin: null,
      to_pin: null,
      svg_path: null,
    },
    {
      id: "w1",
      kind: "wire",
      model: null,
      label: "Signal",
      sublabel: null,
      color: "#38bdf8",
      x: 50,
      y: 50,
      z: 0,
      width: 10,
      height: 10,
      from_id: "rpi",
      to_id: "led1",
      from_pin: "GPIO 17",
      to_pin: "Anode (+)",
      svg_path: null,
    },
  ],
  steps: [
    {
      index: 0,
      title: "Vue d'ensemble",
      spoken_text: "Voici le montage complet.",
      annotation: "3.3V",
      reveal_elements: ["rpi", "ctrl", "r1", "led1", "w1"],
      highlight_elements: [],
      active_connections: [],
    },
  ],
};

const fakeAudio = {
  speakText: async () => false,
  stopPlayback: () => undefined,
} as unknown as AudioEngine;

afterEach(() => {
  setSchemePreference("system");
  useJarvisStore.getState().closeArtifact();
});

describe("mode clair de VisualArtifactWindow", () => {
  it("fournit des palettes distinctes pour les modes clair et sombre", () => {
    const light = getArtifactPalette("light");
    const dark = getArtifactPalette("dark");

    expect(light.scheme).toBe("light");
    expect(light.isLight).toBe(true);
    expect(light.sceneBg).toBe("#f4f6f9");
    expect(light.gridPrimary).toBe("#cbd5e1");
    expect(light.gridSecondary).toBe("#e2e8f0");
    expect(light.labelText).toBe("#0f172a");
    expect(light.nodeFill).toBe("rgba(255, 255, 255, 0.94)");
    expect(light.connLabelBg).toBe("rgba(255, 255, 255, 0.94)");
    expect(light.connLabelText).toBe("#0f172a");

    expect(dark.scheme).toBe("dark");
    expect(dark.isLight).toBe(false);
    expect(dark.sceneBg).toBe("#060a10");
    expect(dark.gridPrimary).toBe("#142235");
    expect(dark.gridSecondary).toBe("#0b1422");
    expect(dark.labelText).toBe("#f8fafc");
    expect(dark.nodeFill).toBe("rgba(15, 23, 42, 0.9)");
    expect(dark.connLabelBg).toBe("rgba(6, 10, 16, 0.88)");
    expect(dark.connLabelText).toBe("#e2e8f0");
  });

  it("applique le mode clair au SVG et permet de basculer entre sombre et clair", () => {
    setSchemePreference("light");
    useJarvisStore.setState({
      activeArtifact: SAMPLE_ARTIFACT,
      artifactStepIndex: 0,
      artifactPlaying: false,
      artifactMinimized: false,
      artifactViewMode: "2d",
    });

    render(<VisualArtifactWindow audioEngine={fakeAudio} />);

    const win = screen.getByTestId("visual-artifact-window");
    expect(win.getAttribute("data-scheme")).toBe("light");

    const boardLabel = win.querySelector('[data-element-id="rpi"] text');
    expect(boardLabel?.getAttribute("fill")).toBe("#0f172a");

    const nodeRect = win.querySelector('[data-element-id="ctrl"] rect');
    expect(nodeRect?.getAttribute("fill")).toBe("rgba(255, 255, 255, 0.94)");

    const connBg = win.querySelector('[data-element-id="w1"] rect');
    const connText = win.querySelector('[data-element-id="w1"] text');
    expect(connBg?.getAttribute("fill")).toBe("rgba(255, 255, 255, 0.94)");
    expect(connText?.getAttribute("fill")).toBe("#0f172a");

    const toDarkBtn = screen.getByRole("button", { name: "Passer en mode sombre" });
    fireEvent.click(toDarkBtn);

    expect(win.getAttribute("data-scheme")).toBe("dark");
    expect(boardLabel?.getAttribute("fill")).toBe("#f8fafc");
    expect(nodeRect?.getAttribute("fill")).toBe("rgba(15, 23, 42, 0.9)");
    expect(connBg?.getAttribute("fill")).toBe("rgba(6, 10, 16, 0.88)");
    expect(connText?.getAttribute("fill")).toBe("#e2e8f0");
    // En jsdom sans matchMedia, systemScheme() vaut "dark" : on revient a "system" (cle supprimee).
    expect(window.localStorage.getItem("jarvis_color_scheme")).toBeNull();

    const toLightBtn = screen.getByRole("button", { name: "Passer en mode clair" });
    fireEvent.click(toLightBtn);

    expect(win.getAttribute("data-scheme")).toBe("light");
    expect(boardLabel?.getAttribute("fill")).toBe("#0f172a");
    expect(window.localStorage.getItem("jarvis_color_scheme")).toBe("light");
  });
});
